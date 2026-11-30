"""Production Plane 0 read-only HTTP fetchers for Workspace Reports & Leads.

Strictly read-only (HTTP GET only; never mutates third-party accounts).
Credentials are never persisted in database rows: each workspace binding stores
only an opaque environment-variable reference name (``credential_ref``), which
these fetchers resolve from the process environment at sync time and scrub from
every error message.
"""

from __future__ import annotations

import base64
import json
import os
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from deerflow.reports.connectors import ConnectorBindingContext, LiveLeadFetcher

_ENV_REF_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
_SAFE_ACCOUNT_REF_RE = re.compile(r"^[A-Za-z0-9._:@/-]{1,200}$")
_SCRUB_RE = re.compile(r"(Bearer\s+[\w.~+/=-]{6,}|Basic\s+[\w+/=]{6,}|[?&]key=[^&\s]+)", re.IGNORECASE)

DEFAULT_WHATCONVERTS_BASE = "https://app.whatconverts.com/api/v1"
DEFAULT_SHEETS_API_BASE = "https://sheets.googleapis.com/v4/spreadsheets"
MAX_WHATCONVERTS_PAGES = 40
DEFAULT_SHEETS_RANGE = "Leads!A:J"
_BOUNDED_A1_RANGE_RE = re.compile(r"^(?:[^!]+!)?[A-Za-z]*(\d+):[A-Za-z]*(\d+)$")


def validate_credential_ref_name(raw: str | None) -> str | None:
    """Ensure credential_ref is an uppercase env-var reference name, never a raw secret value."""
    if raw is None or not raw.strip():
        return None
    cleaned = raw.strip()
    if not _ENV_REF_RE.fullmatch(cleaned):
        raise ValueError("credential_ref must be an uppercase environment variable name (e.g. WHATCONVERTS_CREDS_ACME)")
    return cleaned


def _scrub(text: str, *secrets: str) -> str:
    cleaned = text or ""
    for sec in secrets:
        if sec and sec.strip():
            cleaned = cleaned.replace(sec.strip(), "[REDACTED]")
    return _SCRUB_RE.sub("[REDACTED]", cleaned)


def _validate_https_base(raw_url: str, label: str) -> str:
    cleaned = (raw_url or "").strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"https", "http"} or not parsed.netloc:
        raise RuntimeError(f"{label} must be a valid HTTP(S) URL")
    if parsed.scheme == "http" and (parsed.hostname or "").lower() not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError(f"{label} must use https for non-loopback hosts")
    return cleaned


def _resolve_env_ref(binding: ConnectorBindingContext, env: Mapping[str, str], default_ref: str) -> str:
    ref_name = (binding.credential_ref or default_ref).strip()
    if not _ENV_REF_RE.fullmatch(ref_name):
        raise RuntimeError("Invalid credential_ref format")
    return (env.get(ref_name) or "").strip()


def _map_whatconverts_type(raw_type: Any) -> str | None:
    norm = str(raw_type or "").strip().lower()
    if norm in {"web form", "web_form", "form", "email"}:
        return "form"
    if norm in {"phone call", "phone_call", "call"}:
        return "call"
    if norm in {"appointment", "booking", "consultation", "scheduled_appointment"}:
        return "appointment"
    return None


