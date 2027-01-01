"""WP1 client engagement record: API, permissions, migration, promise
derivation, plan-versus-contract check, Fireflies import and agent tools.

Synthetic data only. No live model or external API is called: the model is a
fake async callable and Fireflies is a stub client.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime
from types import SimpleNamespace

import httpx
import pytest
import sqlalchemy as sa
from alembic import command
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from org_isolation_fixtures import ORG_A, ORG_S, STORAGE_S, USER_A, USER_C, auth_headers, org_world  # noqa: F401
from sqlalchemy.ext.asyncio import create_async_engine

from app.gateway.auth_middleware import AuthMiddleware
from app.gateway.routers import engagements as router_mod
from deerflow.integrations.fireflies import FirefliesMeeting
from deerflow.persistence.bootstrap import _get_alembic_config
from deerflow.persistence.clients.model import ClientAssignmentRow, ClientRow
from deerflow.persistence.engagements import planning
from deerflow.persistence.engagements import service as svc
from deerflow.persistence.engagements.schema import SNAPSHOT_FIELDS, EngagementSnapshot
from deerflow.persistence.organizations.model import OrganizationMemberRow
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.context_keys import CLIENT_WORK_PLAN_ACCESS_CONTEXT_KEY
from deerflow.tools.builtins import engagement_tools
from deerflow.tools.client_work_plan_access import ClientWorkPlanAccess
from deerflow.tools.engagement_access import ENGAGEMENT_TOOL_NAMES

CLIENT = "client-gamma"
OTHER_CLIENT = "client-delta"
USER_AM, USER_CONTRIB, USER_PLAIN, USER_CONTACT = "user-am", "user-contrib", "user-plain", "user-contact"
BASE = f"/api/engagements/{CLIENT}"

SCOPE = {
    "reference": "SOW-0001",
    "signed": True,
    "deliverables": [
        {"id": "ads-mgmt", "clause": "2.1", "title": "Google Ads management", "cadence": "weekly", "due_week": 1},
        {"id": "landing-page", "clause": "2.2", "title": "Landing page build", "cadence": "once", "due_week": 2},
        {"id": "monthly-report", "clause": "3.1", "title": "Monthly performance report", "cadence": "monthly", "due_week": 4},
    ],
}
KICKOFF = {
    "reference": "KO-0001",
    "held_at": "2026-01-05T15:00:00Z",
    "account_manager": "Synthetic Account Manager",
    "objective": "More booked cleanings from search",
    "notes": "Kickoff call.\nWe will launch the landing page build by week 2.\nPromise: weekly check-ins every Friday",
    "expected_lead_events": ["form fill", "phone call"],
    "dependencies": ["Ads account access"],
    "out_of_scope_requests": ["Social media posting"],
}


async def _seed(sf) -> None:
    now = datetime.now(UTC)
    async with sf() as session, session.begin():
        for uid in (USER_AM, USER_CONTRIB, USER_PLAIN, USER_CONTACT):
            session.add(UserRow(id=uid, email=f"{uid}@example.test", password_hash=None, system_role="user", needs_setup=False, token_version=0, created_at=now))
            session.add(OrganizationMemberRow(organization_id=ORG_S, user_id=uid, role="member", status="active", created_at=now, updated_at=now))
        session.add_all(
            [
                ClientRow(id=CLIENT, organization_id=ORG_S, display_name="Synthetic Gamma Dental"),
                ClientRow(id=OTHER_CLIENT, organization_id=ORG_A, display_name="Synthetic Delta"),
                ClientAssignmentRow(client_id=CLIENT, user_id=USER_AM, organization_id=ORG_S, role="account_manager"),
                ClientAssignmentRow(client_id=CLIENT, user_id=USER_CONTRIB, organization_id=ORG_S, role="contributor"),
                ClientAssignmentRow(client_id=CLIENT, user_id=USER_CONTACT, organization_id=ORG_S, role="client_contact"),
            ]
        )


def _http() -> httpx.AsyncClient:
    app = FastAPI()
    app.add_middleware(AuthMiddleware)
    app.include_router(router_mod.router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


AM = auth_headers(USER_AM, ORG_S)


async def _scoped(client: httpx.AsyncClient) -> dict:
    put = await client.put(f"{BASE}/scope", json=SCOPE, headers=AM)
    assert put.status_code == 200, put.text
    kick = await client.put(f"{BASE}/kickoff", json=KICKOFF, headers=AM)
    assert kick.status_code == 200, kick.text
    return kick.json()


# ---------------------------------------------------------------------------
# API flow
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_full_flow_returns_exact_snapshot_shape(org_world):  # noqa: F811
    await _seed(org_world)
    async with _http() as client:
        missing = await client.get(BASE, headers=AM)
        assert missing.status_code == 404
        await _scoped(client)
        derived = await client.post(f"{BASE}/promises/derive", json={"commitments": [{"text": "Set up call tracking notes", "week": 3, "deliverable_id": "ads-mgmt"}]}, headers=AM)
        assert derived.status_code == 200, derived.text
        assert derived.json()["source"] == "deterministic"
        plan = await client.post(f"{BASE}/plan", json={}, headers=AM)
        assert plan.status_code == 200, plan.text
        assert [w["starts_on"] for w in plan.json()["week_plan"]] == ["2026-01-05", "2026-01-12", "2026-01-19", "2026-01-26"]
        links = await client.patch(BASE, json={"dashboard_url": "https://dashboard.example.test/gamma", "next_call": {"kind": "monthly_report", "at": "2026-02-02T16:00:00Z", "link": "https://meet.example.test/gamma"}}, headers=AM)
        assert links.status_code == 200, links.text
        kept = await client.patch(f"{BASE}/promises/c-landing-page", json={"status": "kept", "evidence": "https://example.test/landing-preview"}, headers=AM)
        assert kept.status_code == 200, kept.text
        logged = await client.post(f"{BASE}/work-log", json={"week": 2, "deliverable_id": "landing-page", "state": "shipped", "note": "Live", "evidence": "https://example.test/landing-preview"}, headers=AM)
        assert logged.status_code == 200, logged.text
        got = await client.get(BASE, headers=AM)
    assert got.status_code == 200
    body = got.json()
    assert tuple(body) == SNAPSHOT_FIELDS == ("client_id", "signed_scope", "kickoff", "promises", "week_plan", "work_log", "next_call", "dashboard_url")
    assert EngagementSnapshot.model_validate(body).client_id == CLIENT
    assert set(body["signed_scope"]) == {"reference", "signed", "deliverables"}
    assert set(body["signed_scope"]["deliverables"][0]) == {"id", "clause", "title", "cadence", "due_week"}
    assert set(body["kickoff"]) == {"reference", "held_at", "account_manager", "objective", "questions", "notes", "expected_lead_events", "dependencies", "out_of_scope_requests"}
    assert set(body["promises"][0]) == {"id", "text", "source", "clause_ref", "week", "status", "evidence", "deliverable_id"}
    assert set(body["week_plan"][0]) == {"week", "starts_on", "items"} and set(body["week_plan"][0]["items"][0]) == {"deliverable_id", "title", "promise_ids"}
    assert set(body["work_log"][0]) == {"week", "deliverable_id", "state", "note", "evidence"}
    assert set(body["next_call"]) == {"kind", "at", "link"}
    assert body["dashboard_url"] == "https://dashboard.example.test/gamma"
    assert int(got.headers[router_mod.REVISION_HEADER]) >= 7
    landing = next(p for p in body["promises"] if p["id"] == "c-landing-page")
    assert landing == {"id": "c-landing-page", "text": "Landing page build", "source": "contract", "clause_ref": "2.2", "week": 2, "status": "kept", "evidence": "https://example.test/landing-preview", "deliverable_id": "landing-page"}


@pytest.mark.asyncio
async def test_writes_reject_invalid_states(org_world):  # noqa: F811
    await _seed(org_world)
    async with _http() as client:
        assert (await client.put(f"{BASE}/kickoff", json=KICKOFF, headers=AM)).status_code == 404  # scope first
        assert (await client.put(f"{BASE}/scope", json={**SCOPE, "reference": ""}, headers=AM)).status_code == 422  # signed needs reference
        dup = {**SCOPE, "deliverables": [SCOPE["deliverables"][0], SCOPE["deliverables"][0]]}
        assert (await client.put(f"{BASE}/scope", json=dup, headers=AM)).status_code == 422
        await _scoped(client)
        await client.post(f"{BASE}/promises/derive", json={}, headers=AM)
        no_evidence = await client.patch(f"{BASE}/promises/c-landing-page", json={"status": "kept"}, headers=AM)
        assert no_evidence.status_code == 422
        assert (await client.patch(f"{BASE}/promises/nope", json={"status": "missed"}, headers=AM)).status_code == 404
        assert (await client.post(f"{BASE}/work-log", json={"week": 1, "deliverable_id": "ads-mgmt", "state": "shipped"}, headers=AM)).status_code == 422
        assert (await client.post(f"{BASE}/work-log", json={"week": 1, "deliverable_id": "seo", "state": "next"}, headers=AM)).status_code == 422
        assert (await client.patch(BASE, json={"dashboard_url": "http://insecure.example.test"}, headers=AM)).status_code == 422
        assert (await client.put(f"{BASE}/kickoff", json={"held_at": "next tuesday"}, headers=AM)).status_code == 422
        assert (await client.put(f"{BASE}/kickoff/answers", json={"answers": [{"question_id": "q-unknown", "answer": "x"}]}, headers=AM)).status_code == 422


@pytest.mark.asyncio
async def test_plan_without_any_start_date_is_refused_not_invented(org_world):  # noqa: F811
    await _seed(org_world)
    async with _http() as client:
        assert (await client.put(f"{BASE}/scope", json=SCOPE, headers=AM)).status_code == 200
        refused = await client.post(f"{BASE}/plan", json={}, headers=AM)
        assert refused.status_code == 422
        given = await client.post(f"{BASE}/plan", json={"start_date": "2026-03-02", "weeks": 2}, headers=AM)
    assert given.status_code == 200
    assert [w["starts_on"] for w in given.json()["week_plan"]] == ["2026-03-02", "2026-03-09"]


# ---------------------------------------------------------------------------
# Permissions
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("actor", "org", "expected"),
    [
        (USER_A, ORG_S, 200),  # owner
        (USER_C, ORG_S, 200),  # admin
        (USER_AM, ORG_S, 200),  # assigned account manager
        (USER_CONTRIB, ORG_S, 200),  # assigned contributor
        (USER_PLAIN, ORG_S, 404),  # member without an assignment
        (USER_CONTACT, ORG_S, 403),  # client contact
        (USER_A, ORG_A, 404),  # wrong workspace
    ],
)
async def test_access_matrix(org_world, actor, org, expected):  # noqa: F811
    await _seed(org_world)
    async with _http() as client:
        await _scoped(client)
        got = await client.get(BASE, headers=auth_headers(actor, org))
        write = await client.post(f"{BASE}/kickoff/notes", json={"text": "Synthetic note"}, headers=auth_headers(actor, org))
    assert got.status_code == expected, got.text
    assert write.status_code == expected, write.text


@pytest.mark.asyncio
async def test_client_system_role_gets_403(org_world):  # noqa: F811
    await _seed(org_world)
    async with org_world() as session, session.begin():
        (await session.get(UserRow, USER_CONTRIB)).system_role = "client"
    async with _http() as client:
        await _scoped(client)
        got = await client.get(BASE, headers=auth_headers(USER_CONTRIB, ORG_S))
    assert got.status_code == 403


@pytest.mark.asyncio
async def test_other_workspace_client_is_not_found(org_world):  # noqa: F811
    await _seed(org_world)
    async with _http() as client:
        got = await client.put(f"/api/engagements/{OTHER_CLIENT}/scope", json=SCOPE, headers=AM)
    assert got.status_code == 404


@pytest.mark.asyncio
async def test_get_engagement_snapshot_is_workspace_scoped(org_world):  # noqa: F811
    await _seed(org_world)
    async with _http() as client:
        await _scoped(client)
    snapshot = await svc.get_engagement_snapshot(CLIENT, organization_id=ORG_S)
    assert snapshot is not None and tuple(snapshot) == SNAPSHOT_FIELDS and snapshot["client_id"] == CLIENT
    assert await svc.get_engagement_snapshot(CLIENT, organization_id=ORG_A) is None
    assert await svc.get_engagement_snapshot("client-missing", organization_id=ORG_S) is None


# ---------------------------------------------------------------------------
# Kickoff questions (deterministic, fake model, fallback)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_questions_deterministic_then_fake_model_then_fallback(org_world, monkeypatch):  # noqa: F811
    await _seed(org_world)
    async with _http() as client:
        await _scoped(client)
        first = await client.post(f"{BASE}/kickoff/questions", json={}, headers=AM)
        assert first.status_code == 200, first.text
        assert first.json()["source"] == "deterministic"
        ids = [q["id"] for q in first.json()["questions"]]
        assert ids[:2] == ["q-objective", "q-deliv-ads-mgmt"] and "q-leads" in ids and any(i.startswith("q-dep-") for i in ids) and any(i.startswith("q-oos-") for i in ids)
        assert all("Synthetic Gamma Dental" in q["text"] or q["id"].startswith(("q-dep-", "q-oos-", "q-reporting")) for q in first.json()["questions"])
        answered = await client.put(f"{BASE}/kickoff/answers", json={"answers": [{"question_id": "q-leads", "answer": "Form fills and calls"}]}, headers=AM)
        assert answered.status_code == 200

        calls: list[tuple[str, str]] = []

        async def fake_model(system: str, user: str) -> str:
            calls.append((system, user))
            return 'Here you go: ["What hours does the front desk answer calls?"]'

        monkeypatch.setattr(router_mod, "_run_model", fake_model)
        second = await client.post(f"{BASE}/kickoff/questions", json={"use_model": True}, headers=AM)
        assert second.json()["source"] == "model" and len(calls) == 1
        texts = {q["id"]: q for q in second.json()["questions"]}
        assert texts["q-leads"]["answer"] == "Form fills and calls"
        assert any(i.startswith("q-ai-") for i in texts)

        async def broken_model(system: str, user: str) -> str:
            raise RuntimeError("model offline")

        monkeypatch.setattr(router_mod, "_run_model", broken_model)
        third = await client.post(f"{BASE}/kickoff/questions", json={"use_model": True, "save": False}, headers=AM)
    assert third.json()["source"] == "deterministic_fallback"
    assert third.json()["saved"] is False


@pytest.mark.asyncio
async def test_no_phi_client_never_calls_the_model(org_world, monkeypatch):  # noqa: F811
    await _seed(org_world)
    async with org_world() as session, session.begin():
        (await session.get(ClientRow, CLIENT)).no_phi = True

    async def must_not_run(system: str, user: str) -> str:
        raise AssertionError("model called for a no-PHI client")

    monkeypatch.setattr(router_mod, "_run_model", must_not_run)
    async with _http() as client:
        await _scoped(client)
        questions = await client.post(f"{BASE}/kickoff/questions", json={"use_model": True}, headers=AM)
        derived = await client.post(f"{BASE}/promises/derive", json={"use_model": True}, headers=AM)
    assert questions.json()["source"] == "deterministic_fallback"
    assert derived.json()["source"] == "deterministic_fallback"


@pytest.mark.asyncio
async def test_no_phi_workspace_never_calls_the_model(org_world, monkeypatch):  # noqa: F811
    """A workspace-level no-PHI flag blocks model steps even when the client row is not flagged."""
    await _seed(org_world)

    calls: list[str] = []

    async def must_not_run(system: str, user: str) -> str:
        calls.append(user[:40])
        raise AssertionError("model called in a no-PHI workspace")

    async def flagged(*args, **kwargs) -> bool:
        return True

    monkeypatch.setattr(router_mod, "_run_model", must_not_run)
    monkeypatch.setattr(router_mod, "organization_is_no_phi", flagged)
    async with _http() as client:
        await _scoped(client)
        questions = await client.post(f"{BASE}/kickoff/questions", json={"use_model": True}, headers=AM)
        derived = await client.post(f"{BASE}/promises/derive", json={"use_model": True}, headers=AM)
    assert questions.status_code == 200 and derived.status_code == 200
    assert calls == []  # the service swallows model errors, so check the model was never reached


# ---------------------------------------------------------------------------
# Promise derivation and the week plan (pure)
# ---------------------------------------------------------------------------


def _snapshot(**overrides) -> dict:
    base = EngagementSnapshot.model_validate({"client_id": CLIENT, "signed_scope": SCOPE, "kickoff": KICKOFF}).model_dump(mode="json")
    return {**base, **overrides}


def test_promise_derivation_from_clauses_and_kickoff():
    snap = _snapshot()
    commitments = [{"text": t} for t in planning.extract_commitments(snap["kickoff"]["notes"])]
    assert [c["text"] for c in commitments] == ["We will launch the landing page build by week 2.", "weekly check-ins every Friday"]
    promises = planning.derive_promises(snap, commitments)
    ids = [p["id"] for p in promises]
    assert ids[:6] == ["c-ads-mgmt-w1", "c-ads-mgmt-w2", "c-ads-mgmt-w3", "c-ads-mgmt-w4", "c-landing-page", "c-monthly-report-w4"]
    kickoff = [p for p in promises if p["source"] == "kickoff"]
    assert kickoff[0]["clause_ref"] == "2.2" and kickoff[0]["week"] == 2 and kickoff[0]["id"].startswith("k-")
    assert kickoff[1]["clause_ref"] is None and kickoff[1]["week"] == 1
    assert all(p["status"] == "open" and p["evidence"] is None for p in promises)


def test_kickoff_questions_tolerate_missing_cadence_and_due_week():
    """A stored deliverable with a None, missing or non-text cadence (or no due week) must not break the question list."""
    odd = [
        {"id": "d-none", "clause": "1.1", "title": "No cadence", "cadence": None, "due_week": None},
        {"id": "d-missing", "clause": "1.2", "title": "Missing keys"},
        {"id": "d-list", "clause": "1.3", "title": "Unhashable cadence", "cadence": ["weekly"], "due_week": "3"},
        {"id": "d-weekly", "clause": "1.4", "title": "Weekly work", "cadence": "weekly", "due_week": 2},
    ]
    questions = planning.propose_kickoff_questions({"client_id": CLIENT, "signed_scope": {"deliverables": odd}, "kickoff": {}}, "Synthetic Gamma Dental")
    by_id = {q["id"]: q["text"] for q in questions}
    assert "due by week 1)" in by_id["q-deliv-d-none"]
    assert "due by week 1)" in by_id["q-deliv-d-missing"]
    assert "due by week 1)" in by_id["q-deliv-d-list"]
    assert "due every week)" in by_id["q-deliv-d-weekly"]
    assert all(q["answer"] is None for q in questions)
    # No scope at all still yields the generic questions.
    assert len(planning.propose_kickoff_questions({"client_id": CLIENT}, "")) >= 4


def test_plan_check_tolerates_items_without_a_deliverable_id():
    snap = _snapshot(week_plan=[{"week": 1, "starts_on": "2026-01-05", "items": [{"deliverable_id": "ads-mgmt", "title": "Ads", "promise_ids": []}]}])
    snap["week_plan"][0]["items"].append({"title": "No id at all"})
    snap["week_plan"][0]["items"].append({"deliverable_id": None, "title": "Null id", "promise_ids": None})
    result = planning.check_plan_against_contract(snap, [{"title": "Landing page build"}, {"title": "Social media posting", "deliverable_id": ["x"]}, {"deliverable_id": None}])
    kinds = [(f["kind"], f["ref"]) for f in result["flags"]]
    assert ("unscoped_item", "week 1: No id at all") in kinds and ("unscoped_item", "week 1: Null id") in kinds
    assert any(k == "unscoped_item" and ref == "Landing page build" for k, ref in kinds)
    assert ("matches_out_of_scope_request", "Social media posting") in kinds
    assert result["ok"] is False


def test_rederive_keeps_status_and_evidence_and_history():
    snap = _snapshot()
    first = planning.derive_promises(snap, [])
    first[4] = {**first[4], "status": "kept", "evidence": "https://example.test/proof"}
    gone = {"id": "c-retired-w1", "text": "Retired", "source": "contract", "clause_ref": "9.9", "week": 1, "status": "missed", "evidence": None}
    again = planning.derive_promises({**snap, "promises": [*first, gone]}, [])
    by_id = {p["id"]: p for p in again}
    assert by_id["c-landing-page"]["status"] == "kept" and by_id["c-landing-page"]["evidence"] == "https://example.test/proof"
    assert by_id["c-retired-w1"]["status"] == "missed"  # non-open history is kept


def test_action_items_block_and_monthly_cadence():
    notes = "Fireflies ff-1 · Kickoff\nSummary text\nAction items:\n- Send the Monthly performance report template in week 3\n- Client to share logo files"
    found = planning.extract_commitments(notes)
    assert found == ["Send the Monthly performance report template in week 3", "Client to share logo files"]
    assert planning.occurrences({"id": "r", "cadence": "monthly", "due_week": 4}, 12) == [4, 8, 12]
    assert planning.occurrences({"id": "o", "cadence": "once", "due_week": 9}, 4) == []


def test_week_plan_ties_items_to_deliverables_and_promises():
    snap = _snapshot()
    commitments = [{"text": "We will launch the landing page build by week 2."}, {"text": "Call tracking review", "week": 3, "deliverable_id": "ads-mgmt"}]
    snap["promises"] = planning.derive_promises(snap, commitments)
    plan = planning.build_week_plan(snap, date(2026, 1, 5))
    assert [w["week"] for w in plan] == [1, 2, 3, 4]
    week2 = {i["deliverable_id"]: i for i in plan[1]["items"]}
    assert set(week2) == {"ads-mgmt", "landing-page"}
    assert week2["landing-page"]["promise_ids"][0] == "c-landing-page" and week2["landing-page"]["promise_ids"][1].startswith("k-")
    week3 = {i["deliverable_id"]: i for i in plan[2]["items"]}
    assert len(week3["ads-mgmt"]["promise_ids"]) == 2
    assert {i["deliverable_id"] for i in plan[3]["items"]} == {"ads-mgmt", "monthly-report"}


# ---------------------------------------------------------------------------
# Plan versus contract
# ---------------------------------------------------------------------------


def test_plan_check_flags_unscoped_items_and_out_of_scope_requests():
    snap = _snapshot()
    snap["promises"] = planning.derive_promises(snap, [{"text": "weekly check-ins every Friday"}])
    snap["week_plan"] = planning.build_week_plan(snap, date(2026, 1, 5))
    snap["week_plan"][0]["items"].append({"deliverable_id": "seo-audit", "title": "SEO audit", "promise_ids": ["k-missing"]})
    result = planning.check_plan_against_contract(snap, [{"title": "Social media posting calendar"}, {"title": "Google Ads management tune-up", "deliverable_id": "ads-mgmt"}])
    kinds = [(f["kind"], f["ref"]) for f in result["flags"]]
    assert result["ok"] is False
    assert ("unscoped_item", "week 1: SEO audit") in kinds
    assert ("unknown_promise", "k-missing") in kinds
    assert ("unscoped_item", "Social media posting calendar") in kinds
    assert ("matches_out_of_scope_request", "Social media posting calendar") in kinds
    assert ("out_of_scope_request", "Social media posting") in kinds
    assert any(k == "promise_without_clause" for k, _ in kinds)
    assert not any(ref == "Google Ads management tune-up" for _, ref in kinds)


def test_plan_check_clean_plan_only_reports_review_flags():
    snap = _snapshot(kickoff={**_snapshot()["kickoff"], "out_of_scope_requests": []})
    snap["promises"] = planning.derive_promises(snap, [])
    snap["week_plan"] = planning.build_week_plan(snap, date(2026, 1, 5))
    result = planning.check_plan_against_contract(snap)
    assert result == {"client_id": CLIENT, "ok": True, "checked_items": 6, "flags": []}
    unsigned = planning.check_plan_against_contract({**snap, "signed_scope": {**snap["signed_scope"], "signed": False}})
    assert unsigned["ok"] is False and unsigned["flags"][0]["kind"] == "scope_unsigned"


@pytest.mark.asyncio
async def test_plan_check_endpoints(org_world):  # noqa: F811
    await _seed(org_world)
    async with _http() as client:
        await _scoped(client)
        await client.post(f"{BASE}/promises/derive", json={}, headers=AM)
        await client.post(f"{BASE}/plan", json={}, headers=AM)
        saved = await client.get(f"{BASE}/plan-check", headers=AM)
        proposed = await client.post(f"{BASE}/plan-check", json={"proposed_items": [{"title": "Social media posting"}]}, headers=AM)
    assert saved.status_code == 200 and proposed.status_code == 200
    assert {f["kind"] for f in proposed.json()["flags"]} >= {"unscoped_item", "matches_out_of_scope_request", "out_of_scope_request"}


# ---------------------------------------------------------------------------
# Fireflies import (stubbed integration)
# ---------------------------------------------------------------------------


class _FakeFireflies:
    is_configured = True
    cred_for_scrubbing = ""

    def __init__(self, meeting):
        self.meeting = meeting
        self.asked: list[str] = []

    async def get_transcript(self, transcript_id: str):
        self.asked.append(transcript_id)
        return self.meeting if self.meeting and self.meeting.id == transcript_id else None


def _meeting(tid: str) -> FirefliesMeeting:
    return FirefliesMeeting(
        id=tid,
        title="Synthetic kickoff",
        date_iso="2026-01-05",
        duration_minutes=30,
        transcript_url=None,
        participants=(),
        short_summary="Walked through the signed scope.",
        action_items=("Ship the Landing page build draft by week 2", "Client to send logo files"),
        keywords=(),
    )


@pytest.mark.asyncio
async def test_fireflies_import_appends_bound_transcript_only(org_world, monkeypatch):  # noqa: F811
    await _seed(org_world)
    fake = _FakeFireflies(_meeting("ffkick1"))
    monkeypatch.setattr(router_mod, "_get_fireflies_client", lambda: fake)
    monkeypatch.setenv("FIREFLIES_WORKSPACE_BINDINGS", json.dumps({ORG_S: {"transcript_ids": ["ffkick1"]}}))
    async with _http() as client:
        await _scoped(client)
        unbound = await client.post(f"{BASE}/kickoff/import-fireflies", json={"transcript_id": "ffother"}, headers=AM)
        imported = await client.post(f"{BASE}/kickoff/import-fireflies", json={"transcript_id": "ffkick1"}, headers=AM)
        derived = await client.post(f"{BASE}/promises/derive", json={}, headers=AM)
    assert unbound.status_code == 404
    assert imported.status_code == 200, imported.text
    notes = imported.json()["kickoff"]["notes"]
    assert notes.startswith("Kickoff call.") and "Fireflies ffkick1 · Synthetic kickoff (2026-01-05)" in notes and "Action items:\n- Ship the Landing page build draft by week 2" in notes
    texts = [p["text"] for p in derived.json()["promises"] if p["source"] == "kickoff"]
    assert "Ship the Landing page build draft by week 2" in texts
    assert fake.asked == ["ffother", "ffkick1"]


@pytest.mark.asyncio
async def test_fireflies_import_without_workspace_binding_is_not_found(org_world, monkeypatch):  # noqa: F811
    await _seed(org_world)
    fake = _FakeFireflies(_meeting("ffkick1"))
    monkeypatch.setattr(router_mod, "_get_fireflies_client", lambda: fake)
    monkeypatch.delenv("FIREFLIES_WORKSPACE_BINDINGS", raising=False)
    async with _http() as client:
        await _scoped(client)
        got = await client.post(f"{BASE}/kickoff/import-fireflies", json={"transcript_id": "ffkick1"}, headers=AM)
    assert got.status_code == 404
    assert fake.asked == []


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_migration_0055_applies_with_one_head(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'm.db'}")
    cfg = _get_alembic_config(engine)

    def tables() -> set[str]:
        sync = sa.create_engine(f"sqlite:///{tmp_path / 'm.db'}")
        try:
            return set(sa.inspect(sync).get_table_names())
        finally:
            sync.dispose()

    try:
        assert ScriptDirectory.from_config(cfg).get_heads() == ["0055_client_engagements"]
        await asyncio.to_thread(command.upgrade, cfg, "head")
        assert "client_engagements" in tables()
        sync = sa.create_engine(f"sqlite:///{tmp_path / 'm.db'}")
        try:
            columns = {c["name"] for c in sa.inspect(sync).get_columns("client_engagements")}
            uniques = sa.inspect(sync).get_unique_constraints("client_engagements")
        finally:
            sync.dispose()
        assert {"client_id", "organization_id", "signed_scope", "kickoff", "promises", "week_plan", "work_log", "next_call", "dashboard_url", "revision"} <= columns
        assert any(u["column_names"] == ["client_id"] for u in uniques)
        await asyncio.to_thread(command.downgrade, cfg, "0054_no_phi_flag")
        assert "client_engagements" not in tables()
        await asyncio.to_thread(command.upgrade, cfg, "head")
        assert "client_engagements" in tables()
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# Agent tools
# ---------------------------------------------------------------------------


def _runtime(actor: str = USER_AM, authorize=None):
    async def ok() -> None:
        return None

    async def unused(*_args):
        return {}

    access = ClientWorkPlanAccess(actor_id=actor, organization_id=ORG_S, storage_user_id=STORAGE_S, client_id=CLIENT, request_id="req-1", chat_id="chat-1", run_id="run-1", authorize=authorize or ok, read=unused, update=unused)
    context = {
        CLIENT_WORK_PLAN_ACCESS_CONTEXT_KEY: access,
        "agent_name": "momobot-max",
        "user_role": "user",
        "actor_user_id": actor,
        "organization_id": ORG_S,
        "storage_user_id": STORAGE_S,
        "thread_id": "chat-1",
        "run_id": "run-1",
    }
    return SimpleNamespace(context=context)


@pytest.mark.asyncio
async def test_agent_tools_read_propose_record_and_check(org_world):  # noqa: F811
    await _seed(org_world)
    async with _http() as client:
        await _scoped(client)
        await client.post(f"{BASE}/promises/derive", json={}, headers=AM)
        await client.post(f"{BASE}/plan", json={}, headers=AM)
    rt = _runtime()
    read = json.loads(await engagement_tools.read_engagement_snapshot.coroutine(runtime=rt))
    assert read["status"] == 200 and tuple(read["snapshot"]) == SNAPSHOT_FIELDS
    proposed = json.loads(await engagement_tools.propose_kickoff_questions.coroutine(runtime=rt, save=True))
    assert proposed["status"] == 200 and proposed["saved"] is True and proposed["questions"][0]["id"] == "q-objective"
    recorded = json.loads(await engagement_tools.record_kickoff_notes.coroutine(runtime=rt, notes="Client confirmed form fills count.", answers={"q-leads": "Form fills"}))
    assert recorded["status"] == 200 and recorded["answered"] == 1
    bad = json.loads(await engagement_tools.record_kickoff_notes.coroutine(runtime=rt, answers={"q-none": "x"}))
    assert bad["status"] == 422
    checked = json.loads(await engagement_tools.check_plan_against_contract.coroutine(runtime=rt, proposed_items=[{"title": "Social media posting"}]))
    assert checked["status"] == 200 and checked["ok"] is False
    assert {"unscoped_item", "matches_out_of_scope_request", "out_of_scope_request", "promise_without_clause"} <= {f["kind"] for f in checked["flags"]}


@pytest.mark.asyncio
async def test_agent_tools_refuse_without_binding_or_access(org_world):  # noqa: F811
    await _seed(org_world)
    async with _http() as client:
        await _scoped(client)

    async def refuse() -> None:
        raise PermissionError("binding revoked")

    unbound = SimpleNamespace(context={"agent_name": "momobot-max"})
    assert json.loads(await engagement_tools.read_engagement_snapshot.coroutine(runtime=unbound))["status"] == 404
    assert json.loads(await engagement_tools.read_engagement_snapshot.coroutine(runtime=_runtime(authorize=refuse)))["status"] == 404
    assert json.loads(await engagement_tools.read_engagement_snapshot.coroutine(runtime=_runtime(actor=USER_PLAIN)))["status"] == 404
    assert json.loads(await engagement_tools.read_engagement_snapshot.coroutine(runtime=_runtime(actor=USER_CONTACT)))["status"] == 403


def test_engagement_tools_register_with_the_work_plan_binding():
    from deerflow.agents.lead_agent.agent import _append_client_work_plan_tools_if_bound

    tools: list = []
    _append_client_work_plan_tools_if_bound(tools, _runtime().context)
    names = [t.name for t in tools]
    assert set(ENGAGEMENT_TOOL_NAMES) <= set(names)
    empty: list = []
    _append_client_work_plan_tools_if_bound(empty, {"agent_name": "momobot-max"})
    assert empty == []


# ---------------------------------------------------------------------------
# Review fixes: promises keyed by deliverable, and optimistic concurrency
# ---------------------------------------------------------------------------

SHARED_SCOPE = {
    "reference": "SOW-0002",
    "signed": True,
    "deliverables": [
        {"id": "weekly-report", "clause": "2.1", "title": "Weekly performance report", "cadence": "weekly", "due_week": 1},
        {"id": "monthly-call", "clause": "2.1", "title": "Monthly strategy call", "cadence": "monthly", "due_week": 4},
    ],
}


def _shared_snapshot() -> dict:
    base = EngagementSnapshot.model_validate({"client_id": CLIENT, "signed_scope": SHARED_SCOPE}).model_dump(mode="json")
    commitments = [{"text": "We will hold the monthly strategy call in week 4."}, {"text": "Send the Friday summary", "week": 4, "deliverable_id": "weekly-report"}]
    base["promises"] = planning.derive_promises(base, commitments)
    return base


def test_two_deliverables_under_one_clause_keep_their_own_promises():
    snap = _shared_snapshot()
    by_id = {p["id"]: p for p in snap["promises"]}
    assert by_id["c-weekly-report-w4"]["deliverable_id"] == "weekly-report"
    assert by_id["c-monthly-call-w4"]["deliverable_id"] == "monthly-call"
    assert {p["clause_ref"] for p in by_id.values() if p["source"] == "contract"} == {"2.1"}
    kickoff = {p["text"]: p for p in snap["promises"] if p["source"] == "kickoff"}
    assert kickoff["We will hold the monthly strategy call in week 4."]["deliverable_id"] == "monthly-call"
    assert kickoff["Send the Friday summary"]["deliverable_id"] == "weekly-report"
    week4 = {i["deliverable_id"]: i["promise_ids"] for i in planning.build_week_plan(snap, date(2026, 1, 5))[3]["items"]}
    assert set(week4) == {"weekly-report", "monthly-call"}
    assert "c-weekly-report-w4" in week4["weekly-report"] and "c-monthly-call-w4" not in week4["weekly-report"]
    assert "c-monthly-call-w4" in week4["monthly-call"] and "c-weekly-report-w4" not in week4["monthly-call"]
    kickoff_ids = {p["text"]: p["id"] for p in snap["promises"] if p["source"] == "kickoff"}
    assert kickoff_ids["We will hold the monthly strategy call in week 4."] in week4["monthly-call"]
    assert kickoff_ids["Send the Friday summary"] in week4["weekly-report"]


def test_records_saved_before_the_deliverable_field_still_plan_correctly():
    snap = _shared_snapshot()
    for p in snap["promises"]:
        p.pop("deliverable_id")  # older stored records have no deliverable_id
    week4 = {i["deliverable_id"]: i["promise_ids"] for i in planning.build_week_plan(snap, date(2026, 1, 5))[3]["items"]}
    assert "c-weekly-report-w4" in week4["weekly-report"] and "c-weekly-report-w4" not in week4["monthly-call"]
    assert "c-monthly-call-w4" in week4["monthly-call"] and "c-monthly-call-w4" not in week4["weekly-report"]
    kickoff_ids = {p["id"] for p in snap["promises"] if p["source"] == "kickoff"}
    assert not kickoff_ids & set(week4["weekly-report"] + week4["monthly-call"])  # ambiguous under a shared clause: never guessed


def test_promise_deliverable_id_must_be_a_record_key():
    snap = _shared_snapshot()
    snap["promises"][0]["deliverable_id"] = "not a key!"
    with pytest.raises(ValueError):
        EngagementSnapshot.model_validate(snap)


def _race(monkeypatch, times: int) -> dict:
    """Make a competing writer commit just before this write's UPDATE, ``times`` times.

    The competing write is a real UPDATE bumping the row's revision in the same database,
    which is what another request's committed save does to the row this write read.
    """
    from sqlalchemy import text
    from sqlalchemy.sql.dml import Update

    real = svc._factory
    fired = {"n": 0}

    def factory():
        make = real()

        def new():
            session = make()
            original = session.execute

            async def execute(stmt, *args, **kwargs):
                if isinstance(stmt, Update) and fired["n"] < times:
                    fired["n"] += 1
                    async with make() as other, other.begin():  # a second connection commits first
                        await other.execute(text("UPDATE client_engagements SET revision = revision + 1"))
                return await original(stmt, *args, **kwargs)

            session.execute = execute
            return session

        return new

    monkeypatch.setattr(svc, "_factory", factory)
    return fired


@pytest.mark.asyncio
async def test_stale_if_match_is_409_and_nothing_is_overwritten(org_world):  # noqa: F811
    await _seed(org_world)
    async with _http() as client:
        await _scoped(client)
        read = await client.get(BASE, headers=AM)
        revision = read.headers[router_mod.REVISION_HEADER]
        fresh = await client.post(f"{BASE}/kickoff/notes", json={"text": "Staff note one."}, headers={**AM, "If-Match": revision})
        assert fresh.status_code == 200
        assert int(fresh.headers[router_mod.REVISION_HEADER]) == int(revision) + 1
        stale = await client.post(f"{BASE}/kickoff/notes", json={"text": "Agent note from an old read."}, headers={**AM, "If-Match": revision})
        assert stale.status_code == 409
        assert (await client.post(f"{BASE}/kickoff/notes", json={"text": "x"}, headers={**AM, "If-Match": "abc"})).status_code == 400
        quoted = await client.post(f"{BASE}/kickoff/notes", json={"text": "Quoted tag works."}, headers={**AM, "If-Match": f'"{fresh.headers[router_mod.REVISION_HEADER]}"'})
        assert quoted.status_code == 200
        no_header = await client.post(f"{BASE}/kickoff/notes", json={"text": "No header writes against the latest."}, headers=AM)
        assert no_header.status_code == 200
        final = (await client.get(BASE, headers=AM)).json()["kickoff"]["notes"]
    assert "Staff note one." in final and "Quoted tag works." in final
    assert "Agent note from an old read." not in final  # the rejected write left no trace


@pytest.mark.asyncio
async def test_a_write_that_loses_the_race_gets_409_not_a_silent_overwrite(org_world, monkeypatch):  # noqa: F811
    await _seed(org_world)
    async with _http() as client:
        await _scoped(client)
    client_row = await svc.authorize_engagement(actor_id=USER_AM, organization_id=ORG_S, client_id=CLIENT)
    _snap, before = await svc.read_engagement(client_row)
    fired = _race(monkeypatch, times=1)
    with pytest.raises(svc.EngagementConflict):
        await svc.append_notes(client_row, actor_id=USER_AM, text="Lost the race.")
    assert fired["n"] == 1
    snap, after = await svc.read_engagement(client_row)
    assert after == before + 1  # only the competing writer's bump landed
    assert "Lost the race." not in snap["kickoff"]["notes"]


@pytest.mark.asyncio
async def test_service_rejects_a_stale_expected_revision(org_world):  # noqa: F811
    await _seed(org_world)
    async with _http() as client:
        await _scoped(client)
    client_row = await svc.authorize_engagement(actor_id=USER_AM, organization_id=ORG_S, client_id=CLIENT)
    _snap, revision = await svc.read_engagement(client_row)
    await svc.append_notes(client_row, actor_id=USER_AM, text="First.", expected_revision=revision)
    with pytest.raises(svc.EngagementConflict):
        await svc.append_notes(client_row, actor_id=USER_AM, text="Second from the old read.", expected_revision=revision)
    snap, _ = await svc.read_engagement(client_row)
    assert "First." in snap["kickoff"]["notes"] and "Second from the old read." not in snap["kickoff"]["notes"]


@pytest.mark.asyncio
async def test_agent_tool_rereads_and_retries_once_on_conflict(org_world, monkeypatch):  # noqa: F811
    await _seed(org_world)
    async with _http() as client:
        await _scoped(client)
        await client.put(f"{BASE}/kickoff/answers", json={"answers": []}, headers=AM)
    client_row = await svc.authorize_engagement(actor_id=USER_AM, organization_id=ORG_S, client_id=CLIENT)
    _snap, before = await svc.read_engagement(client_row)
    fired = _race(monkeypatch, times=1)
    out = json.loads(await engagement_tools.record_kickoff_notes.coroutine(runtime=_runtime(), notes="Agent note after a racing staff edit."))
    assert fired["n"] == 1 and out["status"] == 200
    snap, after = await svc.read_engagement(client_row)
    assert after == before + 2 and out["revision"] == after  # the other writer's bump, then the retried write
    assert "Agent note after a racing staff edit." in snap["kickoff"]["notes"]


@pytest.mark.asyncio
async def test_agent_tool_reports_409_after_a_second_conflict(org_world, monkeypatch):  # noqa: F811
    await _seed(org_world)
    async with _http() as client:
        await _scoped(client)
    client_row = await svc.authorize_engagement(actor_id=USER_AM, organization_id=ORG_S, client_id=CLIENT)
    fired = _race(monkeypatch, times=2)
    out = json.loads(await engagement_tools.record_kickoff_notes.coroutine(runtime=_runtime(), notes="Never lands."))
    assert fired["n"] == 2 and out["status"] == 409
    snap, _ = await svc.read_engagement(client_row)
    assert "Never lands." not in snap["kickoff"]["notes"]
