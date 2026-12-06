"""Read-only report summary for one client account: the shareable report.

``GET /api/client-reports/{client_id}/summary`` is the one reporting route a
``client`` may call (``client_boundary.py``). It returns consolidated lead
numbers plus plain-language highlights for exactly one client, and nothing a
client should not see: no lead names, no connector account or credential
references, no internal review documents.

Who gets an answer (anyone else gets 404, so a foreign client is
indistinguishable from a missing one):

- the client's own people: the active workspace is the dedicated customer
  workspace bound to *client_id* (``OrganizationRow.customer_client_id``) and the
  caller holds that workspace's ``client_contact`` assignment for it;
- staff: ``client_context.require_staff_client`` (workspace owner/admin, or the
  account manager assigned to *client_id*).

Report data is keyed by workspace (``deerflow.persistence.reports``), and a
client's connectors are bound in its customer workspace, so the numbers come
from that workspace. No customer workspace yet means "not set up yet", never
zeros. Missing feeds stay ``None`` with an explicit state.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.gateway.client_context import require_staff_client
from app.gateway.client_workspace import is_client_contact, request_user
from deerflow.persistence.clients.model import ClientAssignmentRow, ClientRow
from deerflow.persistence.organizations.model import OrganizationMemberRow, OrganizationRow
from deerflow.persistence.reports import ReportsRepository
from deerflow.reports.schema import ReportingPeriod
from deerflow.runtime.user_context import resolve_organization_id

router = APIRouter(prefix="/api/client-reports", tags=["client-reports"])

ReportState = Literal["verified", "partial", "pending", "unavailable", "not_set_up"]

PERIOD_PHRASE: dict[str, str] = {
    "last_7d": "the last 7 days",
    "last_30d": "the last 30 days",
    "this_month": "this month",
    "last_month": "last month",
}
_ROLLING = frozenset({"last_7d", "last_30d"})
_SHOWN_STATUSES = frozenset({"connected", "stale"})


class ClientReportTotals(BaseModel):
    total_leads: int | None = None
    forms: int | None = None
    calls: int | None = None
    appointments: int | None = None
    appointment_label: str = "Appointments"


class ClientReportSource(BaseModel):
    name: str
    status: str
    last_synced_at: str | None = None


class ClientReportSummaryResponse(BaseModel):
    client_id: str
    client_name: str
    period: ReportingPeriod
    window_start: str | None = None
    window_end: str | None = None
    report_state: ReportState
    totals: ClientReportTotals
    sources: list[ClientReportSource] = Field(default_factory=list)
    last_updated_at: str | None = None
    highlights: list[str]
    generated_at: str


def _missing() -> HTTPException:
    return HTTPException(404, "Report not found")


def _factory():
    from deerflow.persistence.engine import get_session_factory

    factory = get_session_factory()
    if factory is None:
        raise HTTPException(503, "Reports require persistent storage")
    return factory


async def _own_customer_workspace(*, actor_id: str, organization_id: str, client_id: str) -> tuple[str, str]:
    """A client's own account: ``(workspace_id, client_name)`` or 404.

    Mirrors ``client_workspace.require_client_workspace``: the active workspace
    is a dedicated customer workspace bound to exactly this agency client, it
    holds no roster of its own, and the caller is its active client contact.
    """
    async with _factory()() as session:
        org = await session.get(OrganizationRow, organization_id)
        if org is None or org.status != "active" or org.customer_client_id != client_id:
            raise _missing()
        member = await session.get(OrganizationMemberRow, (organization_id, actor_id))
        if member is None or member.status != "active":
            raise _missing()
        client = await session.get(ClientRow, client_id)
        if client is None or client.status != "active" or client.organization_id == organization_id:
            raise _missing()
        assignment = await session.get(ClientAssignmentRow, (client_id, actor_id))
        if assignment is None or assignment.organization_id != organization_id or assignment.role != "client_contact":
            raise _missing()
        roster = await session.scalar(select(func.count()).select_from(ClientRow).where(ClientRow.organization_id == organization_id))
        if roster:
            raise _missing()
        return organization_id, client.display_name


async def _staff_view(*, actor_id: str, organization_id: str, client_id: str) -> tuple[str | None, str]:
    """Staff: ``(bound customer workspace or None, client_name)``; 404 unless authorized."""
    await require_staff_client(actor_id=actor_id, organization_id=organization_id, client_id=client_id)
    async with _factory()() as session:
        client = await session.get(ClientRow, client_id)
        if client is None:
            raise _missing()
        bound = (await session.scalars(select(OrganizationRow.id).where(OrganizationRow.customer_client_id == client_id, OrganizationRow.status == "active").limit(2))).all()
    # Two bindings is a conflict the roster owner must resolve; show nothing rather than guess.
    return (bound[0] if len(bound) == 1 else None), client.display_name


def _reports_repo(request: Request) -> ReportsRepository:
    repo = getattr(request.app.state, "reports_repo", None)
    return repo if repo is not None else ReportsRepository(_factory())


def _count(value: int, singular: str, plural: str | None = None) -> str:
    return f"{value} {singular if value == 1 else (plural or singular + 's')}"


def _join(parts: list[str]) -> str:
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def build_highlights(*, period: str, report_state: str, totals: dict[str, Any], waiting_sources: list[str], excluded_signals: list[str]) -> list[str]:
    """Plain-language lines a client can read. Deterministic; only states what the numbers say."""
    phrase = PERIOD_PHRASE.get(period, "this period")
    during = f"in {phrase}" if period in _ROLLING else phrase
    if report_state == "not_set_up":
        return ["Reporting is not set up yet for this account. Your account manager connects your ad and lead tracking accounts first."]
    lines: list[str] = []
    total = totals.get("total_leads")
    if total is None:
        if waiting_sources:
            lines.append(f"Lead numbers for {phrase} are not available yet: {_join(waiting_sources)} {'is' if len(waiting_sources) == 1 else 'are'} still connecting.")
        else:
            lines.append(f"Lead numbers for {phrase} are not available yet: no lead tracking source is connected yet.")
    else:
        label = str(totals.get("appointment_label") or "Appointments").strip().lower() or "appointments"
        parts = []
        if totals.get("forms") is not None:
            parts.append(_count(totals["forms"], "form fill"))
        if totals.get("calls") is not None:
            parts.append(_count(totals["calls"], "call"))
        if totals.get("appointments") is not None:
            parts.append(f"{totals['appointments']} {label}")
        breakdown = f": {_join(parts)}" if parts else ""
        lines.append(f"{_count(total, 'verified lead')} {during}{breakdown}.")
        shares = {name: totals.get(key) for key, name in (("forms", "form fills"), ("calls", "calls"), ("appointments", label))}
        known = {name: value for name, value in shares.items() if isinstance(value, int)}
        if total > 0 and known:
            top = max(known.values())
            leaders = [name for name, value in known.items() if value == top]
            if len(leaders) == 1 and top > 0:
                lines.append(f"Most leads came in as {leaders[0]} ({top} of {total}).")
        if report_state == "partial" and waiting_sources:
            lines.append(f"{_join(waiting_sources)} {'is' if len(waiting_sources) == 1 else 'are'} still connecting, so these numbers may grow once {'it reports' if len(waiting_sources) == 1 else 'they report'}.")
    if excluded_signals:
        lines.append("Clicks, impressions and other engagement are not counted as leads.")
    return lines


def _stamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


async def _summarize(repo: ReportsRepository, *, workspace_id: str, period: str) -> dict[str, Any]:
    summary = await repo.get_summary(workspace_id, period=period)  # type: ignore[arg-type]
    connectors = await repo.list_connectors(workspace_id)
    names = {item["connector_key"]: item["display_name"] for item in connectors}
    kpis = summary["kpis"]
    bound = [item for item in connectors if item["status"] in _SHOWN_STATUSES or item.get("external_account_ref") or item.get("last_synced_at")]
    sources = [ClientReportSource(name=item["display_name"], status=item["status"], last_synced_at=item.get("last_synced_at")) for item in bound]
    synced = [stamp for stamp in (_stamp(item.get("last_synced_at")) for item in bound if item["status"] in _SHOWN_STATUSES) if stamp is not None]
    # Only sources this account actually set up; an unbound connector is not "still connecting".
    bound_keys = {item["connector_key"] for item in bound}
    waiting = [names.get(key, key) for key in [*kpis.get("pending_lead_sources", []), *kpis.get("unavailable_lead_sources", [])] if key in bound_keys]
    totals = {key: kpis.get(key) for key in ("total_leads", "forms", "calls", "appointments")} | {"appointment_label": kpis.get("appointment_label") or "Appointments"}
    return {
        "window_start": summary["window_start"],
        "window_end": summary["window_end"],
        "report_state": kpis["data_state"],
        "totals": totals,
        "sources": sources,
        "last_updated_at": max(synced).isoformat() if synced else None,
        "waiting": waiting,
        "excluded": list(kpis.get("excluded_non_lead_signals", [])),
    }


@router.get("/{client_id}/summary", response_model=ClientReportSummaryResponse)
async def client_report_summary(client_id: str, request: Request, period: ReportingPeriod = Query(default="last_30d")) -> ClientReportSummaryResponse:
    user = await request_user(request)
    actor_id = str(user.id)
    organization_id = resolve_organization_id()
    if not organization_id:
        raise _missing()
    try:
        if await is_client_contact(user):
            workspace_id, client_name = await _own_customer_workspace(actor_id=actor_id, organization_id=organization_id, client_id=client_id)
        else:
            workspace_id, client_name = await _staff_view(actor_id=actor_id, organization_id=organization_id, client_id=client_id)
    except SQLAlchemyError:
        raise HTTPException(503, "Report authorization could not be read") from None
    if workspace_id is None:
        data: dict[str, Any] = {"report_state": "not_set_up", "totals": {}, "sources": [], "last_updated_at": None, "waiting": [], "excluded": []}
    else:
        data = await _summarize(_reports_repo(request), workspace_id=workspace_id, period=period)
    highlights = build_highlights(period=period, report_state=data["report_state"], totals=data["totals"], waiting_sources=data["waiting"], excluded_signals=data["excluded"])
    return ClientReportSummaryResponse(
        client_id=client_id,
        client_name=client_name[:255],
        period=period,
        window_start=data.get("window_start"),
        window_end=data.get("window_end"),
        report_state=data["report_state"],
        totals=ClientReportTotals(**data["totals"]),
        sources=data["sources"],
        last_updated_at=data["last_updated_at"],
        highlights=highlights,
        generated_at=datetime.now(UTC).isoformat(),
    )
