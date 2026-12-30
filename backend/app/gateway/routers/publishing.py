"""Workspace-scoped live publishing status & Google Business Profile read router.

Exposes live Buffer and Google Business Profile (GBP) connection state for the
authenticated caller's active workspace (``resolve_organization_id()``).
Never accepts an organization ID from query/body parameters and never leaks
credentials, tokens, or another workspace's bound channels/locations.

External ``client`` system-role contacts are blocked here (same rule as
``/api/approvals``); staff and workspace members (``user``, ``exec``, ``admin``)
receive their active workspace's bindings and live read-only status.
"""

from __future__ import annotations

import contextlib
import logging
import os
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.gateway.authz import require_permission
from app.gateway.browser_capability import browser_capability
from app.gateway.deps import get_current_user_from_request
from deerflow.approvals.workflow import InvalidPayloadError
from deerflow.integrations.buffer import (
    BUFFER_API_KEY_ENV,
    BufferError,
    BufferGraphQLClient,
    buffer_delivery,
    env_dry_run_enabled,
    parse_allowed_channel_ids,
    parse_workspace_channel_map,
    parse_workspace_org_map,
    scrub_secret,
)
from deerflow.integrations.gbp import (
    GbpClient,
    GbpError,
    env_gbp_dry_run_enabled,
    parse_allowed_location_names,
    parse_workspace_location_map,
    scrub_gbp_secret,
    validate_location_name,
)
from deerflow.runtime.user_context import resolve_organization_id

logger = logging.getLogger(__name__)


async def _staff_or_member_only(request: Request) -> None:
    from app.gateway.client_workspace import is_client_contact

    if await is_client_contact(await get_current_user_from_request(request)):
        raise HTTPException(403, "Workspace publishing status requires non-client access")


router = APIRouter(
    prefix="/api/publishing",
    tags=["publishing"],
    dependencies=[Depends(_staff_or_member_only)],
)


class BufferChannelSummary(BaseModel):
    id: str
    service: str
    name: str
    display_name: str
    is_queue_paused: bool = False


class BufferStatusResponse(BaseModel):
    configured: bool
    reachable: bool
    dry_run: bool
    workspace_bound: bool
    bound_channel_ids: list[str] = Field(default_factory=list)
    channels: list[BufferChannelSummary] = Field(default_factory=list)
    missing_bound_channel_ids: list[str] = Field(default_factory=list)
    account_channel_count: int | None = None
    error: str | None = None


class GbpLocationSummary(BaseModel):
    name: str
    location_id: str
    title: str
    website_uri: str | None = None
    primary_phone: str | None = None
    address: str | None = None
    primary_category: str | None = None
    maps_uri: str | None = None
    new_review_uri: str | None = None
    has_voice_of_merchant: bool | None = None


class GbpStatusResponse(BaseModel):
    configured: bool
    reachable: bool
    dry_run: bool
    workspace_bound: bool
    bound_location_names: list[str] = Field(default_factory=list)
    locations: list[GbpLocationSummary] = Field(default_factory=list)
    account_count: int | None = None
    error: str | None = None


GbpEffectiveMode = Literal[
    "direct_and_buffer",
    "direct_only",
    "direct_dry_run",
    "direct_unavailable",
    "buffer_drafts_ready",
    "not_connected",
]


class PublishingStatusResponse(BaseModel):
    workspace_id: str
    buffer: BufferStatusResponse
    gbp: GbpStatusResponse
    gbp_effective_mode: GbpEffectiveMode = "not_connected"
    gbp_owner_summary: str = ""
    browser_control_available: bool = False


def _is_buffer_gbp_channel(channel: BufferChannelSummary) -> bool:
    service = (channel.service or "").strip().lower().replace("-", "").replace("_", "")
    return service in {"googlebusiness", "googlebusinessprofile", "gbp"}


def _sanitize_channel_label(raw: str | None) -> str:
    cleaned = "".join(" " if (ord(ch) < 32 or ord(ch) == 127) else ch for ch in (raw or ""))
    collapsed = " ".join(cleaned.split())
    return collapsed[:120]


