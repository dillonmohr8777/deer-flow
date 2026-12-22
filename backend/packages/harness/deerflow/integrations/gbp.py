"""Google Business Profile (GBP) API client, Oct 6 2026 Maps Policy guard, and approval contracts.

Talks directly to Google's official Business Profile APIs using OAuth2 refresh-token
credentials (``GBP_OAUTH_CLIENT_ID``, ``GBP_OAUTH_CLIENT_SECRET``, ``GBP_REFRESH_TOKEN``):
- Account Management API v1 (``mybusinessaccountmanagement.googleapis.com/v1``)
- Business Information API v1 (``mybusinessbusinessinformation.googleapis.com/v1``)
- My Business API v4 (``mybusiness.googleapis.com/v4``) for Local Posts & Reviews
- Business Profile Performance API v1 (``businessprofileperformance.googleapis.com/v1``)

Nothing mutates an external Business Profile before an active workspace owner/admin
approves the pending action in the web Approvals inbox.

Safety invariants:
- Fail-closed when OAuth credentials are unset or blank (zero network calls).
- Supports dry-run mode (``GBP_DRY_RUN=true`` or ``payload.dry_run=True``);
  an operator-set ``GBP_DRY_RUN=true`` cannot be disabled by a payload.
- Optional ``GBP_ALLOWED_LOCATION_NAMES`` allowlist pins allowed location resource names.
- Live publishing requires an active workspace-scoped approval and explicit
  ``GBP_WORKSPACE_LOCATIONS`` binding (workspace -> allowed location resource names).
- Enforces Google's Oct 6, 2026 Maps listing/post policy: rejects phone numbers,
  email addresses, raw URLs, and direct CTA phrases inside GBP post body text
  (guides callers to use structured Call-to-Action buttons instead).
- OAuth secrets, bearer/access tokens, refresh tokens, and URL credentials/queries
  are scrubbed from all logs, errors, and stored receipts.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx

from deerflow.approvals.workflow import InvalidPayloadError, register_action_type

GBP_POST_ACTION_TYPE = "gbp_post"
GBP_REVIEW_REPLY_ACTION_TYPE = "gbp_review_reply"
GBP_PHOTO_ACTION_TYPE = "gbp_photo"
GBP_QA_ANSWER_ACTION_TYPE = "gbp_qa_answer"
GBP_HOURS_UPDATE_ACTION_TYPE = "gbp_hours_update"

GBP_PHOTO_CATEGORIES = ("COVER", "PROFILE", "ADDITIONAL", "INTERIOR", "EXTERIOR", "PRODUCT", "AT_WORK", "TEAM")
GBP_DAYS_OF_WEEK = ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY")
_HHMM_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_QUESTION_NAME_RE = re.compile(r"^accounts/[0-9]{1,32}/locations/[0-9]{1,32}/questions/[A-Za-z0-9_=-]{1,256}$")
_ALLOWED_PHOTO_PAYLOAD_KEYS = frozenset({"media_url", "mediaUrl", "category", "description", "dry_run", "dryRun", "loop"})
_ALLOWED_QA_PAYLOAD_KEYS = frozenset({"answer", "text", "dry_run", "dryRun", "loop"})
_ALLOWED_HOURS_PAYLOAD_KEYS = frozenset({"regular_hours", "regularHours", "special_hours", "specialHours", "note", "dry_run", "dryRun", "loop"})

DEFAULT_OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
DEFAULT_ACCOUNT_API_BASE_URL = "https://mybusinessaccountmanagement.googleapis.com/v1"
DEFAULT_INFO_API_BASE_URL = "https://mybusinessbusinessinformation.googleapis.com/v1"
DEFAULT_V4_API_BASE_URL = "https://mybusiness.googleapis.com/v4"
DEFAULT_PERFORMANCE_API_BASE_URL = "https://businessprofileperformance.googleapis.com/v1"
DEFAULT_TIMEOUT_SECONDS = 30.0

GBP_OAUTH_CLIENT_ID_ENV = "GBP_OAUTH_CLIENT_ID"
GBP_OAUTH_CLIENT_SECRET_ENV = "GBP_OAUTH_CLIENT_SECRET"
GBP_REFRESH_TOKEN_ENV = "GBP_REFRESH_TOKEN"
GBP_DRY_RUN_ENV = "GBP_DRY_RUN"
GBP_ALLOWED_LOCATION_NAMES_ENV = "GBP_ALLOWED_LOCATION_NAMES"
GBP_WORKSPACE_LOCATIONS_ENV = "GBP_WORKSPACE_LOCATIONS"
GBP_API_TIMEOUT_ENV = "GBP_API_TIMEOUT_SECONDS"
GBP_OAUTH_TOKEN_URL_ENV = "GBP_OAUTH_TOKEN_URL"
GBP_ACCOUNT_API_BASE_URL_ENV = "GBP_ACCOUNT_API_BASE_URL"
GBP_INFO_API_BASE_URL_ENV = "GBP_INFO_API_BASE_URL"
GBP_V4_API_BASE_URL_ENV = "GBP_V4_API_BASE_URL"
GBP_PERFORMANCE_API_BASE_URL_ENV = "GBP_PERFORMANCE_API_BASE_URL"

TRUTHY_ENV_VALUES = frozenset({"1", "true", "yes", "on"})

GBP_TOPIC_TYPES = ("STANDARD", "EVENT", "OFFER")
GBP_TOPIC_ALIASES: dict[str, str] = {
    "standard": "STANDARD",
    "whats_new": "STANDARD",
    "what_s_new": "STANDARD",
    "update": "STANDARD",
    "event": "EVENT",
    "offer": "OFFER",
}

GBP_CTA_ACTION_TYPES = ("BOOK", "ORDER", "SHOP", "LEARN_MORE", "SIGN_UP", "CALL")
GBP_CTA_ALIASES: dict[str, str] = {
    "book": "BOOK",
    "order": "ORDER",
    "shop": "SHOP",
    "learn_more": "LEARN_MORE",
    "learn-more": "LEARN_MORE",
    "sign_up": "SIGN_UP",
    "signup": "SIGN_UP",
    "sign-up": "SIGN_UP",
    "call": "CALL",
}

DAILY_PERFORMANCE_METRICS = (
    "BUSINESS_IMPRESSIONS_DESKTOP_MAPS",
    "BUSINESS_IMPRESSIONS_MOBILE_MAPS",
    "BUSINESS_IMPRESSIONS_DESKTOP_SEARCH",
    "BUSINESS_IMPRESSIONS_MOBILE_SEARCH",
    "WEBSITE_CLICKS",
    "CALL_CLICKS",
    "BUSINESS_DIRECTION_REQUESTS",
)

_LOCATION_NAME_RE = re.compile(r"^accounts/[0-9]{1,32}/locations/[0-9]{1,32}$")
_REVIEW_NAME_RE = re.compile(r"^accounts/[0-9]{1,32}/locations/[0-9]{1,32}/reviews/[A-Za-z0-9_=-]{1,256}$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Google Oct 6, 2026 Maps Policy patterns for GBP Local Post body text.
_PHONE_IN_TEXT_RE = re.compile(
    r"(?<!\d)(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]?\d{3}[-.\s]?\d{4}(?!\d)"
)
_EMAIL_IN_TEXT_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_URL_IN_TEXT_RE = re.compile(r"(?i)\b(?:https?://|www\.)\S+")
_BANNED_DIRECT_CTA_RE = re.compile(
    r"(?i)\b(?:call\s+now|call\s+today|call\s+us\s+today|contact\s+us\s+today|text\s+us\s+now|dm\s+us\s+now)\b"
)

_CREDENTIAL_KEY_RE = re.compile(
    r"(?:api[_-]?key|access[_-]?token|refresh[_-]?token|auth(?:orization)?|bearer|password|passwd|secret|private[_-]?key|client[_-]?secret|cookie)",
    re.IGNORECASE,
)
_INLINE_SECRET_RE = re.compile(
    r"(Bearer\s+[\w.~+/=-]{6,}|ya29\.[\w._-]{10,}|1//[\w._-]{10,}|GOCSPX-[\w._-]{8,}|(?i:(?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|token|password|secret)\s*[:=]\s*)\S+)"
)
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

_ALLOWED_POST_PAYLOAD_KEYS = frozenset(
    {
        "summary",
        "text",
        "topic_type",
        "topicType",
        "language_code",
        "languageCode",
        "cta_action",
        "ctaAction",
        "cta_url",
        "ctaUrl",
        "media_url",
        "mediaUrl",
        "event_title",
        "eventTitle",
        "event_start_date",
        "eventStartDate",
        "event_end_date",
        "eventEndDate",
        "offer_coupon_code",
        "offerCouponCode",
        "offer_redeem_url",
        "offerRedeemUrl",
        "offer_terms",
        "offerTerms",
        "dry_run",
        "dryRun",
        "loop",
    }
)
_ALLOWED_REVIEW_REPLY_PAYLOAD_KEYS = frozenset({"comment", "text", "dry_run", "dryRun", "loop"})
_ALLOWED_LOOP_KEYS = frozenset({"client", "source_link", "draft_ref", "thread"})


class GbpError(RuntimeError):
    """Base error for Google Business Profile API operations."""


class GbpNotConfiguredError(GbpError):
    """Raised when GBP OAuth credentials are unset or incomplete."""


class GbpAuthError(GbpError):
    """Raised on OAuth token refresh failure or HTTP 401/403 from Google."""


class GbpRateLimitError(GbpError):
    """Raised on HTTP 429 from Google Business Profile APIs."""

    def __init__(self, message: str, *, retry_after: str | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class GbpAPIError(GbpError):
    """Raised on non-200 HTTP responses or malformed payloads from Google."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class GbpNetworkError(GbpError):
    """Raised on connection/timeout failures before response settlement."""


