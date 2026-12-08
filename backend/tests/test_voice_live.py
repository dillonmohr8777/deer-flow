"""Tests for /api/workspace-voice/status and WS /api/workspace-voice/live."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from org_isolation_fixtures import ORG_A, ORG_B, ORG_S, STORAGE_USERS, USER_A, USER_B, auth_headers, org_world  # noqa: F401
from sqlalchemy import update
from starlette.websockets import WebSocketDisconnect

from app.gateway.auth_middleware import AuthMiddleware
from app.gateway.client_boundary import is_client_allowed_route
from app.gateway.deps import get_config
from app.gateway.routers import voice_live
from deerflow.persistence.approvals.model import PendingActionRow
from deerflow.persistence.audit_events import AuditEventRepository
from deerflow.persistence.clients.model import ClientRow
from deerflow.persistence.organizations.model import OrganizationRow
from deerflow.persistence.projects.model import ProjectRow
from deerflow.persistence.user.model import UserRow

STATUS_URL = "/api/workspace-voice/status"
LIVE_WS_URL = "/api/workspace-voice/live"
SYNTHETIC_API_KEY = "synthetic-live-api-key-not-real-0000"


def _app(sf, *, no_phi_slugs: tuple[str, ...] = ()):
    app = FastAPI()
    app.add_middleware(AuthMiddleware)
    app.state.audit_repo = AuditEventRepository(sf)
    app.include_router(voice_live.router)
    app.dependency_overrides[get_config] = lambda: SimpleNamespace(no_phi=SimpleNamespace(organization_slugs=no_phi_slugs))
    return app


def _http(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.fixture(autouse=True)
def _clean_env_and_limits(monkeypatch):
    voice_live.reset_session_limits()
    monkeypatch.delenv(voice_live.GEMINI_LIVE_API_KEY_ENV, raising=False)
    monkeypatch.delenv(voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV, raising=False)
    monkeypatch.delenv("BUFFER_API_KEY", raising=False)
    monkeypatch.delenv("BUFFER_DRY_RUN", raising=False)
    monkeypatch.delenv("BUFFER_WORKSPACE_CHANNELS", raising=False)
    monkeypatch.delenv("BUFFER_WORKSPACE_ORGANIZATIONS", raising=False)
    yield
    voice_live.reset_session_limits()


class _FakeGeminiWS:
    """In-memory stand-in for Gemini Live upstream WebSocket."""

    def __init__(self, scripted_messages: list[dict] | None = None) -> None:
        self.sent: list[dict] = []
        self._incoming: list[dict] = [{"setupComplete": {}}] + list(scripted_messages or [])
        self._idx = 0

    async def send(self, payload: str) -> None:
        self.sent.append(json.loads(payload))

    async def recv(self) -> str:
        if self._idx >= len(self._incoming):
            raise RuntimeError("No more scripted messages")
        msg = self._incoming[self._idx]
        self._idx += 1
        return json.dumps(msg)

    def __aiter__(self):
        return self

    async def __anext__(self) -> str:
        if self._idx >= len(self._incoming):
            raise StopAsyncIteration
        msg = self._incoming[self._idx]
        self._idx += 1
        return json.dumps(msg)


def test_workspace_voice_routes_are_never_client_allowed():
    assert not is_client_allowed_route("GET", STATUS_URL)
    assert not is_client_allowed_route("POST", STATUS_URL)
    assert not is_client_allowed_route("GET", LIVE_WS_URL)


@pytest.mark.asyncio
async def test_status_requires_auth_and_blocks_client_role(org_world, monkeypatch):  # noqa: F811
    monkeypatch.setenv(voice_live.GEMINI_LIVE_API_KEY_ENV, SYNTHETIC_API_KEY)
    monkeypatch.setenv(voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV, ORG_S)
    async with org_world() as session:
        await session.execute(update(UserRow).where(UserRow.id == USER_B).values(system_role="client"))
        await session.commit()

    async def _user_with_role(request):
        uid = request.cookies["access_token"]
        role = "client" if uid == USER_B else "user"
        return SimpleNamespace(id=uid, system_role=role, email=f"{uid}@example.com")

    monkeypatch.setattr("app.gateway.deps.get_current_user_from_request", _user_with_role)

    async with _http(_app(org_world)) as client:
        unauth = await client.get(STATUS_URL)
        as_client = await client.get(STATUS_URL, headers=auth_headers(USER_B, ORG_B))
    assert unauth.status_code == 401
    assert as_client.status_code == 403


@pytest.mark.asyncio
async def test_status_fails_closed_without_key_or_explicit_org_allowlist(org_world, monkeypatch):  # noqa: F811
    async with _http(_app(org_world)) as client:
        no_env = await client.get(STATUS_URL, headers=auth_headers(USER_A, ORG_S))
        assert no_env.status_code == 200
        assert no_env.json() == {"enabled": False}
        assert no_env.headers["cache-control"] == "no-store"

        monkeypatch.setenv(voice_live.GEMINI_LIVE_API_KEY_ENV, SYNTHETIC_API_KEY)
        monkeypatch.setenv(voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV, "*")
        wildcard = await client.get(STATUS_URL, headers=auth_headers(USER_A, ORG_S))
        assert wildcard.json() == {"enabled": False}

        monkeypatch.setenv(voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV, ORG_A)
        wrong_org = await client.get(STATUS_URL, headers=auth_headers(USER_A, ORG_S))
        assert wrong_org.json() == {"enabled": False}

        monkeypatch.setenv(voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV, ORG_S)
        allowed = await client.get(STATUS_URL, headers=auth_headers(USER_A, ORG_S))
        assert allowed.status_code == 200
        body = allowed.json()
        assert body["enabled"] is True
        assert body["workspace_id"] == ORG_S
        assert body["workspace_name"] == "Shared S"
        assert SYNTHETIC_API_KEY not in allowed.text


@pytest.mark.asyncio
async def test_status_fails_closed_on_no_phi_organization_or_bound_client(org_world, monkeypatch):  # noqa: F811
    monkeypatch.setenv(voice_live.GEMINI_LIVE_API_KEY_ENV, SYNTHETIC_API_KEY)
    monkeypatch.setenv(voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV, ORG_S)

    async with org_world() as session:
        await session.execute(update(OrganizationRow).where(OrganizationRow.id == ORG_S).values(no_phi=True))
        await session.commit()

    async with _http(_app(org_world)) as client:
        blocked = await client.get(STATUS_URL, headers=auth_headers(USER_A, ORG_S))
    assert blocked.status_code == 200
    assert blocked.json() == {"enabled": False}

    # Unset org.no_phi but bind a no_phi ClientRow -> must still stay closed.
    now = datetime.now(UTC)
    async with org_world() as session:
        session.add(ClientRow(id="client-health", organization_id=ORG_S, display_name="Health Clinic", no_phi=True, created_at=now, updated_at=now))
        await session.execute(update(OrganizationRow).where(OrganizationRow.id == ORG_S).values(no_phi=False, customer_client_id="client-health"))
        await session.commit()

    async with _http(_app(org_world)) as client:
        blocked_client = await client.get(STATUS_URL, headers=auth_headers(USER_A, ORG_S))
    assert blocked_client.json() == {"enabled": False}


def test_ws_rejects_cross_origin_unauth_and_non_allowlisted(org_world, monkeypatch):  # noqa: F811
    monkeypatch.setenv(voice_live.GEMINI_LIVE_API_KEY_ENV, SYNTHETIC_API_KEY)
    monkeypatch.setenv(voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV, ORG_S)

    async def fake_ws_auth(websocket):
        uid = websocket.cookies.get("access_token")
        if not uid:
            return None
        return SimpleNamespace(id=uid, system_role="user", email=f"{uid}@example.com")

    monkeypatch.setattr(voice_live, "_authenticate_ws", fake_ws_auth)
    client = TestClient(_app(org_world))

    # Cross-origin rejected with 4403
    with pytest.raises(WebSocketDisconnect) as exc_origin:
        with client.websocket_connect(LIVE_WS_URL, headers={**auth_headers(USER_A, ORG_S), "Origin": "https://evil.example"}):
            pass
    assert exc_origin.value.code == 4403

    # Missing cookie rejected with 4401
    with pytest.raises(WebSocketDisconnect) as exc_unauth:
        with client.websocket_connect(LIVE_WS_URL):
            pass
    assert exc_unauth.value.code == 4401

    # Non-allowlisted org rejected with 4403
    with pytest.raises(WebSocketDisconnect) as exc_org:
        with client.websocket_connect(LIVE_WS_URL, headers=auth_headers(USER_A, ORG_A)):
            pass
    assert exc_org.value.code == 4403


@pytest_asyncio.fixture
async def seeded_voice_world(org_world):  # noqa: F811
    now = datetime.now(UTC)
    async with org_world() as session:
        session.add(ClientRow(id="client-phi", organization_id=ORG_S, display_name="Clinic PHI", no_phi=True, created_at=now, updated_at=now))
        session.add(
            ProjectRow(
                id="proj-public",
                user_id=STORAGE_USERS[ORG_S],
                organization_id=ORG_S,
                name="Sandbox Launch",
                instructions="Launch preview staged, DNS held.",
                status="active",
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            ProjectRow(
                id="proj-phi-excluded",
                user_id=STORAGE_USERS[ORG_S],
                organization_id=ORG_S,
                client_id="client-phi",
                name="Health Excluded Project",
                instructions="Never expose to free tier voice.",
                status="active",
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            ProjectRow(
                id="proj-other-org",
                user_id=USER_B,
                organization_id=ORG_B,
                name="Foreign Org Project",
                instructions="Should never cross workspace boundary.",
                status="active",
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            PendingActionRow(
                id="act-1",
                user_id=STORAGE_USERS[ORG_S],
                organization_id=ORG_S,
                action_type="buffer_post",
                title="Staged GBP Draft",
                target="gbp-channel-1",
                status="pending",
                created_at=now,
                updated_at=now,
            )
        )
        await session.commit()
    return org_world


def test_ws_live_bridge_scopes_workspace_and_runs_tools_draft_only(seeded_voice_world, monkeypatch):
    sf = seeded_voice_world

    monkeypatch.setenv(voice_live.GEMINI_LIVE_API_KEY_ENV, SYNTHETIC_API_KEY)
    monkeypatch.setenv(voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV, ORG_S)
    monkeypatch.setenv("BUFFER_API_KEY", "synthetic-buffer-key")
    monkeypatch.setenv("BUFFER_DRY_RUN", "false")
    monkeypatch.setenv("BUFFER_WORKSPACE_CHANNELS", json.dumps({ORG_S: ["chan-gbp-1"]}))
    monkeypatch.setenv("BUFFER_WORKSPACE_ORGANIZATIONS", json.dumps({ORG_S: "buf-org-1"}))

    captured_buffer_calls: list[dict] = []

    async def fake_buffer_gql(query: str, variables=None):
        captured_buffer_calls.append({"query": query, "variables": variables})
        if "CreateWorkspaceGbpDraft" in query:
            assert variables["input"]["saveToDraft"] is True
            assert variables["input"]["channelId"] == "chan-gbp-1"
            return {"data": {"createPost": {"post": {"id": "draft-99", "status": "draft", "text": variables["input"]["text"]}}}}
        return {"data": {"posts": {"edges": [{"node": {"id": "draft-1", "status": "draft", "text": "Existing GBP draft", "createdAt": "2026-12-08T00:00:00Z"}}]}}}

    monkeypatch.setattr(voice_live, "_buffer_gql_request", fake_buffer_gql)

    fake_ws = _FakeGeminiWS(
        [
            {"toolCall": {"functionCalls": [{"id": "c1", "name": "get_workspace_overview", "args": {}}]}},
            {
                "toolCall": {
                    "functionCalls": [
                        {
                            "id": "c2",
                            "name": "record_kickoff_answer",
                            "args": {"question": "Primary vertical?", "answer": "Home service contractors"},
                        },
                        {
                            "id": "c3",
                            "name": "stage_buffer_gbp_draft",
                            "args": {"title": "Local Visibility Tip", "text": "Fresh draft copy for approval."},
                        },
                        {
                            "id": "c4",
                            "name": "request_account_manager",
                            "args": {"topic": "DNS cutover approval", "reason": "Waiting on founder approval."},
                        },
                    ]
                }
            },
            {
                "serverContent": {
                    "outputTranscription": {"text": "Draft staged in Buffer for your review."},
                    "modelTurn": {"parts": [{"inlineData": {"data": "AAAA"}}]},
                    "turnComplete": True,
                }
            },
        ]
    )
    seen_connect_key: list[str] = []

    @asynccontextmanager
    async def fake_connect(api_key: str):
        seen_connect_key.append(api_key)
        yield fake_ws

    monkeypatch.setattr(voice_live, "_connect_gemini_live", fake_connect)

    async def fake_ws_auth(websocket):
        uid = websocket.cookies.get("access_token")
        if not uid:
            return None
        return SimpleNamespace(id=uid, system_role="user", email=f"{uid}@example.com")

    monkeypatch.setattr(voice_live, "_authenticate_ws", fake_ws_auth)

    events: list[dict] = []
    client = TestClient(_app(sf))
    with client.websocket_connect(LIVE_WS_URL, headers=auth_headers(USER_A, ORG_S)) as ws:
        while True:
            try:
                events.append(ws.receive_json())
            except WebSocketDisconnect:
                break

    assert seen_connect_key == [SYNTHETIC_API_KEY]
    first_state = next(e["state"] for e in events if e["type"] == "state_update")
    project_names = [p["name"] for p in first_state["projects"]]
    assert project_names == ["Sandbox Launch"]
    assert "Health Excluded Project" not in project_names
    assert "Foreign Org Project" not in project_names
    assert first_state["buffer_connected"] is True
    assert len(first_state["buffer_drafts"]) == 1

    tool_events = {e["name"]: e["result"] for e in events if e["type"] == "tool_event"}
    assert tool_events["record_kickoff_answer"]["sent"] is False
    assert tool_events["stage_buffer_gbp_draft"]["live_buffer"] is True
    assert tool_events["stage_buffer_gbp_draft"]["published"] is False
    assert tool_events["stage_buffer_gbp_draft"]["status"] == "draft"
    assert tool_events["request_account_manager"]["queued"] is True

    assert any(e["type"] == "output_transcript" and "Draft staged" in e["text"] for e in events)
    assert any(e["type"] == "audio" and e["data"] == "AAAA" for e in events)
    assert any(c["variables"]["input"].get("saveToDraft") is True for c in captured_buffer_calls if "CreateWorkspaceGbpDraft" in c["query"])
