"""Client engagement record API (``/api/engagements``).

Staff only: an owner or admin of the client's workspace, or that client's
assigned ``account_manager`` or ``contributor``. ``client_contact`` users and
the ``client`` system role get 403; anything else looks like a missing client
(404). The client role never reaches this router anyway: it is not on the
default-deny allowlist in ``client_boundary.py``.

Every write validates the whole snapshot against
``deerflow.persistence.engagements.schema.EngagementSnapshot`` and records an
``engagement.<op>`` audit event. Nothing here sends anything to a client.
Model-assisted steps run only with ``use_model: true`` and fall back to the
deterministic logic when the model fails or the client is flagged ``no_phi``.
"""

from __future__ import annotations

import logging
import os
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.gateway.authz import require_permission
from app.gateway.deps import get_current_user_from_request, record_audit_event
from app.gateway.no_phi import organization_is_no_phi
from deerflow.integrations.fireflies import FirefliesClient, FirefliesError, matches_workspace_binding, parse_workspace_bindings, scrub_fireflies_secret
from deerflow.persistence.engagements import planning
from deerflow.persistence.engagements import service as svc
from deerflow.persistence.engagements.schema import NextCall, RecordKey, SignedScope, Week, WorkLogEntry
from deerflow.runtime.user_context import resolve_organization_id

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/engagements", tags=["engagements"])

REVISION_HEADER = "X-Engagement-Revision"


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class KickoffBody(_Body):
    reference: str | None = Field(default=None, max_length=200)
    held_at: str | None = None
    account_manager: str | None = Field(default=None, max_length=200)
    objective: str | None = Field(default=None, max_length=2000)
    notes: str | None = Field(default=None, max_length=60000)
    expected_lead_events: list[str] | None = None
    dependencies: list[str] | None = None
    out_of_scope_requests: list[str] | None = None


class LinksBody(_Body):
    dashboard_url: str | None = None
    next_call: NextCall | None = None


class QuestionsBody(_Body):
    use_model: bool = False
    save: bool = True


class AnswerItem(_Body):
    question_id: RecordKey
    answer: str | None = Field(default=None, max_length=4000)


class AnswersBody(_Body):
    answers: list[AnswerItem] = Field(min_length=1, max_length=40)


class NotesBody(_Body):
    text: str = Field(min_length=1, max_length=20000)


class FirefliesImportBody(_Body):
    transcript_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")


class CommitmentItem(_Body):
    text: str = Field(min_length=1, max_length=1000)
    week: Week | None = None
    deliverable_id: RecordKey | None = None


class DeriveBody(_Body):
    use_model: bool = False
    commitments: list[CommitmentItem] = Field(default_factory=list, max_length=40)
    weeks: Week | None = None


class PlanBody(_Body):
    start_date: date | None = None
    weeks: Week | None = None


class PromiseStatusBody(_Body):
    status: Literal["open", "kept", "at_risk", "missed"]
    evidence: str | None = Field(default=None, max_length=2000)


class ProposedItem(_Body):
    title: str = Field(min_length=1, max_length=500)
    deliverable_id: str | None = Field(default=None, max_length=64)


class PlanCheckBody(_Body):
    proposed_items: list[ProposedItem] = Field(default_factory=list, max_length=60)


def _get_fireflies_client() -> FirefliesClient:
    return FirefliesClient(env=os.environ)


async def _run_model(system: str, user: str) -> str:
    return await svc.default_model(system, user)


async def _model_for(use_model: bool):
    """The model callable when the caller asked for it and the workspace is not flagged no-PHI.

    The service also refuses for a flagged client row; this covers the workspace-level flags
    (its own row, its bound client, or the configured slugs), failing closed on a slow lookup.
    """
    if not use_model or await organization_is_no_phi(resolve_organization_id()):
        return None
    return _run_model


def _if_match(request: Request) -> int | None:
    """The revision the caller last read (``If-Match``), or ``None`` to write against the latest."""
    raw = (request.headers.get("If-Match") or "").strip()
    if not raw or raw == "*":
        return None
    token = (raw[2:] if raw.startswith("W/") else raw).strip().strip('"')
    if not token.isdigit():
        raise HTTPException(400, f"If-Match must be the {REVISION_HEADER} value")
    return int(token)


def _http(exc: svc.EngagementError) -> HTTPException:
    return HTTPException(exc.status_code, str(exc) or "Engagement request failed")


