"""Weekly client update drafts: builder, hold rule and endpoints.

Synthetic engagement JSON only (the shape the engagement store returns). No model,
no network and no send: the email approval stays pending and its adapter is a spy.
"""

import copy
from datetime import UTC, datetime

import httpx
import pytest
from fastapi import FastAPI
from org_isolation_fixtures import ORG_S, STORAGE_S, USER_A, auth_headers, org_world  # noqa: F401
from sqlalchemy import select

from app.gateway import approval_adapters
from app.gateway.auth_middleware import AuthMiddleware
from app.gateway.routers import approvals, client_portal, weekly_updates
from app.gateway.weekly_update import AT_RISK, KEPT, MISSING_EVIDENCE, build_weekly_update, polish_note
from deerflow.persistence.approvals import PendingActionRepository
from deerflow.persistence.approvals.model import PendingActionRow
from deerflow.persistence.audit_events import AuditEventRepository
from deerflow.persistence.audit_events.model import AuditEventRow
from deerflow.persistence.board import BoardRepository
from deerflow.persistence.board.model import BoardMessageRow, BoardPortalRow, BoardThreadRow
from deerflow.persistence.clients import ClientRepository
from deerflow.persistence.clients.model import ClientAssignmentRow, ClientRow
from deerflow.persistence.organizations.model import OrganizationMemberRow
from deerflow.persistence.thread_meta import ThreadMetaRepository
from deerflow.persistence.user.model import UserRow

AM, MEMBER, CONTACT, OTHER_AM = "user-am", "user-member", "user-contact", "user-other-am"
DASHBOARD = "https://dashboards.example.test/client-a"
MEET = "https://meet.example.test/synthetic"

SNAPSHOT = {
    "client_id": "client-a",
    "signed_scope": {
        "reference": "scope-synthetic-1",
        "signed": True,
        "deliverables": [
            {"id": "d-landing", "clause": "2.1", "title": "Landing page refresh", "cadence": "once", "due_week": 1},
            {"id": "d-ads", "clause": "2.2", "title": "Search campaign launch", "cadence": "once", "due_week": 1},
            {"id": "d-tracking", "clause": "2.3", "title": "Call tracking setup", "cadence": "once", "due_week": 2},
        ],
    },
    "kickoff": {
        "reference": "kickoff-synthetic-1",
        "held_at": "2026-11-30T15:00:00Z",
        "account_manager": "am-synthetic",
        "objective": "More booked calls",
        "questions": [],
        "notes": "",
        "expected_lead_events": ["form_submit"],
        "dependencies": [],
        "out_of_scope_requests": ["Rebuild the whole website"],
    },
    "promises": [
        {"id": "p-landing", "text": "Landing page live in week one", "source": "contract", "clause_ref": "2.1", "week": 1, "status": "open", "evidence": None},
        {"id": "p-ads", "text": "Search campaign live in week one", "source": "kickoff", "clause_ref": None, "week": 1, "status": "open", "evidence": None},
        {"id": "p-tracking", "text": "Call tracking in week two", "source": "contract", "clause_ref": "2.3", "week": 2, "status": "open", "evidence": None},
    ],
    "week_plan": [
        {
            "week": 1,
            "starts_on": "2026-11-30",
            "items": [
                {"deliverable_id": "d-landing", "title": "Landing page refresh", "promise_ids": ["p-landing"]},
                {"deliverable_id": "d-ads", "title": "Search campaign launch", "promise_ids": ["p-ads"]},
            ],
        },
        {"week": 2, "starts_on": "2026-12-07", "items": [{"deliverable_id": "d-tracking", "title": "Call tracking setup", "promise_ids": ["p-tracking"]}]},
    ],
    "work_log": [
        {"week": 1, "deliverable_id": "d-landing", "state": "shipped", "note": "New page is live with the booking form", "evidence": "https://evidence.example.test/landing"},
        {"week": 1, "deliverable_id": "d-ads", "state": "shipped", "note": "Campaign approved and serving", "evidence": "https://evidence.example.test/ads"},
        {"week": 1, "deliverable_id": "d-tracking", "state": "next", "note": "Numbers ordered", "evidence": None},
    ],
    "next_call": {"kind": "monthly_report", "at": "2026-12-10T19:00:00Z", "link": MEET},
    "dashboard_url": DASHBOARD,
}


def _snap(**changes):
    snapshot = copy.deepcopy(SNAPSHOT)
    snapshot.update(changes)
    return snapshot


