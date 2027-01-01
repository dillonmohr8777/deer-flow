"""GoHighLevel (GHL) API v2 engine with strict SSRF pinning and encrypted vault storage."""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpx

from app.gateway.tools_hub.store import ToolsError, ToolsHubStore, utc_now_iso

if TYPE_CHECKING:
    from app.gateway.tools_hub.linkedin_engine import LinkedInEngine

GHL_API_BASE = "https://services.leadconnectorhq.com"
GHL_API_HOST = "services.leadconnectorhq.com"
GHL_API_VERSION = "2021-07-28"
GHL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")

_GHL_NAMESPACE = "ghl"
_TOKEN_KEY = "api_token"
_CONFIG_KEY = "config"
_STATS_KEY = "stats"
_VALID_AUTH_MODES = {"pit", "oauth"}
_VALID_OPP_STATUSES = {"open", "won", "lost", "abandoned"}
_DEFAULT_STATS: dict[str, Any] = {
    "api_calls": 0,
    "contacts_synced": 0,
    "opportunities_created": 0,
    "workflows_triggered": 0,
    "linkedin_pulled": 0,
    "linkedin_pushed": 0,
    "last_sync_at": None,
}


def validate_ghl_id(value: Any, field_name: str, *, required: bool = True) -> str:
    """Strictly validate GHL path/resource identifiers against injection and traversal."""
    if value is None:
        if required:
            raise ToolsError(
                "invalid_ghl_id",
                f"Missing required {field_name}.",
                status_code=400,
            )
        return ""
    if not isinstance(value, str):
        raise ToolsError(
            "invalid_ghl_id",
            f"Invalid {field_name}: expected string identifier.",
            status_code=400,
        )
    if value == "":
        if required:
            raise ToolsError(
                "invalid_ghl_id",
                f"Missing required {field_name}.",
                status_code=400,
            )
        return ""
    if "\n" in value or "\r" in value or ".." in value or "/" in value or "\\" in value or "?" in value or "#" in value:
        raise ToolsError(
            "invalid_ghl_id",
            f"Invalid {field_name}: must match ^[A-Za-z0-9_-]{{1,128}}$.",
            status_code=400,
        )
    cleaned = value.strip()
    if not cleaned or not GHL_ID_RE.fullmatch(cleaned):
        raise ToolsError(
            "invalid_ghl_id",
            f"Invalid {field_name}: must match ^[A-Za-z0-9_-]{{1,128}}$.",
            status_code=400,
        )
    return cleaned


def _sanitize_error_text(text: str, secret: str | None) -> str:
    cleaned = text.strip()
    if secret:
        cleaned = cleaned.replace(secret, "[REDACTED]")
    if len(cleaned) > 400:
        cleaned = cleaned[:400] + "..."
    return cleaned


def _coerce_tags(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",")]
    elif isinstance(raw, list):
        items = [str(part).strip() for part in raw]
    else:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if not item:
            continue
        key = item.lower()
        if key not in seen:
            seen.add(key)
            out.append(item[:80])
    return out


def _coerce_non_negative_float(raw: Any, field_name: str, default: float = 0.0) -> float:
    if raw is None or raw == "":
        return default
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise ToolsError("invalid_number", f"Invalid numeric value for {field_name}.", status_code=400) from exc
    if not math.isfinite(val) or val < 0:
        raise ToolsError("invalid_number", f"{field_name} must be a finite number >= 0.", status_code=400)
    return round(val, 2)


def _clamp_limit(limit: Any, default: int = 25, maximum: int = 100) -> int:
    if isinstance(limit, bool):
        return default
    try:
        parsed = int(limit)
    except (TypeError, ValueError):
        return default
    return max(1, min(maximum, parsed))


def _safe_int(value: Any, default: int = 0) -> int:
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(parsed):
        return default
    return int(parsed)


def _safe_float(value: Any, default: float = 0.0) -> float:
    if value is None or isinstance(value, bool):
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(parsed):
        return default
    return round(parsed, 2)


def _extract_linkedin_url_from_contact(contact: dict[str, Any]) -> str:
    website = str(contact.get("website") or "").strip()
    if "linkedin.com/" in website.lower():
        return website
    custom_fields = contact.get("customFields") or contact.get("customField") or []
    if isinstance(custom_fields, list):
        for field in custom_fields:
            if not isinstance(field, dict):
                continue
            val = str(field.get("value") or field.get("field_value") or "").strip()
            if "linkedin.com/" in val.lower():
                return val
    elif isinstance(custom_fields, dict):
        for val in custom_fields.values():
            sval = str(val or "").strip()
            if "linkedin.com/" in sval.lower():
                return sval
    return ""


