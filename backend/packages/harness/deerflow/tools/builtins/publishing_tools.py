"""Read-only workspace-scoped Buffer & Google Business Profile (GBP) agent tools.

These tools ONLY read channel/location metadata, posts, reviews, and performance
metrics scoped to the active workspace's explicit bindings
(``BUFFER_WORKSPACE_CHANNELS`` and ``GBP_WORKSPACE_LOCATIONS``).
They NEVER mutate external Buffer or Google Business Profile state; all writes
must go through ``propose_action`` (``buffer_post``, ``gbp_post``, ``gbp_review_reply``)
and wait for human approval in the web Approvals inbox.
"""

from __future__ import annotations

import json
import os
from typing import Any

from langchain.tools import tool

from deerflow.approvals.workflow import InvalidPayloadError
from deerflow.integrations.buffer import (
    BUFFER_API_KEY_ENV,
    BufferError,
    BufferGraphQLClient,
    env_dry_run_enabled,
    parse_allowed_channel_ids,
    parse_workspace_channel_map,
    parse_workspace_org_map,
    scrub_secret,
)
from deerflow.integrations.gbp import (
    GBP_OAUTH_CLIENT_ID_ENV,
    GbpClient,
    GbpError,
    env_gbp_dry_run_enabled,
    parse_allowed_location_names,
    parse_workspace_location_map,
    scrub_gbp_secret,
    validate_location_name,
)
from deerflow.runtime.user_context import DEFAULT_USER_ID, resolve_organization_id, resolve_runtime_user_id
from deerflow.tools.types import Runtime


def publishing_integrations_configured(env: dict[str, str] | os._Environ[str] | None = None) -> bool:
    """Return True when Buffer, GBP, Fireflies, or image generation credentials are configured."""
    source = os.environ if env is None else env
    return bool(
        (source.get(BUFFER_API_KEY_ENV) or "").strip()
        or (source.get(GBP_OAUTH_CLIENT_ID_ENV) or "").strip()
        or (source.get("FIREFLIES_API_KEY") or "").strip()
        or (source.get("OPENAI_IMAGE_API_KEY") or "").strip()
    )


def _active_workspace_id() -> str:
    org_id = resolve_organization_id()
    return org_id.strip() if isinstance(org_id, str) and org_id.strip() else ""


def _require_authenticated_workspace(runtime: Runtime) -> tuple[str | None, str | None]:
    user_id = resolve_runtime_user_id(runtime)
    if not user_id or user_id == DEFAULT_USER_ID:
        return None, json.dumps({"ok": False, "error": "Authentication is required to inspect workspace publishing channels."})
    ws_id = _active_workspace_id()
    if not ws_id:
        return None, json.dumps({"ok": False, "error": "An active workspace is required to inspect publishing channels."})
    return ws_id, None


def _resolve_workspace_gbp_locations(ws_id: str, env: dict[str, str] | Any) -> tuple[list[str], str | None]:
    try:
        allowed_global = parse_allowed_location_names(env)
        ws_map = parse_workspace_location_map(env)
    except InvalidPayloadError as exc:
        return [], str(exc)
    if ws_map is None or ws_id not in ws_map:
        return [], None
    bound = sorted(ws_map[ws_id])
    if allowed_global is not None:
        bound = [loc for loc in bound if loc in allowed_global]
    return bound, None


def _select_bound_location(ws_id: str, requested: str, env: dict[str, str] | Any) -> tuple[str | None, str | None]:
    bound, err = _resolve_workspace_gbp_locations(ws_id, env)
    if err:
        return None, err
    if not bound:
        return None, "No Google Business Profile location is bound to this workspace yet (configure GBP_WORKSPACE_LOCATIONS)."
    raw = (requested or "").strip()
    if not raw:
        if len(bound) == 1:
            return bound[0], None
        return None, f"Multiple GBP locations are bound to this workspace; specify one of: {', '.join(bound)}"
    try:
        validated = validate_location_name(raw)
    except InvalidPayloadError as exc:
        return None, str(exc)
    if validated not in bound:
        return None, f"GBP location {validated!r} is not bound to this workspace."
    return validated, None


