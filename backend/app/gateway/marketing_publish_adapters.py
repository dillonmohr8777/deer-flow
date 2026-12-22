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

from deerflow.approvals import AdapterOutcome, InvalidPayloadError
from deerflow.approvals.workflow import register_action_type as _register_meta_action_type
from deerflow.integrations.marketing_validators import (
    PREVIEW_BRANCH_DEFAULT,
    SITE_PREVIEW_ACTION_TYPE,
    WORDPRESS_DRAFT_ACTION_TYPE,
    is_allowed_preview_branch,
    validate_site_preview_payload,
    validate_wordpress_draft_payload,
)
from deerflow.integrations.marketing_validators import (
    validate_https_url as _validate_https_url,
)

# Email (Resend) env keys
EMAIL_RESEND_API_KEY_ENV = "EMAIL_RESEND_API_KEY"
RESEND_API_KEY_ENV = "RESEND_API_KEY"
EMAIL_FROM_ADDRESS_ENV = "EMAIL_FROM_ADDRESS"
EMAIL_WORKSPACE_SENDERS_ENV = "EMAIL_WORKSPACE_SENDERS"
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

# Meta Ads env keys & action type
META_AD_CHANGE_ACTION_TYPE = "meta_ad_change"
META_ADS_DRY_RUN_ENV = "META_ADS_DRY_RUN"
META_ADS_WORKSPACE_ACCOUNTS_ENV = "META_ADS_WORKSPACE_ACCOUNTS"
META_ADS_MAX_DAILY_BUDGET_ENV = "META_ADS_MAX_DAILY_BUDGET_USD"

_EMAIL_ADDR_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
_ADS_CUSTOMER_RE = re.compile(r"^\d{3}-?\d{3}-?\d{4}$")
_META_ACCOUNT_RE = re.compile(r"^(?:act_)?\d{4,24}$")
_BEARER_SCRUB_RE = re.compile(r"(Bearer\s+[\w.~+/=-]{6,}|Basic\s+[\w+/=]{6,}|re_[\w]{8,})", re.IGNORECASE)