def _resolve_gbp_effective_status(
    buffer_state: BufferStatusResponse,
    gbp_state: GbpStatusResponse,
) -> tuple[GbpEffectiveMode, str]:
    """Summarize Google Business Profile readiness in plain English without contradicting Buffer."""
    direct_bound = gbp_state.configured and gbp_state.reachable and gbp_state.workspace_bound
    direct_live = direct_bound and not gbp_state.dry_run
    direct_dry_run = direct_bound and gbp_state.dry_run
    direct_unreachable = gbp_state.configured and gbp_state.workspace_bound and not gbp_state.reachable
    bound_ids = set(buffer_state.bound_channel_ids)
    all_buffer_gbp_channels = (
        [
            ch
            for ch in buffer_state.channels
            if ch.id in bound_ids and _is_buffer_gbp_channel(ch)
        ]
        if (buffer_state.configured and buffer_state.reachable and buffer_state.workspace_bound and bound_ids)
        else []
    )
    buffer_gbp_channels = [ch for ch in all_buffer_gbp_channels if not ch.is_queue_paused]
    buffer_ready = len(buffer_gbp_channels) > 0

    if direct_live and buffer_ready:
        if buffer_state.dry_run:
            return (
                "direct_and_buffer",
                "Google Business Profile is connected directly for live posts, reviews, and insights. Buffer is currently in dry-run simulation mode.",
            )
        return (
            "direct_and_buffer",
            "Google Business Profile is connected directly and through Buffer for approval-gated posts, review replies, and insights.",
        )
    if direct_live:
        return (
            "direct_only",
            "Google Business Profile is connected directly for approval-gated posts, reviews, and insights.",
        )
    if buffer_ready:
        names = ", ".join(
            label
            for ch in buffer_gbp_channels
            if (label := _sanitize_channel_label(ch.display_name or ch.name))
        )
        name_part = f" ({names})" if names else ""
        mode_note = "dry-run drafts" if buffer_state.dry_run else "approval-gated drafts"
        if direct_dry_run:
            extra = " Direct Google OAuth is currently in dry-run simulation mode."
        elif direct_unreachable:
            extra = " Direct Google OAuth is currently unreachable, so posting continues through Buffer."
        else:
            extra = " Direct Google OAuth is optional and only needed later for live review replies and insights."
        return (
            "buffer_drafts_ready",
            f"Google Business Profile{name_part} is connected via Buffer for {mode_note}.{extra}",
        )
    if direct_dry_run:
        return (
            "direct_dry_run",
            "Google Business Profile direct connection is bound in dry-run simulation mode. Turn off dry-run when ready for live posts and review replies.",
        )
    if direct_unreachable:
        return (
            "direct_unavailable",
            "Google Business Profile direct connection is bound, but the Google API could not be reached. Re-check OAuth credentials or connect a GBP channel in Buffer.",
        )
    if all_buffer_gbp_channels:
        return (
            "not_connected",
            "Google Business Profile is linked in Buffer, but its Buffer queue is currently paused. Unpause the queue in Buffer or authorize direct Google Business Profile OAuth.",
        )
    return (
        "not_connected",
        "Google Business Profile is not connected yet. Connect a GBP channel in Buffer or authorize direct Google Business Profile OAuth.",
    )


def _live_browser_available() -> bool:
    from deerflow.config import get_app_config

    with contextlib.suppress(Exception):
        return bool(browser_capability(get_app_config()).available)
    return False


class GbpOverviewResponse(BaseModel):
    workspace_id: str
    location_name: str
    dry_run: bool
    location: GbpLocationSummary | None = None
    posts: list[dict[str, Any]] = Field(default_factory=list)
    average_rating: float | None = None
    total_review_count: int | None = None
    reviews: list[dict[str, Any]] = Field(default_factory=list)
    performance: dict[str, Any] | None = None
    errors: dict[str, str] = Field(default_factory=dict)


def _get_buffer_client() -> BufferGraphQLClient:
    return BufferGraphQLClient(env=os.environ)


def _get_gbp_client() -> GbpClient:
    return GbpClient(env=os.environ)


