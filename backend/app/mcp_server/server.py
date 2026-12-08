"""Read-only MCP server that exposes Momo's clients, reports and work tracking.

Design rules (see ``backend/docs/MOMO_MCP_SERVER.md``):

* Authentication is the gateway's own: a personal access token (``dfp_...``)
  resolved by ``AuthMiddleware``. The server never reads a token itself; it
  only trusts the identity the middleware stamped on ``request.state``.
* Every tool is read-only and returns stored data. Nothing is fetched live,
  sent, posted, edited or approved.
* A caller only sees clients they are allowed to see (``visible_clients``).
  Anything outside that set answers with the same "not available" message as
  a client that does not exist, so ids cannot be probed.
* Each call is rate limited, size capped and audit logged (user, tool, client
  id and outcome; never the payload).
"""

from __future__ import annotations

import importlib
import inspect
import json
import logging
import os
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from fastapi import FastAPI
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from sqlalchemy import select
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from app.gateway.auth_disabled import AUTH_SOURCE_PAT
from app.gateway.client_boundary import CLIENT_ROLE

logger = logging.getLogger(__name__)

MOMO_MCP_PATH = "/api/momo-mcp"
REQUIRED_SCOPE = "clients:read"

TOOL_NAMES: tuple[str, ...] = (
    "list_my_clients",
    "get_client_report_summary",
    "get_client_work_plan",
    "get_engagement_snapshot",
    "preview_weekly_update",
)

# Organization roles that may use the staff surface at all, and the client
# assignment roles that grant access to a specific client for plain members.
_STAFF_ORG_ROLES = frozenset({"owner", "admin", "member"})
_ADMIN_ORG_ROLES = frozenset({"owner", "admin"})
_ASSIGNED_ROLES = frozenset({"account_manager", "contributor"})

_DEFAULT_RATE_LIMIT_PER_MINUTE = 60
_DEFAULT_MAX_RESPONSE_BYTES = 60_000
_RATE_WINDOW_SECONDS = 60.0
_NOT_AVAILABLE = "This client was not found or is not available to you."

_READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def _env_int(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, ""))
    except ValueError:
        return default
    return value if value > 0 else default


def rate_limit_per_minute() -> int:
    return _env_int("MOMO_MCP_RATE_LIMIT_PER_MINUTE", _DEFAULT_RATE_LIMIT_PER_MINUTE)


def max_response_bytes() -> int:
    return _env_int("MOMO_MCP_MAX_RESPONSE_BYTES", _DEFAULT_MAX_RESPONSE_BYTES)


class _RateLimiter:
    """In-process sliding window per user. Per-worker, not cluster-wide."""

    def __init__(self) -> None:
        self._calls: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, *, limit: int, now: float | None = None) -> float:
        """Return 0.0 when allowed (and record the call), else seconds to wait."""
        now = time.monotonic() if now is None else now
        calls = self._calls[key]
        while calls and now - calls[0] >= _RATE_WINDOW_SECONDS:
            calls.popleft()
        if len(calls) >= limit:
            return max(0.1, _RATE_WINDOW_SECONDS - (now - calls[0]))
        calls.append(now)
        return 0.0

    def reset(self) -> None:
        self._calls.clear()


_limiter = _RateLimiter()


@dataclass(frozen=True)
class Identity:
    user_id: str
    organization_id: str
    system_role: str | None


@dataclass(frozen=True)
class VisibleClient:
    id: str
    display_name: str
    status: str
    role: str


def _gate_reason(state: Any) -> str | None:
    """Why a request may not use the server, or None when it may.

    Shared by the HTTP gate and the per-tool check so neither can drift.
    """
    auth = getattr(state, "auth", None)
    user = getattr(state, "user", None)
    if auth is None or user is None or getattr(state, "auth_source", None) != AUTH_SOURCE_PAT:
        return "A Momo personal access token is required."
    if getattr(user, "system_role", None) == CLIENT_ROLE:
        return "This area is not available for your account."
    if not getattr(auth, "organization_id", None):
        return "Active organization membership required."
    if REQUIRED_SCOPE not in set(getattr(auth, "permissions", ()) or ()):
        return f"This token needs the {REQUIRED_SCOPE} scope."
    return None


def _identity(ctx: Context) -> Identity:
    request = ctx.request_context.request
    state = getattr(request, "state", None)
    reason = _gate_reason(state) if state is not None else "A Momo personal access token is required."
    if reason is not None:
        raise ToolError(reason)
    return Identity(
        user_id=str(state.user.id),
        organization_id=str(state.auth.organization_id),
        system_role=getattr(state.user, "system_role", None),
    )


