"""Tests for the read-only Momo MCP server (app/mcp_server).

Everything here is synthetic: invented users, clients and tokens in a throwaway
SQLite database, driven through the real AuthMiddleware and CSRF middleware.
The server is exercised over its HTTP surface with raw JSON-RPC.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import types
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from starlette.testclient import TestClient

import deerflow.persistence.models  # noqa: F401  (register every table)
from app.gateway.auth.pat import generate_pat_token, pat_token_digest
from app.gateway.auth_middleware import AuthMiddleware
from app.gateway.csrf_middleware import CSRFMiddleware
from app.mcp_server import MOMO_MCP_PATH, TOOL_NAMES, mount_momo_mcp
from app.mcp_server import server as momo_server
from deerflow.config.authorization_config import AuthorizationConfig
from deerflow.persistence.base import Base
from deerflow.persistence.board.model import BoardPortalRow, BoardThreadRow
from deerflow.persistence.clients.model import ClientAssignmentRow, ClientRow
from deerflow.persistence.organizations.model import OrganizationMemberRow, OrganizationRow
from deerflow.persistence.personal_access_tokens import PersonalAccessTokenRepository
from deerflow.persistence.personal_access_tokens.model import PersonalAccessTokenRow

JWT_SECRET = "test-momo-mcp-jwt-secret-0123456789abcdef"
AGENCY = "org-agency"
OTHER_AGENCY = "org-other-agency"
CUSTOMER_WS_A = "org-customer-alpha"
HEADERS = {"Accept": "application/json, text/event-stream"}
UNAVAILABLE = momo_server._NOT_AVAILABLE

USERS = {
    "am-one": "user",
    "am-two": "user",
    "owner-one": "user",
    "plain-member": "user",
    "contact-one": "user",
    "client-user": "client",
}


class _Provider:
    def __init__(self) -> None:
        self._users = {uid: SimpleNamespace(id=uid, email=f"{uid}@example.test", system_role=role, needs_setup=False, token_version=0, oauth_provider=None, password_hash=None) for uid, role in USERS.items()}

    async def get_user(self, user_id: str):
        return self._users.get(str(user_id))


async def _seed(sf) -> dict[str, str]:
    now = datetime.now(UTC)
    tokens: dict[str, str] = {}
    async with sf() as session:
        for oid, name, customer in [(AGENCY, "Synthetic Agency", None), (OTHER_AGENCY, "Other Synthetic Agency", None), (CUSTOMER_WS_A, "Alpha workspace", "client-a")]:
            session.add(OrganizationRow(id=oid, slug=oid, name=name, status="active", storage_user_id=f"storage-{oid}", customer_client_id=customer, created_at=now, updated_at=now))
        for uid, role in [("am-one", "member"), ("am-two", "member"), ("owner-one", "owner"), ("plain-member", "member"), ("contact-one", "member"), ("client-user", "member")]:
            session.add(OrganizationMemberRow(organization_id=AGENCY, user_id=uid, role=role, status="active", created_at=now, updated_at=now))
        session.add(OrganizationMemberRow(organization_id=CUSTOMER_WS_A, user_id="owner-one", role="owner", status="active", created_at=now, updated_at=now))
        session.add(ClientRow(id="client-a", organization_id=AGENCY, display_name="Synthetic Client Alpha", status="active"))
        session.add(ClientRow(id="client-b", organization_id=AGENCY, display_name="Synthetic Client Beta", status="active"))
        session.add(ClientRow(id="client-c", organization_id=AGENCY, display_name="Synthetic Client Gamma", status="active"))
        session.add(ClientRow(id="client-z", organization_id=OTHER_AGENCY, display_name="Synthetic Client Zeta", status="active"))
        for client_id, user_id, role in [
            ("client-a", "am-one", "account_manager"),
            ("client-b", "am-two", "account_manager"),
            ("client-b", "am-one", "contributor"),
            ("client-a", "contact-one", "client_contact"),
            ("client-c", "contact-one", "account_manager"),
        ]:
            session.add(ClientAssignmentRow(client_id=client_id, user_id=user_id, organization_id=AGENCY, role=role))
        for tid, client_id, subject, marker in [("t-a1", "client-a", "Alpha landing page", "ALPHA-PLAN-MARKER"), ("t-b1", "client-b", "Beta ad refresh", "BETA-PLAN-MARKER")]:
            session.add(BoardThreadRow(id=tid, organization_id=AGENCY, client_id=client_id, kind="post", status="open", subject=subject))
            session.add(
                BoardPortalRow(
                    thread_id=tid,
                    organization_id=AGENCY,
                    actor_id="owner-one",
                    submission_key=f"key-{tid}",
                    submission_hash="h" * 8,
                    work_plan={"status": "in_progress", "due_at": "2026-12-20", "steps": [marker]},
                    work_plan_revision=2,
                    work_plan_updated_by_user_id="owner-one",
                    work_plan_updated_at=now,
                )
            )
        # A portal row with no plan must not show up as a work plan.
        session.add(BoardThreadRow(id="t-a2", organization_id=AGENCY, client_id="client-a", kind="post", status="open", subject="Alpha no plan"))
        session.add(BoardPortalRow(thread_id="t-a2", organization_id=AGENCY, actor_id="owner-one", submission_key="key-t-a2", submission_hash="h" * 8))
        await session.commit()

    async def mint(name: str, user_id: str, org: str, scopes: list[str]) -> None:
        token = generate_pat_token()
        tokens[name] = token
        async with sf() as session:
            session.add(
                PersonalAccessTokenRow(
                    id=f"pat-{name}",
                    user_id=user_id,
                    organization_id=org,
                    name=name,
                    token_digest=pat_token_digest(token),
                    scopes=sorted(scopes),
                    created_at=now,
                )
            )
            await session.commit()

    read = ["clients:read"]
    for name, uid in [("am-one", "am-one"), ("am-two", "am-two"), ("owner", "owner-one"), ("plain", "plain-member"), ("contact", "contact-one"), ("client", "client-user")]:
        await mint(name, uid, AGENCY, read)
    await mint("am-one-no-scope", "am-one", AGENCY, ["threads:read"])
    await mint("owner-customer-ws", "owner-one", CUSTOMER_WS_A, read)
    return tokens


@pytest.fixture(autouse=True)
def _config(monkeypatch):
    monkeypatch.setattr("app.gateway.authz._get_route_authorization_config", lambda: AuthorizationConfig())
    monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "")
    from app.gateway.auth.config import AuthConfig, set_auth_config

    set_auth_config(AuthConfig(jwt_secret=JWT_SECRET, token_expiry_days=7))
    momo_server._limiter.reset()
    for name in ("MOMO_MCP_RATE_LIMIT_PER_MINUTE", "MOMO_MCP_MAX_RESPONSE_BYTES"):
        monkeypatch.delenv(name, raising=False)
    # WP1 and WP2 may or may not be merged: pin both as missing unless a test installs fakes.
    monkeypatch.setitem(sys.modules, "deerflow.persistence.engagements.service", None)
    monkeypatch.setitem(sys.modules, "app.gateway.weekly_update", None)


@pytest.fixture
def env(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/momo-mcp.db", poolclass=NullPool)

    async def create_tables() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(create_tables())
    sf = async_sessionmaker(engine, expire_on_commit=False)
    tokens = asyncio.run(_seed(sf))
    monkeypatch.setattr("deerflow.persistence.engine.get_session_factory", lambda: sf)
    provider = _Provider()
    monkeypatch.setattr("app.gateway.deps.get_local_provider", lambda: provider)
    monkeypatch.setattr("app.gateway.routers.auth.get_local_provider", lambda: provider)

    app = FastAPI()
    app.add_middleware(AuthMiddleware)
    app.add_middleware(CSRFMiddleware)
    app.state.pat_repo = PersonalAccessTokenRepository(sf)
    app.state.audit_repo = None
    mount_momo_mcp(app)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, tokens=tokens, sf=sf, app=app)
    asyncio.run(engine.dispose())


def rpc(env, token: str | None, method: str, params: dict | None = None):
    headers = dict(HEADERS)
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return env.client.post(MOMO_MCP_PATH, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}, headers=headers)


def call(env, who: str, tool: str, **arguments):
    """Return (is_error, payload_or_message) for one tool call."""
    response = rpc(env, env.tokens[who], "tools/call", {"name": tool, "arguments": arguments})
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    if result.get("isError"):
        return True, result["content"][0]["text"]
    return False, result["structuredContent"]


def client_ids(env, who: str) -> set[str]:
    error, payload = call(env, who, "list_my_clients")
    assert not error, payload
    return {c["client_id"] for c in payload["clients"]}


# --- authentication ---------------------------------------------------------


def test_auth_required(env):
    # With no credential at all the gateway's CSRF layer answers first (403); with the CSRF
    # pair present AuthMiddleware answers 401. Either way nothing reaches the MCP server.
    assert rpc(env, None, "tools/list").status_code in (401, 403)
    from app.gateway.csrf_middleware import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, generate_csrf_token

    csrf = generate_csrf_token()
    env.client.cookies.set(CSRF_COOKIE_NAME, csrf)
    response = env.client.post(MOMO_MCP_PATH, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers={**HEADERS, CSRF_HEADER_NAME: csrf})
    assert response.status_code == 401
    env.client.cookies.clear()


def test_wrong_token_rejected(env):
    assert rpc(env, "dfp_" + "x" * 43, "tools/list").status_code == 401
    assert rpc(env, "not-a-token", "tools/list").status_code == 401


def test_token_without_clients_read_scope_denied(env):
    response = rpc(env, env.tokens["am-one-no-scope"], "tools/list")
    assert response.status_code == 403
    assert "clients:read" in response.json()["detail"]


def test_session_cookie_caller_denied_even_with_csrf(env):
    from app.gateway.auth import create_access_token
    from app.gateway.auth_middleware import WORKSPACE_COOKIE_NAME
    from app.gateway.csrf_middleware import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, generate_csrf_token

    csrf = generate_csrf_token()
    env.client.cookies.set("access_token", create_access_token("owner-one", token_version=0))
    env.client.cookies.set(CSRF_COOKIE_NAME, csrf)
    env.client.cookies.set(WORKSPACE_COOKIE_NAME, AGENCY)
    response = env.client.post(MOMO_MCP_PATH, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers={**HEADERS, CSRF_HEADER_NAME: csrf})
    assert response.status_code == 403
    assert "personal access token" in response.json()["detail"]


def test_client_role_denied(env):
    response = rpc(env, env.tokens["client"], "tools/list")
    assert response.status_code == 403
    response = rpc(env, env.tokens["client"], "tools/call", {"name": "list_my_clients", "arguments": {}})
    assert response.status_code == 403


def test_unlisted_subpath_is_not_pat_reachable(env):
    response = env.client.post(f"{MOMO_MCP_PATH}/extra", json={}, headers={**HEADERS, "Authorization": f"Bearer {env.tokens['owner']}"})
    assert response.status_code == 403


# --- scoping ----------------------------------------------------------------


def test_account_managers_see_only_their_clients(env):
    assert client_ids(env, "am-one") == {"client-a", "client-b"}  # account_manager on a, contributor on b
    assert client_ids(env, "am-two") == {"client-b"}


def test_other_managers_client_is_indistinguishable_from_missing(env):
    error, missing = call(env, "am-two", "get_client_work_plan", client_id="does-not-exist")
    assert error and missing.endswith(UNAVAILABLE)
    _, foreign = call(env, "am-two", "get_client_work_plan", client_id="client-a")
    assert foreign == missing
    for tool in ("get_client_work_plan", "get_client_report_summary", "get_engagement_snapshot", "preview_weekly_update"):
        error, message = call(env, "am-two", tool, client_id="client-a")  # am-two is not on client-a
        assert error and message.endswith(UNAVAILABLE), tool


def test_work_plans_are_per_client(env):
    error, payload = call(env, "am-one", "get_client_work_plan", client_id="client-a")
    assert not error
    assert [p["request_id"] for p in payload["plans"]] == ["t-a1"]  # no-plan thread t-a2 excluded
    assert payload["plans"][0]["verification"] == "staff_recorded_unverified"
    assert "BETA-PLAN-MARKER" not in str(payload)
    error, payload = call(env, "am-two", "get_client_work_plan", client_id="client-b")
    assert not error and "BETA-PLAN-MARKER" in str(payload) and "ALPHA-PLAN-MARKER" not in str(payload)


def test_owner_sees_every_client_of_own_agency_but_not_another_agency(env):
    assert client_ids(env, "owner") == {"client-a", "client-b", "client-c"}
    error, message = call(env, "owner", "get_client_work_plan", client_id="client-z")
    assert error and message.endswith(UNAVAILABLE)


def test_member_without_assignment_sees_nothing(env):
    assert client_ids(env, "plain") == set()


def test_client_contact_assignment_gets_nothing(env):
    # contact-one is also account_manager on client-c, but a client_contact assignment denies the whole staff surface.
    assert client_ids(env, "contact") == set()
    error, message = call(env, "contact", "get_client_work_plan", client_id="client-c")
    assert error and message.endswith(UNAVAILABLE)


def test_customer_workspace_pat_is_limited_to_its_one_client(env):
    assert client_ids(env, "owner-customer-ws") == {"client-a"}


def test_report_summary_reads_stored_data_and_reports_missing_workspace(env):
    error, payload = call(env, "am-one", "get_client_report_summary", client_id="client-a", period="last_7d")
    assert not error
    assert payload["available"] is True and payload["period"] == "last_7d"
    assert "workspace_id" not in payload and payload["source"] == "stored report data, no live fetch"
    assert "kpis" in payload and "connectors_summary" in payload
    error, payload = call(env, "am-one", "get_client_report_summary", client_id="client-b")
    assert not error and payload["available"] is False
    error, _ = call(env, "am-one", "get_client_report_summary", client_id="client-a", period="forever")
    assert error


# --- lazy WP1 / WP2 coupling ------------------------------------------------


def test_lazy_tools_say_not_available_yet_when_modules_missing(env):
    error, payload = call(env, "am-one", "get_engagement_snapshot", client_id="client-a")
    assert not error and payload["available"] is False and "not available yet" in payload["message"]
    error, payload = call(env, "am-one", "preview_weekly_update", client_id="client-a")
    assert not error and payload["available"] is False and "not available yet" in payload["message"]


def test_lazy_tools_use_wp1_and_wp2_when_present(env, monkeypatch):
    seen: dict[str, object] = {}

    def get_engagement_snapshot(client_id):
        seen["snapshot_for"] = client_id
        return {"client_id": client_id, "promises": [], "dashboard_url": None}

    class FakeDraft:
        def __init__(self, week):
            self.week = week

        def to_dict(self):
            return {"week": self.week, "status_line": "Everything is on track.", "bullets": ["a", "b"]}

    def build_weekly_update(snapshot, week, dashboard_url):
        seen["preview_input"] = snapshot
        seen["week"] = week
        return FakeDraft(week)

    service = types.ModuleType("deerflow.persistence.engagements.service")
    service.get_engagement_snapshot = get_engagement_snapshot
    weekly = types.ModuleType("app.gateway.weekly_update")
    weekly.build_weekly_update = build_weekly_update
    # A WP2 writer that must never be called by a read-only preview.
    weekly.create_weekly_update_draft = lambda *a, **k: pytest.fail("preview must not create drafts")
    monkeypatch.setitem(sys.modules, "deerflow.persistence.engagements.service", service)
    monkeypatch.setitem(sys.modules, "app.gateway.weekly_update", weekly)

    error, payload = call(env, "am-one", "get_engagement_snapshot", client_id="client-a")
    assert not error and payload["available"] is True and payload["snapshot"]["client_id"] == "client-a"
    error, payload = call(env, "am-one", "preview_weekly_update", client_id="client-a")
    assert not error and payload["sends_anything"] is False and payload["preview"]["bullets"] == ["a", "b"]
    assert seen["preview_input"]["client_id"] == "client-a" and seen["week"] == 1
    error, payload = call(env, "am-one", "preview_weekly_update", client_id="client-a", week=3)
    assert not error and payload["preview"]["week"] == 3
    # Scoping still applies before any lazy module is consulted.
    seen.clear()
    error, _ = call(env, "am-two", "get_engagement_snapshot", client_id="client-a")
    assert error and "snapshot_for" not in seen


# --- read-only surface, limits, audit ---------------------------------------


def test_only_the_five_read_only_tools_are_registered(env):
    response = rpc(env, env.tokens["am-one"], "tools/list")
    assert response.status_code == 200
    tools = response.json()["result"]["tools"]
    assert tuple(t["name"] for t in tools) == TOOL_NAMES
    assert set(TOOL_NAMES) == {"list_my_clients", "get_client_report_summary", "get_client_work_plan", "get_engagement_snapshot", "preview_weekly_update"}
    for tool in tools:
        assert tool["annotations"]["readOnlyHint"] is True and tool["annotations"]["destructiveHint"] is False
        assert tool["description"].strip()
        assert not tool["name"].startswith(("create", "update", "delete", "send", "post", "approve", "edit", "set"))
    # Prompts and resources are not part of the surface either.
    assert rpc(env, env.tokens["am-one"], "tools/call", {"name": "send_email", "arguments": {}}).json()["result"]["isError"] is True


def test_rate_limit(env, monkeypatch):
    monkeypatch.setenv("MOMO_MCP_RATE_LIMIT_PER_MINUTE", "2")
    assert call(env, "am-one", "list_my_clients")[0] is False
    assert call(env, "am-one", "list_my_clients")[0] is False
    error, message = call(env, "am-one", "list_my_clients")
    assert error and "Rate limit" in message
    assert call(env, "am-two", "list_my_clients")[0] is False  # per user, not global


def test_response_size_cap(env, monkeypatch):
    monkeypatch.setenv("MOMO_MCP_MAX_RESPONSE_BYTES", "150")
    error, payload = call(env, "owner", "list_my_clients")
    assert not error and payload["truncated"] is True and payload["limit_bytes"] == 150
    assert len(str(payload).encode()) < 1500


def test_audit_line_has_user_tool_client_and_no_payload(env, caplog):
    with caplog.at_level(logging.INFO, logger=momo_server.logger.name):
        call(env, "am-one", "get_client_work_plan", client_id="client-a")
        call(env, "am-two", "get_client_work_plan", client_id="client-a")
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("momo_mcp call")]
    assert any("user=am-one" in line and "tool=get_client_work_plan" in line and "client=client-a" in line and "outcome=ok" in line for line in lines)
    assert any("user=am-two" in line and "client=client-a" in line and "outcome=denied" in line for line in lines)
    assert not any("ALPHA-PLAN-MARKER" in line or "Synthetic Client" in line for line in lines)


def test_audit_row_is_written_when_audit_repo_exists(env):
    recorded: list[dict] = []

    class _Audit:
        async def record(self, **kwargs):
            recorded.append(kwargs)

    env.app.state.audit_repo = _Audit()
    call(env, "am-one", "get_client_work_plan", client_id="client-a")
    assert recorded and recorded[0]["action"] == "momo_mcp.tool_call"
    assert recorded[0]["actor_user_id"] == "am-one" and recorded[0]["target_id"] == "client-a"
    assert recorded[0]["details"] == {"tool": "get_client_work_plan"}


def test_rate_limiter_window_slides():
    limiter = momo_server._RateLimiter()
    assert limiter.check("u", limit=1, now=0.0) == 0.0
    assert limiter.check("u", limit=1, now=10.0) > 0
    assert limiter.check("u", limit=1, now=61.0) == 0.0


def test_stdio_bridge_requires_token_and_https():
    from app.mcp_server.__main__ import read_settings

    with pytest.raises(SystemExit):
        read_settings({"MOMO_MCP_URL": "https://momo.example.com/api/momo-mcp"})
    with pytest.raises(SystemExit):
        read_settings({"MOMO_MCP_URL": "http://momo.example.com/api/momo-mcp", "MOMO_MCP_TOKEN": "dfp_x"})
    assert read_settings({"MOMO_MCP_URL": "http://localhost:8001/api/momo-mcp", "MOMO_MCP_TOKEN": "dfp_x"})[1] == "dfp_x"


def test_current_week_uses_the_plan_week_containing_today():
    from datetime import date as _date

    from app.mcp_server.server import _current_week

    snapshot = {"week_plan": [{"week": 1, "starts_on": "2026-01-05"}, {"week": 2, "starts_on": "2026-01-12"}], "work_log": []}
    assert _current_week(snapshot, _date(2026, 1, 13)) == 2
    assert _current_week(snapshot, _date(2025, 12, 1)) == 1
    assert _current_week({"week_plan": [], "work_log": [{"week": 4}]}, _date(2026, 1, 1)) == 4
    assert _current_week({}, _date(2026, 1, 1)) == 1


def test_no_phi_clients_and_workspaces_are_excluded_from_momo_mcp(env, monkeypatch):
    from sqlalchemy import update

    # Flag client-a as no_phi directly on ClientRow.
    async def flag_client_a():
        async with env.sf() as session:
            await session.execute(update(ClientRow).where(ClientRow.id == "client-a").values(no_phi=True))
            await session.commit()

    asyncio.run(flag_client_a())

    # Neither owner nor assigned AM sees client-a in list_my_clients or any per-client tool.
    err, listed = call(env, "owner", "list_my_clients")
    assert not err
    assert {c["client_id"] for c in listed["clients"]} == {"client-b", "client-c"}

    for tool_name, kwargs in [
        ("get_client_report_summary", {"client_id": "client-a"}),
        ("get_client_work_plan", {"client_id": "client-a"}),
        ("get_engagement_snapshot", {"client_id": "client-a"}),
        ("preview_weekly_update", {"client_id": "client-a"}),
    ]:
        for who in ("am-one", "owner", "owner-customer-ws"):
            is_err, msg = call(env, who, tool_name, **kwargs)
            assert is_err and UNAVAILABLE in msg, (tool_name, who, msg)

    # A bound customer workspace flagged no_phi also excludes its client even when ClientRow.no_phi is False.
    async def flag_customer_ws_and_unflag_row():
        async with env.sf() as session:
            await session.execute(update(ClientRow).where(ClientRow.id == "client-a").values(no_phi=False))
            await session.execute(update(OrganizationRow).where(OrganizationRow.id == CUSTOMER_WS_A).values(no_phi=True))
            await session.commit()

    asyncio.run(flag_customer_ws_and_unflag_row())
    err, listed_after = call(env, "owner", "list_my_clients")
    assert not err
    assert "client-a" not in {c["client_id"] for c in listed_after["clients"]}
    is_err, msg = call(env, "am-one", "get_client_work_plan", client_id="client-a")
    assert is_err and UNAVAILABLE in msg

    # Flagging the agency workspace itself hides every client.
    async def flag_agency():
        async with env.sf() as session:
            await session.execute(update(OrganizationRow).where(OrganizationRow.id == AGENCY).values(no_phi=True))
            await session.commit()

    asyncio.run(flag_agency())
    err, empty = call(env, "owner", "list_my_clients")
    assert not err and empty["clients"] == []


def test_dual_bound_report_workspaces_refuse_instead_of_picking_oldest(env):
    now = datetime.now(UTC)

    async def bind_second_ws():
        async with env.sf() as session:
            session.add(
                OrganizationRow(
                    id="org-customer-alpha-2",
                    slug="org-customer-alpha-2",
                    name="Alpha workspace 2",
                    status="active",
                    storage_user_id="storage-org-customer-alpha-2",
                    customer_client_id="client-a",
                    created_at=now,
                    updated_at=now,
                )
            )
            await session.commit()

    asyncio.run(bind_second_ws())
    is_err, payload = call(env, "owner", "get_client_report_summary", client_id="client-a")
    assert not is_err
    assert payload["available"] is False
    assert "Multiple report workspaces" in payload["message"]