async def _buffer_status(ws_id: str, *, is_admin: bool) -> BufferStatusResponse:
    env = os.environ
    secret = (env.get(BUFFER_API_KEY_ENV) or "").strip()
    dry_run = env_dry_run_enabled(env)
    client = _get_buffer_client()
    configured = client.is_configured

    try:
        allowed_global = parse_allowed_channel_ids(env)
        ws_channels = parse_workspace_channel_map(env)
        ws_orgs = parse_workspace_org_map(env)
    except InvalidPayloadError as exc:
        return BufferStatusResponse(
            configured=configured,
            reachable=False,
            dry_run=dry_run,
            workspace_bound=False,
            error=scrub_secret(str(exc), secret),
        )

    bound_set = ws_channels.get(ws_id) if ws_channels is not None else None
    if bound_set is not None and allowed_global is not None:
        bound_set = frozenset(ch for ch in bound_set if ch in allowed_global)
    bound_ids = sorted(bound_set) if bound_set else []
    bound_org_id = ws_orgs.get(ws_id) if ws_orgs is not None else None

    if not configured:
        return BufferStatusResponse(
            configured=False,
            reachable=False,
            dry_run=dry_run,
            workspace_bound=bool(bound_ids),
            bound_channel_ids=bound_ids,
        )

    if not bound_ids and not is_admin:
        # Never probe/expose account-wide channels to non-admin workspaces with no binding.
        return BufferStatusResponse(
            configured=True,
            reachable=True,
            dry_run=dry_run,
            workspace_bound=False,
            bound_channel_ids=[],
        )

    try:
        all_channels = await client.list_channels(organization_id=bound_org_id)
    except BufferError as exc:
        return BufferStatusResponse(
            configured=True,
            reachable=False,
            dry_run=dry_run,
            workspace_bound=bool(bound_ids),
            bound_channel_ids=bound_ids,
            error=scrub_secret(str(exc), secret),
        )

    by_id = {ch.id: ch for ch in all_channels}
    matched: list[BufferChannelSummary] = []
    missing: list[str] = []
    for cid in bound_ids:
        ch = by_id.get(cid)
        if ch is None:
            missing.append(cid)
            continue
        matched.append(
            BufferChannelSummary(
                id=ch.id,
                service=ch.service,
                name=ch.name,
                display_name=ch.display_name,
                is_queue_paused=ch.is_queue_paused,
            )
        )

    return BufferStatusResponse(
        configured=True,
        reachable=True,
        dry_run=dry_run,
        workspace_bound=bool(bound_ids),
        bound_channel_ids=bound_ids,
        channels=matched,
        missing_bound_channel_ids=missing,
        account_channel_count=len(all_channels) if is_admin else None,
    )


async def _gbp_status(ws_id: str, *, is_admin: bool) -> GbpStatusResponse:
    env = os.environ
    dry_run = env_gbp_dry_run_enabled(env)
    client = _get_gbp_client()
    configured = client.is_configured
    secrets = client.secrets_for_scrubbing

    try:
        allowed_global = parse_allowed_location_names(env)
        ws_locs = parse_workspace_location_map(env)
    except InvalidPayloadError as exc:
        return GbpStatusResponse(
            configured=configured,
            reachable=False,
            dry_run=dry_run,
            workspace_bound=False,
            error=scrub_gbp_secret(str(exc), secrets),
        )

    bound_set = ws_locs.get(ws_id) if ws_locs is not None else None
    if bound_set is not None and allowed_global is not None:
        bound_set = frozenset(loc for loc in bound_set if loc in allowed_global)
    bound_names = sorted(bound_set) if bound_set else []

    if not configured:
        return GbpStatusResponse(
            configured=False,
            reachable=False,
            dry_run=dry_run,
            workspace_bound=bool(bound_names),
            bound_location_names=bound_names,
        )

    if not bound_names:
        account_count: int | None = None
        reachable = True
        err: str | None = None
        if is_admin:
            try:
                accounts = await client.list_accounts()
                account_count = len(accounts)
            except GbpError as exc:
                reachable = False
                err = scrub_gbp_secret(str(exc), secrets)
        return GbpStatusResponse(
            configured=True,
            reachable=reachable,
            dry_run=dry_run,
            workspace_bound=False,
            bound_location_names=[],
            account_count=account_count,
            error=err,
        )

    locations_out: list[GbpLocationSummary] = []
    errors: list[str] = []
    for loc_name in bound_names:
        try:
            loc = await client.get_location(loc_name)
            locations_out.append(GbpLocationSummary(**loc.to_dict()))
        except GbpError as exc:
            errors.append(scrub_gbp_secret(str(exc), secrets))

    return GbpStatusResponse(
        configured=True,
        reachable=len(locations_out) > 0 or len(errors) == 0,
        dry_run=dry_run,
        workspace_bound=True,
        bound_location_names=bound_names,
        locations=locations_out,
        error="; ".join(errors) if errors else None,
    )


