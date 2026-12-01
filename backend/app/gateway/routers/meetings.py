"""Workspace-scoped Fireflies meeting recaps router (/api/meetings/*).

Strictly scoped to the caller's active workspace (``resolve_organization_id()``)
and blocked for external ``client`` contacts (HTTP 403).
"""

from __future__ import annotations

import os

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.gateway.client_boundary import CLIENT_ROLE
from app.gateway.deps import get_current_user_from_request
from deerflow.integrations.fireflies import (
    FirefliesClient,
    FirefliesError,
    parse_workspace_bindings,
    scrub_fireflies_secret,
)
from deerflow.runtime.user_context import resolve_organization_id


async def _staff_meetings_only(request: Request) -> None:
    from app.gateway.client_workspace import is_client_contact

    user = await get_current_user_from_request(request)
    if getattr(user, "system_role", None) == CLIENT_ROLE or await is_client_contact(user):
        raise HTTPException(403, "Workspace meeting sync is available to workspace members and staff only")


router = APIRouter(
    prefix="/api/meetings",
    tags=["meetings"],
    dependencies=[Depends(_staff_meetings_only)],
)


class FirefliesMeetingItem(BaseModel):
    id: str
    title: str
    date_iso: str | None = None
    duration_minutes: int | None = None
    transcript_url: str | None = None
    participants: list[str] = Field(default_factory=list)
    short_summary: str = ""
    action_items: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    cal_id: str | None = None
    channel_ids: list[str] = Field(default_factory=list)


class FirefliesMeetingsResponse(BaseModel):
    workspace_id: str
    configured: bool
    reachable: bool
    workspace_bound: bool
    truncated: bool = False
    meetings: list[FirefliesMeetingItem] = Field(default_factory=list)
    error: str | None = None


def _get_fireflies_client() -> FirefliesClient:
    return FirefliesClient(env=os.environ)


async def get_fireflies_meetings(
    request: Request,
    limit: int = Query(default=10, ge=1, le=25),
) -> FirefliesMeetingsResponse:
    """Return Fireflies meeting recaps & action items scoped to the active workspace."""
    await get_current_user_from_request(request)
    ws_id = (resolve_organization_id() or "").strip()
    if not ws_id:
        raise HTTPException(400, "No active workspace selected")
    expected_ws = (request.headers.get("X-Workspace-Id") or "").strip()
    if expected_ws and expected_ws != ws_id:
        raise HTTPException(409, "Active workspace changed; reload meetings")

    raw_cred = (os.environ.get("FIREFLIES_API_KEY") or "").strip()
    try:
        client = _get_fireflies_client()
    except FirefliesError as exc:
        return FirefliesMeetingsResponse(
            workspace_id=ws_id,
            configured=bool(raw_cred),
            reachable=False,
            workspace_bound=False,
            error=scrub_fireflies_secret(str(exc), raw_cred),
        )
    cred = client.cred_for_scrubbing

    try:
        bindings = parse_workspace_bindings(os.environ)
    except FirefliesError as exc:
        return FirefliesMeetingsResponse(
            workspace_id=ws_id,
            configured=client.is_configured,
            reachable=False,
            workspace_bound=False,
            error=scrub_fireflies_secret(str(exc), cred),
        )

    binding = bindings.get(ws_id)
    if not client.is_configured:
        return FirefliesMeetingsResponse(
            workspace_id=ws_id,
            configured=False,
            reachable=False,
            workspace_bound=bool(binding and not binding.is_empty),
        )

    if binding is None or binding.is_empty:
        return FirefliesMeetingsResponse(
            workspace_id=ws_id,
            configured=True,
            reachable=True,
            workspace_bound=False,
        )

    try:
        _bound, _matched_binding, meetings = await client.list_workspace_meetings(ws_id, env=os.environ, limit=limit)
    except FirefliesError as exc:
        return FirefliesMeetingsResponse(
            workspace_id=ws_id,
            configured=True,
            reachable=False,
            workspace_bound=True,
            error=scrub_fireflies_secret(str(exc), cred),
        )

    return FirefliesMeetingsResponse(
        workspace_id=ws_id,
        configured=True,
        reachable=True,
        workspace_bound=True,
        truncated=client.last_scan_truncated,
        meetings=[FirefliesMeetingItem(**m.to_dict()) for m in meetings],
        error=(
            "Reached Fireflies pagination safety limit before exhausting older transcripts; results may be incomplete."
            if client.last_scan_truncated
            else None
        ),
    )


router.add_api_route("/fireflies", get_fireflies_meetings, methods=["GET"], response_model=FirefliesMeetingsResponse)