def _session_factory():
    from deerflow.persistence.engine import get_session_factory

    factory = get_session_factory()
    if factory is None:
        raise ToolError("Momo storage is not available right now.")
    return factory


async def visible_clients(session, identity: Identity, *, client_id: str | None = None) -> list[VisibleClient]:
    """The clients this caller may see. Fails closed: anything unclear is empty.

    Mirrors ``client_context._staff_client`` (active staff membership, canonical
    agency organization, owner/admin see all, members need an assignment) and
    additionally admits the ``contributor`` assignment role. A user holding a
    ``client_contact`` assignment, or the client system role, gets nothing.
    """
    from app.gateway.no_phi import configured_no_phi_slugs, operator_config, organization_is_no_phi
    from deerflow.persistence.clients.model import ClientAssignmentRow, ClientRow
    from deerflow.persistence.organizations.model import OrganizationMemberRow, OrganizationRow

    if identity.system_role == CLIENT_ROLE:
        return []
    if await organization_is_no_phi(identity.organization_id):
        return []
    slugs = configured_no_phi_slugs(operator_config())
    org = await session.get(OrganizationRow, identity.organization_id)
    member = await session.get(OrganizationMemberRow, (identity.organization_id, identity.user_id))
    if org is None or org.status != "active" or member is None or member.status != "active" or member.role not in _STAFF_ORG_ROLES:
        return []
    if bool(org.no_phi) or str(org.slug or "").strip().lower() in slugs:
        return []
    contact = await session.scalar(
        select(ClientAssignmentRow.client_id)
        .where(
            ClientAssignmentRow.organization_id == identity.organization_id,
            ClientAssignmentRow.user_id == identity.user_id,
            ClientAssignmentRow.role == "client_contact",
        )
        .limit(1)
    )
    if contact is not None:
        return []

    only_client: str | None = None
    agency = org
    if org.customer_client_id is not None:
        # A customer workspace is bound to exactly one client of an agency.
        bound = await session.get(ClientRow, org.customer_client_id)
        if bound is None or bound.organization_id == org.id:
            return []
        only_client = bound.id
        agency = await session.get(OrganizationRow, bound.organization_id)
    if agency is None or agency.status != "active" or agency.customer_client_id is not None:
        return []
    if bool(agency.no_phi) or str(agency.slug or "").strip().lower() in slugs:
        return []
    if agency.id != identity.organization_id and await organization_is_no_phi(agency.id):
        return []

    query = select(ClientRow).where(ClientRow.organization_id == agency.id, ClientRow.status == "active", ClientRow.no_phi.is_(False))
    if only_client is not None:
        query = query.where(ClientRow.id == only_client)
    if client_id is not None:
        query = query.where(ClientRow.id == client_id)
    rows = (await session.scalars(query.order_by(ClientRow.display_name, ClientRow.id))).all()
    if rows:
        candidate_ids = [row.id for row in rows]
        customer_orgs = (
            await session.execute(
                select(OrganizationRow.customer_client_id, OrganizationRow.no_phi, OrganizationRow.slug).where(
                    OrganizationRow.customer_client_id.in_(candidate_ids),
                    OrganizationRow.status == "active",
                )
            )
        ).all()
        flagged_clients = {
            cid
            for cid, org_no_phi, slug in customer_orgs
            if cid is not None and (bool(org_no_phi) or str(slug or "").strip().lower() in slugs)
        }
        if flagged_clients:
            rows = [row for row in rows if row.id not in flagged_clients]

    if member.role in _ADMIN_ORG_ROLES:
        return [VisibleClient(row.id, row.display_name, row.status, member.role) for row in rows]
    assignments = {
        a.client_id: a.role
        for a in (
            await session.scalars(
                select(ClientAssignmentRow).where(
                    ClientAssignmentRow.user_id == identity.user_id,
                    ClientAssignmentRow.organization_id == agency.id,
                    ClientAssignmentRow.role.in_(_ASSIGNED_ROLES),
                )
            )
        ).all()
    }
    return [VisibleClient(row.id, row.display_name, row.status, assignments[row.id]) for row in rows if row.id in assignments]


async def _require_client(identity: Identity, client_id: str) -> VisibleClient:
    cleaned = (client_id or "").strip()
    if not cleaned or len(cleaned) > 64:
        raise ToolError(_NOT_AVAILABLE)
    async with _session_factory()() as session:
        found = await visible_clients(session, identity, client_id=cleaned)
    if not found:
        raise ToolError(_NOT_AVAILABLE)
    return found[0]


