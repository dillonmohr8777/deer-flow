"""Staff-only weekly client update drafts. Nothing here sends anything.

Every endpoint is limited to the workspace's owners/admins and the client's
assigned account manager (``require_staff_client``). The engagement snapshot
comes only from the engagement store, never from the request body.

- ``preview`` builds the note, sections and promise check and saves nothing.
- ``portal-draft`` saves the note through the existing client portal draft path
  (internal draft message plus a ``portal_publish`` approval). The update thread
  stays invisible to client accounts until an owner/admin approves the publish.
- ``email-approval`` files a pending ``email`` action addressed to the client's
  contact. Only an owner/admin approving it in the approvals inbox can send it.

A held draft (a promise due this week without evidence) is refused with 409
unless the account manager supplies an override note, which is stored with the
draft and audited.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import logging
import uuid
from dataclasses import replace
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.gateway.client_context import require_staff_client
from app.gateway.deps import audit_actor_id, get_current_user_from_request, get_pending_action_repo, record_audit_event
from app.gateway.no_phi import organization_is_no_phi
from app.gateway.routers import client_portal
from app.gateway.weekly_update import WeeklyUpdateDraft, build_weekly_update, engagement_service, polish_note
from deerflow.approvals import InvalidPayloadError
from deerflow.factcheck import Evidence, check_for_filing
from deerflow.persistence.approvals.model import PendingActionRow
from deerflow.persistence.board.model import BoardMessageRow, BoardPortalRow, BoardThreadRow
from deerflow.persistence.clients.model import ClientAssignmentRow, ClientRow
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.user_context import get_effective_user_id, resolve_organization_id

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/weekly-updates", tags=["weekly-updates"])

# Portal rows for agency-started updates use this fixed actor so one update thread
# exists per workspace, client and week no matter which staff member drafts it.
UPDATE_ACTOR = "weekly-update"
AGENT_NAME = "weekly-update"
MAX_EVIDENCE_CHARS = 16000


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UpdateRequest(_Closed):
    week: int = Field(ge=1, le=260)
    dashboard_url: str | None = Field(default=None, max_length=2048)
    override_note: str | None = Field(default=None, max_length=2000)
    polish: bool = False


class EmailRequest(UpdateRequest):
    contact_user_id: str | None = Field(default=None, min_length=1, max_length=64)


def _missing():
    return HTTPException(404, "Client not found")


async def _staff(request: Request, client_id: str) -> tuple[str, str]:
    user = await get_current_user_from_request(request)
    org = resolve_organization_id()
    if not org:
        raise HTTPException(403, "Active workspace membership required")
    await require_staff_client(actor_id=str(user.id), organization_id=org, client_id=client_id)
    return str(user.id), org


def _engagement_service():
    """WP1's engagement store, imported lazily so this router works before it ships."""
    return engagement_service()


async def _load_snapshot(client_id: str) -> dict:
    service = _engagement_service()
    if service is None:
        raise HTTPException(503, "Engagement records are not available on this server yet")
    snapshot = service(client_id)
    if inspect.isawaitable(snapshot):
        snapshot = await snapshot
    if snapshot is None:
        raise HTTPException(404, "No engagement record for this client")
    if hasattr(snapshot, "model_dump"):
        snapshot = snapshot.model_dump(mode="json")
    if not isinstance(snapshot, dict) or snapshot.get("client_id") != client_id:
        raise HTTPException(409, "Engagement record does not match this client")
    return snapshot


def _polish_model():
    """The default configured chat model; None when unavailable (the template note is kept)."""
    try:
        from deerflow.models.factory import create_chat_model

        return create_chat_model(thinking_enabled=False)
    except Exception:
        logger.warning("weekly update polish model unavailable; using the template note", exc_info=True)
        return None


async def _polish_allowed(org: str, client_id: str) -> bool:
    """Client text never goes to a model for a no-PHI workspace or client (a missing client row counts as flagged)."""
    if await organization_is_no_phi(org):
        return False
    async with client_portal._sf()() as session:
        flag = await session.scalar(select(ClientRow.no_phi).where(ClientRow.id == client_id))
    return flag is not None and not bool(flag)


async def _draft(client_id: str, week: int, dashboard_url: str | None, polish: bool, org: str) -> tuple[dict, WeeklyUpdateDraft]:
    snapshot = await _load_snapshot(client_id)
    try:
        draft = build_weekly_update(snapshot, week, dashboard_url)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if polish:
        if await _polish_allowed(org, client_id):
            draft = await polish_note(draft, _polish_model())
        else:
            draft = replace(draft, warnings=(*draft.warnings, "Model polish was skipped because this client or workspace is flagged no-PHI."))
    return snapshot, draft


def _require_submittable(draft: WeeklyUpdateDraft, override_note: str | None) -> str | None:
    note = (override_note or "").strip() or None
    if not draft.can_submit(note):
        raise HTTPException(409, {"message": "This update is held. Fix the engagement record or add an override note.", "hold_reasons": list(draft.hold_reasons)})
    return note if draft.held else None


