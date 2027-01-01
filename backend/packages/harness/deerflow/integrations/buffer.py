"""Buffer GraphQL API (2026) client and approval payload contract.

Talks to Buffer's official GraphQL endpoint (``https://api.buffer.com``) with
Bearer token authentication (``BUFFER_API_KEY``). Nothing here runs before a
human approves the pending action in the Approvals inbox.

Safety invariants:
- Fail-closed when ``BUFFER_API_KEY`` is unset or blank (zero network calls).
- Supports dry-run mode (``BUFFER_DRY_RUN=true`` or ``payload.dry_run=True``);
  an operator-set ``BUFFER_DRY_RUN=true`` cannot be disabled by a payload.
- Optional ``BUFFER_ALLOWED_CHANNEL_IDS`` allowlist pins allowed channel IDs.
- API keys and bearer tokens are scrubbed from all errors, receipts, and logs.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx

from deerflow.approvals.workflow import InvalidPayloadError, register_action_type

ACTION_TYPE = "buffer_post"

DEFAULT_BUFFER_API_URL = "https://api.buffer.com"
DEFAULT_TIMEOUT_SECONDS = 30.0

BUFFER_API_KEY_ENV = "BUFFER_API_KEY"
BUFFER_API_URL_ENV = "BUFFER_API_URL"
BUFFER_DRY_RUN_ENV = "BUFFER_DRY_RUN"
BUFFER_ORGANIZATION_ID_ENV = "BUFFER_ORGANIZATION_ID"
BUFFER_ALLOWED_CHANNEL_IDS_ENV = "BUFFER_ALLOWED_CHANNEL_IDS"
BUFFER_WORKSPACE_CHANNELS_ENV = "BUFFER_WORKSPACE_CHANNELS"
BUFFER_WORKSPACE_ORGANIZATIONS_ENV = "BUFFER_WORKSPACE_ORGANIZATIONS"

TRUTHY_ENV_VALUES = frozenset({"1", "true", "yes", "on"})

SUPPORTED_SERVICES: dict[str, str] = {
    "googlebusiness": "google",
    "linkedin": "linkedin",
    "facebook": "facebook",
    "instagram": "instagram",
    "twitter": "twitter",
    "tiktok": "tiktok",
    "youtube": "youtube",
    "reddit": "reddit",
}

SERVICE_ALIASES: dict[str, str] = {
    "gbp": "googlebusiness",
    "google": "googlebusiness",
    "google_business": "googlebusiness",
    "google_business_profile": "googlebusiness",
    "googlebusiness": "googlebusiness",
    "linkedin": "linkedin",
    "facebook": "facebook",
    "fb": "facebook",
    "instagram": "instagram",
    "ig": "instagram",
    "twitter": "twitter",
    "x": "twitter",
    "tiktok": "tiktok",
    "tik_tok": "tiktok",
    "youtube": "youtube",
    "yt": "youtube",
    "reddit": "reddit",
}

SHARE_MODES = ("addToQueue", "customScheduled", "shareNow", "shareNext")
INPUT_MODES = ("draft", *SHARE_MODES)
SCHEDULING_TYPES = ("automatic", "notification")
ASSET_TYPES = ("image", "video", "document")
GBP_POST_TYPES = ("whats_new", "offer", "event")
GBP_ACTION_TYPES = ("book", "call", "learn_more", "none", "order", "shop", "signup")
FACEBOOK_POST_TYPES = ("post", "story", "reel")
INSTAGRAM_POST_TYPES = ("post", "reel", "story", "carousel")

_CREDENTIAL_KEY_RE = re.compile(
    r"(?:api[_-]?key|access[_-]?token|refresh[_-]?token|auth(?:orization)?|bearer|password|passwd|secret|private[_-]?key|client[_-]?secret|cookie)",
    re.IGNORECASE,
)
_INLINE_SECRET_RE = re.compile(r"(Bearer\s+[\w.~+/=-]{6,}|(?i:(?:api[_-]?key|access[_-]?token|token|password|secret)\s*[:=]\s*)\S+)")

GET_ORGANIZATIONS_QUERY = """
query GetOrganizations {
  account {
    id
    email
    organizations {
      id
      name
    }
  }
}
""".strip()

GET_CHANNELS_QUERY = """
query GetChannels($organizationId: OrganizationId!) {
  channels(input: { organizationId: $organizationId }) {
    id
    name
    displayName
    service
    avatar
    isQueuePaused
  }
}
""".strip()

CREATE_POST_MUTATION = """
mutation CreatePost($input: CreatePostInput!) {
  createPost(input: $input) {
    __typename
    ... on PostActionSuccess {
      post {
        id
        text
        status
        dueAt
        externalLink
      }
    }
    ... on MutationError {
      message
    }
  }
}
""".strip()


GET_POST_QUERY = """
query GetPost($input: PostInput!) {
  post(input: $input) {
    id
    status
    channelId
    dueAt
    sentAt
    externalLink
    error {
      message
    }
  }
}
""".strip()


class BufferError(RuntimeError):
    """Base error for Buffer API operations."""


class BufferNotConfiguredError(BufferError):
    """Raised when BUFFER_API_KEY is unset or blank."""


class BufferAuthError(BufferError):
    """Raised on HTTP 401/403 from Buffer."""


class BufferRateLimitError(BufferError):
    """Raised on HTTP 429 from Buffer."""

    def __init__(self, message: str, *, retry_after: str | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class BufferAPIError(BufferError):
    """Raised on non-200 HTTP responses or malformed payloads from Buffer."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class BufferGraphQLError(BufferError):
    """Raised when Buffer returns top-level GraphQL ``errors``."""

    def __init__(self, message: str, *, errors: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.errors = errors or []


class BufferMutationError(BufferError):
    """Raised when ``createPost`` returns a typed ``MutationError`` union member."""

    def __init__(self, message: str, *, error_type: str = "MutationError") -> None:
        super().__init__(message)
        self.error_type = error_type


class BufferNetworkError(BufferError):
    """Raised when Buffer could not be reached before the request was sent."""


class BufferOutcomeUnknownError(BufferError):
    """Raised when a write request timed out or broke after send; reconcile before retrying."""


@dataclass(frozen=True)
class BufferOrganization:
    id: str
    name: str


@dataclass(frozen=True)
class BufferChannel:
    id: str
    name: str
    display_name: str
    service: str
    organization_id: str
    organization_name: str = ""
    avatar: str | None = None
    is_queue_paused: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "display_name": self.display_name,
            "service": self.service,
            "organization_id": self.organization_id,
            "organization_name": self.organization_name,
            "avatar": self.avatar,
            "is_queue_paused": self.is_queue_paused,
        }


@dataclass(frozen=True)
class BufferPostRequest:
    channel_id: str
    service: str
    text: str
    mode: str
    scheduling_type: str = "automatic"
    save_to_draft: bool = False
    due_at: str | None = None
    assets: tuple[dict[str, Any], ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)
    dry_run: bool = False

    def to_graphql_input(self) -> dict[str, Any]:
        graphql_input: dict[str, Any] = {
            "channelId": self.channel_id,
            "schedulingType": self.scheduling_type,
            "mode": self.mode,
        }
        if self.text:
            graphql_input["text"] = self.text
        if self.save_to_draft:
            graphql_input["saveToDraft"] = True
        if self.due_at:
            graphql_input["dueAt"] = self.due_at
        if self.assets:
            graphql_input["assets"] = list(self.assets)
        if self.metadata:
            graphql_input["metadata"] = self.metadata
        return graphql_input