def _cap(payload: dict[str, Any]) -> dict[str, Any]:
    limit = max_response_bytes()
    text = json.dumps(payload, default=str, ensure_ascii=False)
    size = len(text.encode("utf-8"))
    if size <= limit:
        return payload
    keep = max(256, limit - 600)
    return {
        "truncated": True,
        "original_bytes": size,
        "limit_bytes": limit,
        "note": "The response was larger than the size cap and was cut. Ask for less (a smaller limit or one client) to get it whole.",
        "partial_json": text[:keep],
    }


async def _audit(ctx: Context, identity: Identity | None, tool: str, client_id: str | None, outcome: str) -> None:
    """One log line per call plus a best-effort audit row. Never the payload."""
    logger.info(
        "momo_mcp call user=%s org=%s tool=%s client=%s outcome=%s",
        identity.user_id if identity else "-",
        identity.organization_id if identity else "-",
        tool,
        client_id or "-",
        outcome,
    )
    try:
        request = ctx.request_context.request
        audit_repo = request.app.state.audit_repo  # type: ignore[union-attr]
        if audit_repo is not None:
            await audit_repo.record(
                action="momo_mcp.tool_call",
                outcome=outcome,
                actor_user_id=identity.user_id if identity else None,
                organization_id=identity.organization_id if identity else None,
                target_type="client" if client_id else None,
                target_id=client_id,
                details={"tool": tool},
            )
    except Exception:  # audit must never break the call
        logger.debug("momo_mcp audit row skipped", exc_info=True)


async def _run(ctx: Context, tool: str, client_id: str | None, body) -> dict[str, Any]:
    """Authenticate, rate limit, run ``body(identity)``, audit, cap the result."""
    identity: Identity | None = None
    outcome = "ok"
    try:
        try:
            identity = _identity(ctx)
        except ToolError:
            outcome = "unauthenticated"
            raise
        wait = _limiter.check(identity.user_id, limit=rate_limit_per_minute())
        if wait:
            outcome = "rate_limited"
            raise ToolError(f"Rate limit reached ({rate_limit_per_minute()} calls per minute). Try again in {int(wait) + 1} seconds.")
        try:
            result = await body(identity)
        except ToolError:
            outcome = "denied"
            raise
        except Exception:
            outcome = "error"
            logger.exception("momo_mcp tool %s failed", tool)
            raise ToolError("Momo could not complete this request. Try again shortly.") from None
        return _cap(result)
    finally:
        await _audit(ctx, identity, tool, client_id, outcome)