def _without_ads_evidence():
    snapshot = _snap()
    snapshot["work_log"][1]["evidence"] = None
    return snapshot


# ---------------------------------------------------------------------------
# Builder (pure)
# ---------------------------------------------------------------------------


def test_note_format_is_status_two_bullets_dashboard_and_next_call():
    draft = build_weekly_update(_snap(), 1, None)
    assert draft.note == (
        "Everything is on track this week.\n"
        "\n"
        "- Landing page refresh: New page is live with the booking form.\n"
        "- Search campaign launch: Campaign approved and serving.\n"
        "\n"
        f"Here's your live dashboard: {DASHBOARD}\n"
        "\n"
        f"Our next call for the monthly report is Thursday, December 10 at 2:00 PM ET. Here's the link to join: {MEET}"
    )
    assert draft.subject == "Your week 1 update"
    assert len(draft.bullets) == 2
    assert [line for line in draft.note.splitlines() if line.startswith("- ")] == [f"- {b}" for b in draft.bullets]
    assert not any(dash in draft.note for dash in "–—")
    assert not draft.held and draft.hold_reasons == ()
    assert draft.can_submit()


def test_full_sections_come_from_the_work_log_and_plan():
    draft = build_weekly_update(_snap(), 1, None)
    assert [i.deliverable_id for i in draft.shipped] == ["d-landing", "d-ads"]
    assert draft.blocked == ()
    assert [i.deliverable_id for i in draft.next_items] == ["d-tracking"]
    assert "## Shipped" in draft.details_markdown and "## Blocked" in draft.details_markdown and "## Next" in draft.details_markdown
    assert "- Call tracking setup: Numbers ordered" in draft.details_markdown
    # Evidence links and out-of-scope requests stay in the internal review only.
    assert "evidence.example.test" not in draft.details_markdown and "evidence.example.test" not in draft.note
    assert "evidence.example.test/ads" in draft.review_markdown
    assert "Rebuild the whole website" in draft.review_markdown and "Rebuild" not in draft.note
    assert draft.to_dict()["next"][0]["deliverable_id"] == "d-tracking"


@pytest.mark.parametrize(
    ("work_log", "expected"),
    [
        ([{"week": 1, "deliverable_id": "d-landing", "state": "shipped", "note": "Live", "evidence": "e1"}], 2),
        ([{"week": 1, "deliverable_id": f"d-{n}", "state": "shipped", "note": "Done", "evidence": f"e{n}"} for n in range(5)], 2),
        ([], 2),
    ],
)
def test_exactly_two_bullets_whatever_the_work_log_holds(work_log, expected):
    draft = build_weekly_update(_snap(work_log=work_log, week_plan=[], promises=[]), 1, None)
    assert len(draft.bullets) == expected
    assert sum(1 for line in draft.note.splitlines() if line.startswith("- ")) == expected


def test_promise_check_marks_kept_with_evidence():
    draft = build_weekly_update(_snap(), 1, None)
    checks = {c.promise_id: c for c in draft.promise_check}
    assert set(checks) == {"p-landing", "p-ads"}  # p-tracking is due in week 2
    assert checks["p-landing"].status == KEPT and checks["p-landing"].evidence == "https://evidence.example.test/landing"
    assert checks["p-ads"].status == KEPT


def test_missing_evidence_holds_the_draft_with_reasons():
    draft = build_weekly_update(_without_ads_evidence(), 1, None)
    check = next(c for c in draft.promise_check if c.promise_id == "p-ads")
    assert check.status == MISSING_EVIDENCE
    assert draft.held
    assert any("p-ads" in reason for reason in draft.hold_reasons)
    assert not draft.can_submit()
    assert not draft.can_submit("   ")
    assert draft.can_submit("Client confirmed by phone; screenshot to follow")
    assert "HELD" in draft.review_markdown


def test_promise_marked_kept_without_evidence_still_holds():
    snapshot = _snap(work_log=[], promises=[{"id": "p-x", "text": "Synthetic promise", "source": "contract", "clause_ref": "1.1", "week": 1, "status": "kept", "evidence": None}])
    draft = build_weekly_update(snapshot, 1, None)
    assert draft.promise_check[0].status == MISSING_EVIDENCE and draft.held