@dataclass(frozen=True)
class BufferPostResult:
    provider: str
    channel_id: str
    service: str
    mode: str
    scheduling_type: str
    save_to_draft: bool
    dry_run: bool
    status: str
    post_id: str | None = None
    post_status: str | None = None
    due_at: str | None = None
    external_link: str | None = None
    http_status: int | None = None
    elapsed_ms: int = 0
    api_key_configured: bool = False
    graphql_input: dict[str, Any] | None = None
    timestamp_utc: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def to_receipt(self, *, action_id: str | None = None, secret: str | None = None) -> dict[str, Any]:
        receipt: dict[str, Any] = {
            "provider": self.provider,
            "state": self.status,
            "channel_id": self.channel_id,
            "service": self.service,
            "mode": self.mode,
            "scheduling_type": self.scheduling_type,
            "save_to_draft": self.save_to_draft,
            "dry_run": self.dry_run,
            "api_key_configured": self.api_key_configured,
            "post_id": self.post_id,
            "post_status": self.post_status,
            "due_at": self.due_at,
            "external_link": sanitize_receipt_value(self.external_link, secret=secret) if self.external_link is not None else None,
            "http_status": self.http_status,
            "elapsed_ms": self.elapsed_ms,
            "timestamp_utc": self.timestamp_utc,
        }
        if self.post_status not in (None, "unknown"):
            receipt["status_source"] = "buffer"
        if action_id is not None:
            receipt["action_id"] = action_id
        if self.dry_run and self.graphql_input is not None:
            receipt["graphql_input"] = sanitize_receipt_value(self.graphql_input, secret=secret)
        return receipt


_HTTP_URL_INLINE_RE = re.compile(r"https?://[^\s'\"<>]+", re.IGNORECASE)
_CHANNEL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def redact_url_credentials(url: str) -> str:
    """Strip query strings, fragments, and embedded userinfo from an HTTP(S) URL for safe receipt storage."""
    try:
        parsed = urlparse(url)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            return url
        host = parsed.hostname or ""
        if not host:
            return "[redacted-url]"
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        port = parsed.port
        netloc = f"{host}:{port}" if port is not None else host
        query = "[redacted]" if parsed.query else ""
        return urlunparse((parsed.scheme, netloc, parsed.path, "", query, ""))
    except ValueError:
        return "[redacted-url]"


def sanitize_receipt_value(value: Any, secret: str | None = None) -> Any:
    """Recursively scrub secrets and query-bearing URL credentials before persisting a receipt or error."""
    if isinstance(value, str):
        return scrub_secret(value, secret)
    if isinstance(value, list):
        return [sanitize_receipt_value(item, secret) for item in value]
    if isinstance(value, tuple):
        return [sanitize_receipt_value(item, secret) for item in value]
    if isinstance(value, dict):
        return {str(k): sanitize_receipt_value(v, secret) for k, v in value.items()}
    return value


def scrub_secret(text: str, secret: str | None = None) -> str:
    """Remove any API key, inline bearer/secret tokens, and URL credentials/queries before logging or returning text."""
    cleaned = _HTTP_URL_INLINE_RE.sub(lambda m: redact_url_credentials(m.group(0)), text)
    if secret:
        trimmed = secret.strip()
        if trimmed:
            cleaned = cleaned.replace(trimmed, "[redacted]")
    return _INLINE_SECRET_RE.sub("[redacted]", cleaned)


