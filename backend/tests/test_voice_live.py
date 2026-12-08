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
from org_isolation_fixtures import ORG_A, ORG_B, ORG_S, STORAGE_USERS, USER_A, USER_B, USER_C, auth_headers, org_world  # noqa: F401
from sqlalchemy import update
from starlette.websockets import WebSocketDisconnect

from app.gateway.auth_middleware import AuthMiddleware
from app.gateway.client_boundary import is_client_allowed_route
from app.gateway.deps import get_config
from app.gateway.routers import voice_live
from deerflow.config.paths import Paths
from deerflow.persistence.approvals.model import PendingActionRow
from deerflow.persistence.audit_events import AuditEventRepository
from deerflow.persistence.clients.model import ClientAssignmentRow, ClientRow
from deerflow.persistence.organizations.model import OrganizationRow
from deerflow.persistence.projects.model import ProjectDocumentRow, ProjectRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.model import UserRow
from deerflow.projects.documents import resolve_document_paths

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
    for var in (
        voice_live.GEMINI_LIVE_API_KEY_ENV,
        voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV,
        "BUFFER_API_KEY",
        "BUFFER_DRY_RUN",
        "BUFFER_ALLOWED_CHANNEL_IDS",
        "BUFFER_WORKSPACE_CHANNELS",
        "BUFFER_WORKSPACE_ORGANIZATIONS",
        "BUFFER_ORGANIZATION_ID",
    ):
        monkeypatch.delenv(var, raising=False)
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


def _install_fake_ws_auth(monkeypatch):
    async def fake_ws_auth(websocket):
        uid = websocket.cookies.get("access_token")
        if not uid:
            return None
        return SimpleNamespace(id=uid, system_role="user", email=f"{uid}@example.com")

    monkeypatch.setattr(voice_live, "_authenticate_ws", fake_ws_auth)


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
        assert body["persona_name"] == "Maya"
        assert body["voice"] == "Aoede"
        assert body["account_intro"]["project_count"] == 0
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

    now = datetime.now(UTC)
    async with org_world() as session:
        session.add(ClientRow(id="client-health", organization_id=ORG_S, display_name="Health Clinic", no_phi=True, created_at=now, updated_at=now))
        await session.execute(update(OrganizationRow).where(OrganizationRow.id == ORG_S).values(no_phi=False, customer_client_id="client-health"))
        await session.commit()

    async with _http(_app(org_world)) as client:
        blocked_client = await client.get(STATUS_URL, headers=auth_headers(USER_A, ORG_S))
    assert blocked_client.json() == {"enabled": False}


def test_ws_rejects_cross_origin_unauth_non_allowlisted_and_missing_permission(org_world, monkeypatch):  # noqa: F811
    monkeypatch.setenv(voice_live.GEMINI_LIVE_API_KEY_ENV, SYNTHETIC_API_KEY)
    monkeypatch.setenv(voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV, ORG_S)
    _install_fake_ws_auth(monkeypatch)
    client = TestClient(_app(org_world))

    with pytest.raises(WebSocketDisconnect) as exc_origin:
        with client.websocket_connect(LIVE_WS_URL, headers={**auth_headers(USER_A, ORG_S), "Origin": "https://evil.example"}):
            pass
    assert exc_origin.value.code == 4403

    with pytest.raises(WebSocketDisconnect) as exc_unauth:
        with client.websocket_connect(LIVE_WS_URL):
            pass
    assert exc_unauth.value.code == 4401

    with pytest.raises(WebSocketDisconnect) as exc_org:
        with client.websocket_connect(LIVE_WS_URL, headers=auth_headers(USER_A, ORG_A)):
            pass
    assert exc_org.value.code == 4403

    async def empty_perms(*_args, **_kwargs):
        return frozenset()

    monkeypatch.setattr(voice_live, "resolve_route_permissions", empty_perms)
    with pytest.raises(WebSocketDisconnect) as exc_perm:
        with client.websocket_connect(LIVE_WS_URL, headers=auth_headers(USER_A, ORG_S)):
            pass
    assert exc_perm.value.code == 4403