def test_blocked_with_a_note_is_at_risk_and_named_in_the_status_line():
    snapshot = _snap()
    snapshot["work_log"][1] = {"week": 1, "deliverable_id": "d-ads", "state": "blocked", "note": "Waiting on billing access from the client", "evidence": None}
    draft = build_weekly_update(snapshot, 1, None)
    check = next(c for c in draft.promise_check if c.promise_id == "p-ads")
    assert check.status == AT_RISK and not draft.held
    assert draft.status_line == "Most of this week's work is on track, and one item is waiting on something."
    assert draft.bullets[1] == "Waiting on: Search campaign launch. Waiting on billing access from the client."


def test_unsigned_scope_and_thin_work_log_hold():
    unsigned = build_weekly_update(_snap(signed_scope={"reference": "x", "signed": False, "deliverables": []}), 1, None)
    assert any("not marked signed" in r for r in unsigned.hold_reasons)
    thin = build_weekly_update(_snap(work_log=[], week_plan=[], promises=[]), 1, None)
    assert any("fewer than two" in r for r in thin.hold_reasons)
    assert thin.status_line == "Work is underway this week."


def test_missing_dashboard_and_call_time_are_warned_not_invented():
    draft = build_weekly_update(_snap(dashboard_url=None, next_call={"kind": "check_in", "at": None, "link": None}), 1, None)
    assert "dashboard" not in draft.note.lower()
    assert draft.next_call_line == "Our next check-in call isn't on the calendar yet."
    assert any("dashboard" in w for w in draft.warnings) and any("no time" in w for w in draft.warnings)
    override = build_weekly_update(_snap(), 1, "javascript:alert(1)")
    assert override.dashboard_url is None and "javascript" not in override.note


def test_dashboard_argument_overrides_the_record():
    draft = build_weekly_update(_snap(), 1, "https://dashboards.example.test/other-view")
    assert "Here's your live dashboard: https://dashboards.example.test/other-view" in draft.note


def test_bad_input_is_rejected():
    with pytest.raises(ValueError):
        build_weekly_update({"work_log": []}, 1, None)
    with pytest.raises(ValueError):
        build_weekly_update(_snap(), 0, None)


def _cadence_snapshot(cadence, shipped_week, week):
    """One deliverable with the given cadence, shipped once in `shipped_week`, and a promise due in `week`."""
    return _snap(
        signed_scope={"reference": "s", "signed": True, "deliverables": [{"id": "d-rep", "clause": "1", "title": "Performance report", "cadence": cadence, "due_week": 1}]},
        promises=[{"id": "p-rep", "text": "Report delivered", "source": "contract", "clause_ref": "1", "week": week, "status": "open", "evidence": None}],
        week_plan=[{"week": week, "starts_on": "2026-12-14", "items": [{"deliverable_id": "d-rep", "title": "Performance report", "promise_ids": ["p-rep"]}]}],
        work_log=[
            {"week": shipped_week, "deliverable_id": "d-rep", "state": "shipped", "note": "Report sent", "evidence": "https://evidence.example.test/report"},
            {"week": week, "deliverable_id": "d-rep", "state": "next", "note": "Next report", "evidence": None},
            {"week": week, "deliverable_id": "d-other", "state": "next", "note": "Other work", "evidence": None},
        ],
    )


def test_weekly_deliverable_needs_evidence_from_the_selected_week():
    stale = build_weekly_update(_cadence_snapshot("weekly", 1, 3), 3, None)
    assert stale.held and stale.promise_check[0].status == MISSING_EVIDENCE
    fresh = build_weekly_update(_cadence_snapshot("weekly", 3, 3), 3, None)
    assert not fresh.held and fresh.promise_check[0].status == KEPT


def test_monthly_deliverable_counts_evidence_from_the_last_four_weeks_only():
    assert not build_weekly_update(_cadence_snapshot("monthly", 1, 4), 4, None).held  # weeks 1..4 is the window
    assert build_weekly_update(_cadence_snapshot("monthly", 1, 5), 5, None).held  # week 1 is five weeks back
    assert not build_weekly_update(_cadence_snapshot("monthly", 2, 5), 5, None).held


def test_once_deliverable_keeps_earlier_evidence():
    draft = build_weekly_update(_cadence_snapshot("once", 1, 3), 3, None)
    assert not draft.held and draft.promise_check[0].status == KEPT


