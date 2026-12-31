"""Approvals inbox: tenancy, state machine, and 'nothing executes before approval'.

Drives the real router behind the real AuthMiddleware and the shared
``org_isolation_fixtures`` world, plus repository- and tool-level checks.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest
from alembic import command
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from langchain_core.messages import ToolMessage
from org_isolation_fixtures import ORG_S, USER_A, USER_B, USER_C, acting_as, auth_headers, org_world, org_world_pooled  # noqa: F401
from sqlalchemy.ext.asyncio import create_async_engine

from app.gateway import approval_adapters
from app.gateway.auth_middleware import AuthMiddleware
from app.gateway.routers import approvals
from deerflow.approvals import InvalidPayloadError, validate_payload
from deerflow.persistence.approvals import PendingActionRepository
from deerflow.persistence.audit_events import AuditEventRepository
from deerflow.persistence.bootstrap import _get_alembic_config
from deerflow.tools.builtins.propose_action_tool import propose_action

SLACK = {"action_type": "slack_message", "title": "Tell the team", "target": "C123", "payload": {"text": "hello"}}
EMAIL = {"action_type": "email", "title": "Client update", "target": "client@example.com", "payload": {"subject": "Hi", "body": "Report attached"}}


class FakeSlack:
    def __init__(self, *, configured=True, fail=False):
        self._web_client = object() if configured else None
        self.sent = []
        self._fail = fail

    async def send(self, msg):
        if self._fail:
            raise RuntimeError("boom")
        self.sent.append(msg)


@pytest.fixture()
def slack(monkeypatch):
    channel = FakeSlack()
    monkeypatch.setattr("app.channels.service.get_channel_service", lambda: SimpleNamespace(get_channel=lambda name: channel if name == "slack" else None))
    return channel


def _app(session_factory) -> FastAPI:
    app = FastAPI()
    app.add_middleware(AuthMiddleware)
    app.state.pending_action_repo = PendingActionRepository(session_factory)
    app.state.audit_repo = AuditEventRepository(session_factory)
    app.include_router(approvals.router)
    return app


def _http(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _propose(session_factory, user=USER_A, **kw):
    return await PendingActionRepository(session_factory).create(**{**SLACK, **kw}, user_id=user)


# --- payload validation -----------------------------------------------------


def test_validate_payload_rejects_unsendable_proposals():
    validate_payload("slack_message", "C1", {"text": "x"})
    for bad in [("slack_message", "", {"text": "x"}), ("slack_message", "C1", {"text": " "}), ("email", "nope", {"subject": "a", "body": "b"}), ("email", "a@b.co", {"subject": "a"}), ("bogus", "x", {}), ("other", "x", "str")]:
        with pytest.raises(InvalidPayloadError):
            validate_payload(*bad)


# --- tenancy ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_other_user_and_org_cannot_see_or_touch(org_world, slack):  # noqa: F811
    row = await _propose(org_world)
    app = _app(org_world)
    async with _http(app) as client:
        assert (await client.get("/api/approvals", headers=auth_headers(USER_B))).json()["approvals"] == []
        assert (await client.get(f"/api/approvals/{row['id']}", headers=auth_headers(USER_B))).status_code == 404
        for verb in ("approve", "reject"):
            assert (await client.post(f"/api/approvals/{row['id']}/{verb}", headers=auth_headers(USER_B))).status_code == 404
        assert (await client.patch(f"/api/approvals/{row['id']}", json={"title": "x"}, headers=auth_headers(USER_B))).status_code == 404
        # A's own shared-workspace view does not leak private-org rows either.
        assert (await client.get("/api/approvals", headers=auth_headers(USER_A, ORG_S))).json()["approvals"] == []
    assert slack.sent == []
    assert (await PendingActionRepository(org_world).get(row["id"], user_id=USER_A))["status"] == "pending"


@pytest.mark.asyncio
async def test_shared_workspace_member_role_cannot_approve(org_world, slack):  # noqa: F811
    from datetime import UTC, datetime

    from deerflow.persistence.organizations.model import OrganizationMemberRow
    from deerflow.persistence.user.model import UserRow

    now = datetime.now(UTC)
    async with org_world() as session, session.begin():
        session.add(UserRow(id="plain", email="plain@example.com", password_hash=None, system_role="user", needs_setup=False, token_version=0, created_at=now))
        session.add(OrganizationMemberRow(organization_id=ORG_S, user_id="plain", role="member", status="active", created_at=now, updated_at=now))
    row = await _propose(org_world, user="storage-s")
    async with _http(_app(org_world)) as client:
        assert len((await client.get("/api/approvals", headers=auth_headers("plain", ORG_S))).json()["approvals"]) == 1
        assert (await client.post(f"/api/approvals/{row['id']}/approve", headers=auth_headers("plain", ORG_S))).status_code == 403
        assert (await client.post(f"/api/approvals/{row['id']}/approve", headers=auth_headers(USER_C, ORG_S))).status_code == 200
    assert len(slack.sent) == 1


# --- state machine + nothing before approval ---------------------------------


@pytest.mark.asyncio
async def test_nothing_executes_until_approved_then_exactly_once(org_world, slack):  # noqa: F811
    row = await _propose(org_world)
    assert slack.sent == []  # proposing never sends
    async with _http(_app(org_world)) as client:
        h = auth_headers(USER_A)
        assert (await client.get("/api/approvals?status=pending", headers=h)).json()["approvals"][0]["id"] == row["id"]
        done = (await client.post(f"/api/approvals/{row['id']}/approve", headers=h)).json()
        assert done["status"] == "executed" and done["decided_by"] == USER_A and done["executed_at"]
        assert (await client.post(f"/api/approvals/{row['id']}/approve", headers=h)).status_code == 409
        assert (await client.post(f"/api/approvals/{row['id']}/reject", headers=h)).status_code == 409
        assert (await client.patch(f"/api/approvals/{row['id']}", json={"title": "x"}, headers=h)).status_code == 409
    assert [m.text for m in slack.sent] == ["hello"]
    assert slack.sent[0].chat_id == "C123" and slack.sent[0].channel_name == "slack"


@pytest.mark.asyncio
async def test_reject_never_executes(org_world, slack):  # noqa: F811
    row = await _propose(org_world)
    async with _http(_app(org_world)) as client:
        h = auth_headers(USER_A)
        assert (await client.post(f"/api/approvals/{row['id']}/reject", headers=h)).json()["status"] == "rejected"
        assert (await client.post(f"/api/approvals/{row['id']}/approve", headers=h)).status_code == 409
    assert slack.sent == []


@pytest.mark.asyncio
async def test_edit_changes_what_gets_sent_and_keeps_original(org_world, slack):  # noqa: F811
    row = await _propose(org_world)
    async with _http(_app(org_world)) as client:
        h = auth_headers(USER_A)
        edited = await client.patch(f"/api/approvals/{row['id']}", json={"payload": {"text": "better words"}, "target": "C999"}, headers=h)
        assert edited.status_code == 200
        assert edited.json()["original_payload"] == {"text": "hello"}
        assert (await client.patch(f"/api/approvals/{row['id']}", json={"payload": {"text": ""}}, headers=h)).status_code == 422
        await client.post(f"/api/approvals/{row['id']}/approve", headers=h)
    assert [(m.chat_id, m.text) for m in slack.sent] == [("C999", "better words")]


@pytest.mark.asyncio
async def test_slack_not_configured_or_failing_marks_failed(org_world, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.channels.service.get_channel_service", lambda: None)
    row = await _propose(org_world)
    async with _http(_app(org_world)) as client:
        out = (await client.post(f"/api/approvals/{row['id']}/approve", headers=auth_headers(USER_A))).json()
    assert out["status"] == "failed" and "not configured" in out["error"]

    broken = FakeSlack(fail=True)
    monkeypatch.setattr("app.channels.service.get_channel_service", lambda: SimpleNamespace(get_channel=lambda name: broken))
    row = await _propose(org_world)
    async with _http(_app(org_world)) as client:
        out = (await client.post(f"/api/approvals/{row['id']}/approve", headers=auth_headers(USER_A))).json()
    assert out["status"] == "failed" and "boom" not in out["error"]


@pytest.mark.asyncio
async def test_email_and_ad_change_stay_ready_to_send_with_no_live_write(org_world, slack):  # noqa: F811
    email = await _propose(org_world, **EMAIL)
    ads = await _propose(org_world, action_type="ad_change", target="acct-1", payload={"change": "pause campaign 7"}, title="Pause")
    async with _http(_app(org_world)) as client:
        for row in (email, ads):
            out = (await client.post(f"/api/approvals/{row['id']}/approve", headers=auth_headers(USER_A))).json()
            assert out["status"] == "approved" and out["execution_result"]["state"] == "ready_to_send"
    assert slack.sent == []


@pytest.mark.asyncio
async def test_decisions_are_audited(org_world, slack):  # noqa: F811
    row = await _propose(org_world)
    async with _http(_app(org_world)) as client:
        await client.post(f"/api/approvals/{row['id']}/approve", headers=auth_headers(USER_A))
    events, _ = await AuditEventRepository(org_world).list(organization_id=None)
    assert {"approvals.approved", "approvals.executed"} <= {e["action"] for e in events}


@pytest.mark.asyncio
async def test_double_approve_race_executes_once(org_world_pooled, slack):  # noqa: F811
    import asyncio

    row = await _propose(org_world_pooled)
    async with _http(_app(org_world_pooled)) as client:
        h = auth_headers(USER_A)
        codes = sorted(r.status_code for r in await asyncio.gather(*[client.post(f"/api/approvals/{row['id']}/approve", headers=h) for _ in range(4)]))
    assert codes == [200, 409, 409, 409] and len(slack.sent) == 1
    with acting_as(USER_A):
        assert (await PendingActionRepository(org_world_pooled).get(row["id"]))["status"] == "executed"


@pytest.mark.asyncio
async def test_adapter_registry_covers_every_type():
    from deerflow.approvals import ACTION_TYPES

    assert set(approval_adapters.ADAPTERS) == set(ACTION_TYPES)


# --- propose_action tool -----------------------------------------------------


@pytest.mark.asyncio
async def test_propose_action_tool_files_pending_row_and_sends_nothing(org_world, slack):  # noqa: F811
    runtime = SimpleNamespace(context={"user_id": USER_A, "thread_id": "t-1", "run_id": "r-1", "agent_name": "momo"}, config={})
    out = json.loads(await propose_action.coroutine(runtime=runtime, **SLACK))
    assert out["status"] == "pending_approval"
    with acting_as(USER_A):
        row = await PendingActionRepository(org_world).get(out["id"])
    assert (row["status"], row["thread_id"], row["run_id"], row["agent_name"]) == ("pending", "t-1", "r-1", "momo")
    assert slack.sent == []
    bad = await propose_action.coroutine(runtime=runtime, action_type="slack_message", title="t", target="", payload={"text": "x"})
    assert bad.startswith("Not filed")


@pytest.mark.asyncio
async def test_propose_action_tool_refuses_anonymous(org_world):  # noqa: F811
    from deerflow.runtime.user_context import reset_current_user, set_current_user

    token = set_current_user(None)  # conftest autouse installs a test user; this run has none
    try:
        runtime = SimpleNamespace(context={}, config={})
        out = await propose_action.coroutine(runtime=runtime, **SLACK)
    finally:
        reset_current_user(token)
    assert "authenticated" in out


# --- fact check at enqueue ---------------------------------------------------

_EVIDENCE = ToolMessage(content='{"channel": "Google Ads", "queries": 537, "ctr": 3.5}', name="google_ads_search_terms", tool_call_id="c1")


def _fc_runtime(*messages):
    return SimpleNamespace(context={"user_id": USER_A, "thread_id": "t-1"}, config={}, state={"messages": list(messages)})


async def _fc_propose(org_world, text, *messages):  # noqa: F811
    out = await propose_action.coroutine(runtime=_fc_runtime(*messages), **{**SLACK, "payload": {"text": text}})
    rows = await _rows(org_world)
    return out, rows


async def _rows(org_world):  # noqa: F811
    with acting_as(USER_A):
        return await PendingActionRepository(org_world).list()


@pytest.mark.asyncio
async def test_contradicted_claim_refuses_the_proposal(org_world, slack):  # noqa: F811
    out, rows = await _fc_propose(org_world, "We reviewed 537 Reddit Ads queries.", _EVIDENCE)
    assert out.startswith("Not filed") and "537" in out and "call propose_action again" in out
    assert rows == []


@pytest.mark.asyncio
async def test_unsupported_claim_is_filed_and_flagged(org_world, slack):  # noqa: F811
    out, rows = await _fc_propose(org_world, "The new ad hit a 55% CTR.")
    assert json.loads(out)["fact_check_gate"] == "flag"
    fc = rows[0]["fact_check"]
    assert fc["gate"] == "flag" and fc["claims"][0]["verdict"] == "unsupported"
    assert rows[0]["status"] == "pending"


@pytest.mark.asyncio
async def test_supported_claim_is_filed_with_evidence_pointer(org_world, slack):  # noqa: F811
    out, rows = await _fc_propose(org_world, "Google Ads showed 537 queries.", _EVIDENCE)
    assert json.loads(out)["fact_check_gate"] == "pass"
    claim = rows[0]["fact_check"]["claims"][0]
    assert claim["verdict"] == "supported" and "google_ads_search_terms" in claim["evidence"]


@pytest.mark.asyncio
async def test_no_claims_stores_no_fact_check(org_world, slack):  # noqa: F811
    _, rows = await _fc_propose(org_world, "hello team")
    assert rows[0]["fact_check"] is None


# --- migration ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_migration_single_head_and_downgrade_roundtrip(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'm.db'}")
    cfg = _get_alembic_config(engine)
    try:
        assert len(ScriptDirectory.from_config(cfg).get_heads()) == 1
        import asyncio
        import sqlite3

        def tables():
            with sqlite3.connect(tmp_path / "m.db") as conn:
                return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}

        await asyncio.to_thread(command.upgrade, cfg, "0049_pending_actions")
        assert "pending_actions" in tables()
        await asyncio.to_thread(command.upgrade, cfg, "0050_pending_action_fact_check")
        await asyncio.to_thread(command.downgrade, cfg, "0048_repair_audit_events")
        assert "pending_actions" not in tables()
        await asyncio.to_thread(command.upgrade, cfg, "head")
        assert "pending_actions" in tables()
    finally:
        await engine.dispose()


# --- re-check on approve with edits ------------------------------------------


async def _edit_then_approve(org_world, original, edited, *messages):  # noqa: F811
    await _fc_propose(org_world, original, *messages)
    row = (await _rows(org_world))[0]
    async with _http(_app(org_world)) as client:
        h = auth_headers(USER_A)
        await client.patch(f"/api/approvals/{row['id']}", json={"payload": {"text": edited}}, headers=h)
        resp = await client.post(f"/api/approvals/{row['id']}/approve", headers=h)
        page = (await client.get(f"/api/approvals/{row['id']}", headers=h)).json()
    return resp, page


@pytest.mark.asyncio
async def test_edit_that_contradicts_evidence_is_refused(org_world, slack):  # noqa: F811
    resp, page = await _edit_then_approve(org_world, "Google Ads showed 537 queries.", "We reviewed 537 Reddit Ads queries.", _EVIDENCE)
    assert resp.status_code == 422 and "contradicts" in resp.json()["detail"]
    assert page["status"] == "pending" and slack.sent == []


@pytest.mark.asyncio
async def test_edit_with_unsupported_claim_updates_flag_and_approves(org_world, slack):  # noqa: F811
    resp, page = await _edit_then_approve(org_world, "Google Ads showed 537 queries.", "Google Ads showed 537 queries. Open rate was 55%.", _EVIDENCE)
    assert resp.status_code == 200
    assert page["fact_check"]["gate"] == "flag" and "evidence" not in page["fact_check"]
    assert any(c["verdict"] == "unsupported" for c in page["fact_check"]["claims"])
    assert len(slack.sent) == 1


@pytest.mark.asyncio
async def test_unedited_approve_skips_recheck(org_world, slack):  # noqa: F811
    await _fc_propose(org_world, "Google Ads showed 537 queries.", _EVIDENCE)
    row = (await _rows(org_world))[0]
    async with _http(_app(org_world)) as client:
        assert (await client.post(f"/api/approvals/{row['id']}/approve", headers=auth_headers(USER_A))).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("action_type", "target", "payload", "edited"),
    [
        ("email", "client@example.com", {"subject": "Hi", "body": "Seen"}, {"subject": "Hi", "body": "Unseen"}),
        ("slack_message", "C123", {"text": "Seen"}, {"text": "Unseen"}),
        ("ad_change", "campaign-1", {"change": "pause"}, {"change": "double the budget"}),
        ("meta_ad_change", "act_123", {"operation": "pause_campaign", "campaign_id": "1"}, {"operation": "pause_campaign", "campaign_id": "2"}),
        ("gbp_post", "accounts/1/locations/2", {"summary": "Seen"}, {"summary": "Unseen"}),
        ("gbp_review_reply", "accounts/1/locations/2/reviews/3", {"comment": "Seen"}, {"comment": "Unseen"}),
    ],
)
async def test_other_types_approve_without_a_version_but_refuse_a_stale_one(org_world, monkeypatch, action_type, target, payload, edited):  # noqa: F811
    """Callers that never heard of ``version`` keep working. A screen that sends one gets the same protection as a post."""
    sent = []

    class Adapter:
        async def execute(self, action):
            sent.append(action["payload"])
            return approval_adapters.AdapterOutcome("executed", {"state": "done"})

    monkeypatch.setitem(approval_adapters.ADAPTERS, action_type, Adapter())
    h = auth_headers(USER_A)
    async with _http(_app(org_world)) as client:
        old_caller = await _propose(org_world, action_type=action_type, target=target, payload=payload)
        assert (await client.post(f"/api/approvals/{old_caller['id']}/approve", headers=h)).status_code == 200
        row = await _propose(org_world, action_type=action_type, target=target, payload=payload)
        url = f"/api/approvals/{row['id']}"
        shown = (await client.get(url, headers=h)).json()
        assert (await client.patch(url, headers=h, json={"payload": edited})).status_code == 200
        assert (await client.post(url + "/approve", headers=h, json={"version": shown.get("version")})).status_code == 409
        assert sent == [payload]
        now = (await client.get(url, headers=h)).json()
        assert (await client.post(url + "/approve", headers=h, json={"version": now["version"]})).status_code == 200
    assert sent == [payload, edited]