async def _client(request: Request, client_id: str) -> tuple[svc.EngagementClient, str]:
    user = await get_current_user_from_request(request)
    actor_id = str(user.id)
    if getattr(user, "system_role", None) == svc.CLIENT_SYSTEM_ROLE:
        raise HTTPException(403, "Engagement records are staff only")
    try:
        client = await svc.authorize_engagement(actor_id=actor_id, organization_id=resolve_organization_id(), client_id=client_id)
    except svc.EngagementError as exc:
        raise _http(exc) from None
    return client, actor_id


async def _write(request: Request, response: Response, client: svc.EngagementClient, actor_id: str, op: str, call, **details: Any) -> dict:
    try:
        snapshot, revision = await call
    except svc.EngagementError as exc:
        raise _http(exc) from None
    response.headers[REVISION_HEADER] = str(revision)
    await record_audit_event(request, action=f"engagement.{op}", outcome="success", actor_user_id=actor_id, target_type="client", target_id=client.id, details={"revision": revision, **details})
    return snapshot


async def _current(client: svc.EngagementClient) -> tuple[dict, int]:
    try:
        found = await svc.read_engagement(client)
    except svc.EngagementError as exc:
        raise _http(exc) from None
    if found is None:
        raise HTTPException(404, "No engagement yet: save the signed scope first")
    return found


@router.get("/{client_id}")
@require_permission("clients", "read")
async def get_engagement(client_id: str, request: Request, response: Response) -> dict:
    """The engagement snapshot, exactly the ``EngagementSnapshot`` JSON."""
    client, _actor = await _client(request, client_id)
    snapshot, revision = await _current(client)
    response.headers[REVISION_HEADER] = str(revision)
    return snapshot


@router.put("/{client_id}/scope")
@require_permission("clients", "write")
async def put_scope(client_id: str, body: SignedScope, request: Request, response: Response) -> dict:
    """Create the engagement or replace its signed scope (deliverables tied to clauses)."""
    client, actor_id = await _client(request, client_id)
    scope = body.model_dump(mode="json")
    return await _write(
        request, response, client, actor_id, "scope", svc.upsert_signed_scope(client, actor_id=actor_id, expected_revision=_if_match(request), signed_scope=scope), deliverables=len(scope["deliverables"]), signed=scope["signed"]
    )


@router.patch("/{client_id}")
@require_permission("clients", "write")
async def patch_links(client_id: str, body: LinksBody, request: Request, response: Response) -> dict:
    """Set ``dashboard_url`` and/or ``next_call``."""
    client, actor_id = await _client(request, client_id)
    changes = body.model_dump(mode="json", exclude_unset=True)
    if "next_call" in changes and changes["next_call"] is None:
        changes["next_call"] = NextCall().model_dump(mode="json")
    return await _write(request, response, client, actor_id, "links", svc.update_links(client, actor_id=actor_id, expected_revision=_if_match(request), changes=changes), fields=sorted(changes))


@router.put("/{client_id}/kickoff")
@require_permission("clients", "write")
async def put_kickoff(client_id: str, body: KickoffBody, request: Request, response: Response) -> dict:
    """Record the kickoff: objective, notes, lead events, dependencies, out-of-scope requests."""
    client, actor_id = await _client(request, client_id)
    kickoff = {k: v for k, v in body.model_dump(mode="json", exclude_unset=True).items() if v is not None or k == "held_at"}
    return await _write(request, response, client, actor_id, "kickoff", svc.record_kickoff(client, actor_id=actor_id, expected_revision=_if_match(request), kickoff=kickoff), fields=sorted(kickoff))


@router.post("/{client_id}/kickoff/questions")
@require_permission("clients", "write")
async def post_questions(client_id: str, body: QuestionsBody, request: Request, response: Response) -> dict:
    """Generate the client-specific kickoff question list (saved unless ``save`` is false)."""
    client, actor_id = await _client(request, client_id)
    snapshot, revision = await _current(client)
    source, questions = await svc.propose_questions(snapshot, client, model=await _model_for(body.use_model))
    if body.save:
        snapshot = await _write(request, response, client, actor_id, "questions", svc.save_questions(client, actor_id=actor_id, expected_revision=_if_match(request), questions=questions), source=source, count=len(questions))
        questions = snapshot["kickoff"]["questions"]
    else:
        response.headers[REVISION_HEADER] = str(revision)
    return {"client_id": client.id, "source": source, "saved": body.save, "questions": questions}


@router.put("/{client_id}/kickoff/answers")
@require_permission("clients", "write")
async def put_answers(client_id: str, body: AnswersBody, request: Request, response: Response) -> dict:
    client, actor_id = await _client(request, client_id)
    answers = {a.question_id: a.answer for a in body.answers}
    return await _write(request, response, client, actor_id, "answers", svc.set_answers(client, actor_id=actor_id, expected_revision=_if_match(request), answers=answers), count=len(answers))