DEFAULT_MAX_ADS_DAILY_BUDGET_USD = 250.0
_ALLOWED_ADS_DRAFT_OPERATIONS = frozenset(
    {
        "draft_campaign",
        "draft_ad_group",
        "draft_rsa",
        "draft_keywords",
        "add_negative_keywords",
        "adjust_budget",
        "pause_campaign",
    }
)
_ALLOWED_META_ADS_OPERATIONS = frozenset(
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


def _normalize_site_url_for_compare(raw_url: str) -> str:
    """Normalize only scheme and hostname case while preserving case-sensitive URL paths."""
    parsed = urlparse((raw_url or "").strip())
    host = (parsed.hostname or "").lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = f":{parsed.port}" if parsed.port is not None else ""
    path = (parsed.path or "").rstrip("/")
    return f"{parsed.scheme.lower()}://{host}{port}{path}"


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
        action_id = str(action.get("id") or "")
        api_cred = (env.get(EMAIL_RESEND_API_KEY_ENV) or env.get(RESEND_API_KEY_ENV) or "").strip()
        global_from = (env.get(EMAIL_FROM_ADDRESS_ENV) or "").strip()
        try:
            ws_senders = _parse_json_map(env, EMAIL_WORKSPACE_SENDERS_ENV)
        except InvalidPayloadError as exc:
            return AdapterOutcome("failed", {"provider": "resend", "state": "config_error", "action_id": action_id}, error=str(exc))

        if not api_cred or (not ws_senders and not global_from):
            return AdapterOutcome(
                "approved",
                {
                    "state": "ready_to_send",
                    "note": "Approved. Email sending is not configured yet (set EMAIL_RESEND_API_KEY and EMAIL_WORKSPACE_SENDERS); send this manually.",
                },
            )

        decided_by = str(action.get("decided_by") or "").strip().lower()
        if decided_by.startswith("slack:"):
            return AdapterOutcome(
                "failed",
                {"provider": "resend", "state": "web_approval_required", "action_id": action_id},
                error="Live email dispatch requires approval in the MomoBot web Approvals inbox (Slack DM approval cannot send live emails).",
            )
        target = str(action.get("target") or "").strip()
        payload = action.get("payload") if isinstance(action.get("payload"), dict) else {}
        subject = str(payload.get("subject") or "").strip()
        body = str(payload.get("body") or "").strip()
        ws_id = str(action.get("organization_id") or action.get("workspace_id") or "").strip()

        if "\r" in target or "\n" in target or not _EMAIL_ADDR_RE.fullmatch(target):
            return AdapterOutcome("failed", {"provider": "resend", "state": "invalid_recipient", "action_id": action_id}, error="Invalid recipient email address")
        if "\r" in subject or "\n" in subject or not subject or not body:
            return AdapterOutcome("failed", {"provider": "resend", "state": "invalid_payload", "action_id": action_id}, error="Email requires single-line subject and non-empty body")

        # Resolve explicit workspace-to-sender binding (fail closed for unbound workspaces in live mode).
        raw_binding = ws_senders.get(ws_id) if ws_id else None
        bound_from = ""
        bound_domains: set[str] | None = None
        if isinstance(raw_binding, str):
            bound_from = raw_binding.strip()
        elif isinstance(raw_binding, dict):
            bound_from = str(raw_binding.get("from") or raw_binding.get("from_address") or "").strip()
            if "allowed_recipient_domains" in raw_binding and raw_binding["allowed_recipient_domains"] is not None:
                raw_doms = raw_binding["allowed_recipient_domains"]
                if not isinstance(raw_doms, list):
                    return AdapterOutcome(
                        "failed",
                        {"provider": "resend", "state": "config_error", "action_id": action_id},
                        error=f"EMAIL_WORKSPACE_SENDERS[{ws_id!r}].allowed_recipient_domains must be a list of domain strings",
                    )
                bound_domains = {str(d).strip().lower() for d in raw_doms if isinstance(d, str) and d.strip()}

        dry_run = _env_dry_run(env, EMAIL_DRY_RUN_ENV, default=True) or bool(payload.get("dry_run"))
        effective_from = bound_from or (global_from if dry_run and not ws_senders else "")
        base_receipt = {
            "provider": "resend",
            "action_id": action_id,
            "workspace_id": ws_id or None,
            "to": target,
            "from": effective_from,
            "subject": subject[:200],
            "dry_run": dry_run,
            "timestamp_utc": datetime.now(UTC).isoformat(),
        }

        if not ws_id or not bound_from:
            if dry_run and not ws_senders and global_from:
                return AdapterOutcome(
                    "approved",
                    {
                        **base_receipt,
                        "state": "dry_run",
                        "note": "Validated in dry-run mode (EMAIL_DRY_RUN=true). Bind EMAIL_WORKSPACE_SENDERS to send live email.",
                    },
                )
            return AdapterOutcome(
                "failed",
                {**base_receipt, "state": "workspace_sender_not_allowed"},
                error=f"Workspace {ws_id or '<unset>'!r} has no operator sender binding in EMAIL_WORKSPACE_SENDERS",
            )

        if "\r" in bound_from or "\n" in bound_from:
            return AdapterOutcome("failed", {**base_receipt, "state": "config_error"}, error="Bound workspace sender address contains invalid characters")

        recipient_domain = target.rsplit("@", 1)[-1].lower()
        if bound_domains is not None and recipient_domain not in bound_domains:
            return AdapterOutcome(
                "failed",
                {**base_receipt, "state": "recipient_domain_blocked"},
                error=f"Recipient domain {recipient_domain!r} is not allowed for workspace {ws_id!r}",
            )
        allowed_domains_raw = (env.get(EMAIL_ALLOWED_RECIPIENT_DOMAINS_ENV) or "").strip()
        if allowed_domains_raw:
            allowed_domains = {d.strip().lower() for d in allowed_domains_raw.split(",") if d.strip()}
            if recipient_domain not in allowed_domains:
                return AdapterOutcome(
                    "failed",
                    {**base_receipt, "state": "recipient_domain_blocked"},
                    error=f"Recipient domain {recipient_domain!r} is not in EMAIL_ALLOWED_RECIPIENT_DOMAINS",
                )

        if dry_run:
            return AdapterOutcome("approved", {**base_receipt, "state": "dry_run", "note": "Validated in dry-run mode (EMAIL_DRY_RUN=true). No live email sent."})

        try:
            endpoint = _validate_https_url(env.get(EMAIL_API_URL_ENV) or DEFAULT_RESEND_URL, EMAIL_API_URL_ENV, allow_loopback=True)
        except InvalidPayloadError as exc:
            return AdapterOutcome("failed", {**base_receipt, "state": "config_error"}, error=str(exc))

        # Always send only the exact operator-bound sender and human-reviewed fields (to, subject, text);
        # never forward unexposed payload.html or payload.reply_to fields from the approval payload.
        req_body: dict[str, Any] = {
            "from": bound_from,
            "to": [target],
            "subject": subject,
            "text": body,
        }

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
        allowed_cfgs: dict[str, dict[str, str]] = {}
        if isinstance(allowed_projects, str) and allowed_projects.strip():
            allowed_cfgs[allowed_projects.strip().lower()] = {}
        elif isinstance(allowed_projects, list):
            for entry in allowed_projects:
                if isinstance(entry, str) and entry.strip():
                    allowed_cfgs[entry.strip().lower()] = {}
                elif isinstance(entry, dict):
                    proj_slug = str(entry.get("project") or "").strip().lower()
                    if proj_slug:
                        allowed_cfgs[proj_slug] = {
                            "preview_branch": str(entry.get("preview_branch") or "").strip().lower(),
                            "production_branch": str(entry.get("production_branch") or "").strip().lower(),
                        }
        elif isinstance(allowed_projects, dict):
            proj_slug = str(allowed_projects.get("project") or "").strip().lower()
            if proj_slug:
                allowed_cfgs[proj_slug] = {
                    "preview_branch": str(allowed_projects.get("preview_branch") or "").strip().lower(),
                    "production_branch": str(allowed_projects.get("production_branch") or "").strip().lower(),
                }

        proj_cfg = allowed_cfgs.get(target, {})
        pinned_preview_branch = proj_cfg.get("preview_branch") or ""
        configured_prod_branch = proj_cfg.get("production_branch") or ""
        branch = str(payload.get("branch") or pinned_preview_branch or PREVIEW_BRANCH_DEFAULT).strip().lower()
        html_bytes = str(payload["html"]).encode("utf-8")
        content_sha = hashlib.sha256(html_bytes).hexdigest()[:16]
        dry_run = _env_dry_run(env, CF_PAGES_DRY_RUN_ENV, default=True) or bool(payload.get("dry_run"))
        base_receipt = {
            "provider": "cloudflare_pages",
            "action_id": action_id,
            "project": target,
            "branch": branch,
            "page_path": "index.html",
            "html_bytes": len(html_bytes),
            "content_sha": content_sha,
            "dry_run": dry_run,
            "timestamp_utc": datetime.now(UTC).isoformat(),
        }

        if not ws_id or target not in allowed_cfgs:
            if dry_run and not ws_projects:
                return AdapterOutcome("approved", {**base_receipt, "state": "dry_run", "note": "Validated HTML preview in dry-run mode. Bind CF_PAGES_WORKSPACE_PROJECTS to publish live previews."})
            return AdapterOutcome(
                "failed",
                {**base_receipt, "state": "workspace_project_not_allowed"},
                error=f"Cloudflare Pages project {target!r} is not bound to workspace {ws_id or '<unset>'!r}",
            )
        if pinned_preview_branch and not is_allowed_preview_branch(pinned_preview_branch):
            return AdapterOutcome(
                "failed",
                {**base_receipt, "state": "invalid_preview_branch"},
                error=(
                    f"Configured preview_branch {pinned_preview_branch!r} for project {target!r} is invalid; "
                    "must be 'momo-preview' or 'momo-preview-<slug>'"
                ),
            )
        if not is_allowed_preview_branch(branch):
            return AdapterOutcome(
                "failed",
                {**base_receipt, "state": "invalid_preview_branch"},
                error=(
                    f"Effective deployment branch {branch!r} is not an allowed preview branch "
                    "('momo-preview' or 'momo-preview-<slug>')"
                ),
            )
        if configured_prod_branch and branch == configured_prod_branch:
            return AdapterOutcome(
                "failed",
                {**base_receipt, "state": "production_branch_blocked"},
                error=f"Refusing to deploy to configured production branch {configured_prod_branch!r}",
            )
        if pinned_preview_branch and branch != pinned_preview_branch:
            return AdapterOutcome(
                "failed",
                {**base_receipt, "state": "preview_branch_mismatch"},
                error=f"Project {target!r} is pinned to operator preview branch {pinned_preview_branch!r}",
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

        manifest_path = "/index.html"
        file_hash = hashlib.md5(html_bytes).hexdigest()  # noqa: S324 - Cloudflare Pages manifest requires MD5/SHA key
        manifest = json.dumps({manifest_path: file_hash})
        project_url = f"{api_base}/accounts/{account_id}/pages/projects/{target}"
        deploy_endpoint = f"{project_url}/deployments"
        kw: dict[str, Any] = {"timeout": 30.0, "follow_redirects": False}
        if self._transport is not None:
            kw["transport"] = self._transport
        async with httpx.AsyncClient(**kw) as client:
            # Verify the Cloudflare project's live production_branch before deploying so an
            # incomplete operator binding can never target the actual production branch.
            try:
                proj_resp = await client.get(
                    project_url,
                    headers={"Authorization": f"Bearer {cf_cred}"},
                )
            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                return AdapterOutcome(
                    "failed",
                    {**base_receipt, "state": "production_branch_unverified"},
                    error=_scrub(f"Could not verify Cloudflare Pages production_branch ({type(exc).__name__})", (cf_cred,)),
                )
            if proj_resp.status_code != 200:
                return AdapterOutcome(
                    "failed",
                    {**base_receipt, "state": "production_branch_unverified", "http_status": proj_resp.status_code},
                    error=_scrub(
                        f"Could not verify Cloudflare Pages project production_branch before deploy (HTTP {proj_resp.status_code})",
                        (cf_cred,),
                    ),
                )
            try:
                proj_body = proj_resp.json()
                proj_result = proj_body.get("result") if isinstance(proj_body, dict) else None
                live_prod_branch = str((proj_result or {}).get("production_branch") or "").strip().lower()
            except Exception:
                live_prod_branch = ""
            if not live_prod_branch:
                return AdapterOutcome(
                    "failed",
                    {**base_receipt, "state": "production_branch_unverified"},
                    error=f"Cloudflare Pages project {target!r} did not report a production_branch; refusing live deploy.",
                )
            if branch == live_prod_branch:
                return AdapterOutcome(
                    "failed",
                    {**base_receipt, "state": "production_branch_blocked", "production_branch": live_prod_branch},
                    error=f"Refusing to deploy to live Cloudflare Pages production branch {live_prod_branch!r}",
                )
            try:
                resp = await client.post(
                    deploy_endpoint,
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
            cf_ok = isinstance(body, dict) and body.get("success") is True
            result_obj = body.get("result") if cf_ok and isinstance(body.get("result"), dict) else {}
            deploy_url = str((result_obj or {}).get("url") or "").strip()
            deploy_id = str((result_obj or {}).get("id") or "").strip()
        except Exception:
            cf_ok, deploy_url, deploy_id = False, "", ""
        if not cf_ok or not deploy_id or not deploy_url:
            return AdapterOutcome(
                "approved",
                {**base_receipt, "state": "outcome_unknown", "http_status": resp.status_code},
                error="Cloudflare Pages response did not confirm deployment success, ID, and preview URL; verify Cloudflare Pages before retrying",
            )
        return AdapterOutcome("executed", {**base_receipt, "state": "published", "deployment_id": deploy_id, "preview_url": deploy_url, "http_status": resp.status_code})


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

        if not ws_id or not allowed_url or _normalize_site_url_for_compare(allowed_url) != _normalize_site_url_for_compare(site_url):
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
            post_id = data.get("id") if isinstance(data, dict) else None
            post_link = str(data.get("link") or "").strip() if isinstance(data, dict) else ""
            returned_status = str(data.get("status") or "").strip().lower() if isinstance(data, dict) else ""
        except Exception:
            post_id, post_link, returned_status = None, "", ""
        valid_id = (isinstance(post_id, int) and not isinstance(post_id, bool) and post_id > 0) or (
            isinstance(post_id, str) and bool(post_id.strip())
        )
        if not valid_id or returned_status not in {"draft", "pending"}:
            return AdapterOutcome(
                "approved",
                {**base_receipt, "state": "outcome_unknown", "http_status": resp.status_code, "returned_status": returned_status or None},
                error="WordPress response did not confirm a draft or pending post status; verify WordPress before retrying",
            )
        return AdapterOutcome("executed", {**base_receipt, "state": "draft_created", "post_id": post_id, "post_url": post_link, "post_status": returned_status, "http_status": resp.status_code})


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

        # Preserve existing manual ready_to_send behavior when Google Ads draft bindings are not configured
        # OR when a legacy ad_change uses a descriptive campaign/account target instead of a 10-digit customer ID.
        if not ws_customers or not _ADS_CUSTOMER_RE.fullmatch(target):
            return AdapterOutcome(
                "approved",
                {
                    "state": "ready_to_send",
                    "note": "Approved. Ad changes are never applied automatically; apply this manually.",
                },
            )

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

        # Enforce Google Ads policy & spend safety invariants (always PAUSED draft operations!)
        operation = str(payload.get("operation") or "draft_campaign").strip().lower()
        if operation not in _ALLOWED_ADS_DRAFT_OPERATIONS:
            return AdapterOutcome(
                "failed",
                {"provider": "google_ads", "state": "policy_violation", "action_id": action_id},
                error=f"Unsupported Google Ads operation {operation!r}; only paused-draft operations ({sorted(_ALLOWED_ADS_DRAFT_OPERATIONS)}) are allowed",
            )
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
            from deerflow.approvals.autonomy import check_ad_spend_guard

            prev_budget = payload.get("previous_daily_budget_usd")
            cap_ok, cap_reason = check_ad_spend_guard(
                ws_id,
                daily_budget_usd=float(budget),
                previous_daily_budget_usd=float(prev_budget) if isinstance(prev_budget, (int, float)) and not isinstance(prev_budget, bool) else None,
            )
            if not cap_ok:
                return AdapterOutcome("failed", {"provider": "google_ads", "state": "workspace_spend_cap_exceeded", "action_id": action_id}, error=cap_reason)

        headlines = payload.get("headlines")
        if headlines is not None:
            if not isinstance(headlines, list):
                return AdapterOutcome("failed", {"provider": "google_ads", "state": "policy_violation", "action_id": action_id}, error="Google Ads RSA headlines must be a list of strings (30 chars max each)")
            for h in headlines:
                if not isinstance(h, str) or not h.strip() or len(h.strip()) > 30:
                    return AdapterOutcome("failed", {"provider": "google_ads", "state": "policy_violation", "action_id": action_id}, error="Google Ads RSA headlines must be non-empty strings of 30 characters or fewer")
        descriptions = payload.get("descriptions")
        if descriptions is not None:
            if not isinstance(descriptions, list):
                return AdapterOutcome("failed", {"provider": "google_ads", "state": "policy_violation", "action_id": action_id}, error="Google Ads RSA descriptions must be a list of strings (90 chars max each)")
            for d in descriptions:
                if not isinstance(d, str) or not d.strip() or len(d.strip()) > 90:
                    return AdapterOutcome("failed", {"provider": "google_ads", "state": "policy_violation", "action_id": action_id}, error="Google Ads RSA descriptions must be non-empty strings of 90 characters or fewer")

        receipt = {
            "provider": "google_ads",
            "action_id": action_id,
            "customer_id": norm_cid,
            "status": "PAUSED",
            "operation": str(payload.get("operation") or "draft_campaign"),
            "campaign_name": str(payload.get("campaign_name") or "").strip()[:120],
            "daily_budget_usd": budget,
            "policy_validated": True,
            "state": "ready_to_send",
            "note": "Validated against Google Ads policy & budget caps as a PAUSED draft. Apply manually in Google Ads (automatic Ads writes are disabled).",
            "timestamp_utc": datetime.now(UTC).isoformat(),
        }
        return AdapterOutcome("approved", receipt)


# --- 5. Meta Ads (Facebook + Instagram) Policy-Validated Adapter ---


def validate_meta_ad_change_payload(target: str, payload: dict[str, Any]) -> None:
    """Approvals validator registered for ``meta_ad_change``."""
    acct = (target or "").strip()
    if not acct:
        raise InvalidPayloadError("meta_ad_change requires a target Meta Ad Account ID (e.g. act_123456789)")
    if not isinstance(payload, dict):
        raise InvalidPayloadError("meta_ad_change payload must be a JSON object")
    operation = str(payload.get("operation") or "draft_campaign").strip().lower()
    if operation not in _ALLOWED_META_ADS_OPERATIONS:
        raise InvalidPayloadError(f"Unsupported Meta Ads operation {operation!r}; allowed: {sorted(_ALLOWED_META_ADS_OPERATIONS)}")
    status_req = str(payload.get("status") or "PAUSED").strip().upper()
    if status_req != "PAUSED":
        raise InvalidPayloadError("Meta Ads drafts must remain PAUSED until explicitly activated in Meta Ads Manager")
    budget = payload.get("daily_budget_usd")
    if budget is not None and (isinstance(budget, bool) or not isinstance(budget, (int, float)) or budget <= 0):
        raise InvalidPayloadError("meta_ad_change daily_budget_usd must be a positive number")


_register_meta_action_type(META_AD_CHANGE_ACTION_TYPE, validate_meta_ad_change_payload)


class MetaAdsChangeAdapter:
    """Policy-validate approved ``meta_ad_change`` proposals (audiences, creative, retargeting, capped budgets)."""

    def __init__(self, *, env_getter: Callable[[], Mapping[str, str]] | None = None) -> None:
        self._env_getter = env_getter

    def _env(self) -> Mapping[str, str]:
        return os.environ if self._env_getter is None else self._env_getter()

    async def execute(self, action: dict[str, Any]) -> AdapterOutcome:
        from deerflow.approvals.autonomy import check_ad_spend_guard

        env = self._env()
        action_id = str(action.get("id") or "")
        target = str(action.get("target") or "").strip()
        payload = action.get("payload") if isinstance(action.get("payload"), dict) else {}

        try:
            validate_meta_ad_change_payload(target, payload)
        except InvalidPayloadError as exc:
            return AdapterOutcome("failed", {"provider": "meta_ads", "state": "policy_violation", "action_id": action_id}, error=str(exc))

        try:
            ws_accounts = _parse_json_map(env, META_ADS_WORKSPACE_ACCOUNTS_ENV)
        except InvalidPayloadError as exc:
            return AdapterOutcome("failed", {"provider": "meta_ads", "state": "config_error", "action_id": action_id}, error=str(exc))

        ws_id = str(action.get("organization_id") or action.get("workspace_id") or "").strip()
        if not ws_accounts or not _META_ACCOUNT_RE.fullmatch(target):
            return AdapterOutcome(
                "approved",
                {
                    "provider": "meta_ads",
                    "action_id": action_id,
                    "state": "ready_to_send",
                    "note": "Approved. Bind META_ADS_WORKSPACE_ACCOUNTS to validate account scope; apply manually in Meta Ads Manager.",
                },
            )

        norm_acct = target if target.startswith("act_") else f"act_{target}"
        raw_allowed = ws_accounts.get(ws_id) if ws_id else None
        if isinstance(raw_allowed, str):
            allowed_accts = {raw_allowed.strip() if raw_allowed.strip().startswith("act_") else f"act_{raw_allowed.strip()}"}
        elif isinstance(raw_allowed, list):
            allowed_accts = {
                (str(x).strip() if str(x).strip().startswith("act_") else f"act_{str(x).strip()}")
                for x in raw_allowed
                if isinstance(x, str) and x.strip()
            }
        else:
            allowed_accts = set()

        if not ws_id or norm_acct not in allowed_accts:
            return AdapterOutcome(
                "failed",
                {"provider": "meta_ads", "state": "workspace_account_not_allowed", "action_id": action_id, "ad_account_id": norm_acct},
                error=f"Meta Ad Account {norm_acct!r} is not bound to workspace {ws_id or '<unset>'!r}",
            )

        try:
            max_budget = float(env.get(META_ADS_MAX_DAILY_BUDGET_ENV) or DEFAULT_MAX_ADS_DAILY_BUDGET_USD)
        except ValueError:
            max_budget = DEFAULT_MAX_ADS_DAILY_BUDGET_USD
        budget = payload.get("daily_budget_usd")
        if budget is not None:
            if float(budget) > max_budget:
                return AdapterOutcome("failed", {"provider": "meta_ads", "state": "budget_cap_exceeded", "action_id": action_id}, error=f"daily_budget_usd must be <= {max_budget:.2f}")
            prev_budget = payload.get("previous_daily_budget_usd")
            cap_ok, cap_reason = check_ad_spend_guard(
                ws_id,
                daily_budget_usd=float(budget),
                previous_daily_budget_usd=float(prev_budget) if isinstance(prev_budget, (int, float)) and not isinstance(prev_budget, bool) else None,
            )
            if not cap_ok:
                return AdapterOutcome("failed", {"provider": "meta_ads", "state": "workspace_spend_cap_exceeded", "action_id": action_id}, error=cap_reason)

        receipt = {
            "provider": "meta_ads",
            "action_id": action_id,
            "ad_account_id": norm_acct,
            "status": "PAUSED",
            "operation": str(payload.get("operation") or "draft_campaign"),
            "campaign_name": str(payload.get("campaign_name") or "").strip()[:120],
            "audience_name": str(payload.get("audience_name") or "").strip()[:120],
            "daily_budget_usd": budget,
            "policy_validated": True,
            "state": "ready_to_send",
            "note": "Validated against Meta Ads policy and workspace spend caps as a PAUSED draft (ad spend paid direct to Meta, never marked up).",
            "timestamp_utc": datetime.now(UTC).isoformat(),
        }
        return AdapterOutcome("approved", receipt)