def test_open_promise_from_an_earlier_week_holds_as_overdue():
    snapshot = _snap()
    snapshot["work_log"][1]["evidence"] = None  # p-ads never proven
    snapshot["work_log"].append({"week": 2, "deliverable_id": "d-tracking", "state": "shipped", "note": "Numbers live", "evidence": "https://evidence.example.test/tracking"})
    snapshot["work_log"].append({"week": 2, "deliverable_id": "d-landing", "state": "next", "note": "Monthly refresh", "evidence": None})
    draft = build_weekly_update(snapshot, 2, None)
    overdue = next(c for c in draft.promise_check if c.promise_id == "p-ads")
    assert overdue.status == MISSING_EVIDENCE and overdue.reason.startswith("Overdue (due week 1)")
    assert draft.held and any("p-ads" in r and "overdue" in r for r in draft.hold_reasons)
    assert draft.can_submit("Evidence link coming from the client")


def test_earlier_promise_proven_late_or_on_time_does_not_hold():
    snapshot = _snap()
    snapshot["work_log"].append({"week": 2, "deliverable_id": "d-tracking", "state": "shipped", "note": "Numbers live", "evidence": "https://evidence.example.test/tracking"})
    snapshot["work_log"].append({"week": 2, "deliverable_id": "d-landing", "state": "next", "note": "Monthly refresh", "evidence": None})
    draft = build_weekly_update(snapshot, 2, None)
    assert not draft.held and [c.promise_id for c in draft.promise_check] == ["p-tracking"]
    snapshot["work_log"][1]["evidence"] = None
    snapshot["work_log"].append({"week": 2, "deliverable_id": "d-ads", "state": "shipped", "note": "Evidence supplied", "evidence": "https://evidence.example.test/ads-late"})
    assert not build_weekly_update(snapshot, 2, None).held


class _FakeModel:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.calls = reply, error, []

    async def ainvoke(self, messages):
        self.calls.append(messages)
        if self.error:
            raise self.error
        return type("Reply", (), {"content": self.reply})()


@pytest.mark.asyncio
async def test_polish_uses_a_safe_rewrite_and_falls_back_otherwise():
    draft = build_weekly_update(_snap(), 1, None)
    good = draft.note.replace("Everything is on track this week.", "Good week, everything is on track.")
    polished = await polish_note(draft, _FakeModel(good))
    assert polished.polished and polished.note == good and len(polished.bullets) == 2
    for bad in (
        draft.note.replace("booking form", "booking form, 40 new leads"),  # new number
        draft.note.replace(DASHBOARD, "https://elsewhere.example.test"),  # changed link
        draft.note.replace("- Search", "Search"),  # one bullet
        draft.note.replace("on track this week.", "on track — nice."),  # long dash
        "",
    ):
        kept = await polish_note(draft, _FakeModel(bad))
        assert not kept.polished and kept.note == draft.note
    failed = await polish_note(draft, _FakeModel(error=RuntimeError("synthetic outage")))
    assert failed.note == draft.note and not failed.polished
    assert await polish_note(draft, None) is draft


# ---------------------------------------------------------------------------
# Scheduler entry (off by default)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Endpoints (real SQL + AuthMiddleware)
# ---------------------------------------------------------------------------


class _SpyAdapter:
    def __init__(self):
        self.calls = []

    async def execute(self, action):
        self.calls.append(action)
        raise AssertionError("weekly updates must never execute an email adapter")


async def _seed(sf):
    now = datetime.now(UTC)
    async with sf() as session, session.begin():
        for user in (AM, MEMBER, CONTACT, OTHER_AM):
            session.add(UserRow(id=user, email=f"{user}@example.com", password_hash=None, system_role="user", needs_setup=False, token_version=0, created_at=now))
        session.add_all([ClientRow(id="client-a", organization_id=ORG_S, display_name="Synthetic Alpha"), ClientRow(id="client-b", organization_id=ORG_S, display_name="Synthetic Beta")])
        for user in (AM, MEMBER, CONTACT, OTHER_AM):
            session.add(OrganizationMemberRow(organization_id=ORG_S, user_id=user, role="member", status="active", created_at=now, updated_at=now))
        session.add_all(
            [
                ClientAssignmentRow(client_id="client-a", user_id=AM, organization_id=ORG_S, role="account_manager"),
                ClientAssignmentRow(client_id="client-b", user_id=OTHER_AM, organization_id=ORG_S, role="account_manager"),
                ClientAssignmentRow(client_id="client-a", user_id=CONTACT, organization_id=ORG_S, role="client_contact"),
            ]
        )


