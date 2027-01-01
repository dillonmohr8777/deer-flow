"""Harness-layer payload validators and approval-type registrations for marketing actions.

Kept inside ``deerflow.integrations`` (the harness layer) so ``propose_action``
can register and enforce validators without importing from ``app.gateway``.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from deerflow.approvals import InvalidPayloadError, register_action_type

SITE_PREVIEW_ACTION_TYPE = "site_preview_deploy"
WORDPRESS_DRAFT_ACTION_TYPE = "wordpress_draft"
META_AD_CHANGE_ACTION_TYPE = "meta_ad_change"
PREVIEW_BRANCH_DEFAULT = "momo-preview"
PREVIEW_BRANCH_PREFIX = "momo-preview-"

ALLOWED_META_ADS_OPERATIONS = frozenset(
    {
        "draft_campaign",
        "draft_ad_set",
        "draft_creative",
        "update_audience",
        "retargeting_rule",
        "adjust_budget",
        "pause_campaign",
    }
)

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")

MAX_SITE_HTML_BYTES = 512 * 1024
MAX_WP_CONTENT_BYTES = 256 * 1024


def is_allowed_preview_branch(branch: str) -> bool:
    norm = (branch or "").strip().lower()
    if not _SLUG_RE.fullmatch(norm):
        return False
    return norm == PREVIEW_BRANCH_DEFAULT or norm.startswith(PREVIEW_BRANCH_PREFIX)


def validate_https_url(
    raw: str,
    label: str,
    *,
    allow_loopback: bool = False,
    allow_query_or_fragment: bool = False,
) -> str:
    cleaned = (raw or "").strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"https", "http"} or not parsed.netloc:
        raise InvalidPayloadError(f"{label} must be a valid HTTP(S) URL")
    if parsed.scheme == "http":
        host = (parsed.hostname or "").lower()
        if not (allow_loopback and host in {"127.0.0.1", "localhost", "::1"}):
            raise InvalidPayloadError(f"{label} must use https")
    if parsed.username or parsed.password:
        raise InvalidPayloadError(f"{label} must not contain embedded credentials")
    if not allow_query_or_fragment and (parsed.params or parsed.query or parsed.fragment):
        raise InvalidPayloadError(f"{label} must not contain query parameters or fragments")
    return cleaned.rstrip("/")


def validate_site_preview_payload(target: str, payload: dict[str, Any]) -> None:
    slug = (target or "").strip().lower()
    if not _SLUG_RE.fullmatch(slug):
        raise InvalidPayloadError("site_preview_deploy target must be a lowercase Cloudflare Pages project slug (a-z, 0-9, hyphens)")
    if not isinstance(payload, dict):
        raise InvalidPayloadError("site_preview_deploy payload must be a JSON object")
    html = payload.get("html")
    if not isinstance(html, str) or len(html.strip()) < 16:
        raise InvalidPayloadError("site_preview_deploy requires non-empty payload.html (at least 16 chars)")
    if len(html.encode("utf-8")) > MAX_SITE_HTML_BYTES:
        raise InvalidPayloadError(f"site_preview_deploy payload.html exceeds {MAX_SITE_HTML_BYTES} bytes")
    page_path = payload.get("page_path")
    if page_path is not None:
        if not isinstance(page_path, str):
            raise InvalidPayloadError("site_preview_deploy payload.page_path must be a string")
        cleaned_path = page_path.strip().strip("/")
        if cleaned_path and cleaned_path != "index.html":
            raise InvalidPayloadError(
                "site_preview_deploy deploys a standalone single-page root preview (/index.html); "
                "use a distinct preview branch (momo-preview-<slug>) instead of page_path so sibling previews are not replaced"
            )
    branch = payload.get("branch")
    if branch is not None:
        if not isinstance(branch, str) or not is_allowed_preview_branch(branch):
            raise InvalidPayloadError(
                "site_preview_deploy can only deploy preview branches named 'momo-preview' or 'momo-preview-<slug>', never production branches"
            )


def validate_wordpress_draft_payload(target: str, payload: dict[str, Any]) -> None:
    validate_https_url(target, "wordpress_draft target site URL")
    if not isinstance(payload, dict):
        raise InvalidPayloadError("wordpress_draft payload must be a JSON object")
    title = payload.get("title")
    content = payload.get("content")
    if not isinstance(title, str) or not title.strip() or len(title.strip()) > 200:
        raise InvalidPayloadError("wordpress_draft requires non-empty payload.title (1-200 chars)")
    if not isinstance(content, str) or not content.strip():
        raise InvalidPayloadError("wordpress_draft requires non-empty payload.content")
    if len(content.encode("utf-8")) > MAX_WP_CONTENT_BYTES:
        raise InvalidPayloadError(f"wordpress_draft payload.content exceeds {MAX_WP_CONTENT_BYTES} bytes")
    status = str(payload.get("status") or "draft").strip().lower()
    if status not in {"draft", "pending"}:
        raise InvalidPayloadError("wordpress_draft payload.status must be 'draft' or 'pending' (never auto-publish)")
    slug = payload.get("slug")
    if slug is not None and (not isinstance(slug, str) or not _SLUG_RE.fullmatch(slug.strip().lower())):
        raise InvalidPayloadError("wordpress_draft payload.slug must be a lowercase URL slug")


def validate_meta_ad_change_payload(target: str, payload: dict[str, Any]) -> None:
    """Approvals validator registered for ``meta_ad_change``."""
    acct = (target or "").strip()
    if not acct:
        raise InvalidPayloadError("meta_ad_change requires a target Meta Ad Account ID (e.g. act_123456789)")
    if not isinstance(payload, dict):
        raise InvalidPayloadError("meta_ad_change payload must be a JSON object")
    operation = str(payload.get("operation") or "draft_campaign").strip().lower()
    if operation not in ALLOWED_META_ADS_OPERATIONS:
        raise InvalidPayloadError(f"Unsupported Meta Ads operation {operation!r}; allowed: {sorted(ALLOWED_META_ADS_OPERATIONS)}")
    status_req = str(payload.get("status") or "PAUSED").strip().upper()
    if status_req != "PAUSED":
        raise InvalidPayloadError("Meta Ads drafts must remain PAUSED until explicitly activated in Meta Ads Manager")
    budget = payload.get("daily_budget_usd")
    if budget is not None and (isinstance(budget, bool) or not isinstance(budget, (int, float)) or budget <= 0):
        raise InvalidPayloadError("meta_ad_change daily_budget_usd must be a positive number")


register_action_type(SITE_PREVIEW_ACTION_TYPE, validate_site_preview_payload)
register_action_type(WORDPRESS_DRAFT_ACTION_TYPE, validate_wordpress_draft_payload)
register_action_type(META_AD_CHANGE_ACTION_TYPE, validate_meta_ad_change_payload)