async def get_publishing_status(request: Request) -> PublishingStatusResponse:
    """Return live Buffer and Google Business Profile connection status for the active workspace."""
    user = await get_current_user_from_request(request)
    ws_id = resolve_organization_id() or ""
    if not ws_id:
        raise HTTPException(400, "No active workspace selected")
    is_admin = getattr(user, "system_role", None) == "admin"
    buffer_state = await _buffer_status(ws_id, is_admin=is_admin)
    gbp_state = await _gbp_status(ws_id, is_admin=is_admin)
    gbp_effective_mode, gbp_owner_summary = _resolve_gbp_effective_status(buffer_state, gbp_state)
    return PublishingStatusResponse(
        workspace_id=ws_id,
        buffer=buffer_state,
        gbp=gbp_state,
        gbp_effective_mode=gbp_effective_mode,
        gbp_owner_summary=gbp_owner_summary,
        browser_control_available=_live_browser_available(),
    )


async def get_gbp_overview(
    request: Request,
    location_name: str | None = Query(default=None, max_length=128),
    days: int = Query(default=30, ge=1, le=90),
) -> GbpOverviewResponse:
    """Return live GBP location details, posts, reviews, and performance for a workspace-bound location."""
    await get_current_user_from_request(request)
    ws_id = resolve_organization_id() or ""
    if not ws_id:
        raise HTTPException(400, "No active workspace selected")

    env = os.environ
    dry_run = env_gbp_dry_run_enabled(env)
    client = _get_gbp_client()
    secrets = client.secrets_for_scrubbing

    try:
        allowed_global = parse_allowed_location_names(env)
        ws_locs = parse_workspace_location_map(env)
    except InvalidPayloadError as exc:
        raise HTTPException(500, scrub_gbp_secret(str(exc), secrets)) from exc

    bound_set = ws_locs.get(ws_id) if ws_locs is not None else None
    if bound_set is not None and allowed_global is not None:
        bound_set = frozenset(loc for loc in bound_set if loc in allowed_global)
    bound_names = sorted(bound_set) if bound_set else []
    if not bound_names:
        raise HTTPException(404, "No Google Business Profile location is bound to this workspace")

    if location_name and location_name.strip():
        try:
            selected = validate_location_name(location_name)
        except InvalidPayloadError as exc:
            raise HTTPException(422, str(exc)) from exc
        if selected not in bound_names:
            raise HTTPException(404, "GBP location is not bound to this workspace")
    else:
        selected = bound_names[0]

    if not client.is_configured:
        raise HTTPException(503, "Google Business Profile OAuth credentials are not configured")

    errors: dict[str, str] = {}
    location_summary: GbpLocationSummary | None = None
    posts: list[dict[str, Any]] = []
    average_rating: float | None = None
    total_review_count: int | None = None
    reviews: list[dict[str, Any]] = []
    performance: dict[str, Any] | None = None

    try:
        loc = await client.get_location(selected)
        location_summary = GbpLocationSummary(**loc.to_dict())
    except GbpError as exc:
        errors["location"] = scrub_gbp_secret(str(exc), secrets)

    try:
        posts = await client.list_local_posts(selected, page_size=10)
    except GbpError as exc:
        errors["posts"] = scrub_gbp_secret(str(exc), secrets)

    try:
        rev_data = await client.list_reviews(selected, page_size=10)
        average_rating = rev_data.get("average_rating")
        total_review_count = rev_data.get("total_review_count")
        reviews = rev_data.get("reviews") or []
    except GbpError as exc:
        errors["reviews"] = scrub_gbp_secret(str(exc), secrets)

    try:
        performance = await client.get_daily_metrics(selected, days=days)
    except GbpError as exc:
        errors["performance"] = scrub_gbp_secret(str(exc), secrets)

    return GbpOverviewResponse(
        workspace_id=ws_id,
        location_name=selected,
        dry_run=dry_run,
        location=location_summary,
        posts=posts,
        average_rating=average_rating,
        total_review_count=total_review_count,
        reviews=reviews,
        performance=performance,
        errors=errors,
    )