def _app(sf):
    app = FastAPI()
    app.add_middleware(AuthMiddleware)
    app.state.client_repo = ClientRepository(sf)
    app.state.board_repo = BoardRepository(sf)
    app.state.pending_action_repo = PendingActionRepository(sf)
    app.state.audit_repo = AuditEventRepository(sf)
    app.state.thread_store = ThreadMetaRepository(sf)
    app.include_router(client_portal.router)
    app.include_router(approvals.router)
    app.include_router(weekly_updates.router)
    return app


def _http(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.fixture
def engagements(monkeypatch):
    """Stand-in for the engagement store: a sync provider keyed by client id."""
    store = {"client-a": _snap(), "client-b": _snap(client_id="client-b")}
    monkeypatch.setattr(weekly_updates, "_engagement_service", lambda: store.get)
    return store


@pytest.fixture
def email_spy(monkeypatch):
    spy = _SpyAdapter()
    monkeypatch.setitem(approval_adapters.ADAPTERS, "email", spy)
    return spy


URL = "/api/weekly-updates/client-a"


@pytest.mark.asyncio
@pytest.mark.parametrize(("actor", "status"), [(AM, 200), (USER_A, 200), (MEMBER, 404), (CONTACT, 404), (OTHER_AM, 404)])
async def test_only_staff_admins_and_the_assigned_account_manager_can_use_it(org_world, engagements, email_spy, actor, status):  # noqa: F811
    await _seed(org_world)
    headers = auth_headers(actor, ORG_S)
    async with _http(_app(org_world)) as client:
        preview = await client.get(f"{URL}/preview", params={"week": 1}, headers=headers)
        assert preview.status_code == status, preview.text
        draft = await client.post(f"{URL}/portal-draft", json={"week": 1}, headers=headers)
        assert draft.status_code == status, draft.text
        email = await client.post(f"{URL}/email-approval", json={"week": 1}, headers=headers)
        assert email.status_code == (201 if status == 200 else status), email.text
    async with org_world() as session:
        rows = (await session.execute(select(PendingActionRow))).scalars().all()
    assert len(rows) == (2 if status == 200 else 0)
    assert not email_spy.calls


@pytest.mark.asyncio
async def test_preview_saves_nothing_and_reports_the_promise_check(org_world, engagements):  # noqa: F811
    await _seed(org_world)
    async with _http(_app(org_world)) as client:
        result = await client.get(f"{URL}/preview", params={"week": 1}, headers=auth_headers(AM, ORG_S))
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["held"] is False and body["can_submit"] is True
    assert [c["status"] for c in body["promise_check"]] == [KEPT, KEPT]
    async with org_world() as session:
        assert (await session.execute(select(BoardThreadRow))).first() is None
        assert (await session.execute(select(PendingActionRow))).first() is None


@pytest.mark.asyncio
async def test_portal_draft_uses_the_portal_approval_path_and_stays_hidden_from_the_client(org_world, engagements, email_spy):  # noqa: F811
    await _seed(org_world)
    am = auth_headers(AM, ORG_S)
    async with _http(_app(org_world)) as client:
        created = await client.post(f"{URL}/portal-draft", json={"week": 1}, headers=am)
        assert created.status_code == 200, created.text
        body = created.json()
        thread_id, approval_id = body["thread_id"], body["approval_id"]
        assert body["state"] == "needs_approval" and approval_id
        assert body["portal"]["draft"]["body"] == body["draft"]["note"]
        assert [a["name"] for a in body["portal"]["draft"]["attachments"]] == ["week-1-details.md"]

        again = await client.post(f"{URL}/portal-draft", json={"week": 1}, headers=am)
        assert again.status_code == 200 and again.json()["unchanged"] is True and again.json()["approval_id"] == approval_id

        contact = auth_headers(CONTACT, ORG_S)
        listed = await client.get("/api/client-portal/threads", headers=contact)
        assert listed.status_code == 200 and thread_id not in {t["id"] for t in listed.json()["threads"]}
        assert (await client.get(f"/api/client-portal/threads/{thread_id}", headers=contact)).status_code == 404

        inbox = await client.get("/api/approvals", headers=auth_headers(USER_A, ORG_S))
        assert approval_id in {a["id"] for a in inbox.json()["approvals"]}
    async with org_world() as session:
        portal = await session.get(BoardPortalRow, thread_id)
        assert portal.published_id is None and portal.submission_key.startswith(client_portal.AGENCY_UPDATE_KEY_PREFIX)
        action = await session.get(PendingActionRow, approval_id)
        assert action.action_type == "portal_publish" and action.status == "pending" and action.user_id == STORAGE_S
        messages = (await session.execute(select(BoardMessageRow).where(BoardMessageRow.thread_id == thread_id))).scalars().all()
        assert {m.visibility for m in messages} == {"internal"}
        assert any("Promise check" in m.body for m in messages)
    assert not email_spy.calls


@pytest.mark.asyncio
async def test_email_approval_is_pending_to_the_client_contact_and_never_sent(org_world, engagements, email_spy):  # noqa: F811
    await _seed(org_world)
    am = auth_headers(AM, ORG_S)
    async with _http(_app(org_world)) as client:
        first = await client.post(f"{URL}/email-approval", json={"week": 1}, headers=am)
        assert first.status_code == 201, first.text
        assert first.json()["status"] == "pending" and first.json()["recipient_user_id"] == CONTACT
        second = await client.post(f"{URL}/email-approval", json={"week": 1, "dashboard_url": "https://dashboards.example.test/client-a-v2"}, headers=am)
        assert second.status_code == 201, second.text
        assert second.json()["superseded"] == [first.json()["approval_id"]]
    async with org_world() as session:
        newest = await session.get(PendingActionRow, second.json()["approval_id"])
        assert newest.action_type == "email" and newest.status == "pending"
        assert newest.target == f"{CONTACT}@example.com"
        assert newest.executed_at is None and newest.decided_at is None
        assert newest.payload["subject"] == "Your week 1 update" and "client-a-v2" in newest.payload["body"]
        assert newest.payload["weekly_update"]["held"] is False
        old = await session.get(PendingActionRow, first.json()["approval_id"])
        assert old.status == "rejected" and old.executed_at is None
        events = {e.action for e in (await session.execute(select(AuditEventRow))).scalars().all()}
        assert "weekly_update.email_approval.created" in events
    assert not email_spy.calls


@pytest.mark.asyncio
async def test_held_draft_is_refused_until_an_override_note(org_world, engagements, email_spy):  # noqa: F811
    await _seed(org_world)
    engagements["client-a"] = _without_ads_evidence()
    am = auth_headers(AM, ORG_S)
    async with _http(_app(org_world)) as client:
        preview = await client.get(f"{URL}/preview", params={"week": 1}, headers=am)
        assert preview.json()["held"] is True and preview.json()["can_submit"] is False
        for path in ("portal-draft", "email-approval"):
            refused = await client.post(f"{URL}/{path}", json={"week": 1}, headers=am)
            assert refused.status_code == 409, refused.text
            assert any("p-ads" in r for r in refused.json()["detail"]["hold_reasons"])
            blank = await client.post(f"{URL}/{path}", json={"week": 1, "override_note": "  "}, headers=am)
            assert blank.status_code == 409
        async with org_world() as session:
            assert (await session.execute(select(PendingActionRow))).first() is None
            assert (await session.execute(select(BoardThreadRow))).first() is None

        note = "Client confirmed the campaign is live on our call; screenshot coming"
        email = await client.post(f"{URL}/email-approval", json={"week": 1, "override_note": note}, headers=am)
        assert email.status_code == 201, email.text
        portal = await client.post(f"{URL}/portal-draft", json={"week": 1, "override_note": note}, headers=am)
        assert portal.status_code == 200, portal.text
    async with org_world() as session:
        action = await session.get(PendingActionRow, email.json()["approval_id"])
        assert action.status == "pending" and action.payload["weekly_update"]["override_note"] == note
        assert action.payload["weekly_update"]["held"] is True
        reviews = (await session.execute(select(BoardMessageRow).where(BoardMessageRow.thread_id == portal.json()["thread_id"], BoardMessageRow.author_kind == "owner"))).scalars().all()
        assert any(note in m.body for m in reviews)
        overrides = (await session.execute(select(AuditEventRow).where(AuditEventRow.action == "weekly_update.hold_overridden"))).scalars().all()
        assert len(overrides) == 2
    assert not email_spy.calls


@pytest.mark.asyncio
async def test_engagement_store_absent_or_record_missing(org_world, monkeypatch):  # noqa: F811
    await _seed(org_world)
    am = auth_headers(AM, ORG_S)
    async with _http(_app(org_world)) as client:
        monkeypatch.setattr(weekly_updates, "_engagement_service", lambda: None)
        assert (await client.get(f"{URL}/preview", params={"week": 1}, headers=am)).status_code == 503

        async def none(client_id):
            return None

        monkeypatch.setattr(weekly_updates, "_engagement_service", lambda: none)
        assert (await client.get(f"{URL}/preview", params={"week": 1}, headers=am)).status_code == 404

        async def wrong(client_id):
            return _snap(client_id="client-b")

        monkeypatch.setattr(weekly_updates, "_engagement_service", lambda: wrong)
        assert (await client.get(f"{URL}/preview", params={"week": 1}, headers=am)).status_code == 409


@pytest.mark.asyncio
async def test_email_needs_exactly_one_active_contact(org_world, engagements, email_spy):  # noqa: F811
    await _seed(org_world)
    async with org_world() as session, session.begin():
        session.add(UserRow(id="user-contact-2", email="user-contact-2@example.com", password_hash=None, system_role="user", needs_setup=False, token_version=0, created_at=datetime.now(UTC)))
        session.add(ClientAssignmentRow(client_id="client-a", user_id="user-contact-2", organization_id=ORG_S, role="client_contact"))
    am = auth_headers(AM, ORG_S)
    async with _http(_app(org_world)) as client:
        ambiguous = await client.post(f"{URL}/email-approval", json={"week": 1}, headers=am)
        assert ambiguous.status_code == 422 and ambiguous.json()["detail"]["contact_user_ids"] == [CONTACT, "user-contact-2"]
        stranger = await client.post(f"{URL}/email-approval", json={"week": 1, "contact_user_id": MEMBER}, headers=am)
        assert stranger.status_code == 422
        chosen = await client.post(f"{URL}/email-approval", json={"week": 1, "contact_user_id": "user-contact-2"}, headers=am)
        assert chosen.status_code == 201, chosen.text
    async with org_world() as session:
        row = await session.get(PendingActionRow, chosen.json()["approval_id"])
        assert row.target == "user-contact-2@example.com" and row.status == "pending"
    assert not email_spy.calls


# ---------------------------------------------------------------------------
# preview_weekly_update (lazy engagement store)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_preview_weekly_update_loads_lazily_and_handles_absent_store(monkeypatch):
    from app.gateway import weekly_update as module

    monkeypatch.setattr(module, "engagement_service", lambda: None)
    assert await module.preview_weekly_update("client-a", 1) is None

    async def provider(client_id):
        return _snap() if client_id == "client-a" else None

    monkeypatch.setattr(module, "engagement_service", lambda: provider)
    draft = await module.preview_weekly_update("client-a", 1)
    assert draft is not None and draft.note == build_weekly_update(_snap(), 1, None).note
    assert await module.preview_weekly_update("client-z", 1) is None

    monkeypatch.setattr(module, "engagement_service", lambda: lambda client_id: _snap(client_id="client-b"))
    with pytest.raises(ValueError):
        await module.preview_weekly_update("client-a", 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("flagged", [False, True])
async def test_polish_is_skipped_for_no_phi_clients(org_world, engagements, monkeypatch, flagged):  # noqa: F811
    await _seed(org_world)
    if flagged:
        async with org_world() as session, session.begin():
            row = await session.get(ClientRow, "client-a")
            row.no_phi = True
    model = _FakeModel(build_weekly_update(_snap(), 1, None).note.replace("Everything is on track this week.", "Good week, all on track."))
    monkeypatch.setattr(weekly_updates, "_polish_model", lambda: model)
    async with _http(_app(org_world)) as client:
        result = await client.get(f"{URL}/preview", params={"week": 1, "polish": "true"}, headers=auth_headers(AM, ORG_S))
    assert result.status_code == 200, result.text
    body = result.json()
    if flagged:
        assert model.calls == [] and body["polished"] is False
        assert any("no-PHI" in w for w in body["warnings"])
        assert "Everything is on track" in body["note"]
    else:
        assert len(model.calls) == 1 and body["polished"] is True


def test_weekless_promise_fails_closed_as_held():
    snap = _snap()
    snap["promises"].append({"id": "p-no-week", "text": "Unscheduled commitment", "week": None, "source": "scope", "status": "open"})
    draft = build_weekly_update(snap, 1, None)
    assert draft.held is True
    assert any(item.promise_id == "p-no-week" and item.status == MISSING_EVIDENCE for item in draft.promise_check)
