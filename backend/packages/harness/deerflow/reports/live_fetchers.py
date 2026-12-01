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
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from deerflow.reports.connectors import ConnectorBindingContext, LiveLeadFetcher

_ENV_REF_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
_SAFE_ACCOUNT_REF_RE = re.compile(r"^[A-Za-z0-9._:@/-]{1,200}$")
_SCRUB_RE = re.compile(r"(Bearer\s+[\w.~+/=-]{6,}|Basic\s+[\w+/=]{6,}|[?&]key=[^&\s]+)", re.IGNORECASE)

DEFAULT_WHATCONVERTS_BASE = "https://app.whatconverts.com/api/v1"
DEFAULT_SHEETS_API_BASE = "https://sheets.googleapis.com/v4/spreadsheets"
REPORTS_WORKSPACE_CONNECTORS_ENV = "REPORTS_WORKSPACE_CONNECTORS"
MAX_WHATCONVERTS_PAGES = 40
DEFAULT_SHEETS_RANGE = "Leads!A:J"


_A1_CELL_REF_RE = re.compile(r"^\$?[A-Za-z]{1,3}\$?\d+$")
_ROW_ONLY_REF_RE = re.compile(r"^\d+$")


def _is_unbounded_sheet_range(sheet_range: str) -> bool:
    """Allow only unbounded column ranges (e.g. 'Leads!A:J') or bare sheet names (e.g. 'Sheet1')."""
    cleaned = (sheet_range or "").strip()
    if not cleaned:
        return False
    if "!" not in cleaned and ":" not in cleaned:
        if cleaned.startswith("'") and cleaned.endswith("'") and len(cleaned) >= 3:
            return True
        return not _A1_CELL_REF_RE.fullmatch(cleaned) and not _ROW_ONLY_REF_RE.fullmatch(cleaned)
    cell_part = cleaned.rsplit("!", 1)[-1].strip()
    if ":" not in cell_part:
        return False
    left, right = [p.strip() for p in cell_part.split(":", 1)]
    return bool(re.fullmatch(r"[A-Za-z]+", left) and re.fullmatch(r"[A-Za-z]+", right))


def validate_credential_ref_name(raw: str | None) -> str | None:
    """Ensure credential_ref is an uppercase env-var reference name, never a raw secret value."""
    if raw is None or not raw.strip():
        return None
    cleaned = raw.strip()
    if not _ENV_REF_RE.fullmatch(cleaned):
        raise ValueError("credential_ref must be an uppercase environment variable name (e.g. WHATCONVERTS_CREDS_ACME)")
    return cleaned


def parse_workspace_connector_bindings(env: Mapping[str, str] | None = None) -> dict[str, dict[str, dict[str, str]]]:
    """Parse operator-controlled ``REPORTS_WORKSPACE_CONNECTORS`` JSON map.

    Expected shape::

        {
          "<workspace_id>": {
            "whatconverts": {"external_account_ref": "acct-1", "credential_ref": "WC_CREDS_WS1"},
            "google_sheets": {"external_account_ref": "<sheetId>!Leads!A:J", "credential_ref": "SHEETS_BEARER_WS1"}
          }
        }
    """
    source = os.environ if env is None else env
    raw = (source.get(REPORTS_WORKSPACE_CONNECTORS_ENV) or "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{REPORTS_WORKSPACE_CONNECTORS_ENV} must be valid JSON") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"{REPORTS_WORKSPACE_CONNECTORS_ENV} must be a JSON object")
    normalized: dict[str, dict[str, dict[str, str]]] = {}
    for ws_id, raw_conns in parsed.items():
        ws_key = str(ws_id or "").strip()
        if not ws_key or not isinstance(raw_conns, dict):
            continue
        conn_map: dict[str, dict[str, str]] = {}
        for conn_key, raw_cfg in raw_conns.items():
            ck = str(conn_key or "").strip()
            if not ck or not isinstance(raw_cfg, dict):
                continue
            ext_ref = str(raw_cfg.get("external_account_ref") or "").strip()
            cred_ref = str(raw_cfg.get("credential_ref") or "").strip()
            if ext_ref and cred_ref:
                conn_map[ck] = {"external_account_ref": ext_ref, "credential_ref": cred_ref}
        if conn_map:
            normalized[ws_key] = conn_map
    return normalized