async def _audit_override(request, *, org, client_id, week, draft, override, target_type, target_id):
    if override is None:
        return
    await record_audit_event(
        request,
        action="weekly_update.hold_overridden",
        outcome="success",
        actor_user_id=audit_actor_id(request),
        organization_id=org,
        target_type=target_type,
        target_id=target_id,
        details={"client_id": client_id, "week": week, "hold_reasons": list(draft.hold_reasons), "override_note": override},
    )


@router.get("/{client_id}/preview")
async def preview(client_id: str, request: Request, week: int = Query(ge=1, le=260), dashboard_url: str | None = Query(default=None, max_length=2048), polish: bool = False):
    _, org = await _staff(request, client_id)
    _, draft = await _draft(client_id, week, dashboard_url, polish, org)
    return {**draft.to_dict(), "can_submit": draft.can_submit(), "fingerprint": draft.fingerprint()}


def _update_key(client_id: str, week: int) -> str:
    # ':' is outside compose()'s submission_key pattern, so clients cannot claim this namespace.
    return f"{client_portal.AGENCY_UPDATE_KEY_PREFIX}{hashlib.sha256(client_id.encode()).hexdigest()[:16]}:w{week}"


async def _update_thread(*, org: str, actor: str, client_id: str, week: int, subject: str) -> tuple[BoardThreadRow, BoardPortalRow]:
    key = _update_key(client_id, week)
    stmt = (
        select(BoardThreadRow, BoardPortalRow)
        .join(BoardPortalRow, BoardPortalRow.thread_id == BoardThreadRow.id)
        .where(BoardPortalRow.organization_id == org, BoardPortalRow.actor_id == UPDATE_ACTOR, BoardPortalRow.submission_key == key, BoardThreadRow.organization_id == org)
    )
    sf = client_portal._sf()
    async with sf() as session:
        row = (await session.execute(stmt)).first()
    if row is None:
        now = datetime.now(UTC)
        thread_id = uuid.uuid4().hex
        try:
            async with sf() as session, session.begin():
                session.add(BoardThreadRow(id=thread_id, organization_id=org, client_id=client_id, kind="ticket", status="new", subject=subject, created_by_user_id=actor, created_at=now, updated_at=now))
                session.add(BoardPortalRow(thread_id=thread_id, organization_id=org, actor_id=UPDATE_ACTOR, submission_key=key, submission_hash=client_portal._hash({"client_id": client_id, "week": week}), revision=0))
        except IntegrityError:
            pass  # A concurrent request reserved it first; read the winner below.
        async with sf() as session:
            row = (await session.execute(stmt)).first()
    if row is None or row[0].client_id != client_id:
        raise HTTPException(409, "Weekly update thread could not be reserved; retry")
    return row[0], row[1]


@router.post("/{client_id}/portal-draft")
async def portal_draft(client_id: str, body: UpdateRequest, request: Request):
    actor, org = await _staff(request, client_id)
    _, draft = await _draft(client_id, body.week, body.dashboard_url, body.polish, org)
    override = _require_submittable(draft, body.override_note)
    thread, portal = await _update_thread(org=org, actor=actor, client_id=client_id, week=body.week, subject=draft.subject)
    if portal.published_id:
        raise HTTPException(409, "This week's update is already published to the client portal")
    attachment = client_portal.Attachment(name=f"week-{body.week}-details.md", content=draft.details_markdown)
    sf = client_portal._sf()
    async with sf() as session:
        current = await session.get(BoardMessageRow, portal.draft_id) if portal.draft_id else None
        approval = await session.scalar(select(PendingActionRow.status).where(PendingActionRow.id == portal.approval_id)) if portal.approval_id else None
    expected = [{**attachment.model_dump(), "sha256": hashlib.sha256(attachment.content.encode()).hexdigest()}]
    # Re-saving an identical pending draft would only churn revisions; overrides always re-save so the note is kept.
    unchanged = current is not None and current.body == draft.note and (current.attachments or []) == expected and approval == "pending" and override is None
    if not unchanged:
        await client_portal.save_draft(thread.id, client_portal.Draft(expected_revision=portal.revision, body=draft.note, attachments=[attachment]), request)
        review = draft.review_markdown + (f"\nOverride note from the account manager: {override}\n" if override else "")
        async with sf() as session, session.begin():
            session.add(BoardMessageRow(id=uuid.uuid4().hex, thread_id=thread.id, author_kind="owner", author_user_id=actor, body=review[:12000], visibility="internal", attachments=[], created_at=datetime.now(UTC)))
        await record_audit_event(
            request,
            action="weekly_update.portal_draft.saved",
            outcome="success",
            actor_user_id=audit_actor_id(request),
            organization_id=org,
            target_type="client_portal_thread",
            target_id=thread.id,
            details={"client_id": client_id, "week": body.week, "held": draft.held, "overridden": override is not None, "fingerprint": draft.fingerprint()},
        )
        await _audit_override(request, org=org, client_id=client_id, week=body.week, draft=draft, override=override, target_type="client_portal_thread", target_id=thread.id)
    detail = await client_portal.detail(thread.id, request)
    return {"thread_id": thread.id, "approval_id": detail.get("approval_id"), "state": detail.get("state"), "unchanged": unchanged, "draft": draft.to_dict(), "portal": detail}