class GbpOutcomeUnknownError(GbpError):
    """Raised when a mutating Google call may have succeeded server-side.

    Callers MUST NOT automatically retry once this is raised; the approval row
    stays ``approved`` with ``state="outcome_unknown"`` for manual reconciliation.
    """


def scrub_gbp_secret(text: str, secrets_to_mask: Iterable[str | None] = ()) -> str:
    """Redact OAuth secrets, bearer tokens, refresh tokens, and URL query credentials."""
    if not text:
        return ""
    cleaned = str(text)
    for secret in secrets_to_mask:
        s = (secret or "").strip()
        if s:
            cleaned = cleaned.replace(s, "[REDACTED]")
    cleaned = _INLINE_SECRET_RE.sub("[REDACTED]", cleaned)
    # Strip query strings and embedded userinfo from any URLs in error messages.
    cleaned = re.sub(
        r"https?://[^\s'\"<>]+",
        lambda m: _sanitize_url_for_log(m.group(0)),
        cleaned,
    )
    return cleaned


def _sanitize_url_for_log(raw_url: str) -> str:
    from urllib.parse import parse_qsl, urlencode

    try:
        parsed = urlparse(raw_url)
    except ValueError:
        return "[REDACTED_URL]"
    if not parsed.scheme or not parsed.netloc:
        return raw_url
    host = parsed.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = host
    try:
        if parsed.port is not None:
            netloc = f"{host}:{parsed.port}"
    except ValueError:
        return "[REDACTED_URL]"
    if not parsed.query:
        return urlunparse((parsed.scheme, netloc, parsed.path, "", "", ""))
    safe_pairs: list[tuple[str, str]] = []
    for k, v in parse_qsl(parsed.query, keep_blank_values=True):
        if _CREDENTIAL_KEY_RE.search(k) or _INLINE_SECRET_RE.search(v):
            safe_pairs.append((k, "[REDACTED]"))
        else:
            safe_pairs.append((k, v))
    return urlunparse((parsed.scheme, netloc, parsed.path, "", urlencode(safe_pairs), ""))


def sanitize_gbp_receipt_value(value: Any, *, secrets_to_mask: Iterable[str | None] = ()) -> Any:
    """Recursively strip secrets and credential-like keys from stored receipts."""
    if isinstance(value, str):
        return scrub_gbp_secret(value, secrets_to_mask)
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for k, v in value.items():
            ks = str(k)
            if _CREDENTIAL_KEY_RE.search(ks):
                out[ks] = "[REDACTED]"
            else:
                out[ks] = sanitize_gbp_receipt_value(v, secrets_to_mask=secrets_to_mask)
        return out
    if isinstance(value, list):
        return [sanitize_gbp_receipt_value(item, secrets_to_mask=secrets_to_mask) for item in value]
    return value


def _validate_http_url(raw: str, field_name: str, *, allow_loopback_http: bool = False) -> str:
    value = raw.strip()
    if not value:
        raise InvalidPayloadError(f"{field_name} must be a non-empty URL")
    if len(value) > 2048:
        raise InvalidPayloadError(f"{field_name} exceeds maximum URL length")
    if any(ch.isspace() or ord(ch) < 32 for ch in value):
        raise InvalidPayloadError(f"{field_name} contains invalid whitespace or control characters")
    try:
        parsed = urlparse(value)
        _ = parsed.port
    except ValueError as exc:
        raise InvalidPayloadError(f"{field_name} is not a valid URL") from exc
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if not host:
        raise InvalidPayloadError(f"{field_name} must include a hostname")
    if parsed.username or parsed.password:
        raise InvalidPayloadError(f"{field_name} must not contain embedded credentials")
    if scheme == "https":
        return value
    if allow_loopback_http and scheme == "http" and host in _LOOPBACK_HOSTS:
        return value
    raise InvalidPayloadError(f"{field_name} must use https://")


def validate_location_name(raw: str) -> str:
    value = (raw or "").strip()
    if not _LOCATION_NAME_RE.fullmatch(value):
        raise InvalidPayloadError(
            "GBP location name must match 'accounts/<digits>/locations/<digits>'"
        )
    return value


def validate_review_name(raw: str) -> str:
    value = (raw or "").strip()
    if not _REVIEW_NAME_RE.fullmatch(value):
        raise InvalidPayloadError(
            "GBP review name must match 'accounts/<digits>/locations/<digits>/reviews/<review_id>'"
        )
    return value


def location_name_from_review_name(review_name: str) -> str:
    validated = validate_review_name(review_name)
    return validated.rsplit("/reviews/", 1)[0]


def location_id_from_location_name(location_name: str) -> str:
    validated = validate_location_name(location_name)
    return validated.rsplit("/locations/", 1)[1]


def check_maps_post_policy(summary: str) -> list[str]:
    """Check GBP Local Post summary text against Google's Oct 6, 2026 Maps Policy.

    Returns a list of human-readable policy violations (empty list = compliant).
    """
    violations: list[str] = []
    if _PHONE_IN_TEXT_RE.search(summary):
        violations.append(
            "Phone numbers are not allowed inside GBP post text (Google Maps policy); use cta_action='CALL' instead"
        )
    if _EMAIL_IN_TEXT_RE.search(summary):
        violations.append(
            "Email addresses are not allowed inside GBP post text (Google Maps policy)"
        )
    if _URL_IN_TEXT_RE.search(summary):
        violations.append(
            "Raw URLs are not allowed inside GBP post text (Google Maps policy); put the link in cta_url instead"
        )
    if _BANNED_DIRECT_CTA_RE.search(summary):
        violations.append(
            "Direct call-to-action phrases ('call now', 'call today', 'contact us today') are not allowed in GBP post text; use the structured CTA button instead"
        )
    return violations