@router.post("/{client_id}/kickoff/notes")
@require_permission("clients", "write")
async def post_notes(client_id: str, body: NotesBody, request: Request, response: Response) -> dict:
    client, actor_id = await _client(request, client_id)
    return await _write(request, response, client, actor_id, "notes", svc.append_notes(client, actor_id=actor_id, expected_revision=_if_match(request), text=body.text), chars=len(body.text))


@router.post("/{client_id}/kickoff/import-fireflies")
@require_permission("clients", "write")
async def import_fireflies(client_id: str, body: FirefliesImportBody, request: Request, response: Response) -> dict:
    """Append a Fireflies transcript's summary and action items to the kickoff notes.

    The transcript must match the active workspace's authoritative Fireflies
    binding (``FIREFLIES_WORKSPACE_BINDINGS``); otherwise it is treated as
    not found, the same rule the meetings router uses.
    """
    client, actor_id = await _client(request, client_id)
    workspace_id = (resolve_organization_id() or "").strip()
    raw_cred = (os.environ.get("FIREFLIES_API_KEY") or "").strip()
    try:
        ff = _get_fireflies_client()
        if not ff.is_configured:
            raise HTTPException(503, "Fireflies is not configured")
        binding = parse_workspace_bindings(os.environ).get(workspace_id)
        if binding is None or binding.is_empty:
            raise HTTPException(404, "Transcript not found for this workspace")
        meeting = await ff.get_transcript(body.transcript_id)
    except FirefliesError as exc:
        logger.warning("fireflies import failed: %s", scrub_fireflies_secret(str(exc), raw_cred))
        raise HTTPException(502, "Fireflies could not be read") from None
    if meeting is None or not matches_workspace_binding(meeting, binding):
        raise HTTPException(404, "Transcript not found for this workspace")
    text = svc.fireflies_notes(meeting)
    snapshot = await _write(request, response, client, actor_id, "fireflies_import", svc.append_notes(client, actor_id=actor_id, expected_revision=_if_match(request), text=text), transcript_id=meeting.id)
    return {"client_id": client.id, "transcript_id": meeting.id, "imported_chars": len(text), "action_items": len(meeting.action_items), "kickoff": snapshot["kickoff"]}


@router.post("/{client_id}/promises/derive")
@require_permission("clients", "write")
async def derive_promises(client_id: str, body: DeriveBody, request: Request, response: Response) -> dict:
    """Derive promises from contract clauses plus kickoff commitments (body and notes)."""
    client, actor_id = await _client(request, client_id)
    snapshot, _revision = await _current(client)
    source, from_notes = await svc.extract_commitments(snapshot, client, model=await _model_for(body.use_model))
    commitments = [c.model_dump() for c in body.commitments] + from_notes
    snapshot = await _write(
        request, response, client, actor_id, "promises", svc.save_promises(client, actor_id=actor_id, expected_revision=_if_match(request), commitments=commitments, weeks=body.weeks), source=source, commitments=len(commitments)
    )
    return {"client_id": client.id, "source": source, "promises": snapshot["promises"]}


@router.post("/{client_id}/plan")
@require_permission("clients", "write")
async def build_plan(client_id: str, body: PlanBody, request: Request, response: Response) -> dict:
    """Build the week-by-week plan from the signed deliverables and promises."""
    client, actor_id = await _client(request, client_id)
    snapshot = await _write(request, response, client, actor_id, "plan", svc.save_week_plan(client, actor_id=actor_id, expected_revision=_if_match(request), start=body.start_date, weeks=body.weeks))
    return {"client_id": client.id, "week_plan": snapshot["week_plan"], "check": planning.check_plan_against_contract(snapshot)}


@router.patch("/{client_id}/promises/{promise_id}")
@require_permission("clients", "write")
async def patch_promise(client_id: str, promise_id: str, body: PromiseStatusBody, request: Request, response: Response) -> dict:
    """Update a promise's status; ``kept`` requires evidence."""
    client, actor_id = await _client(request, client_id)
    call = svc.set_promise_status(client, actor_id=actor_id, expected_revision=_if_match(request), promise_id=promise_id, status=body.status, evidence=body.evidence)
    snapshot = await _write(request, response, client, actor_id, "promise_status", call, promise_id=promise_id, status=body.status)
    return next(p for p in snapshot["promises"] if p["id"] == promise_id)