async def _contact(client_id: str, contact_user_id: str | None) -> tuple[str, str]:
    sf = client_portal._sf()
    async with sf() as session:
        rows = (
            await session.execute(
                select(UserRow.id, UserRow.email)
                .join(ClientAssignmentRow, ClientAssignmentRow.user_id == UserRow.id)
                .where(ClientAssignmentRow.client_id == client_id, ClientAssignmentRow.role == "client_contact", UserRow.disabled_at.is_(None))
                .order_by(UserRow.id)
            )
        ).all()
    contacts = [(row.id, row.email) for row in rows if isinstance(row.email, str) and "@" in row.email]
    if contact_user_id is not None:
        contacts = [c for c in contacts if c[0] == contact_user_id]
        if not contacts:
            raise HTTPException(422, "Choose one of this client's active contacts")
    if not contacts:
        raise HTTPException(422, "This client has no active contact with an email address")
    if len(contacts) > 1:
        raise HTTPException(422, {"message": "This client has more than one contact; choose one", "contact_user_ids": [c[0] for c in contacts]})
    return contacts[0]


@router.post("/{client_id}/email-approval", status_code=201)
async def email_approval(client_id: str, body: EmailRequest, request: Request):
    _, org = await _staff(request, client_id)
    snapshot, draft = await _draft(client_id, body.week, body.dashboard_url, body.polish, org)
    override = _require_submittable(draft, body.override_note)
    contact_id, email = await _contact(client_id, body.contact_user_id)
    title = f"Weekly update for {client_id}, week {body.week}"
    payload = {
        "subject": draft.subject,
        "body": draft.note,
        "weekly_update": {
            "client_id": client_id,
            "week": body.week,
            "held": draft.held,
            "hold_reasons": list(draft.hold_reasons),
            "override_note": override,
            "promise_check": [{"promise_id": c.promise_id, "status": c.status, "evidence": c.evidence} for c in draft.promise_check],
            "fingerprint": draft.fingerprint(),
            "recipient_user_id": contact_id,
        },
    }
    evidence = [Evidence("engagement", json.dumps(snapshot, sort_keys=True, ensure_ascii=False, default=str)[:MAX_EVIDENCE_CHARS]), Evidence("weekly_update_details", draft.details_markdown)]
    refusal, fact_check, _gate = check_for_filing(title, payload, evidence)
    if refusal:
        raise HTTPException(422, f"The draft contradicts the engagement record: {refusal}.")
    storage_user = get_effective_user_id()
    action_id = hashlib.sha256(json.dumps([org, storage_user, email, payload], sort_keys=True, default=str).encode()).hexdigest()[:32]
    repo = get_pending_action_repo(request)
    try:
        row = await repo.create(action_type="email", target=email, payload=payload, title=title, agent_name=AGENT_NAME, fact_check=fact_check, user_id=storage_user, organization_id=org, action_id=action_id)
    except InvalidPayloadError as exc:
        raise HTTPException(422, str(exc)) from exc
    if row["status"] != "pending":
        raise HTTPException(409, f"This exact update was already {row['status']} in the approvals inbox")
    now = datetime.now(UTC)
    sf = client_portal._sf()
    async with sf() as session, session.begin():
        older = (
            (
                await session.execute(
                    select(PendingActionRow).where(
                        PendingActionRow.organization_id == org, PendingActionRow.action_type == "email", PendingActionRow.status == "pending", PendingActionRow.agent_name == AGENT_NAME, PendingActionRow.id != row["id"]
                    )
                )
            )
            .scalars()
            .all()
        )
        stale = [r.id for r in older if isinstance(r.payload, dict) and (r.payload.get("weekly_update") or {}).get("client_id") == client_id and (r.payload.get("weekly_update") or {}).get("week") == body.week]
        if stale:
            await session.execute(update(PendingActionRow).where(PendingActionRow.id.in_(stale), PendingActionRow.status == "pending").values(status="rejected", error="Superseded by a newer weekly update", updated_at=now))
    await record_audit_event(
        request,
        action="weekly_update.email_approval.created",
        outcome="success",
        actor_user_id=audit_actor_id(request),
        organization_id=org,
        target_type="pending_action",
        target_id=row["id"],
        details={"client_id": client_id, "week": body.week, "held": draft.held, "overridden": override is not None, "superseded": stale, "recipient_user_id": contact_id},
    )
    await _audit_override(request, org=org, client_id=client_id, week=body.week, draft=draft, override=override, target_type="pending_action", target_id=row["id"])
    return {"approval_id": row["id"], "status": row["status"], "recipient_user_id": contact_id, "superseded": stale, "draft": draft.to_dict()}