def env_gbp_dry_run_enabled(env: Mapping[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    raw = (source.get(GBP_DRY_RUN_ENV) or "").strip().lower()
    return raw in TRUTHY_ENV_VALUES


def parse_allowed_location_names(env: Mapping[str, str] | None = None) -> frozenset[str] | None:
    """Return optional global allowlist from ``GBP_ALLOWED_LOCATION_NAMES``.

    Returns ``None`` when the variable is unset; fails closed (raises
    ``InvalidPayloadError``) if set to blank/invalid entries so an operator
    misconfiguration never silently widens scope.
    """
    source = os.environ if env is None else env
    if GBP_ALLOWED_LOCATION_NAMES_ENV not in source:
        return None
    raw = source.get(GBP_ALLOWED_LOCATION_NAMES_ENV) or ""
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    if not parts:
        raise InvalidPayloadError(
            f"{GBP_ALLOWED_LOCATION_NAMES_ENV} is set but contains no valid GBP location resource names"
        )
    validated = frozenset(validate_location_name(part) for part in parts)
    return validated


def parse_workspace_location_map(env: Mapping[str, str] | None = None) -> dict[str, frozenset[str]] | None:
    """Parse ``GBP_WORKSPACE_LOCATIONS`` JSON mapping ``{workspace_id: [location_names]}``.

    Returns ``None`` when unset. Raises ``InvalidPayloadError`` on malformed JSON,
    non-dict structure, empty workspace IDs, or invalid location resource names.
    """
    source = os.environ if env is None else env
    if GBP_WORKSPACE_LOCATIONS_ENV not in source:
        return None
    raw = (source.get(GBP_WORKSPACE_LOCATIONS_ENV) or "").strip()
    if not raw:
        raise InvalidPayloadError(f"{GBP_WORKSPACE_LOCATIONS_ENV} is set but blank")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise InvalidPayloadError(f"{GBP_WORKSPACE_LOCATIONS_ENV} must be valid JSON") from exc
    if not isinstance(parsed, dict) or not parsed:
        raise InvalidPayloadError(f"{GBP_WORKSPACE_LOCATIONS_ENV} must be a non-empty JSON object")
    out: dict[str, frozenset[str]] = {}
    for ws_id, locs in parsed.items():
        if not isinstance(ws_id, str) or not ws_id.strip():
            raise InvalidPayloadError(f"{GBP_WORKSPACE_LOCATIONS_ENV} keys must be non-empty workspace IDs")
        if isinstance(locs, str):
            loc_list = [locs]
        elif isinstance(locs, list) and locs and all(isinstance(item, str) for item in locs):
            loc_list = locs
        else:
            raise InvalidPayloadError(
                f"{GBP_WORKSPACE_LOCATIONS_ENV}[{ws_id!r}] must be a non-empty string or list of GBP location names"
            )
        out[ws_id.strip()] = frozenset(validate_location_name(item) for item in loc_list)
    return out


def _coalesce_alias(payload: Mapping[str, Any], primary: str, alias: str, *, allow_bool: bool = False) -> Any:
    has_primary = primary in payload and payload[primary] is not None
    has_alias = alias in payload and payload[alias] is not None
    if has_primary and has_alias:
        if payload[primary] != payload[alias]:
            raise InvalidPayloadError(f"Conflicting values for {primary!r} and {alias!r}")
        return payload[primary]
    val = payload[primary] if has_primary else (payload[alias] if has_alias else None)
    if allow_bool and val is not None and not isinstance(val, bool):
        raise InvalidPayloadError(f"{primary} must be a boolean")
    return val


def _validate_loop_provenance(loop_value: Any) -> dict[str, Any] | None:
    if loop_value is None:
        return None
    if not isinstance(loop_value, dict):
        raise InvalidPayloadError("payload.loop must be an object when provided")
    unknown = sorted(set(loop_value.keys()) - _ALLOWED_LOOP_KEYS)
    if unknown:
        raise InvalidPayloadError(f"Unrecognized payload.loop field(s): {', '.join(unknown)}")
    return dict(loop_value)


def _parse_iso_date(raw: Any, field_name: str) -> date:
    if not isinstance(raw, str) or not _ISO_DATE_RE.fullmatch(raw.strip()):
        raise InvalidPayloadError(f"{field_name} must be a YYYY-MM-DD date string")
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise InvalidPayloadError(f"{field_name} is not a valid calendar date") from exc


def _google_date_obj(d: date) -> dict[str, int]:
    return {"year": d.year, "month": d.month, "day": d.day}


@dataclass(frozen=True)
class GbpPostRequest:
    """Validated Google Business Profile Local Post request."""

    location_name: str
    summary: str
    topic_type: str = "STANDARD"
    language_code: str = "en-US"
    cta_action: str | None = None
    cta_url: str | None = None
    media_url: str | None = None
    event_title: str | None = None
    event_start_date: str | None = None
    event_end_date: str | None = None
    offer_coupon_code: str | None = None
    offer_redeem_url: str | None = None
    offer_terms: str | None = None
    dry_run: bool = False

    def to_google_body(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "languageCode": self.language_code,
            "summary": self.summary,
            "topicType": self.topic_type,
        }
        if self.cta_action:
            cta: dict[str, Any] = {"actionType": self.cta_action}
            if self.cta_url:
                cta["url"] = self.cta_url
            body["callToAction"] = cta
        if self.media_url:
            body["media"] = [{"mediaFormat": "PHOTO", "sourceUrl": self.media_url}]
        if self.topic_type in {"EVENT", "OFFER"} and self.event_title and self.event_start_date and self.event_end_date:
            start_d = date.fromisoformat(self.event_start_date)
            end_d = date.fromisoformat(self.event_end_date)
            body["event"] = {
                "title": self.event_title,
                "schedule": {
                    "startDate": _google_date_obj(start_d),
                    "endDate": _google_date_obj(end_d),
                },
            }
        if self.topic_type == "OFFER":
            offer: dict[str, Any] = {}
            if self.offer_coupon_code:
                offer["couponCode"] = self.offer_coupon_code
            if self.offer_redeem_url:
                offer["redeemOnlineUrl"] = self.offer_redeem_url
            if self.offer_terms:
                offer["termsConditions"] = self.offer_terms
            if offer:
                body["offer"] = offer
        return body


@dataclass(frozen=True)
class GbpReviewReplyRequest:
    """Validated Google Business Profile review reply request."""

    review_name: str
    location_name: str
    comment: str
    dry_run: bool = False

    def to_google_body(self) -> dict[str, str]:
        return {"comment": self.comment}


@dataclass(frozen=True)
class GbpAccount:
    name: str
    account_name: str
    account_type: str = ""
    role: str = ""
    verification_state: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "account_name": self.account_name,
            "account_type": self.account_type,
            "role": self.role,
            "verification_state": self.verification_state,
        }


@dataclass(frozen=True)
class GbpLocation:
    name: str  # Full v4-compatible resource name: accounts/{a}/locations/{l}
    location_id: str
    title: str
    website_uri: str | None = None
    primary_phone: str | None = None
    address: str | None = None
    primary_category: str | None = None
    maps_uri: str | None = None
    new_review_uri: str | None = None
    has_voice_of_merchant: bool | None = None
    store_code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "location_id": self.location_id,
            "title": self.title,
            "website_uri": self.website_uri,
            "primary_phone": self.primary_phone,
            "address": self.address,
            "primary_category": self.primary_category,
            "maps_uri": self.maps_uri,
            "new_review_uri": self.new_review_uri,
            "has_voice_of_merchant": self.has_voice_of_merchant,
            "store_code": self.store_code,
        }


@dataclass(frozen=True)
class GbpPostResult:
    location_name: str
    topic_type: str
    dry_run: bool
    status: str
    post_name: str | None = None
    search_url: str | None = None
    state: str | None = None
    http_status: int | None = None
    elapsed_ms: int | None = None
    configured: bool = False
    google_body: dict[str, Any] = field(default_factory=dict)

    def to_receipt(self, *, action_id: str, secrets_to_mask: Iterable[str | None] = ()) -> dict[str, Any]:
        receipt: dict[str, Any] = {
            "provider": "gbp",
            "action_id": action_id,
            "location_name": self.location_name,
            "topic_type": self.topic_type,
            "dry_run": self.dry_run,
            "state": self.status,
            "configured": self.configured,
            "timestamp_utc": datetime.now(UTC).isoformat(),
        }
        if self.post_name:
            receipt["post_name"] = self.post_name
        if self.search_url:
            receipt["search_url"] = self.search_url
        if self.state:
            receipt["google_state"] = self.state
        if self.http_status is not None:
            receipt["http_status"] = self.http_status
        if self.elapsed_ms is not None:
            receipt["elapsed_ms"] = self.elapsed_ms
        if self.dry_run and self.google_body:
            receipt["google_body"] = self.google_body
        return sanitize_gbp_receipt_value(receipt, secrets_to_mask=secrets_to_mask)


@dataclass(frozen=True)
class GbpReviewReplyResult:
    review_name: str
    location_name: str
    dry_run: bool
    status: str
    update_time: str | None = None
    http_status: int | None = None
    elapsed_ms: int | None = None
    configured: bool = False
    google_body: dict[str, Any] = field(default_factory=dict)

    def to_receipt(self, *, action_id: str, secrets_to_mask: Iterable[str | None] = ()) -> dict[str, Any]:
        receipt: dict[str, Any] = {
            "provider": "gbp",
            "action_id": action_id,
            "review_name": self.review_name,
            "location_name": self.location_name,
            "dry_run": self.dry_run,
            "state": self.status,
            "configured": self.configured,
            "timestamp_utc": datetime.now(UTC).isoformat(),
        }
        if self.update_time:
            receipt["update_time"] = self.update_time
        if self.http_status is not None:
            receipt["http_status"] = self.http_status
        if self.elapsed_ms is not None:
            receipt["elapsed_ms"] = self.elapsed_ms
        if self.dry_run and self.google_body:
            receipt["google_body"] = self.google_body
        return sanitize_gbp_receipt_value(receipt, secrets_to_mask=secrets_to_mask)