def env_dry_run_enabled(env: Mapping[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return source.get(BUFFER_DRY_RUN_ENV, "").strip().lower() in TRUTHY_ENV_VALUES


def parse_allowed_channel_ids(env: Mapping[str, str] | None = None) -> frozenset[str] | None:
    source = os.environ if env is None else env
    if BUFFER_ALLOWED_CHANNEL_IDS_ENV not in source:
        return None
    raw = source.get(BUFFER_ALLOWED_CHANNEL_IDS_ENV) or ""
    return frozenset(item.strip() for item in raw.split(",") if item.strip())


def parse_workspace_channel_map(env: Mapping[str, str] | None = None) -> dict[str, frozenset[str]] | None:
    """Parse ``BUFFER_WORKSPACE_CHANNELS`` JSON mapping ``{workspace_id: [channel_ids]}``; fail closed if invalid."""
    source = os.environ if env is None else env
    if BUFFER_WORKSPACE_CHANNELS_ENV not in source:
        return None
    raw = (source.get(BUFFER_WORKSPACE_CHANNELS_ENV) or "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise InvalidPayloadError("BUFFER_WORKSPACE_CHANNELS must be valid JSON") from exc
    if not isinstance(parsed, dict):
        raise InvalidPayloadError("BUFFER_WORKSPACE_CHANNELS must be a JSON object")
    out: dict[str, frozenset[str]] = {}
    for ws_id, channels in parsed.items():
        ws = str(ws_id or "").strip()
        if not ws or not isinstance(channels, list) or not all(isinstance(c, str) for c in channels):
            raise InvalidPayloadError("BUFFER_WORKSPACE_CHANNELS entries must map workspace IDs to lists of channel IDs")
        out[ws] = frozenset(c.strip() for c in channels if c.strip())
    return out


def parse_workspace_org_map(env: Mapping[str, str] | None = None) -> dict[str, str] | None:
    """Parse ``BUFFER_WORKSPACE_ORGANIZATIONS`` JSON mapping ``{workspace_id: buffer_org_id}``; fail closed if invalid."""
    source = os.environ if env is None else env
    if BUFFER_WORKSPACE_ORGANIZATIONS_ENV not in source:
        return None
    raw = (source.get(BUFFER_WORKSPACE_ORGANIZATIONS_ENV) or "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise InvalidPayloadError("BUFFER_WORKSPACE_ORGANIZATIONS must be valid JSON") from exc
    if not isinstance(parsed, dict):
        raise InvalidPayloadError("BUFFER_WORKSPACE_ORGANIZATIONS must be a JSON object")
    out: dict[str, str] = {}
    for ws_id, org_id in parsed.items():
        ws = str(ws_id or "").strip()
        org = str(org_id or "").strip() if isinstance(org_id, str) else ""
        if not ws or not org:
            raise InvalidPayloadError("BUFFER_WORKSPACE_ORGANIZATIONS entries must map workspace IDs to non-empty Buffer org IDs")
        out[ws] = org
    return out


def normalize_service(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise InvalidPayloadError("Buffer post requires payload.service (googlebusiness, linkedin, facebook, instagram, or twitter)")
    key = raw.strip().lower().replace("-", "_").replace(" ", "_")
    canonical = SERVICE_ALIASES.get(key)
    if canonical is None:
        allowed = ", ".join(sorted(SUPPORTED_SERVICES))
        raise InvalidPayloadError(f"Unsupported Buffer service {raw!r}; expected one of: {allowed}")
    return canonical


def _validate_http_url(url: Any, field_name: str, *, allow_loopback_http: bool = False) -> str:
    if not isinstance(url, str) or not url.strip():
        raise InvalidPayloadError(f"{field_name} must be a non-empty HTTP(S) URL")
    trimmed = url.strip()
    if any(ch.isspace() or ord(ch) < 32 for ch in trimmed):
        raise InvalidPayloadError(f"{field_name} is not a valid HTTP(S) URL")
    try:
        parsed = urlparse(trimmed)
        _ = parsed.port
    except ValueError as exc:
        raise InvalidPayloadError(f"{field_name} is not a valid HTTP(S) URL") from exc
    if parsed.scheme.lower() not in {"http", "https"}:
        raise InvalidPayloadError(f"{field_name} must use http:// or https://")
    if not parsed.netloc or not parsed.hostname:
        raise InvalidPayloadError(f"{field_name} must include a hostname")
    if parsed.username is not None or parsed.password is not None:
        raise InvalidPayloadError(f"{field_name} must not contain embedded credentials")
    if parsed.scheme.lower() == "http" and allow_loopback_http and parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise InvalidPayloadError(f"{field_name} must use https:// for non-local hosts")
    return trimmed


def _reject_credential_keys(value: Any, path: str = "payload") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            key_str = str(key)
            if _CREDENTIAL_KEY_RE.search(key_str):
                raise InvalidPayloadError(f"Credential-bearing field {path}.{key_str!r} is not allowed in Buffer post payloads")
            _reject_credential_keys(child, f"{path}.{key_str}")
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            _reject_credential_keys(item, f"{path}[{idx}]")


def _normalize_due_at(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise InvalidPayloadError("due_at must be a timezone-aware ISO-8601 timestamp")
    candidate = raw.strip()
    iso_candidate = candidate[:-1] + "+00:00" if candidate.endswith(("Z", "z")) else candidate
    try:
        parsed = datetime.fromisoformat(iso_candidate)
    except ValueError as exc:
        raise InvalidPayloadError("due_at must be a valid ISO-8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise InvalidPayloadError("due_at must include an explicit timezone offset or trailing 'Z'")
    return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _normalize_assets(raw_assets: Any) -> tuple[dict[str, Any], ...]:
    if raw_assets is None:
        return ()
    if not isinstance(raw_assets, list):
        raise InvalidPayloadError("payload.assets must be a list of media objects")
    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_assets):
        if not isinstance(item, dict):
            raise InvalidPayloadError(f"payload.assets[{idx}] must be an object")
        # Support either Buffer-native {"image": {"url": ...}} or flat {"type": "image", "url": ...}
        native_keys = [k for k in ASSET_TYPES if k in item]
        if native_keys:
            if len(native_keys) != 1 or len(item) != 1:
                raise InvalidPayloadError(f"payload.assets[{idx}] must specify exactly one of image, video, or document")
            kind = native_keys[0]
            body = item[kind]
            if not isinstance(body, dict):
                raise InvalidPayloadError(f"payload.assets[{idx}].{kind} must be an object")
            prefix = f"payload.assets[{idx}].{kind}"
        else:
            kind = str(item.get("type") or "").strip().lower()
            if kind not in ASSET_TYPES:
                raise InvalidPayloadError(f"payload.assets[{idx}].type must be one of: image, video, document")
            body = {k: v for k, v in item.items() if k != "type"}
            prefix = f"payload.assets[{idx}]"

        allowed_asset_keys = {"url", "thumbnailUrl", "thumbnail_url", "metadata"} | ({"title"} if kind == "document" else set())
        unknown_asset_keys = [k for k in body if k not in allowed_asset_keys]
        if unknown_asset_keys:
            raise InvalidPayloadError(f"Unsupported {kind} asset fields at {prefix}: {', '.join(sorted(str(k) for k in unknown_asset_keys))}")
        if body.get("thumbnailUrl") is not None and body.get("thumbnail_url") is not None:
            raise InvalidPayloadError(f"{prefix} cannot specify both thumbnailUrl and thumbnail_url")

        url = _validate_http_url(body.get("url"), f"{prefix}.url")
        entry: dict[str, Any] = {"url": url}
        thumb = body.get("thumbnailUrl") if body.get("thumbnailUrl") is not None else body.get("thumbnail_url")
        if thumb is not None:
            entry["thumbnailUrl"] = _validate_http_url(thumb, f"{prefix}.thumbnailUrl")
        if kind == "document":
            title = body.get("title")
            if not isinstance(title, str) or not title.strip():
                raise InvalidPayloadError(f"{prefix}.title must be a non-empty string for document assets")
            if "thumbnailUrl" not in entry:
                raise InvalidPayloadError(f"{prefix}.thumbnailUrl is required for document assets")
            entry["title"] = title.strip()
        if "metadata" in body and body["metadata"] is not None:
            if not isinstance(body["metadata"], dict):
                raise InvalidPayloadError(f"{prefix}.metadata must be an object")
            meta_clean = dict(body["metadata"])
            if meta_clean.get("animatedThumbnail") is not None:
                meta_clean["animatedThumbnail"] = _validate_http_url(
                    meta_clean["animatedThumbnail"], f"{prefix}.metadata.animatedThumbnail"
                )
            entry["metadata"] = meta_clean
        normalized.append({kind: entry})
    return tuple(normalized)


_SERVICE_METADATA_FIELDS: dict[str, frozenset[str]] = {
    "googlebusiness": frozenset(
        {
            "type",
            "post_type",
            "title",
            "detailsWhatsNew",
            "details_whats_new",
            "cta_button",
            "button",
            "cta_link",
            "link",
            "detailsOffer",
            "details_offer",
            "detailsEvent",
            "details_event",
        }
    ),
    "linkedin": frozenset({"firstComment", "first_comment", "linkAttachment", "link_attachment", "annotations"}),
    "facebook": frozenset({"type", "post_type", "firstComment", "first_comment", "linkAttachment", "link_attachment", "annotations"}),
    "instagram": frozenset(
        {
            "type",
            "post_type",
            "shouldShareToFeed",
            "should_share_to_feed",
            "firstComment",
            "first_comment",
            "link",
            "geolocation",
            "isAiGenerated",
            "is_ai_generated",
        }
    ),
    "twitter": frozenset({"isAiGenerated", "is_ai_generated", "retweet", "thread"}),
    "tiktok": frozenset({"title", "firstComment", "first_comment", "isAiGenerated", "is_ai_generated"}),
    "youtube": frozenset({"title", "category", "privacy", "isAiGenerated", "is_ai_generated"}),
    "reddit": frozenset({"title", "subreddit", "flair", "link"}),
}

_GBP_WHATS_NEW_KEYS = frozenset({"button", "link"})
_GBP_OFFER_KEYS = frozenset({"code", "endDate", "link", "startDate", "terms", "title"})
_GBP_EVENT_KEYS = frozenset({"button", "endDate", "isFullDayEvent", "link", "startDate", "title"})
_LINK_ATTACHMENT_KEYS = frozenset({"url", "title", "description", "thumbnail"})
_RETWEET_KEYS = frozenset({"id", "comment"})
_THREAD_ITEM_KEYS = frozenset({"text", "assets", "metadata"})


def _normalize_gbp_action_button(raw: Any, field_name: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise InvalidPayloadError(f"{field_name} must be a non-empty string")
    normalized = raw.strip().lower().replace("-", "_").replace(" ", "_")
    if normalized not in GBP_ACTION_TYPES:
        raise InvalidPayloadError(f"{field_name} must be one of: {', '.join(GBP_ACTION_TYPES)}")
    return normalized


def _normalize_link_attachment(raw: Any, field_prefix: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise InvalidPayloadError(f"{field_prefix} must be an object")
    bad_keys = [k for k in raw if k not in _LINK_ATTACHMENT_KEYS]
    if bad_keys:
        raise InvalidPayloadError(f"Unsupported {field_prefix} fields: {', '.join(sorted(bad_keys))}")
    cleaned: dict[str, Any] = {"url": _validate_http_url(raw.get("url"), f"{field_prefix}.url")}
    for text_field in ("title", "description"):
        if raw.get(text_field) is not None:
            if not isinstance(raw[text_field], str):
                raise InvalidPayloadError(f"{field_prefix}.{text_field} must be a string")
            cleaned[text_field] = raw[text_field]
    if raw.get("thumbnail") is not None:
        thumb = raw["thumbnail"]
        if isinstance(thumb, str):
            cleaned["thumbnail"] = {"url": _validate_http_url(thumb, f"{field_prefix}.thumbnail")}
        elif isinstance(thumb, dict):
            bad_thumb = [k for k in thumb if k != "url"]
            if bad_thumb:
                raise InvalidPayloadError(f"Unsupported {field_prefix}.thumbnail fields: {', '.join(sorted(bad_thumb))}")
            cleaned["thumbnail"] = {"url": _validate_http_url(thumb.get("url"), f"{field_prefix}.thumbnail.url")}
        else:
            raise InvalidPayloadError(f"{field_prefix}.thumbnail must be an HTTP(S) URL or {{'url': ...}} object")
    return cleaned


def _normalize_annotations(raw: Any, *, url_key: str, field_prefix: str) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise InvalidPayloadError(f"{field_prefix} must be a list")
    cleaned: list[dict[str, Any]] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            raise InvalidPayloadError(f"{field_prefix}[{idx}] must be an object")
        entry = dict(item)
        if entry.get(url_key) is not None:
            entry[url_key] = _validate_http_url(entry[url_key], f"{field_prefix}[{idx}].{url_key}")
        cleaned.append(entry)
    return cleaned


# Buffer refuses a post on these networks without a post type, so a plain text post still carries one.
_REQUIRED_METADATA_DEFAULTS: dict[str, dict[str, Any]] = {
    "googlebusiness": {"google": {"type": "whats_new"}},
    "facebook": {"facebook": {"type": "post"}},
    "instagram": {"instagram": {"type": "post", "shouldShareToFeed": True}},
}


def _normalize_service_metadata(service: str, raw_meta: Any, *, has_assets: bool) -> dict[str, Any]:
    if raw_meta is not None and not isinstance(raw_meta, dict):
        raise InvalidPayloadError("payload.metadata must be an object")
    if not raw_meta:
        return {key: dict(value) for key, value in _REQUIRED_METADATA_DEFAULTS.get(service, {}).items()}
    meta_key = SUPPORTED_SERVICES[service]
    # Accept either {"google": {...}} / {"linkedin": {...}} or flat platform fields — never mixed.
    service_keys = set(SUPPORTED_SERVICES.values())
    present_service_keys = set(raw_meta) & service_keys
    unknown_top = set(raw_meta) - service_keys
    if present_service_keys:
        if unknown_top:
            raise InvalidPayloadError(
                f"payload.metadata cannot mix service blocks with flat top-level fields: {', '.join(sorted(unknown_top))}"
            )
        if meta_key not in raw_meta:
            raise InvalidPayloadError(f"payload.metadata does not match service {service!r} (expected {meta_key!r})")
        section = raw_meta[meta_key]
        if not isinstance(section, dict):
            raise InvalidPayloadError(f"payload.metadata.{meta_key} must be an object")
        other_keys = [k for k in raw_meta if k != meta_key and raw_meta[k] is not None]
        if other_keys:
            raise InvalidPayloadError(f"payload.metadata contains unrelated service blocks: {', '.join(sorted(other_keys))}")
    else:
        section = raw_meta

    allowed_fields = _SERVICE_METADATA_FIELDS[service]
    unsupported_fields = [k for k in section if k not in allowed_fields]
    if unsupported_fields:
        raise InvalidPayloadError(f"Unsupported {service} metadata fields: {', '.join(sorted(unsupported_fields))}")

    cleaned: dict[str, Any] = {}
    if service == "googlebusiness":
        if section.get("type") is not None and section.get("post_type") is not None:
            raise InvalidPayloadError("Google Business Profile metadata cannot specify both type and post_type")
        raw_post_type = str(section.get("type") or section.get("post_type") or "whats_new").strip().lower()
        post_type = "whats_new" if raw_post_type == "post" else raw_post_type
        if post_type not in GBP_POST_TYPES:
            raise InvalidPayloadError(f"Google Business Profile post type must be one of: {', '.join(GBP_POST_TYPES)}")
        cleaned["type"] = post_type
        title = section.get("title")
        if title is not None:
            if not isinstance(title, str) or not title.strip():
                raise InvalidPayloadError("Google Business Profile metadata.title must be a non-empty string")
            cleaned["title"] = title.strip()
        if section.get("detailsWhatsNew") is not None and section.get("details_whats_new") is not None:
            raise InvalidPayloadError("Google Business Profile metadata cannot specify both detailsWhatsNew and details_whats_new")
        if section.get("cta_button") is not None and section.get("button") is not None:
            raise InvalidPayloadError("Google Business Profile metadata cannot specify both cta_button and button")
        if section.get("cta_link") is not None and section.get("link") is not None:
            raise InvalidPayloadError("Google Business Profile metadata cannot specify both cta_link and link")
        whats_new = section.get("detailsWhatsNew") if section.get("detailsWhatsNew") is not None else section.get("details_whats_new")
        cta_button = section.get("cta_button") if section.get("cta_button") is not None else section.get("button")
        cta_link = section.get("cta_link") if section.get("cta_link") is not None else section.get("link")
        if whats_new is not None and (cta_button is not None or cta_link is not None):
            raise InvalidPayloadError(
                "Google Business Profile metadata cannot combine detailsWhatsNew with flat cta_button/button/cta_link/link fields"
            )
        if whats_new is not None:
            if not isinstance(whats_new, dict):
                raise InvalidPayloadError("Google Business Profile detailsWhatsNew must be an object")
            bad_wn = [k for k in whats_new if k not in _GBP_WHATS_NEW_KEYS]
            if bad_wn:
                raise InvalidPayloadError(f"Unsupported Google Business Profile detailsWhatsNew fields: {', '.join(sorted(bad_wn))}")
            wn_clean: dict[str, Any] = {}
            if whats_new.get("button") is not None:
                wn_clean["button"] = _normalize_gbp_action_button(whats_new["button"], "metadata.google.detailsWhatsNew.button")
            if whats_new.get("link") is not None:
                wn_clean["link"] = _validate_http_url(whats_new["link"], "metadata.google.detailsWhatsNew.link")
            cleaned["detailsWhatsNew"] = wn_clean
        elif cta_button is not None or cta_link is not None:
            wn_clean = {}
            if cta_button is not None:
                wn_clean["button"] = _normalize_gbp_action_button(cta_button, "metadata.google.cta_button")
            if cta_link is not None:
                wn_clean["link"] = _validate_http_url(cta_link, "metadata.google.cta_link")
            cleaned["detailsWhatsNew"] = wn_clean
        if section.get("detailsOffer") is not None and section.get("details_offer") is not None:
            raise InvalidPayloadError("Google Business Profile metadata cannot specify both detailsOffer and details_offer")
        offer_val = section.get("detailsOffer") if section.get("detailsOffer") is not None else section.get("details_offer")
        if offer_val is not None:
            if not isinstance(offer_val, dict):
                raise InvalidPayloadError("Google Business Profile detailsOffer must be an object")
            bad_offer = [k for k in offer_val if k not in _GBP_OFFER_KEYS]
            if bad_offer:
                raise InvalidPayloadError(f"Unsupported Google Business Profile detailsOffer fields: {', '.join(sorted(bad_offer))}")
            offer_clean: dict[str, Any] = {}
            for str_field in ("code", "terms", "title"):
                if offer_val.get(str_field) is not None:
                    if not isinstance(offer_val[str_field], str) or not offer_val[str_field].strip():
                        raise InvalidPayloadError(f"metadata.google.detailsOffer.{str_field} must be a non-empty string")
                    offer_clean[str_field] = offer_val[str_field].strip()
            if offer_val.get("link") is not None:
                offer_clean["link"] = _validate_http_url(offer_val["link"], "metadata.google.detailsOffer.link")
            for dt_field in ("startDate", "endDate"):
                if offer_val.get(dt_field) is not None:
                    offer_clean[dt_field] = _normalize_due_at(offer_val[dt_field])
            cleaned["detailsOffer"] = offer_clean
        if section.get("detailsEvent") is not None and section.get("details_event") is not None:
            raise InvalidPayloadError("Google Business Profile metadata cannot specify both detailsEvent and details_event")
        event_val = section.get("detailsEvent") if section.get("detailsEvent") is not None else section.get("details_event")
        if event_val is not None:
            if not isinstance(event_val, dict):
                raise InvalidPayloadError("Google Business Profile detailsEvent must be an object")
            bad_event = [k for k in event_val if k not in _GBP_EVENT_KEYS]
            if bad_event:
                raise InvalidPayloadError(f"Unsupported Google Business Profile detailsEvent fields: {', '.join(sorted(bad_event))}")
            event_clean: dict[str, Any] = {}
            if event_val.get("title") is not None:
                if not isinstance(event_val["title"], str) or not event_val["title"].strip():
                    raise InvalidPayloadError("metadata.google.detailsEvent.title must be a non-empty string")
                event_clean["title"] = event_val["title"].strip()
            if event_val.get("button") is not None:
                event_clean["button"] = _normalize_gbp_action_button(event_val["button"], "metadata.google.detailsEvent.button")
            if event_val.get("link") is not None:
                event_clean["link"] = _validate_http_url(event_val["link"], "metadata.google.detailsEvent.link")
            for dt_field in ("startDate", "endDate"):
                if event_val.get(dt_field) is not None:
                    event_clean[dt_field] = _normalize_due_at(event_val[dt_field])
            full_day = event_val.get("isFullDayEvent", False)
            if not isinstance(full_day, bool):
                raise InvalidPayloadError("metadata.google.detailsEvent.isFullDayEvent must be a boolean")
            event_clean["isFullDayEvent"] = full_day
            cleaned["detailsEvent"] = event_clean

    elif service == "linkedin":
        if section.get("firstComment") is not None and section.get("first_comment") is not None:
            raise InvalidPayloadError("LinkedIn metadata cannot specify both firstComment and first_comment")
        first_comment = section.get("firstComment") if section.get("firstComment") is not None else section.get("first_comment")
        if first_comment is not None:
            if not isinstance(first_comment, str) or not first_comment.strip():
                raise InvalidPayloadError("LinkedIn firstComment must be a non-empty string")
            cleaned["firstComment"] = first_comment.strip()
        if section.get("linkAttachment") is not None and section.get("link_attachment") is not None:
            raise InvalidPayloadError("LinkedIn metadata cannot specify both linkAttachment and link_attachment")
        link_attachment = section.get("linkAttachment") if section.get("linkAttachment") is not None else section.get("link_attachment")
        if link_attachment is not None:
            if has_assets:
                raise InvalidPayloadError("LinkedIn linkAttachment cannot be combined with non-empty assets")
            cleaned["linkAttachment"] = _normalize_link_attachment(link_attachment, "metadata.linkedin.linkAttachment")
        if "annotations" in section and section["annotations"] is not None:
            cleaned["annotations"] = _normalize_annotations(section["annotations"], url_key="link", field_prefix="metadata.linkedin.annotations")

    elif service == "facebook":
        if section.get("type") is not None and section.get("post_type") is not None:
            raise InvalidPayloadError("Facebook metadata cannot specify both type and post_type")
        post_type = section.get("type") if section.get("type") is not None else section.get("post_type")
        if post_type is not None:
            normalized_fb_type = str(post_type).strip().lower()
            if normalized_fb_type not in FACEBOOK_POST_TYPES:
                raise InvalidPayloadError(f"Facebook post type must be one of: {', '.join(FACEBOOK_POST_TYPES)}")
            cleaned["type"] = normalized_fb_type
        if section.get("firstComment") is not None and section.get("first_comment") is not None:
            raise InvalidPayloadError("Facebook metadata cannot specify both firstComment and first_comment")
        first_comment = section.get("firstComment") if section.get("firstComment") is not None else section.get("first_comment")
        if first_comment is not None:
            if not isinstance(first_comment, str) or not first_comment.strip():
                raise InvalidPayloadError("Facebook firstComment must be a non-empty string")
            cleaned["firstComment"] = first_comment.strip()
        if section.get("linkAttachment") is not None and section.get("link_attachment") is not None:
            raise InvalidPayloadError("Facebook metadata cannot specify both linkAttachment and link_attachment")
        link_attachment = section.get("linkAttachment") if section.get("linkAttachment") is not None else section.get("link_attachment")
        if link_attachment is not None:
            if has_assets:
                raise InvalidPayloadError("Facebook linkAttachment cannot be combined with non-empty assets")
            cleaned["linkAttachment"] = _normalize_link_attachment(link_attachment, "metadata.facebook.linkAttachment")
        if "annotations" in section and section["annotations"] is not None:
            cleaned["annotations"] = _normalize_annotations(section["annotations"], url_key="url", field_prefix="metadata.facebook.annotations")
        cleaned.setdefault("type", "post")

    elif service == "instagram":
        if section.get("type") is not None and section.get("post_type") is not None:
            raise InvalidPayloadError("Instagram metadata cannot specify both type and post_type")
        ig_type = section.get("type") if section.get("type") is not None else section.get("post_type")
        if ig_type is not None:
            normalized_ig_type = str(ig_type).strip().lower()
            if normalized_ig_type not in INSTAGRAM_POST_TYPES:
                raise InvalidPayloadError(f"Instagram post type must be one of: {', '.join(INSTAGRAM_POST_TYPES)}")
            cleaned["type"] = normalized_ig_type
        if section.get("shouldShareToFeed") is not None and section.get("should_share_to_feed") is not None:
            raise InvalidPayloadError("Instagram metadata cannot specify both shouldShareToFeed and should_share_to_feed")
        share_to_feed = section.get("shouldShareToFeed") if section.get("shouldShareToFeed") is not None else section.get("should_share_to_feed")
        if share_to_feed is not None:
            if not isinstance(share_to_feed, bool):
                raise InvalidPayloadError("Instagram shouldShareToFeed must be a boolean")
            cleaned["shouldShareToFeed"] = share_to_feed
        if section.get("firstComment") is not None and section.get("first_comment") is not None:
            raise InvalidPayloadError("Instagram metadata cannot specify both firstComment and first_comment")
        first_comment = section.get("firstComment") if section.get("firstComment") is not None else section.get("first_comment")
        if first_comment is not None:
            if not isinstance(first_comment, str) or not first_comment.strip():
                raise InvalidPayloadError("Instagram firstComment must be a non-empty string")
            cleaned["firstComment"] = first_comment.strip()
        if "link" in section and section["link"] is not None:
            cleaned["link"] = _validate_http_url(section["link"], "metadata.instagram.link")
        if "geolocation" in section and section["geolocation"] is not None:
            if not isinstance(section["geolocation"], dict):
                raise InvalidPayloadError("Instagram geolocation must be an object")
            cleaned["geolocation"] = dict(section["geolocation"])
        if section.get("isAiGenerated") is not None and section.get("is_ai_generated") is not None:
            raise InvalidPayloadError("Instagram metadata cannot specify both isAiGenerated and is_ai_generated")
        ai_flag = section.get("isAiGenerated") if section.get("isAiGenerated") is not None else section.get("is_ai_generated")
        if ai_flag is not None:
            if not isinstance(ai_flag, bool):
                raise InvalidPayloadError("Instagram isAiGenerated must be a boolean")
            cleaned["isAiGenerated"] = ai_flag
        cleaned.setdefault("type", "post")
        cleaned.setdefault("shouldShareToFeed", True)

    elif service == "twitter":
        if section.get("isAiGenerated") is not None and section.get("is_ai_generated") is not None:
            raise InvalidPayloadError("Twitter metadata cannot specify both isAiGenerated and is_ai_generated")
        ai_flag = section.get("isAiGenerated") if section.get("isAiGenerated") is not None else section.get("is_ai_generated")
        if ai_flag is not None:
            if not isinstance(ai_flag, bool):
                raise InvalidPayloadError("Twitter isAiGenerated must be a boolean")
            cleaned["isAiGenerated"] = ai_flag
        if section.get("retweet") is not None:
            retweet = section["retweet"]
            if not isinstance(retweet, dict):
                raise InvalidPayloadError("Twitter retweet must be an object")
            bad_rt = [k for k in retweet if k not in _RETWEET_KEYS]
            if bad_rt:
                raise InvalidPayloadError(f"Unsupported Twitter retweet fields: {', '.join(sorted(bad_rt))}")
            rt_id = retweet.get("id")
            if not isinstance(rt_id, str) or not rt_id.strip():
                raise InvalidPayloadError("Twitter retweet.id must be a non-empty string")
            rt_clean: dict[str, Any] = {"id": rt_id.strip()}
            if retweet.get("comment") is not None:
                if not isinstance(retweet["comment"], str):
                    raise InvalidPayloadError("Twitter retweet.comment must be a string")
                rt_clean["comment"] = retweet["comment"]
            cleaned["retweet"] = rt_clean
        if section.get("thread") is not None:
            raw_thread = section["thread"]
            if not isinstance(raw_thread, list):
                raise InvalidPayloadError("Twitter thread must be a list of thread items")
            thread_clean: list[dict[str, Any]] = []
            for idx, item in enumerate(raw_thread):
                if not isinstance(item, dict):
                    raise InvalidPayloadError(f"Twitter thread[{idx}] must be an object")
                bad_item = [k for k in item if k not in _THREAD_ITEM_KEYS]
                if bad_item:
                    raise InvalidPayloadError(f"Unsupported Twitter thread[{idx}] fields: {', '.join(sorted(bad_item))}")
                t_entry: dict[str, Any] = {"assets": list(_normalize_assets(item.get("assets")))}
                if item.get("text") is not None:
                    if not isinstance(item["text"], str):
                        raise InvalidPayloadError(f"Twitter thread[{idx}].text must be a string")
                    t_entry["text"] = item["text"]
                if item.get("metadata") is not None:
                    if not isinstance(item["metadata"], dict):
                        raise InvalidPayloadError(f"Twitter thread[{idx}].metadata must be an object")
                    t_entry["metadata"] = dict(item["metadata"])
                thread_clean.append(t_entry)
            cleaned["thread"] = thread_clean

    return {meta_key: cleaned} if cleaned else {}


_ALLOWED_PAYLOAD_KEYS = frozenset(
    {
        "channel_id",
        "channelId",
        "service",
        "text",
        "assets",
        "save_to_draft",
        "saveToDraft",
        "mode",
        "due_at",
        "dueAt",
        "scheduling_type",
        "schedulingType",
        "dry_run",
        "dryRun",
        "metadata",
        "loop",
    }
)

_ALLOWED_LOOP_KEYS = frozenset({"client", "source_link", "draft_ref"})

_PAYLOAD_ALIAS_PAIRS = (
    ("channel_id", "channelId"),
    ("save_to_draft", "saveToDraft"),
    ("due_at", "dueAt"),
    ("scheduling_type", "schedulingType"),
    ("dry_run", "dryRun"),
)


def _validate_loop_provenance(raw_loop: Any) -> None:
    """Validate optional Client Loop provenance metadata (retained on approval rows, excluded from Buffer GraphQL)."""
    if raw_loop is None:
        return
    if not isinstance(raw_loop, dict):
        raise InvalidPayloadError("payload.loop must be an object")
    unknown_keys = [k for k in raw_loop if k not in _ALLOWED_LOOP_KEYS]
    if unknown_keys:
        raise InvalidPayloadError(f"Unsupported payload.loop fields: {', '.join(sorted(str(k) for k in unknown_keys))}")
    client = raw_loop.get("client")
    if client is not None and (not isinstance(client, str) or not client.strip() or len(client) > 128):
        raise InvalidPayloadError("payload.loop.client must be a non-empty string (max 128 chars)")
    source_link = raw_loop.get("source_link")
    if source_link is not None and (not isinstance(source_link, str) or len(source_link) > 1024):
        raise InvalidPayloadError("payload.loop.source_link must be a string (max 1024 chars)")
    draft_ref = raw_loop.get("draft_ref")
    if draft_ref is not None and not (isinstance(draft_ref, dict) or (isinstance(draft_ref, str) and len(draft_ref) <= 1024)):
        raise InvalidPayloadError("payload.loop.draft_ref must be a string (max 1024 chars) or object")


def build_post_request(target: str, payload: Any) -> BufferPostRequest:
    """Validate and normalize an approved ``buffer_post`` action into a ``BufferPostRequest``."""
    if not isinstance(payload, dict):
        raise InvalidPayloadError("Buffer post payload must be an object")
    _reject_credential_keys(payload)

    unknown_fields = [k for k in payload if k not in _ALLOWED_PAYLOAD_KEYS]
    if unknown_fields:
        raise InvalidPayloadError(f"Unsupported Buffer post payload fields: {', '.join(sorted(str(k) for k in unknown_fields))}")

    _validate_loop_provenance(payload.get("loop"))

    for snake_key, camel_key in _PAYLOAD_ALIAS_PAIRS:
        if payload.get(snake_key) is not None and payload.get(camel_key) is not None:
            raise InvalidPayloadError(f"Buffer post payload cannot specify both {snake_key} and {camel_key}")

    target_id = target.strip() if isinstance(target, str) else ""
    payload_channel_raw = payload.get("channel_id") if payload.get("channel_id") is not None else payload.get("channelId")
    payload_channel = payload_channel_raw.strip() if isinstance(payload_channel_raw, str) else ""
    if payload_channel_raw is not None and not isinstance(payload_channel_raw, str):
        raise InvalidPayloadError("payload.channel_id must be a string")
    if target_id and payload_channel and target_id != payload_channel:
        raise InvalidPayloadError("target and payload.channel_id must match")
    channel_id = target_id or payload_channel
    if not channel_id:
        raise InvalidPayloadError("Buffer post requires a non-empty target channel_id")
    if not _CHANNEL_ID_RE.fullmatch(channel_id):
        raise InvalidPayloadError("Buffer channel_id must be 1-128 alphanumeric, underscore, or hyphen characters")

    service = normalize_service(payload.get("service"))

    raw_text = payload.get("text", "")
    if raw_text is None:
        raw_text = ""
    if not isinstance(raw_text, str):
        raise InvalidPayloadError("payload.text must be a string")
    text = raw_text.strip()

    assets = _normalize_assets(payload.get("assets"))
    if not text and not assets:
        raise InvalidPayloadError("Buffer post requires non-empty payload.text or at least one asset")
    if service == "instagram":
        has_visual = any("image" in asset or "video" in asset for asset in assets)
        if not has_visual:
            raise InvalidPayloadError("Instagram posts require at least one image or video asset")

    raw_save_to_draft = payload.get("save_to_draft") if payload.get("save_to_draft") is not None else payload.get("saveToDraft")
    if raw_save_to_draft is not None and not isinstance(raw_save_to_draft, bool):
        raise InvalidPayloadError("payload.save_to_draft must be a boolean")

    raw_mode = payload.get("mode")
    if raw_mode is None:
        input_mode = "draft" if raw_save_to_draft is not False else "addToQueue"
    elif isinstance(raw_mode, str) and raw_mode.strip() in INPUT_MODES:
        input_mode = raw_mode.strip()
    else:
        raise InvalidPayloadError(f"payload.mode must be one of: {', '.join(INPUT_MODES)}")

    raw_due_at = payload.get("due_at") if payload.get("due_at") is not None else payload.get("dueAt")
    due_at = _normalize_due_at(raw_due_at) if raw_due_at is not None else None

    if input_mode == "draft":
        if raw_save_to_draft is False:
            raise InvalidPayloadError("payload.mode='draft' conflicts with save_to_draft=false")
        save_to_draft = True
        graphql_mode = "customScheduled" if due_at is not None else "addToQueue"
    else:
        save_to_draft = bool(raw_save_to_draft)
        graphql_mode = input_mode
        if save_to_draft and graphql_mode == "shareNow":
            raise InvalidPayloadError("payload.mode='shareNow' conflicts with save_to_draft=true")

    if graphql_mode == "customScheduled" and due_at is None:
        raise InvalidPayloadError("payload.mode='customScheduled' requires payload.due_at (ISO-8601 UTC timestamp)")
    if graphql_mode != "customScheduled" and due_at is not None:
        raise InvalidPayloadError("payload.due_at is only valid with mode='customScheduled' (or mode='draft')")

    raw_sched = payload.get("scheduling_type") if payload.get("scheduling_type") is not None else payload.get("schedulingType", "automatic")
    if not isinstance(raw_sched, str) or raw_sched.strip() not in SCHEDULING_TYPES:
        raise InvalidPayloadError(f"payload.scheduling_type must be one of: {', '.join(SCHEDULING_TYPES)}")
    scheduling_type = raw_sched.strip()

    raw_dry_run = payload.get("dry_run") if payload.get("dry_run") is not None else payload.get("dryRun", False)
    if not isinstance(raw_dry_run, bool):
        raise InvalidPayloadError("payload.dry_run must be a boolean")

    metadata = _normalize_service_metadata(service, payload.get("metadata"), has_assets=bool(assets))

    return BufferPostRequest(
        channel_id=channel_id,
        service=service,
        text=text,
        mode=graphql_mode,
        scheduling_type=scheduling_type,
        save_to_draft=save_to_draft,
        due_at=due_at,
        assets=assets,
        metadata=metadata,
        dry_run=raw_dry_run,
    )


def validate_buffer_post_payload(target: str, payload: dict[str, Any]) -> None:
    """Approvals inbox validator registered for action type ``buffer_post``."""
    build_post_request(target, payload)


register_action_type(ACTION_TYPE, validate_buffer_post_payload)


_RECEIPT_STATES: dict[str, str] = {
    "error": "publish_error",
    "sent": "published",
    "published": "published",
    "draft": "draft_saved",
    "scheduled": "scheduled",
    "buffer": "scheduled",
    "queued": "scheduled",
    "needs_approval": "needs_approval",
    "sending": "sending",
}


def receipt_state_for(post_status: str) -> str:
    """MomoBot's receipt state for a Buffer post status. Only ``published`` means the post is public.

    A missing or unfamiliar status is ``unknown``: never guess one from what was requested.
    """
    return _RECEIPT_STATES.get(post_status.strip().lower(), "unknown")


_DELIVERED = ("published", "sending", "scheduled", "draft_saved", "needs_approval")
_NOT_A_FAILURE = (*_DELIVERED, "created_in_buffer", "dry_run", "outcome_unknown", "unknown")


def buffer_delivery(row: Mapping[str, Any]) -> str | None:
    """What a stored ``buffer_post`` row proves about its post. The only rule for this: screens and tools show its answer.

    A ``_DELIVERED`` state needs a complete receipt that agrees with itself: Buffer's own status, for this post on the
    approved channel and network, matching the saved state and the row. Otherwise it is ``failed`` when everything recorded says so,
    and ``unknown`` when not. A practice run is ``dry_run``, and ``None`` means nothing was tried yet. The receipt's age
    proves nothing either way.
    """
    status, receipt = row.get("status"), row.get("execution_result") or {}
    if row.get("action_type") != ACTION_TYPE or status in ("pending", "rejected"):
        return None
    state = receipt.get("state")
    raw_id = receipt.get("post_id")
    any_id = str(raw_id or "").strip()
    post_id = any_id if isinstance(raw_id, str) else ""  # only text names a post, but anything here contradicts a practice run
    said = str(receipt.get("post_status") or "").strip().lower()
    if status == "approved" and (not receipt or (state == "dry_run" and not any_id and not said)):
        return state
    payload = row.get("payload") or {}
    channel = str(row.get("target") or payload.get("channel_id") or payload.get("channelId") or "").strip()
    this_post = {"provider": "buffer", "action_id": row.get("id"), "channel_id": channel, "dry_run": False, "conflict": None}
    named = (str(part.get("service") or "").strip().lower().replace("-", "_").replace(" ", "_") for part in (payload, receipt))
    networks = {SERVICE_ALIASES.get(name, name) for name in named if name}
    if len(networks) > 1 or any(receipt.get(key, value) != value for key, value in this_post.items()):
        return "unknown"
    confirmed = bool(post_id and receipt.get("channel_id")) and receipt.get("status_source") == "buffer" and state == receipt_state_for(said)
    if confirmed and status == "executed" and state in _DELIVERED and not row.get("error"):
        return state
    failed = (confirmed or status == "failed") and state and state not in _NOT_A_FAILURE and said in ("", "unknown", "error")
    return "failed" if failed else "unknown"


class BufferGraphQLClient:
    """Async client for Buffer's official GraphQL API (``https://api.buffer.com``)."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        api_url: str | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        source = os.environ if env is None else env
        raw_key = source.get(BUFFER_API_KEY_ENV, "") if api_key is None else api_key
        self._key = raw_key.strip() if isinstance(raw_key, str) else ""
        raw_url = source.get(BUFFER_API_URL_ENV, DEFAULT_BUFFER_API_URL) if api_url is None else api_url
        self._api_url = _validate_http_url(raw_url or DEFAULT_BUFFER_API_URL, BUFFER_API_URL_ENV, allow_loopback_http=True)
        self._timeout = timeout
        self._transport = transport
        self._default_org_id = (source.get(BUFFER_ORGANIZATION_ID_ENV) or "").strip() or None

    @property
    def is_configured(self) -> bool:
        return bool(self._key)

    @property
    def api_url(self) -> str:
        return self._api_url

    def _require_key(self) -> str:
        if not self._key:
            raise BufferNotConfiguredError("BUFFER_API_KEY is not configured; refusing to call Buffer API")
        return self._key

    async def _post_graphql(
        self,
        query: str,
        variables: dict[str, Any] | None = None,
        *,
        is_mutation: bool = False,
    ) -> tuple[dict[str, Any], int, int]:
        buf_key = self._require_key()
        headers = {
            "Authorization": f"Bearer {buf_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        body: dict[str, Any] = {"query": query}
        if variables is not None:
            body["variables"] = variables

        started = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as client:
                response = await client.post(self._api_url, json=body, headers=headers)
        except (httpx.ConnectTimeout, httpx.ConnectError) as exc:
            raise BufferNetworkError(f"Could not connect to Buffer API: {type(exc).__name__}") from exc
        except (httpx.ReadTimeout, httpx.WriteTimeout, httpx.RemoteProtocolError) as exc:
            if is_mutation:
                raise BufferOutcomeUnknownError(f"Buffer request did not confirm receipt after send ({type(exc).__name__})") from exc
            raise BufferNetworkError(f"Buffer request failed: {type(exc).__name__}") from exc
        except httpx.HTTPError as exc:
            if is_mutation:
                raise BufferOutcomeUnknownError(f"Buffer transport error during mutation ({type(exc).__name__})") from exc
            raise BufferNetworkError(f"Buffer transport error: {type(exc).__name__}") from exc

        elapsed_ms = int((time.monotonic() - started) * 1000)

        if response.status_code in {401, 403}:
            raise BufferAuthError(f"Buffer API rejected credentials (HTTP {response.status_code})")
        if response.status_code == 429:
            retry_after = response.headers.get("Retry-After")
            suffix = f"; retry after {retry_after}s" if retry_after else ""
            raise BufferRateLimitError(f"Buffer API rate limit reached (HTTP 429{suffix})", retry_after=retry_after)
        if response.status_code >= 500 and is_mutation:
            raise BufferOutcomeUnknownError(
                scrub_secret(
                    f"Buffer API returned HTTP {response.status_code} after mutation; check Buffer before retrying",
                    buf_key,
                )
            )
        if response.status_code >= 400:
            raise BufferAPIError(
                scrub_secret(f"Buffer API returned HTTP {response.status_code}", buf_key),
                status_code=response.status_code,
            )

        try:
            payload = response.json()
        except ValueError as exc:
            if is_mutation:
                raise BufferOutcomeUnknownError("Buffer returned non-JSON response after mutation; check Buffer before retrying") from exc
            raise BufferAPIError("Buffer API returned invalid JSON", status_code=response.status_code) from exc

        if not isinstance(payload, dict):
            if is_mutation:
                raise BufferOutcomeUnknownError("Buffer returned unexpected non-object response after mutation; check Buffer before retrying")
            raise BufferAPIError("Buffer API returned unexpected response shape", status_code=response.status_code)

        errors = payload.get("errors")
        data = payload.get("data")
        if isinstance(errors, list) and errors:
            messages = [scrub_secret(str(err.get("message") or err), buf_key) for err in errors if isinstance(err, dict)]
            summary = "; ".join(m for m in messages if m) or "GraphQL error"
            if is_mutation:
                raise BufferOutcomeUnknownError(f"Buffer returned GraphQL errors after mutation ({summary}); check Buffer before retrying")
            raise BufferGraphQLError(summary, errors=sanitize_receipt_value(errors, secret=buf_key))

        if not isinstance(data, dict):
            if is_mutation:
                raise BufferOutcomeUnknownError("Buffer response missing data payload after mutation; check Buffer before retrying")
            raise BufferAPIError("Buffer API response missing data payload", status_code=response.status_code)
        return data, response.status_code, elapsed_ms

    async def list_organizations(self) -> list[BufferOrganization]:
        data, _, _ = await self._post_graphql(GET_ORGANIZATIONS_QUERY)
        account = data.get("account")
        if not isinstance(account, dict):
            raise BufferAPIError("Buffer GetOrganizations response missing account")
        raw_orgs = account.get("organizations")
        if not isinstance(raw_orgs, list):
            raise BufferAPIError("Buffer GetOrganizations response missing organizations")
        orgs: list[BufferOrganization] = []
        for entry in raw_orgs:
            if not isinstance(entry, dict) or not entry.get("id"):
                continue
            orgs.append(BufferOrganization(id=str(entry["id"]), name=str(entry.get("name") or "")))
        return orgs

    async def list_channels(
        self,
        organization_id: str | None = None,
        *,
        services: Iterable[str] | None = None,
    ) -> list[BufferChannel]:
        allowed_services = {normalize_service(svc) for svc in services} if services is not None else None
        org_id = (organization_id or self._default_org_id or "").strip() or None
        if org_id is not None:
            orgs = [BufferOrganization(id=org_id, name="")]
        else:
            orgs = await self.list_organizations()

        channels: list[BufferChannel] = []
        for org in orgs:
            data, _, _ = await self._post_graphql(GET_CHANNELS_QUERY, {"organizationId": org.id})
            raw_channels = data.get("channels")
            if not isinstance(raw_channels, list):
                raise BufferAPIError(f"Buffer GetChannels response missing channels for organization {org.id!r}")
            for entry in raw_channels:
                if not isinstance(entry, dict) or not entry.get("id"):
                    continue
                raw_service = str(entry.get("service") or "").strip().lower()
                canonical_service = SERVICE_ALIASES.get(raw_service, raw_service)
                if allowed_services is not None and canonical_service not in allowed_services:
                    continue
                channels.append(
                    BufferChannel(
                        id=str(entry["id"]),
                        name=str(entry.get("name") or ""),
                        display_name=str(entry.get("displayName") or entry.get("name") or ""),
                        service=canonical_service,
                        organization_id=org.id,
                        organization_name=org.name,
                        avatar=str(entry["avatar"]) if entry.get("avatar") else None,
                        is_queue_paused=bool(entry.get("isQueuePaused", False)),
                    )
                )
        return channels

    async def get_post(self, post_id: str) -> dict[str, Any] | None:
        """Read one post back from Buffer: what happened to it after it was accepted. Never writes.

        ``None`` means Buffer answered that it has no such post, for example because someone deleted it there.
        The post is always the requested one, but its ``status`` can be missing.
        """
        try:
            data, _, _ = await self._post_graphql(GET_POST_QUERY, {"input": {"id": post_id}})
        except BufferGraphQLError as exc:
            extensions = [err.get("extensions") for err in exc.errors if isinstance(err, dict)]
            if any(isinstance(ext, dict) and ext.get("code") == "NOT_FOUND" for ext in extensions):
                return None
            raise
        post = data.get("post")
        if not isinstance(post, dict) or str(post.get("id") or "") != post_id:
            raise BufferAPIError("Buffer post response did not match the requested post")
        return post

    async def create_post(
        self,
        request: BufferPostRequest,
        *,
        dry_run: bool = False,
        organization_id: str | None = None,
    ) -> BufferPostResult:
        graphql_input = request.to_graphql_input()
        if dry_run or request.dry_run:
            return BufferPostResult(
                provider="buffer",
                channel_id=request.channel_id,
                service=request.service,
                mode=request.mode,
                scheduling_type=request.scheduling_type,
                save_to_draft=request.save_to_draft,
                dry_run=True,
                status="dry_run",
                due_at=request.due_at,
                api_key_configured=self.is_configured,
                graphql_input=graphql_input,
            )

        pinned_org_id = (organization_id or self._default_org_id or "").strip() or None
        if pinned_org_id is None:
            orgs = await self.list_organizations()
            if len(orgs) == 0:
                raise BufferMutationError("No Buffer organizations accessible on this account", error_type="OrganizationNotFound")
            if len(orgs) > 1:
                raise BufferMutationError(
                    "Multiple Buffer organizations are accessible; explicit organization_id binding is required before publishing",
                    error_type="OrganizationBindingRequired",
                )
            pinned_org_id = orgs[0].id

        channels = await self.list_channels(organization_id=pinned_org_id)
        matched_channel = next((ch for ch in channels if ch.id == request.channel_id), None)
        if matched_channel is None:
            raise BufferMutationError(
                f"Buffer channel {request.channel_id!r} was not found in bound Buffer organization {pinned_org_id!r}",
                error_type="ChannelNotFound",
            )
        if matched_channel.service != request.service:
            raise BufferMutationError(
                f"Buffer channel {request.channel_id!r} belongs to service {matched_channel.service!r}, "
                f"not approved service {request.service!r}",
                error_type="ChannelServiceMismatch",
            )

        data, http_status, elapsed_ms = await self._post_graphql(
            CREATE_POST_MUTATION,
            {"input": graphql_input},
            is_mutation=True,
        )
        result = data.get("createPost")
        if not isinstance(result, dict):
            raise BufferOutcomeUnknownError(
                "Buffer createPost response missing createPost payload after mutation; check Buffer before retrying"
            )

        typename = str(result.get("__typename") or "")
        post = result.get("post")
        if typename == "PostActionSuccess" or (not typename and isinstance(post, dict) and post.get("id")):
            if not isinstance(post, dict) or not post.get("id"):
                raise BufferOutcomeUnknownError(
                    "Buffer PostActionSuccess response missing post.id after mutation; check Buffer before retrying"
                )
            post_status = str(post.get("status") or "").strip().lower() or "unknown"
            return BufferPostResult(
                provider="buffer",
                channel_id=request.channel_id,
                service=request.service,
                mode=request.mode,
                scheduling_type=request.scheduling_type,
                save_to_draft=request.save_to_draft,
                dry_run=False,
                status=receipt_state_for(post_status),
                post_id=str(post["id"]),
                post_status=post_status,
                due_at=str(post["dueAt"]) if post.get("dueAt") else None,
                external_link=str(post["externalLink"]) if post.get("externalLink") else None,
                http_status=http_status,
                elapsed_ms=elapsed_ms,
                api_key_configured=True,
            )

        if typename.endswith("Error") and post is None:
            message = scrub_secret(str(result.get("message") or "Buffer rejected createPost request"), self._key)
            raise BufferMutationError(message, error_type=typename)

        raise BufferOutcomeUnknownError(
            scrub_secret(
                f"Buffer returned ambiguous createPost response (__typename={typename or 'missing'}); check Buffer before retrying",
                self._key,
            )
        )