def authorize_workspace_connector_binding(
    workspace_id: str,
    connector_key: str,
    *,
    external_account_ref: str | None,
    credential_ref: str | None,
    env: Mapping[str, str] | None = None,
) -> tuple[str, str]:
    """Verify ``(workspace_id, connector_key, external_account_ref, credential_ref)`` against operator policy.

    Fails closed (raises ``PermissionError``) whenever the workspace lacks an explicit
    operator binding in ``REPORTS_WORKSPACE_CONNECTORS`` or the account/credential refs
    do not match the authorized workspace-scoped values.
    """
    ws_id = (workspace_id or "").strip()
    if not ws_id:
        raise PermissionError("Workspace ID is required to authorize a reporting connector")
    try:
        bindings = parse_workspace_connector_bindings(env)
    except ValueError as exc:
        raise PermissionError(str(exc)) from exc
    ws_map = bindings.get(ws_id)
    allowed = ws_map.get(connector_key) if ws_map else None
    if not allowed:
        raise PermissionError(
            f"Connector {connector_key!r} is not authorized for workspace {ws_id!r} in {REPORTS_WORKSPACE_CONNECTORS_ENV}"
        )
    req_acct = (external_account_ref or "").strip()
    req_cred = validate_credential_ref_name(credential_ref)
    auth_acct = allowed["external_account_ref"]
    auth_cred = validate_credential_ref_name(allowed["credential_ref"])
    if not req_acct or req_acct != auth_acct:
        raise PermissionError(f"external_account_ref is not authorized for workspace {ws_id!r} connector {connector_key!r}")
    if not req_cred or not auth_cred or req_cred != auth_cred:
        raise PermissionError(f"credential_ref is not authorized for workspace {ws_id!r} connector {connector_key!r}")
    return auth_acct, auth_cred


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


def _resolve_env_ref(cred_ref: str, env: Mapping[str, str]) -> str:
    ref_name = (cred_ref or "").strip()
    if not _ENV_REF_RE.fullmatch(ref_name):
        raise RuntimeError("Invalid credential_ref format")
    return (env.get(ref_name) or "").strip()


def _map_whatconverts_type(raw_type: Any) -> str | None:
    norm = str(raw_type or "").strip().lower()
    if norm in {"web form", "web_form", "form"}:
        return "form"
    if norm in {"phone call", "phone_call", "call"}:
        return "call"
    if norm in {"appointment", "booking", "consultation", "scheduled_appointment"}:
        return "appointment"
    return None


_SHEETS_EPOCH = datetime(1899, 12, 30, tzinfo=UTC)