@tool(parse_docstring=True)
async def buffer_list_channels(runtime: Runtime) -> str:
    """List the Buffer social publishing channels bound to the active workspace (read-only).

    Use this before calling `propose_action(action_type="buffer_post", ...)` to confirm
    whether Buffer is connected, whether dry-run mode is on, and which exact `channel_id`
    and `service` values are available for this workspace.

    Args:
        runtime: Tool execution runtime context.
    """
    ws_id, auth_err = _require_authenticated_workspace(runtime)
    if auth_err or not ws_id:
        return auth_err or json.dumps({"ok": False, "error": "Workspace required."})

    env = os.environ
    secret = (env.get(BUFFER_API_KEY_ENV) or "").strip()
    dry_run = env_dry_run_enabled(env)
    client = BufferGraphQLClient(env=env)
    try:
        allowed_global = parse_allowed_channel_ids(env)
        ws_channels_map = parse_workspace_channel_map(env)
        ws_orgs_map = parse_workspace_org_map(env)
    except InvalidPayloadError as exc:
        return json.dumps({"ok": False, "provider": "buffer", "error": scrub_secret(str(exc), secret)})

    bound_set = ws_channels_map.get(ws_id) if ws_channels_map is not None else None
    if bound_set is not None and allowed_global is not None:
        bound_set = frozenset(ch for ch in bound_set if ch in allowed_global)
    bound_ids = sorted(bound_set) if bound_set else []
    bound_org_id = ws_orgs_map.get(ws_id) if ws_orgs_map is not None else None

    if not bound_ids:
        return json.dumps(
            {
                "ok": True,
                "provider": "buffer",
                "configured": client.is_configured,
                "dry_run": dry_run,
                "workspace_bound": False,
                "channels": [],
                "note": "No Buffer channels are bound to this workspace yet. Connect the client's social or GBP channels in Buffer and map them in BUFFER_WORKSPACE_CHANNELS.",
            }
        )

    if not client.is_configured:
        return json.dumps(
            {
                "ok": True,
                "provider": "buffer",
                "configured": False,
                "dry_run": dry_run,
                "workspace_bound": True,
                "bound_channel_ids": bound_ids,
                "channels": [],
                "note": "BUFFER_API_KEY is not configured; live Buffer publishing is disabled.",
            }
        )

    try:
        all_channels = await client.list_channels(organization_id=bound_org_id)
    except BufferError as exc:
        return json.dumps(
            {
                "ok": False,
                "provider": "buffer",
                "configured": True,
                "dry_run": dry_run,
                "workspace_bound": True,
                "bound_channel_ids": bound_ids,
                "error": scrub_secret(str(exc), secret),
            }
        )

    by_id = {ch.id: ch for ch in all_channels}
    matched: list[dict[str, Any]] = []
    missing_ids: list[str] = []
    for cid in bound_ids:
        ch = by_id.get(cid)
        if ch is None:
            missing_ids.append(cid)
            continue
        matched.append(
            {
                "id": ch.id,
                "service": ch.service,
                "name": ch.name,
                "display_name": ch.display_name,
                "is_queue_paused": ch.is_queue_paused,
            }
        )

    return json.dumps(
        {
            "ok": True,
            "provider": "buffer",
            "configured": True,
            "dry_run": dry_run,
            "workspace_bound": True,
            "channels": matched,
            "missing_bound_channel_ids": missing_ids,
            "note": "Use propose_action(action_type='buffer_post', target=<channel_id>, payload={service, text, mode, ...}) to queue posts for human approval.",
        }
    )


@tool(parse_docstring=True)
async def gbp_list_locations(runtime: Runtime) -> str:
    """List Google Business Profile (GBP) locations bound to the active workspace (read-only).

    Use this before proposing a GBP post (`gbp_post`) or review reply (`gbp_review_reply`)
    to confirm whether GBP API credentials are active, whether dry-run mode is on, and
    the exact `accounts/<id>/locations/<id>` target name for this workspace.

    Args:
        runtime: Tool execution runtime context.
    """
    ws_id, auth_err = _require_authenticated_workspace(runtime)
    if auth_err or not ws_id:
        return auth_err or json.dumps({"ok": False, "error": "Workspace required."})

    env = os.environ
    dry_run = env_gbp_dry_run_enabled(env)
    client = GbpClient(env=env)
    bound_locs, err = _resolve_workspace_gbp_locations(ws_id, env)
    if err:
        return json.dumps({"ok": False, "provider": "gbp", "error": scrub_gbp_secret(err, client.secrets_for_scrubbing)})

    if not bound_locs:
        return json.dumps(
            {
                "ok": True,
                "provider": "gbp",
                "configured": client.is_configured,
                "dry_run": dry_run,
                "workspace_bound": False,
                "locations": [],
                "note": "No Google Business Profile location is bound to this workspace yet. Bind accounts/<id>/locations/<id> in GBP_WORKSPACE_LOCATIONS.",
            }
        )

    if not client.is_configured:
        return json.dumps(
            {
                "ok": True,
                "provider": "gbp",
                "configured": False,
                "dry_run": dry_run,
                "workspace_bound": True,
                "bound_location_names": bound_locs,
                "locations": [],
                "note": "GBP OAuth credentials are not configured yet (GBP_OAUTH_CLIENT_ID, GBP_OAUTH_CLIENT_SECRET, GBP_REFRESH_TOKEN).",
            }
        )

    locations_out: list[dict[str, Any]] = []
    errors_out: list[dict[str, str]] = []
    for loc_name in bound_locs:
        try:
            loc = await client.get_location(loc_name)
            locations_out.append(loc.to_dict())
        except GbpError as exc:
            errors_out.append(
                {
                    "location_name": loc_name,
                    "error": scrub_gbp_secret(str(exc), client.secrets_for_scrubbing),
                }
            )

    return json.dumps(
        {
            "ok": len(errors_out) == 0 or len(locations_out) > 0,
            "provider": "gbp",
            "configured": True,
            "dry_run": dry_run,
            "workspace_bound": True,
            "locations": locations_out,
            "errors": errors_out,
            "note": "Use propose_action(action_type='gbp_post', target=<location_name>, payload={summary, topic_type, cta_action, cta_url}) for human-approved GBP posts (no phone numbers, emails, or URLs in summary text).",
        }
    )