def build_gbp_post_request(target: str, payload: Any) -> GbpPostRequest:
    """Validate and normalize a ``gbp_post`` target & payload into a ``GbpPostRequest``."""
    location_name = validate_location_name(target)
    if not isinstance(payload, dict):
        raise InvalidPayloadError("gbp_post payload must be a JSON object")
    unknown = sorted(set(payload.keys()) - _ALLOWED_POST_PAYLOAD_KEYS)
    if unknown:
        raise InvalidPayloadError(f"Unrecognized gbp_post payload field(s): {', '.join(unknown)}")
    _validate_loop_provenance(payload.get("loop"))

    raw_summary = _coalesce_alias(payload, "summary", "text")
    if not isinstance(raw_summary, str) or not raw_summary.strip():
        raise InvalidPayloadError("gbp_post requires non-empty payload.summary (or payload.text)")
    summary = raw_summary.strip()
    if len(summary) > 1500:
        raise InvalidPayloadError("gbp_post summary must be 1,500 characters or fewer")
    violations = check_maps_post_policy(summary)
    if violations:
        raise InvalidPayloadError("; ".join(violations))

    raw_topic = _coalesce_alias(payload, "topic_type", "topicType")
    if raw_topic is None or (isinstance(raw_topic, str) and not raw_topic.strip()):
        topic_type = "STANDARD"
    elif isinstance(raw_topic, str):
        topic_key = raw_topic.strip().lower()
        topic_type = GBP_TOPIC_ALIASES.get(topic_key)
        if not topic_type:
            raise InvalidPayloadError(
                f"gbp_post topic_type must be one of {', '.join(GBP_TOPIC_TYPES)}"
            )
    else:
        raise InvalidPayloadError("gbp_post topic_type must be a string")

    raw_lang = _coalesce_alias(payload, "language_code", "languageCode")
    if raw_lang is None or (isinstance(raw_lang, str) and not raw_lang.strip()):
        language_code = "en-US"
    elif isinstance(raw_lang, str) and re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", raw_lang.strip()):
        language_code = raw_lang.strip()
    else:
        raise InvalidPayloadError("gbp_post language_code must be a valid BCP-47 tag (e.g. 'en-US')")

    raw_cta_action = _coalesce_alias(payload, "cta_action", "ctaAction")
    cta_action: str | None = None
    if raw_cta_action is not None and str(raw_cta_action).strip():
        if not isinstance(raw_cta_action, str):
            raise InvalidPayloadError("gbp_post cta_action must be a string")
        cta_action = GBP_CTA_ALIASES.get(raw_cta_action.strip().lower())
        if not cta_action:
            raise InvalidPayloadError(
                f"gbp_post cta_action must be one of {', '.join(GBP_CTA_ACTION_TYPES)}"
            )

    raw_cta_url = _coalesce_alias(payload, "cta_url", "ctaUrl")
    cta_url: str | None = None
    if raw_cta_url is not None and str(raw_cta_url).strip():
        if not isinstance(raw_cta_url, str):
            raise InvalidPayloadError("gbp_post cta_url must be a string")
        cta_url = _validate_http_url(raw_cta_url, "cta_url")

    if cta_action == "CALL" and cta_url is not None:
        raise InvalidPayloadError("gbp_post cta_url must be omitted when cta_action is 'CALL'")
    if cta_action is not None and cta_action != "CALL" and cta_url is None:
        raise InvalidPayloadError(f"gbp_post cta_url is required when cta_action is {cta_action!r}")
    if cta_url is not None and cta_action is None:
        raise InvalidPayloadError("gbp_post cta_action is required when cta_url is provided")

    raw_media_url = _coalesce_alias(payload, "media_url", "mediaUrl")
    media_url: str | None = None
    if raw_media_url is not None and str(raw_media_url).strip():
        if not isinstance(raw_media_url, str):
            raise InvalidPayloadError("gbp_post media_url must be a string")
        media_url = _validate_http_url(raw_media_url, "media_url")

    raw_event_title = _coalesce_alias(payload, "event_title", "eventTitle")
    event_title = raw_event_title.strip() if isinstance(raw_event_title, str) and raw_event_title.strip() else None
    if raw_event_title is not None and not isinstance(raw_event_title, str):
        raise InvalidPayloadError("gbp_post event_title must be a string")
    if event_title and len(event_title) > 58:
        raise InvalidPayloadError("gbp_post event_title must be 58 characters or fewer")

    raw_start = _coalesce_alias(payload, "event_start_date", "eventStartDate")
    raw_end = _coalesce_alias(payload, "event_end_date", "eventEndDate")
    event_start_str: str | None = None
    event_end_str: str | None = None
    if raw_start is not None or raw_end is not None or topic_type in {"EVENT", "OFFER"}:
        if topic_type in {"EVENT", "OFFER"}:
            if not event_title:
                raise InvalidPayloadError(f"gbp_post event_title is required for topic_type={topic_type!r}")
            if raw_start is None or raw_end is None:
                raise InvalidPayloadError(
                    f"gbp_post event_start_date and event_end_date are required for topic_type={topic_type!r}"
                )
        if raw_start is not None and raw_end is not None:
            start_d = _parse_iso_date(raw_start, "event_start_date")
            end_d = _parse_iso_date(raw_end, "event_end_date")
            if end_d < start_d:
                raise InvalidPayloadError("gbp_post event_end_date must be on or after event_start_date")
            event_start_str = start_d.isoformat()
            event_end_str = end_d.isoformat()
        elif raw_start is not None or raw_end is not None:
            raise InvalidPayloadError("gbp_post event_start_date and event_end_date must both be provided")

    raw_coupon = _coalesce_alias(payload, "offer_coupon_code", "offerCouponCode")
    offer_coupon_code = raw_coupon.strip() if isinstance(raw_coupon, str) and raw_coupon.strip() else None
    if raw_coupon is not None and not isinstance(raw_coupon, str):
        raise InvalidPayloadError("gbp_post offer_coupon_code must be a string")

    raw_redeem = _coalesce_alias(payload, "offer_redeem_url", "offerRedeemUrl")
    offer_redeem_url: str | None = None
    if raw_redeem is not None and str(raw_redeem).strip():
        if not isinstance(raw_redeem, str):
            raise InvalidPayloadError("gbp_post offer_redeem_url must be a string")
        offer_redeem_url = _validate_http_url(raw_redeem, "offer_redeem_url")

    raw_terms = _coalesce_alias(payload, "offer_terms", "offerTerms")
    offer_terms = raw_terms.strip() if isinstance(raw_terms, str) and raw_terms.strip() else None
    if raw_terms is not None and not isinstance(raw_terms, str):
        raise InvalidPayloadError("gbp_post offer_terms must be a string")
    if topic_type != "OFFER" and any((offer_coupon_code, offer_redeem_url, offer_terms)):
        raise InvalidPayloadError("Offer fields require topic_type='OFFER'")

    dry_run_val = _coalesce_alias(payload, "dry_run", "dryRun", allow_bool=True)

    return GbpPostRequest(
        location_name=location_name,
        summary=summary,
        topic_type=topic_type,
        language_code=language_code,
        cta_action=cta_action,
        cta_url=cta_url,
        media_url=media_url,
        event_title=event_title,
        event_start_date=event_start_str,
        event_end_date=event_end_str,
        offer_coupon_code=offer_coupon_code,
        offer_redeem_url=offer_redeem_url,
        offer_terms=offer_terms,
        dry_run=bool(dry_run_val),
    )


def build_gbp_review_reply_request(target: str, payload: Any) -> GbpReviewReplyRequest:
    """Validate and normalize a ``gbp_review_reply`` target & payload."""
    review_name = validate_review_name(target)
    location_name = location_name_from_review_name(review_name)
    if not isinstance(payload, dict):
        raise InvalidPayloadError("gbp_review_reply payload must be a JSON object")
    unknown = sorted(set(payload.keys()) - _ALLOWED_REVIEW_REPLY_PAYLOAD_KEYS)
    if unknown:
        raise InvalidPayloadError(f"Unrecognized gbp_review_reply payload field(s): {', '.join(unknown)}")
    _validate_loop_provenance(payload.get("loop"))

    raw_comment = _coalesce_alias(payload, "comment", "text")
    if not isinstance(raw_comment, str) or not raw_comment.strip():
        raise InvalidPayloadError("gbp_review_reply requires non-empty payload.comment (or payload.text)")
    comment = raw_comment.strip()
    if len(comment) > 4096:
        raise InvalidPayloadError("gbp_review_reply comment must be 4,096 characters or fewer")
    dry_run_val = _coalesce_alias(payload, "dry_run", "dryRun", allow_bool=True)
    return GbpReviewReplyRequest(
        review_name=review_name,
        location_name=location_name,
        comment=comment,
        dry_run=bool(dry_run_val),
    )


def validate_gbp_post_payload(target: str, payload: dict[str, Any]) -> None:
    """Approvals inbox validator registered for action type ``gbp_post``."""
    build_gbp_post_request(target, payload)


def validate_gbp_review_reply_payload(target: str, payload: dict[str, Any]) -> None:
    """Approvals inbox validator registered for action type ``gbp_review_reply``."""
    build_gbp_review_reply_request(target, payload)


@dataclass(frozen=True)
class GbpPhotoRequest:
    location_name: str
    media_url: str
    category: str = "ADDITIONAL"
    description: str | None = None
    dry_run: bool = False

    def to_google_body(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "mediaFormat": "PHOTO",
            "locationAssociation": {"category": self.category},
            "sourceUrl": self.media_url,
        }
        if self.description:
            body["description"] = self.description
        return body


@dataclass(frozen=True)
class GbpPhotoResult:
    location_name: str
    category: str
    dry_run: bool
    status: str
    media_name: str | None = None
    google_url: str | None = None
    http_status: int | None = None
    elapsed_ms: int | None = None
    configured: bool = True
    google_body: dict[str, Any] | None = None

    def to_receipt(self, *, action_id: str, secrets_to_mask: Iterable[str | None] = ()) -> dict[str, Any]:
        receipt: dict[str, Any] = {
            "provider": "gbp",
            "action_id": action_id,
            "location_name": self.location_name,
            "category": self.category,
            "state": self.status,
            "dry_run": self.dry_run,
            "configured": self.configured,
            "timestamp_utc": datetime.now(UTC).isoformat(),
        }
        if self.media_name:
            receipt["media_name"] = self.media_name
        if self.google_url:
            receipt["google_url"] = self.google_url
        if self.http_status is not None:
            receipt["http_status"] = self.http_status
        if self.elapsed_ms is not None:
            receipt["elapsed_ms"] = self.elapsed_ms
        if self.dry_run and self.google_body:
            receipt["google_body"] = self.google_body
        return sanitize_gbp_receipt_value(receipt, secrets_to_mask=secrets_to_mask)


@dataclass(frozen=True)
class GbpQaAnswerRequest:
    question_name: str
    location_name: str
    answer_text: str
    dry_run: bool = False

    def to_google_body(self) -> dict[str, Any]:
        return {"answer": {"text": self.answer_text}}


@dataclass(frozen=True)
class GbpQaAnswerResult:
    question_name: str
    location_name: str
    dry_run: bool
    status: str
    answer_name: str | None = None
    http_status: int | None = None
    elapsed_ms: int | None = None
    configured: bool = True
    google_body: dict[str, Any] | None = None

    def to_receipt(self, *, action_id: str, secrets_to_mask: Iterable[str | None] = ()) -> dict[str, Any]:
        receipt: dict[str, Any] = {
            "provider": "gbp",
            "action_id": action_id,
            "question_name": self.question_name,
            "location_name": self.location_name,
            "state": self.status,
            "dry_run": self.dry_run,
            "configured": self.configured,
            "timestamp_utc": datetime.now(UTC).isoformat(),
        }
        if self.answer_name:
            receipt["answer_name"] = self.answer_name
        if self.http_status is not None:
            receipt["http_status"] = self.http_status
        if self.elapsed_ms is not None:
            receipt["elapsed_ms"] = self.elapsed_ms
        if self.dry_run and self.google_body:
            receipt["google_body"] = self.google_body
        return sanitize_gbp_receipt_value(receipt, secrets_to_mask=secrets_to_mask)