def _parse_sheet_timestamp(raw: Any) -> datetime | None:
    """Parse Google Sheets serial numbers, ISO-8601 strings, or MM/DD/YYYY dates into UTC."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        if raw <= 0 or raw > 2958465:
            return None
        return _SHEETS_EPOCH + timedelta(days=float(raw))
    text = str(raw).strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    except ValueError:
        pass
    for fmt in ("%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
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
        source = os.environ if env is None else env
        try:
            acct_ref, cred_ref = authorize_workspace_connector_binding(
                workspace_id,
                "whatconverts",
                external_account_ref=binding.external_account_ref,
                credential_ref=binding.credential_ref,
                env=source,
            )
        except (PermissionError, ValueError) as exc:
            raise RuntimeError(str(exc)) from exc
        if not _SAFE_ACCOUNT_REF_RE.fullmatch(acct_ref):
            raise RuntimeError("WhatConverts external_account_ref format is invalid")

        raw_cred = _resolve_env_ref(cred_ref, source)
        if not raw_cred:
            raise RuntimeError("WhatConverts workspace credential env var is not set on this host")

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
        per_page = 250
        window_start = start_at.replace(tzinfo=UTC) if start_at.tzinfo is None else start_at.astimezone(UTC)
        window_end = end_at.replace(tzinfo=UTC) if end_at.tzinfo is None else end_at.astimezone(UTC)
        # Round end_date UP to the next whole second when microseconds are present so leads in the
        # final fractional second (e.g. 23:59:59.999999) are never omitted; out-of-window rows are
        # filtered locally against exact [window_start, window_end].
        query_end = window_end.replace(microsecond=0) + timedelta(seconds=1) if window_end.microsecond > 0 else window_end
        params: dict[str, Any] = {
            "start_date": window_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end_date": query_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "leads_per_page": per_page,
            "page_number": 1,
            "account_id": acct_ref,
        }

        kw: dict[str, Any] = {"timeout": 20.0, "follow_redirects": False}
        if transport is not None:
            kw["transport"] = transport

        records: list[dict[str, Any]] = []
        expected_total_pages: int | None = None
        try:
            async with httpx.AsyncClient(**kw) as client:
                page = 1
                while True:
                    params["page_number"] = page
                    resp = await client.get(f"{base}/leads", headers=headers, params=params)
                    if resp.status_code != 200:
                        raise RuntimeError(_scrub(f"WhatConverts API returned HTTP {resp.status_code}", wc_token, wc_pass))
                    try:
                        payload = resp.json()
                    except Exception as exc:
                        raise RuntimeError("WhatConverts API returned invalid JSON") from exc
                    if not isinstance(payload, dict):
                        raise RuntimeError("WhatConverts API returned malformed JSON object")
                    if "leads" not in payload or not isinstance(payload["leads"], list):
                        raise RuntimeError("WhatConverts API response missing 'leads' list")
                    raw_leads = payload["leads"]

                    resp_page = payload.get("page_number")
                    if resp_page is not None:
                        if isinstance(resp_page, bool) or not str(resp_page).isdigit() or int(resp_page) != page:
                            raise RuntimeError(f"WhatConverts API returned unexpected page_number {resp_page!r} for page {page}")

                    raw_total_pages = payload.get("total_pages")
                    if raw_total_pages is None or isinstance(raw_total_pages, bool):
                        raise RuntimeError("WhatConverts API response missing required integer 'total_pages' pagination metadata")
                    try:
                        reported_total_pages = int(raw_total_pages)
                    except (TypeError, ValueError) as exc:
                        raise RuntimeError("WhatConverts API returned non-integer total_pages") from exc
                    if reported_total_pages < 0:
                        raise RuntimeError("WhatConverts API returned negative total_pages")

                    expected_total_pages = reported_total_pages if expected_total_pages is None else max(expected_total_pages, reported_total_pages)
                    if expected_total_pages > MAX_WHATCONVERTS_PAGES:
                        raise RuntimeError(
                            f"WhatConverts feed spans {expected_total_pages} pages (exceeds safety cap {MAX_WHATCONVERTS_PAGES}); "
                            "refusing truncated sync."
                        )

                    if not raw_leads:
                        if expected_total_pages > 1 or page > 1:
                            raise RuntimeError(
                                f"WhatConverts page {page} of {expected_total_pages} returned empty leads list; refusing incomplete sync."
                            )
                        break

                    for item in raw_leads:
                        if not isinstance(item, dict):
                            raise RuntimeError("WhatConverts API returned malformed non-object lead entry")
                        if item.get("spam") is True or item.get("duplicate") is True:
                            continue
                        mapped_type = _map_whatconverts_type(item.get("lead_type"))
                        lead_name = str(item.get("contact_name") or item.get("lead_name") or item.get("contact_company_name") or "").strip()
                        if not lead_name:
                            lead_name = f"Lead #{item.get('lead_id') or 'unknown'}"
                        raw_created = item.get("date_created")
                        if isinstance(raw_created, str) and raw_created.strip():
                            try:
                                created_dt = datetime.fromisoformat(raw_created.strip().replace("Z", "+00:00"))
                                created_dt = created_dt.replace(tzinfo=UTC) if created_dt.tzinfo is None else created_dt.astimezone(UTC)
                                if created_dt < window_start or created_dt > window_end:
                                    continue
                            except ValueError:
                                pass
                        ext_lead_id = str(item.get("lead_id") or "").strip()[:128] or None
                        records.append(
                            {
                                "lead_name": lead_name[:255],
                                # Preserve unrecognized lead_type values so sync_connector quarantines them
                                # and marks coverage incomplete instead of silently omitting them.
                                "lead_type": mapped_type if mapped_type is not None else str(item.get("lead_type") or ""),
                                "channel": str(item.get("lead_source") or item.get("lead_medium") or "whatconverts").strip()[:64],
                                "campaign_name": str(item.get("lead_campaign") or "").strip()[:255],
                                "external_lead_id": ext_lead_id,
                                "canonical_lead_id": f"whatconverts:{ext_lead_id}" if ext_lead_id else None,
                                # WhatConverts quotable status is not named-lead match-back evidence; keep pending until reconciled.
                                "match_status": "pending_verification",
                                "match_confidence": "unverified",
                                "occurred_at": item.get("date_created"),
                                "notes": str(item.get("lead_analysis") or item.get("notes") or "").strip()[:500],
                            }
                        )
                    if page >= expected_total_pages:
                        break
                    page += 1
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
        source = os.environ if env is None else env
        try:
            raw_ref, cred_ref = authorize_workspace_connector_binding(
                workspace_id,
                "google_sheets",
                external_account_ref=binding.external_account_ref,
                credential_ref=binding.credential_ref,
                env=source,
            )
        except (PermissionError, ValueError) as exc:
            raise RuntimeError(str(exc)) from exc

        raw_cred = _resolve_env_ref(cred_ref, source)
        if not raw_cred:
            raise RuntimeError("Google Sheets workspace credential env var is not set on this host")

        if "!" in raw_ref:
            sheet_id, sheet_range = [p.strip() for p in raw_ref.split("!", 1)]
        else:
            sheet_id, sheet_range = raw_ref, DEFAULT_SHEETS_RANGE
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", sheet_id):
            raise RuntimeError("Google Sheets external_account_ref spreadsheet ID is invalid")
        if not _is_unbounded_sheet_range(sheet_range):
            raise RuntimeError(
                f"Google Sheets range '{sheet_range}' must be an unbounded column range (e.g. 'Leads!A:J') "
                "to prevent truncated syncs."
            )

        base = _validate_https_base(source.get("GOOGLE_SHEETS_API_BASE") or DEFAULT_SHEETS_API_BASE, "GOOGLE_SHEETS_API_BASE")
        url = f"{base}/{quote(sheet_id, safe='')}/values/{quote(sheet_range, safe='!:A-Za-z0-9_-')}"
        headers: dict[str, str] = {"Accept": "application/json"}
        params: dict[str, str] = {
            "valueRenderOption": "UNFORMATTED_VALUE",
            "dateTimeRenderOption": "SERIAL_NUMBER",
        }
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

        try:
            payload = resp.json()
        except Exception as exc:
            raise RuntimeError("Google Sheets API returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise RuntimeError("Google Sheets API returned malformed JSON object")
        if "values" not in payload:
            raise RuntimeError("Google Sheets tab returned no header row; cannot verify lead-log schema")
        values = payload["values"]
        if not isinstance(values, list) or len(values) < 1 or not isinstance(values[0], list):
            raise RuntimeError("Google Sheets API returned missing or invalid header row")

        header_row = [str(col).strip().lower().replace(" ", "_") for col in values[0]]
        header_set = {col for col in header_row if col}
        if not (
            (header_set & {"lead_name", "name"})
            and (header_set & {"lead_type", "type"})
            and (header_set & {"occurred_at", "date"})
        ):
            raise RuntimeError(
                "Google Sheets header row is missing required lead columns (lead_name/name, lead_type/type, occurred_at/date)"
            )

        if len(values) < 2:
            return []

        window_start = start_at.replace(tzinfo=UTC) if start_at.tzinfo is None else start_at.astimezone(UTC)
        window_end = end_at.replace(tzinfo=UTC) if end_at.tzinfo is None else end_at.astimezone(UTC)
        records: list[dict[str, Any]] = []
        for raw_row in values[1:]:
            if not isinstance(raw_row, list) or not any(str(c).strip() for c in raw_row if c is not None):
                continue
            raw_map = {header_row[idx]: raw_row[idx] for idx in range(min(len(header_row), len(raw_row)))}
            row_map = {k: (str(v).strip() if v is not None else "") for k, v in raw_map.items()}
            raw_occ_cell = raw_map.get("occurred_at") if raw_map.get("occurred_at") not in (None, "") else raw_map.get("date")
            parsed_occ = _parse_sheet_timestamp(raw_occ_cell)
            if parsed_occ is not None:
                if parsed_occ < window_start or parsed_occ > window_end:
                    continue
                occ_iso: str | None = parsed_occ.isoformat()
            else:
                # Leave unparseable or missing dates in the batch so sync_connector quarantines them honestly.
                occ_iso = str(raw_occ_cell).strip() if raw_occ_cell is not None and str(raw_occ_cell).strip() else None
            wc_ref = (row_map.get("whatconverts_lead_id") or "").strip()
            canon_ref = (row_map.get("canonical_lead_id") or "").strip() or (f"whatconverts:{wc_ref}" if wc_ref else None)
            records.append(
                {
                    "lead_name": row_map.get("lead_name") or row_map.get("name") or "",
                    "lead_type": row_map.get("lead_type") or row_map.get("type") or "",
                    "channel": row_map.get("channel") or row_map.get("source") or "google_sheets",
                    "campaign_name": row_map.get("campaign_name") or row_map.get("campaign") or "",
                    "external_lead_id": row_map.get("external_lead_id") or row_map.get("lead_id") or None,
                    "canonical_lead_id": canon_ref,
                    "match_status": row_map.get("match_status") or "pending_verification",
                    "match_confidence": row_map.get("match_confidence") or "unverified",
                    "occurred_at": occ_iso,
                    "notes": row_map.get("notes") or "",
                }
            )
        return records

    return _fetch