@tool(parse_docstring=True)
async def gbp_list_posts(runtime: Runtime, location_name: str = "", limit: int = 10) -> str:
    """List recent Google Business Profile Local Posts for a workspace-bound location (read-only).

    Args:
        runtime: Tool execution runtime context.
        location_name: Optional GBP resource name ('accounts/<id>/locations/<id>'). Defaults to the workspace's single bound location.
        limit: Maximum number of posts to return (1-50, default 10).
    """
    ws_id, auth_err = _require_authenticated_workspace(runtime)
    if auth_err or not ws_id:
        return auth_err or json.dumps({"ok": False, "error": "Workspace required."})

    env = os.environ
    client = GbpClient(env=env)
    loc, err = _select_bound_location(ws_id, location_name, env)
    if err or not loc:
        return json.dumps({"ok": False, "provider": "gbp", "error": err or "Location not bound."})
    if not client.is_configured:
        return json.dumps({"ok": False, "provider": "gbp", "configured": False, "location_name": loc, "error": "GBP OAuth credentials are not configured."})

    try:
        posts = await client.list_local_posts(loc, page_size=max(1, min(50, int(limit))))
    except GbpError as exc:
        return json.dumps({"ok": False, "provider": "gbp", "location_name": loc, "error": scrub_gbp_secret(str(exc), client.secrets_for_scrubbing)})

    return json.dumps({"ok": True, "provider": "gbp", "location_name": loc, "count": len(posts), "posts": posts})


@tool(parse_docstring=True)
async def gbp_list_reviews(runtime: Runtime, location_name: str = "", limit: int = 10) -> str:
    """List recent Google Business Profile customer reviews for a workspace-bound location (read-only).

    Args:
        runtime: Tool execution runtime context.
        location_name: Optional GBP resource name ('accounts/<id>/locations/<id>'). Defaults to the workspace's single bound location.
        limit: Maximum number of reviews to return (1-50, default 10).
    """
    ws_id, auth_err = _require_authenticated_workspace(runtime)
    if auth_err or not ws_id:
        return auth_err or json.dumps({"ok": False, "error": "Workspace required."})

    env = os.environ
    client = GbpClient(env=env)
    loc, err = _select_bound_location(ws_id, location_name, env)
    if err or not loc:
        return json.dumps({"ok": False, "provider": "gbp", "error": err or "Location not bound."})
    if not client.is_configured:
        return json.dumps({"ok": False, "provider": "gbp", "configured": False, "location_name": loc, "error": "GBP OAuth credentials are not configured."})

    try:
        data = await client.list_reviews(loc, page_size=max(1, min(50, int(limit))))
    except GbpError as exc:
        return json.dumps({"ok": False, "provider": "gbp", "location_name": loc, "error": scrub_gbp_secret(str(exc), client.secrets_for_scrubbing)})

    return json.dumps({"ok": True, "provider": "gbp", **data})


@tool(parse_docstring=True)
async def gbp_get_performance(runtime: Runtime, location_name: str = "", days: int = 30) -> str:
    """Fetch Google Business Profile Performance metrics (impressions, clicks, calls, directions) for a workspace-bound location (read-only).

    Args:
        runtime: Tool execution runtime context.
        location_name: Optional GBP resource name ('accounts/<id>/locations/<id>'). Defaults to the workspace's single bound location.
        days: Lookback window in days (1-90, default 30).
    """
    ws_id, auth_err = _require_authenticated_workspace(runtime)
    if auth_err or not ws_id:
        return auth_err or json.dumps({"ok": False, "error": "Workspace required."})

    env = os.environ
    client = GbpClient(env=env)
    loc, err = _select_bound_location(ws_id, location_name, env)
    if err or not loc:
        return json.dumps({"ok": False, "provider": "gbp", "error": err or "Location not bound."})
    if not client.is_configured:
        return json.dumps({"ok": False, "provider": "gbp", "configured": False, "location_name": loc, "error": "GBP OAuth credentials are not configured."})

    try:
        metrics = await client.get_daily_metrics(loc, days=max(1, min(90, int(days))))
    except GbpError as exc:
        return json.dumps({"ok": False, "provider": "gbp", "location_name": loc, "error": scrub_gbp_secret(str(exc), client.secrets_for_scrubbing)})

    return json.dumps({"ok": True, "provider": "gbp", **metrics})


