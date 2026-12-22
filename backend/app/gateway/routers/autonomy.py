"""Workspace Autonomy Governance, Kill Switch, 1-Prompt Profile Connect, and Manager Escalation API.

Staff-only router (``/api/autonomy``). External ``client`` system-role contacts are
blocked by both ``client_boundary.py`` and ``_staff_or_member_only``.
All policy writes and kill-switch flips require an active workspace owner or admin
and emit durable audit events via ``record_audit_event``.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app.gateway.authz import require_permission
from app.gateway.deps import get_current_user_from_request, get_pending_action_repo, record_audit_event
from app.gateway.routers.clients import _is_active_org_admin
from deerflow.approvals.autonomy import (
    ExecutionMode,
    ViewMode,
    WorkspaceAutonomyPolicy,
    is_tier_upgrade,
    load_autonomy_policy,
    set_kill_switch,
    update_autonomy_policy,
)
from deerflow.config.momobot_max_config import MomobotTier, tier_capabilities
from deerflow.integrations.buffer import BUFFER_API_KEY_ENV, parse_workspace_channel_map
from deerflow.integrations.gbp import GbpClient, parse_workspace_location_map
from deerflow.runtime.user_context import resolve_organization_id

logger = logging.getLogger(__name__)


async def _staff_or_member_only(request: Request) -> None:
    from app.gateway.client_workspace import is_client_contact

    if await is_client_contact(await get_current_user_from_request(request)):
        raise HTTPException(403, "Workspace autonomy controls require non-client access")


router = APIRouter(
    prefix="/api/autonomy",
    tags=["autonomy"],
    dependencies=[Depends(_staff_or_member_only)],
)


class _StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AutonomyPolicyUpdateRequest(_StrictBody):
    tier: MomobotTier | None = None
    view_mode: ViewMode | None = None
    execution_mode: ExecutionMode | None = None
    full_approval_granted: bool | None = None
    daily_ad_spend_cap_usd: float | None = Field(default=None, ge=0.0, le=5000.0)
    monthly_ad_spend_cap_usd: float | None = Field(default=None, ge=0.0, le=50000.0)
    max_budget_delta_pct: float | None = Field(default=None, ge=0.0, le=50.0)
    allowed_auto_action_types: list[str] | None = None
    enabled_channels: dict[str, bool] | None = None


class KillSwitchRequest(_StrictBody):
    active: bool
    reason: str = Field(default="", max_length=300)


class ConnectAllProfilesRequest(_StrictBody):
    include_disabled_channels: bool = False
    domain: str | None = Field(default=None, max_length=253)
    youtube_handle: str | None = Field(default=None, max_length=120)
    providers: list[str] | None = Field(default=None, max_length=20)


class EscalateToManagerRequest(_StrictBody):
    topic: str = Field(min_length=2, max_length=160)
    reason: str = Field(min_length=3, max_length=2000)
    thread_id: str | None = Field(default=None, max_length=128)
    approval_id: str | None = Field(default=None, max_length=128)


class AutonomyPolicyResponse(BaseModel):
    policy: WorkspaceAutonomyPolicy
    capabilities: list[str]
    can_manage: bool


def _policy_response(policy: WorkspaceAutonomyPolicy, *, can_manage: bool) -> AutonomyPolicyResponse:
    return AutonomyPolicyResponse(
        policy=policy,
        capabilities=list(tier_capabilities(policy.tier)),
        can_manage=can_manage,
    )


async def build_profile_connect_plan(
    *,
    organization_id: str,
    policy: WorkspaceAutonomyPolicy,
    google_oauth_rows: list[dict[str, Any]] | None = None,
    buffer_services: set[str] | None = None,
    include_disabled_channels: bool = False,
    providers_filter: set[str] | None = None,
) -> dict[str, Any]:
    """Compute a unified 1-prompt profile connection plan across all Pro & Max flyer channels.

    Never invents credentials or fakes OAuth completion: every unconnected provider
    returns its official OAuth / workspace connection route so Maya or the Setup UI
    can drive all remaining sign-ins in a single guided pass.
    """
    env = os.environ
    caps = set(tier_capabilities(policy.tier))
    channels = policy.enabled_channels

    google_by_id = {str(r.get("toolkit") or "").lower(): r for r in (google_oauth_rows or []) if isinstance(r, dict)}

    buffer_key = bool((env.get(BUFFER_API_KEY_ENV) or "").strip())
    try:
        buf_map = parse_workspace_channel_map(env)
        buffer_bound = bool(buf_map.get(organization_id)) if buf_map else False
    except Exception:
        buffer_bound = False

    gbp_client = GbpClient(env=env)
    try:
        gbp_map = parse_workspace_location_map(env)
        gbp_bound = bool(gbp_map.get(organization_id)) if gbp_map else False
    except Exception:
        gbp_bound = False

    meta_ads_bound = False
    raw_meta_map = (env.get("META_ADS_WORKSPACE_ACCOUNTS") or "").strip()
    if raw_meta_map:
        try:
            parsed_meta = json.loads(raw_meta_map)
            if isinstance(parsed_meta, dict):
                ws_meta = parsed_meta.get(organization_id)
                meta_ads_bound = bool(ws_meta)
        except Exception:
            meta_ads_bound = False

    norm_buf_services = {str(s).strip().lower() for s in (buffer_services or set()) if str(s).strip()}

    def _buf_has(*svc_names: str) -> bool:
        return bool(buffer_key and buffer_bound and any(s in norm_buf_services for s in svc_names))

    def _g_connected(tk: str) -> bool:
        return bool(google_by_id.get(tk, {}).get("connected"))

    def _g_connectable(tk: str) -> bool:
        row = google_by_id.get(tk)
        return bool(row.get("connectable")) if row else True

    catalog: list[dict[str, Any]] = [
        {
            "id": "gmail",
            "label": "Gmail",
            "category": "google_core",
            "channel_key": "seo",
            "tier_required": "base",
            "connected": _g_connected("gmail"),
            "connectable": _g_connectable("gmail"),
            "connect_url": "/api/integrations/connect/gmail/open",
            "auth_kind": "oauth_popup",
            "owner_action": "Click Connect Gmail to authorize workspace email drafts.",
        },
        {
            "id": "googlecalendar",
            "label": "Google Calendar",
            "category": "google_core",
            "channel_key": "seo",
            "tier_required": "base",
            "connected": _g_connected("googlecalendar"),
            "connectable": _g_connectable("googlecalendar"),
            "connect_url": "/api/integrations/connect/googlecalendar/open",
            "auth_kind": "oauth_popup",
            "owner_action": "Click Connect Google Calendar to sync kickoff and review calls.",
        },
        {
            "id": "googledrive",
            "label": "Google Drive",
            "category": "google_core",
            "channel_key": "seo",
            "tier_required": "base",
            "connected": _g_connected("googledrive"),
            "connectable": _g_connectable("googledrive"),
            "connect_url": "/api/integrations/connect/googledrive/open",
            "auth_kind": "oauth_popup",
            "owner_action": "Click Connect Google Drive to pull brand logos, photos, and briefs.",
        },
        {
            "id": "google_analytics",
            "label": "Google Analytics 4",
            "category": "seo_aeo",
            "channel_key": "seo",
            "tier_required": "pro",
            "connected": _g_connected("google_analytics"),
            "connectable": _g_connectable("google_analytics"),
            "connect_url": "/api/integrations/connect/google_analytics/open",
            "auth_kind": "oauth_popup",
            "owner_action": "Click Connect GA4 to track website traffic and conversions.",
        },
        {
            "id": "google_search_console",
            "label": "Google Search Console",
            "category": "seo_aeo",
            "channel_key": "seo",
            "tier_required": "pro",
            "connected": _g_connected("google_search_console"),
            "connectable": _g_connectable("google_search_console"),
            "connect_url": "/api/integrations/connect/google_search_console/open",
            "auth_kind": "oauth_popup",
            "owner_action": "Click Connect Search Console to sync keywords, sitemaps, and indexing.",
        },
        {
            "id": "gbp",
            "label": "Google Business Profile",
            "category": "gbp",
            "channel_key": "gbp",
            "tier_required": "pro",
            "connected": bool(
                (gbp_client.is_configured and gbp_bound)
                or _buf_has("googlebusiness", "googlebusinessprofile", "gbp")
            ),
            "connectable": True,
            "connect_url": "/api/publishing/status",
            "auth_kind": "workspace_binding",
            "owner_action": "Link your Google Business Profile location via direct OAuth or Buffer.",
        },
        {
            "id": "meta_profiles",
            "label": "Meta Profiles (Facebook + Instagram)",
            "category": "social",
            "channel_key": "meta_profiles",
            "tier_required": "pro",
            "connected": _buf_has("facebook", "instagram"),
            "connectable": True,
            "connect_url": "/api/publishing/status",
            "auth_kind": "buffer_channel",
            "owner_action": "Connect your Facebook Page and Instagram Business account in Buffer.",
        },
        {
            "id": "googleads",
            "label": "Google Ads",
            "category": "ads",
            "channel_key": "google_ads",
            "tier_required": "max",
            "connected": _g_connected("googleads"),
            "connectable": _g_connectable("googleads"),
            "connect_url": "/api/integrations/connect/googleads/open",
            "auth_kind": "oauth_popup",
            "owner_action": "Click Connect Google Ads for search-term mining, negatives, and capped budgets.",
        },
        {
            "id": "meta_ads",
            "label": "Meta Ads (Facebook + Instagram Ads)",
            "category": "ads",
            "channel_key": "meta_ads",
            "tier_required": "max",
            "connected": meta_ads_bound,
            "connectable": True,
            "connect_url": "/workspace/settings?section=channels",
            "auth_kind": "ad_account_binding",
            "owner_action": "Connect your Meta Ad Account ID with System User token (never marked up).",
        },
        {
            "id": "linkedin",
            "label": "LinkedIn",
            "category": "social",
            "channel_key": "linkedin",
            "tier_required": "max",
            "connected": _buf_has("linkedin"),
            "connectable": True,
            "connect_url": "/api/tools/linkedin/oauth/start",
            "auth_kind": "oauth_popup",
            "owner_action": "Click Connect LinkedIn to authorize company or executive posting.",
        },
        {
            "id": "tiktok",
            "label": "TikTok",
            "category": "social",
            "channel_key": "tiktok",
            "tier_required": "max",
            "connected": _buf_has("tiktok"),
            "connectable": True,
            "connect_url": "/api/publishing/status",
            "auth_kind": "buffer_channel",
            "owner_action": "Link your TikTok business profile in Buffer for one-calendar scheduling.",
        },
        {
            "id": "youtube",
            "label": "YouTube",
            "category": "social",
            "channel_key": "youtube",
            "tier_required": "max",
            "connected": _buf_has("youtube"),
            "connectable": True,
            "connect_url": "/api/publishing/status",
            "auth_kind": "buffer_channel",
            "owner_action": "Link your YouTube channel in Buffer for video scheduling and checkups.",
        },
        {
            "id": "reddit",
            "label": "Reddit",
            "category": "social",
            "channel_key": "reddit",
            "tier_required": "max",
            "connected": _buf_has("reddit"),
            "connectable": True,
            "connect_url": "/api/publishing/status",
            "auth_kind": "buffer_channel",
            "owner_action": "Link your Reddit profile in Buffer for community drafts and approvals.",
        },
        {
            "id": "ghl_crm",
            "label": "GoHighLevel CRM",
            "category": "crm",
            "channel_key": "seo",
            "tier_required": "max",
            "connected": False,
            "connectable": True,
            "connect_url": "/workspace/tools",
            "auth_kind": "api_token",
            "owner_action": "Paste your GoHighLevel Location Private Integration Token in Tools Hub.",
        },
    ]

    selected: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for item in catalog:
        if providers_filter and item["id"] not in providers_filter:
            continue
        req_tier = item["tier_required"]
        tier_ok = (
            req_tier == "base"
            or (req_tier == "pro" and policy.tier in {"pro", "max"})
            or (req_tier == "max" and policy.tier == "max")
        )
        ch_key = item["channel_key"]
        ch_enabled = bool(channels.get(ch_key, True))
        if not tier_ok:
            skipped.append({**item, "skip_reason": f"requires_{req_tier}_tier"})
            continue
        if not ch_enabled and not include_disabled_channels:
            skipped.append({**item, "skip_reason": f"channel_disabled:{ch_key}"})
            continue
        selected.append(item)

    already_connected = [item for item in selected if item["connected"]]
    action_queue = [item for item in selected if not item["connected"]]
    return {
        "organization_id": organization_id,
        "tier": policy.tier,
        "execution_mode": policy.execution_mode,
        "full_approval_granted": policy.full_approval_granted,
        "kill_switch_active": policy.kill_switch_active,
        "capabilities": sorted(caps),
        "total_in_scope": len(selected),
        "connected_count": len(already_connected),
        "pending_connect_count": len(action_queue),
        "profiles": selected,
        "action_queue": action_queue,
        "skipped": skipped,
        "generated_at": datetime.now(UTC).isoformat(),
    }


def _require_org_id() -> str:
    org_id = (resolve_organization_id() or "").strip()
    if not org_id:
        raise HTTPException(400, "No active workspace selected")
    return org_id


@router.get("/policy", response_model=AutonomyPolicyResponse)
@require_permission("approvals", "read")
async def get_autonomy_policy(request: Request) -> AutonomyPolicyResponse:
    user = await get_current_user_from_request(request)
    org_id = _require_org_id()
    policy = load_autonomy_policy(org_id)
    can_manage = await _is_active_org_admin(str(user.id))
    return _policy_response(policy, can_manage=can_manage)


@router.put("/policy", response_model=AutonomyPolicyResponse)
@require_permission("approvals", "write")
async def put_autonomy_policy(body: AutonomyPolicyUpdateRequest, request: Request) -> AutonomyPolicyResponse:
    user = await get_current_user_from_request(request)
    actor_id = str(user.id)
    if not await _is_active_org_admin(actor_id):
        raise HTTPException(403, "Only an active organization owner or admin can modify workspace autonomy policy.")
    org_id = _require_org_id()
    is_platform_staff = getattr(user, "system_role", None) in {"admin", "exec"}
    current = load_autonomy_policy(org_id)
    if body.tier is not None and is_tier_upgrade(current.tier, body.tier) and not is_platform_staff:
        raise HTTPException(403, "Upgrading workspace billing tier requires Momentum platform admin access.")
    try:
        policy = update_autonomy_policy(
            org_id,
            actor_user_id=actor_id,
            **body.model_dump(exclude_unset=True),
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    await record_audit_event(
        request,
        action="autonomy.policy_updated",
        outcome="success",
        actor_user_id=actor_id,
        organization_id=org_id,
        target_type="organization",
        target_id=org_id,
        details={
            "tier": policy.tier,
            "view_mode": policy.view_mode,
            "execution_mode": policy.execution_mode,
            "full_approval_granted": policy.full_approval_granted,
            "daily_ad_spend_cap_usd": policy.daily_ad_spend_cap_usd,
            "monthly_ad_spend_cap_usd": policy.monthly_ad_spend_cap_usd,
        },
    )
    return _policy_response(policy, can_manage=True)


@router.post("/kill-switch", response_model=AutonomyPolicyResponse)
@require_permission("approvals", "write")
async def toggle_kill_switch(body: KillSwitchRequest, request: Request) -> AutonomyPolicyResponse:
    user = await get_current_user_from_request(request)
    actor_id = str(user.id)
    if not await _is_active_org_admin(actor_id):
        raise HTTPException(403, "Only an active organization owner or admin can toggle the kill switch.")
    org_id = _require_org_id()
    policy = set_kill_switch(org_id, active=body.active, actor_user_id=actor_id, reason=body.reason)
    paused_tasks = 0
    if body.active:
        # Best-effort pause of any active scheduled tasks in this workspace when the panic switch engages.
        sched = getattr(request.app.state, "scheduled_task_service", None)
        if sched is not None and hasattr(sched, "pause_all_for_organization"):
            try:
                paused_tasks = int(await sched.pause_all_for_organization(org_id) or 0)
            except Exception:
                logger.warning("Failed to pause scheduled tasks on kill-switch for org %s", org_id, exc_info=True)
    await record_audit_event(
        request,
        action="autonomy.kill_switch",
        outcome="success",
        actor_user_id=actor_id,
        organization_id=org_id,
        target_type="organization",
        target_id=org_id,
        details={"active": body.active, "reason": policy.kill_switch_reason, "paused_tasks": paused_tasks},
    )
    return _policy_response(policy, can_manage=True)


@router.post("/connect-all")
@require_permission("approvals", "read")
async def connect_all_profiles(body: ConnectAllProfilesRequest, request: Request) -> dict[str, Any]:
    org_id = _require_org_id()
    policy = load_autonomy_policy(org_id)
    providers_filter = {p.strip().lower() for p in body.providers if p.strip()} if body.providers else None
    plan = await build_profile_connect_plan(
        organization_id=org_id,
        policy=policy,
        include_disabled_channels=body.include_disabled_channels,
        providers_filter=providers_filter,
    )
    return plan


@router.post("/escalate", status_code=201)
@require_permission("approvals", "write")
async def escalate_to_manager(body: EscalateToManagerRequest, request: Request) -> dict[str, Any]:
    """Create a durable 'Escalate to Momentum Manager' handoff card in Approvals."""
    user = await get_current_user_from_request(request)
    actor_id = str(user.id)
    org_id = _require_org_id()
    repo = get_pending_action_repo(request)
    payload: dict[str, Any] = {
        "kind": "manager_escalation",
        "topic": body.topic,
        "reason": body.reason,
        "requested_by": actor_id,
        "approval_id": body.approval_id,
        "requested_at": datetime.now(UTC).isoformat(),
    }
    row = await repo.create(
        action_type="other",
        target="momentum_account_manager",
        payload=payload,
        title=f"Manager Escalation: {body.topic}"[:255],
        thread_id=body.thread_id,
        agent_name="maya_escalation",
    )
    await record_audit_event(
        request,
        action="autonomy.escalated_to_manager",
        outcome="success",
        actor_user_id=actor_id,
        organization_id=org_id,
        target_type="pending_action",
        target_id=row["id"],
        details={"topic": body.topic, "approval_id": body.approval_id},
    )
    return {"ok": True, "escalation_id": row["id"], "status": row["status"], "title": row["title"]}