class AeoAuditRequest(BaseModel):
    url: str = Field(min_length=8, max_length=512)
    business_name: str = Field(default="", max_length=160)
    city: str = Field(default="", max_length=120)
    primary_service: str = Field(default="", max_length=160)


_CALENDAR_ACTION_TYPES = frozenset(
    {"buffer_post", "gbp_post", "gbp_photo", "gbp_hours_update", "gbp_qa_answer", "gbp_review_reply"}
)


@require_permission("approvals", "read")
async def get_social_calendar(
    request: Request,
    limit: int = Query(default=100, ge=1, le=200),
) -> dict[str, Any]:
    """Unified multi-network social + GBP calendar across pending, approved, and executed posts."""
    from app.gateway.deps import get_pending_action_repo
    from deerflow.integrations.buffer import SUPPORTED_SERVICES

    await get_current_user_from_request(request)
    ws_id = resolve_organization_id() or ""
    repo = get_pending_action_repo(request)
    rows = await repo.list(status=None, limit=limit)
    items: list[dict[str, Any]] = []
    for row in rows:
        atype = str(row.get("action_type") or "")
        if atype not in _CALENDAR_ACTION_TYPES:
            continue
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        platform = str(payload.get("service") or ("googlebusiness" if atype.startswith("gbp_") else "social")).lower()
        scheduled_for = payload.get("due_at") or payload.get("dueAt") or row.get("executed_at") or row.get("created_at")
        items.append(
            {
                "id": row["id"],
                "action_type": atype,
                "platform": platform,
                "title": row.get("title") or "",
                "status": row.get("status") or "pending",
                # "executed" only means the provider took it. This says what the provider confirmed.
                "state": buffer_delivery(row) if atype == "buffer_post" else (row.get("execution_result") or {}).get("state") or ("unknown" if row.get("status") == "executed" else None),
                "scheduled_for": scheduled_for,
                "text_preview": str(payload.get("text") or payload.get("summary") or payload.get("comment") or payload.get("answer") or "")[:240],
                "target": row.get("target") or "",
            }
        )
    items.sort(key=lambda x: str(x.get("scheduled_for") or ""), reverse=True)
    return {
        "workspace_id": ws_id,
        "supported_networks": sorted(SUPPORTED_SERVICES.keys()),
        "total": len(items),
        "items": items,
    }


async def post_aeo_audit(body: AeoAuditRequest, request: Request) -> dict[str, Any]:
    """Run a read-only AEO readiness + 4-engine (ChatGPT/Gemini/Claude/Perplexity) audit."""
    from deerflow.integrations.aeo_audit import run_aeo_audit

    await get_current_user_from_request(request)
    try:
        return await run_aeo_audit(
            body.url,
            business_name=body.business_name,
            city=body.city,
            primary_service=body.primary_service,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"AEO audit failed: {type(exc).__name__}") from exc


router.add_api_route("/status", get_publishing_status, methods=["GET"], response_model=PublishingStatusResponse)
router.add_api_route("/gbp/overview", get_gbp_overview, methods=["GET"], response_model=GbpOverviewResponse)
router.add_api_route("/calendar", get_social_calendar, methods=["GET"])
router.add_api_route("/aeo-audit", post_aeo_audit, methods=["POST"])