async def _is_client_caller(runtime: Runtime, ws_id: str) -> bool:
    """Return True if the caller is a client contact or non-client status cannot be verified (fail closed)."""
    from deerflow.runtime.user_context import get_current_user, get_storage_context

    current = get_current_user()
    if getattr(current, "system_role", None) == "client":
        return True
    storage_ctx = get_storage_context()
    if storage_ctx is not None and storage_ctx.role == "client_contact":
        return True
    context = runtime.context if isinstance(getattr(runtime, "context", None), dict) else {}
    if context.get("system_role") == "client" or context.get("organization_role") == "client_contact":
        return True

    actor_uid = (
        (storage_ctx.actor_user_id if storage_ctx is not None and storage_ctx.actor_user_id else "")
        or (str(current.id) if current is not None and getattr(current, "id", None) else "")
        or str(context.get("actor_user_id") or context.get("user_id") or "")
    ).strip()
    if not actor_uid or not ws_id:
        return True

    try:
        from sqlalchemy import select

        from deerflow.persistence.clients.model import ClientAssignmentRow
        from deerflow.persistence.engine import get_session_factory

        factory = get_session_factory()
        if factory is None:
            # Fail closed when assignment DB is unavailable so client contacts cannot bypass authorization.
            return True
        async with factory() as session:
            found = await session.scalar(
                select(ClientAssignmentRow.client_id)
                .where(
                    ClientAssignmentRow.organization_id == ws_id,
                    ClientAssignmentRow.user_id == actor_uid,
                    ClientAssignmentRow.role == "client_contact",
                )
                .limit(1)
            )
            return found is not None
    except Exception:
        # Fail closed on any assignment-lookup failure.
        return True


@tool(parse_docstring=True)
async def fireflies_list_meetings(runtime: Runtime, limit: int = 8) -> str:
    """List recent Fireflies meeting recaps and action items scoped to the active workspace (read-only).

    Args:
        runtime: Tool execution runtime context.
        limit: Maximum number of matching calls to return (1-20, default 8).
    """
    from deerflow.integrations.fireflies import FirefliesClient, FirefliesError, scrub_fireflies_secret

    ws_id, auth_err = _require_authenticated_workspace(runtime)
    if auth_err or not ws_id:
        return auth_err or json.dumps({"ok": False, "error": "Workspace required."})
    if await _is_client_caller(runtime, ws_id):
        return json.dumps(
            {
                "ok": False,
                "provider": "fireflies",
                "error": "Workspace meeting sync is available to workspace members and staff only.",
            }
        )

    env = os.environ
    raw_cred = (env.get("FIREFLIES_API_KEY") or "").strip()
    try:
        client = FirefliesClient(env=env)
        if not client.is_configured:
            return json.dumps({"ok": False, "provider": "fireflies", "configured": False, "error": "FIREFLIES_API_KEY is not configured."})
        bound, _binding, meetings = await client.list_workspace_meetings(ws_id, env=env, limit=max(1, min(20, int(limit))))
    except FirefliesError as exc:
        return json.dumps({"ok": False, "provider": "fireflies", "error": scrub_fireflies_secret(str(exc), raw_cred)})

    if not bound:
        return json.dumps(
            {
                "ok": True,
                "provider": "fireflies",
                "configured": True,
                "workspace_bound": False,
                "meetings": [],
                "note": "Fireflies API is active, but this workspace has no FIREFLIES_WORKSPACE_BINDINGS entry yet.",
            }
        )

    out: dict[str, Any] = {
        "ok": True,
        "provider": "fireflies",
        "configured": True,
        "workspace_bound": True,
        "truncated": client.last_scan_truncated,
        "meetings": [m.to_dict() for m in meetings],
    }
    if client.last_scan_truncated:
        out["warning"] = "Reached Fireflies pagination safety limit before exhausting older transcripts; results may be incomplete."
    return json.dumps(out)


PUBLISHING_READ_TOOL_NAMES: tuple[str, ...] = (
    "buffer_list_channels",
    "gbp_list_locations",
    "gbp_list_posts",
    "gbp_list_reviews",
    "gbp_get_performance",
    "fireflies_list_meetings",
    "generate_image",
)
