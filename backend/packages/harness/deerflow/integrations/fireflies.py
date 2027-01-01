"""Workspace-scoped Fireflies.ai GraphQL integration for meeting recaps & action items.

Read-only integration. Never mutates Fireflies state.

Strict authoritative workspace isolation:
- ``FIREFLIES_API_KEY`` provides the bearer key for ``https://api.fireflies.ai/graphql``.
- ``FIREFLIES_WORKSPACE_BINDINGS`` (JSON object mapping ``workspace_id`` ->
  ``{"channel_ids": [...], "calendar_series_ids": [...], "transcript_ids": [...]}``)
  controls which transcripts each workspace may view using ONLY authoritative
  Fireflies identifiers (Fireflies channel ID, Google Calendar recurring series
  ``cal_id``, or explicit transcript ID allowlist).
- Fail closed: a workspace without an explicit authoritative binding receives zero
  transcripts, and free-text keyword occurrences in titles or summaries are NEVER
  used for access control.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import httpx

FIREFLIES_API_KEY_ENV = "FIREFLIES_API_KEY"
FIREFLIES_WORKSPACE_BINDINGS_ENV = "FIREFLIES_WORKSPACE_BINDINGS"
FIREFLIES_API_URL_ENV = "FIREFLIES_API_URL"
FIREFLIES_TIMEOUT_ENV = "FIREFLIES_TIMEOUT_SECONDS"

DEFAULT_FIREFLIES_URL = "https://api.fireflies.ai/graphql"
DEFAULT_TIMEOUT_SECONDS = 15.0

_TRANSCRIPTS_QUERY = """
query RecentTranscripts($limit: Int, $skip: Int) {
  transcripts(limit: $limit, skip: $skip) {
    id
    title
    date
    duration
    transcript_url
    cal_id
    channels {
      id
      title
    }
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

_SINGLE_TRANSCRIPT_QUERY = """
query SingleTranscript($id: String!) {
  transcript(id: $id) {
    id
    title
    date
    duration
    transcript_url
    cal_id
    channels {
      id
      title
    }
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

DEFAULT_PAGE_SIZE = 50
MAX_PAGINATION_PAGES = 8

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


@dataclass(frozen=True)
class WorkspaceFirefliesBinding:
    """Authoritative Fireflies identifiers bound to one MomoBot workspace."""

    channel_ids: tuple[str, ...] = ()
    calendar_series_ids: tuple[str, ...] = ()
    transcript_ids: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        return not (self.channel_ids or self.calendar_series_ids or self.transcript_ids)

    def to_dict(self) -> dict[str, list[str]]:
        return {
            "channel_ids": list(self.channel_ids),
            "calendar_series_ids": list(self.calendar_series_ids),
            "transcript_ids": list(self.transcript_ids),
        }


def _clean_id_list(raw: Any, field_name: str, ws_id: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, list):
        items = [x for x in raw if isinstance(x, str)]
        if len(items) != len(raw):
            raise FirefliesError(f"FIREFLIES_WORKSPACE_BINDINGS[{ws_id!r}].{field_name} must contain only strings")
    else:
        raise FirefliesError(f"FIREFLIES_WORKSPACE_BINDINGS[{ws_id!r}].{field_name} must be a list of strings")
    cleaned = list(dict.fromkeys(x.strip() for x in items if x.strip()))
    return tuple(cleaned)


def parse_workspace_bindings(env: Mapping[str, str] | None = None) -> dict[str, WorkspaceFirefliesBinding]:
    """Parse ``FIREFLIES_WORKSPACE_BINDINGS`` JSON into authoritative workspace bindings."""
    source = os.environ if env is None else env
    raw = (source.get(FIREFLIES_WORKSPACE_BINDINGS_ENV) or "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise FirefliesError("FIREFLIES_WORKSPACE_BINDINGS must be valid JSON") from exc
    if not isinstance(parsed, dict):
        raise FirefliesError("FIREFLIES_WORKSPACE_BINDINGS must be a JSON object")
    out: dict[str, WorkspaceFirefliesBinding] = {}
    for ws_id, cfg in parsed.items():
        if not isinstance(ws_id, str) or not ws_id.strip():
            continue
        if not isinstance(cfg, dict):
            raise FirefliesError(
                f"FIREFLIES_WORKSPACE_BINDINGS[{ws_id!r}] must be an object with channel_ids, calendar_series_ids, or transcript_ids"
            )
        unknown = set(cfg.keys()) - {"channel_ids", "calendar_series_ids", "transcript_ids"}
        if unknown:
            raise FirefliesError(f"FIREFLIES_WORKSPACE_BINDINGS[{ws_id!r}] has unsupported keys: {sorted(unknown)}")
        binding = WorkspaceFirefliesBinding(
            channel_ids=_clean_id_list(cfg.get("channel_ids"), "channel_ids", ws_id),
            calendar_series_ids=_clean_id_list(cfg.get("calendar_series_ids"), "calendar_series_ids", ws_id),
            transcript_ids=_clean_id_list(cfg.get("transcript_ids"), "transcript_ids", ws_id),
        )
        if not binding.is_empty:
            out[ws_id.strip()] = binding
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
    cal_id: str | None = None
    channel_ids: tuple[str, ...] = ()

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
            "cal_id": self.cal_id,
            "channel_ids": list(self.channel_ids),
        }


_CAL_INSTANCE_SUFFIX_RE = re.compile(r"^R?\d{8}(?:T\d{6}Z?)?$")


def matches_workspace_binding(meeting: FirefliesMeeting, binding: WorkspaceFirefliesBinding) -> bool:
    """Return True ONLY when *meeting* matches an authoritative Fireflies workspace identifier."""
    if binding.is_empty:
        return False
    if meeting.id and meeting.id in binding.transcript_ids:
        return True
    if meeting.channel_ids and binding.channel_ids:
        if any(cid in binding.channel_ids for cid in meeting.channel_ids):
            return True
    if meeting.cal_id and binding.calendar_series_ids:
        cal_val = meeting.cal_id.strip()
        for series_id in binding.calendar_series_ids:
            if cal_val == series_id:
                return True
            prefix = f"{series_id}_"
            if cal_val.startswith(prefix) and _CAL_INSTANCE_SUFFIX_RE.fullmatch(cal_val[len(prefix) :]):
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
        self.last_scan_truncated: bool = False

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

    @staticmethod
    def _parse_meeting_item(item: Any) -> FirefliesMeeting | None:
        if not isinstance(item, dict):
            return None
        mid = str(item.get("id") or "").strip()
        title = str(item.get("title") or "").strip()
        if not mid or not title:
            return None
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
        raw_cal = item.get("cal_id")
        cal_id = str(raw_cal).strip() if isinstance(raw_cal, str) and raw_cal.strip() else None
        raw_channels = item.get("channels") or []
        channel_ids = tuple(
            str(ch.get("id")).strip()
            for ch in raw_channels
            if isinstance(ch, dict) and isinstance(ch.get("id"), str) and ch.get("id").strip()
        )
        return FirefliesMeeting(
            id=mid,
            title=title,
            date_iso=_iso_from_fireflies_date(item.get("date")),
            duration_minutes=dur_min,
            transcript_url=safe_url,
            participants=participants,
            short_summary=short_summary,
            action_items=action_items,
            keywords=keywords,
            cal_id=cal_id,
            channel_ids=channel_ids,
        )

    async def _graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        if not self._cred:
            raise FirefliesNotConfiguredError("FIREFLIES_API_KEY is not configured")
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
                    json={"query": query, "variables": variables},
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
        data = payload.get("data")
        return data if isinstance(data, dict) else {}

    async def _list_recent_meetings_page(self, *, limit: int = DEFAULT_PAGE_SIZE, skip: int = 0) -> tuple[int, list[FirefliesMeeting]]:
        clamped = max(1, min(DEFAULT_PAGE_SIZE, int(limit)))
        offset = max(0, int(skip))
        data = await self._graphql(_TRANSCRIPTS_QUERY, {"limit": clamped, "skip": offset})
        if "transcripts" not in data or not isinstance(data["transcripts"], list):
            raise FirefliesError("Fireflies API response missing 'transcripts' list")
        raw_list = data["transcripts"]
        meetings: list[FirefliesMeeting] = []
        for item in raw_list:
            parsed = self._parse_meeting_item(item)
            if parsed is not None:
                meetings.append(parsed)
        return len(raw_list), meetings

    async def list_recent_meetings(self, *, limit: int = DEFAULT_PAGE_SIZE, skip: int = 0) -> list[FirefliesMeeting]:
        _raw_count, meetings = await self._list_recent_meetings_page(limit=limit, skip=skip)
        return meetings

    async def get_transcript(self, transcript_id: str) -> FirefliesMeeting | None:
        tid = (transcript_id or "").strip()
        if not tid:
            return None
        data = await self._graphql(_SINGLE_TRANSCRIPT_QUERY, {"id": tid})
        return self._parse_meeting_item(data.get("transcript"))

    async def list_workspace_meetings(
        self,
        workspace_id: str,
        *,
        env: Mapping[str, str] | None = None,
        limit: int = 12,
        max_pages: int = MAX_PAGINATION_PAGES,
    ) -> tuple[bool, WorkspaceFirefliesBinding | None, list[FirefliesMeeting]]:
        """Return ``(workspace_bound, binding, matched_meetings)`` strictly scoped to ``workspace_id``.

        Paginates Fireflies transcripts for channel/calendar-series bindings and fetches
        explicitly allowlisted ``transcript_ids`` directly so bound calls never vanish
        behind unrelated meetings in other workspaces.
        """
        self.last_scan_truncated = False
        bindings = parse_workspace_bindings(self._env if env is None else env)
        binding = bindings.get(workspace_id.strip())
        if binding is None or binding.is_empty:
            return False, None, []

        target_limit = max(1, min(25, int(limit)))
        matched_by_id: dict[str, FirefliesMeeting] = {}

        # 1. Paginate recent transcripts when channel_ids or calendar_series_ids are bound.
        if binding.channel_ids or binding.calendar_series_ids:
            pages = max(1, min(MAX_PAGINATION_PAGES, int(max_pages)))
            for page_idx in range(pages):
                raw_count, batch = await self._list_recent_meetings_page(limit=DEFAULT_PAGE_SIZE, skip=page_idx * DEFAULT_PAGE_SIZE)
                for m in batch:
                    if matches_workspace_binding(m, binding):
                        matched_by_id[m.id] = m
                if len(matched_by_id) >= target_limit or raw_count < DEFAULT_PAGE_SIZE:
                    break
                if page_idx == pages - 1:
                    self.last_scan_truncated = True

        # 2. Fetch any explicitly allowlisted transcript_ids directly if not already loaded.
        # Absent transcripts return None from get_transcript(); API/auth/outage errors propagate
        # as FirefliesError so callers never mistake a failed sync for an empty meeting list.
        for tid in binding.transcript_ids:
            if tid in matched_by_id:
                continue
            direct = await self.get_transcript(tid)
            if direct is not None and matches_workspace_binding(direct, binding):
                matched_by_id[direct.id] = direct

        ordered = sorted(
            matched_by_id.values(),
            key=lambda m: (m.date_iso or "", m.id),
            reverse=True,
        )[:target_limit]
        return True, binding, ordered