@dataclass(frozen=True)
class GbpHoursUpdateRequest:
    location_name: str
    regular_hours: tuple[dict[str, Any], ...] = ()
    special_hours: tuple[dict[str, Any], ...] = ()
    note: str | None = None
    dry_run: bool = False

    def to_google_body(self) -> tuple[dict[str, Any], str]:
        body: dict[str, Any] = {}
        masks: list[str] = []
        if self.regular_hours:
            body["regularHours"] = {"periods": list(self.regular_hours)}
            masks.append("regularHours")
        if self.special_hours:
            body["specialHours"] = {"specialHourPeriods": list(self.special_hours)}
            masks.append("specialHours")
        return body, ",".join(masks)


@dataclass(frozen=True)
class GbpHoursUpdateResult:
    location_name: str
    dry_run: bool
    status: str
    update_mask: str
    http_status: int | None = None
    elapsed_ms: int | None = None
    configured: bool = True
    google_body: dict[str, Any] | None = None

    def to_receipt(self, *, action_id: str, secrets_to_mask: Iterable[str | None] = ()) -> dict[str, Any]:
        receipt: dict[str, Any] = {
            "provider": "gbp",
            "action_id": action_id,
            "location_name": self.location_name,
            "update_mask": self.update_mask,
            "state": self.status,
            "dry_run": self.dry_run,
            "configured": self.configured,
            "timestamp_utc": datetime.now(UTC).isoformat(),
        }
        if self.http_status is not None:
            receipt["http_status"] = self.http_status
        if self.elapsed_ms is not None:
            receipt["elapsed_ms"] = self.elapsed_ms
        if self.dry_run and self.google_body:
            receipt["google_body"] = self.google_body
        return sanitize_gbp_receipt_value(receipt, secrets_to_mask=secrets_to_mask)


def validate_question_name(question_name: str) -> str:
    cleaned = (question_name or "").strip()
    if not _QUESTION_NAME_RE.fullmatch(cleaned):
        raise InvalidPayloadError(
            "GBP question target must match 'accounts/<digits>/locations/<digits>/questions/<id>'"
        )
    return cleaned


def _parse_hhmm(raw: Any, field_name: str) -> dict[str, int]:
    if not isinstance(raw, str) or not _HHMM_RE.fullmatch(raw.strip()):
        raise InvalidPayloadError(f"{field_name} must be 24-hour HH:MM (e.g. '09:00', '13:00')")
    hh, mm = raw.strip().split(":")
    return {"hours": int(hh), "minutes": int(mm)}


def build_gbp_photo_request(target: str, payload: Any) -> GbpPhotoRequest:
    location_name = validate_location_name(target)
    if not isinstance(payload, dict):
        raise InvalidPayloadError("gbp_photo payload must be a JSON object")
    unknown = sorted(set(payload.keys()) - _ALLOWED_PHOTO_PAYLOAD_KEYS)
    if unknown:
        raise InvalidPayloadError(f"Unrecognized gbp_photo payload field(s): {', '.join(unknown)}")
    _validate_loop_provenance(payload.get("loop"))
    raw_url = _coalesce_alias(payload, "media_url", "mediaUrl")
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise InvalidPayloadError("gbp_photo requires payload.media_url")
    media_url = _validate_http_url(raw_url, "media_url")
    raw_cat = payload.get("category")
    category = "ADDITIONAL" if not raw_cat else str(raw_cat).strip().upper()
    if category not in GBP_PHOTO_CATEGORIES:
        raise InvalidPayloadError(f"gbp_photo category must be one of {', '.join(GBP_PHOTO_CATEGORIES)}")
    desc = payload.get("description")
    if desc is not None and not isinstance(desc, str):
        raise InvalidPayloadError("gbp_photo description must be a string")
    description = desc.strip()[:300] if isinstance(desc, str) and desc.strip() else None
    dry_run_val = _coalesce_alias(payload, "dry_run", "dryRun", allow_bool=True)
    return GbpPhotoRequest(
        location_name=location_name,
        media_url=media_url,
        category=category,
        description=description,
        dry_run=bool(dry_run_val),
    )


def build_gbp_qa_answer_request(target: str, payload: Any) -> GbpQaAnswerRequest:
    question_name = validate_question_name(target)
    location_name = question_name.rsplit("/questions/", 1)[0]
    if not isinstance(payload, dict):
        raise InvalidPayloadError("gbp_qa_answer payload must be a JSON object")
    unknown = sorted(set(payload.keys()) - _ALLOWED_QA_PAYLOAD_KEYS)
    if unknown:
        raise InvalidPayloadError(f"Unrecognized gbp_qa_answer payload field(s): {', '.join(unknown)}")
    _validate_loop_provenance(payload.get("loop"))
    raw_ans = _coalesce_alias(payload, "answer", "text")
    if not isinstance(raw_ans, str) or not raw_ans.strip():
        raise InvalidPayloadError("gbp_qa_answer requires non-empty payload.answer (or payload.text)")
    answer_text = raw_ans.strip()
    if len(answer_text) > 4096:
        raise InvalidPayloadError("gbp_qa_answer answer must be 4,096 characters or fewer")
    dry_run_val = _coalesce_alias(payload, "dry_run", "dryRun", allow_bool=True)
    return GbpQaAnswerRequest(
        question_name=question_name,
        location_name=location_name,
        answer_text=answer_text,
        dry_run=bool(dry_run_val),
    )


def build_gbp_hours_update_request(target: str, payload: Any) -> GbpHoursUpdateRequest:
    location_name = validate_location_name(target)
    if not isinstance(payload, dict):
        raise InvalidPayloadError("gbp_hours_update payload must be a JSON object")
    unknown = sorted(set(payload.keys()) - _ALLOWED_HOURS_PAYLOAD_KEYS)
    if unknown:
        raise InvalidPayloadError(f"Unrecognized gbp_hours_update payload field(s): {', '.join(unknown)}")
    _validate_loop_provenance(payload.get("loop"))

    raw_reg = _coalesce_alias(payload, "regular_hours", "regularHours")
    raw_spec = _coalesce_alias(payload, "special_hours", "specialHours")
    if not raw_reg and not raw_spec:
        raise InvalidPayloadError("gbp_hours_update requires regular_hours and/or special_hours")

    regular_periods: list[dict[str, Any]] = []
    if raw_reg is not None:
        if not isinstance(raw_reg, list) or len(raw_reg) > 21:
            raise InvalidPayloadError("regular_hours must be a list of up to 21 day periods")
        seen_days: set[str] = set()
        for idx, item in enumerate(raw_reg):
            if not isinstance(item, dict):
                raise InvalidPayloadError(f"regular_hours[{idx}] must be an object")
            day = str(item.get("day") or item.get("openDay") or "").strip().upper()
            if day not in GBP_DAYS_OF_WEEK:
                raise InvalidPayloadError(f"regular_hours[{idx}].day must be one of {', '.join(GBP_DAYS_OF_WEEK)}")
            seen_days.add(day)
            raw_closed = item.get("closed", False)
            if not isinstance(raw_closed, bool):
                raise InvalidPayloadError(f"regular_hours[{idx}].closed must be a boolean (true or false)")
            if raw_closed:
                # Google represents closed regular days by omitting them from regularHours.periods,
                # while we require every weekday to be explicitly declared so partial updates never wipe other days.
                continue
            open_t = _parse_hhmm(item.get("open_time") or item.get("openTime"), f"regular_hours[{idx}].open_time")
            close_t = _parse_hhmm(item.get("close_time") or item.get("closeTime"), f"regular_hours[{idx}].close_time")
            open_mins = open_t["hours"] * 60 + open_t["minutes"]
            close_mins = close_t["hours"] * 60 + close_t["minutes"]
            raw_close_day = item.get("close_day") or item.get("closeDay")
            if raw_close_day is not None:
                close_day = str(raw_close_day).strip().upper()
                if close_day not in GBP_DAYS_OF_WEEK:
                    raise InvalidPayloadError(f"regular_hours[{idx}].close_day must be one of {', '.join(GBP_DAYS_OF_WEEK)}")
            elif close_mins < open_mins:
                # Overnight shift (e.g. 18:00 -> 02:00) closes on the next day of the week.
                close_day = GBP_DAYS_OF_WEEK[(GBP_DAYS_OF_WEEK.index(day) + 1) % len(GBP_DAYS_OF_WEEK)]
            else:
                close_day = day
            if close_day == day and close_mins <= open_mins:
                raise InvalidPayloadError(f"regular_hours[{idx}].close_time must be after open_time on the same day")
            regular_periods.append({"openDay": day, "openTime": open_t, "closeDay": close_day, "closeTime": close_t})
        missing_days = [d for d in GBP_DAYS_OF_WEEK if d not in seen_days]
        if missing_days:
            raise InvalidPayloadError(
                f"regular_hours must declare all 7 days (use closed=true for closed days) to prevent wiping other days; missing: {', '.join(missing_days)}"
            )

    special_periods: list[dict[str, Any]] = []
    if raw_spec is not None:
        if not isinstance(raw_spec, list) or len(raw_spec) > 30:
            raise InvalidPayloadError("special_hours must be a list of up to 30 holiday/special periods")
        for idx, item in enumerate(raw_spec):
            if not isinstance(item, dict):
                raise InvalidPayloadError(f"special_hours[{idx}] must be an object")
            start_d = _parse_iso_date(item.get("date") or item.get("start_date"), f"special_hours[{idx}].date")
            raw_closed = item.get("closed", False)
            if not isinstance(raw_closed, bool):
                raise InvalidPayloadError(f"special_hours[{idx}].closed must be a boolean (true or false)")
            closed = raw_closed
            period: dict[str, Any] = {
                "startDate": {"year": start_d.year, "month": start_d.month, "day": start_d.day},
                "endDate": {"year": start_d.year, "month": start_d.month, "day": start_d.day},
                "closed": closed,
            }
            if not closed:
                open_t = _parse_hhmm(item.get("open_time") or item.get("openTime"), f"special_hours[{idx}].open_time")
                close_t = _parse_hhmm(item.get("close_time") or item.get("closeTime"), f"special_hours[{idx}].close_time")
                if (close_t["hours"] * 60 + close_t["minutes"]) <= (open_t["hours"] * 60 + open_t["minutes"]):
                    raise InvalidPayloadError(f"special_hours[{idx}].close_time must be after open_time")
                period["openTime"] = open_t
                period["closeTime"] = close_t
            special_periods.append(period)

    note = payload.get("note")
    if note is not None and not isinstance(note, str):
        raise InvalidPayloadError("gbp_hours_update note must be a string")
    dry_run_val = _coalesce_alias(payload, "dry_run", "dryRun", allow_bool=True)
    return GbpHoursUpdateRequest(
        location_name=location_name,
        regular_hours=tuple(regular_periods),
        special_hours=tuple(special_periods),
        note=note.strip()[:240] if isinstance(note, str) and note.strip() else None,
        dry_run=bool(dry_run_val),
    )