def _normalize_contact(raw: dict[str, Any]) -> dict[str, Any]:
    first = str(raw.get("firstName") or raw.get("firstNameRaw") or "").strip()
    last = str(raw.get("lastName") or raw.get("lastNameRaw") or "").strip()
    full_name = str(raw.get("contactName") or raw.get("name") or f"{first} {last}".strip()).strip()
    tags = _coerce_tags(raw.get("tags"))
    company = str(raw.get("companyName") or "").strip()
    date_added = raw.get("dateAdded") or raw.get("dateUpdated") or ""
    custom_fields = raw.get("customFields") or []
    return {
        "id": str(raw.get("id") or ""),
        "location_id": str(raw.get("locationId") or ""),
        "first_name": first,
        "last_name": last,
        "firstName": first,
        "lastName": last,
        "name": full_name,
        "contactName": full_name,
        "email": str(raw.get("email") or "").strip(),
        "phone": str(raw.get("phone") or "").strip(),
        "company_name": company,
        "companyName": company,
        "website": str(raw.get("website") or "").strip(),
        "linkedin_url": _extract_linkedin_url_from_contact(raw),
        "city": str(raw.get("city") or "").strip(),
        "state": str(raw.get("state") or "").strip(),
        "source": str(raw.get("source") or "").strip(),
        "tags": tags,
        "date_added": date_added,
        "dateAdded": date_added,
        "custom_fields": custom_fields,
        "customFields": custom_fields,
    }


