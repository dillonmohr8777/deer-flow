"""The client-shareable report summary: real SQL + AuthMiddleware, synthetic data only.

Who may read ``GET /api/client-reports/{client_id}/summary``: the client's own
contact in its customer workspace, workspace owners/admins, and the account
manager assigned to that client. Everyone else gets 404, and a client still
cannot reach the staff ``/api/reports/*`` surface.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from org_isolation_fixtures import ORG_S, USER_A, USER_B, auth_headers, org_world  # noqa: F401

from app.gateway.auth_middleware import AuthMiddleware
from app.gateway.routers import client_reports, reports
from app.gateway.routers.client_reports import build_highlights
from deerflow.persistence.clients.model import ClientAssignmentRow, ClientRow
from deerflow.persistence.organizations.identity import private_organization_id
from deerflow.persistence.organizations.model import OrganizationMemberRow, OrganizationRow
from deerflow.persistence.reports import ReportsRepository
from deerflow.persistence.user.model import UserRow

AM_ASSIGNED = "synthetic-am-assigned"
AM_OTHER = "synthetic-am-other"
CONTACT_B = "synthetic-contact-b"
STORE_A, STORE_B = "synthetic-store-a", "synthetic-store-b"
CUSTOMER_A, CUSTOMER_B = private_organization_id(STORE_A), private_organization_id(STORE_B)
CLIENT_USERS = {USER_B, CONTACT_B}
PATH = "/api/client-reports/{}/summary"


async def _user(request):
    actor = request.cookies["access_token"]
    return SimpleNamespace(id=actor, system_role="client" if actor in CLIENT_USERS else "user", email=f"{actor}@example.test")


async def _seed(sf):
    now = datetime.now(UTC)
    async with sf() as session, session.begin():
        for user in (AM_ASSIGNED, AM_OTHER, CONTACT_B, STORE_A, STORE_B):
            session.add(UserRow(id=user, email=f"{user}@example.test", password_hash=None, system_role="client" if user == CONTACT_B else "user", needs_setup=False, token_version=0, created_at=now))
        session.add_all(
            [
                OrganizationRow(id=CUSTOMER_A, slug=STORE_A, name="Synthetic Alpha workspace", status="active", storage_user_id=STORE_A, customer_client_id="client-a", created_at=now, updated_at=now),
                OrganizationRow(id=CUSTOMER_B, slug=STORE_B, name="Synthetic Beta workspace", status="active", storage_user_id=STORE_B, customer_client_id="client-b", created_at=now, updated_at=now),
                ClientRow(id="client-a", organization_id=ORG_S, display_name="Synthetic Alpha"),
                ClientRow(id="client-b", organization_id=ORG_S, display_name="Synthetic Beta"),
                ClientRow(id="client-c", organization_id=ORG_S, display_name="Synthetic Gamma"),
            ]
        )
        session.add_all(
            [
                OrganizationMemberRow(organization_id=ORG_S, user_id=AM_ASSIGNED, role="member", status="active", created_at=now, updated_at=now),
                OrganizationMemberRow(organization_id=ORG_S, user_id=AM_OTHER, role="member", status="active", created_at=now, updated_at=now),
                OrganizationMemberRow(organization_id=CUSTOMER_A, user_id=USER_A, role="owner", status="active", created_at=now, updated_at=now),
                OrganizationMemberRow(organization_id=CUSTOMER_A, user_id=USER_B, role="client", status="active", created_at=now, updated_at=now),
                OrganizationMemberRow(organization_id=CUSTOMER_B, user_id=CONTACT_B, role="client", status="active", created_at=now, updated_at=now),
                ClientAssignmentRow(client_id="client-a", user_id=AM_ASSIGNED, organization_id=ORG_S, role="account_manager"),
                ClientAssignmentRow(client_id="client-b", user_id=AM_OTHER, organization_id=ORG_S, role="account_manager"),
                ClientAssignmentRow(client_id="client-a", user_id=USER_B, organization_id=CUSTOMER_A, role="client_contact"),
                ClientAssignmentRow(client_id="client-b", user_id=CONTACT_B, organization_id=CUSTOMER_B, role="client_contact"),
            ]
        )
    repo = ReportsRepository(sf)
    synced = now - timedelta(hours=3)
    coverage = {"synced_window_start": (now - timedelta(days=31)).isoformat(), "synced_window_end": now.isoformat(), "coverage_complete": True}
    for key, ref, cred in (("google_ads", "ads-acct-synthetic-a", "GOOGLE_ADS_OAUTH_REF"), ("whatconverts", "wc-profile-synthetic-a", "WHATCONVERTS_API_TOKEN_REF")):
        await repo.upsert_connector_binding(CUSTOMER_A, connector_key=key, status="connected", external_account_ref=ref, credential_ref=cred, last_synced_at=synced, metadata=coverage)
    for name, kind, source in (("Synthetic Lead One", "form", "google_ads"), ("Synthetic Lead Two", "call", "whatconverts"), ("Synthetic Lead Three", "call", "whatconverts")):
        await repo.record_lead(CUSTOMER_A, lead_name=name, lead_type=kind, channel="google_ads", source_connector=source, occurred_at=now - timedelta(days=2))
    await repo.upsert_connector_binding(CUSTOMER_B, connector_key="google_ads", status="connected", external_account_ref="ads-acct-synthetic-b", credential_ref="GOOGLE_ADS_OAUTH_REF", last_synced_at=synced, metadata=coverage)
    await repo.record_lead(CUSTOMER_B, lead_name="Synthetic Lead Beta", lead_type="form", channel="google_ads", source_connector="google_ads", occurred_at=now - timedelta(days=1))
    return repo


@pytest_asyncio.fixture
async def world(org_world, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.gateway.deps.get_current_user_from_request", _user)
    repo = await _seed(org_world)
    app = FastAPI()
    app.add_middleware(AuthMiddleware)
    app.state.reports_repo = repo
    app.include_router(client_reports.router)
    app.include_router(reports.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client


@pytest.mark.asyncio
async def test_a_client_reads_its_own_report_with_numbers_and_highlights_but_no_internals(world):
    response = await world.get(PATH.format("client-a"), headers=auth_headers(USER_B, CUSTOMER_A))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["client_id"] == "client-a" and body["client_name"] == "Synthetic Alpha"
    # Google Ads and WhatConverts are connected; other lead connectors exist but this account never set them up.
    assert body["report_state"] == "partial"
    assert body["totals"]["total_leads"] == 3 and body["totals"]["forms"] == 1 and body["totals"]["calls"] == 2
    assert body["highlights"] == [
        "3 verified leads in the last 30 days: 1 form fill, 2 calls and 0 booked appointments.",
        "Most leads came in as calls (2 of 3).",
        "Clicks, impressions and other engagement are not counted as leads.",
    ]
    assert {source["name"] for source in body["sources"]} == {"Google Ads", "WhatConverts"}
    assert body["last_updated_at"] is not None
    # Nothing internal: no lead names, account or credential references, review documents.
    for secret in ("Synthetic Lead", "ads-acct", "wc-profile", "_REF", "credential", "review"):
        assert secret not in response.text


@pytest.mark.asyncio
async def test_a_client_cannot_read_another_clients_report(world):
    response = await world.get(PATH.format("client-b"), headers=auth_headers(USER_B, CUSTOMER_A))
    assert response.status_code == 404
    assert "Synthetic Beta" not in response.text


@pytest.mark.asyncio
async def test_a_client_cannot_read_its_own_client_from_another_clients_workspace(world):
    response = await world.get(PATH.format("client-a"), headers=auth_headers(CONTACT_B, CUSTOMER_B))
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_a_client_still_cannot_reach_the_staff_reports_surface(world):
    for path in ("/api/reports/summary", "/api/reports/leads", "/api/reports/connectors"):
        response = await world.get(path, headers=auth_headers(USER_B, CUSTOMER_A))
        assert response.status_code == 403, path


@pytest.mark.parametrize("client_id", ["client-a", "client-b"])
@pytest.mark.asyncio
async def test_a_workspace_owner_reads_every_clients_report(world, client_id):
    response = await world.get(PATH.format(client_id), headers=auth_headers(USER_A, ORG_S))
    assert response.status_code == 200, response.text
    assert response.json()["client_id"] == client_id


@pytest.mark.asyncio
async def test_the_assigned_account_manager_reads_the_report(world):
    response = await world.get(PATH.format("client-a"), headers=auth_headers(AM_ASSIGNED, ORG_S))
    assert response.status_code == 200, response.text
    assert response.json()["totals"]["total_leads"] == 3


@pytest.mark.asyncio
async def test_an_unassigned_account_manager_is_denied(world):
    response = await world.get(PATH.format("client-a"), headers=auth_headers(AM_OTHER, ORG_S))
    assert response.status_code == 404
    assert "Synthetic Alpha" not in response.text


@pytest.mark.asyncio
async def test_an_unknown_client_is_indistinguishable_from_a_foreign_one(world):
    response = await world.get(PATH.format("client-missing"), headers=auth_headers(USER_A, ORG_S))
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_a_client_without_a_customer_workspace_is_not_set_up_never_zero(world):
    response = await world.get(PATH.format("client-c"), headers=auth_headers(USER_A, ORG_S))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["report_state"] == "not_set_up"
    assert body["totals"]["total_leads"] is None and body["totals"]["calls"] is None
    assert body["highlights"] == ["Reporting is not set up yet for this account. Your account manager connects your ad and lead tracking accounts first."]


def test_highlights_never_turn_missing_numbers_into_zero():
    lines = build_highlights(period="last_7d", report_state="pending", totals={"total_leads": None, "forms": None, "calls": None, "appointments": None}, waiting_sources=["WhatConverts"], excluded_signals=[])
    assert lines == ["Lead numbers for the last 7 days are not available yet: WhatConverts is still connecting."]
    nothing = build_highlights(period="last_month", report_state="pending", totals={"total_leads": None}, waiting_sources=[], excluded_signals=[])
    assert nothing == ["Lead numbers for last month are not available yet: no lead tracking source is connected yet."]
    assert not any(" 0 " in line or line.startswith("0") for line in lines)


def test_partial_highlights_name_the_sources_still_connecting():
    totals = {"total_leads": 4, "forms": 4, "calls": None, "appointments": None, "appointment_label": "Booked visits"}
    lines = build_highlights(period="this_month", report_state="partial", totals=totals, waiting_sources=["Google Ads", "Meta Ads"], excluded_signals=["clicks"])
    assert lines == [
        "4 verified leads this month: 4 form fills.",
        "Most leads came in as form fills (4 of 4).",
        "Google Ads and Meta Ads are still connecting, so these numbers may grow once they report.",
        "Clicks, impressions and other engagement are not counted as leads.",
    ]


def test_a_tie_names_no_leading_channel():
    totals = {"total_leads": 2, "forms": 1, "calls": 1, "appointments": 0, "appointment_label": "Appointments"}
    lines = build_highlights(period="last_30d", report_state="verified", totals=totals, waiting_sources=[], excluded_signals=[])
    assert lines == ["2 verified leads in the last 30 days: 1 form fill, 1 call and 0 appointments."]
