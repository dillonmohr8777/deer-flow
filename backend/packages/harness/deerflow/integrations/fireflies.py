"""Workspace-scoped Fireflies.ai GraphQL integration for meeting recaps & action items.

Read-only integration. Never mutates Fireflies state.

Strict workspace isolation:
- ``FIREFLIES_API_KEY`` provides the bearer key for ``https://api.fireflies.ai/graphql``.
- ``FIREFLIES_WORKSPACE_KEYWORDS`` (JSON object mapping ``workspace_id`` -> list of
  case-insensitive match strings) controls which transcripts each workspace may view.
- Fail closed: a workspace without an explicit keyword list receives zero transcripts
  so client calls can never bleed across workspaces.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import httpx

FIREFLIES_API_KEY_ENV = "FIREFLIES_API_KEY"
FIREFLIES_WORKSPACE_KEYWORDS_ENV = "FIREFLIES_WORKSPACE_KEYWORDS"
FIREFLIES_API_URL_ENV = "FIREFLIES_API_URL"
FIREFLIES_TIMEOUT_ENV = "FIREFLIES_TIMEOUT_SECONDS"

DEFAULT_FIREFLIES_URL = "https://api.fireflies.ai/graphql"
DEFAULT_TIMEOUT_SECONDS = 15.0

_TRANSCRIPTS_QUERY = """
query RecentTranscripts($limit: Int) {
  transcripts(limit: $limit) {
    id
    title
    date
    duration
    transcript_url
    participants
    summary {
      short_summary
      overview
      action_items
      keywords
    }
  }
}
"""

_BEARER_SCRUB_RE = re.compile(r"(Bearer\s+[\w.~+/=-]{6,})", re.IGNORECASE)


class FirefliesError(Exception):
    """Base error for Fireflies API failures."""


class FirefliesNotConfiguredError(FirefliesError):
    """Raised when FIREFLIES_API_KEY is unset."""


def scrub_fireflies_secret(text: str, api_key: str | None = None) -> str:
    cleaned = text or ""
    if api_key and api_key.strip():
        cleaned = cleaned.replace(api_key.strip(), "[REDACTED]")
    cleaned = _BEARER_SCRUB_RE.sub("Bearer [REDACTED]", cleaned)
    return cleaned


def _validate_endpoint_url(raw_url: str) -> str:
    parsed = urlparse(raw_url.strip())
    if parsed.scheme not in {"https", "http"} or not parsed.netloc:
        raise FirefliesError("FIREFLIES_API_URL must be a valid HTTP(S) URL")
    if parsed.scheme == "http" and (parsed.hostname or "").lower() not in {"127.0.0.1", "localhost", "::1"}:
        raise FirefliesError("FIREFLIES_API_URL must use https for non-loopback hosts")
    return raw_url.strip()


def parse_workspace_keywords(env: Mapping[str, str] | None = None) -> dict[str, list[str]]:
    """Parse ``FIREFLIES_WORKSPACE_KEYWORDS`` JSON object into workspace -> lowercase keywords."""
    source = os.environ if env is None else env
    raw = (source.get(FIREFLIES_WORKSPACE_KEYWORDS_ENV) or "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise FirefliesError("FIREFLIES_WORKSPACE_KEYWORDS must be valid JSON") from exc
    if not isinstance(parsed, dict):
        raise FirefliesError("FIREFLIES_WORKSPACE_KEYWORDS must be a JSON object")
    out: dict[str, list[str]] = {}
    for ws_id, kw_list in parsed.items():
        if not isinstance(ws_id, str) or not ws_id.strip():
            continue
        if isinstance(kw_list, str):
            items = [kw_list]
        elif isinstance(kw_list, list):
            items = [str(x) for x in kw_list if isinstance(x, str)]
        else:
            raise FirefliesError(f"FIREFLIES_WORKSPACE_KEYWORDS[{ws_id!r}] must be a list of strings")
        cleaned = [k.strip() for k in items if k.strip()]
        if cleaned:
            out[ws_id.strip()] = cleaned
    return out


def extract_action_items(raw_action_items: Any, *, max_items: int = 12) -> list[str]:
    """Normalize Fireflies summary.action_items (string or list) into clean bullet items."""
    lines: list[str] = []
    if isinstance(raw_action_items, list):
        for entry in raw_action_items:
            if isinstance(entry, str) and entry.strip():
                lines.extend(entry.splitlines())
    elif isinstance(raw_action_items, str):
        lines.extend(raw_action_items.splitlines())

    items: list[str] = []
    seen: set[str] = set()
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        # Skip markdown speaker headers like **Alex Smith**
        if line.startswith("**") and line.endswith("**") and len(line) < 60:
            continue
        line = re.sub(r"^[-*•]\s+", "", line).strip()
        line = re.sub(r"\s*\(\d{1,2}:\d{2}\)\s*$", "", line).strip()
        if len(line) < 6:
            continue
        key = line.lower()
        if key in seen:
            continue
        seen.add(key)
        items.append(line[:280])
        if len(items) >= max_items:
            break
    return items


def _iso_from_fireflies_date(raw_date: Any) -> str | None:
    if raw_date is None:
        return None
    if isinstance(raw_date, (int, float)):
        # Fireflies returns epoch milliseconds for transcript.date
        ts = float(raw_date)
        if ts > 1e11:
            ts = ts / 1000.0
        try:
            return datetime.fromtimestamp(ts, tz=UTC).isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(raw_date, str) and raw_date.strip():
        return raw_date.strip()
    return None


@dataclass(frozen=True)
class FirefliesMeeting:
    id: str
    title: str
    date_iso: str | None
    duration_minutes: int | None
    transcript_url: str | None
    participants: tuple[str, ...]
    short_summary: str
    action_items: tuple[str, ...]
    keywords: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "date_iso": self.date_iso,
            "duration_minutes": self.duration_minutes,
            "transcript_url": self.transcript_url,
            "participants": list(self.participants),
            "short_summary": self.short_summary,
            "action_items": list(self.action_items),
            "keywords": list(self.keywords),
        }


def matches_workspace_keywords(meeting: FirefliesMeeting, keywords: Iterable[str]) -> bool:
    """Return True if any configured workspace keyword matches title, participants, or keywords."""
    haystack_parts = [meeting.title, *meeting.participants, *meeting.keywords]
    haystack = " ".join(haystack_parts).lower()
    for kw in keywords:
        needle = kw.strip().lower()
        if needle and needle in haystack:
            return True
    return False


class FirefliesClient:
    """Minimal async Fireflies.ai GraphQL read client."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        source = os.environ if env is None else env
        self._env = source
        raw_key = source.get(FIREFLIES_API_KEY_ENV, "") if api_key is None else api_key
        self._cred = raw_key.strip()
        self._endpoint = _validate_endpoint_url(source.get(FIREFLIES_API_URL_ENV) or DEFAULT_FIREFLIES_URL)
        raw_timeout = source.get(FIREFLIES_TIMEOUT_ENV) if timeout is None else str(timeout)
        try:
            parsed_timeout = float(raw_timeout) if raw_timeout is not None else DEFAULT_TIMEOUT_SECONDS
        except ValueError:
            parsed_timeout = DEFAULT_TIMEOUT_SECONDS
        self._timeout = max(5.0, min(45.0, parsed_timeout))
        self._transport = transport

    @property
    def is_configured(self) -> bool:
        return bool(self._cred)

    @property
    def cred_for_scrubbing(self) -> str:
        return self._cred

    def _client_kwargs(self) -> dict[str, Any]:
        kw: dict[str, Any] = {"timeout": self._timeout, "follow_redirects": False}
        if self._transport is not None:
            kw["transport"] = self._transport
        return kw

    async def list_recent_meetings(self, *, limit: int = 25) -> list[FirefliesMeeting]:
        if not self._cred:
            raise FirefliesNotConfiguredError("FIREFLIES_API_KEY is not configured")
        clamped = max(1, min(50, int(limit)))
        headers = {
            "Authorization": f"Bearer {self._cred}",
            "Content-Type": "application/json",
            "User-Agent": "MomoBot/1.0",
        }
        try:
            async with httpx.AsyncClient(**self._client_kwargs()) as client:
                resp = await client.post(
                    self._endpoint,
                    headers=headers,
                    json={"query": _TRANSCRIPTS_QUERY, "variables": {"limit": clamped}},
                )
        except httpx.TimeoutException as exc:
            raise FirefliesError("Timed out querying Fireflies API") from exc
        except httpx.HTTPError as exc:
            raise FirefliesError(f"Network error querying Fireflies API ({type(exc).__name__})") from exc

        if resp.status_code != 200:
            raise FirefliesError(f"Fireflies API returned HTTP {resp.status_code}")

        try:
            payload = resp.json()
        except Exception as exc:
            raise FirefliesError("Fireflies API returned invalid JSON") from exc

        if not isinstance(payload, dict):
            raise FirefliesError("Fireflies API returned malformed response")
        errors = payload.get("errors")
        if isinstance(errors, list) and errors:
            first_msg = str((errors[0] or {}).get("message") or "GraphQL error") if isinstance(errors[0], dict) else str(errors[0])
            raise FirefliesError(scrub_fireflies_secret(f"Fireflies GraphQL error: {first_msg}", self._cred))

        raw_list = ((payload.get("data") or {}).get("transcripts")) or []
        meetings: list[FirefliesMeeting] = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            mid = str(item.get("id") or "").strip()
            title = str(item.get("title") or "").strip()
            if not mid or not title:
                continue
            raw_dur = item.get("duration")
            dur_min: int | None = None
            if isinstance(raw_dur, (int, float)) and raw_dur >= 0:
                dur_min = int(round(float(raw_dur)))
            raw_url = str(item.get("transcript_url") or "").strip()
            safe_url = raw_url if raw_url.startswith("https://") else None
            raw_participants = item.get("participants") or []
            participants = tuple(str(p).strip() for p in raw_participants if isinstance(p, str) and p.strip())
            summary = item.get("summary") if isinstance(item.get("summary"), dict) else {}
            short_summary = str(summary.get("short_summary") or summary.get("overview") or "").strip()[:1200]
            action_items = tuple(extract_action_items(summary.get("action_items")))
            raw_kw = summary.get("keywords") or []
            keywords = tuple(str(k).strip() for k in raw_kw if isinstance(k, str) and k.strip())
            meetings.append(
                FirefliesMeeting(
                    id=mid,
                    title=title,
                    date_iso=_iso_from_fireflies_date(item.get("date")),
                    duration_minutes=dur_min,
                    transcript_url=safe_url,
                    participants=participants,
                    short_summary=short_summary,
                    action_items=action_items,
                    keywords=keywords,
                )
            )
        return meetings

    async def list_workspace_meetings(
        self,
        workspace_id: str,
        *,
        env: Mapping[str, str] | None = None,
        limit: int = 12,
    ) -> tuple[bool, list[str], list[FirefliesMeeting]]:
        """Return ``(workspace_bound, keywords, matched_meetings)`` strictly scoped to ``workspace_id``."""
        kw_map = parse_workspace_keywords(self._env if env is None else env)
        keywords = kw_map.get(workspace_id.strip(), [])
        if not keywords:
            return False, [], []
        recent = await self.list_recent_meetings(limit=50)
        matched = [m for m in recent if matches_workspace_keywords(m, keywords)][: max(1, min(25, limit))]
        return True, keywords, matched