async def _maybe_await(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


async def _load_engagement_snapshot(client_id: str) -> tuple[bool, dict[str, Any] | None]:
    """(module_present, snapshot). WP1 is imported lazily so this PR stands alone."""
    try:
        from deerflow.persistence.engagements.service import get_engagement_snapshot
    except ImportError:
        return False, None
    return True, await _maybe_await(get_engagement_snapshot(client_id))


def _current_week(snapshot: dict[str, Any], today: date | None = None) -> int:
    """The plan week containing today; else the latest logged week; else week 1."""
    today = today or date.today()
    weeks: list[tuple[int, date]] = []
    for entry in snapshot.get("week_plan") or []:
        try:
            weeks.append((int(entry["week"]), date.fromisoformat(str(entry["starts_on"]))))
        except (KeyError, TypeError, ValueError):
            continue
    started = [week for week, starts_on in sorted(weeks, key=lambda item: item[1]) if starts_on <= today]
    if started:
        return started[-1]
    logged = [int(item["week"]) for item in snapshot.get("work_log") or [] if isinstance(item, dict) and str(item.get("week", "")).isdigit()]
    return max(logged) if logged else 1


async def _build_weekly_preview(snapshot: dict[str, Any], week: int | None = None) -> tuple[bool, dict[str, Any] | None]:
    """(module_present, preview). Calls only WP2's pure builder; never its draft/approval writers.

    WP2 (``app.gateway.weekly_update``) exposes ``build_weekly_update(snapshot, week, dashboard_url)``
    returning a ``WeeklyUpdateDraft`` with ``to_dict()``.
    """
    try:
        weekly_update = importlib.import_module("app.gateway.weekly_update")
    except ImportError:
        return False, None
    builder = getattr(weekly_update, "build_weekly_update", None)
    if not callable(builder):
        return False, None
    target_week = week if week is not None and week > 0 else _current_week(snapshot)
    draft = await _maybe_await(builder(snapshot, target_week, snapshot.get("dashboard_url")))
    if hasattr(draft, "to_dict"):
        draft = draft.to_dict()
    return True, draft


def build_momo_mcp() -> FastMCP:
    """Build the FastMCP instance. One per app (a session manager runs once)."""
    mcp = FastMCP(
        "momo",
        instructions=("Momo is the agency's client workspace. These tools are read-only: they return stored data for the clients you are assigned to and never send, post, edit or approve anything."),
        stateless_http=True,
        json_response=True,
        streamable_http_path="/",
        # Every request must carry a bearer token checked by the gateway, so
        # Host/Origin allow-lists add nothing and would reject real hostnames.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    @mcp.tool(annotations=_READ_ONLY)
    async def list_my_clients(ctx: Context) -> dict[str, Any]:
        """List the active clients you can see in Momo: each client's id, name and your role on it.

        Account managers and contributors see only the clients they are assigned to.
        Owners and admins see every client of their agency. Read-only. Use the returned
        client_id with the other tools.
        """

        async def body(identity: Identity) -> dict[str, Any]:
            async with _session_factory()() as session:
                found = await visible_clients(session, identity)
            return {
                "count": len(found),
                "clients": [{"client_id": c.id, "name": c.display_name, "your_role": c.role} for c in found],
            }

        return await _run(ctx, "list_my_clients", None, body)

    @mcp.tool(annotations=_READ_ONLY)
    async def get_client_report_summary(
        ctx: Context,
        client_id: str,
        period: Literal["last_7d", "last_30d", "this_month", "last_month"] = "last_30d",
    ) -> dict[str, Any]:
        """Return the latest stored lead report summary for one client: lead, form, call and appointment counts for the period, plus connector and review counts.

        Reads what Momo has already stored; it does not call any ad or analytics platform live,
        so numbers are only as fresh as the last sync (see connectors_summary and data_state).
        A missing number means not available, not zero. Read-only.
        """

        async def body(identity: Identity) -> dict[str, Any]:
            client = await _require_client(identity, client_id)
            from deerflow.persistence.organizations.model import OrganizationRow
            from deerflow.persistence.reports.repository import ReportsRepository

            factory = _session_factory()
            async with factory() as session:
                workspace_ids = (
                    await session.scalars(
                        select(OrganizationRow.id)
                        .where(OrganizationRow.customer_client_id == client.id, OrganizationRow.status == "active")
                        .order_by(OrganizationRow.created_at, OrganizationRow.id)
                        .limit(2)
                    )
                ).all()
            if not workspace_ids:
                return {"client_id": client.id, "client_name": client.display_name, "available": False, "message": "No report workspace is set up for this client yet."}
            if len(workspace_ids) > 1:
                return {"client_id": client.id, "client_name": client.display_name, "available": False, "message": "Multiple report workspaces are bound to this client; resolve the binding conflict before reading reports."}
            workspace_id = workspace_ids[0]
            summary = await ReportsRepository(factory).get_summary(workspace_id, period=period)
            summary.pop("workspace_id", None)
            return {"client_id": client.id, "client_name": client.display_name, "available": True, "source": "stored report data, no live fetch", **summary}

        return await _run(ctx, "get_client_report_summary", client_id, body)

    @mcp.tool(annotations=_READ_ONLY)
    async def get_client_work_plan(ctx: Context, client_id: str, limit: int = 10) -> dict[str, Any]:
        """Return the internal work plans staff have recorded for one client, newest first (up to limit, max 25).

        Each plan is the staff-recorded plan on a client request (subject, request status, plan
        status and due date, plan body, revision, time recorded). It is staff-entered and unverified.
        Read-only; it does not change or approve any plan.
        """

        async def body(identity: Identity) -> dict[str, Any]:
            client = await _require_client(identity, client_id)
            from app.gateway.client_work_plan import work_plan_projection
            from deerflow.persistence.board.model import BoardPortalRow, BoardThreadRow

            capped = max(1, min(int(limit), 25))
            async with _session_factory()() as session:
                rows = (
                    await session.execute(
                        select(BoardThreadRow, BoardPortalRow)
                        .join(BoardPortalRow, BoardPortalRow.thread_id == BoardThreadRow.id)
                        .where(BoardThreadRow.client_id == client.id, BoardPortalRow.work_plan.is_not(None))
                        .order_by(BoardPortalRow.work_plan_updated_at.desc(), BoardThreadRow.id)
                        .limit(capped)
                    )
                ).all()
            plans = []
            for thread, portal in rows:
                projected = work_plan_projection(portal)
                plans.append(
                    {
                        "request_id": thread.id,
                        "subject": thread.subject,
                        "request_status": thread.status,
                        "revision": projected["revision"],
                        "plan": projected["plan"],
                        "recorded_at": projected["recorded_at"],
                        "verification": projected["verification"],
                    }
                )
            return {"client_id": client.id, "client_name": client.display_name, "count": len(plans), "plans": plans}

        return await _run(ctx, "get_client_work_plan", client_id, body)

    @mcp.tool(annotations=_READ_ONLY)
    async def get_engagement_snapshot(ctx: Context, client_id: str) -> dict[str, Any]:
        """Return the engagement record for one client: signed scope, kickoff, promises with status, week plan, work log and next call.

        Read-only. Answers "not available yet" until Momo's engagement records are installed on
        this server, and says so plainly when a client has no engagement record yet.
        """

        async def body(identity: Identity) -> dict[str, Any]:
            client = await _require_client(identity, client_id)
            present, snapshot = await _load_engagement_snapshot(client.id)
            if not present:
                return {"client_id": client.id, "available": False, "message": "Engagement records are not available yet on this Momo server."}
            if snapshot is None:
                return {"client_id": client.id, "available": True, "snapshot": None, "message": "No engagement record exists for this client yet."}
            return {"client_id": client.id, "client_name": client.display_name, "available": True, "snapshot": snapshot}

        return await _run(ctx, "get_engagement_snapshot", client_id, body)

    @mcp.tool(annotations=_READ_ONLY)
    async def preview_weekly_update(ctx: Context, client_id: str, week: int | None = None) -> dict[str, Any]:
        """Preview this week's client update built from the engagement record: a short status note, shipped / blocked / next, and any promise that is due without evidence.

        Preview only. It does not create a draft, queue an approval, or send anything. Answers
        "not available yet" until Momo's weekly update and engagement records are installed on this server.
        """

        async def body(identity: Identity) -> dict[str, Any]:
            client = await _require_client(identity, client_id)
            present, snapshot = await _load_engagement_snapshot(client.id)
            if not present:
                return {"client_id": client.id, "available": False, "message": "The weekly update preview is not available yet on this Momo server (engagement records are missing)."}
            if snapshot is None:
                return {"client_id": client.id, "available": True, "preview": None, "message": "No engagement record exists for this client yet, so there is nothing to preview."}
            try:
                built, preview = await _build_weekly_preview(snapshot, week)
            except ValueError as exc:
                return {"client_id": client.id, "available": True, "preview": None, "message": f"No preview for that week: {exc}"}
            if not built:
                return {"client_id": client.id, "available": False, "message": "The weekly update preview is not available yet on this Momo server."}
            return {"client_id": client.id, "client_name": client.display_name, "available": True, "sends_anything": False, "preview": preview}

        return await _run(ctx, "preview_weekly_update", client_id, body)

    return mcp


class _MomoMcpEndpoint:
    """ASGI endpoint: gate on the gateway-resolved identity, then hand to FastMCP."""

    def __init__(self, mcp: FastMCP) -> None:
        self._mcp = mcp

    async def __call__(self, scope, receive, send) -> None:
        reason = _gate_reason(Request(scope, receive).state)
        if reason is not None:
            await JSONResponse(status_code=403, content={"detail": reason})(scope, receive, send)
            return
        await self._mcp.session_manager.handle_request(scope, receive, send)


def mount_momo_mcp(app: FastAPI) -> FastMCP:
    """Mount the server at ``/api/momo-mcp`` on the gateway app.

    Authentication, org pinning, the client-role boundary and PAT route policy
    all come from the gateway middleware; this only adds the route and runs the
    MCP session manager inside the app lifespan.
    """
    mcp = build_momo_mcp()
    mcp.streamable_http_app()  # creates mcp.session_manager
    app.router.routes.append(Route(MOMO_MCP_PATH, endpoint=_MomoMcpEndpoint(mcp), include_in_schema=False))

    original_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan_with_momo_mcp(a):
        async with original_lifespan(a) as state, mcp.session_manager.run():
            yield state

    app.router.lifespan_context = lifespan_with_momo_mcp
    app.state.momo_mcp = mcp
    return mcp
