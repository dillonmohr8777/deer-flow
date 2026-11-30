"""Approvals-gated outbound adapters for Email (Resend), Cloudflare Pages previews,
WordPress drafts, and Google Ads paused-campaign drafts.

All adapters enforce strict fail-closed safety invariants:
- Nothing executes before human approval via ``execute_approved``.
- Operator-locked dry-run mode defaults to ``true`` when live credentials exist.
- Workspace scoping is enforced via explicit operator env JSON maps.
- Secret values are scrubbed from all receipts and error messages.
- Unconfigured ``email`` and ``ad_change`` fall back cleanly to ``ready_to_send``
  so existing approvals workflows keep working without disruption.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import httpx

from deerflow.approvals import AdapterOutcome, InvalidPayloadError, register_action_type

SITE_PREVIEW_ACTION_TYPE = "site_preview_deploy"
WORDPRESS_DRAFT_ACTION_TYPE = "wordpress_draft"

# Email (Resend) env keys
EMAIL_RESEND_API_KEY_ENV = "EMAIL_RESEND_API_KEY"
RESEND_API_KEY_ENV = "RESEND_API_KEY"
EMAIL_FROM_ADDRESS_ENV = "EMAIL_FROM_ADDRESS"
EMAIL_DRY_RUN_ENV = "EMAIL_DRY_RUN"
EMAIL_ALLOWED_RECIPIENT_DOMAINS_ENV = "EMAIL_ALLOWED_RECIPIENT_DOMAINS"
EMAIL_API_URL_ENV = "EMAIL_RESEND_API_URL"
DEFAULT_RESEND_URL = "https://api.resend.com/emails"

# Cloudflare Pages preview env keys
CF_ACCOUNT_ID_ENV = "CF_ACCOUNT_ID"
CF_API_TOKEN_ENV = "CF_API_TOKEN"
CF_PAGES_WORKSPACE_PROJECTS_ENV = "CF_PAGES_WORKSPACE_PROJECTS"
CF_PAGES_DRY_RUN_ENV = "CF_PAGES_DRY_RUN"
CF_PAGES_API_BASE_ENV = "CF_PAGES_API_BASE"
DEFAULT_CF_API_BASE = "https://api.cloudflare.com/client/v4"

# WordPress draft env keys
WP_WORKSPACE_SITES_ENV = "WP_WORKSPACE_SITES"
WP_DRY_RUN_ENV = "WP_DRY_RUN"

# Google Ads paused draft env keys
GOOGLE_ADS_DRY_RUN_ENV = "GOOGLE_ADS_DRY_RUN"
GOOGLE_ADS_WORKSPACE_CUSTOMERS_ENV = "GOOGLE_ADS_WORKSPACE_CUSTOMERS"
GOOGLE_ADS_MAX_DAILY_BUDGET_ENV = "GOOGLE_ADS_MAX_DAILY_BUDGET_USD"

_EMAIL_ADDR_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_PAGE_PATH_RE = re.compile(r"^[a-z0-9][a-z0-9/_-]{0,120}$")
_ADS_CUSTOMER_RE = re.compile(r"^\d{3}-?\d{3}-?\d{4}$")
_BEARER_SCRUB_RE = re.compile(r"(Bearer\s+[\w.~+/=-]{6,}|Basic\s+[\w+/=]{6,}|re_[\w]{8,})", re.IGNORECASE)

MAX_SITE_HTML_BYTES = 512 * 1024
MAX_WP_CONTENT_BYTES = 256 * 1024
DEFAULT_MAX_ADS_DAILY_BUDGET_USD = 250.0


def _scrub(text: str, secrets: tuple[str, ...] = ()) -> str:
    cleaned = text or ""
    for sec in secrets:
        if sec and sec.strip():
            cleaned = cleaned.replace(sec.strip(), "[REDACTED]")
    return _BEARER_SCRUB_RE.sub("[REDACTED]", cleaned)


def _env_dry_run(env: Mapping[str, str], key: str, *, default: bool = True) -> bool:
    raw = (env.get(key) or "").strip().lower()
    if not raw:
        return default
    if raw in {"0", "false", "no", "off"}:
        return False
    return True


def _validate_https_url(raw: str, label: str, *, allow_loopback: bool = False) -> str:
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
    return cleaned.rstrip("/")


def _parse_json_map(env: Mapping[str, str], key: str) -> dict[str, Any]:
    raw = (env.get(key) or "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise InvalidPayloadError(f"{key} must be valid JSON") from exc
    if not isinstance(parsed, dict):
        raise InvalidPayloadError(f"{key} must be a JSON object")
    return parsed


# --- Payload Validators ---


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
        if cleaned_path and (not _PAGE_PATH_RE.fullmatch(cleaned_path) or ".." in cleaned_path):
            raise InvalidPayloadError("site_preview_deploy payload.page_path must be a safe lowercase path segment")
    branch = payload.get("branch")
    if branch is not None and (not isinstance(branch, str) or not _SLUG_RE.fullmatch(branch.strip().lower())):
        raise InvalidPayloadError("site_preview_deploy payload.branch must be a safe lowercase slug (e.g. 'preview')")
    if isinstance(branch, str) and branch.strip().lower() in {"main", "master", "production", "prod"}:
        raise InvalidPayloadError("site_preview_deploy can only deploy preview branches, never production/main")


def validate_wordpress_draft_payload(target: str, payload: dict[str, Any]) -> None:
    _validate_https_url(target, "wordpress_draft target site URL")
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


register_action_type(SITE_PREVIEW_ACTION_TYPE, validate_site_preview_payload)
register_action_type(WORDPRESS_DRAFT_ACTION_TYPE, validate_wordpress_draft_payload)


# --- 1. Email Publish Adapter (Resend HTTPS API with safe fallback) ---


class EmailPublishAdapter:
    """Send approved emails via Resend API when configured; safely falls back to ready_to_send otherwise."""

    def __init__(
        self,
        *,
        env_getter: Callable[[], Mapping[str, str]] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._env_getter = env_getter
        self._transport = transport

    def _env(self) -> Mapping[str, str]:
        return os.environ if self._env_getter is None else self._env_getter()

    async def execute(self, action: dict[str, Any]) -> AdapterOutcome:
        env = self._env()
        api_cred = (env.get(EMAIL_RESEND_API_KEY_ENV) or env.get(RESEND_API_KEY_ENV) or "").strip()
        from_addr = (env.get(EMAIL_FROM_ADDRESS_ENV) or "").strip()
        if not api_cred or not from_addr:
            return AdapterOutcome(
                "approved",
                {
                    "state": "ready_to_send",
                    "note": "Approved. Email sending is not configured yet (set EMAIL_RESEND_API_KEY and EMAIL_FROM_ADDRESS); send this manually.",
                },
            )

        action_id = str(action.get("id") or "")
        target = str(action.get("target") or "").strip()
        payload = action.get("payload") if isinstance(action.get("payload"), dict) else {}
        subject = str(payload.get("subject") or "").strip()
        body = str(payload.get("body") or "").strip()

        if "\r" in target or "\n" in target or not _EMAIL_ADDR_RE.fullmatch(target):
            return AdapterOutcome("failed", {"provider": "resend", "state": "invalid_recipient", "action_id": action_id}, error="Invalid recipient email address")
        if "\r" in subject or "\n" in subject or not subject or not body:
            return AdapterOutcome("failed", {"provider": "resend", "state": "invalid_payload", "action_id": action_id}, error="Email requires single-line subject and non-empty body")

        allowed_domains_raw = (env.get(EMAIL_ALLOWED_RECIPIENT_DOMAINS_ENV) or "").strip()
        if allowed_domains_raw:
            allowed_domains = {d.strip().lower() for d in allowed_domains_raw.split(",") if d.strip()}
            recipient_domain = target.rsplit("@", 1)[-1].lower()
            if recipient_domain not in allowed_domains:
                return AdapterOutcome(
                    "failed",
                    {"provider": "resend", "state": "recipient_domain_blocked", "action_id": action_id},
                    error=f"Recipient domain {recipient_domain!r} is not in EMAIL_ALLOWED_RECIPIENT_DOMAINS",
                )

        dry_run = _env_dry_run(env, EMAIL_DRY_RUN_ENV, default=True) or bool(payload.get("dry_run"))
        base_receipt = {
            "provider": "resend",
            "action_id": action_id,
            "to": target,
            "from": from_addr,
            "subject": subject[:200],
            "dry_run": dry_run,
            "timestamp_utc": datetime.now(UTC).isoformat(),
        }
        if dry_run:
            return AdapterOutcome("approved", {**base_receipt, "state": "dry_run", "note": "Validated in dry-run mode (EMAIL_DRY_RUN=true). No live email sent."})

        try:
            endpoint = _validate_https_url(env.get(EMAIL_API_URL_ENV) or DEFAULT_RESEND_URL, EMAIL_API_URL_ENV, allow_loopback=True)
        except InvalidPayloadError as exc:
            return AdapterOutcome("failed", {**base_receipt, "state": "config_error"}, error=str(exc))

        req_body: dict[str, Any] = {
            "from": from_addr,
            "to": [target],
            "subject": subject,
            "text": body,
        }
        html_body = payload.get("html")
        if isinstance(html_body, str) and html_body.strip():
            req_body["html"] = html_body
        reply_to = payload.get("reply_to")
        if isinstance(reply_to, str) and _EMAIL_ADDR_RE.fullmatch(reply_to.strip()):
            req_body["reply_to"] = reply_to.strip()

        kw: dict[str, Any] = {"timeout": 20.0, "follow_redirects": False}
        if self._transport is not None:
            kw["transport"] = self._transport
        try:
            async with httpx.AsyncClient(**kw) as client:
                resp = await client.post(
                    endpoint,
                    headers={"Authorization": f"Bearer {api_cred}", "Content-Type": "application/json", "User-Agent": "MomoBot/1.0"},
                    json=req_body,
                )
        except (httpx.TimeoutException, httpx.HTTPError) as exc:
            return AdapterOutcome(
                "approved",
                {**base_receipt, "state": "outcome_unknown"},
                error=_scrub(f"outcome_unknown: email transport error ({type(exc).__name__}); verify Resend before retrying", (api_cred,)),
            )

        if resp.status_code >= 500:
            return AdapterOutcome(
                "approved",
                {**base_receipt, "state": "outcome_unknown", "http_status": resp.status_code},
                error=f"outcome_unknown: Resend returned HTTP {resp.status_code}; verify delivery before retrying",
            )
        if resp.status_code not in {200, 201, 202}:
            return AdapterOutcome(
                "failed",
                {**base_receipt, "state": "api_error", "http_status": resp.status_code},
                error=_scrub(f"Resend rejected email (HTTP {resp.status_code})", (api_cred,)),
            )
        try:
            data = resp.json()
            msg_id = str(data.get("id") or "").strip()
        except Exception:
            msg_id = ""
        if not msg_id:
            return AdapterOutcome("approved", {**base_receipt, "state": "outcome_unknown"}, error="Resend response missing message id; verify delivery before retrying")
        return AdapterOutcome("executed", {**base_receipt, "state": "sent", "message_id": msg_id, "http_status": resp.status_code})


# --- 2. Cloudflare Pages Preview Adapter ---


class SitePreviewDeployAdapter:
    """Deploy approved HTML previews to a workspace-bound Cloudflare Pages preview branch."""

    action_type = SITE_PREVIEW_ACTION_TYPE

    def __init__(
        self,
        *,
        env_getter: Callable[[], Mapping[str, str]] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._env_getter = env_getter
        self._transport = transport

    def _env(self) -> Mapping[str, str]:
        return os.environ if self._env_getter is None else self._env_getter()

    async def execute(self, action: dict[str, Any]) -> AdapterOutcome:
        env = self._env()
        action_id = str(action.get("id") or "")
        target = str(action.get("target") or "").strip().lower()
        payload = action.get("payload") if isinstance(action.get("payload"), dict) else {}
        try:
            validate_site_preview_payload(target, payload)
        except InvalidPayloadError as exc:
            return AdapterOutcome("failed", {"provider": "cloudflare_pages", "state": "invalid_payload", "action_id": action_id}, error=str(exc))

        ws_id = str(action.get("organization_id") or action.get("workspace_id") or "").strip()
        try:
            ws_projects = _parse_json_map(env, CF_PAGES_WORKSPACE_PROJECTS_ENV)
        except InvalidPayloadError as exc:
            return AdapterOutcome("failed", {"provider": "cloudflare_pages", "state": "config_error", "action_id": action_id}, error=str(exc))

        allowed_projects = ws_projects.get(ws_id) if ws_id else None
        if isinstance(allowed_projects, str):
            allowed_list = [allowed_projects.strip().lower()]
        elif isinstance(allowed_projects, list):
            allowed_list = [str(p).strip().lower() for p in allowed_projects if isinstance(p, str)]
        else:
            allowed_list = []

        branch = str(payload.get("branch") or "preview").strip().lower()
        page_path = str(payload.get("page_path") or "").strip().strip("/")
        html_bytes = str(payload["html"]).encode("utf-8")
        content_sha = hashlib.sha256(html_bytes).hexdigest()[:16]
        dry_run = _env_dry_run(env, CF_PAGES_DRY_RUN_ENV, default=True) or bool(payload.get("dry_run"))
        base_receipt = {
            "provider": "cloudflare_pages",
            "action_id": action_id,
            "project": target,
            "branch": branch,
            "page_path": page_path or "index.html",
            "html_bytes": len(html_bytes),
            "content_sha": content_sha,
            "dry_run": dry_run,
            "timestamp_utc": datetime.now(UTC).isoformat(),
        }

        if not ws_id or target not in allowed_list:
            if dry_run and not ws_projects:
                return AdapterOutcome("approved", {**base_receipt, "state": "dry_run", "note": "Validated HTML preview in dry-run mode. Bind CF_PAGES_WORKSPACE_PROJECTS to publish live previews."})
            return AdapterOutcome(
                "failed",
                {**base_receipt, "state": "workspace_project_not_allowed"},
                error=f"Cloudflare Pages project {target!r} is not bound to workspace {ws_id or '<unset>'!r}",
            )

        account_id = (env.get(CF_ACCOUNT_ID_ENV) or "").strip()
        cf_cred = (env.get(CF_API_TOKEN_ENV) or "").strip()
        if dry_run:
            return AdapterOutcome("approved", {**base_receipt, "state": "dry_run", "note": "Validated Cloudflare Pages preview in dry-run mode (CF_PAGES_DRY_RUN=true)."})
        if not account_id or not cf_cred:
            return AdapterOutcome("failed", {**base_receipt, "state": "not_configured"}, error="Set CF_ACCOUNT_ID and CF_API_TOKEN to deploy Cloudflare Pages previews")

        try:
            api_base = _validate_https_url(env.get(CF_PAGES_API_BASE_ENV) or DEFAULT_CF_API_BASE, CF_PAGES_API_BASE_ENV, allow_loopback=True)
        except InvalidPayloadError as exc:
            return AdapterOutcome("failed", {**base_receipt, "state": "config_error"}, error=str(exc))

        manifest_path = f"/{page_path}/index.html" if page_path else "/index.html"
        file_hash = hashlib.md5(html_bytes).hexdigest()  # noqa: S324 - Cloudflare Pages manifest requires MD5/SHA key
        manifest = json.dumps({manifest_path: file_hash})
        url = f"{api_base}/accounts/{account_id}/pages/projects/{target}/deployments"
        kw: dict[str, Any] = {"timeout": 30.0, "follow_redirects": False}
        if self._transport is not None:
            kw["transport"] = self._transport
        try:
            async with httpx.AsyncClient(**kw) as client:
                resp = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {cf_cred}"},
                    data={"branch": branch, "manifest": manifest},
                    files={file_hash: ("index.html", html_bytes, "text/html; charset=utf-8")},
                )
        except (httpx.TimeoutException, httpx.HTTPError) as exc:
            return AdapterOutcome(
                "approved",
                {**base_receipt, "state": "outcome_unknown"},
                error=_scrub(f"outcome_unknown: Cloudflare Pages deploy transport error ({type(exc).__name__})", (cf_cred,)),
            )

        if resp.status_code >= 500:
            return AdapterOutcome("approved", {**base_receipt, "state": "outcome_unknown", "http_status": resp.status_code}, error=f"Cloudflare Pages returned HTTP {resp.status_code}")
        if resp.status_code not in {200, 201}:
            return AdapterOutcome("failed", {**base_receipt, "state": "api_error", "http_status": resp.status_code}, error=_scrub(f"Cloudflare Pages rejected deployment (HTTP {resp.status_code})", (cf_cred,)))

        try:
            body = resp.json()
            result_obj = body.get("result") if isinstance(body, dict) else {}
            deploy_url = str((result_obj or {}).get("url") or "").strip()
            deploy_id = str((result_obj or {}).get("id") or "").strip()
        except Exception:
            deploy_url, deploy_id = "", ""
        preview_url = f"{deploy_url.rstrip('/')}/{page_path}/" if deploy_url and page_path else deploy_url
        return AdapterOutcome("executed", {**base_receipt, "state": "published", "deployment_id": deploy_id, "preview_url": preview_url, "http_status": resp.status_code})


# --- 3. WordPress Draft Adapter ---


class WordPressDraftAdapter:
    """Create draft/pending WordPress posts on workspace-bound sites (never auto-publishes live)."""

    action_type = WORDPRESS_DRAFT_ACTION_TYPE

    def __init__(
        self,
        *,
        env_getter: Callable[[], Mapping[str, str]] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._env_getter = env_getter
        self._transport = transport

    def _env(self) -> Mapping[str, str]:
        return os.environ if self._env_getter is None else self._env_getter()

    async def execute(self, action: dict[str, Any]) -> AdapterOutcome:
        env = self._env()
        action_id = str(action.get("id") or "")
        raw_target = str(action.get("target") or "").strip()
        payload = action.get("payload") if isinstance(action.get("payload"), dict) else {}
        try:
            validate_wordpress_draft_payload(raw_target, payload)
            site_url = _validate_https_url(raw_target, "wordpress_draft target")
        except InvalidPayloadError as exc:
            return AdapterOutcome("failed", {"provider": "wordpress", "state": "invalid_payload", "action_id": action_id}, error=str(exc))

        ws_id = str(action.get("organization_id") or action.get("workspace_id") or "").strip()
        try:
            ws_sites = _parse_json_map(env, WP_WORKSPACE_SITES_ENV)
        except InvalidPayloadError as exc:
            return AdapterOutcome("failed", {"provider": "wordpress", "state": "config_error", "action_id": action_id}, error=str(exc))

        site_cfg = ws_sites.get(ws_id) if ws_id else None
        allowed_url = ""
        wp_user = ""
        wp_app_pass = ""
        if isinstance(site_cfg, dict):
            allowed_url = str(site_cfg.get("site_url") or "").strip().rstrip("/")
            wp_user = str(site_cfg.get("username") or "").strip()
            wp_app_pass = str(site_cfg.get("app_password") or "").strip()

        status = str(payload.get("status") or "draft").strip().lower()
        dry_run = _env_dry_run(env, WP_DRY_RUN_ENV, default=True) or bool(payload.get("dry_run"))
        base_receipt = {
            "provider": "wordpress",
            "action_id": action_id,
            "site_url": site_url,
            "title": str(payload["title"]).strip()[:200],
            "post_status": status,
            "dry_run": dry_run,
            "timestamp_utc": datetime.now(UTC).isoformat(),
        }

        if not ws_id or not allowed_url or allowed_url.lower() != site_url.lower():
            if dry_run and not ws_sites:
                return AdapterOutcome("approved", {**base_receipt, "state": "dry_run", "note": "Validated WordPress draft in dry-run mode. Bind WP_WORKSPACE_SITES to push drafts."})
            return AdapterOutcome(
                "failed",
                {**base_receipt, "state": "workspace_site_not_allowed"},
                error=f"WordPress site {site_url!r} is not bound to workspace {ws_id or '<unset>'!r}",
            )

        if dry_run:
            return AdapterOutcome("approved", {**base_receipt, "state": "dry_run", "note": "Validated WordPress draft in dry-run mode (WP_DRY_RUN=true)."})
        if not wp_user or not wp_app_pass:
            return AdapterOutcome("failed", {**base_receipt, "state": "not_configured"}, error="WordPress workspace binding is missing username/app_password")

        basic_val = base64.b64encode(f"{wp_user}:{wp_app_pass}".encode()).decode("ascii")
        wp_body: dict[str, Any] = {
            "title": str(payload["title"]).strip(),
            "content": str(payload["content"]),
            "status": status,
        }
        if isinstance(payload.get("excerpt"), str) and payload["excerpt"].strip():
            wp_body["excerpt"] = payload["excerpt"].strip()
        if isinstance(payload.get("slug"), str) and payload["slug"].strip():
            wp_body["slug"] = payload["slug"].strip().lower()

        kw: dict[str, Any] = {"timeout": 25.0, "follow_redirects": False}
        if self._transport is not None:
            kw["transport"] = self._transport
        try:
            async with httpx.AsyncClient(**kw) as client:
                resp = await client.post(
                    f"{site_url}/wp-json/wp/v2/posts",
                    headers={"Authorization": f"Basic {basic_val}", "Content-Type": "application/json", "User-Agent": "MomoBot/1.0"},
                    json=wp_body,
                )
        except (httpx.TimeoutException, httpx.HTTPError) as exc:
            return AdapterOutcome("approved", {**base_receipt, "state": "outcome_unknown"}, error=_scrub(f"outcome_unknown: WordPress transport error ({type(exc).__name__})", (wp_app_pass, basic_val)))

        if resp.status_code >= 500:
            return AdapterOutcome("approved", {**base_receipt, "state": "outcome_unknown", "http_status": resp.status_code}, error=f"WordPress returned HTTP {resp.status_code}")
        if resp.status_code not in {200, 201}:
            return AdapterOutcome("failed", {**base_receipt, "state": "api_error", "http_status": resp.status_code}, error=_scrub(f"WordPress rejected draft (HTTP {resp.status_code})", (wp_app_pass, basic_val)))

        try:
            data = resp.json()
            post_id = data.get("id")
            post_link = str(data.get("link") or "").strip()
        except Exception:
            post_id, post_link = None, ""
        return AdapterOutcome("executed", {**base_receipt, "state": "draft_created", "post_id": post_id, "post_url": post_link, "http_status": resp.status_code})


# --- 4. Google Ads Paused Draft Adapter ---


class GoogleAdsDraftAdapter:
    """Policy-validate approved ``ad_change`` proposals as PAUSED drafts.

    Never enables live spend automatically. When ``GOOGLE_ADS_WORKSPACE_CUSTOMERS``
    is unbound, falls back cleanly to ``ready_to_send`` for manual execution.
    """

    def __init__(self, *, env_getter: Callable[[], Mapping[str, str]] | None = None) -> None:
        self._env_getter = env_getter

    def _env(self) -> Mapping[str, str]:
        return os.environ if self._env_getter is None else self._env_getter()

    async def execute(self, action: dict[str, Any]) -> AdapterOutcome:
        env = self._env()
        action_id = str(action.get("id") or "")
        target = str(action.get("target") or "").strip()
        payload = action.get("payload") if isinstance(action.get("payload"), dict) else {}

        try:
            ws_customers = _parse_json_map(env, GOOGLE_ADS_WORKSPACE_CUSTOMERS_ENV)
        except InvalidPayloadError as exc:
            return AdapterOutcome("failed", {"provider": "google_ads", "state": "config_error", "action_id": action_id}, error=str(exc))

        # Preserve existing manual ready_to_send behavior when Google Ads draft bindings are not configured.
        if not ws_customers:
            return AdapterOutcome(
                "approved",
                {
                    "state": "ready_to_send",
                    "note": "Approved. Ad changes are never applied automatically; apply this manually.",
                },
            )

        if not _ADS_CUSTOMER_RE.fullmatch(target):
            return AdapterOutcome("failed", {"provider": "google_ads", "state": "invalid_target", "action_id": action_id}, error="Google Ads target must be a 10-digit customer ID (e.g. 123-456-7890)")

        norm_cid = target.replace("-", "")
        ws_id = str(action.get("organization_id") or action.get("workspace_id") or "").strip()
        raw_allowed = ws_customers.get(ws_id) if ws_id else None
        if isinstance(raw_allowed, str):
            allowed_cids = {raw_allowed.replace("-", "").strip()}
        elif isinstance(raw_allowed, list):
            allowed_cids = {str(x).replace("-", "").strip() for x in raw_allowed if isinstance(x, str)}
        else:
            allowed_cids = set()

        if not ws_id or norm_cid not in allowed_cids:
            return AdapterOutcome(
                "failed",
                {"provider": "google_ads", "state": "workspace_customer_not_allowed", "action_id": action_id, "customer_id": norm_cid},
                error=f"Google Ads customer {norm_cid!r} is not bound to workspace {ws_id or '<unset>'!r}",
            )

        # Enforce Google Ads policy & spend safety invariants (always PAUSED!)
        status_req = str(payload.get("status") or "PAUSED").strip().upper()
        if status_req != "PAUSED":
            return AdapterOutcome("failed", {"provider": "google_ads", "state": "policy_violation", "action_id": action_id}, error="Google Ads drafts must remain PAUSED; MomoBot never enables live ad spend automatically")

        try:
            max_budget = float(env.get(GOOGLE_ADS_MAX_DAILY_BUDGET_ENV) or DEFAULT_MAX_ADS_DAILY_BUDGET_USD)
        except ValueError:
            max_budget = DEFAULT_MAX_ADS_DAILY_BUDGET_USD
        budget = payload.get("daily_budget_usd")
        if budget is not None:
            if not isinstance(budget, (int, float)) or isinstance(budget, bool) or budget <= 0 or budget > max_budget:
                return AdapterOutcome("failed", {"provider": "google_ads", "state": "budget_cap_exceeded", "action_id": action_id}, error=f"daily_budget_usd must be between 1 and {max_budget:.2f}")

        headlines = payload.get("headlines") or []
        if isinstance(headlines, list):
            for h in headlines:
                if not isinstance(h, str) or len(h.strip()) > 30:
                    return AdapterOutcome("failed", {"provider": "google_ads", "state": "policy_violation", "action_id": action_id}, error="Google Ads RSA headlines must be strings of 30 characters or fewer")
        descriptions = payload.get("descriptions") or []
        if isinstance(descriptions, list):
            for d in descriptions:
                if not isinstance(d, str) or len(d.strip()) > 90:
                    return AdapterOutcome("failed", {"provider": "google_ads", "state": "policy_violation", "action_id": action_id}, error="Google Ads RSA descriptions must be strings of 90 characters or fewer")

        receipt = {
            "provider": "google_ads",
            "action_id": action_id,
            "customer_id": norm_cid,
            "status": "PAUSED",
            "operation": str(payload.get("operation") or "draft_campaign"),
            "campaign_name": str(payload.get("campaign_name") or "").strip()[:120],
            "daily_budget_usd": budget,
            "dry_run": True,
            "state": "dry_run",
            "note": "Validated against Google Ads policy & budget caps as a PAUSED draft (GOOGLE_ADS_DRY_RUN=true).",
            "timestamp_utc": datetime.now(UTC).isoformat(),
        }
        return AdapterOutcome("approved", receipt)