def make_whatconverts_fetcher(
    *,
    env: Mapping[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> LiveLeadFetcher:
    """Build a read-only Plane 0 fetcher for the WhatConverts Leads API v1.

    Expects the env var named by ``binding.credential_ref`` (default
    ``WHATCONVERTS_API_CREDS``) to hold ``token:secret`` or JSON
    ``{"token": "...", "secret": "..."}``.
    """

    async def _fetch(
        workspace_id: str,
        binding: ConnectorBindingContext,
        start_at: datetime,
        end_at: datetime,
    ) -> list[dict[str, Any]]:
        _ = workspace_id
        source = os.environ if env is None else env
        raw_cred = _resolve_env_ref(binding, source, "WHATCONVERTS_API_CREDS")
        if not raw_cred:
            raise RuntimeError("WhatConverts credentials env var is not set on this host")

        wc_token, wc_pass = "", ""
        if raw_cred.startswith("{"):
            parsed = json.loads(raw_cred)
            if isinstance(parsed, dict):
                wc_token = str(parsed.get("token") or "").strip()
                wc_pass = str(parsed.get("secret") or "").strip()
        elif ":" in raw_cred:
            wc_token, wc_pass = [part.strip() for part in raw_cred.split(":", 1)]
        if not wc_token or not wc_pass:
            raise RuntimeError("WhatConverts credential env var must be 'token:secret' or JSON {token, secret}")

        base = _validate_https_base(source.get("WHATCONVERTS_API_BASE") or DEFAULT_WHATCONVERTS_BASE, "WHATCONVERTS_API_BASE")
        basic_val = base64.b64encode(f"{wc_token}:{wc_pass}".encode()).decode("ascii")
        headers = {"Authorization": f"Basic {basic_val}", "Accept": "application/json"}
        params: dict[str, Any] = {
            "start_date": start_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end_date": end_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "leads_per_page": 250,
            "page_number": 1,
        }
        acct_ref = (binding.external_account_ref or "").strip()
        if not acct_ref:
            raise RuntimeError("WhatConverts binding requires external_account_ref (account_id) for workspace isolation")
        if not _SAFE_ACCOUNT_REF_RE.fullmatch(acct_ref):
            raise RuntimeError("WhatConverts external_account_ref format is invalid")
        params["account_id"] = acct_ref

        kw: dict[str, Any] = {"timeout": 20.0, "follow_redirects": False}
        if transport is not None:
            kw["transport"] = transport

        records: list[dict[str, Any]] = []
        try:
            async with httpx.AsyncClient(**kw) as client:
                for page in range(1, MAX_WHATCONVERTS_PAGES + 1):
                    params["page_number"] = page
                    resp = await client.get(f"{base}/leads", headers=headers, params=params)
                    if resp.status_code != 200:
                        raise RuntimeError(_scrub(f"WhatConverts API returned HTTP {resp.status_code}", wc_token, wc_pass))
                    payload = resp.json()
                    raw_leads = payload.get("leads") if isinstance(payload, dict) else None
                    if not isinstance(raw_leads, list) or not raw_leads:
                        break
                    for item in raw_leads:
                        if not isinstance(item, dict):
                            continue
                        if item.get("spam") is True or item.get("duplicate") is True:
                            continue
                        mapped_type = _map_whatconverts_type(item.get("lead_type"))
                        if mapped_type is None:
                            continue
                        lead_name = str(item.get("contact_name") or item.get("lead_name") or item.get("contact_company_name") or "").strip()
                        if not lead_name:
                            lead_name = f"Lead #{item.get('lead_id') or 'unknown'}"
                        quotable = str(item.get("quotable") or "").strip().lower()
                        match_status = "matched" if quotable == "yes" else "pending_verification"
                        match_conf = "high" if quotable == "yes" else "medium"
                        records.append(
                            {
                                "lead_name": lead_name[:255],
                                "lead_type": mapped_type,
                                "channel": str(item.get("lead_source") or item.get("lead_medium") or "whatconverts").strip()[:64],
                                "campaign_name": str(item.get("lead_campaign") or "").strip()[:255],
                                "external_lead_id": str(item.get("lead_id") or "").strip()[:128] or None,
                                "match_status": match_status,
                                "match_confidence": match_conf,
                                "occurred_at": item.get("date_created"),
                                "notes": str(item.get("lead_analysis") or item.get("notes") or "").strip()[:500],
                            }
                        )
                    total_pages = int(payload.get("total_pages") or 1) if isinstance(payload, dict) else 1
                    if total_pages > MAX_WHATCONVERTS_PAGES:
                        raise RuntimeError(
                            f"WhatConverts feed spans {total_pages} pages (exceeds safety cap {MAX_WHATCONVERTS_PAGES}); "
                            "refusing truncated sync."
                        )
                    if page >= total_pages:
                        break
        except httpx.HTTPError as exc:
            raise RuntimeError(_scrub(f"WhatConverts request failed: {exc}", wc_token, wc_pass)) from exc
        return records

    return _fetch


def make_google_sheets_fetcher(
    *,
    env: Mapping[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> LiveLeadFetcher:
    """Build a read-only Plane 0 fetcher for a verified Google Sheets lead log.

    ``binding.external_account_ref`` holds ``<spreadsheet_id>`` or
    ``<spreadsheet_id>!<range>`` (default unbounded range ``Leads!A:J``).
    The env var named by ``binding.credential_ref`` (default ``GOOGLE_SHEETS_BEARER``)
    holds an OAuth bearer credential (or ``query:<value>`` for read-only query-param access).
    """

    async def _fetch(
        workspace_id: str,
        binding: ConnectorBindingContext,
        start_at: datetime,
        end_at: datetime,
    ) -> list[dict[str, Any]]:
        _ = workspace_id
        source = os.environ if env is None else env
        raw_cred = _resolve_env_ref(binding, source, "GOOGLE_SHEETS_BEARER")
        if not raw_cred:
            raise RuntimeError("Google Sheets credential env var is not set on this host")

        raw_ref = (binding.external_account_ref or "").strip()
        if not raw_ref:
            raise RuntimeError("Google Sheets binding requires external_account_ref '<spreadsheet_id>' or '<spreadsheet_id>!<range>'")
        if "!" in raw_ref:
            sheet_id, sheet_range = [p.strip() for p in raw_ref.split("!", 1)]
        else:
            sheet_id, sheet_range = raw_ref, str(binding.metadata.get("sheet_range") or DEFAULT_SHEETS_RANGE).strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", sheet_id):
            raise RuntimeError("Google Sheets external_account_ref spreadsheet ID is invalid")

        base = _validate_https_base(source.get("GOOGLE_SHEETS_API_BASE") or DEFAULT_SHEETS_API_BASE, "GOOGLE_SHEETS_API_BASE")
        url = f"{base}/{quote(sheet_id, safe='')}/values/{quote(sheet_range, safe='!:A-Za-z0-9_-')}"
        headers: dict[str, str] = {"Accept": "application/json"}
        params: dict[str, str] = {}
        cred_val = raw_cred
        if raw_cred.startswith("query:"):
            cred_val = raw_cred.removeprefix("query:").strip()
            params["key"] = cred_val
        else:
            headers["Authorization"] = f"Bearer {raw_cred}"

        kw: dict[str, Any] = {"timeout": 20.0, "follow_redirects": False}
        if transport is not None:
            kw["transport"] = transport

        try:
            async with httpx.AsyncClient(**kw) as client:
                resp = await client.get(url, headers=headers, params=params)
        except httpx.HTTPError as exc:
            raise RuntimeError(_scrub(f"Google Sheets request failed: {exc}", raw_cred, cred_val)) from exc
        if resp.status_code != 200:
            raise RuntimeError(_scrub(f"Google Sheets API returned HTTP {resp.status_code}", raw_cred, cred_val))

        payload = resp.json()
        values = payload.get("values") if isinstance(payload, dict) else None
        if not isinstance(values, list) or len(values) < 2:
            return []

        bounded_match = _BOUNDED_A1_RANGE_RE.fullmatch(sheet_range)
        if bounded_match is not None:
            start_row = int(bounded_match.group(1))
            end_row = int(bounded_match.group(2))
            max_rows = max(1, end_row - start_row + 1)
            if len(values) >= max_rows:
                raise RuntimeError(
                    f"Google Sheets range '{sheet_range}' returned {len(values)} rows (filled row bound {max_rows}); "
                    "use an unbounded range such as 'Leads!A:J' to prevent truncated syncs."
                )

        window_start = start_at.replace(tzinfo=UTC) if start_at.tzinfo is None else start_at.astimezone(UTC)
        window_end = end_at.replace(tzinfo=UTC) if end_at.tzinfo is None else end_at.astimezone(UTC)
        header_row = [str(col).strip().lower().replace(" ", "_") for col in values[0]]
        records: list[dict[str, Any]] = []
        for raw_row in values[1:]:
            if not isinstance(raw_row, list) or not any(str(c).strip() for c in raw_row):
                continue
            row_map = {header_row[idx]: str(raw_row[idx]).strip() for idx in range(min(len(header_row), len(raw_row)))}
            raw_occ = row_map.get("occurred_at") or row_map.get("date") or None
            if raw_occ:
                try:
                    parsed_occ = datetime.fromisoformat(raw_occ.replace("Z", "+00:00"))
                    parsed_occ = parsed_occ.replace(tzinfo=UTC) if parsed_occ.tzinfo is None else parsed_occ.astimezone(UTC)
                    if parsed_occ < window_start or parsed_occ > window_end:
                        continue
                except ValueError:
                    # Leave unparseable dates in the batch so sync_connector quarantines them honestly.
                    pass
            records.append(
                {
                    "lead_name": row_map.get("lead_name") or row_map.get("name") or "",
                    "lead_type": row_map.get("lead_type") or row_map.get("type") or "",
                    "channel": row_map.get("channel") or row_map.get("source") or "google_sheets",
                    "campaign_name": row_map.get("campaign_name") or row_map.get("campaign") or "",
                    "external_lead_id": row_map.get("external_lead_id") or row_map.get("lead_id") or None,
                    "canonical_lead_id": row_map.get("canonical_lead_id") or None,
                    "match_status": row_map.get("match_status") or "pending_verification",
                    "match_confidence": row_map.get("match_confidence") or "unverified",
                    "occurred_at": raw_occ,
                    "notes": row_map.get("notes") or "",
                }
            )
        return records

    return _fetch
