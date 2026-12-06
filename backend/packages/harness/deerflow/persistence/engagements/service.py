"""Engagement record service: access, reads, writes and model-assisted steps.

Public entry point for other packages (import lazily, inside functions)::

    from deerflow.persistence.engagements.service import get_engagement_snapshot
    snapshot = await get_engagement_snapshot(client_id)  # dict | None

Access rule (``resolve_engagement_access``): an active owner or admin of the
client's workspace, or a member assigned to that client as ``account_manager``
or ``contributor``. Users with the ``client`` system role and anyone holding a
``client_contact`` assignment are refused (``EngagementForbidden``); every
other failure looks like a missing client (``EngagementNotFound``). Works from
the agency workspace and from a customer workspace bound to the client, the
same way ``app.gateway.client_context`` resolves staff access.

Model-assisted steps (kickoff questions, promise extraction) take an async
``model(system, user) -> str`` callable and always fall back to the
deterministic functions in ``planning.py``. Nothing here sends anything.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from deerflow.persistence.clients.model import ClientAssignmentRow, ClientRow
from deerflow.persistence.engagements import planning
from deerflow.persistence.engagements.model import EngagementRow
from deerflow.persistence.engagements.schema import EngagementSnapshot, parse_iso_datetime
from deerflow.persistence.organizations.model import OrganizationMemberRow, OrganizationRow
from deerflow.persistence.user.model import UserRow

logger = logging.getLogger(__name__)

CLIENT_SYSTEM_ROLE = "client"
ENGAGEMENT_ASSIGNMENT_ROLES = frozenset({"account_manager", "contributor"})
STAFF_MEMBER_ROLES = frozenset({"owner", "admin"})
MAX_MODEL_QUESTIONS = 15
_SNAPSHOT_COLUMNS = ("signed_scope", "kickoff", "promises", "week_plan", "work_log", "next_call", "dashboard_url")

ModelFn = Callable[[str, str], Awaitable[str]]


class EngagementError(Exception):
    status_code = 400


class EngagementNotFound(EngagementError):
    status_code = 404


class EngagementForbidden(EngagementError):
    status_code = 403


class EngagementConflict(EngagementError):
    status_code = 409


class EngagementInvalid(EngagementError):
    status_code = 422


class EngagementUnavailable(EngagementError):
    status_code = 503


@dataclass(frozen=True)
class EngagementClient:
    """The authorized client an engagement belongs to."""

    id: str
    organization_id: str
    display_name: str
    no_phi: bool
    access_role: str


def _factory():
    from deerflow.persistence.engine import get_session_factory

    factory = get_session_factory()
    if factory is None:
        raise EngagementUnavailable("Engagement records require persistent storage")
    return factory


# ---------------------------------------------------------------------------
# Access
# ---------------------------------------------------------------------------


async def resolve_engagement_access(session, *, actor_id: str, organization_id: str | None, client_id: str) -> EngagementClient:
    if not actor_id or not organization_id or not client_id:
        raise EngagementNotFound("Engagement not found")
    user = (await session.execute(select(UserRow.system_role).where(UserRow.id == actor_id, UserRow.disabled_at.is_(None)))).first()
    if user is None:
        raise EngagementNotFound("Engagement not found")
    if user.system_role == CLIENT_SYSTEM_ROLE:
        raise EngagementForbidden("Engagement records are staff only")
    contact = await session.scalar(
        select(ClientAssignmentRow.client_id)
        .where(ClientAssignmentRow.user_id == actor_id, ClientAssignmentRow.role == "client_contact", (ClientAssignmentRow.organization_id == organization_id) | (ClientAssignmentRow.client_id == client_id))
        .limit(1)
    )
    if contact is not None:
        raise EngagementForbidden("Engagement records are staff only")
    org = await session.get(OrganizationRow, organization_id)
    member = await session.get(OrganizationMemberRow, (organization_id, actor_id))
    if org is None or org.status != "active" or member is None or member.status != "active" or member.role not in {"owner", "admin", "member"}:
        raise EngagementNotFound("Engagement not found")
    client = await session.get(ClientRow, client_id)
    if client is None or client.status != "active" or not client.organization_id:
        raise EngagementNotFound("Engagement not found")
    agency = await session.get(OrganizationRow, client.organization_id)
    if agency is None or agency.status != "active" or agency.customer_client_id is not None:
        raise EngagementNotFound("Engagement not found")
    if org.customer_client_id is not None:
        if org.customer_client_id != client.id or client.organization_id == organization_id:
            raise EngagementNotFound("Engagement not found")
    elif client.organization_id != organization_id:
        raise EngagementNotFound("Engagement not found")
    access_role = member.role
    if member.role not in STAFF_MEMBER_ROLES:
        assigned = await session.get(ClientAssignmentRow, (client.id, actor_id))
        if assigned is None or assigned.organization_id != client.organization_id or assigned.role not in ENGAGEMENT_ASSIGNMENT_ROLES:
            raise EngagementNotFound("Engagement not found")
        access_role = assigned.role
    return EngagementClient(id=client.id, organization_id=client.organization_id, display_name=client.display_name or "", no_phi=bool(client.no_phi), access_role=access_role)


async def authorize_engagement(*, actor_id: str, organization_id: str | None, client_id: str) -> EngagementClient:
    async with _factory()() as session:
        return await resolve_engagement_access(session, actor_id=actor_id, organization_id=organization_id, client_id=client_id)


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def empty_snapshot(client_id: str) -> dict:
    return EngagementSnapshot(client_id=client_id).model_dump(mode="json")


def snapshot_from_row(row: EngagementRow) -> dict:
    """Validated snapshot JSON for one row (exactly ``EngagementSnapshot`` fields)."""
    return EngagementSnapshot.model_validate(
        {
            "client_id": row.client_id,
            "signed_scope": row.signed_scope or {},
            "kickoff": row.kickoff or {},
            "promises": row.promises or [],
            "week_plan": row.week_plan or [],
            "work_log": row.work_log or [],
            "next_call": row.next_call or {},
            "dashboard_url": row.dashboard_url,
        }
    ).model_dump(mode="json")


async def get_engagement_snapshot(client_id: str, *, organization_id: str | None = None) -> dict | None:
    """The engagement snapshot for ``client_id``, or ``None`` when there is none.

    Scoped to the active workspace (``resolve_organization_id()`` unless
    ``organization_id`` is given): the row must belong to that workspace, or
    the workspace must be the customer workspace bound to this client. With no
    workspace in context there is no scope filter, so callers outside a
    request (schedulers, the MCP server) must authorize the client first.
    Returns ``None`` when persistence is off.
    """
    from deerflow.persistence.engine import get_session_factory
    from deerflow.runtime.user_context import resolve_organization_id

    factory = get_session_factory()
    if factory is None or not client_id:
        return None
    org_id = organization_id if organization_id is not None else resolve_organization_id()
    async with factory() as session:
        row = await session.scalar(select(EngagementRow).where(EngagementRow.client_id == client_id))
        if row is None:
            return None
        if org_id and row.organization_id != org_id:
            org = await session.get(OrganizationRow, org_id)
            if org is None or org.customer_client_id != client_id:
                return None
        return snapshot_from_row(row)


async def read_engagement(client: EngagementClient) -> tuple[dict, int] | None:
    async with _factory()() as session:
        row = await session.scalar(select(EngagementRow).where(EngagementRow.client_id == client.id))
        if row is None or row.organization_id != client.organization_id:
            return None
        return snapshot_from_row(row), int(row.revision or 0)


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------


def _validated(snapshot: dict) -> dict:
    try:
        return EngagementSnapshot.model_validate(snapshot).model_dump(mode="json")
    except ValidationError as exc:
        errors = [{"loc": list(e.get("loc", ())), "msg": e.get("msg", "")} for e in exc.errors()[:10]]
        raise EngagementInvalid(json.dumps(errors)) from None


async def save_engagement(client: EngagementClient, *, actor_id: str, mutate: Callable[[dict], dict], create: bool = False, expected_revision: int | None = None) -> tuple[dict, int]:
    """Apply ``mutate`` to the stored snapshot, validate, and write one new revision.

    Optimistic concurrency: the row is written with ``UPDATE ... WHERE id = :id AND
    revision = :read_revision``. If another writer committed in between (or the
    caller's ``expected_revision``, from ``If-Match``, is stale) nothing is written
    and ``EngagementConflict`` (409) is raised, so no edit is silently overwritten.
    """
    try:
        async with _factory()() as session, session.begin():
            row = await session.scalar(select(EngagementRow).where(EngagementRow.client_id == client.id))
            if row is not None and row.organization_id != client.organization_id:
                raise EngagementNotFound("Engagement not found")
            if row is None and not create:
                raise EngagementNotFound("No engagement yet: save the signed scope first")
            current = snapshot_from_row(row) if row is not None else empty_snapshot(client.id)
            read_revision = int(row.revision or 0) if row is not None else 0
            if expected_revision is not None and read_revision != expected_revision:
                raise EngagementConflict("The engagement changed since it was read; reload and retry")
            updated = _validated({**mutate(current), "client_id": client.id})
            now = datetime.now(UTC)
            revision = read_revision + 1
            if row is None:
                session.add(
                    EngagementRow(
                        id=f"eng_{uuid.uuid4().hex[:24]}",
                        organization_id=client.organization_id,
                        client_id=client.id,
                        revision=revision,
                        created_by_user_id=actor_id,
                        updated_by_user_id=actor_id,
                        created_at=now,
                        updated_at=now,
                        **{f: updated[f] for f in _SNAPSHOT_COLUMNS},
                    )
                )
            else:
                result = await session.execute(
                    update(EngagementRow)
                    .where(EngagementRow.id == row.id, EngagementRow.revision == read_revision)
                    .values(**{f: updated[f] for f in _SNAPSHOT_COLUMNS}, revision=revision, updated_by_user_id=actor_id, updated_at=now)
                    .execution_options(synchronize_session=False)
                )
                if result.rowcount != 1:
                    raise EngagementConflict("The engagement changed while saving; reload and retry")
        return updated, revision
    except IntegrityError:
        raise EngagementConflict("The engagement was created concurrently; reload and retry") from None


async def upsert_signed_scope(client: EngagementClient, *, actor_id: str, signed_scope: dict, expected_revision: int | None = None) -> tuple[dict, int]:
    return await save_engagement(client, actor_id=actor_id, expected_revision=expected_revision, create=True, mutate=lambda s: {**s, "signed_scope": signed_scope})


async def update_links(client: EngagementClient, *, actor_id: str, changes: dict, expected_revision: int | None = None) -> tuple[dict, int]:
    allowed = {k: v for k, v in changes.items() if k in {"dashboard_url", "next_call"}}
    return await save_engagement(client, actor_id=actor_id, expected_revision=expected_revision, mutate=lambda s: {**s, **allowed})


async def record_kickoff(client: EngagementClient, *, actor_id: str, kickoff: dict, expected_revision: int | None = None) -> tuple[dict, int]:
    """Replace the kickoff record. Questions keep their answers unless the body sends questions."""

    def mutate(s: dict) -> dict:
        merged = {**s["kickoff"], **kickoff}
        if "questions" not in kickoff:
            merged["questions"] = s["kickoff"].get("questions", [])
        return {**s, "kickoff": merged}

    return await save_engagement(client, actor_id=actor_id, expected_revision=expected_revision, mutate=mutate)


async def save_questions(client: EngagementClient, *, actor_id: str, questions: list[dict], expected_revision: int | None = None) -> tuple[dict, int]:
    return await save_engagement(client, actor_id=actor_id, expected_revision=expected_revision, mutate=lambda s: {**s, "kickoff": {**s["kickoff"], "questions": planning.merge_questions(s["kickoff"].get("questions", []), questions)}})


async def set_answers(client: EngagementClient, *, actor_id: str, answers: dict[str, str | None], expected_revision: int | None = None) -> tuple[dict, int]:
    def mutate(s: dict) -> dict:
        questions = [dict(q) for q in s["kickoff"].get("questions", [])]
        known = {q["id"] for q in questions}
        unknown = sorted(set(answers) - known)
        if unknown:
            raise EngagementInvalid(f"Unknown question ids: {', '.join(unknown)}")
        for q in questions:
            if q["id"] in answers:
                answer = (answers[q["id"]] or "").strip()
                q["answer"] = answer or None
        return {**s, "kickoff": {**s["kickoff"], "questions": questions}}

    return await save_engagement(client, actor_id=actor_id, expected_revision=expected_revision, mutate=mutate)


async def append_notes(client: EngagementClient, *, actor_id: str, text: str, expected_revision: int | None = None) -> tuple[dict, int]:
    text = text.strip()
    if not text:
        raise EngagementInvalid("Notes are empty")

    def mutate(s: dict) -> dict:
        prior = (s["kickoff"].get("notes") or "").rstrip()
        return {**s, "kickoff": {**s["kickoff"], "notes": f"{prior}\n\n{text}" if prior else text}}

    return await save_engagement(client, actor_id=actor_id, expected_revision=expected_revision, mutate=mutate)


def _require_scope(s: dict) -> None:
    if not s["signed_scope"].get("deliverables"):
        raise EngagementConflict("Save the signed scope with its deliverables first")


async def save_promises(client: EngagementClient, *, actor_id: str, commitments: list[dict], weeks: int | None = None, expected_revision: int | None = None) -> tuple[dict, int]:
    def mutate(s: dict) -> dict:
        _require_scope(s)
        return {**s, "promises": planning.derive_promises(s, commitments, weeks=weeks)}

    return await save_engagement(client, actor_id=actor_id, expected_revision=expected_revision, mutate=mutate)


async def save_week_plan(client: EngagementClient, *, actor_id: str, start: date | None = None, weeks: int | None = None, expected_revision: int | None = None) -> tuple[dict, int]:
    def mutate(s: dict) -> dict:
        _require_scope(s)
        begin = start
        if begin is None:
            held_at = s["kickoff"].get("held_at")
            if not held_at:
                raise EngagementInvalid("Give start_date or record the kickoff held_at first")
            begin = parse_iso_datetime(held_at).date()
        return {**s, "week_plan": planning.build_week_plan(s, begin, weeks=weeks)}

    return await save_engagement(client, actor_id=actor_id, expected_revision=expected_revision, mutate=mutate)


async def set_promise_status(client: EngagementClient, *, actor_id: str, promise_id: str, status: str, evidence: str | None, expected_revision: int | None = None) -> tuple[dict, int]:
    def mutate(s: dict) -> dict:
        promises = [dict(p) for p in s["promises"]]
        target = next((p for p in promises if p["id"] == promise_id), None)
        if target is None:
            raise EngagementNotFound("Promise not found")
        target["status"] = status
        if evidence is not None:
            target["evidence"] = evidence.strip() or None
        return {**s, "promises": promises}

    return await save_engagement(client, actor_id=actor_id, expected_revision=expected_revision, mutate=mutate)


async def upsert_work_log(client: EngagementClient, *, actor_id: str, entry: dict, expected_revision: int | None = None) -> tuple[dict, int]:
    def mutate(s: dict) -> dict:
        ids = {d["id"] for d in s["signed_scope"].get("deliverables", [])}
        if entry.get("deliverable_id") not in ids:
            raise EngagementInvalid("Work log entries must name a signed deliverable")
        log = [e for e in s["work_log"] if (e["week"], e["deliverable_id"]) != (entry["week"], entry["deliverable_id"])]
        log.append(entry)
        log.sort(key=lambda e: (e["week"], e["deliverable_id"]))
        return {**s, "work_log": log}

    return await save_engagement(client, actor_id=actor_id, expected_revision=expected_revision, mutate=mutate)


# ---------------------------------------------------------------------------
# Model-assisted steps (always with a deterministic fallback)
# ---------------------------------------------------------------------------


async def default_model(system: str, user: str) -> str:
    """One-shot call to the configured default model. Never used in tests."""
    from deerflow.config.app_config import get_app_config
    from deerflow.utils.oneshot_llm import run_oneshot_llm

    return await run_oneshot_llm(system_instruction=system, user_content=user, run_name="engagement_assist", app_config=get_app_config())


def _json_array(text: str) -> list | None:
    text = (text or "").strip()
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(text[start : end + 1])
    except ValueError:
        return None
    return value if isinstance(value, list) else None


_QUESTION_SYSTEM = (
    "You prepare kickoff questions for a marketing agency's new client engagement. "
    "Return ONLY a JSON array of short question strings (at most 12). Ask only about what the signed scope, objective, "
    "dependencies and out-of-scope requests below leave open. Never promise new work, prices or dates."
)

_COMMITMENT_SYSTEM = (
    "You extract commitments the agency made in kickoff notes. Return ONLY a JSON array of objects "
    '{"text": str, "week": int|null, "deliverable_id": str|null}. Use a deliverable_id only from the list given. '
    "Include only things the agency said it will do; skip client tasks, ideas and anything uncertain."
)


async def propose_questions(snapshot: dict, client: EngagementClient, *, model: ModelFn | None = None) -> tuple[str, list[dict]]:
    """Kickoff questions: ``("deterministic", ...)``, ``("model", ...)`` or ``("deterministic_fallback", ...)``."""
    base = planning.propose_kickoff_questions(snapshot, client.display_name)
    if model is None:
        return "deterministic", base
    if client.no_phi:
        return "deterministic_fallback", base
    context = {
        "objective": snapshot["kickoff"].get("objective", ""),
        "deliverables": [{"id": d["id"], "title": d["title"], "cadence": d["cadence"]} for d in snapshot["signed_scope"].get("deliverables", [])],
        "dependencies": snapshot["kickoff"].get("dependencies", []),
        "out_of_scope_requests": snapshot["kickoff"].get("out_of_scope_requests", []),
        "expected_lead_events": snapshot["kickoff"].get("expected_lead_events", []),
    }
    try:
        items = _json_array(await model(_QUESTION_SYSTEM, json.dumps(context)))
    except Exception:  # noqa: BLE001 - any model failure falls back
        logger.warning("engagement question model failed; using deterministic list", exc_info=True)
        items = None
    texts = [str(t).strip()[:600] for t in items or [] if isinstance(t, str) and str(t).strip()]
    if not texts:
        return "deterministic_fallback", base
    extra = [{"id": f"q-ai-{planning.short_hash(' '.join(t.lower().split()), 8)}", "text": t, "answer": None} for t in texts[:MAX_MODEL_QUESTIONS]]
    return "model", planning.merge_questions(base, extra)


async def extract_commitments(snapshot: dict, client: EngagementClient, *, model: ModelFn | None = None) -> tuple[str, list[dict]]:
    """Commitments from kickoff notes, model-assisted when asked, else the deterministic parser."""
    notes = snapshot["kickoff"].get("notes") or ""
    base = [{"text": t} for t in planning.extract_commitments(notes)]
    if model is None or not notes.strip():
        return "deterministic", base
    if client.no_phi:
        return "deterministic_fallback", base
    deliverable_ids = {d["id"] for d in snapshot["signed_scope"].get("deliverables", [])}
    context = {"deliverables": [{"id": d["id"], "title": d["title"]} for d in snapshot["signed_scope"].get("deliverables", [])], "notes": notes[-20000:]}
    try:
        items = _json_array(await model(_COMMITMENT_SYSTEM, json.dumps(context)))
    except Exception:  # noqa: BLE001 - any model failure falls back
        logger.warning("engagement commitment model failed; using deterministic parser", exc_info=True)
        items = None
    found: list[dict] = []
    for item in items or []:
        if not isinstance(item, dict) or not str(item.get("text") or "").strip():
            continue
        week = item.get("week")
        did = item.get("deliverable_id")
        found.append({"text": str(item["text"]).strip()[:1000], "week": week if isinstance(week, int) else None, "deliverable_id": did if did in deliverable_ids else None})
    if not found:
        return "deterministic_fallback", base
    return "model", found[: planning.MAX_COMMITMENTS]


def fireflies_notes(meeting: Any) -> str:
    """Kickoff notes block from a ``FirefliesMeeting`` (summary plus action items)."""
    title = (getattr(meeting, "title", "") or "").strip() or "Untitled meeting"
    when = (getattr(meeting, "date_iso", "") or "").strip()
    lines = [f"Fireflies {meeting.id} · {title}" + (f" ({when})" if when else "")]
    summary = (getattr(meeting, "short_summary", "") or "").strip()
    if summary:
        lines.append(summary)
    actions = [a.strip() for a in getattr(meeting, "action_items", None) or [] if isinstance(a, str) and a.strip()]
    if actions:
        lines.append("Action items:")
        lines.extend(f"- {a}" for a in actions)
    return "\n".join(lines)


__all__ = [
    "EngagementClient",
    "EngagementConflict",
    "EngagementError",
    "EngagementForbidden",
    "EngagementInvalid",
    "EngagementNotFound",
    "EngagementUnavailable",
    "append_notes",
    "authorize_engagement",
    "default_model",
    "empty_snapshot",
    "extract_commitments",
    "fireflies_notes",
    "get_engagement_snapshot",
    "propose_questions",
    "read_engagement",
    "record_kickoff",
    "resolve_engagement_access",
    "save_engagement",
    "save_promises",
    "save_questions",
    "save_week_plan",
    "set_answers",
    "set_promise_status",
    "snapshot_from_row",
    "update_links",
    "upsert_signed_scope",
    "upsert_work_log",
]
