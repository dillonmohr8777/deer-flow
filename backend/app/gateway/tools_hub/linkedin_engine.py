"""LinkedIn Developer API v2 + We-Connect.io replacement outreach engine.

Enforces contract invariants:
- U2: strict per-owner isolation via owner_scope
- U3: Fernet encrypted client_secret / access_token / refresh_token, zero plaintext leakage
- U4: hardcoded HTTPS LinkedIn origins only (no caller-controlled URLs)
- U5: hard <= 300-char connection requests (held, never truncated), finite delay_days 0..90,
      daily_cap 1..50, revision bump supersedes staged drafts, <= 1 active intent per
      (campaign_id, prospect_id, step_order), irreversible replied/opted_out suppression,
      delivery_unknown reconciliation lock, accepted rejected on unsent requests
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import secrets
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx

from app.gateway.tools_hub.store import ToolsError, ToolsHubStore, utc_now_iso

LINKEDIN_AUTH_URL = "https://www.linkedin.com/oauth/v2/authorization"
LINKEDIN_TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"
LINKEDIN_USERINFO_URL = "https://api.linkedin.com/v2/userinfo"
LINKEDIN_POSTS_URL = "https://api.linkedin.com/rest/posts"

LINKEDIN_API_VERSION = "202601"
LINKEDIN_RESTLI_PROTOCOL_VERSION = "2.0.0"

DEFAULT_LINKEDIN_SCOPES = ["openid", "profile", "email", "w_member_social"]
CONNECTION_REQUEST_MAX_CHARS = 300
POST_MAX_CHARS = 3000
WE_CONNECT_SEAT_PRICE_USD = 79
OAUTH_STATE_TTL_SECONDS = 600

VALID_ACTION_TYPES = (
    "connection_request",
    "follow_up_dm",
    "inmail",
    "profile_visit",
    "post_like",
    "endorse",
    "ghl_workflow",
)
VALID_VISIBILITIES = ("PUBLIC", "CONNECTIONS")
VALID_CAMPAIGN_STATUSES = ("draft", "active", "paused", "completed", "archived")
VALID_OUTCOMES = (
    "approved",
    "sent",
    "accepted",
    "replied",
    "opted_out",
    "not_sent",
    "delivery_unknown",
    "skipped",
)

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_SCOPE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_SPINTAX_RE = re.compile(r"\{\{([^{}]+)\}\}")
_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)(?:\|([^{}]*))?\}")

_NAMESPACE = "linkedin"


def _require_int_in_range(value: Any, field: str, low: int, high: int, code: str) -> int:
    if isinstance(value, bool):
        raise ToolsError(code, f"{field} must be an integer between {low} and {high}", 422)
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise ToolsError(code, f"{field} must be a finite integer between {low} and {high}", 422)
        value = int(value)
    if not isinstance(value, int):
        try:
            parsed = int(str(value).strip())
        except (TypeError, ValueError) as exc:
            raise ToolsError(code, f"{field} must be an integer between {low} and {high}", 422) from exc
        value = parsed
    if value < low or value > high:
        raise ToolsError(code, f"{field} must be between {low} and {high}", 422)
    return value


def _normalize_linkedin_url(raw_url: str) -> str:
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return ""
    if not cleaned.startswith(("http://", "https://")):
        if "linkedin.com" in cleaned.lower():
            cleaned = "https://" + cleaned.lstrip("/")
        else:
            return ""
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    host = parsed.netloc.lower()
    if host == "linkedin.com":
        host = "www.linkedin.com"
    path = parsed.path.rstrip("/").lower()
    return f"https://{host}{path}"


def _sanitize_profile_url(raw_url: str) -> str:
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return ""
    if not cleaned.startswith(("http://", "https://")):
        if "linkedin.com" in cleaned.lower():
            cleaned = "https://" + cleaned.lstrip("/")
        else:
            return ""
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    return cleaned


def _normalize_email(raw_email: str) -> str:
    return (raw_email or "").strip().lower()


def _parse_iso_utc(raw: str) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def _render_template(template: str, prospect: dict[str, Any], seed_key: str) -> str:
    text = template or ""

    # 1. Resolve deterministic spintax {{option1|option2|...}}
    occurrence = 0

    def _pick_spintax(match: re.Match[str]) -> str:
        nonlocal occurrence
        options = [opt for opt in match.group(1).split("|")]
        if not options:
            return ""
        digest = hashlib.sha256(f"{seed_key}:spin:{occurrence}".encode()).digest()
        idx = int.from_bytes(digest[:4], "big") % len(options)
        occurrence += 1
        return options[idx]

    text = _SPINTAX_RE.sub(_pick_spintax, text)

    # 2. Resolve {field} and {field|fallback} placeholders
    first_name = str(prospect.get("first_name") or "").strip()
    last_name = str(prospect.get("last_name") or "").strip()
    full_name = str(prospect.get("full_name") or "").strip()
    if not first_name and full_name:
        first_name = full_name.split()[0]
    if not full_name and (first_name or last_name):
        full_name = f"{first_name} {last_name}".strip()

    values: dict[str, str] = {
        "first_name": first_name,
        "last_name": last_name,
        "full_name": full_name,
        "company": str(prospect.get("company") or "").strip(),
        "title": str(prospect.get("title") or "").strip(),
        "city": str(prospect.get("city") or "").strip(),
        "state": str(prospect.get("state") or "").strip(),
        "email": str(prospect.get("email") or "").strip(),
        "linkedin_url": str(prospect.get("linkedin_url") or "").strip(),
    }

    def _replace_placeholder(match: re.Match[str]) -> str:
        key = match.group(1)
        fallback = match.group(2) if match.group(2) is not None else ""
        val = values.get(key, "")
        return val if val else fallback

    text = _PLACEHOLDER_RE.sub(_replace_placeholder, text)
    cleaned_lines = [re.sub(r"[ \t]{2,}", " ", line).strip() for line in text.splitlines()]
    return "\n".join(cleaned_lines).strip()


def _validate_steps(raw_steps: Any) -> list[dict[str, Any]]:
    if raw_steps is None:
        return []
    if not isinstance(raw_steps, list):
        raise ToolsError("invalid_steps", "steps must be a list", 422)
    normalized: list[dict[str, Any]] = []
    seen_orders: set[int] = set()
    for idx, step in enumerate(raw_steps, start=1):
        if not isinstance(step, dict):
            raise ToolsError("invalid_steps", f"Step #{idx} must be an object", 422)
        action_type = str(step.get("action_type") or "").strip()
        if action_type not in VALID_ACTION_TYPES:
            raise ToolsError(
                "invalid_action_type",
                f"Step #{idx} action_type must be one of: {', '.join(VALID_ACTION_TYPES)}",
                422,
            )
        step_order_raw = step.get("step_order", idx)
        step_order = _require_int_in_range(step_order_raw, "step_order", 1, 100, "invalid_step_order")
        if step_order in seen_orders:
            raise ToolsError("duplicate_step_order", f"Duplicate step_order {step_order}", 422)
        seen_orders.add(step_order)

        delay_days = _require_int_in_range(
            step.get("delay_days", 0),
            "delay_days",
            0,
            90,
            "invalid_delay_days",
        )
        template = str(step.get("template") or "")
        if len(template) > POST_MAX_CHARS:
            raise ToolsError("template_too_long", f"Step #{idx} template exceeds {POST_MAX_CHARS} characters", 422)
        subject = str(step.get("subject") or "").strip()
        ghl_workflow_id = str(step.get("ghl_workflow_id") or "").strip()
        if ghl_workflow_id and not _SAFE_ID_RE.match(ghl_workflow_id):
            raise ToolsError("invalid_workflow_id", "ghl_workflow_id contains invalid characters", 422)
        label = str(step.get("label") or action_type.replace("_", " ").title()).strip()
        normalized.append(
            {
                "step_order": step_order,
                "action_type": action_type,
                "delay_days": delay_days,
                "template": template,
                "subject": subject,
                "ghl_workflow_id": ghl_workflow_id,
                "label": label,
            }
        )
    normalized.sort(key=lambda s: int(s["step_order"]))
    return normalized


class LinkedInEngine:
    """LinkedIn Developer API v2 + safe multi-step outreach sequence engine."""

    def __init__(self, store: ToolsHubStore, http_client: httpx.AsyncClient | None = None) -> None:
        self.store = store
        self._http_client = http_client

    @asynccontextmanager
    async def _client(self):
        if self._http_client is not None:
            yield self._http_client
            return
        async with httpx.AsyncClient(timeout=20.0) as client:
            yield client

    def _get_config_kv(self, owner_scope: str) -> dict[str, Any]:
        cfg = self.store.get_kv(owner_scope, _NAMESPACE, "config") or {}
        scopes = cfg.get("scopes")
        if not isinstance(scopes, list) or not scopes:
            scopes = list(DEFAULT_LINKEDIN_SCOPES)
        return {
            "client_id": str(cfg.get("client_id") or "").strip(),
            "scopes": scopes,
            "daily_cap": int(cfg.get("daily_cap", 20)),
            "quiet_hours_start": int(cfg.get("quiet_hours_start", 20)),
            "quiet_hours_end": int(cfg.get("quiet_hours_end", 8)),
            "timezone": str(cfg.get("timezone") or "America/New_York"),
            "seats_replaced": int(cfg.get("seats_replaced", 1)),
        }

    def _redirect_uri(self, base_url: str) -> str:
        clean_base = (base_url or "http://localhost:8001").rstrip("/")
        return f"{clean_base}/api/tools/linkedin/callback"

    def get_status(self, owner_scope: str, base_url: str) -> dict[str, Any]:
        cfg = self._get_config_kv(owner_scope)
        profile = self.store.get_kv(owner_scope, _NAMESPACE, "profile")
        client_secret = self.store.get_secret(owner_scope, _NAMESPACE, "client_secret")
        access_token = self.store.get_secret(owner_scope, _NAMESPACE, "access_token")
        refresh_token = self.store.get_secret(owner_scope, _NAMESPACE, "refresh_token")

        seats_replaced = max(1, int(cfg["seats_replaced"]))
        monthly_savings = seats_replaced * WE_CONNECT_SEAT_PRICE_USD
        configured = bool(cfg["client_id"] and client_secret)
        connected = bool(access_token)

        return {
            "configured": configured,
            "connected": connected,
            "client_id": cfg["client_id"] or None,
            "client_secret_configured": bool(client_secret),
            "client_secret_masked": self.store.mask_secret(client_secret),
            "has_client_secret": bool(client_secret),
            "access_token_masked": self.store.mask_secret(access_token),
            "has_access_token": bool(access_token),
            "has_refresh_token": bool(refresh_token),
            "redirect_uri": self._redirect_uri(base_url),
            "scopes": list(cfg["scopes"]),
            "daily_cap": cfg["daily_cap"],
            "quiet_hours_start": cfg["quiet_hours_start"],
            "quiet_hours_end": cfg["quiet_hours_end"],
            "timezone": cfg["timezone"],
            "seats_replaced": seats_replaced,
            "monthly_savings_usd": monthly_savings,
            "we_connect_seat_price_usd": WE_CONNECT_SEAT_PRICE_USD,
            "we_connect_monthly_savings_usd": monthly_savings,
            "we_connect_annual_savings_usd": monthly_savings * 12,
            "api_version": LINKEDIN_API_VERSION,
            "member_urn": str(profile.get("person_urn") or "") or None if profile else None,
            "profile_name": str(profile.get("name") or "") or None if profile else None,
            "profile_email": str(profile.get("email") or "") or None if profile else None,
            "profile_picture": str(profile.get("picture") or "") or None if profile else None,
            "token_expires_at": str(profile.get("token_expires_at") or "") or None if profile else None,
            "last_verified_at": str(profile.get("verified_at") or "") or None if profile else None,
            "profile": profile,
            "metrics": self.get_metrics(owner_scope),
        }

    def update_config(self, owner_scope: str, payload: dict[str, Any], base_url: str) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ToolsError("invalid_payload", "Config payload must be a JSON object", 422)
        cfg = self._get_config_kv(owner_scope)

        if "client_id" in payload and payload["client_id"] is not None:
            cfg["client_id"] = str(payload["client_id"]).strip()

        if "scopes" in payload and payload["scopes"] is not None:
            raw_scopes = payload["scopes"]
            if isinstance(raw_scopes, str):
                raw_scopes = [s for s in raw_scopes.replace(",", " ").split() if s]
            if not isinstance(raw_scopes, list) or not raw_scopes:
                raise ToolsError("invalid_scopes", "scopes must be a non-empty list of scope strings", 422)
            cleaned_scopes: list[str] = []
            for item in raw_scopes:
                token = str(item).strip()
                if not _SCOPE_TOKEN_RE.match(token):
                    raise ToolsError("invalid_scopes", f"Invalid LinkedIn scope token: {token}", 422)
                if token not in cleaned_scopes:
                    cleaned_scopes.append(token)
            cfg["scopes"] = cleaned_scopes

        if "daily_cap" in payload and payload["daily_cap"] is not None:
            cfg["daily_cap"] = _require_int_in_range(payload["daily_cap"], "daily_cap", 1, 50, "invalid_daily_cap")

        if "quiet_hours_start" in payload and payload["quiet_hours_start"] is not None:
            cfg["quiet_hours_start"] = _require_int_in_range(
                payload["quiet_hours_start"], "quiet_hours_start", 0, 23, "invalid_quiet_hours"
            )

        if "quiet_hours_end" in payload and payload["quiet_hours_end"] is not None:
            cfg["quiet_hours_end"] = _require_int_in_range(
                payload["quiet_hours_end"], "quiet_hours_end", 0, 23, "invalid_quiet_hours"
            )

        if "timezone" in payload and payload["timezone"] is not None:
            tz = str(payload["timezone"]).strip()
            if tz:
                cfg["timezone"] = tz[:64]

        if "seats_replaced" in payload and payload["seats_replaced"] is not None:
            cfg["seats_replaced"] = _require_int_in_range(
                payload["seats_replaced"], "seats_replaced", 1, 500, "invalid_seats_replaced"
            )

        self.store.set_kv(owner_scope, _NAMESPACE, "config", cfg)

        if payload.get("clear_client_secret"):
            self.store.set_secret(owner_scope, _NAMESPACE, "client_secret", None)
        elif "client_secret" in payload and payload["client_secret"] is not None:
            secret_val = str(payload["client_secret"]).strip()
            if secret_val and "••••" not in secret_val:
                self.store.set_secret(owner_scope, _NAMESPACE, "client_secret", secret_val)

        if "access_token" in payload and payload["access_token"] is not None:
            token_val = str(payload["access_token"]).strip()
            if token_val and "••••" not in token_val:
                self.store.set_secret(owner_scope, _NAMESPACE, "access_token", token_val)

        if "refresh_token" in payload and payload["refresh_token"] is not None:
            refresh_val = str(payload["refresh_token"]).strip()
            if refresh_val and "••••" not in refresh_val:
                self.store.set_secret(owner_scope, _NAMESPACE, "refresh_token", refresh_val)

        self.store.audit(
            owner_scope,
            _NAMESPACE,
            "update_config",
            {
                "has_client_id": bool(cfg["client_id"]),
                "daily_cap": cfg["daily_cap"],
                "seats_replaced": cfg["seats_replaced"],
            },
        )
        return self.get_status(owner_scope, base_url)

    def start_oauth(self, owner_scope: str, base_url: str) -> dict[str, Any]:
        cfg = self._get_config_kv(owner_scope)
        client_secret = self.store.get_secret(owner_scope, _NAMESPACE, "client_secret")
        if not cfg["client_id"] or not client_secret:
            raise ToolsError(
                "linkedin_not_configured",
                "Save your LinkedIn Client ID and Client Secret before starting OAuth",
                400,
            )

        state = secrets.token_urlsafe(32)
        # LinkedIn's confidential OAuth 2.0 token endpoint rejects PKCE
        # code_challenge/code_verifier when client_secret is used (HTTP 401).
        # Keep empty code_verifier for schema compatibility while enforcing
        # single-use, owner-bound, TTL-limited CSRF state.
        code_verifier = ""
        redirect_uri = self._redirect_uri(base_url)
        expires_at = (
            (datetime.now(UTC) + timedelta(seconds=OAUTH_STATE_TTL_SECONDS))
            .replace(microsecond=0)
            .isoformat()
            .replace("+00:00", "Z")
        )

        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT INTO linkedin_oauth_states
                    (state, owner_scope, code_verifier, redirect_uri, expires_at, used)
                VALUES (?, ?, ?, ?, ?, 0)
                """,
                (state, owner_scope, code_verifier, redirect_uri, expires_at),
            )

        params = {
            "response_type": "code",
            "client_id": cfg["client_id"],
            "redirect_uri": redirect_uri,
            "state": state,
            "scope": " ".join(cfg["scopes"]),
        }
        authorization_url = f"{LINKEDIN_AUTH_URL}?{urlencode(params)}"
        self.store.audit(owner_scope, _NAMESPACE, "oauth_start", {"redirect_uri": redirect_uri})
        return {
            "authorization_url": authorization_url,
            "state": state,
            "redirect_uri": redirect_uri,
            "scopes": list(cfg["scopes"]),
            "expires_at": expires_at,
        }

    async def handle_callback(self, owner_scope: str, code: str, state: str) -> dict[str, Any]:
        clean_code = (code or "").strip()
        clean_state = (state or "").strip()
        if not clean_code or not clean_state:
            raise ToolsError("oauth_invalid_callback", "Missing OAuth code or state parameter", 400)

        with self.store.connect() as conn:
            row = conn.execute(
                """
                SELECT state, owner_scope, code_verifier, redirect_uri, expires_at, used
                FROM linkedin_oauth_states
                WHERE state = ?
                """,
                (clean_state,),
            ).fetchone()
            if row is None:
                raise ToolsError("oauth_state_invalid", "OAuth state is invalid or unknown", 400)
            if str(row["owner_scope"]) != owner_scope:
                raise ToolsError("oauth_state_owner_mismatch", "OAuth state does not belong to the active user", 403)
            if int(row["used"]) != 0:
                raise ToolsError("oauth_state_used", "OAuth state has already been consumed", 400)
            expires_dt = _parse_iso_utc(str(row["expires_at"]))
            if expires_dt is None or expires_dt < datetime.now(UTC):
                raise ToolsError("oauth_state_expired", "OAuth state has expired; start sign-in again", 400)
            cur = conn.execute(
                "UPDATE linkedin_oauth_states SET used = 1 WHERE state = ? AND used = 0",
                (clean_state,),
            )
            if cur.rowcount != 1:
                raise ToolsError("oauth_state_used", "OAuth state has already been consumed", 400)
            code_verifier = str(row["code_verifier"])
            redirect_uri = str(row["redirect_uri"])

        cfg = self._get_config_kv(owner_scope)
        client_secret = self.store.get_secret(owner_scope, _NAMESPACE, "client_secret")
        if not cfg["client_id"] or not client_secret:
            raise ToolsError("linkedin_not_configured", "LinkedIn Client ID and Client Secret are required", 400)

        token_payload = {
            "grant_type": "authorization_code",
            "code": clean_code,
            "redirect_uri": redirect_uri,
            "client_id": cfg["client_id"],
            "client_secret": client_secret,
        }
        if code_verifier:
            token_payload["code_verifier"] = code_verifier

        async with self._client() as client:
            try:
                resp = await client.post(
                    LINKEDIN_TOKEN_URL,
                    data=token_payload,
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
            except httpx.HTTPError as exc:
                raise ToolsError("linkedin_network_error", f"Could not reach LinkedIn OAuth token endpoint ({type(exc).__name__})", 502) from exc

            if resp.status_code < 200 or resp.status_code >= 300:
                raise ToolsError(
                    "linkedin_oauth_exchange_failed",
                    f"LinkedIn token exchange failed with HTTP {resp.status_code}",
                    502,
                )

            try:
                token_data = resp.json()
            except ValueError as exc:
                raise ToolsError("linkedin_oauth_exchange_failed", "LinkedIn returned invalid JSON for token exchange", 502) from exc

            access_token = str(token_data.get("access_token") or "").strip()
            if not access_token:
                raise ToolsError("linkedin_oauth_exchange_failed", "LinkedIn token response omitted access_token", 502)
            refresh_token = str(token_data.get("refresh_token") or "").strip() or None
            raw_expires = token_data.get("expires_in")
            default_ttl_seconds = 5184000
            max_ttl_seconds = 365 * 86400
            if raw_expires is None or isinstance(raw_expires, bool):
                expires_in = default_ttl_seconds
            else:
                try:
                    parsed_exp = float(raw_expires)
                    if not math.isfinite(parsed_exp) or parsed_exp < 60:
                        expires_in = default_ttl_seconds
                    else:
                        expires_in = min(int(parsed_exp), max_ttl_seconds)
                except (TypeError, ValueError, OverflowError):
                    expires_in = default_ttl_seconds
            raw_granted_scope = str(token_data.get("scope") or "").strip()
            granted_scopes = list(
                dict.fromkeys(
                    tok
                    for tok in re.split(r"[\s,]+", raw_granted_scope)
                    if tok and _SCOPE_TOKEN_RE.match(tok)
                )
            )
            if not granted_scopes:
                granted_scopes = list(cfg["scopes"])
            granted_scope = " ".join(granted_scopes)

            self.store.set_secret(owner_scope, _NAMESPACE, "access_token", access_token)
            if refresh_token:
                self.store.set_secret(owner_scope, _NAMESPACE, "refresh_token", refresh_token)

            now_iso = utc_now_iso()
            token_expires_at = (
                (datetime.now(UTC) + timedelta(seconds=max(60, expires_in)))
                .replace(microsecond=0)
                .isoformat()
                .replace("+00:00", "Z")
            )
            profile: dict[str, Any] = {
                "sub": "",
                "person_urn": "",
                "name": "",
                "email": "",
                "picture": "",
                "connected_at": now_iso,
                "verified_at": "",
                "token_expires_at": token_expires_at,
                "granted_scope": granted_scope,
            }

            try:
                info_resp = await client.get(
                    LINKEDIN_USERINFO_URL,
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if 200 <= info_resp.status_code < 300:
                    info = info_resp.json()
                    sub = str(info.get("sub") or "").strip()
                    profile.update(
                        {
                            "sub": sub,
                            "person_urn": f"urn:li:person:{sub}" if sub else "",
                            "name": str(info.get("name") or f"{info.get('given_name', '')} {info.get('family_name', '')}").strip(),
                            "email": str(info.get("email") or "").strip(),
                            "picture": str(info.get("picture") or "").strip(),
                            "verified_at": now_iso,
                        }
                    )
            except Exception:
                # Token exchange succeeded; userinfo can be re-verified via verify_connection.
                pass

        self.store.set_kv(owner_scope, _NAMESPACE, "profile", profile)
        self.store.audit(
            owner_scope,
            _NAMESPACE,
            "oauth_connected",
            {"has_person_urn": bool(profile.get("person_urn"))},
        )
        return {
            "connected": True,
            "access_token_masked": self.store.mask_secret(access_token),
            "token_expires_at": token_expires_at,
            "profile": profile,
        }

    async def verify_connection(self, owner_scope: str, base_url: str) -> dict[str, Any]:
        access_token = self.store.get_secret(owner_scope, _NAMESPACE, "access_token")
        if not access_token:
            raise ToolsError("linkedin_not_connected", "Connect LinkedIn OAuth before verifying", 400)

        async with self._client() as client:
            try:
                resp = await client.get(
                    LINKEDIN_USERINFO_URL,
                    headers={"Authorization": f"Bearer {access_token}"},
                )
            except httpx.HTTPError as exc:
                raise ToolsError("linkedin_network_error", f"Could not reach LinkedIn userinfo ({type(exc).__name__})", 502) from exc

        if resp.status_code in {401, 403}:
            raise ToolsError("linkedin_token_invalid", "LinkedIn rejected the stored access token", 401)
        if resp.status_code < 200 or resp.status_code >= 300:
            raise ToolsError("linkedin_verify_failed", f"LinkedIn userinfo failed with HTTP {resp.status_code}", 502)

        try:
            info = resp.json()
        except ValueError as exc:
            raise ToolsError("linkedin_verify_failed", "LinkedIn returned invalid JSON from userinfo", 502) from exc

        existing = self.store.get_kv(owner_scope, _NAMESPACE, "profile") or {}
        sub = str(info.get("sub") or existing.get("sub") or "").strip()
        now_iso = utc_now_iso()
        profile = {
            **existing,
            "sub": sub,
            "person_urn": f"urn:li:person:{sub}" if sub else str(existing.get("person_urn") or ""),
            "name": str(info.get("name") or f"{info.get('given_name', '')} {info.get('family_name', '')}").strip(),
            "email": str(info.get("email") or existing.get("email") or "").strip(),
            "picture": str(info.get("picture") or existing.get("picture") or "").strip(),
            "connected_at": str(existing.get("connected_at") or now_iso),
            "verified_at": now_iso,
        }
        self.store.set_kv(owner_scope, _NAMESPACE, "profile", profile)
        self.store.audit(owner_scope, _NAMESPACE, "verify_connection", {"verified": True})
        status = self.get_status(owner_scope, base_url)
        return {
            **status,
            "ok": True,
            "verified": True,
            "profile": profile,
            "status": status,
        }

    def disconnect(self, owner_scope: str) -> dict[str, Any]:
        self.store.set_secret(owner_scope, _NAMESPACE, "access_token", None)
        self.store.set_secret(owner_scope, _NAMESPACE, "refresh_token", None)
        self.store.delete_kv(owner_scope, _NAMESPACE, "profile")
        with self.store.connect() as conn:
            conn.execute("DELETE FROM linkedin_oauth_states WHERE owner_scope = ?", (owner_scope,))
        self.store.audit(owner_scope, _NAMESPACE, "disconnect", {"connected": False})
        return {"disconnected": True, "connected": False}

    async def publish_post(
        self,
        owner_scope: str,
        commentary: str,
        visibility: str = "PUBLIC",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        text = (commentary or "").strip()
        if not text:
            raise ToolsError("post_empty", "Post commentary cannot be empty", 422)
        if len(text) > POST_MAX_CHARS:
            raise ToolsError(
                "post_over_char_limit",
                f"LinkedIn posts cannot exceed {POST_MAX_CHARS} characters (got {len(text)})",
                422,
            )
        vis = (visibility or "PUBLIC").strip().upper()
        if vis not in VALID_VISIBILITIES:
            raise ToolsError("invalid_visibility", "visibility must be PUBLIC or CONNECTIONS", 422)

        profile = self.store.get_kv(owner_scope, _NAMESPACE, "profile") or {}
        person_urn = str(profile.get("person_urn") or "").strip()

        def _build_body(author_urn: str) -> dict[str, Any]:
            return {
                "author": author_urn,
                "commentary": text,
                "visibility": vis,
                "distribution": {
                    "feedDistribution": "MAIN_FEED",
                    "targetEntities": [],
                    "thirdPartyDistributionChannels": [],
                },
                "lifecycleState": "PUBLISHED",
                "isReshareDisabledByAuthor": False,
            }

        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "published": False,
                "post_urn": None,
                "id": None,
                "commentary": text,
                "char_count": len(text),
                "character_count": len(text),
                "max_chars": POST_MAX_CHARS,
                "visibility": vis,
                "payload": _build_body(person_urn or "urn:li:person:DRY_RUN"),
                "published_at": None,
            }

        access_token = self.store.get_secret(owner_scope, _NAMESPACE, "access_token")
        if not access_token:
            raise ToolsError("linkedin_not_connected", "Connect LinkedIn OAuth before publishing posts", 400)

        async with self._client() as client:
            if not person_urn:
                try:
                    info_resp = await client.get(
                        LINKEDIN_USERINFO_URL,
                        headers={"Authorization": f"Bearer {access_token}"},
                    )
                except httpx.HTTPError as exc:
                    raise ToolsError("linkedin_network_error", f"Could not resolve LinkedIn profile ({type(exc).__name__})", 502) from exc
                if 200 <= info_resp.status_code < 300:
                    sub = str(info_resp.json().get("sub") or "").strip()
                    if sub:
                        person_urn = f"urn:li:person:{sub}"
                        profile["sub"] = sub
                        profile["person_urn"] = person_urn
                        self.store.set_kv(owner_scope, _NAMESPACE, "profile", profile)

            if not person_urn:
                raise ToolsError(
                    "linkedin_profile_missing",
                    "LinkedIn author URN is missing; run Verify Connection first",
                    400,
                )

            post_body = _build_body(person_urn)
            try:
                resp = await client.post(
                    LINKEDIN_POSTS_URL,
                    json=post_body,
                    headers={
                        "Authorization": f"Bearer {access_token}",
                        "Linkedin-Version": LINKEDIN_API_VERSION,
                        "X-Restli-Protocol-Version": LINKEDIN_RESTLI_PROTOCOL_VERSION,
                        "Content-Type": "application/json",
                    },
                )
            except httpx.HTTPError as exc:
                raise ToolsError("linkedin_network_error", f"Could not reach LinkedIn posts API ({type(exc).__name__})", 502) from exc

        if resp.status_code in {401, 403}:
            raise ToolsError("linkedin_token_invalid", "LinkedIn rejected the access token for publishing", 401)
        if resp.status_code < 200 or resp.status_code >= 300:
            raise ToolsError("linkedin_publish_failed", f"LinkedIn publish returned HTTP {resp.status_code}", 502)

        post_id = resp.headers.get("x-restli-id") or ""
        if not post_id:
            try:
                body_json = resp.json()
                post_id = str(body_json.get("id") or "")
            except ValueError:
                post_id = ""

        # LinkedIn confirms a post by returning its id. Without one, do not claim it is live.
        published_at = utc_now_iso() if post_id else None
        self.store.audit(
            owner_scope,
            _NAMESPACE,
            "publish_post",
            {"post_id": post_id, "char_count": len(text), "visibility": vis},
        )
        return {
            "ok": True,
            "dry_run": False,
            "published": bool(post_id),
            "post_id": post_id,
            "post_urn": post_id or None,
            "id": post_id or None,
            "author": person_urn,
            "commentary": text,
            "char_count": len(text),
            "character_count": len(text),
            "visibility": vis,
            "published_at": published_at,
        }

    def render_preview(
        self,
        action_type: str,
        template: str,
        sample_prospect: dict[str, Any],
        *,
        seed_key: str = "",
    ) -> dict[str, Any]:
        action = (action_type or "").strip()
        if action not in VALID_ACTION_TYPES:
            raise ToolsError(
                "invalid_action_type",
                f"action_type must be one of: {', '.join(VALID_ACTION_TYPES)}",
                422,
            )
        prospect = sample_prospect if isinstance(sample_prospect, dict) else {}
        effective_seed = seed_key or str(
            prospect.get("id")
            or prospect.get("linkedin_url")
            or prospect.get("email")
            or prospect.get("full_name")
            or prospect.get("first_name")
            or "preview"
        )
        rendered = _render_template(template or "", prospect, effective_seed)
        char_count = len(rendered)
        max_chars = CONNECTION_REQUEST_MAX_CHARS if action == "connection_request" else POST_MAX_CHARS
        over_limit = action == "connection_request" and char_count > CONNECTION_REQUEST_MAX_CHARS
        warnings: list[str] = []
        if over_limit:
            warnings.append(
                f"Connection request note is {char_count} characters (hard limit {CONNECTION_REQUEST_MAX_CHARS}). Shorten before staging."
            )
        return {
            "action_type": action,
            "rendered": rendered,
            "rendered_text": rendered,
            "char_count": char_count,
            "length": char_count,
            "char_limit": max_chars,
            "max_chars": max_chars,
            "within_limit": not over_limit,
            "valid": not over_limit,
            "over_limit": over_limit,
            "reason": "over_char_limit" if over_limit else None,
            "warnings": warnings,
        }

    def _serialize_campaign(self, conn: Any, row: Any) -> dict[str, Any]:
        campaign_id = str(row["id"])
        owner_scope = str(row["owner_scope"])
        counts_row = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN suppressed = 1 THEN 1 ELSE 0 END) AS suppressed
            FROM linkedin_prospects
            WHERE owner_scope = ? AND campaign_id = ?
            """,
            (owner_scope, campaign_id),
        ).fetchone()
        intent_rows = conn.execute(
            """
            SELECT status, COUNT(*) AS cnt
            FROM linkedin_intents
            WHERE owner_scope = ? AND campaign_id = ?
            GROUP BY status
            """,
            (owner_scope, campaign_id),
        ).fetchall()
        intent_counts = {str(r["status"]): int(r["cnt"]) for r in intent_rows}
        return {
            "id": campaign_id,
            "name": str(row["name"]),
            "description": str(row["description"]),
            "status": str(row["status"]),
            "daily_cap": int(row["daily_cap"]),
            "revision": int(row["revision"]),
            "steps": json.loads(str(row["steps_json"] or "[]")),
            "prospect_count": int(counts_row["total"] or 0) if counts_row else 0,
            "suppressed_count": int(counts_row["suppressed"] or 0) if counts_row else 0,
            "staged_count": intent_counts.get("staged", 0),
            "approved_count": intent_counts.get("approved", 0),
            "sent_count": intent_counts.get("sent", 0),
            "accepted_count": intent_counts.get("accepted", 0),
            "replied_count": intent_counts.get("replied", 0),
            "intent_counts": intent_counts,
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def list_campaigns(self, owner_scope: str) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM linkedin_campaigns
                WHERE owner_scope = ?
                ORDER BY updated_at DESC, created_at DESC
                """,
                (owner_scope,),
            ).fetchall()
            return [self._serialize_campaign(conn, row) for row in rows]

    def create_campaign(self, owner_scope: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ToolsError("invalid_payload", "Campaign payload must be a JSON object", 422)
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ToolsError("invalid_campaign_name", "Campaign name is required", 422)
        description = str(payload.get("description") or "").strip()
        status = str(payload.get("status") or "draft").strip().lower()
        if status not in VALID_CAMPAIGN_STATUSES:
            raise ToolsError("invalid_campaign_status", f"status must be one of: {', '.join(VALID_CAMPAIGN_STATUSES)}", 422)
        daily_cap = _require_int_in_range(payload.get("daily_cap", 20), "daily_cap", 1, 50, "invalid_daily_cap")
        steps = _validate_steps(payload.get("steps", []))

        campaign_id = f"cmp_{secrets.token_hex(8)}"
        now_iso = utc_now_iso()
        steps_json = json.dumps(steps, separators=(",", ":"), sort_keys=True)

        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT INTO linkedin_campaigns
                    (id, owner_scope, name, description, status, daily_cap, revision, steps_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                """,
                (campaign_id, owner_scope, name, description, status, daily_cap, steps_json, now_iso, now_iso),
            )
            row = conn.execute(
                "SELECT * FROM linkedin_campaigns WHERE id = ? AND owner_scope = ?",
                (campaign_id, owner_scope),
            ).fetchone()
            result = self._serialize_campaign(conn, row)

        self.store.audit(owner_scope, _NAMESPACE, "create_campaign", {"campaign_id": campaign_id, "step_count": len(steps)})
        return result

    def update_campaign(self, owner_scope: str, campaign_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ToolsError("invalid_payload", "Campaign update payload must be a JSON object", 422)

        with self.store.connect() as conn:
            row = conn.execute(
                "SELECT * FROM linkedin_campaigns WHERE id = ? AND owner_scope = ?",
                (campaign_id, owner_scope),
            ).fetchone()
            if row is None:
                raise ToolsError("campaign_not_found", "LinkedIn campaign not found", 404)

            name = str(row["name"])
            if "name" in payload and payload["name"] is not None:
                name = str(payload["name"]).strip()
                if not name:
                    raise ToolsError("invalid_campaign_name", "Campaign name cannot be empty", 422)

            description = str(row["description"])
            if "description" in payload and payload["description"] is not None:
                description = str(payload["description"]).strip()

            status = str(row["status"])
            if "status" in payload and payload["status"] is not None:
                status = str(payload["status"]).strip().lower()
                if status not in VALID_CAMPAIGN_STATUSES:
                    raise ToolsError("invalid_campaign_status", f"status must be one of: {', '.join(VALID_CAMPAIGN_STATUSES)}", 422)

            daily_cap = int(row["daily_cap"])
            if "daily_cap" in payload and payload["daily_cap"] is not None:
                daily_cap = _require_int_in_range(payload["daily_cap"], "daily_cap", 1, 50, "invalid_daily_cap")

            old_steps_json = str(row["steps_json"] or "[]")
            new_steps_json = old_steps_json
            revision = int(row["revision"])
            superseded_count = 0
            now_iso = utc_now_iso()

            if "steps" in payload and payload["steps"] is not None:
                validated_steps = _validate_steps(payload["steps"])
                new_steps_json = json.dumps(validated_steps, separators=(",", ":"), sort_keys=True)
                if new_steps_json != old_steps_json:
                    revision += 1
                    cur = conn.execute(
                        """
                        UPDATE linkedin_intents
                        SET status = 'superseded', active = 0, updated_at = ?
                        WHERE owner_scope = ? AND campaign_id = ?
                          AND status IN ('staged', 'approved') AND active = 1
                        """,
                        (now_iso, owner_scope, campaign_id),
                    )
                    superseded_count = int(cur.rowcount or 0)

            conn.execute(
                """
                UPDATE linkedin_campaigns
                SET name = ?, description = ?, status = ?, daily_cap = ?,
                    revision = ?, steps_json = ?, updated_at = ?
                WHERE id = ? AND owner_scope = ?
                """,
                (name, description, status, daily_cap, revision, new_steps_json, now_iso, campaign_id, owner_scope),
            )
            updated_row = conn.execute(
                "SELECT * FROM linkedin_campaigns WHERE id = ? AND owner_scope = ?",
                (campaign_id, owner_scope),
            ).fetchone()
            result = self._serialize_campaign(conn, updated_row)
            result["superseded_intents"] = superseded_count

        self.store.audit(
            owner_scope,
            _NAMESPACE,
            "update_campaign",
            {"campaign_id": campaign_id, "revision": revision, "superseded_intents": superseded_count},
        )
        return result

    def delete_campaign(self, owner_scope: str, campaign_id: str) -> dict[str, Any]:
        with self.store.connect() as conn:
            cur = conn.execute(
                "DELETE FROM linkedin_campaigns WHERE id = ? AND owner_scope = ?",
                (campaign_id, owner_scope),
            )
            if cur.rowcount == 0:
                raise ToolsError("campaign_not_found", "LinkedIn campaign not found", 404)
        self.store.audit(owner_scope, _NAMESPACE, "delete_campaign", {"campaign_id": campaign_id})
        return {"deleted": True, "campaign_id": campaign_id}

    def _serialize_prospect(self, row: Any) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "campaign_id": str(row["campaign_id"]),
            "first_name": str(row["first_name"]),
            "last_name": str(row["last_name"]),
            "full_name": str(row["full_name"]),
            "email": str(row["email"]),
            "company": str(row["company"]),
            "title": str(row["title"]),
            "city": str(row["city"]),
            "state": str(row["state"]),
            "linkedin_url": str(row["linkedin_url"]),
            "ghl_contact_id": str(row["ghl_contact_id"]),
            "tags": json.loads(str(row["tags_json"] or "[]")),
            "notes": str(row["notes"]),
            "status": str(row["status"]),
            "suppressed": bool(row["suppressed"]),
            "suppression_reason": str(row["suppression_reason"]),
            "suppressed_at": str(row["suppressed_at"]),
            "current_step_order": int(row["current_step_order"]),
            "last_contacted_at": str(row["last_contacted_at"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def list_prospects(self, owner_scope: str, campaign_id: str) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            cmp_row = conn.execute(
                "SELECT id FROM linkedin_campaigns WHERE id = ? AND owner_scope = ?",
                (campaign_id, owner_scope),
            ).fetchone()
            if cmp_row is None:
                raise ToolsError("campaign_not_found", "LinkedIn campaign not found", 404)
            rows = conn.execute(
                """
                SELECT * FROM linkedin_prospects
                WHERE owner_scope = ? AND campaign_id = ?
                ORDER BY created_at ASC, id ASC
                """,
                (owner_scope, campaign_id),
            ).fetchall()
            return [self._serialize_prospect(r) for r in rows]

    def get_prospect(self, owner_scope: str, prospect_id: str) -> dict[str, Any]:
        with self.store.connect() as conn:
            row = conn.execute(
                "SELECT * FROM linkedin_prospects WHERE id = ? AND owner_scope = ?",
                (prospect_id, owner_scope),
            ).fetchone()
            if row is None:
                raise ToolsError("prospect_not_found", "LinkedIn prospect not found", 404)
            return self._serialize_prospect(row)

    def _parse_csv_prospects(self, csv_text: str) -> list[dict[str, Any]]:
        cleaned = (csv_text or "").strip()
        if not cleaned:
            return []
        reader = csv.DictReader(io.StringIO(cleaned))
        rows: list[dict[str, Any]] = []
        for raw_row in reader:
            if not raw_row:
                continue
            norm = {str(k).strip().lower().replace(" ", "_").replace("-", "_"): (v or "").strip() for k, v in raw_row.items() if k is not None}
            tags_raw = norm.get("tags", "")
            tags = [t.strip() for t in tags_raw.split(",") if t.strip()] if tags_raw else []
            rows.append(
                {
                    "first_name": norm.get("first_name") or norm.get("firstname") or "",
                    "last_name": norm.get("last_name") or norm.get("lastname") or "",
                    "full_name": norm.get("full_name") or norm.get("fullname") or norm.get("name") or "",
                    "email": norm.get("email") or norm.get("email_address") or "",
                    "company": norm.get("company") or norm.get("company_name") or norm.get("organization") or "",
                    "title": norm.get("title") or norm.get("job_title") or norm.get("role") or norm.get("headline") or "",
                    "city": norm.get("city") or "",
                    "state": norm.get("state") or norm.get("region") or "",
                    "linkedin_url": norm.get("linkedin_url") or norm.get("linkedin") or norm.get("profile_url") or norm.get("url") or "",
                    "ghl_contact_id": norm.get("ghl_contact_id") or "",
                    "tags": tags,
                    "notes": norm.get("notes") or "",
                }
            )
        return rows

    def import_prospects(
        self,
        owner_scope: str,
        campaign_id: str,
        prospects: list[dict[str, Any]] | None = None,
        csv_text: str | None = None,
    ) -> dict[str, Any]:
        incoming: list[dict[str, Any]] = []
        if prospects:
            incoming.extend(prospects)
        if csv_text:
            incoming.extend(self._parse_csv_prospects(csv_text))

        imported_rows: list[dict[str, Any]] = []
        duplicates_skipped = 0
        invalid_skipped = 0

        with self.store.connect() as conn:
            cmp_row = conn.execute(
                "SELECT id FROM linkedin_campaigns WHERE id = ? AND owner_scope = ?",
                (campaign_id, owner_scope),
            ).fetchone()
            if cmp_row is None:
                raise ToolsError("campaign_not_found", "LinkedIn campaign not found", 404)

            existing_rows = conn.execute(
                """
                SELECT linkedin_url_norm, email_norm FROM linkedin_prospects
                WHERE owner_scope = ? AND campaign_id = ?
                """,
                (owner_scope, campaign_id),
            ).fetchall()
            seen_urls = {str(r["linkedin_url_norm"]) for r in existing_rows if r["linkedin_url_norm"]}
            seen_emails = {str(r["email_norm"]) for r in existing_rows if r["email_norm"]}

            now_iso = utc_now_iso()
            for item in incoming:
                if not isinstance(item, dict):
                    invalid_skipped += 1
                    continue
                first_name = str(item.get("first_name") or "").strip()
                last_name = str(item.get("last_name") or "").strip()
                full_name = str(item.get("full_name") or item.get("name") or "").strip()
                if not first_name and full_name:
                    parts = full_name.split(None, 1)
                    first_name = parts[0]
                    if not last_name and len(parts) > 1:
                        last_name = parts[1]
                if not full_name and (first_name or last_name):
                    full_name = f"{first_name} {last_name}".strip()

                email = str(item.get("email") or "").strip()
                email_norm = _normalize_email(email)
                linkedin_url = _sanitize_profile_url(str(item.get("linkedin_url") or item.get("url") or ""))
                linkedin_url_norm = _normalize_linkedin_url(linkedin_url)

                if not (full_name or email_norm or linkedin_url_norm):
                    invalid_skipped += 1
                    continue

                if (linkedin_url_norm and linkedin_url_norm in seen_urls) or (email_norm and email_norm in seen_emails):
                    duplicates_skipped += 1
                    continue

                if linkedin_url_norm:
                    seen_urls.add(linkedin_url_norm)
                if email_norm:
                    seen_emails.add(email_norm)

                raw_tags = item.get("tags")
                if isinstance(raw_tags, list):
                    tags = [str(t).strip() for t in raw_tags if str(t).strip()]
                elif isinstance(raw_tags, str):
                    tags = [t.strip() for t in raw_tags.split(",") if t.strip()]
                else:
                    tags = []

                prospect_id = f"prs_{secrets.token_hex(8)}"
                conn.execute(
                    """
                    INSERT INTO linkedin_prospects (
                        id, owner_scope, campaign_id, first_name, last_name, full_name,
                        email, company, title, city, state, linkedin_url,
                        linkedin_url_norm, email_norm, ghl_contact_id, tags_json, notes,
                        status, suppressed, suppression_reason, suppressed_at,
                        current_step_order, last_contacted_at, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', 0, '', '', 0, '', ?, ?)
                    """,
                    (
                        prospect_id,
                        owner_scope,
                        campaign_id,
                        first_name,
                        last_name,
                        full_name,
                        email,
                        str(item.get("company") or "").strip(),
                        str(item.get("title") or "").strip(),
                        str(item.get("city") or "").strip(),
                        str(item.get("state") or "").strip(),
                        linkedin_url,
                        linkedin_url_norm,
                        email_norm,
                        str(item.get("ghl_contact_id") or "").strip(),
                        json.dumps(tags, separators=(",", ":")),
                        str(item.get("notes") or "").strip(),
                        now_iso,
                        now_iso,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM linkedin_prospects WHERE id = ?",
                    (prospect_id,),
                ).fetchone()
                imported_rows.append(self._serialize_prospect(row))

            total_prospects_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM linkedin_prospects WHERE owner_scope = ? AND campaign_id = ?",
                (owner_scope, campaign_id),
            ).fetchone()
            total_prospects = int(total_prospects_row["cnt"] or 0) if total_prospects_row else len(imported_rows)

        self.store.audit(
            owner_scope,
            _NAMESPACE,
            "import_prospects",
            {
                "campaign_id": campaign_id,
                "imported": len(imported_rows),
                "duplicates_skipped": duplicates_skipped,
                "invalid_skipped": invalid_skipped,
            },
        )
        return {
            "campaign_id": campaign_id,
            "imported": len(imported_rows),
            "duplicates_skipped": duplicates_skipped,
            "invalid_skipped": invalid_skipped,
            "skipped": duplicates_skipped + invalid_skipped,
            "total_prospects": total_prospects,
            "prospects": imported_rows,
        }

    def _serialize_intent(
        self,
        row: Any,
        prospect_row: Any | None = None,
        campaign_name: str = "",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": str(row["id"]),
            "campaign_id": str(row["campaign_id"]),
            "campaign_name": campaign_name,
            "prospect_id": str(row["prospect_id"]),
            "campaign_revision": int(row["campaign_revision"]),
            "step_order": int(row["step_order"]),
            "action_type": str(row["action_type"]),
            "rendered_text": str(row["rendered_text"]),
            "char_count": int(row["char_count"]),
            "review_hash": str(row["review_hash"]),
            "status": str(row["status"]),
            "hold_reason": str(row["hold_reason"]) or None,
            "evidence": str(row["evidence"]) or None,
            "ghl_workflow_id": str(row["ghl_workflow_id"]),
            "active": bool(row["active"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }
        if prospect_row is not None:
            payload.update(
                {
                    "prospect_name": str(prospect_row["full_name"]),
                    "prospect_first_name": str(prospect_row["first_name"]),
                    "prospect_last_name": str(prospect_row["last_name"]),
                    "prospect_company": str(prospect_row["company"]),
                    "prospect_title": str(prospect_row["title"]),
                    "prospect_email": str(prospect_row["email"]),
                    "prospect_linkedin_url": str(prospect_row["linkedin_url"]),
                    "prospect_suppressed": bool(prospect_row["suppressed"]),
                    "prospect_suppression_reason": str(prospect_row["suppression_reason"]) or None,
                    "prospect": {
                        "id": str(prospect_row["id"]),
                        "full_name": str(prospect_row["full_name"]),
                        "first_name": str(prospect_row["first_name"]),
                        "last_name": str(prospect_row["last_name"]),
                        "company": str(prospect_row["company"]),
                        "title": str(prospect_row["title"]),
                        "email": str(prospect_row["email"]),
                        "linkedin_url": str(prospect_row["linkedin_url"]),
                        "status": str(prospect_row["status"]),
                        "suppressed": bool(prospect_row["suppressed"]),
                        "suppression_reason": str(prospect_row["suppression_reason"]) or None,
                    },
                }
            )
        return payload

    def stage_campaign(
        self,
        owner_scope: str,
        campaign_id: str,
        step_order: int | None = None,
    ) -> dict[str, Any]:
        cfg = self._get_config_kv(owner_scope)
        staged: list[dict[str, Any]] = []
        held: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []

        with self.store.connect() as conn:
            cmp_row = conn.execute(
                "SELECT * FROM linkedin_campaigns WHERE id = ? AND owner_scope = ?",
                (campaign_id, owner_scope),
            ).fetchone()
            if cmp_row is None:
                raise ToolsError("campaign_not_found", "LinkedIn campaign not found", 404)

            steps = json.loads(str(cmp_row["steps_json"] or "[]"))
            if not steps:
                raise ToolsError("campaign_has_no_steps", "Add at least one sequence step before staging", 400)
            steps_by_order = {int(s["step_order"]): s for s in steps}
            ordered_steps = sorted(steps, key=lambda s: int(s["step_order"]))

            if step_order is not None:
                target_order = _require_int_in_range(step_order, "step_order", 1, 100, "invalid_step_order")
                if target_order not in steps_by_order:
                    raise ToolsError("step_not_found", f"Step order {target_order} does not exist in campaign", 404)
            else:
                target_order = None

            effective_cap = min(int(cmp_row["daily_cap"]), int(cfg["daily_cap"]))
            today_prefix = utc_now_iso()[:10]
            today_count_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM linkedin_intents
                WHERE owner_scope = ? AND campaign_id = ?
                  AND active = 1 AND created_at LIKE ?
                """,
                (owner_scope, campaign_id, f"{today_prefix}%"),
            ).fetchone()
            staged_today = int(today_count_row["cnt"] or 0) if today_count_row else 0

            suppressed_rows = conn.execute(
                """
                SELECT linkedin_url_norm, email_norm, suppression_reason, status
                FROM linkedin_prospects
                WHERE owner_scope = ?
                  AND (suppressed = 1 OR status IN ('replied', 'opted_out'))
                """,
                (owner_scope,),
            ).fetchall()
            owner_suppressed_urls: dict[str, str] = {}
            owner_suppressed_emails: dict[str, str] = {}
            for s_row in suppressed_rows:
                s_reason = str(s_row["suppression_reason"] or s_row["status"] or "suppressed")
                s_url = str(s_row["linkedin_url_norm"] or "")
                s_email = str(s_row["email_norm"] or "")
                if s_url and owner_suppressed_urls.get(s_url) != "opted_out":
                    owner_suppressed_urls[s_url] = s_reason
                if s_email and owner_suppressed_emails.get(s_email) != "opted_out":
                    owner_suppressed_emails[s_email] = s_reason

            prospects = conn.execute(
                """
                SELECT * FROM linkedin_prospects
                WHERE owner_scope = ? AND campaign_id = ?
                ORDER BY created_at ASC, id ASC
                """,
                (owner_scope, campaign_id),
            ).fetchall()

            revision = int(cmp_row["revision"])
            now_iso = utc_now_iso()

            for p_row in prospects:
                p_id = str(p_row["id"])
                p_dict = self._serialize_prospect(p_row)
                u_norm = str(p_row["linkedin_url_norm"] or "")
                e_norm = str(p_row["email_norm"] or "")
                cross_campaign_reason = (
                    owner_suppressed_urls.get(u_norm) if u_norm else None
                ) or (
                    owner_suppressed_emails.get(e_norm) if e_norm else None
                )

                # U5: replied or opted_out permanently suppresses future staging (including cross-campaign)
                if p_dict["suppressed"] or p_dict["status"] in {"replied", "opted_out"} or cross_campaign_reason:
                    skipped.append(
                        {
                            "prospect_id": p_id,
                            "prospect_name": p_dict["full_name"],
                            "reason": "suppressed",
                            "suppression_reason": p_dict["suppression_reason"] or cross_campaign_reason or p_dict["status"],
                        }
                    )
                    continue

                # Determine step for this prospect
                if target_order is not None:
                    step = steps_by_order[target_order]
                else:
                    next_steps = [s for s in ordered_steps if int(s["step_order"]) > int(p_row["current_step_order"])]
                    if not next_steps:
                        skipped.append(
                            {
                                "prospect_id": p_id,
                                "prospect_name": p_dict["full_name"],
                                "reason": "sequence_completed",
                            }
                        )
                        continue
                    step = next_steps[0]
                s_order = int(step["step_order"])

                # U5: delivery_unknown blocks retry until explicitly reconciled
                unknown_row = conn.execute(
                    """
                    SELECT id, step_order FROM linkedin_intents
                    WHERE owner_scope = ? AND campaign_id = ? AND prospect_id = ?
                      AND status = 'delivery_unknown' AND active = 1
                    LIMIT 1
                    """,
                    (owner_scope, campaign_id, p_id),
                ).fetchone()
                if unknown_row is not None:
                    held.append(
                        {
                            "prospect_id": p_id,
                            "prospect_name": p_dict["full_name"],
                            "step_order": s_order,
                            "intent_id": str(unknown_row["id"]),
                            "reason": "delivery_unknown_pending",
                        }
                    )
                    continue

                # U5: at most one active intent per (campaign_id, prospect_id, step_order)
                existing_active = conn.execute(
                    """
                    SELECT id, status FROM linkedin_intents
                    WHERE campaign_id = ? AND prospect_id = ? AND step_order = ? AND active = 1
                    LIMIT 1
                    """,
                    (campaign_id, p_id, s_order),
                ).fetchone()
                if existing_active is not None:
                    skipped.append(
                        {
                            "prospect_id": p_id,
                            "prospect_name": p_dict["full_name"],
                            "step_order": s_order,
                            "intent_id": str(existing_active["id"]),
                            "status": str(existing_active["status"]),
                            "reason": "active_intent_exists",
                        }
                    )
                    continue

                # Daily cap enforcement
                if staged_today >= effective_cap:
                    skipped.append(
                        {
                            "prospect_id": p_id,
                            "prospect_name": p_dict["full_name"],
                            "step_order": s_order,
                            "reason": "daily_cap_reached",
                        }
                    )
                    continue

                action_type = str(step["action_type"])
                rendered_info = self.render_preview(
                    action_type,
                    str(step.get("template") or ""),
                    p_dict,
                    seed_key=f"{campaign_id}:{p_id}:{s_order}",
                )
                rendered_text = str(rendered_info["rendered_text"])
                char_count = int(rendered_info["char_count"])

                # U5: connection_request strictly <= 300 chars; held with over_char_limit, never truncated or staged
                if action_type == "connection_request" and char_count > CONNECTION_REQUEST_MAX_CHARS:
                    held.append(
                        {
                            "prospect_id": p_id,
                            "prospect_name": p_dict["full_name"],
                            "step_order": s_order,
                            "action_type": action_type,
                            "char_count": char_count,
                            "max_chars": CONNECTION_REQUEST_MAX_CHARS,
                            "reason": "over_char_limit",
                        }
                    )
                    continue

                review_payload = json.dumps(
                    [campaign_id, revision, p_id, s_order, action_type, rendered_text],
                    separators=(",", ":"),
                )
                review_hash = hashlib.sha256(review_payload.encode("utf-8")).hexdigest()
                intent_id = f"int_{secrets.token_hex(8)}"

                conn.execute(
                    """
                    INSERT INTO linkedin_intents (
                        id, owner_scope, campaign_id, prospect_id, campaign_revision,
                        step_order, action_type, rendered_text, char_count, review_hash,
                        status, hold_reason, evidence, ghl_workflow_id, active,
                        created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'staged', '', '', ?, 1, ?, ?)
                    """,
                    (
                        intent_id,
                        owner_scope,
                        campaign_id,
                        p_id,
                        revision,
                        s_order,
                        action_type,
                        rendered_text,
                        char_count,
                        review_hash,
                        str(step.get("ghl_workflow_id") or ""),
                        now_iso,
                        now_iso,
                    ),
                )
                staged_today += 1
                intent_row = conn.execute("SELECT * FROM linkedin_intents WHERE id = ?", (intent_id,)).fetchone()
                staged.append(self._serialize_intent(intent_row, p_row, campaign_name=str(cmp_row["name"])))

        suppressed_count = sum(1 for item in skipped if item.get("reason") == "suppressed")
        self.store.audit(
            owner_scope,
            _NAMESPACE,
            "stage_campaign",
            {
                "campaign_id": campaign_id,
                "staged_count": len(staged),
                "held_count": len(held),
                "skipped_count": len(skipped),
            },
        )
        return {
            "campaign_id": campaign_id,
            "revision": revision,
            "campaign_revision": revision,
            "daily_cap": effective_cap,
            "staged": len(staged),
            "staged_count": len(staged),
            "held": len(held),
            "held_count": len(held),
            "suppressed": suppressed_count,
            "suppressed_count": suppressed_count,
            "skipped": len(skipped),
            "skipped_count": len(skipped),
            "intents": staged,
            "held_items": held,
            "skipped_items": skipped,
        }

    def list_intents(
        self,
        owner_scope: str,
        campaign_id: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["i.owner_scope = ?"]
        params: list[Any] = [owner_scope]
        if campaign_id:
            clauses.append("i.campaign_id = ?")
            params.append(campaign_id)
        if status:
            clauses.append("i.status = ?")
            params.append(status)

        where_sql = " AND ".join(clauses)
        with self.store.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT i.*
                FROM linkedin_intents i
                WHERE {where_sql}
                ORDER BY i.updated_at DESC, i.created_at DESC
                """,
                params,
            ).fetchall()
            prospect_ids = list({str(r["prospect_id"]) for r in rows})
            campaign_ids = list({str(r["campaign_id"]) for r in rows})
            prospect_map: dict[str, Any] = {}
            campaign_name_map: dict[str, str] = {}
            if prospect_ids:
                placeholders = ",".join("?" for _ in prospect_ids)
                p_rows = conn.execute(
                    f"SELECT * FROM linkedin_prospects WHERE owner_scope = ? AND id IN ({placeholders})",
                    [owner_scope, *prospect_ids],
                ).fetchall()
                prospect_map = {str(p["id"]): p for p in p_rows}
            if campaign_ids:
                c_placeholders = ",".join("?" for _ in campaign_ids)
                c_rows = conn.execute(
                    f"SELECT id, name FROM linkedin_campaigns WHERE owner_scope = ? AND id IN ({c_placeholders})",
                    [owner_scope, *campaign_ids],
                ).fetchall()
                campaign_name_map = {str(c["id"]): str(c["name"]) for c in c_rows}
            return [
                self._serialize_intent(
                    r,
                    prospect_map.get(str(r["prospect_id"])),
                    campaign_name=campaign_name_map.get(str(r["campaign_id"]), ""),
                )
                for r in rows
            ]

    def record_outcome(
        self,
        owner_scope: str,
        intent_id: str,
        outcome: str,
        evidence: str = "",
    ) -> dict[str, Any]:
        clean_outcome = (outcome or "").strip().lower()
        if clean_outcome not in VALID_OUTCOMES:
            raise ToolsError(
                "invalid_outcome",
                f"outcome must be one of: {', '.join(VALID_OUTCOMES)}",
                422,
            )
        clean_evidence = (evidence or "").strip()[:1000]
        now_iso = utc_now_iso()

        with self.store.connect() as conn:
            intent_row = conn.execute(
                "SELECT * FROM linkedin_intents WHERE id = ? AND owner_scope = ?",
                (intent_id, owner_scope),
            ).fetchone()
            if intent_row is None:
                raise ToolsError("intent_not_found", "LinkedIn intent not found", 404)

            current_status = str(intent_row["status"])
            action_type = str(intent_row["action_type"])
            prospect_id = str(intent_row["prospect_id"])
            campaign_id = str(intent_row["campaign_id"])
            step_order = int(intent_row["step_order"])

            if current_status == "superseded":
                raise ToolsError("intent_superseded", "Superseded intents cannot be updated", 409)

            # U5: delivery_unknown must be explicitly reconciled to sent or not_sent
            if current_status == "delivery_unknown" and clean_outcome not in {"sent", "not_sent"}:
                raise ToolsError(
                    "delivery_unknown_reconciliation_required",
                    "Intents in delivery_unknown state must be reconciled to 'sent' or 'not_sent' first",
                    409,
                )

            prospect_row = conn.execute(
                "SELECT * FROM linkedin_prospects WHERE id = ? AND owner_scope = ?",
                (prospect_id, owner_scope),
            ).fetchone()
            if prospect_row is None:
                raise ToolsError("prospect_not_found", "LinkedIn prospect not found", 404)

            already_suppressed = bool(prospect_row["suppressed"]) or str(prospect_row["status"]) in {"replied", "opted_out"}
            was_previously_sent = current_status in {"sent", "accepted"} or (
                current_status in {"replied", "opted_out"} and bool(str(prospect_row["last_contacted_at"]))
            )

            # U5: accepted is refused on an unsent connection request
            if clean_outcome == "accepted" and not was_previously_sent:
                raise ToolsError(
                    "accepted_requires_sent",
                    "Cannot mark an unsent request as accepted; mark it 'sent' first",
                    409,
                )
            if clean_outcome == "accepted" and action_type != "connection_request":
                raise ToolsError(
                    "accepted_only_for_connection_request",
                    "Outcome 'accepted' applies only to connection_request intents",
                    422,
                )

            current_active = int(intent_row["active"])
            is_late_suppressed_branch = already_suppressed and clean_outcome in {"sent", "accepted", "approved"}
            sibling = None
            if current_active == 0:
                sibling = conn.execute(
                    """
                    SELECT id, status FROM linkedin_intents
                    WHERE owner_scope = ? AND campaign_id = ? AND prospect_id = ?
                      AND step_order = ? AND active = 1 AND id != ?
                    LIMIT 1
                    """,
                    (owner_scope, campaign_id, prospect_id, step_order, intent_id),
                ).fetchone()

            late_event_absorbed = False
            if is_late_suppressed_branch:
                # U5: late sent/accepted events NEVER clear suppression, overwrite terminal reply/opt-out,
                # or raise 409 when an active sibling exists (keep active=0 on sibling conflict).
                late_event_absorbed = True
                if current_status not in {"replied", "opted_out"}:
                    late_active = 0 if (current_active == 0 and sibling is not None) else 1
                    conn.execute(
                        """
                        UPDATE linkedin_intents
                        SET status = ?, active = ?, evidence = ?, updated_at = ?
                        WHERE id = ? AND owner_scope = ?
                        """,
                        (
                            clean_outcome,
                            late_active,
                            clean_evidence if clean_evidence else str(intent_row["evidence"]),
                            now_iso,
                            intent_id,
                            owner_scope,
                        ),
                    )
                conn.execute(
                    "UPDATE linkedin_prospects SET updated_at = ? WHERE id = ? AND owner_scope = ?",
                    (now_iso, prospect_id, owner_scope),
                )
            else:
                new_active = 0 if clean_outcome in {"not_sent", "skipped"} else 1

                # U5: enforce <= 1 active intent per (campaign_id, prospect_id, step_order) before reactivation.
                # Opt-out and reply MUST NEVER be blocked by 409.
                if current_active == 0 and new_active == 1 and sibling is not None:
                    sibling_status = str(sibling["status"])
                    if clean_outcome in {"replied", "opted_out"}:
                        if sibling_status in {"staged", "approved"}:
                            conn.execute(
                                """
                                UPDATE linkedin_intents
                                SET status = 'superseded', active = 0, updated_at = ?
                                WHERE id = ? AND owner_scope = ?
                                """,
                                (now_iso, str(sibling["id"]), owner_scope),
                            )
                        else:
                            new_active = 0
                    elif clean_outcome == "sent" and sibling_status in {"staged", "approved"}:
                        conn.execute(
                            """
                            UPDATE linkedin_intents
                            SET status = 'superseded', active = 0, updated_at = ?
                            WHERE id = ? AND owner_scope = ?
                            """,
                            (now_iso, str(sibling["id"]), owner_scope),
                        )
                    else:
                        raise ToolsError(
                            "active_intent_exists",
                            "Another active intent already exists for this prospect and step; reconcile or supersede it first",
                            409,
                        )

                merged_evidence = clean_evidence if clean_evidence else str(intent_row["evidence"])
                conn.execute(
                    """
                    UPDATE linkedin_intents
                    SET status = ?, active = ?, evidence = ?, updated_at = ?
                    WHERE id = ? AND owner_scope = ?
                    """,
                    (clean_outcome, new_active, merged_evidence, now_iso, intent_id, owner_scope),
                )

                new_step_order = int(prospect_row["current_step_order"])
                last_contacted = str(prospect_row["last_contacted_at"])

                if clean_outcome in {"replied", "opted_out"}:
                    # U5: permanent suppression; never downgrade opted_out to replied
                    existing_p_status = str(prospect_row["status"])
                    existing_reason = str(prospect_row["suppression_reason"])
                    final_p_status = "opted_out" if existing_p_status == "opted_out" else clean_outcome
                    suppression_reason = (
                        "opted_out"
                        if (existing_reason == "opted_out" or existing_p_status == "opted_out" or clean_outcome == "opted_out")
                        else (existing_reason or clean_outcome)
                    )
                    suppressed_at = str(prospect_row["suppressed_at"]) or now_iso
                    conn.execute(
                        """
                        UPDATE linkedin_prospects
                        SET suppressed = 1, suppression_reason = ?, suppressed_at = ?,
                            status = ?, updated_at = ?
                        WHERE id = ? AND owner_scope = ?
                        """,
                        (suppression_reason, suppressed_at, final_p_status, now_iso, prospect_id, owner_scope),
                    )
                    conn.execute(
                        """
                        UPDATE linkedin_intents
                        SET status = 'superseded', active = 0, updated_at = ?
                        WHERE owner_scope = ? AND campaign_id = ? AND prospect_id = ?
                          AND id != ? AND status IN ('staged', 'approved') AND active = 1
                        """,
                        (now_iso, owner_scope, campaign_id, prospect_id, intent_id),
                    )
                elif already_suppressed:
                    conn.execute(
                        "UPDATE linkedin_prospects SET updated_at = ? WHERE id = ? AND owner_scope = ?",
                        (now_iso, prospect_id, owner_scope),
                    )
                else:
                    new_p_status = str(prospect_row["status"])
                    if clean_outcome == "sent":
                        new_p_status = "sent"
                        new_step_order = max(new_step_order, step_order)
                        last_contacted = now_iso
                    elif clean_outcome == "accepted":
                        new_p_status = "accepted"
                        new_step_order = max(new_step_order, step_order)
                    elif clean_outcome == "delivery_unknown":
                        new_p_status = "delivery_unknown"
                    elif clean_outcome == "approved" and new_p_status in {"new", "staged"}:
                        new_p_status = "approved"
                    elif clean_outcome == "not_sent" and new_p_status == "delivery_unknown":
                        new_p_status = "new"

                    conn.execute(
                        """
                        UPDATE linkedin_prospects
                        SET status = ?, current_step_order = ?, last_contacted_at = ?, updated_at = ?
                        WHERE id = ? AND owner_scope = ?
                        """,
                        (new_p_status, new_step_order, last_contacted, now_iso, prospect_id, owner_scope),
                    )

            updated_intent = conn.execute("SELECT * FROM linkedin_intents WHERE id = ?", (intent_id,)).fetchone()
            updated_prospect = conn.execute("SELECT * FROM linkedin_prospects WHERE id = ?", (prospect_id,)).fetchone()
            cmp_name_row = conn.execute(
                "SELECT name FROM linkedin_campaigns WHERE id = ? AND owner_scope = ?",
                (campaign_id, owner_scope),
            ).fetchone()
            cmp_name = str(cmp_name_row["name"]) if cmp_name_row else ""
            result = self._serialize_intent(updated_intent, updated_prospect, campaign_name=cmp_name)
            if late_event_absorbed:
                result["late_event_absorbed"] = True

        self.store.audit(
            owner_scope,
            _NAMESPACE,
            "record_outcome",
            {
                "intent_id": intent_id,
                "outcome": clean_outcome,
                "prospect_suppressed": bool(updated_prospect["suppressed"]),
            },
        )
        return result

    def get_metrics(self, owner_scope: str) -> dict[str, Any]:
        cfg = self._get_config_kv(owner_scope)
        client_secret = self.store.get_secret(owner_scope, _NAMESPACE, "client_secret")
        access_token = self.store.get_secret(owner_scope, _NAMESPACE, "access_token")
        seats_replaced = max(1, int(cfg["seats_replaced"]))
        monthly_savings = seats_replaced * WE_CONNECT_SEAT_PRICE_USD

        with self.store.connect() as conn:
            cmp_row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END) AS active
                FROM linkedin_campaigns
                WHERE owner_scope = ?
                """,
                (owner_scope,),
            ).fetchone()
            cmp_cnt = int(cmp_row["total"] or 0) if cmp_row else 0
            active_cmp_cnt = int(cmp_row["active"] or 0) if cmp_row else 0
            p_row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN suppressed = 1 THEN 1 ELSE 0 END) AS suppressed
                FROM linkedin_prospects
                WHERE owner_scope = ?
                """,
                (owner_scope,),
            ).fetchone()
            i_rows = conn.execute(
                """
                SELECT status, COUNT(*) AS cnt
                FROM linkedin_intents
                WHERE owner_scope = ?
                GROUP BY status
                """,
                (owner_scope,),
            ).fetchall()
            posts_cnt = int(
                conn.execute(
                    """
                    SELECT COUNT(*) AS cnt FROM tools_audit
                    WHERE owner_scope = ? AND tool = ? AND action = 'publish_post'
                    """,
                    (owner_scope, _NAMESPACE),
                ).fetchone()["cnt"]
                or 0
            )

        by_status = {str(r["status"]): int(r["cnt"]) for r in i_rows}
        sent_total = by_status.get("sent", 0) + by_status.get("accepted", 0) + by_status.get("replied", 0)
        replied = by_status.get("replied", 0)
        suppressed_total = int(p_row["suppressed"] or 0) if p_row else 0
        reply_rate_pct = round((replied / sent_total) * 100.0, 1) if sent_total > 0 else 0.0

        return {
            "configured": bool(cfg["client_id"] and client_secret),
            "connected": bool(access_token),
            "seats_replaced": seats_replaced,
            "monthly_savings_usd": monthly_savings,
            "we_connect_monthly_savings_usd": monthly_savings,
            "we_connect_annual_savings_usd": monthly_savings * 12,
            "campaigns_count": cmp_cnt,
            "active_campaigns": active_cmp_cnt,
            "prospects_count": int(p_row["total"] or 0) if p_row else 0,
            "suppressed_count": suppressed_total,
            "suppressed_prospects_count": suppressed_total,
            "staged_intents": by_status.get("staged", 0),
            "staged_intents_count": by_status.get("staged", 0),
            "approved_intents": by_status.get("approved", 0),
            "sent_intents": sent_total,
            "sent_intents_count": sent_total,
            "replied_count": replied,
            "reply_rate_pct": reply_rate_pct,
            "posts_published": posts_cnt,
            "posts_published_count": posts_cnt,
            "intents_by_status": by_status,
        }