def validate_gbp_photo_payload(target: str, payload: dict[str, Any]) -> None:
    build_gbp_photo_request(target, payload)


def validate_gbp_qa_answer_payload(target: str, payload: dict[str, Any]) -> None:
    build_gbp_qa_answer_request(target, payload)


def validate_gbp_hours_update_payload(target: str, payload: dict[str, Any]) -> None:
    build_gbp_hours_update_request(target, payload)


register_action_type(GBP_POST_ACTION_TYPE, validate_gbp_post_payload)
register_action_type(GBP_REVIEW_REPLY_ACTION_TYPE, validate_gbp_review_reply_payload)
register_action_type(GBP_PHOTO_ACTION_TYPE, validate_gbp_photo_payload)
register_action_type(GBP_QA_ANSWER_ACTION_TYPE, validate_gbp_qa_answer_payload)
register_action_type(GBP_HOURS_UPDATE_ACTION_TYPE, validate_gbp_hours_update_payload)


def _format_address(addr: Any) -> str | None:
    if not isinstance(addr, dict):
        return None
    lines = [str(x).strip() for x in (addr.get("addressLines") or []) if str(x).strip()]
    locality = str(addr.get("locality") or "").strip()
    admin_area = str(addr.get("administrativeArea") or "").strip()
    postal = str(addr.get("postalCode") or "").strip()
    city_state = ", ".join(p for p in (locality, admin_area) if p)
    tail = " ".join(p for p in (city_state, postal) if p)
    parts = [*lines, *([tail] if tail else [])]
    return ", ".join(parts) if parts else None


def _parse_location(raw: Mapping[str, Any], *, account_name: str | None = None) -> GbpLocation:
    raw_name = str(raw.get("name") or "").strip()
    if raw_name.startswith("accounts/") and "/locations/" in raw_name:
        full_name = validate_location_name(raw_name)
    elif raw_name.startswith("locations/") and account_name:
        loc_id = raw_name.split("/", 1)[1]
        full_name = validate_location_name(f"{account_name.rstrip('/')}/locations/{loc_id}")
    else:
        raise GbpAPIError("GBP location payload missing valid location resource name")
    loc_id = location_id_from_location_name(full_name)
    phones = raw.get("phoneNumbers") if isinstance(raw.get("phoneNumbers"), dict) else {}
    cats = raw.get("categories") if isinstance(raw.get("categories"), dict) else {}
    primary_cat = cats.get("primaryCategory") if isinstance(cats.get("primaryCategory"), dict) else {}
    meta = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
    return GbpLocation(
        name=full_name,
        location_id=loc_id,
        title=str(raw.get("title") or raw.get("locationName") or loc_id),
        website_uri=str(raw["websiteUri"]) if raw.get("websiteUri") else None,
        primary_phone=str(phones["primaryPhone"]) if phones.get("primaryPhone") else None,
        address=_format_address(raw.get("storefrontAddress")),
        primary_category=str(primary_cat["displayName"]) if primary_cat.get("displayName") else None,
        maps_uri=str(meta["mapsUri"]) if meta.get("mapsUri") else None,
        new_review_uri=str(meta["newReviewUri"]) if meta.get("newReviewUri") else None,
        has_voice_of_merchant=bool(meta["hasVoiceOfMerchant"]) if "hasVoiceOfMerchant" in meta else None,
        store_code=str(raw["storeCode"]) if raw.get("storeCode") else None,
    )