@pytest_asyncio.fixture
async def seeded_assignment_contact_world(org_world):  # noqa: F811
    now = datetime.now(UTC)
    async with org_world() as session:
        session.add(ClientRow(id="client-ext", organization_id=ORG_S, display_name="Ext Client", no_phi=False, created_at=now, updated_at=now))
        session.add(
            ClientAssignmentRow(
                organization_id=ORG_S,
                client_id="client-ext",
                user_id=USER_C,
                role="client_contact",
                created_at=now,
                updated_at=now,
            )
        )
        await session.commit()
    return org_world


def test_ws_rejects_assignment_only_client_contact(seeded_assignment_contact_world, monkeypatch):
    monkeypatch.setenv(voice_live.GEMINI_LIVE_API_KEY_ENV, SYNTHETIC_API_KEY)
    monkeypatch.setenv(voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV, ORG_S)
    _install_fake_ws_auth(monkeypatch)
    client = TestClient(_app(seeded_assignment_contact_world))

    # USER_C has system_role="user" and ORG_S membership, but is assigned as a client_contact in ORG_S.
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(LIVE_WS_URL, headers=auth_headers(USER_C, ORG_S)):
            pass
    assert exc.value.code == 4403


@pytest_asyncio.fixture
async def seeded_voice_world(org_world, tmp_path, monkeypatch):  # noqa: F811
    now = datetime.now(UTC)
    paths = Paths(base_dir=tmp_path)
    monkeypatch.setattr(voice_live, "get_paths", lambda: paths)

    relpath = "sha256-testdoc-id1"
    doc_name = "launch-brief.md"
    orig_path, _ = resolve_document_paths(paths, user_id=STORAGE_USERS[ORG_S], relpath=relpath, name=doc_name)
    orig_path.parent.mkdir(parents=True, exist_ok=True)
    orig_bytes = b"# Synthetic Launch Brief\nDNS remains held until approval."
    orig_path.write_bytes(orig_bytes)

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
            ProjectDocumentRow(
                id="doc-public-1",
                project_id="proj-public",
                user_id=STORAGE_USERS[ORG_S],
                organization_id=ORG_S,
                name=doc_name,
                stored_relpath=relpath,
                sha256="a" * 64,
                size_bytes=len(orig_bytes),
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
                id="proj-dangling-client",
                user_id=STORAGE_USERS[ORG_S],
                organization_id=ORG_S,
                client_id="client-missing-row",
                name="Dangling Client Project",
                instructions="Must fail closed when client row is missing.",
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
            ThreadMetaRow(
                thread_id="thread-phi-1",
                user_id=STORAGE_USERS[ORG_S],
                organization_id=ORG_S,
                project_id="proj-phi-excluded",
                display_name="PHI thread",
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            PendingActionRow(
                id="act-public",
                user_id=STORAGE_USERS[ORG_S],
                organization_id=ORG_S,
                action_type="buffer_post",
                title="Staged GBP Draft",
                target="chan-gbp-1",
                status="pending",
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            PendingActionRow(
                id="act-phi-thread",
                user_id=STORAGE_USERS[ORG_S],
                organization_id=ORG_S,
                action_type="email_send",
                title="PHI Thread Approval Must Not Leak",
                target="clinic@example.com",
                status="pending",
                thread_id="thread-phi-1",
                created_at=now,
                updated_at=now,
            )
        )
        await session.commit()
    return org_world


def test_ws_live_bridge_handles_unset_buffer_env_gracefully(seeded_voice_world, monkeypatch):
    monkeypatch.setenv(voice_live.GEMINI_LIVE_API_KEY_ENV, SYNTHETIC_API_KEY)
    monkeypatch.setenv(voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV, ORG_S)
    _install_fake_ws_auth(monkeypatch)

    fake_ws = _FakeGeminiWS([{"serverContent": {"turnComplete": True}}])

    @asynccontextmanager
    async def fake_connect(_api_key: str):
        yield fake_ws

    monkeypatch.setattr(voice_live, "_connect_gemini_live", fake_connect)

    events: list[dict] = []
    client = TestClient(_app(seeded_voice_world))
    with client.websocket_connect(LIVE_WS_URL, headers=auth_headers(USER_A, ORG_S)) as ws:
        while True:
            try:
                events.append(ws.receive_json())
            except WebSocketDisconnect:
                break

    first_state = next(e["state"] for e in events if e["type"] == "state_update")
    assert first_state["buffer_connected"] is False
    assert first_state["buffer_drafts"] == []


def test_ws_live_bridge_enforces_no_phi_buffer_verification_and_draft_guard(seeded_voice_world, monkeypatch):
    monkeypatch.setenv(voice_live.GEMINI_LIVE_API_KEY_ENV, SYNTHETIC_API_KEY)
    monkeypatch.setenv(voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV, ORG_S)
    monkeypatch.setenv("BUFFER_API_KEY", "synthetic-buffer-key")
    monkeypatch.setenv("BUFFER_DRY_RUN", "false")
    # Include both an Instagram channel and a GBP channel; only verified GBP inside BUFFER_ALLOWED_CHANNEL_IDS may be chosen.
    monkeypatch.setenv("BUFFER_ALLOWED_CHANNEL_IDS", "chan-ig-1,chan-gbp-1")
    monkeypatch.setenv("BUFFER_WORKSPACE_CHANNELS", json.dumps({ORG_S: ["chan-ig-1", "chan-gbp-1", "chan-disallowed"]}))
    monkeypatch.setenv("BUFFER_WORKSPACE_ORGANIZATIONS", json.dumps({ORG_S: "buf-org-1"}))
    _install_fake_ws_auth(monkeypatch)

    captured_buffer_calls: list[dict] = []
    create_call_count = 0

    async def fake_buffer_gql(query: str, variables=None):
        nonlocal create_call_count
        captured_buffer_calls.append({"query": query, "variables": variables})
        if "GetChannels" in query:
            assert variables == {"organizationId": "buf-org-1"}
            return {
                "data": {
                    "channels": [
                        {"id": "chan-ig-1", "service": "instagram", "isQueuePaused": False},
                        {"id": "chan-gbp-1", "service": "googlebusiness", "isQueuePaused": False},
                    ]
                }
            }
        if "CreateWorkspaceGbpDraft" in query:
            create_call_count += 1
            assert variables["input"]["saveToDraft"] is True
            assert variables["input"]["channelId"] == "chan-gbp-1"
            if create_call_count == 1:
                return {"data": {"createPost": {"post": {"id": "draft-99", "status": "draft", "text": variables["input"]["text"]}}}}
            # Simulate Buffer unexpectedly returning non-draft status on call #2.
            return {"data": {"createPost": {"post": {"id": "bad-100", "status": "scheduled", "text": variables["input"]["text"]}}}}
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
                            "name": "stage_buffer_gbp_draft",
                            "args": {"title": "Unexpected Status Test", "text": "Should fail closed if non-draft."},
                        },
                        {
                            "id": "c5",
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

    events: list[dict] = []
    client = TestClient(_app(seeded_voice_world))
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
    assert "Dangling Client Project" not in project_names
    assert "Foreign Org Project" not in project_names
    approval_titles = [a["title"] for a in first_state["approvals"]]
    assert approval_titles == ["Staged GBP Draft"]
    assert "PHI Thread Approval Must Not Leak" not in approval_titles
    assert first_state["buffer_connected"] is True
    assert len(first_state["buffer_drafts"]) == 1

    overview = next(e["result"] for e in events if e["type"] == "tool_event" and e["name"] == "get_workspace_overview")
    doc_excerpts = [d["excerpt"] for d in overview["projects"][0]["documents"]]
    assert any("DNS remains held until approval" in ex for ex in doc_excerpts)

    draft_events = [e["result"] for e in events if e["type"] == "tool_event" and e["name"] == "stage_buffer_gbp_draft"]
    assert draft_events[0]["ok"] is True
    assert draft_events[0]["live_buffer"] is True
    assert draft_events[0]["published"] is False
    assert draft_events[0]["status"] == "draft"
    # Second call returned status="scheduled" -> must fail closed, never claim published=False!
    assert draft_events[1]["ok"] is False
    assert "published" not in draft_events[1]
    assert draft_events[1]["status"] == "scheduled"

    final_state = [e["state"] for e in events if e["type"] == "state_update"][-1]
    # Only existing draft-1 + valid draft-99 should be in buffer_drafts (NOT bad-100!)
    assert [d["id"] for d in final_state["buffer_drafts"]] == ["draft-99", "draft-1"]
    assert any(e["type"] == "output_transcript" and "Draft staged" in e["text"] for e in events)
    assert any(e["type"] == "audio" and e["data"] == "AAAA" for e in events)


def test_integration_concierge_checklist_and_step_updates():
    import asyncio

    state = voice_live.WorkspaceVoiceSessionState(
        workspace_id="org-demo",
        workspace_name="Synthetic Workspace Pt 2",
        projects=[{"id": "p1", "name": "Launch Hub", "documents": [{"id": "d1", "name": "kit.md"}]}],
        bound_buffer_channels=["chan-gbp-1"],
        buffer_drafts=[{"id": "dr1", "status": "draft", "text": "Draft 1", "created_at": "now"}],
    )
    checklist = asyncio.run(state.run_tool("get_integration_checklist", {}))
    assert checklist["ok"] is True
    assert checklist["total_steps"] == 6
    by_id = {s["id"]: s for s in checklist["steps"]}
    assert by_id["brand_profile"]["status"] == "ready"
    assert by_id["google_business_profile"]["status"] == "connected"
    assert by_id["domain_hosting"]["status"] == "held_for_approval"

    upd = asyncio.run(
        state.run_tool(
            "update_integration_step",
            {
                "step_id": "business_email",
                "status": "in_progress",
                "owner_note": "Owner signing into Google Workspace",
                "send_to_momobot": True,
            },
        )
    )
    assert upd["ok"] is True
    assert upd["queued_for_momobot"] is True
    assert upd["auto_published"] is False
    assert upd["dns_changed"] is False
    snap = state.snapshot()
    assert len(snap["pending_setup_actions"]) == 1
    assert snap["pending_setup_actions"][0]["step_id"] == "business_email"

    bad_status = asyncio.run(state.run_tool("update_integration_step", {"step_id": "business_email", "status": "deployed_live"}))
    assert bad_status["ok"] is False
    bad_step = asyncio.run(state.run_tool("update_integration_step", {"step_id": "unknown_step", "status": "ready"}))
    assert bad_step["ok"] is False
    # Server must reject forged "connected" status on unverified DNS, email, or unbound GBP steps.
    forged_dns = asyncio.run(state.run_tool("update_integration_step", {"step_id": "domain_hosting", "status": "connected"}))
    assert forged_dns["ok"] is False
    forged_email = asyncio.run(state.run_tool("update_integration_step", {"step_id": "business_email", "status": "connected"}))
    assert forged_email["ok"] is False

    unbound = voice_live.WorkspaceVoiceSessionState(workspace_id="org-unbound", workspace_name="Unbound Workspace")
    forged_gbp = asyncio.run(unbound.run_tool("update_integration_step", {"step_id": "google_business_profile", "status": "connected"}))
    assert forged_gbp["ok"] is False

    # Staging a new GBP draft must refresh the live checklist summary dynamically while preserving owner notes.
    state.buffer_drafts.append({"id": "dr2", "status": "draft", "text": "Draft 2", "created_at": "now"})
    refreshed = asyncio.run(state.run_tool("get_integration_checklist", {}))
    ref_by_id = {s["id"]: s for s in refreshed["steps"]}
    assert "2 unpublished draft(s)" in ref_by_id["google_business_profile"]["summary"]
    assert ref_by_id["business_email"]["owner_note"] == "Owner signing into Google Workspace"