class GhlEngine:
    """Real GoHighLevel API v2 engine pinned to https://services.leadconnectorhq.com."""

    def __init__(self, store: ToolsHubStore, http_client: httpx.AsyncClient | None = None) -> None:
        self._store = store
        self._http_client = http_client

    def _load_config(self, owner_scope: str) -> dict[str, Any]:
        stored = self._store.get_kv(owner_scope, _GHL_NAMESPACE, _CONFIG_KEY) or {}
        return {
            "location_id": str(stored.get("location_id") or ""),
            "location_name": str(stored.get("location_name") or ""),
            "auth_mode": str(stored.get("auth_mode") or "pit"),
            "default_pipeline_id": str(stored.get("default_pipeline_id") or ""),
            "default_stage_id": str(stored.get("default_stage_id") or ""),
            "default_workflow_id": str(stored.get("default_workflow_id") or ""),
            "default_tags": _coerce_tags(stored.get("default_tags") or ["momobot"]),
            "connected": bool(stored.get("connected", False)),
            "last_verified_at": stored.get("last_verified_at"),
            "last_error": stored.get("last_error"),
            "updated_at": stored.get("updated_at"),
        }

    def _save_config(self, owner_scope: str, config: dict[str, Any]) -> None:
        to_save = dict(config)
        to_save["updated_at"] = utc_now_iso()
        self._store.set_kv(owner_scope, _GHL_NAMESPACE, _CONFIG_KEY, to_save)

    def _load_stats(self, owner_scope: str) -> dict[str, Any]:
        stored = self._store.get_kv(owner_scope, _GHL_NAMESPACE, _STATS_KEY) or {}
        merged = dict(_DEFAULT_STATS)
        for key in _DEFAULT_STATS:
            if key in stored:
                merged[key] = stored[key]
        return merged

    def _bump_stats(self, owner_scope: str, **increments: int) -> None:
        stats = self._load_stats(owner_scope)
        for key, delta in increments.items():
            if key in stats and isinstance(stats[key], int):
                stats[key] = max(0, stats[key] + int(delta))
        stats["last_sync_at"] = utc_now_iso()
        self._store.set_kv(owner_scope, _GHL_NAMESPACE, _STATS_KEY, stats)

    def _require_credentials(self, owner_scope: str) -> tuple[str, str, dict[str, Any]]:
        config = self._load_config(owner_scope)
        token = self._store.get_secret(owner_scope, _GHL_NAMESPACE, _TOKEN_KEY)
        if not token:
            raise ToolsError(
                "ghl_not_configured",
                "GoHighLevel API token is not configured. Save a Private Integration Token or OAuth token first.",
                status_code=400,
            )
        location_id = validate_ghl_id(config.get("location_id"), "location_id", required=True)
        return token, location_id, config

    async def _request(
        self,
        owner_scope: str,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        token, _, config = self._require_credentials(owner_scope)
        if not path.startswith("/") or ".." in path or "?" in path or "#" in path:
            raise ToolsError("invalid_ghl_path", "Invalid GoHighLevel API path.", status_code=400)

        url = f"{GHL_API_BASE}{path}"
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc != GHL_API_HOST:
            raise ToolsError("ssrf_blocked", "Outbound request blocked by SSRF allowlist.", status_code=400)

        headers = {
            "Authorization": f"Bearer {token}",
            "Version": GHL_API_VERSION,
            "Accept": "application/json",
        }
        if json_body is not None:
            headers["Content-Type"] = "application/json"

        try:
            if self._http_client is not None:
                response = await self._http_client.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    headers=headers,
                )
            else:
                async with httpx.AsyncClient(timeout=20.0, follow_redirects=False) as client:
                    response = await client.request(
                        method,
                        url,
                        params=params,
                        json=json_body,
                        headers=headers,
                    )
        except httpx.HTTPError as exc:
            safe_err = _sanitize_error_text(str(exc), token)
            config["last_error"] = f"Network error contacting GHL API: {safe_err}"
            self._save_config(owner_scope, config)
            raise ToolsError(
                "ghl_network_error",
                f"GoHighLevel API request failed: {safe_err}",
                status_code=502,
            ) from exc

        self._bump_stats(owner_scope, api_calls=1)

        if response.status_code >= 400:
            raw_detail = ""
            try:
                err_json = response.json()
                if isinstance(err_json, dict):
                    raw_detail = str(err_json.get("message") or err_json.get("error") or err_json)
                else:
                    raw_detail = str(err_json)
            except Exception:
                raw_detail = response.text or ""
            safe_detail = _sanitize_error_text(raw_detail, token)
            code = "ghl_auth_error" if response.status_code in (401, 403) else "ghl_api_error"
            config["last_error"] = f"HTTP {response.status_code}: {safe_detail}"
            if response.status_code in (401, 403):
                config["connected"] = False
            self._save_config(owner_scope, config)
            raise ToolsError(
                code,
                f"GoHighLevel API returned HTTP {response.status_code}: {safe_detail or 'Request rejected'}",
                status_code=502,
            )

        if not response.content:
            return {}
        try:
            data = response.json()
            return data if isinstance(data, dict) else {"data": data}
        except ValueError:
            return {"raw": _sanitize_error_text(response.text, token)}

    def get_status(self, owner_scope: str) -> dict[str, Any]:
        config = self._load_config(owner_scope)
        token = self._store.get_secret(owner_scope, _GHL_NAMESPACE, _TOKEN_KEY)
        masked = self._store.mask_secret(token)
        configured = bool(token and config["location_id"])
        return {
            "configured": configured,
            "connected": bool(configured and config["connected"]),
            "has_token": bool(token),
            "api_token_masked": masked,
            "token_masked": masked,
            "location_id": config["location_id"],
            "location_name": config["location_name"],
            "auth_mode": config["auth_mode"],
            "api_base": GHL_API_BASE,
            "api_version": GHL_API_VERSION,
            "default_pipeline_id": config["default_pipeline_id"],
            "default_stage_id": config["default_stage_id"],
            "default_workflow_id": config["default_workflow_id"],
            "default_tags": config["default_tags"],
            "last_verified_at": config["last_verified_at"],
            "last_tested_at": config["last_verified_at"],
            "last_error": config["last_error"],
            "updated_at": config["updated_at"],
            "metrics": self.get_metrics(owner_scope),
        }

    def update_config(self, owner_scope: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ToolsError("invalid_payload", "Configuration payload must be a JSON object.", status_code=400)

        config = self._load_config(owner_scope)
        token_updated = False

        if "location_id" in payload:
            config["location_id"] = validate_ghl_id(payload.get("location_id"), "location_id", required=False)
            config["connected"] = False

        if "location_name" in payload:
            config["location_name"] = str(payload.get("location_name") or "").strip()[:160]

        if "auth_mode" in payload and payload.get("auth_mode") is not None:
            mode = str(payload.get("auth_mode")).strip().lower()
            if mode not in _VALID_AUTH_MODES:
                raise ToolsError("invalid_auth_mode", "auth_mode must be 'pit' or 'oauth'.", status_code=400)
            config["auth_mode"] = mode

        if "default_pipeline_id" in payload:
            config["default_pipeline_id"] = validate_ghl_id(
                payload.get("default_pipeline_id"),
                "default_pipeline_id",
                required=False,
            )

        if "default_stage_id" in payload:
            config["default_stage_id"] = validate_ghl_id(
                payload.get("default_stage_id"),
                "default_stage_id",
                required=False,
            )

        if "default_workflow_id" in payload:
            config["default_workflow_id"] = validate_ghl_id(
                payload.get("default_workflow_id"),
                "default_workflow_id",
                required=False,
            )

        if "default_tags" in payload:
            config["default_tags"] = _coerce_tags(payload.get("default_tags"))

        raw_token = payload.get("api_token")
        if raw_token is None and "pit_token" in payload:
            raw_token = payload.get("pit_token")
        if raw_token is None and "access_token" in payload:
            raw_token = payload.get("access_token")

        if raw_token is not None:
            token_str = str(raw_token).strip()
            if token_str and not token_str.startswith("••••"):
                if "\n" in token_str or "\r" in token_str:
                    raise ToolsError("invalid_token", "API token cannot contain newline characters.", status_code=400)
                self._store.set_secret(owner_scope, _GHL_NAMESPACE, _TOKEN_KEY, token_str)
                token_updated = True
                config["connected"] = False
                config["last_error"] = None

        self._save_config(owner_scope, config)
        self._store.audit(
            owner_scope,
            "ghl",
            "update_config",
            {
                "location_id": config["location_id"],
                "auth_mode": config["auth_mode"],
                "token_updated": token_updated,
            },
        )
        return self.get_status(owner_scope)

    def disconnect(self, owner_scope: str) -> dict[str, Any]:
        self._store.delete_secrets(owner_scope, _GHL_NAMESPACE)
        self._store.delete_kv(owner_scope, _GHL_NAMESPACE, _CONFIG_KEY)
        self._store.audit(owner_scope, "ghl", "disconnect", {})
        return {
            "disconnected": True,
            "status": self.get_status(owner_scope),
        }

    async def test_connection(self, owner_scope: str) -> dict[str, Any]:
        _, location_id, config = self._require_credentials(owner_scope)
        data = await self._request(owner_scope, "GET", f"/locations/{location_id}")
        loc = data.get("location") if isinstance(data.get("location"), dict) else data
        location_name = str(loc.get("name") or loc.get("companyName") or config["location_name"] or location_id).strip()
        verified_at = utc_now_iso()
        config["connected"] = True
        config["location_name"] = location_name
        config["last_verified_at"] = verified_at
        config["last_error"] = None
        self._save_config(owner_scope, config)
        self._store.audit(owner_scope, "ghl", "test_connection", {"location_id": location_id, "ok": True})
        return {
            "ok": True,
            "connected": True,
            "location_id": location_id,
            "location_name": location_name,
            "location": {
                "id": str(loc.get("id") or location_id),
                "name": location_name,
                "email": str(loc.get("email") or ""),
                "phone": str(loc.get("phone") or ""),
                "website": str(loc.get("website") or ""),
                "city": str(loc.get("city") or ""),
                "state": str(loc.get("state") or ""),
                "timezone": str(loc.get("timezone") or ""),
            },
            "api_base": GHL_API_BASE,
            "api_version": GHL_API_VERSION,
            "verified_at": verified_at,
            "detail": f"Verified GoHighLevel location {location_name} ({location_id}).",
            "status": self.get_status(owner_scope),
        }

    async def list_contacts(self, owner_scope: str, query: str = "", limit: int = 25) -> dict[str, Any]:
        _, location_id, _ = self._require_credentials(owner_scope)
        safe_limit = _clamp_limit(limit, default=25, maximum=100)
        params: dict[str, Any] = {
            "locationId": location_id,
            "limit": safe_limit,
        }
        q = str(query or "").strip()
        if q:
            params["query"] = q
        data = await self._request(owner_scope, "GET", "/contacts/", params=params)
        raw_contacts = data.get("contacts") if isinstance(data.get("contacts"), list) else []
        contacts = [_normalize_contact(item) for item in raw_contacts if isinstance(item, dict)]
        meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
        fallback_total = _safe_int(data.get("total"), len(contacts))
        total = _safe_int(meta.get("total"), fallback_total)
        return {
            "contacts": contacts,
            "total": total,
            "location_id": location_id,
            "query": q,
        }

    async def upsert_contact(self, owner_scope: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ToolsError("invalid_payload", "Contact payload must be a JSON object.", status_code=400)
        _, default_location_id, config = self._require_credentials(owner_scope)

        raw_loc = payload.get("location_id") or payload.get("locationId")
        location_id = validate_ghl_id(raw_loc, "location_id", required=True) if raw_loc else default_location_id

        first_name = str(payload.get("first_name") or payload.get("firstName") or "").strip()
        last_name = str(payload.get("last_name") or payload.get("lastName") or "").strip()
        name = str(payload.get("name") or f"{first_name} {last_name}".strip()).strip()
        email = str(payload.get("email") or "").strip()
        phone = str(payload.get("phone") or "").strip()

        if not (email or phone or name or first_name):
            raise ToolsError(
                "invalid_contact",
                "Contact requires at least one of email, phone, name, or first_name.",
                status_code=400,
            )

        tags = _coerce_tags(payload.get("tags"))
        if not tags and config["default_tags"]:
            tags = list(config["default_tags"])

        body: dict[str, Any] = {"locationId": location_id}
        if first_name:
            body["firstName"] = first_name
        if last_name:
            body["lastName"] = last_name
        if name:
            body["name"] = name
        if email:
            body["email"] = email
        if phone:
            body["phone"] = phone

        optional_map = {
            "companyName": payload.get("company_name") or payload.get("companyName") or payload.get("company"),
            "website": payload.get("website"),
            "source": payload.get("source") or "MomoBot Tools Hub",
            "address1": payload.get("address1") or payload.get("address"),
            "city": payload.get("city"),
            "state": payload.get("state"),
            "postalCode": payload.get("postal_code") or payload.get("postalCode"),
            "country": payload.get("country"),
        }
        for key, value in optional_map.items():
            if value is not None and str(value).strip():
                body[key] = str(value).strip()
        if tags:
            body["tags"] = tags
        if isinstance(payload.get("custom_fields") or payload.get("customFields"), list):
            body["customFields"] = payload.get("custom_fields") or payload.get("customFields")

        data = await self._request(owner_scope, "POST", "/contacts/upsert", json_body=body)
        raw_contact = data.get("contact") if isinstance(data.get("contact"), dict) else data
        normalized = _normalize_contact(raw_contact)
        contact_id = normalized["id"] or str(data.get("id") or "")
        self._bump_stats(owner_scope, contacts_synced=1)
        self._store.audit(
            owner_scope,
            "ghl",
            "upsert_contact",
            {"location_id": location_id, "contact_id": contact_id, "new": bool(data.get("new", False))},
        )
        return {
            "contact": normalized,
            "contact_id": contact_id,
            "new": bool(data.get("new", False)),
            "location_id": location_id,
        }

    async def list_pipelines(self, owner_scope: str) -> dict[str, Any]:
        _, location_id, _ = self._require_credentials(owner_scope)
        data = await self._request(
            owner_scope,
            "GET",
            "/opportunities/pipelines",
            params={"locationId": location_id},
        )
        raw_pipelines = data.get("pipelines") if isinstance(data.get("pipelines"), list) else []
        pipelines: list[dict[str, Any]] = []
        for pipe in raw_pipelines:
            if not isinstance(pipe, dict):
                continue
            raw_stages = pipe.get("stages") if isinstance(pipe.get("stages"), list) else []
            stages = [
                {
                    "id": str(stage.get("id") or ""),
                    "name": str(stage.get("name") or ""),
                    "position": _safe_int(stage.get("position"), idx),
                }
                for idx, stage in enumerate(raw_stages)
                if isinstance(stage, dict)
            ]
            pipelines.append(
                {
                    "id": str(pipe.get("id") or ""),
                    "name": str(pipe.get("name") or ""),
                    "stages": stages,
                }
            )
        return {
            "pipelines": pipelines,
            "total": len(pipelines),
            "location_id": location_id,
        }

    async def create_opportunity(self, owner_scope: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ToolsError("invalid_payload", "Opportunity payload must be a JSON object.", status_code=400)

        config = self._load_config(owner_scope)
        raw_pipeline = payload.get("pipeline_id") or payload.get("pipelineId") or config.get("default_pipeline_id")
        pipeline_id = validate_ghl_id(raw_pipeline, "pipeline_id", required=True)

        raw_stage = (
            payload.get("stage_id")
            or payload.get("pipelineStageId")
            or payload.get("stageId")
            or config.get("default_stage_id")
        )
        stage_id = validate_ghl_id(raw_stage, "stage_id", required=False)

        raw_contact = payload.get("contact_id") or payload.get("contactId")
        contact_id = validate_ghl_id(raw_contact, "contact_id", required=True)

        name = str(payload.get("name") or "").strip()
        if not name:
            raise ToolsError("invalid_opportunity", "Opportunity name is required.", status_code=400)

        status = str(payload.get("status") or "open").strip().lower()
        if status not in _VALID_OPP_STATUSES:
            raise ToolsError(
                "invalid_opportunity_status",
                "status must be one of: open, won, lost, abandoned.",
                status_code=400,
            )

        monetary_value = _coerce_non_negative_float(
            payload.get("monetary_value") if "monetary_value" in payload else payload.get("monetaryValue"),
            "monetary_value",
            default=0.0,
        )

        _, location_id, _ = self._require_credentials(owner_scope)
        body: dict[str, Any] = {
            "pipelineId": pipeline_id,
            "locationId": location_id,
            "name": name[:200],
            "status": status,
            "contactId": contact_id,
            "monetaryValue": monetary_value,
            "source": str(payload.get("source") or "MomoBot Tools Hub").strip()[:120],
        }
        if stage_id:
            body["pipelineStageId"] = stage_id

        data = await self._request(owner_scope, "POST", "/opportunities/", json_body=body)
        opp = data.get("opportunity") if isinstance(data.get("opportunity"), dict) else data
        opp_id = str(opp.get("id") or data.get("id") or "")
        self._bump_stats(owner_scope, opportunities_created=1)
        self._store.audit(
            owner_scope,
            "ghl",
            "create_opportunity",
            {
                "location_id": location_id,
                "opportunity_id": opp_id,
                "pipeline_id": pipeline_id,
                "contact_id": contact_id,
                "monetary_value": monetary_value,
            },
        )
        return {
            "opportunity": {
                "id": opp_id,
                "name": str(opp.get("name") or name),
                "pipeline_id": str(opp.get("pipelineId") or pipeline_id),
                "stage_id": str(opp.get("pipelineStageId") or stage_id),
                "contact_id": str(opp.get("contactId") or contact_id),
                "status": str(opp.get("status") or status),
                "monetary_value": _safe_float(opp.get("monetaryValue"), monetary_value),
                "source": str(opp.get("source") or body["source"]),
            },
            "opportunity_id": opp_id,
            "location_id": location_id,
        }

    async def list_workflows(self, owner_scope: str) -> dict[str, Any]:
        _, location_id, _ = self._require_credentials(owner_scope)
        data = await self._request(
            owner_scope,
            "GET",
            "/workflows/",
            params={"locationId": location_id},
        )
        raw_workflows = data.get("workflows") if isinstance(data.get("workflows"), list) else []
        workflows = [
            {
                "id": str(wf.get("id") or ""),
                "name": str(wf.get("name") or ""),
                "status": str(wf.get("status") or "draft"),
                "version": wf.get("version"),
                "updated_at": wf.get("updatedAt") or wf.get("createdAt") or "",
            }
            for wf in raw_workflows
            if isinstance(wf, dict)
        ]
        return {
            "workflows": workflows,
            "total": len(workflows),
            "location_id": location_id,
        }

    async def trigger_workflow(
        self,
        owner_scope: str,
        contact_id: str,
        workflow_id: str,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        safe_contact_id = validate_ghl_id(contact_id, "contact_id", required=True)
        safe_workflow_id = validate_ghl_id(workflow_id, "workflow_id", required=True)
        _, location_id, _ = self._require_credentials(owner_scope)

        path = f"/contacts/{safe_contact_id}/workflow/{safe_workflow_id}"
        endpoint = f"{GHL_API_BASE}{path}"
        if dry_run:
            self._store.audit(
                owner_scope,
                "ghl",
                "trigger_workflow_dry_run",
                {"contact_id": safe_contact_id, "workflow_id": safe_workflow_id},
            )
            return {
                "ok": True,
                "dry_run": True,
                "triggered": False,
                "contact_id": safe_contact_id,
                "workflow_id": safe_workflow_id,
                "location_id": location_id,
                "endpoint": endpoint,
                "api_version": GHL_API_VERSION,
                "detail": f"Dry run validated for contact {safe_contact_id} and workflow {safe_workflow_id}.",
            }

        data = await self._request(owner_scope, "POST", path, json_body={})
        self._bump_stats(owner_scope, workflows_triggered=1)
        self._store.audit(
            owner_scope,
            "ghl",
            "trigger_workflow",
            {"contact_id": safe_contact_id, "workflow_id": safe_workflow_id},
        )
        return {
            "ok": True,
            "dry_run": False,
            "triggered": True,
            "contact_id": safe_contact_id,
            "workflow_id": safe_workflow_id,
            "location_id": location_id,
            "endpoint": endpoint,
            "detail": f"Triggered workflow {safe_workflow_id} for contact {safe_contact_id}.",
            "response": data,
        }

    async def list_conversations(self, owner_scope: str, query: str = "", limit: int = 20) -> dict[str, Any]:
        _, location_id, _ = self._require_credentials(owner_scope)
        safe_limit = _clamp_limit(limit, default=20, maximum=100)
        params: dict[str, Any] = {
            "locationId": location_id,
            "limit": safe_limit,
        }
        q = str(query or "").strip()
        if q:
            params["query"] = q
        data = await self._request(owner_scope, "GET", "/conversations/search", params=params)
        raw_convs = data.get("conversations") if isinstance(data.get("conversations"), list) else []
        conversations = [
            {
                "id": str(conv.get("id") or ""),
                "contact_id": str(conv.get("contactId") or ""),
                "contactId": str(conv.get("contactId") or ""),
                "contact_name": str(conv.get("contactName") or conv.get("fullName") or ""),
                "contactName": str(conv.get("contactName") or conv.get("fullName") or ""),
                "fullName": str(conv.get("fullName") or conv.get("contactName") or ""),
                "email": str(conv.get("email") or ""),
                "phone": str(conv.get("phone") or ""),
                "type": str(conv.get("type") or ""),
                "unread_count": _safe_int(conv.get("unreadCount"), 0),
                "unreadCount": _safe_int(conv.get("unreadCount"), 0),
                "last_message_body": str(conv.get("lastMessageBody") or ""),
                "lastMessageBody": str(conv.get("lastMessageBody") or ""),
                "last_message_type": str(conv.get("lastMessageType") or ""),
                "last_message_date": conv.get("lastMessageDate") or conv.get("dateUpdated") or "",
                "lastMessageDate": conv.get("lastMessageDate") or conv.get("dateUpdated") or "",
            }
            for conv in raw_convs
            if isinstance(conv, dict)
        ]
        total = _safe_int(data.get("total"), len(conversations))
        return {
            "conversations": conversations,
            "total": total,
            "location_id": location_id,
            "query": q,
        }

    async def list_custom_fields(self, owner_scope: str) -> dict[str, Any]:
        _, location_id, _ = self._require_credentials(owner_scope)
        data = await self._request(owner_scope, "GET", f"/locations/{location_id}/customFields")
        raw_fields = data.get("customFields") if isinstance(data.get("customFields"), list) else []
        fields = [
            {
                "id": str(field.get("id") or ""),
                "name": str(field.get("name") or ""),
                "field_key": str(field.get("fieldKey") or ""),
                "fieldKey": str(field.get("fieldKey") or ""),
                "data_type": str(field.get("dataType") or ""),
                "dataType": str(field.get("dataType") or ""),
                "model": str(field.get("model") or "contact"),
                "placeholder": str(field.get("placeholder") or ""),
            }
            for field in raw_fields
            if isinstance(field, dict)
        ]
        return {
            "custom_fields": fields,
            "total": len(fields),
            "location_id": location_id,
        }

    async def pull_contacts_to_linkedin(
        self,
        owner_scope: str,
        linkedin: LinkedInEngine,
        campaign_id: str,
        query: str = "",
        tag: str = "",
        limit: int = 25,
    ) -> dict[str, Any]:
        if not str(campaign_id or "").strip():
            raise ToolsError("invalid_campaign_id", "campaign_id is required.", status_code=400)

        contacts_res = await self.list_contacts(owner_scope, query=query, limit=limit)
        contacts = contacts_res["contacts"]

        tag_filter = str(tag or "").strip().lower()
        if tag_filter:
            contacts = [c for c in contacts if any(tag_filter in str(t).lower() for t in c.get("tags", []))]

        prospect_rows: list[dict[str, Any]] = []
        for contact in contacts:
            prospect_rows.append(
                {
                    "first_name": contact["first_name"],
                    "last_name": contact["last_name"],
                    "full_name": contact["name"],
                    "email": contact["email"],
                    "company": contact["company_name"],
                    "title": "",
                    "city": contact["city"],
                    "state": contact["state"],
                    "linkedin_url": contact["linkedin_url"],
                    "ghl_contact_id": contact["id"],
                    "tags": contact["tags"],
                    "notes": f"Pulled from GoHighLevel location {contacts_res['location_id']}",
                }
            )

        if prospect_rows:
            import_result = linkedin.import_prospects(
                owner_scope,
                campaign_id,
                prospects=prospect_rows,
            )
            self._bump_stats(owner_scope, linkedin_pulled=len(prospect_rows))
        else:
            import_result = {"imported": 0, "skipped_duplicates": 0, "prospects": []}

        self._store.audit(
            owner_scope,
            "ghl",
            "pull_contacts_to_linkedin",
            {
                "campaign_id": campaign_id,
                "matched_contacts": len(prospect_rows),
                "tag_filter": tag_filter,
            },
        )
        return {
            "campaign_id": campaign_id,
            "imported": int(import_result.get("imported") or 0),
            "matched_contacts": len(prospect_rows),
            "duplicates_skipped": int(import_result.get("duplicates_skipped") or import_result.get("skipped_duplicates") or 0),
            "pulled_contacts": len(prospect_rows),
            "tag_filter": tag_filter,
            "import_result": import_result,
        }

    async def push_linkedin_prospect(
        self,
        owner_scope: str,
        linkedin: LinkedInEngine,
        prospect_id: str,
        tags: list[str] | None = None,
        pipeline_id: str | None = None,
        stage_id: str | None = None,
        monetary_value: float = 0.0,
        workflow_id: str | None = None,
    ) -> dict[str, Any]:
        safe_pipeline_id = validate_ghl_id(pipeline_id, "pipeline_id", required=False) if pipeline_id is not None else ""
        safe_stage_id = validate_ghl_id(stage_id, "stage_id", required=False) if stage_id is not None else ""
        safe_workflow_id = validate_ghl_id(workflow_id, "workflow_id", required=False) if workflow_id is not None else ""
        safe_value = _coerce_non_negative_float(monetary_value, "monetary_value", default=0.0)

        prospect = linkedin.get_prospect(owner_scope, prospect_id)
        config = self._load_config(owner_scope)

        merged_tags = _coerce_tags(
            list(config["default_tags"])
            + ["linkedin", "momobot-linkedin"]
            + (prospect.get("tags") if isinstance(prospect.get("tags"), list) else [])
            + (tags or [])
        )
        if prospect.get("status"):
            merged_tags = _coerce_tags(merged_tags + [f"li-{prospect['status']}"])

        contact_payload: dict[str, Any] = {
            "first_name": prospect.get("first_name") or "",
            "last_name": prospect.get("last_name") or "",
            "name": prospect.get("full_name") or f"{prospect.get('first_name', '')} {prospect.get('last_name', '')}".strip(),
            "email": prospect.get("email") or "",
            "company_name": prospect.get("company") or "",
            "website": prospect.get("linkedin_url") or "",
            "city": prospect.get("city") or "",
            "state": prospect.get("state") or "",
            "source": "MomoBot LinkedIn Outreach",
            "tags": merged_tags,
        }
        upsert_result = await self.upsert_contact(owner_scope, contact_payload)
        contact_id = upsert_result["contact_id"]

        eff_pipeline = safe_pipeline_id or (config["default_pipeline_id"] if safe_value > 0 else "")
        eff_stage = safe_stage_id or config["default_stage_id"]

        opportunity_result: dict[str, Any] | None = None
        if eff_pipeline and contact_id:
            opp_name = f"{prospect.get('company') or prospect.get('full_name') or 'LinkedIn Prospect'} - LinkedIn Outreach"
            opportunity_result = await self.create_opportunity(
                owner_scope,
                {
                    "pipeline_id": eff_pipeline,
                    "stage_id": eff_stage,
                    "contact_id": contact_id,
                    "name": opp_name,
                    "monetary_value": safe_value,
                    "source": "MomoBot LinkedIn Outreach",
                },
            )

        workflow_result: dict[str, Any] | None = None
        eff_workflow = safe_workflow_id or ""
        if eff_workflow and contact_id:
            workflow_result = await self.trigger_workflow(
                owner_scope,
                contact_id,
                eff_workflow,
                dry_run=False,
            )

        self._bump_stats(owner_scope, linkedin_pushed=1)
        self._store.audit(
            owner_scope,
            "ghl",
            "push_linkedin_prospect",
            {
                "prospect_id": prospect_id,
                "contact_id": contact_id,
                "opportunity_created": opportunity_result is not None,
                "workflow_triggered": workflow_result is not None,
            },
        )
        return {
            "ok": True,
            "prospect_id": prospect_id,
            "contact_id": contact_id,
            "contact": upsert_result["contact"],
            "opportunity": opportunity_result["opportunity"] if opportunity_result else None,
            "opportunity_id": opportunity_result["opportunity_id"] if opportunity_result else None,
            "workflow": workflow_result,
            "workflow_triggered": workflow_result is not None,
            "detail": f"Synced LinkedIn prospect {prospect_id} to GoHighLevel contact {contact_id}.",
        }

    def get_metrics(self, owner_scope: str) -> dict[str, Any]:
        config = self._load_config(owner_scope)
        token = self._store.get_secret(owner_scope, _GHL_NAMESPACE, _TOKEN_KEY)
        stats = self._load_stats(owner_scope)
        configured = bool(token and config["location_id"])
        return {
            "configured": configured,
            "connected": bool(configured and config["connected"]),
            "location_id": config["location_id"],
            "location_name": config["location_name"],
            "api_calls": int(stats["api_calls"]),
            "contacts_synced": int(stats["contacts_synced"]),
            "opportunities_created": int(stats["opportunities_created"]),
            "workflows_triggered": int(stats["workflows_triggered"]),
            "linkedin_pulled": int(stats["linkedin_pulled"]),
            "linkedin_pushed": int(stats["linkedin_pushed"]),
            "last_sync_at": stats["last_sync_at"],
        }