class GbpClient:
    """Async Google Business Profile API client with OAuth2 token refresh and fail-closed safety."""

    def __init__(
        self,
        *,
        client_id: str | None = None,
        client_secret: str | None = None,
        refresh_token: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        source = os.environ if env is None else env
        self._client_id = (source.get(GBP_OAUTH_CLIENT_ID_ENV, "") if client_id is None else client_id).strip()
        raw_oauth_cred = source.get(GBP_OAUTH_CLIENT_SECRET_ENV, "") if client_secret is None else client_secret
        self._oauth_cred = raw_oauth_cred.strip()
        self._refresh_token = (source.get(GBP_REFRESH_TOKEN_ENV, "") if refresh_token is None else refresh_token).strip()
        self._token_url = _validate_http_url(
            (source.get(GBP_OAUTH_TOKEN_URL_ENV) or DEFAULT_OAUTH_TOKEN_URL).strip(),
            GBP_OAUTH_TOKEN_URL_ENV,
            allow_loopback_http=True,
        )
        self._account_base = _validate_http_url(
            (source.get(GBP_ACCOUNT_API_BASE_URL_ENV) or DEFAULT_ACCOUNT_API_BASE_URL).strip(),
            GBP_ACCOUNT_API_BASE_URL_ENV,
            allow_loopback_http=True,
        ).rstrip("/")
        self._info_base = _validate_http_url(
            (source.get(GBP_INFO_API_BASE_URL_ENV) or DEFAULT_INFO_API_BASE_URL).strip(),
            GBP_INFO_API_BASE_URL_ENV,
            allow_loopback_http=True,
        ).rstrip("/")
        self._v4_base = _validate_http_url(
            (source.get(GBP_V4_API_BASE_URL_ENV) or DEFAULT_V4_API_BASE_URL).strip(),
            GBP_V4_API_BASE_URL_ENV,
            allow_loopback_http=True,
        ).rstrip("/")
        self._perf_base = _validate_http_url(
            (source.get(GBP_PERFORMANCE_API_BASE_URL_ENV) or DEFAULT_PERFORMANCE_API_BASE_URL).strip(),
            GBP_PERFORMANCE_API_BASE_URL_ENV,
            allow_loopback_http=True,
        ).rstrip("/")

        raw_timeout = source.get(GBP_API_TIMEOUT_ENV) if timeout is None else str(timeout)
        try:
            parsed_timeout = float(raw_timeout) if raw_timeout is not None else DEFAULT_TIMEOUT_SECONDS
        except ValueError:
            parsed_timeout = DEFAULT_TIMEOUT_SECONDS
        self._timeout = max(5.0, min(60.0, parsed_timeout))
        self._transport = transport
        self._bearer_cache: str | None = None
        self._bearer_expires_at: float = 0.0

    @property
    def is_configured(self) -> bool:
        return bool(self._client_id and self._oauth_cred and self._refresh_token)

    @property
    def secrets_for_scrubbing(self) -> tuple[str, ...]:
        return tuple(s for s in (self._oauth_cred, self._refresh_token, self._bearer_cache) if s)

    def _require_configured(self) -> None:
        if not self.is_configured:
            raise GbpNotConfiguredError(
                "Google Business Profile OAuth credentials are not configured "
                "(set GBP_OAUTH_CLIENT_ID, GBP_OAUTH_CLIENT_SECRET, and GBP_REFRESH_TOKEN)"
            )

    def _client_kwargs(self) -> dict[str, Any]:
        kw: dict[str, Any] = {"timeout": self._timeout, "follow_redirects": False}
        if self._transport is not None:
            kw["transport"] = self._transport
        return kw

    async def _get_access_token(self) -> str:
        self._require_configured()
        now = time.monotonic()
        if self._bearer_cache and now < self._bearer_expires_at - 60.0:
            return self._bearer_cache
        try:
            async with httpx.AsyncClient(**self._client_kwargs()) as client:
                resp = await client.post(
                    self._token_url,
                    data={
                        "client_id": self._client_id,
                        "client_secret": self._oauth_cred,
                        "refresh_token": self._refresh_token,
                        "grant_type": "refresh_token",
                    },
                )
        except httpx.TimeoutException as exc:
            raise GbpNetworkError("Timed out refreshing Google Business Profile OAuth token") from exc
        except httpx.HTTPError as exc:
            raise GbpNetworkError(
                scrub_gbp_secret(f"Network error refreshing Google OAuth token: {type(exc).__name__}", self.secrets_for_scrubbing)
            ) from exc

        if resp.status_code != 200:
            err_msg = ""
            try:
                body = resp.json()
                err_msg = str(body.get("error_description") or body.get("error") or "")
            except Exception:
                err_msg = ""
            detail = scrub_gbp_secret(err_msg or f"HTTP {resp.status_code}", self.secrets_for_scrubbing)
            raise GbpAuthError(f"Google Business Profile OAuth token refresh failed: {detail}")

        try:
            data = resp.json()
            token = str(data["access_token"]).strip()
            expires_in = float(data.get("expires_in", 3600))
        except Exception as exc:
            raise GbpAuthError("Google OAuth token endpoint returned malformed payload") from exc
        if not token:
            raise GbpAuthError("Google OAuth token endpoint returned blank access_token")
        self._bearer_cache = token
        self._bearer_expires_at = time.monotonic() + max(60.0, expires_in)
        return token

    async def _request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | list[tuple[str, Any]] | None = None,
        json_body: Mapping[str, Any] | None = None,
        is_mutation: bool = False,
    ) -> tuple[dict[str, Any], int, int]:
        token = await self._get_access_token()
        started = time.monotonic()
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }
        try:
            async with httpx.AsyncClient(**self._client_kwargs()) as client:
                resp = await client.request(method, url, params=params, json=json_body, headers=headers)
        except httpx.TimeoutException as exc:
            if is_mutation:
                raise GbpOutcomeUnknownError(
                    "Timed out waiting for Google Business Profile write response; verify GBP before retrying"
                ) from exc
            raise GbpNetworkError("Timed out calling Google Business Profile API") from exc
        except httpx.HTTPError as exc:
            if is_mutation:
                raise GbpOutcomeUnknownError(
                    f"Transport error during Google Business Profile write ({type(exc).__name__}); verify GBP before retrying"
                ) from exc
            raise GbpNetworkError(f"Network error calling Google Business Profile API: {type(exc).__name__}") from exc

        elapsed_ms = int((time.monotonic() - started) * 1000)
        status = resp.status_code

        if status in {401, 403}:
            self._bearer_cache = None
            detail = self._extract_error_message(resp)
            raise GbpAuthError(f"Google Business Profile API rejected authorization (HTTP {status}): {detail}")
        if status == 429:
            retry_after = resp.headers.get("Retry-After")
            raise GbpRateLimitError(
                "Google Business Profile API rate limit exceeded (HTTP 429)",
                retry_after=retry_after,
            )
        if status >= 500:
            detail = self._extract_error_message(resp)
            if is_mutation:
                raise GbpOutcomeUnknownError(
                    f"Google Business Profile returned HTTP {status} during write ({detail}); verify GBP before retrying"
                )
            raise GbpAPIError(f"Google Business Profile API server error (HTTP {status}): {detail}", status_code=status)
        if status < 200 or status >= 300:
            detail = self._extract_error_message(resp)
            raise GbpAPIError(f"Google Business Profile API error (HTTP {status}): {detail}", status_code=status)

        try:
            data = resp.json() if resp.content else {}
        except ValueError as exc:
            if is_mutation:
                raise GbpOutcomeUnknownError(
                    "Google Business Profile write returned malformed JSON; verify GBP before retrying"
                ) from exc
            raise GbpAPIError("Google Business Profile API returned malformed JSON", status_code=status) from exc
        if not isinstance(data, dict):
            if is_mutation:
                raise GbpOutcomeUnknownError(
                    "Google Business Profile write returned non-object payload; verify GBP before retrying"
                )
            raise GbpAPIError("Google Business Profile API returned non-object payload", status_code=status)
        return data, status, elapsed_ms

    def _extract_error_message(self, resp: httpx.Response) -> str:
        msg = ""
        try:
            body = resp.json()
            if isinstance(body, dict):
                err = body.get("error")
                if isinstance(err, dict):
                    msg = str(err.get("message") or err.get("status") or "")
                elif isinstance(err, str):
                    msg = err
        except Exception:
            msg = ""
        return scrub_gbp_secret(msg or f"HTTP {resp.status_code}", self.secrets_for_scrubbing)[:400]

    async def list_accounts(self) -> list[GbpAccount]:
        data, _, _ = await self._request("GET", f"{self._account_base}/accounts")
        raw_accounts = data.get("accounts") or []
        accounts: list[GbpAccount] = []
        for item in raw_accounts:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            accounts.append(
                GbpAccount(
                    name=str(item["name"]),
                    account_name=str(item.get("accountName") or item["name"]),
                    account_type=str(item.get("type") or ""),
                    role=str(item.get("role") or ""),
                    verification_state=str(item.get("verificationState") or ""),
                )
            )
        return accounts

    async def list_locations(self, account_name: str) -> list[GbpLocation]:
        acct = (account_name or "").strip()
        if not re.fullmatch(r"accounts/[0-9]{1,32}", acct):
            raise InvalidPayloadError("GBP account_name must match 'accounts/<digits>'")
        read_mask = "name,title,storeCode,websiteUri,phoneNumbers,storefrontAddress,categories,metadata"
        data, _, _ = await self._request(
            "GET",
            f"{self._info_base}/{acct}/locations",
            params={"readMask": read_mask, "pageSize": 100},
        )
        out: list[GbpLocation] = []
        for item in data.get("locations") or []:
            if isinstance(item, dict):
                out.append(_parse_location(item, account_name=acct))
        return out

    async def get_location(self, location_name: str) -> GbpLocation:
        validated = validate_location_name(location_name)
        acct_name = validated.rsplit("/locations/", 1)[0]
        loc_id = location_id_from_location_name(validated)
        read_mask = "name,title,storeCode,websiteUri,phoneNumbers,storefrontAddress,categories,metadata"
        data, _, _ = await self._request(
            "GET",
            f"{self._info_base}/locations/{loc_id}",
            params={"readMask": read_mask},
        )
        return _parse_location(data, account_name=acct_name)

    async def list_local_posts(self, location_name: str, *, page_size: int = 20) -> list[dict[str, Any]]:
        validated = validate_location_name(location_name)
        size = max(1, min(100, int(page_size)))
        data, _, _ = await self._request(
            "GET",
            f"{self._v4_base}/{validated}/localPosts",
            params={"pageSize": size},
        )
        posts: list[dict[str, Any]] = []
        for item in data.get("localPosts") or []:
            if not isinstance(item, dict):
                continue
            cta = item.get("callToAction") if isinstance(item.get("callToAction"), dict) else {}
            posts.append(
                {
                    "name": item.get("name"),
                    "topic_type": item.get("topicType"),
                    "state": item.get("state"),
                    "summary": item.get("summary"),
                    "create_time": item.get("createTime"),
                    "update_time": item.get("updateTime"),
                    "search_url": item.get("searchUrl"),
                    "cta_action": cta.get("actionType"),
                    "cta_url": cta.get("url"),
                }
            )
        return posts

    async def list_reviews(self, location_name: str, *, page_size: int = 20) -> dict[str, Any]:
        validated = validate_location_name(location_name)
        size = max(1, min(50, int(page_size)))
        data, _, _ = await self._request(
            "GET",
            f"{self._v4_base}/{validated}/reviews",
            params={"pageSize": size},
        )
        reviews: list[dict[str, Any]] = []
        for item in data.get("reviews") or []:
            if not isinstance(item, dict):
                continue
            reviewer = item.get("reviewer") if isinstance(item.get("reviewer"), dict) else {}
            reply = item.get("reviewReply") if isinstance(item.get("reviewReply"), dict) else None
            reviews.append(
                {
                    "name": item.get("name"),
                    "review_id": item.get("reviewId"),
                    "reviewer_name": reviewer.get("displayName"),
                    "star_rating": item.get("starRating"),
                    "comment": item.get("comment"),
                    "create_time": item.get("createTime"),
                    "update_time": item.get("updateTime"),
                    "has_reply": reply is not None,
                    "reply_comment": reply.get("comment") if reply else None,
                    "reply_update_time": reply.get("updateTime") if reply else None,
                }
            )
        return {
            "location_name": validated,
            "average_rating": data.get("averageRating"),
            "total_review_count": data.get("totalReviewCount"),
            "reviews": reviews,
        }

    async def get_daily_metrics(
        self,
        location_name: str,
        *,
        days: int = 30,
        end_date: date | None = None,
    ) -> dict[str, Any]:
        validated = validate_location_name(location_name)
        loc_id = location_id_from_location_name(validated)
        span = max(1, min(90, int(days)))
        end_d = end_date or datetime.now(UTC).date()
        start_d = end_d - timedelta(days=span - 1)
        params: list[tuple[str, Any]] = [("dailyMetrics", m) for m in DAILY_PERFORMANCE_METRICS]
        params.extend(
            [
                ("dailyRange.start_date.year", start_d.year),
                ("dailyRange.start_date.month", start_d.month),
                ("dailyRange.start_date.day", start_d.day),
                ("dailyRange.end_date.year", end_d.year),
                ("dailyRange.end_date.month", end_d.month),
                ("dailyRange.end_date.day", end_d.day),
            ]
        )
        data, _, _ = await self._request(
            "GET",
            f"{self._perf_base}/locations/{loc_id}:fetchMultiDailyMetricsTimeSeries",
            params=params,
        )
        totals: dict[str, int] = {}
        for wrapper in data.get("multiDailyMetricTimeSeries") or []:
            if not isinstance(wrapper, dict):
                continue
            for series in wrapper.get("dailyMetricTimeSeries") or []:
                if not isinstance(series, dict):
                    continue
                metric = str(series.get("dailyMetric") or "").strip()
                if not metric:
                    continue
                ts = series.get("timeSeries") if isinstance(series.get("timeSeries"), dict) else {}
                total = 0
                for point in ts.get("datedValues") or []:
                    if not isinstance(point, dict):
                        continue
                    raw_val = point.get("value")
                    if raw_val is not None:
                        try:
                            total += int(raw_val)
                        except (TypeError, ValueError):
                            pass
                totals[metric] = total
        return {
            "location_name": validated,
            "start_date": start_d.isoformat(),
            "end_date": end_d.isoformat(),
            "days": span,
            "totals": totals,
        }

    async def create_local_post(self, request: GbpPostRequest, *, dry_run: bool = False) -> GbpPostResult:
        body = request.to_google_body()
        if dry_run:
            return GbpPostResult(
                location_name=request.location_name,
                topic_type=request.topic_type,
                dry_run=True,
                status="dry_run",
                configured=self.is_configured,
                google_body=body,
            )
        data, http_status, elapsed_ms = await self._request(
            "POST",
            f"{self._v4_base}/{request.location_name}/localPosts",
            json_body=body,
            is_mutation=True,
        )
        post_name = str(data.get("name") or "").strip()
        if not post_name:
            raise GbpOutcomeUnknownError(
                "Google Business Profile localPosts response missing post name after write; check GBP before retrying"
            )
        state = str(data.get("state") or "").strip() or None
        search_url = str(data.get("searchUrl") or "").strip() or None
        normalized_state = (state or "").upper()
        if normalized_state == "LIVE":
            receipt_state = "published"
        elif normalized_state == "PROCESSING":
            receipt_state = "processing"
        elif normalized_state == "REJECTED":
            receipt_state = "rejected"
        else:
            receipt_state = "submitted"
        return GbpPostResult(
            location_name=request.location_name,
            topic_type=request.topic_type,
            dry_run=False,
            status=receipt_state,
            post_name=post_name,
            search_url=search_url,
            state=state,
            http_status=http_status,
            elapsed_ms=elapsed_ms,
            configured=True,
        )

    async def reply_to_review(self, request: GbpReviewReplyRequest, *, dry_run: bool = False) -> GbpReviewReplyResult:
        body = request.to_google_body()
        if dry_run:
            return GbpReviewReplyResult(
                review_name=request.review_name,
                location_name=request.location_name,
                dry_run=True,
                status="dry_run",
                configured=self.is_configured,
                google_body=body,
            )
        data, http_status, elapsed_ms = await self._request(
            "PUT",
            f"{self._v4_base}/{request.review_name}/reply",
            json_body=body,
            is_mutation=True,
        )
        if not data.get("comment") and not data.get("updateTime"):
            raise GbpOutcomeUnknownError(
                "Google Business Profile review reply response missing confirmation fields; check GBP before retrying"
            )
        return GbpReviewReplyResult(
            review_name=request.review_name,
            location_name=request.location_name,
            dry_run=False,
            status="published",
            update_time=str(data.get("updateTime") or "") or None,
            http_status=http_status,
            elapsed_ms=elapsed_ms,
            configured=True,
        )

    async def upload_photo(self, request: GbpPhotoRequest, *, dry_run: bool = False) -> GbpPhotoResult:
        body = request.to_google_body()
        if dry_run:
            return GbpPhotoResult(
                location_name=request.location_name,
                category=request.category,
                dry_run=True,
                status="dry_run",
                configured=self.is_configured,
                google_body=body,
            )
        data, http_status, elapsed_ms = await self._request(
            "POST",
            f"{self._v4_base}/{request.location_name}/media",
            json_body=body,
            is_mutation=True,
        )
        media_name = str(data.get("name") or "").strip()
        if not media_name:
            raise GbpOutcomeUnknownError("GBP media upload response missing name; verify GBP before retrying")
        return GbpPhotoResult(
            location_name=request.location_name,
            category=request.category,
            dry_run=False,
            status="published",
            media_name=media_name,
            google_url=str(data.get("googleUrl") or "") or None,
            http_status=http_status,
            elapsed_ms=elapsed_ms,
            configured=True,
        )

    async def list_questions(self, location_name: str, *, page_size: int = 20) -> list[dict[str, Any]]:
        validated = validate_location_name(location_name)
        loc_id = location_id_from_location_name(validated)
        size = max(1, min(50, int(page_size)))
        data, _, _ = await self._request(
            "GET",
            f"https://mybusinessqanda.googleapis.com/v1/locations/{loc_id}/questions",
            params={"pageSize": size},
        )
        out: list[dict[str, Any]] = []
        for item in data.get("questions") or []:
            if isinstance(item, dict):
                out.append(
                    {
                        "name": item.get("name"),
                        "text": item.get("text"),
                        "total_answer_count": item.get("totalAnswerCount"),
                        "create_time": item.get("createTime"),
                    }
                )
        return out

    async def answer_question(self, request: GbpQaAnswerRequest, *, dry_run: bool = False) -> GbpQaAnswerResult:
        body = request.to_google_body()
        if dry_run:
            return GbpQaAnswerResult(
                question_name=request.question_name,
                location_name=request.location_name,
                dry_run=True,
                status="dry_run",
                configured=self.is_configured,
                google_body=body,
            )
        loc_id = location_id_from_location_name(request.location_name)
        q_id = request.question_name.rsplit("/questions/", 1)[-1]
        data, http_status, elapsed_ms = await self._request(
            "POST",
            f"https://mybusinessqanda.googleapis.com/v1/locations/{loc_id}/questions/{q_id}/answers:upsert",
            json_body=body,
            is_mutation=True,
        )
        ans_name = str(data.get("name") or "").strip() or None
        if not ans_name and not data.get("text"):
            raise GbpOutcomeUnknownError("GBP Q&A answer response missing confirmation fields; verify GBP before retrying")
        return GbpQaAnswerResult(
            question_name=request.question_name,
            location_name=request.location_name,
            dry_run=False,
            status="published",
            answer_name=ans_name,
            http_status=http_status,
            elapsed_ms=elapsed_ms,
            configured=True,
        )

    async def update_hours(
        self,
        request: GbpHoursUpdateRequest,
        *,
        dry_run: bool = False,
        merge_existing_special_hours: bool = True,
    ) -> GbpHoursUpdateResult:
        body, update_mask = request.to_google_body()
        if dry_run:
            return GbpHoursUpdateResult(
                location_name=request.location_name,
                dry_run=True,
                status="dry_run",
                update_mask=update_mask,
                configured=self.is_configured,
                google_body=body,
            )
        loc_id = location_id_from_location_name(request.location_name)
        if merge_existing_special_hours and request.special_hours:
            # Merge with existing specialHours by startDate so adding 1 holiday never wipes other holidays.
            try:
                existing_data, _, _ = await self._request(
                    "GET",
                    f"{self._info_base}/locations/{loc_id}",
                    params={"readMask": "specialHours"},
                )
                existing_periods = (
                    (existing_data.get("specialHours") or {}).get("specialHourPeriods")
                    if isinstance(existing_data, dict)
                    else None
                )
                if isinstance(existing_periods, list) and existing_periods:
                    def _date_key(p: dict[str, Any]) -> tuple[Any, Any, Any]:
                        sd = p.get("startDate") if isinstance(p.get("startDate"), dict) else {}
                        return (sd.get("year"), sd.get("month"), sd.get("day"))

                    incoming_keys = {_date_key(p) for p in request.special_hours}
                    preserved = [
                        p
                        for p in existing_periods
                        if isinstance(p, dict) and _date_key(p) not in incoming_keys
                    ]
                    body["specialHours"] = {"specialHourPeriods": [*preserved, *list(request.special_hours)]}
            except GbpError as exc:
                raise GbpAPIError(
                    "Could not read existing GBP specialHours before merging; refusing to overwrite existing holidays."
                ) from exc
        data, http_status, elapsed_ms = await self._request(
            "PATCH",
            f"{self._info_base}/locations/{loc_id}",
            params={"updateMask": update_mask},
            json_body=body,
            is_mutation=True,
        )
        if not isinstance(data, dict) or not (data.get("name") or data.get("regularHours") or data.get("specialHours")):
            raise GbpOutcomeUnknownError("GBP hours update response missing confirmation fields; verify GBP before retrying")
        return GbpHoursUpdateResult(
            location_name=request.location_name,
            dry_run=False,
            status="published",
            update_mask=update_mask,
            http_status=http_status,
            elapsed_ms=elapsed_ms,
            configured=True,
        )