@router.post("/{client_id}/work-log")
@require_permission("clients", "write")
async def post_work_log(client_id: str, body: WorkLogEntry, request: Request, response: Response) -> dict:
    """Upsert one work log entry by (week, deliverable_id)."""
    client, actor_id = await _client(request, client_id)
    entry = body.model_dump(mode="json")
    snapshot = await _write(
        request, response, client, actor_id, "work_log", svc.upsert_work_log(client, actor_id=actor_id, expected_revision=_if_match(request), entry=entry), week=entry["week"], deliverable_id=entry["deliverable_id"], state=entry["state"]
    )
    return {"client_id": client.id, "work_log": snapshot["work_log"]}


@router.get("/{client_id}/plan-check")
@require_permission("clients", "read")
async def get_plan_check(client_id: str, request: Request) -> dict:
    """Check the saved week plan and promises against the signed contract."""
    client, _actor = await _client(request, client_id)
    snapshot, _revision = await _current(client)
    return planning.check_plan_against_contract(snapshot)


class IntakeBody(_Body):
    quote_text: str = Field(default="", max_length=30_000)
    sales_notes: str = Field(default="", max_length=30_000)
    contract_reference: str = Field(default="", max_length=200)
    signed: bool = False
    account_manager: str = Field(default="", max_length=200)
    tier_override: Literal["base", "pro", "max"] | None = None
    apply_workspace_policy: bool = True


@router.post("/{client_id}/plan-check")
@require_permission("clients", "read")
async def plan_check(client_id: str, body: PlanCheckBody, request: Request) -> dict:
    """Also check proposed items: flags anything not tied to a contract clause or matching an out-of-scope request."""
    client, _actor = await _client(request, client_id)
    snapshot, _revision = await _current(client)
    return planning.check_plan_against_contract(snapshot, [i.model_dump() for i in body.proposed_items])


@router.post("/{client_id}/intake")
@require_permission("clients", "write")
async def post_client_intake(client_id: str, body: IntakeBody, request: Request, response: Response) -> dict:
    """Ingest a 17hats quote/contract + sales call notes to pre-load SignedScope, Kickoff, and workspace channel toggles."""
    from app.gateway.routers.clients import _is_active_org_admin
    from deerflow.approvals.autonomy import update_autonomy_policy
    from deerflow.persistence.engagements.intake import parse_client_intake

    if not body.quote_text.strip() and not body.sales_notes.strip():
        raise HTTPException(422, "Provide quote_text and/or sales_notes")
    client, actor_id = await _client(request, client_id)
    parsed = parse_client_intake(
        quote_text=body.quote_text,
        sales_notes=body.sales_notes,
        contract_reference=body.contract_reference,
        signed=body.signed,
        account_manager=body.account_manager,
        tier_override=body.tier_override,
    )
    snapshot = await _write(
        request,
        response,
        client,
        actor_id,
        "intake_scope",
        svc.upsert_signed_scope(client, actor_id=actor_id, expected_revision=_if_match(request), signed_scope=parsed["signed_scope"]),
        tier=parsed["tier"],
        deliverables=len(parsed["signed_scope"]["deliverables"]),
    )
    snapshot = await _write(
        request,
        response,
        client,
        actor_id,
        "intake_kickoff",
        svc.record_kickoff(client, actor_id=actor_id, expected_revision=None, kickoff=parsed["kickoff"]),
        excluded_channels=parsed["excluded_channels"],
    )
    policy_applied = False
    if body.apply_workspace_policy and await _is_active_org_admin(actor_id):
        from deerflow.approvals.autonomy import is_tier_upgrade, load_autonomy_policy

        org_id = resolve_organization_id()
        if org_id:
            user = await get_current_user_from_request(request)
            is_platform_staff = getattr(user, "system_role", None) in {"admin", "exec"}
            current_policy = load_autonomy_policy(org_id)
            next_tier = parsed["tier"]
            if is_tier_upgrade(current_policy.tier, next_tier) and not is_platform_staff:
                next_tier = current_policy.tier
            update_autonomy_policy(
                org_id,
                actor_user_id=actor_id,
                tier=next_tier,
                enabled_channels=parsed["enabled_channels"],
            )
            policy_applied = True
    return {
        "client_id": client.id,
        "tier": parsed["tier"],
        "monthly_fee_usd": parsed["monthly_fee_usd"],
        "contract_reference": parsed["contract_reference"],
        "enabled_channels": parsed["enabled_channels"],
        "excluded_channels": parsed["excluded_channels"],
        "starter_prompts": parsed["starter_prompts"],
        "policy_applied": policy_applied,
        "engagement": snapshot,
    }
