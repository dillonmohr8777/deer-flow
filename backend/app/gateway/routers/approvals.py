"""Approvals inbox API: review, edit, approve or reject actions agents proposed.

Reads are owner-scoped, with same-org Composio oversight for active owners/admins.
Active staff may decide their own Composio proposals; other outbound actions
and edits retain the organization reviewer requirement. A foreign row is a 404.
Only the caller that wins the pending->approved compare-and-set runs the
adapter, so a double click or two reviewers can never send twice.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import nullcontext
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from langchain_core.tools import ToolException
from pydantic import BaseModel, Field

from app.gateway.approval_adapters import BUFFER_ADAPTER, BUFFER_POST_ACTION_TYPE, execute_approved
from app.gateway.authz import require_permission
from app.gateway.deps import get_current_user_from_request, get_pending_action_repo, record_audit_event
from app.gateway.internal_auth import get_trusted_internal_owner_user_id
from app.gateway.routers.clients import _is_active_org_admin
from deerflow.approvals import InvalidPayloadError, content_version
from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.factcheck import Evidence, check_for_filing, draft_text, verify_draft
from deerflow.integrations.buffer import BufferError, buffer_delivery
from deerflow.persistence.approvals.corrections import ClientCorrectionRepository
from deerflow.persistence.organizations.delegation import OrganizationDelegationRepository
from deerflow.persistence.organizations.model import OrganizationRow
from deerflow.persistence.organizations.resolution import active_organization_for_user
from deerflow.runtime.user_context import resolve_organization_id
from deerflow.social import ACTION_TYPE as SOCIAL_POST
from deerflow.social import live_page_url, post_unpublished_at

logger = logging.getLogger(__name__)


async def _staff_approvals_only(request: Request):
    from app.gateway.client_workspace import is_client_contact

    if await is_client_contact(await get_current_user_from_request(request)):
        raise HTTPException(403, "Staff approval access required")


router = APIRouter(prefix="/api/approvals", tags=["approvals"], dependencies=[Depends(_staff_approvals_only)])

LOOP_FILING_SCOPE = "approvals:propose"
ActionStatus = Literal["pending", "approved", "rejected", "executed", "failed"]


class ApprovalCapabilities(BaseModel):
    approve: bool = False
    reject: bool = False
    edit: bool = False
    reason: str | None = None


class ApprovalProposer(BaseModel):
    user_id: str
    display_name: str


class ApprovalWorkspace(BaseModel):
    id: str
    name: str


class ApprovalResponse(BaseModel):
    id: str
    action_type: str
    title: str
    target: str
    payload: dict[str, Any]
    original_payload: dict[str, Any]
    status: str
    thread_id: str | None = None
    run_id: str | None = None
    agent_name: str | None = None
    decided_by: str | None = None
    decided_at: str | None = None
    executed_at: str | None = None
    execution_result: dict[str, Any] | None = None
    # What that receipt proves about a Buffer post. Show this one, not ``execution_result.state``.
    delivery: str | None = None
    fact_check: dict[str, Any] | None = None
    error: str | None = None
    created_at: str
    updated_at: str
    # Send this back to approve: it says exactly which title, target and payload the reviewer was shown.
    version: str
    capabilities: ApprovalCapabilities = Field(default_factory=ApprovalCapabilities)
    proposer: ApprovalProposer | None = None
    workspace: ApprovalWorkspace | None = None
    # Server-computed link to where the action appears (social posts: the workspace page from its slug).
    # Never read from the payload, so a proposal cannot plant a link the page presents as trusted.
    destination_url: str | None = None
    # Social posts only: when the published post was taken down (ISO timestamp); the live link is suppressed then.
    taken_down_at: str | None = None


class ApprovalListResponse(BaseModel):
    approvals: list[ApprovalResponse]


class ApprovalEditRequest(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    target: str | None = Field(default=None, max_length=512)
    payload: dict[str, Any] | None = None


class ApproveRequest(BaseModel):
    version: str | None = None


class EvidenceIn(BaseModel):
    source: str = Field(max_length=255)
    text: str = Field(max_length=20_000)


class LoopFilingRequest(BaseModel):
    """A draft the Client Loop already made (Gmail/Slack/Buffer draft exists) and wants reviewed here."""

    client: str = Field(min_length=1, max_length=128)
    action_type: Literal[
        "slack_message",
        "email",
        "ad_change",
        "meta_ad_change",
        "buffer_post",
        "gbp_post",
        "gbp_review_reply",
        "gbp_photo",
        "gbp_qa_answer",
        "gbp_hours_update",
        "wordpress_draft",
        "site_preview_deploy",
        "other",
    ]
    title: str = Field(max_length=255)
    target: str = Field(max_length=512)
    payload: dict[str, Any]
    source_link: str = Field(default="", max_length=1024)
    draft_ref: dict[str, Any] | str | None = None
    thread: str | None = Field(default=None, max_length=128)
    evidence: list[EvidenceIn] = Field(default_factory=list, max_length=20)


CHANGED_DETAIL = "This action was already decided or was just edited. Reload it and try again."
STALE_DETAIL = "Nothing was approved. This was changed after you opened it. Read the new version, then approve it again."
NO_VERSION_DETAIL = "Nothing was approved. This page or app did not say which version of the post you read. Reload it, read the post, then approve it again."


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Approval not found")


async def _out(row: dict, request: Request) -> ApprovalResponse:
    out = {k: row.get(k) for k in ApprovalResponse.model_fields}
    out["version"] = content_version(row)
    out["delivery"] = buffer_delivery(row)
    if out["fact_check"]:  # stored run evidence is for re-checks only, not for the page
        out["fact_check"] = {k: v for k, v in out["fact_check"].items() if k != "evidence"}
    repo = get_pending_action_repo(request)
    actor = str((await get_current_user_from_request(request)).id)
    pending = row["status"] == "pending"
    caps = ApprovalCapabilities(reason=None if pending else "Action already decided")
    async with repo.session_factory() as session:
        workspace = await session.get(OrganizationRow, row["organization_id"])
    out["workspace"] = ApprovalWorkspace(id=workspace.id, name=workspace.name) if workspace else None
    out["destination_url"] = None
    out["taken_down_at"] = None
    if row["action_type"] == SOCIAL_POST:
        unpublished_at = await post_unpublished_at(repo.session_factory, row["organization_id"], row["id"])
        if unpublished_at is not None:
            out["taken_down_at"] = unpublished_at.isoformat()
        else:
            out["destination_url"] = await live_page_url(repo.session_factory, row["organization_id"])
    out["proposer"] = None
    if row["action_type"] == "composio_tool_call":
        own = actor == row["user_id"]
        out["proposer"] = ApprovalProposer(user_id=row["user_id"], display_name="You" if own else "Team member " + row["user_id"][:8])
        if pending:
            caps.approve = await repo.get_composio_for_approval(row["id"]) is not None
            caps.reject = caps.approve if own else await repo.get_composio_for_org(row["id"]) is not None
            if row["payload"]["server_name"] == "composio-me" and (await asyncio.to_thread(ExtensionsConfig.from_file)).composio_me.enabled:
                from app.gateway.auth_disabled import AUTH_SOURCE_SESSION

                caps.approve = caps.approve and getattr(request.state, "auth_source", None) == AUTH_SOURCE_SESSION
            caps.reason = None if caps.approve else "Only an eligible proposer or active workspace owner can approve"
    elif pending:
        reviewer = await _is_active_org_admin(actor)
        caps.approve = caps.reject = caps.edit = reviewer
        caps.reason = None if reviewer else "An active organization owner or admin must review this action"
    auth = getattr(request.state, "auth", None)
    if pending and (auth is None or not auth.has_permission("approvals", "write")):
        caps.approve = caps.reject = caps.edit = False
        caps.reason = "Approval write permission is required"
    out["capabilities"] = caps
    return ApprovalResponse(**out)


async def _require_reviewer(request: Request) -> str:
    user_id = str((await get_current_user_from_request(request)).id)
    if not await _is_active_org_admin(user_id):
        raise HTTPException(status_code=403, detail="Only an organization owner or admin can review outbound actions.")
    return user_id


async def _audit(request: Request, action: str, actor: str, action_id: str, outcome: str, details: dict | None) -> None:
    await record_audit_event(request, action=action, outcome=outcome, actor_user_id=actor, organization_id=resolve_organization_id(), target_type="pending_action", target_id=action_id, details=details)


@router.get("", response_model=ApprovalListResponse)
@require_permission("approvals", "read")
async def list_approvals(request: Request, status: ActionStatus | None = None, limit: int = Query(default=100, ge=1, le=200)) -> ApprovalListResponse:
    repo = get_pending_action_repo(request)
    own = await repo.list(status=status, limit=limit)
    oversight = await repo.list_composio_for_org(status=status, limit=limit)
    rows = sorted({r["id"]: r for r in [*own, *oversight]}.values(), key=lambda r: r["created_at"], reverse=True)[:limit]
    return ApprovalListResponse(approvals=[await _out(r, request) for r in rows])


@router.post("/propose", response_model=ApprovalResponse, status_code=201)
async def file_loop_action(body: LoopFilingRequest, request: Request) -> ApprovalResponse:
    """File a pending action for the delegation's owner. Internal delegated callers only; never sends.

    Same validation and fact check as the ``propose_action`` tool, with the caller's source text as evidence.
    The row stays pending until an owner/admin approves, edits or rejects it in the inbox.
    """
    # No route permission exists for this: the delegation itself must carry the ``approvals:propose`` scope,
    # which is not a user or PAT permission, so no browser session, PAT or other delegation can file this way.
    repo = get_pending_action_repo(request)
    delegation_id = getattr(request.state, "delegation_id", None)
    if get_trusted_internal_owner_user_id(request) is None or await OrganizationDelegationRepository(repo.session_factory).resolve_delegation_by_id(delegation_id, scope=LOOP_FILING_SCOPE) is None:
        raise HTTPException(status_code=403, detail="Only an internal caller with an approvals:propose delegation can file actions this way.")
    refusal, fact_check, _gate = check_for_filing(body.title, body.payload, [Evidence(e.source, e.text) for e in body.evidence])
    if refusal:
        raise HTTPException(status_code=422, detail=f"The draft contradicts its own sources: {refusal}.")
    payload = {**body.payload, "loop": {"client": body.client, "source_link": body.source_link, "draft_ref": body.draft_ref}}
    try:
        row = await repo.create(action_type=body.action_type, target=body.target, payload=payload, title=body.title, thread_id=body.thread, agent_name=body.client, fact_check=fact_check)
    except InvalidPayloadError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await _audit(request, "approvals.proposed", str(request.state.actor_user_id), row["id"], "success", {"action_type": body.action_type, "client": body.client})
    from deerflow.approvals.autonomy import maybe_auto_execute_proposal

    settled, auto_ran = await maybe_auto_execute_proposal(
        repo,
        row,
        organization_id=resolve_organization_id(),
        fact_check_gate=_gate,
        executor=execute_approved,
    )
    if auto_ran:
        await _audit(
            request,
            "approvals.autopilot_executed",
            str(settled.get("decided_by") or "autopilot"),
            row["id"],
            "success" if settled.get("status") != "failed" else "failure",
            {"action_type": body.action_type, "status": settled.get("status"), "error": settled.get("error")},
        )
        row = settled
    return await _out(row, request)


@router.get("/{action_id}", response_model=ApprovalResponse)
@require_permission("approvals", "read")
async def get_approval(action_id: str, request: Request) -> ApprovalResponse:
    repo = get_pending_action_repo(request)
    row = await repo.get(action_id) or await repo.get_composio_for_org(action_id)
    if row is None:
        raise _not_found()
    return await _out(row, request)


@router.patch("/{action_id}", response_model=ApprovalResponse)
@require_permission("approvals", "write")
async def edit_approval(action_id: str, body: ApprovalEditRequest, request: Request) -> ApprovalResponse:
    await _require_reviewer(request)
    repo = get_pending_action_repo(request)
    current = await repo.get(action_id)
    if current is None:
        raise _not_found()
    if current["action_type"] == "composio_tool_call":
        raise HTTPException(422, "Composio actions are immutable")
    try:
        row = await repo.edit(action_id, title=body.title, target=body.target, payload=body.payload)
    except InvalidPayloadError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if row is None:
        raise HTTPException(status_code=409, detail=CHANGED_DETAIL)
    return await _out(row, request)


def _recheck_if_edited(row: dict) -> dict | None:
    """Fact-check an edited payload before it is approved: contradicted refuses, unsupported updates the stored flag.

    Returns the fact check to save together with the approval.
    """
    if row["payload"] == row["original_payload"]:
        return row.get("fact_check")
    stored = row.get("fact_check") or {}
    evidence = [Evidence(str(e.get("source", "")), str(e.get("text", ""))) for e in stored.get("evidence", []) if isinstance(e, dict)]
    report = verify_draft(draft_text(row["title"], row["payload"]), evidence)
    if report.blocked:
        bad = [c for c in report.to_dict()["claims"] if c["verdict"] == "contradicted"]
        raise HTTPException(status_code=422, detail="The edited text contradicts evidence from the original run: " + "; ".join(f'"{c["text"]}" ({c["reason"]})' for c in bad) + ". Fix or remove those claims, then approve again.")
    return {**report.to_dict(), "evidence": stored.get("evidence", [])} if report.claims else None


async def _record_correction(repo, approved: dict, reviewer: str) -> None:
    """Keep what the reviewer changed so later drafts for this client learn from it. Never blocks the approval."""
    try:
        await ClientCorrectionRepository(repo.session_factory).record_for_approval(approved, approver=reviewer)
    except Exception:
        logger.warning("could not record client correction for %s", approved.get("id"), exc_info=True)


@router.post("/{action_id}/approve", response_model=ApprovalResponse)
@require_permission("approvals", "write")
async def approve_action(action_id: str, request: Request, body: ApproveRequest | None = None) -> ApprovalResponse:
    """Approve what the reviewer was shown, and only that.

    ``version`` is the one the reviewer's screen got with the content. A Buffer post needs it. Other action types may
    leave it out, as older callers do, but one that is sent must match. Composio calls cannot be edited, so it adds nothing there.
    """
    repo = get_pending_action_repo(request)
    current = await repo.get(action_id) or await repo.get_composio_for_org(action_id)
    if current is None:
        raise _not_found()
    if current["action_type"] == "composio_tool_call":
        from deerflow.mcp.composio_approval_authority import bind_composio_authority, prepare_composio_authority

        reviewer = str((await get_current_user_from_request(request)).id)
        if current["user_id"] != reviewer:
            async with repo.session_factory() as session:
                organization = await active_organization_for_user(session, reviewer, resolve_organization_id())
            if organization is None or organization.role != "owner":
                raise HTTPException(403, "Only the active workspace owner can approve another member's Composio action")
        origin = nullcontext()
        if current["payload"]["server_name"] == "composio-me" and (await asyncio.to_thread(ExtensionsConfig.from_file)).composio_me.enabled:
            from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
            from deerflow.mcp.composio_sessions import composio_approval_origin

            if getattr(request.state, "auth_source", None) != AUTH_SOURCE_SESSION:
                raise HTTPException(403, "Composio sessions require an authenticated browser session")
            origin = composio_approval_origin(reviewer, resolve_organization_id())
        with origin:
            current = await repo.get_composio_for_approval(action_id)
            if current is None:
                raise _not_found()
            if current["status"] != "pending":
                raise HTTPException(409, "This action was already decided")
            try:
                authority = await prepare_composio_authority(current, repo)
            except ToolException:
                raise HTTPException(409, "The proposing actor or their Composio connection is unavailable") from None
            approved = await repo.decide_composio(action_id, approve=True)
            if approved is None:
                raise HTTPException(409, "This action was already decided")
            details = {"decided_by": authority.decider, "proposer_user_id": authority.proposer, "organization_id": authority.organization, "action_id": action_id}
            await _audit(request, "approvals.approved", authority.decider, action_id, "success", details)
            with bind_composio_authority(authority):
                outcome = await execute_approved(approved)
            settled = await repo.record_composio_outcome(action_id, status=outcome.status, result=outcome.detail, error=outcome.error)
            await _audit(request, "approvals.executed", authority.decider, action_id, "success" if outcome.status != "failed" else "failure", {**details, "status": outcome.status, "error": outcome.error})
            return await _out(settled or {**approved, "execution_result": {"state": "outcome_unknown"}, "error": "Composio outcome could not be settled; reconcile before any new proposal"}, request)
    reviewer = await _require_reviewer(request)
    if current["status"] != "pending":
        raise HTTPException(status_code=409, detail=CHANGED_DETAIL)
    read = body.version if body else None
    if not read and current["action_type"] == BUFFER_POST_ACTION_TYPE:
        raise HTTPException(status_code=409, detail=NO_VERSION_DETAIL)
    if read and read != content_version(current):
        raise HTTPException(status_code=409, detail=STALE_DETAIL)
    approved = await repo.decide(action_id, approve=True, decided_by=reviewer, version=content_version(current), fact_check=_recheck_if_edited(current))
    if approved is None:
        raise HTTPException(status_code=409, detail=CHANGED_DETAIL)
    await _audit(request, "approvals.approved", reviewer, action_id, "success", {"action_type": approved["action_type"], "target": approved["target"]})
    await _record_correction(repo, approved, reviewer)
    outcome = await execute_approved(approved)
    settled = await repo.record_outcome(action_id, status=outcome.status, result=outcome.detail, error=outcome.error)
    await _audit(request, "approvals.executed", reviewer, action_id, "success" if outcome.status != "failed" else "failure", {"status": outcome.status, "error": outcome.error})
    return await _out(settled or approved, request)


@router.post("/{action_id}/check-buffer", response_model=ApprovalResponse)
@require_permission("approvals", "write")
async def check_buffer_post(action_id: str, request: Request) -> ApprovalResponse:
    """Read a Buffer post back and record what Buffer says now. Publishes nothing."""
    reviewer = await _require_reviewer(request)
    repo = get_pending_action_repo(request)
    conflict = False
    for _ in range(3):
        row = await repo.get(action_id)
        if row is None:
            raise _not_found()
        if row["action_type"] != BUFFER_POST_ACTION_TYPE or row["status"] not in {"executed", "failed"} or not (row.get("execution_result") or {}).get("post_id"):
            raise HTTPException(status_code=409, detail="There is no Buffer post to check for this action")
        try:
            outcome = await BUFFER_ADAPTER.read_back(row)
        except InvalidPayloadError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except BufferError as exc:
            logger.warning("Buffer read-back failed for %s: %s", action_id, type(exc).__name__)
            if conflict:
                raise HTTPException(status_code=502, detail="Buffer gave two different answers about this post and then stopped answering, so its status is not known. Try again.") from exc
            raise HTTPException(status_code=502, detail=f"Buffer did not answer. The status shown has not changed since {row['updated_at'][:16].replace('T', ' ')} UTC. Try again.") from exc
        settled = await repo.record_buffer_read_back(action_id, status=outcome.status, result=outcome.detail, error=outcome.error, seen=row["updated_at"])
        if settled is not None:
            break
        # Another check saved its answer while this one was waiting, and either could be the older one. If they
        # disagree, show that first, because the next answer may never come. Then ask again: that one is newer than both.
        if await repo.mark_buffer_conflict(action_id, answer=outcome.detail, error=outcome.error):
            conflict = True
            await _audit(request, "approvals.buffer_checked", reviewer, action_id, "failure", {"status": "executed", "state": "unknown"})
    else:
        raise HTTPException(status_code=409, detail="Someone else is checking this post at the same time. Reload it, then check it again.")
    await _audit(request, "approvals.buffer_checked", reviewer, action_id, "success" if outcome.status != "failed" else "failure", {"status": outcome.status, "state": outcome.detail.get("state")})
    return await _out(settled, request)


@router.post("/{action_id}/reject", response_model=ApprovalResponse)
@require_permission("approvals", "write")
async def reject_action(action_id: str, request: Request) -> ApprovalResponse:
    repo = get_pending_action_repo(request)
    own = await repo.get(action_id)
    if own is not None and own["action_type"] == "composio_tool_call":
        reviewer = str((await get_current_user_from_request(request)).id)
        rejected = await repo.decide_composio(action_id, approve=False)
    else:
        reviewer = await _require_reviewer(request)
        current = own or await repo.get_composio_for_org(action_id)
        if current is None:
            raise _not_found()
        rejected = await repo.decide(action_id, approve=False, decided_by=reviewer) if own is not None else await repo.reject_composio_for_org(action_id)
    if own is None and rejected is None and await repo.get_composio_for_org(action_id) is None:
        raise _not_found()
    if rejected is None:
        raise HTTPException(status_code=409, detail="This action was already decided")
    details = {"decided_by": reviewer, "proposer_user_id": rejected["user_id"], "organization_id": rejected["organization_id"], "action_id": action_id} if rejected["action_type"] == "composio_tool_call" else None
    await _audit(request, "approvals.rejected", reviewer, action_id, "success", details)
    return await _out(rejected, request)
