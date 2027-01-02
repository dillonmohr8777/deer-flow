"""Workspace-scoped Reports & Leads tests: schema invariants, Plane 0 adapters, API isolation, and migration."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from org_isolation_fixtures import ORG_A, ORG_B, ORG_S, USER_A, USER_B, USER_C, auth_headers, org_world  # noqa: F401
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.gateway.auth_middleware import AuthMiddleware
from app.gateway.client_boundary import is_client_allowed_route
from app.gateway.routers import reports
from deerflow.persistence.audit_events import AuditEventRepository
from deerflow.persistence.reports import ReportsRepository
from deerflow.persistence.user.model import UserRow
from deerflow.reports.connectors import (
    DEFAULT_CONNECTOR_REGISTRY,
    ConnectorBindingContext,
    ConnectorRegistry,
    GoogleAdsReadConnector,
    GoogleSheetsReadConnector,
    GscBigQueryReadConnector,
    WhatConvertsReadConnector,
)
from deerflow.reports.live_fetchers import (
    make_google_sheets_fetcher,
    make_whatconverts_fetcher,
    validate_credential_ref_name,
)
from deerflow.reports.schema import (
    DEFAULT_APPOINTMENT_LABEL,
    LeadKpiSummary,
    aggregate_lead_kpis,
    require_strict_int,
    resolve_period_window,
    validate_google_doc_url,
    validate_lead_category,
)

async_test = pytest.mark.asyncio
async_fixture = pytest_asyncio.fixture


def test_zero_clicks_in_leads_invariant():
    assert validate_lead_category("form") == "form"
    assert validate_lead_category("CALL") == "call"
    assert validate_lead_category("appointment") == "appointment"

    for bad_signal in ("click", "clicks", "ad_click", "link_click", "impression", "impressions", "pageview", "session", "ctr"):
        with pytest.raises(ValueError, match="Non-lead engagement signal"):
            validate_lead_category(bad_signal)

    with pytest.raises(ValueError, match="Unsupported lead_type"):
        validate_lead_category("unknown_event")


def test_strict_integer_kpi_invariants_and_missing_feeds_never_zero():
    with pytest.raises(ValueError, match="integer"):
        require_strict_int(12.5, "total_leads")
    with pytest.raises(ValueError, match="integer"):
        require_strict_int(True, "total_leads")
    with pytest.raises(ValueError, match="non-negative"):
        require_strict_int(-1, "total_leads")

    # Mismatched component sum is rejected.
    with pytest.raises(ValueError, match="must equal"):
        LeadKpiSummary(
            total_leads=5,
            forms=1,
            calls=1,
            appointments=1,
            appointment_label=DEFAULT_APPOINTMENT_LABEL,
            data_state="verified",
            connected_lead_sources=("google_ads",),
            pending_lead_sources=(),
            unavailable_lead_sources=(),
        )

    # All connectors pending -> None totals, NEVER 0.
    pending_connectors = [
        {"connector_key": "google_ads", "status": "pending", "provides_leads": True},
        {"connector_key": "whatconverts", "status": "pending", "provides_leads": True},
        {"connector_key": "gsc_bigquery", "status": "connected", "provides_leads": False},
    ]
    pending_summary = aggregate_lead_kpis([], pending_connectors)
    assert pending_summary.data_state == "pending"
    assert pending_summary.total_leads is None
    assert pending_summary.forms is None
    assert pending_summary.calls is None
    assert pending_summary.appointments is None

    # All lead connectors unavailable -> unavailable state and None totals, NEVER 0.
    unavailable_connectors = [
        {"connector_key": "google_ads", "status": "unavailable", "provides_leads": True},
        {"connector_key": "whatconverts", "status": "unavailable", "provides_leads": True},
    ]
    unavailable_summary = aggregate_lead_kpis([], unavailable_connectors)
    assert unavailable_summary.data_state == "unavailable"
    assert unavailable_summary.total_leads is None

    # Connected connector WITHOUT a completed sync timestamp -> MUST stay pending / None (NEVER 0).
    unsynced_connected = [
        {"connector_key": "google_ads", "status": "connected", "provides_leads": True, "last_synced_at": None},
    ]
    unsynced_summary = aggregate_lead_kpis([], unsynced_connected)
    assert unsynced_summary.data_state == "pending"
    assert unsynced_summary.total_leads is None

    # Connected connector whose coverage window only covers last 7d -> MUST stay pending / None for full 30d period!
    period_start = datetime(2026, 11, 1, 0, 0, tzinfo=UTC)
    period_end = datetime(2026, 11, 30, 0, 0, tzinfo=UTC)
    partial_window_connected = [
        {
            "connector_key": "google_ads",
            "status": "connected",
            "provides_leads": True,
            "last_synced_at": datetime(2026, 11, 30, 0, 0, tzinfo=UTC).isoformat(),
            "sync_window_start": datetime(2026, 11, 23, 0, 0, tzinfo=UTC).isoformat(),
            "sync_window_end": datetime(2026, 11, 30, 0, 0, tzinfo=UTC).isoformat(),
        },
    ]
    partial_window_summary = aggregate_lead_kpis([], partial_window_connected, period_start=period_start, period_end=period_end)
    assert partial_window_summary.data_state == "pending"
    assert partial_window_summary.total_leads is None

    # Connected connector with last_synced_at but NO coverage window -> MUST stay pending / None!
    no_window_connected = [
        {
            "connector_key": "google_ads",
            "status": "connected",
            "provides_leads": True,
            "last_synced_at": datetime(2026, 11, 30, 0, 0, tzinfo=UTC).isoformat(),
        },
    ]
    no_window_summary = aggregate_lead_kpis([], no_window_connected, period_start=period_start, period_end=period_end)
    assert no_window_summary.data_state == "pending"
    assert no_window_summary.total_leads is None

    # Stored rows with NO verified connector coverage -> MUST still return None / pending (NEVER numeric partial totals)!
    stored_row = [{"lead_type": "form", "source_connector": "google_ads"}]
    unverified_with_rows = aggregate_lead_kpis(
        stored_row,
        [{"connector_key": "google_ads", "status": "unavailable", "provides_leads": True}],
        period_start=period_start,
        period_end=period_end,
    )
    assert unverified_with_rows.data_state == "unavailable"
    assert unverified_with_rows.total_leads is None

    # Explicitly connected lead connector WITH a completed sync covering the full requested period -> verified integer 0.
    connected_connectors = [
        {
            "connector_key": "google_ads",
            "status": "connected",
            "provides_leads": True,
            "last_synced_at": datetime(2026, 11, 30, 0, 0, tzinfo=UTC).isoformat(),
            "sync_window_start": datetime(2026, 11, 1, 0, 0, tzinfo=UTC).isoformat(),
            "sync_window_end": datetime(2026, 11, 30, 0, 0, tzinfo=UTC).isoformat(),
        },
    ]
    zero_verified = aggregate_lead_kpis([], connected_connectors, period_start=period_start, period_end=period_end)
    assert zero_verified.data_state == "verified"
    assert zero_verified.total_leads == 0
    assert zero_verified.forms == 0
    assert zero_verified.calls == 0
    assert zero_verified.appointments == 0

    # Rows belonging to an unverified/unavailable connector are excluded even when another connector is verified.
    mixed_connectors = [
        *connected_connectors,
        {"connector_key": "meta_ads", "status": "unavailable", "provides_leads": True},
    ]
    mixed_leads = [
        {"lead_type": "form", "source_connector": "google_ads"},
        {"lead_type": "call", "source_connector": "meta_ads"},
    ]
    mixed_summary = aggregate_lead_kpis(mixed_leads, mixed_connectors, period_start=period_start, period_end=period_end)
    assert mixed_summary.data_state == "partial"
    assert mixed_summary.total_leads == 1
    assert mixed_summary.forms == 1
    assert mixed_summary.calls == 0


def test_google_doc_url_validation_and_period_windows():
    ok = validate_google_doc_url("  https://docs.google.com/document/d/synthetic-id-123/edit  ")
    assert ok == "https://docs.google.com/document/d/synthetic-id-123/edit"
    assert validate_google_doc_url("https://drive.google.com/file/d/synthetic-file-1/view").startswith("https://drive.google.com/")

    for bad_url in (
        "",
        "http://docs.google.com/document/d/insecure",
        "javascript:alert(1)",
        "https://example.invalid/document/d/123",
        "https://user:pass" + "@docs.google.com/document/d/123",
        "https://docs.google.com/",
        "https://docs.google.com/document/d/has space",
    ):
        with pytest.raises(ValueError):
            validate_google_doc_url(bad_url)

    anchor = datetime(2026, 11, 24, 15, 0, tzinfo=UTC)
    s7, e7 = resolve_period_window("last_7d", now=anchor)
    assert e7 - s7 == timedelta(days=7)
    sm, em = resolve_period_window("this_month", now=anchor)
    assert sm == datetime(2026, 11, 1, 0, 0, tzinfo=UTC) and em == anchor
    slm, elm = resolve_period_window("last_month", now=anchor)
    assert slm == datetime(2026, 10, 1, 0, 0, tzinfo=UTC)
    assert elm.year == 2026 and elm.month == 10 and elm.day == 31


@async_test
async def test_plane0_connector_adapters_fail_closed_and_detect_staleness():
    now = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
    adapters = DEFAULT_CONNECTOR_REGISTRY.all()
    assert [a.key for a in adapters] == ["google_ads", "ga4", "gsc_bigquery", "meta_ads", "whatconverts", "google_sheets"]

    gads = GoogleAdsReadConnector()
    unbound_health = await gads.check_health("ws-1", None, now=now)
    assert unbound_health.status == "pending"
    unbound_read = await gads.fetch_leads("ws-1", None, now - timedelta(days=7), now, now=now)
    assert unbound_read.status == "pending"
    assert unbound_read.records is None

    # Configuring a binding without a completed sync stays fail-closed pending, and default
    # unimplemented adapters keep fetch_leads status pending with records=None.
    unsynced_binding = ConnectorBindingContext(
        workspace_id="ws-1",
        connector_key="google_ads",
        status="connected",
        external_account_ref="acct-001",
        credential_ref="GOOGLE_ADS_OAUTH_REF",
        last_synced_at=None,
    )
    unsynced_health = await gads.check_health("ws-1", unsynced_binding, now=now)
    assert unsynced_health.status == "pending"
    unimplemented_read = await gads.fetch_leads("ws-1", unsynced_binding, now - timedelta(days=7), now, now=now)
    assert unimplemented_read.status == "pending"
    assert unimplemented_read.records is None

    stale_binding = ConnectorBindingContext(
        workspace_id="ws-1",
        connector_key="google_ads",
        status="connected",
        external_account_ref="acct-001",
        credential_ref="GOOGLE_ADS_OAUTH_REF",
        last_synced_at=now - timedelta(hours=72),
    )
    stale_health = await gads.check_health("ws-1", stale_binding, now=now)
    assert stale_health.status == "stale"

    with pytest.raises(ValueError, match="workspace mismatch"):
        await gads.check_health("ws-other", stale_binding, now=now)

    # Visibility-only connector never produces lead records.
    gsc = GscBigQueryReadConnector()
    gsc_binding = ConnectorBindingContext(
        workspace_id="ws-1",
        connector_key="gsc_bigquery",
        status="connected",
        external_account_ref="dataset-001",
        credential_ref="GCP_BIGQUERY_PROJECT_REF",
        last_synced_at=now - timedelta(hours=1),
    )
    gsc_read = await gsc.fetch_leads("ws-1", gsc_binding, now - timedelta(days=7), now, now=now)
    assert gsc_read.status == "connected"
    assert gsc_read.records is None

    # Live fetcher that attempts to sneak clicks into leads is rejected.
    async def bad_fetcher(_ws, _binding, _start, _end):
        return [{"lead_name": "Synthetic Click", "lead_type": "click"}]

    guarded_adapter = GoogleAdsReadConnector(live_fetcher=bad_fetcher)
    fresh_binding = ConnectorBindingContext(
        workspace_id="ws-1",
        connector_key="google_ads",
        status="connected",
        external_account_ref="acct-001",
        credential_ref="GOOGLE_ADS_OAUTH_REF",
        last_synced_at=now - timedelta(hours=1),
    )
    with pytest.raises(ValueError, match="Non-lead engagement signal"):
        await guarded_adapter.fetch_leads("ws-1", fresh_binding, now - timedelta(days=7), now, now=now)


@async_fixture
async def reports_app(org_world, monkeypatch):  # noqa: F811
    from types import SimpleNamespace

    async def _db_user_from_cookie(request):
        uid = request.cookies["access_token"]
        async with org_world() as session:
            row = await session.get(UserRow, uid)
        role = row.system_role if row is not None else "user"
        email = row.email if row is not None else f"{uid}@example.com"
        return SimpleNamespace(id=uid, system_role=role, email=email)

    monkeypatch.setattr("app.gateway.deps.get_current_user_from_request", _db_user_from_cookie)
    app = FastAPI()
    app.add_middleware(AuthMiddleware)
    app.state.reports_repo = ReportsRepository(org_world)
    app.state.audit_repo = AuditEventRepository(org_world)
    app.include_router(reports.router)
    return app, org_world


def _http(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@async_test
async def test_reports_api_missing_feeds_pending_never_zero_and_workspace_isolation(reports_app):
    app, sf = reports_app
    repo: ReportsRepository = app.state.reports_repo
    now = datetime.now(UTC)

    # Seed ORG_A with connected lead sources + verified sync window coverage + custom appointment label + 3 leads.
    cov_meta = {
        "synced_window_start": (now - timedelta(days=31)).isoformat(),
        "synced_window_end": now.isoformat(),
        "coverage_complete": True,
    }
    await repo.set_appointment_label(ORG_A, "Booked consultations", updated_by=USER_A)
    await repo.upsert_connector_binding(
        ORG_A,
        connector_key="google_ads",
        status="connected",
        external_account_ref="ads-acct-synthetic-a",
        credential_ref="GOOGLE_ADS_OAUTH_REF",
        last_synced_at=now - timedelta(hours=2),
        metadata=cov_meta,
    )
    await repo.upsert_connector_binding(
        ORG_A,
        connector_key="whatconverts",
        status="connected",
        external_account_ref="wc-profile-synthetic-a",
        credential_ref="WHATCONVERTS_API_TOKEN_REF",
        last_synced_at=now - timedelta(hours=1),
        metadata=cov_meta,
    )
    await repo.record_lead(
        ORG_A,
        lead_name="Synthetic Contact Alpha",
        lead_type="form",
        channel="google_ads",
        source_connector="google_ads",
        campaign_name="Search Core",
        match_status="matched",
        match_confidence="high",
        occurred_at=now - timedelta(days=2),
    )
    await repo.record_lead(
        ORG_A,
        lead_name="Synthetic Contact Beta",
        lead_type="call",
        channel="google_ads",
        source_connector="whatconverts",
        campaign_name="Search Core",
        match_status="matched",
        match_confidence="high",
        occurred_at=now - timedelta(days=3),
    )
    await repo.record_lead(
        ORG_A,
        lead_name="Synthetic Contact Gamma",
        lead_type="appointment",
        channel="meta_ads",
        source_connector="whatconverts",
        campaign_name="Retargeting",
        match_status="pending_verification",
        match_confidence="medium",
        occurred_at=now - timedelta(days=15),
    )

    async with _http(app) as client:
        # Unauthenticated request fails closed (401).
        assert (await client.get("/api/reports/summary")).status_code == 401

        # ORG_B has zero bound connectors -> pending state with None counts (NEVER 0) and zero visibility into ORG_A.
        res_b = await client.get("/api/reports/summary?period=last_30d", headers=auth_headers(USER_B, ORG_B))
        assert res_b.status_code == 200, res_b.text
        body_b = res_b.json()
        assert body_b["workspace_id"] == ORG_B
        assert body_b["kpis"]["data_state"] == "pending"
        assert body_b["kpis"]["total_leads"] is None
        assert body_b["kpis"]["forms"] is None
        assert body_b["kpis"]["calls"] is None
        assert body_b["kpis"]["appointments"] is None
        assert body_b["kpis"]["appointment_label"] == DEFAULT_APPOINTMENT_LABEL
        assert body_b["connectors_summary"] == {"connected": 0, "stale": 0, "pending": 6, "unavailable": 0}

        leads_b = await client.get("/api/reports/leads?period=last_30d", headers=auth_headers(USER_B, ORG_B))
        assert leads_b.status_code == 200
        assert leads_b.json()["leads"] == []
        assert leads_b.json()["data_state"] == "pending"

        # ORG_A gets exact integer verified counts across periods and custom appointment_label.
        res_a_30 = await client.get("/api/reports/summary?period=last_30d", headers=auth_headers(USER_A, ORG_A))
        assert res_a_30.status_code == 200, res_a_30.text
        kpis_30 = res_a_30.json()["kpis"]
        assert kpis_30["total_leads"] == 3
        assert kpis_30["forms"] == 1
        assert kpis_30["calls"] == 1
        assert kpis_30["appointments"] == 1
        assert kpis_30["matched_leads"] == 2
        assert kpis_30["appointment_label"] == "Booked consultations"
        assert kpis_30["data_state"] == "partial"

        res_a_7 = await client.get("/api/reports/summary?period=last_7d", headers=auth_headers(USER_A, ORG_A))
        assert res_a_7.status_code == 200
        assert res_a_7.json()["kpis"]["total_leads"] == 2
        assert res_a_7.json()["kpis"]["appointments"] == 0

        # Leads endpoint filters cleanly and rejects non-lead click filter (422).
        calls_only = await client.get("/api/reports/leads?period=last_30d&lead_type=call", headers=auth_headers(USER_A, ORG_A))
        assert calls_only.status_code == 200
        assert [row["lead_name"] for row in calls_only.json()["leads"]] == ["Synthetic Contact Beta"]

        click_filter = await client.get("/api/reports/leads?period=last_30d&lead_type=click", headers=auth_headers(USER_A, ORG_A))
        assert click_filter.status_code == 422

        # Mismatched X-Reports-Workspace header returns 409.
        mismatch = await client.get(
            "/api/reports/connectors",
            headers={**auth_headers(USER_A, ORG_A), "X-Reports-Workspace": ORG_B},
        )
        assert mismatch.status_code == 409

        # Connectors endpoint returns all 6 connectors with accurate statuses.
        connectors_a = await client.get("/api/reports/connectors", headers=auth_headers(USER_A, ORG_A))
        assert connectors_a.status_code == 200
        by_key = {item["connector_key"]: item for item in connectors_a.json()["connectors"]}
        assert set(by_key.keys()) == {"google_ads", "ga4", "gsc_bigquery", "meta_ads", "whatconverts", "google_sheets"}
        assert by_key["google_ads"]["status"] == "connected"
        assert by_key["whatconverts"]["status"] == "connected"
        assert by_key["meta_ads"]["status"] == "pending"

        # External client role is denied at both the client boundary and router guard (403).
        assert is_client_allowed_route("GET", "/api/reports/summary") is False
        assert is_client_allowed_route("GET", "/api/reports/leads") is False
        assert is_client_allowed_route("POST", "/api/reports/review-docs") is False
        async with sf() as session, session.begin():
            user_b = await session.get(UserRow, USER_B)
            assert user_b is not None
            user_b.system_role = "client"
        denied = await client.get("/api/reports/summary", headers=auth_headers(USER_B, ORG_B))
        assert denied.status_code == 403


@async_test
async def test_review_doc_lifecycle_and_cross_workspace_isolation(reports_app):
    app, _sf = reports_app
    headers_a = auth_headers(USER_A, ORG_S)
    headers_c = auth_headers(USER_C, ORG_S)
    headers_b = auth_headers(USER_B, ORG_B)

    async with _http(app) as client:
        # Reject invalid URL and unexpected body fields.
        bad_url = await client.post(
            "/api/reports/review-docs",
            headers=headers_a,
            json={"title": "Invalid Host Report", "doc_url": "https://example.invalid/doc/1", "period_key": "last_30d"},
        )
        assert bad_url.status_code == 422

        extra_field = await client.post(
            "/api/reports/review-docs",
            headers=headers_a,
            json={
                "title": "Monthly Report",
                "doc_url": "https://docs.google.com/document/d/synthetic-doc-001/edit",
                "period_key": "last_30d",
                "workspace_id": ORG_B,
            },
        )
        assert extra_field.status_code == 422

        # Attach Google Doc -> starts in pending_review.
        created = await client.post(
            "/api/reports/review-docs",
            headers=headers_a,
            json={
                "title": "Monthly Performance Report",
                "doc_url": "https://docs.google.com/document/d/synthetic-doc-001/edit",
                "period_key": "last_30d",
            },
        )
        assert created.status_code == 201, created.text
        doc = created.json()
        assert doc["workspace_id"] == ORG_S
        assert doc["status"] == "pending_review"
        assert doc["comments"] == []
        doc_id = doc["id"]

        # Outsider workspace B cannot see or mutate ORG_S's review doc (404).
        list_b = await client.get("/api/reports/review-docs", headers=headers_b)
        assert list_b.status_code == 200
        assert list_b.json()["review_docs"] == []

        patch_b = await client.patch(
            f"/api/reports/review-docs/{doc_id}",
            headers=headers_b,
            json={"status": "approved"},
        )
        assert patch_b.status_code == 404

        # Empty no-op patch is rejected (422).
        empty_patch = await client.patch(f"/api/reports/review-docs/{doc_id}", headers=headers_c, json={})
        assert empty_patch.status_code == 422

        # Teammate in ORG_S requests edits with a timestamped comment.
        needs_edits = await client.patch(
            f"/api/reports/review-docs/{doc_id}",
            headers=headers_c,
            json={"status": "needs_edits", "comment": "Confirm appointment count matches call log."},
        )
        assert needs_edits.status_code == 200, needs_edits.text
        edited = needs_edits.json()
        assert edited["status"] == "needs_edits"
        assert edited["decided_by"] == USER_C
        assert edited["decided_at"] is not None
        assert len(edited["comments"]) == 1
        assert edited["comments"][0]["body"] == "Confirm appointment count matches call log."
        assert edited["comments"][0]["created_at"]

        # Owner in ORG_S approves with a follow-up comment.
        approved = await client.patch(
            f"/api/reports/review-docs/{doc_id}",
            headers=headers_a,
            json={"status": "approved", "comment": "Verified and ready to share."},
        )
        assert approved.status_code == 200
        final_doc = approved.json()
        assert final_doc["status"] == "approved"
        assert final_doc["decided_by"] == USER_A
        assert len(final_doc["comments"]) == 2


@async_test
async def test_sync_connector_ingestion_and_concurrent_review_comments(org_world):  # noqa: F811
    now = datetime(2026, 11, 24, 15, 0, tzinfo=UTC)

    # 1. Default registry (no live fetcher wired): configuring a binding alone keeps feed pending and totals None.
    default_repo = ReportsRepository(org_world)
    await default_repo.upsert_connector_binding(
        ORG_A,
        connector_key="google_ads",
        status="connected",
        external_account_ref="acct-unsynced",
        credential_ref="GOOGLE_ADS_OAUTH_REF",
        last_synced_at=None,
    )
    unwired_res = await default_repo.sync_connector(ORG_A, "google_ads", period="last_30d", now=now)
    assert unwired_res["synced"] is False
    assert unwired_res["status"] == "pending"
    assert unwired_res["ingested_count"] is None
    unwired_summary = await default_repo.get_summary(ORG_A, period="last_30d", now=now)
    assert unwired_summary["kpis"]["data_state"] == "pending"
    assert unwired_summary["kpis"]["total_leads"] is None

    # 2. Live fetcher bound: sync_connector ingests verified leads, quarantines undated rows
    # (surfacing incomplete coverage when any record is quarantined), updates mutable match-back
    # fields on re-sync, enforces rolling freshness tolerance, and purges old leads/coverage on rebind.
    sync_state = {"matched": False, "include_undated": True}

    async def live_gads_fetcher(_ws, _binding, _start, _end):
        rows = [
            {
                "lead_name": "Synced Form Lead",
                "lead_type": "form",
                "channel": "google_ads",
                "campaign_name": "Search Core",
                "external_lead_id": "gads-lead-001",
                "match_status": "matched" if sync_state["matched"] else "pending_verification",
                "match_confidence": "high" if sync_state["matched"] else "unverified",
                "occurred_at": now - timedelta(days=1),
            },
        ]
        if sync_state["include_undated"]:
            rows.append(
                {
                    "lead_name": "Undated Record Must Be Quarantined",
                    "lead_type": "call",
                    "channel": "google_ads",
                    "external_lead_id": "gads-undated-001",
                }
            )
        return rows

    async def empty_gads_fetcher(_ws, _binding, _start, _end):
        return []

    async def only_undated_fetcher(_ws, _binding, _start, _end):
        return [{"lead_name": "Only Undated", "lead_type": "call", "channel": "google_ads"}]

    custom_registry = ConnectorRegistry(
        adapters=(
            GoogleAdsReadConnector(live_fetcher=live_gads_fetcher),
            GscBigQueryReadConnector(),
        )
    )
    live_repo = ReportsRepository(org_world, connector_registry=custom_registry)
    first_sync = await live_repo.sync_connector(ORG_A, "google_ads", period="last_30d", now=now)
    assert first_sync["synced"] is True
    assert first_sync["ingested_count"] == 1
    assert first_sync["updated_count"] == 0
    assert first_sync["quarantined_count"] == 1
    assert first_sync["coverage_complete"] is False
    # Quarantined record leaves coverage incomplete -> no verified source -> summary stays pending / None!
    partial_summary = await live_repo.get_summary(ORG_A, period="last_30d", now=now)
    assert partial_summary["kpis"]["data_state"] == "pending"
    assert partial_summary["kpis"]["total_leads"] is None

    # Once undated records are resolved and match-back updates arrive, re-sync updates existing lead
    # and unlocks verified coverage.
    sync_state["include_undated"] = False
    sync_state["matched"] = True
    updated_sync = await live_repo.sync_connector(ORG_A, "google_ads", period="last_30d", now=now)
    assert updated_sync["ingested_count"] == 0
    assert updated_sync["updated_count"] == 1
    assert updated_sync["quarantined_count"] == 0
    assert updated_sync["coverage_complete"] is True
    synced_summary = await live_repo.get_summary(ORG_A, period="last_30d", now=now)
    assert synced_summary["kpis"]["data_state"] == "verified"
    assert synced_summary["kpis"]["total_leads"] == 1
    assert synced_summary["kpis"]["forms"] == 1
    assert synced_summary["kpis"]["matched_leads"] == 1

    # Records without provider external_lead_id use a deterministic dedup key (never duplicate on re-sync),
    # and a subsequent empty completed fetch reconciles/removes stale leads in that window!
    noid_rows = [
        {
            "lead_name": "No External ID Call",
            "lead_type": "call",
            "channel": "google_ads",
            "campaign_name": "Brand",
            "occurred_at": now - timedelta(days=2),
        }
    ]
    async def noid_fetcher(_w, _b, _s, _e):
        return list(noid_rows)

    noid_repo = ReportsRepository(
        org_world,
        connector_registry=ConnectorRegistry(
            adapters=(GoogleAdsReadConnector(live_fetcher=noid_fetcher), GscBigQueryReadConnector())
        ),
    )
    n1 = await noid_repo.sync_connector(ORG_A, "google_ads", period="last_30d", now=now)
    assert n1["ingested_count"] == 1 and n1["removed_count"] == 1  # replaces prior gads-lead-001 absent from feed
    n2 = await noid_repo.sync_connector(ORG_A, "google_ads", period="last_30d", now=now)
    assert n2["ingested_count"] == 0 and n2["removed_count"] == 0  # deterministic key prevents duplication
    noid_rows.clear()
    n3 = await noid_repo.sync_connector(ORG_A, "google_ads", period="last_30d", now=now)
    assert n3["removed_count"] == 1  # empty re-sync removes disappeared lead before marking verified zero
    zero_after_remove = await noid_repo.get_summary(ORG_A, period="last_30d", now=now)
    assert zero_after_remove["kpis"]["data_state"] == "verified"
    assert zero_after_remove["kpis"]["total_leads"] == 0

    # Rebinding google_ads to a different external account purges old account's leads & clears coverage!
    await live_repo.upsert_connector_binding(
        ORG_A,
        connector_key="google_ads",
        status="connected",
        external_account_ref="acct-brand-new",
        credential_ref="GOOGLE_ADS_OAUTH_REF",
        last_synced_at=None,
    )
    rebound_summary = await live_repo.get_summary(ORG_A, period="last_30d", now=now)
    assert rebound_summary["kpis"]["data_state"] == "pending"
    assert rebound_summary["kpis"]["total_leads"] is None

    # Syncing ONLY last_7d with zero leads gives verified 0 for last_7d even 10 minutes later
    # (rolling freshness tolerance), while last_30d MUST stay pending/None!
    empty_registry = ConnectorRegistry(
        adapters=(
            GoogleAdsReadConnector(live_fetcher=empty_gads_fetcher),
            GscBigQueryReadConnector(),
        )
    )
    empty_repo = ReportsRepository(org_world, connector_registry=empty_registry)
    await empty_repo.upsert_connector_binding(
        ORG_B,
        connector_key="google_ads",
        status="connected",
        external_account_ref="acct-7d-only",
        credential_ref="GOOGLE_ADS_OAUTH_REF",
        last_synced_at=None,
    )
    res_7d = await empty_repo.sync_connector(ORG_B, "google_ads", period="last_7d", now=now)
    assert res_7d["synced"] is True
    # Rolling freshness tolerance handles both slight clock skew (-10m) and rolling window advancement (+10m),
    # while a longer period (last_30d) still stays pending/None!
    sum_7d_skew = await empty_repo.get_summary(ORG_B, period="last_7d", now=now - timedelta(minutes=10))
    assert sum_7d_skew["kpis"]["data_state"] == "verified"
    assert sum_7d_skew["kpis"]["total_leads"] == 0
    sum_7d_later = await empty_repo.get_summary(ORG_B, period="last_7d", now=now + timedelta(minutes=10))
    assert sum_7d_later["kpis"]["data_state"] == "verified"
    assert sum_7d_later["kpis"]["total_leads"] == 0
    sum_30d = await empty_repo.get_summary(ORG_B, period="last_30d", now=now + timedelta(minutes=10))
    assert sum_30d["kpis"]["data_state"] == "pending"
    assert sum_30d["kpis"]["total_leads"] is None

    # Rebinding the connector MID-FETCH fences and abandons the stale fetch result without writing old leads!
    async def racing_rebind_fetcher(_ws, _binding, _start, _end):
        await default_repo.upsert_connector_binding(
            ORG_B,
            connector_key="google_ads",
            status="connected",
            external_account_ref="acct-rebound-mid-fetch",
            credential_ref="GOOGLE_ADS_OAUTH_REF",
            last_synced_at=None,
        )
        return [
            {
                "lead_name": "Stale Old Account Lead",
                "lead_type": "form",
                "channel": "google_ads",
                "external_lead_id": "stale-race-1",
                "occurred_at": now - timedelta(days=1),
            }
        ]

    race_repo = ReportsRepository(
        org_world,
        connector_registry=ConnectorRegistry(
            adapters=(GoogleAdsReadConnector(live_fetcher=racing_rebind_fetcher), GscBigQueryReadConnector())
        ),
    )
    race_res = await race_repo.sync_connector(ORG_B, "google_ads", period="last_7d", now=now)
    assert race_res["synced"] is False
    assert race_res["ingested_count"] is None
    race_leads, race_total = await race_repo.list_leads(ORG_B, period="last_30d", now=now)
    assert race_total == 0 and race_leads == []
    race_sum = await race_repo.get_summary(ORG_B, period="last_7d", now=now)
    assert race_sum["kpis"]["data_state"] == "pending"
    assert race_sum["kpis"]["total_leads"] is None

    # If every returned record is undated (quarantined), summary MUST NOT report verified zero!
    undated_repo = ReportsRepository(
        org_world,
        connector_registry=ConnectorRegistry(
            adapters=(GoogleAdsReadConnector(live_fetcher=only_undated_fetcher), GscBigQueryReadConnector())
        ),
    )
    undated_res = await undated_repo.sync_connector(ORG_B, "google_ads", period="last_7d", now=now)
    assert undated_res["quarantined_count"] == 1
    assert undated_res["coverage_complete"] is False
    undated_sum = await undated_repo.get_summary(ORG_B, period="last_7d", now=now)
    assert undated_sum["kpis"]["data_state"] == "pending"
    assert undated_sum["kpis"]["total_leads"] is None

    # 3. Concurrent review-doc comments are inserted as separate rows so neither reviewer's comment is lost.
    doc = await default_repo.create_review_doc(
        ORG_S,
        title="Concurrent QA Report",
        doc_url="https://docs.google.com/document/d/synthetic-concurrent-1/edit",
        period_key="last_30d",
        created_by=USER_A,
    )
    await asyncio.gather(
        default_repo.update_review_doc(
            ORG_S,
            doc["id"],
            actor_id=USER_A,
            actor_label="Reviewer A",
            comment="First concurrent comment",
        ),
        default_repo.update_review_doc(
            ORG_S,
            doc["id"],
            actor_id=USER_C,
            actor_label="Reviewer C",
            comment="Second concurrent comment",
        ),
    )
    refreshed = await default_repo.get_review_doc(ORG_S, doc["id"])
    assert refreshed is not None
    bodies = {c["body"] for c in refreshed["comments"]}
    assert bodies == {"First concurrent comment", "Second concurrent comment"}


@async_test
async def test_reports_repository_ensure_tables_is_idempotent(tmp_path):
    db = tmp_path / "reports_bootstrap.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db}")
    expected_tables = {
        "report_connector_bindings",
        "report_lead_records",
        "report_review_docs",
        "report_review_doc_comments",
        "report_workspace_settings",
    }
    try:
        async with engine.connect() as conn:
            before_tables = await conn.run_sync(lambda sync_conn: set(sa_inspect(sync_conn).get_table_names()))
        assert not (expected_tables & before_tables)

        repo = ReportsRepository(async_sessionmaker(engine, expire_on_commit=False))
        await repo.ensure_tables()
        await repo.ensure_tables()  # second call is a safe no-op
        async with engine.connect() as conn:
            after_tables = await conn.run_sync(lambda sync_conn: set(sa_inspect(sync_conn).get_table_names()))
        assert expected_tables.issubset(after_tables)
    finally:
        await engine.dispose()


def test_cross_connector_canonical_lead_deduplication_and_same_connector_preservation():
    period_start = datetime(2026, 11, 1, 0, 0, tzinfo=UTC)
    period_end = datetime(2026, 11, 30, 0, 0, tzinfo=UTC)
    connectors = [
        {
            "connector_key": "google_ads",
            "status": "connected",
            "provides_leads": True,
            "last_synced_at": period_end.isoformat(),
            "sync_window_start": period_start.isoformat(),
            "sync_window_end": period_end.isoformat(),
        },
        {
            "connector_key": "whatconverts",
            "status": "connected",
            "provides_leads": True,
            "last_synced_at": period_end.isoformat(),
            "sync_window_start": period_start.isoformat(),
            "sync_window_end": period_end.isoformat(),
        },
    ]
    leads = [
        # Same shared canonical_lead_id reported by both Google Ads and WhatConverts -> MUST collapse to 1.
        {
            "lead_name": "Jordan Example",
            "lead_type": "form",
            "source_connector": "google_ads",
            "external_lead_id": "gads-1",
            "canonical_lead_id": "lead-shared-001",
            "occurred_at": "2026-11-20T10:00:00Z",
            "match_status": "pending_verification",
        },
        {
            "lead_name": "Jordan Example",
            "lead_type": "form",
            "source_connector": "whatconverts",
            "external_lead_id": "wc-1",
            "canonical_lead_id": "LEAD-SHARED-001",
            "occurred_at": "2026-11-20T10:02:00Z",
            "match_status": "matched",
        },
        # Two distinct people sharing a name on the same day across two connectors WITHOUT a shared canonical_lead_id -> MUST retain BOTH (2).
        {
            "lead_name": "Alex Smith",
            "lead_type": "call",
            "source_connector": "google_ads",
            "external_lead_id": "gads-c1",
            "occurred_at": "2026-11-21T09:00:00Z",
        },
        {
            "lead_name": "Alex Smith",
            "lead_type": "call",
            "source_connector": "whatconverts",
            "external_lead_id": "wc-c2",
            "occurred_at": "2026-11-21T15:00:00Z",
        },
    ]
    summary = aggregate_lead_kpis(leads, connectors, period_start=period_start, period_end=period_end)
    assert summary.data_state == "verified"
    assert summary.forms == 1
    assert summary.calls == 2
    assert summary.total_leads == 3


@async_test
async def test_live_fetchers_quarantine_invalid_categories_and_bind_sync_api(org_world, monkeypatch):  # noqa: F811
    from types import SimpleNamespace

    # The sync API resolves "last_30d" from the real clock, so the rows must be relative to it too.
    now = datetime.now(UTC).replace(microsecond=0)

    # 1. Default registry ships real live Plane 0 fetchers for WhatConverts and Google Sheets.
    assert DEFAULT_CONNECTOR_REGISTRY.get("whatconverts").live_fetch_supported is True
    assert DEFAULT_CONNECTOR_REGISTRY.get("google_sheets").live_fetch_supported is True
    assert DEFAULT_CONNECTOR_REGISTRY.get("google_ads").live_fetch_supported is False
    assert DEFAULT_CONNECTOR_REGISTRY.get("gsc_bigquery").live_fetch_supported is False

    # Credential ref validator allows uppercase env-var names only and rejects raw values.
    assert validate_credential_ref_name("WHATCONVERTS_CREDS_SYNTH") == "WHATCONVERTS_CREDS_SYNTH"
    with pytest.raises(ValueError, match="uppercase environment variable"):
        validate_credential_ref_name("raw-value:not-env-name")

    # 2. WhatConverts Plane 0 live fetcher parses leads, skips spam/duplicates/clicks, and scrubs errors.
    def wc_handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path.endswith("/leads")
        assert request.headers["Authorization"].startswith("Basic ")
        return httpx.Response(
            200,
            json={
                "total_pages": 1,
                "leads": [
                    {
                        "lead_id": 101,
                        "lead_type": "Web Form",
                        "contact_name": "Alex Synthetic",
                        "lead_source": "google",
                        "lead_campaign": "Search Core",
                        "quotable": "yes",
                        "date_created": (now - timedelta(days=1)).isoformat(),
                    },
                    {
                        "lead_id": 102,
                        "lead_type": "Phone Call",
                        "contact_name": "Taylor Synthetic",
                        "lead_source": "gbp",
                        "quotable": "no",
                        "date_created": (now - timedelta(days=2)).isoformat(),
                    },
                    {
                        "lead_id": 103,
                        "lead_type": "Web Form",
                        "contact_name": "Spam Entry",
                        "spam": True,
                        "date_created": (now - timedelta(days=1)).isoformat(),
                    },
                ],
            },
        )

    wc_auth_map = json.dumps(
        {
            ORG_A: {
                "whatconverts": {"external_account_ref": "acct-99", "credential_ref": "WC_SYNTH_ENV"},
                "google_sheets": {"external_account_ref": "syntheticSheetId12345", "credential_ref": "SHEETS_SYNTH_ENV"},
            }
        }
    )
    monkeypatch.setenv("REPORTS_WORKSPACE_CONNECTORS", wc_auth_map)

    wc_fetcher = make_whatconverts_fetcher(
        env={"WC_SYNTH_ENV": "synthuser:synthpass", "REPORTS_WORKSPACE_CONNECTORS": wc_auth_map},
        transport=httpx.MockTransport(wc_handler),
    )
    wc_connector = WhatConvertsReadConnector(live_fetcher=wc_fetcher)

    # 3. Google Sheets Plane 0 live fetcher filters by window while passing invalid rows to quarantine.
    def sheets_handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert "/spreadsheets/syntheticSheetId12345/values/" in request.url.path
        return httpx.Response(
            200,
            json={
                "values": [
                    ["lead_name", "lead_type", "channel", "occurred_at", "match_status", "external_lead_id", "canonical_lead_id"],
                    # Same Alex Synthetic form lead as WhatConverts -> must dedupe in summary!
                    ["Alex Synthetic", "form", "google_ads", (now - timedelta(days=1)).isoformat(), "pending_verification", "sh-1", ""],
                    # Out-of-window historical row -> filtered by sheets fetcher.
                    ["Old Lead", "call", "organic", (now - timedelta(days=90)).isoformat(), "matched", "sh-old", ""],
                    # Invalid click row -> quarantined cleanly in sync_connector instead of crashing.
                    ["Bad Click Row", "click", "google_ads", (now - timedelta(days=1)).isoformat(), "unmatched", "sh-bad", ""],
                ]
            },
        )

    sheets_fetcher = make_google_sheets_fetcher(
        env={"SHEETS_SYNTH_ENV": "synth-bearer-placeholder", "REPORTS_WORKSPACE_CONNECTORS": wc_auth_map},
        transport=httpx.MockTransport(sheets_handler),
    )
    sheets_connector = GoogleSheetsReadConnector(live_fetcher=sheets_fetcher)

    registry = ConnectorRegistry(
        adapters=(
            GoogleAdsReadConnector(),
            GscBigQueryReadConnector(),
            wc_connector,
            sheets_connector,
        )
    )

    async def _db_user_from_cookie(request):
        uid = request.cookies["access_token"]
        async with org_world() as session:
            row = await session.get(UserRow, uid)
        role = row.system_role if row is not None else "user"
        email = row.email if row is not None else f"{uid}@example.com"
        return SimpleNamespace(id=uid, system_role=role, email=email)

    monkeypatch.setattr("app.gateway.deps.get_current_user_from_request", _db_user_from_cookie)
    app = FastAPI()
    app.add_middleware(AuthMiddleware)
    app.state.reports_repo = ReportsRepository(org_world, connector_registry=registry)
    app.state.audit_repo = AuditEventRepository(org_world)
    app.include_router(reports.router)

    async with _http(app) as client:
        headers_a = auth_headers(USER_A, ORG_A)

        # Non-admin staff receives 403 on /bind.
        non_admin_bind = await client.post(
            "/api/reports/connectors/whatconverts/bind",
            headers=headers_a,
            json={"external_account_ref": "acct-99", "credential_ref": "WC_SYNTH_ENV"},
        )
        assert non_admin_bind.status_code == 403

        # Promote USER_A to admin to test operator-authorized binding enforcement.
        async with org_world() as session, session.begin():
            user_a = await session.get(UserRow, USER_A)
            assert user_a is not None
            user_a.system_role = "admin"

        # Reject raw secret in credential_ref (422).
        bad_bind = await client.post(
            "/api/reports/connectors/whatconverts/bind",
            headers=headers_a,
            json={"external_account_ref": "acct-99", "credential_ref": "raw:inline-cred"},
        )
        assert bad_bind.status_code == 422

        # Reject unauthorized external_account_ref even for admin (403 fail closed).
        unauth_acct = await client.post(
            "/api/reports/connectors/whatconverts/bind",
            headers=headers_a,
            json={"external_account_ref": "other-client-acct", "credential_ref": "WC_SYNTH_ENV"},
        )
        assert unauth_acct.status_code == 403

        # Bind authorized WhatConverts account -> stays pending until sync completes.
        bound_wc = await client.post(
            "/api/reports/connectors/whatconverts/bind",
            headers=headers_a,
            json={"external_account_ref": "acct-99", "credential_ref": "WC_SYNTH_ENV"},
        )
        assert bound_wc.status_code == 200, bound_wc.text
        assert bound_wc.json()["status"] == "pending"
        assert bound_wc.json()["live_fetch_supported"] is True

        # Trigger live sync via API -> ingests 2 valid leads and transitions to connected.
        synced_wc = await client.post(
            "/api/reports/connectors/whatconverts/sync",
            headers=headers_a,
            json={"period": "last_30d"},
        )
        assert synced_wc.status_code == 200, synced_wc.text
        body_wc = synced_wc.json()
        assert body_wc["synced"] is True
        assert body_wc["status"] == "connected"
        assert body_wc["ingested_count"] == 2
        assert body_wc["quarantined_count"] == 0
        assert body_wc["coverage_complete"] is True

        # Bind & sync Google Sheets with one valid row and one invalid 'click' row:
        # sync MUST NOT crash; it quarantines the invalid category and marks coverage incomplete.
        bound_sh = await client.post(
            "/api/reports/connectors/google_sheets/bind",
            headers=headers_a,
            json={"external_account_ref": "syntheticSheetId12345", "credential_ref": "SHEETS_SYNTH_ENV"},
        )
        assert bound_sh.status_code == 200, bound_sh.text
        synced_sh = await client.post(
            "/api/reports/connectors/google_sheets/sync",
            headers=headers_a,
            json={"period": "last_30d"},
        )
        assert synced_sh.status_code == 200, synced_sh.text
        body_sh = synced_sh.json()
        assert body_sh["synced"] is True
        assert body_sh["ingested_count"] == 1
        assert body_sh["quarantined_count"] == 1
        assert body_sh["coverage_complete"] is False

        # Summary reflects verified WhatConverts counts cleanly (partial because Sheets has quarantined row;
        # raw WhatConverts leads stay pending_verification until explicit named-lead match-back).
        summary_res = await client.get("/api/reports/summary?period=last_30d", headers=headers_a)
        assert summary_res.status_code == 200, summary_res.text
        kpis = summary_res.json()["kpis"]
        assert kpis["total_leads"] == 2
        assert kpis["forms"] == 1
        assert kpis["calls"] == 1
        assert kpis["matched_leads"] == 0

        # External client role is denied (403) on /bind and /sync.
        async with org_world() as session, session.begin():
            user_b = await session.get(UserRow, USER_B)
            assert user_b is not None
            user_b.system_role = "client"
        assert (
            await client.post(
                "/api/reports/connectors/whatconverts/sync",
                headers=auth_headers(USER_B, ORG_B),
                json={"period": "last_30d"},
            )
        ).status_code == 403


@async_test
async def test_truncation_guards_and_failed_live_sync_degrades_and_recovers(org_world):  # noqa: F811
    now = datetime(2026, 11, 24, 15, 0, tzinfo=UTC)
    auth_map = json.dumps(
        {
            ORG_A: {
                "whatconverts": {"external_account_ref": "acct-1", "credential_ref": "WC_ENV"},
                "google_sheets": {"external_account_ref": "syntheticSheetId12345", "credential_ref": "SH_ENV"},
            },
            ORG_S: {
                "google_sheets": {"external_account_ref": "syntheticSheetId12345!Leads!A1:J3", "credential_ref": "SH_ENV"},
            },
        }
    )

    # 1a. WhatConverts exceeding MAX_WHATCONVERTS_PAGES refuses truncated sync (unavailable, records=None).
    wc_truncated = WhatConvertsReadConnector(
        live_fetcher=make_whatconverts_fetcher(
            env={"WC_ENV": "u:p", "REPORTS_WORKSPACE_CONNECTORS": auth_map},
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200,
                    json={
                        "total_pages": 99,
                        "leads": [
                            {
                                "lead_id": 1,
                                "lead_type": "Web Form",
                                "contact_name": "Truncated Lead",
                                "date_created": (now - timedelta(days=1)).isoformat(),
                            }
                        ],
                    },
                )
            ),
        )
    )
    wc_binding = ConnectorBindingContext(
        workspace_id=ORG_A,
        connector_key="whatconverts",
        status="pending",
        external_account_ref="acct-1",
        credential_ref="WC_ENV",
    )
    wc_res = await wc_truncated.fetch_leads(ORG_A, wc_binding, now - timedelta(days=30), now, now=now)
    assert wc_res.records is None
    assert wc_res.status == "unavailable"
    assert "safety cap" in wc_res.detail

    # 1b. WhatConverts returning empty leads on page 2 when total_pages=2 MUST fail closed (never empty-complete).
    def _wc_empty_page2(req: httpx.Request) -> httpx.Response:
        if req.url.params.get("page_number") == "1":
            return httpx.Response(
                200,
                json={
                    "page_number": 1,
                    "total_pages": 2,
                    "leads": [
                        {
                            "lead_id": 10,
                            "lead_type": "Web Form",
                            "contact_name": "Page One Lead",
                            "date_created": (now - timedelta(days=1)).isoformat(),
                        }
                    ],
                },
            )
        return httpx.Response(200, json={"page_number": 2, "total_pages": 2, "leads": []})

    wc_incomplete = WhatConvertsReadConnector(
        live_fetcher=make_whatconverts_fetcher(
            env={"WC_ENV": "u:p", "REPORTS_WORKSPACE_CONNECTORS": auth_map},
            transport=httpx.MockTransport(_wc_empty_page2),
        )
    )
    inc_res = await wc_incomplete.fetch_leads(ORG_A, wc_binding, now - timedelta(days=30), now, now=now)
    assert inc_res.records is None
    assert inc_res.status == "unavailable"
    assert "empty leads list" in inc_res.detail

    # 1c. Missing 'leads' key or non-object item in WhatConverts payload MUST fail closed;
    # unrecognized lead_type passes to quarantine so coverage is not marked complete.
    wc_malformed = WhatConvertsReadConnector(
        live_fetcher=make_whatconverts_fetcher(
            env={"WC_ENV": "u:p", "REPORTS_WORKSPACE_CONNECTORS": auth_map},
            transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={"total_pages": 1})),
        )
    )
    mal_res = await wc_malformed.fetch_leads(ORG_A, wc_binding, now - timedelta(days=30), now, now=now)
    assert mal_res.records is None
    assert mal_res.status == "unavailable"
    assert "missing 'leads'" in mal_res.detail

    wc_unknown_type = WhatConvertsReadConnector(
        live_fetcher=make_whatconverts_fetcher(
            env={"WC_ENV": "u:p", "REPORTS_WORKSPACE_CONNECTORS": auth_map},
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200,
                    json={
                        "total_pages": 1,
                        "leads": [
                            {
                                "lead_id": 77,
                                "lead_type": "Chat",
                                "contact_name": "Chat Visitor",
                                "date_created": (now - timedelta(days=1)).isoformat(),
                            }
                        ],
                    },
                )
            ),
        )
    )
    unk_res = await wc_unknown_type.fetch_leads(ORG_A, wc_binding, now - timedelta(days=30), now, now=now, quarantine_invalid=True)
    assert unk_res.records == ()
    assert unk_res.quarantined_count == 1

    # 1d. Unauthorized workspace attempting to sync ORG_A's account/credential fails closed without calling upstream.
    unauth_res = await wc_truncated.fetch_leads(
        ORG_B,
        ConnectorBindingContext(
            workspace_id=ORG_B,
            connector_key="whatconverts",
            status="pending",
            external_account_ref="acct-1",
            credential_ref="WC_ENV",
        ),
        now - timedelta(days=30),
        now,
        now=now,
    )
    assert unauth_res.records is None
    assert unauth_res.status == "unavailable"
    assert "not authorized" in unauth_res.detail

    # 2. Google Sheets default uses unbounded 'Leads!A:J', and a filled bounded range refuses truncated sync.
    seen_urls: list[str] = []

    def _sheets_handler(req: httpx.Request) -> httpx.Response:
        seen_urls.append(str(req.url))
        return httpx.Response(
            200,
            json={
                "values": [
                    ["lead_name", "lead_type", "occurred_at"],
                    ["Row 1", "form", (now - timedelta(days=1)).isoformat()],
                    ["Row 2", "call", (now - timedelta(days=1)).isoformat()],
                ]
            },
        )

    sh_conn = GoogleSheetsReadConnector(
        live_fetcher=make_google_sheets_fetcher(
            env={"SH_ENV": "synth-bearer", "REPORTS_WORKSPACE_CONNECTORS": auth_map},
            transport=httpx.MockTransport(_sheets_handler),
        )
    )
    unbounded_binding = ConnectorBindingContext(
        workspace_id=ORG_A,
        connector_key="google_sheets",
        status="pending",
        external_account_ref="syntheticSheetId12345",
        credential_ref="SH_ENV",
    )
    ok_sh = await sh_conn.fetch_leads(ORG_A, unbounded_binding, now - timedelta(days=30), now, now=now)
    assert ok_sh.records is not None and len(ok_sh.records) == 2
    assert "Leads!A:J" in seen_urls[-1]

    bounded_binding = ConnectorBindingContext(
        workspace_id=ORG_S,
        connector_key="google_sheets",
        status="pending",
        external_account_ref="syntheticSheetId12345!Leads!A1:J3",
        credential_ref="SH_ENV",
    )
    trunc_sh = await sh_conn.fetch_leads(ORG_S, bounded_binding, now - timedelta(days=30), now, now=now)
    assert trunc_sh.records is None
    assert trunc_sh.status == "unavailable"
    assert "truncated" in trunc_sh.detail

    # One-sided bounded range ('Leads!A:J100') is ALSO rejected upfront!
    one_sided_auth = json.dumps(
        {ORG_S: {"google_sheets": {"external_account_ref": "syntheticSheetId12345!Leads!A:J100", "credential_ref": "SH_ENV"}}}
    )
    one_sided_conn = GoogleSheetsReadConnector(
        live_fetcher=make_google_sheets_fetcher(
            env={"SH_ENV": "synth-bearer", "REPORTS_WORKSPACE_CONNECTORS": one_sided_auth},
            transport=httpx.MockTransport(_sheets_handler),
        )
    )
    one_sided_res = await one_sided_conn.fetch_leads(
        ORG_S,
        ConnectorBindingContext(
            workspace_id=ORG_S,
            connector_key="google_sheets",
            status="pending",
            external_account_ref="syntheticSheetId12345!Leads!A:J100",
            credential_ref="SH_ENV",
        ),
        now - timedelta(days=30),
        now,
        now=now,
    )
    assert one_sided_res.records is None and one_sided_res.status == "unavailable"
    assert "truncated" in one_sided_res.detail

    # 3. Persisted canonical_lead_id prevents collapsing two distinct leads with identical name/type/date across connectors!
    async def _canon_wc(_w, _b, _s, _e):
        return [
            {
                "lead_name": "Jordan Same",
                "lead_type": "form",
                "channel": "whatconverts",
                "external_lead_id": "wc-c1",
                "canonical_lead_id": "canon-person-1",
                "match_status": "matched",
                "occurred_at": now - timedelta(days=1),
            }
        ]

    async def _canon_sh(_w, _b, _s, _e):
        return [
            {
                "lead_name": "Jordan Same",
                "lead_type": "form",
                "channel": "google_sheets",
                "external_lead_id": "sh-c2",
                "canonical_lead_id": "canon-person-2",
                "match_status": "matched",
                "occurred_at": now - timedelta(days=1),
            }
        ]

    canon_repo = ReportsRepository(
        org_world,
        connector_registry=ConnectorRegistry(
            adapters=(
                WhatConvertsReadConnector(live_fetcher=_canon_wc),
                GoogleSheetsReadConnector(live_fetcher=_canon_sh),
            )
        ),
    )
    await canon_repo.upsert_connector_binding(ORG_S, connector_key="whatconverts", status="pending", external_account_ref="a1", credential_ref="WC_ENV")
    await canon_repo.upsert_connector_binding(ORG_S, connector_key="google_sheets", status="pending", external_account_ref="s1", credential_ref="SH_ENV")
    await canon_repo.sync_connector(ORG_S, "whatconverts", period="last_30d", now=now)
    await canon_repo.sync_connector(ORG_S, "google_sheets", period="last_30d", now=now)
    canon_sum = await canon_repo.get_summary(ORG_S, period="last_30d", now=now)
    assert canon_sum["kpis"]["total_leads"] == 2
    assert canon_sum["kpis"]["matched_leads"] == 2
    canon_leads, _ = await canon_repo.list_leads(ORG_S, period="last_30d", now=now)
    assert {r["canonical_lead_id"] for r in canon_leads} == {"canon-person-1", "canon-person-2"}

    # 4. Failed live sync on a connected binding persists unavailable state (no stale verified summary),
    # retains stored leads, and recovers cleanly on the next successful sync.
    flaky_state = {"fail": False}

    async def _flaky_fetcher(_ws, _binding, _start, _end):
        if flaky_state["fail"]:
            raise RuntimeError("Upstream 503 outage")
        return [
            {
                "lead_name": "Recovery Lead",
                "lead_type": "form",
                "channel": "whatconverts",
                "external_lead_id": "rec-1",
                "occurred_at": now - timedelta(days=1),
            }
        ]

    repo = ReportsRepository(
        org_world,
        connector_registry=ConnectorRegistry(
            adapters=(WhatConvertsReadConnector(live_fetcher=_flaky_fetcher), GscBigQueryReadConnector())
        ),
    )
    await repo.upsert_connector_binding(
        ORG_B,
        connector_key="whatconverts",
        status="pending",
        external_account_ref="acct-rec",
        credential_ref="WC_ENV",
    )
    s1 = await repo.sync_connector(ORG_B, "whatconverts", period="last_30d", now=now)
    assert s1["synced"] is True and s1["ingested_count"] == 1
    assert (await repo.get_summary(ORG_B, period="last_30d", now=now))["kpis"]["total_leads"] == 1

    # Outage hits -> binding persists unavailable and summary fails closed (None), while lead row stays retained.
    flaky_state["fail"] = True
    s2 = await repo.sync_connector(ORG_B, "whatconverts", period="last_30d", now=now + timedelta(minutes=5))
    assert s2["synced"] is False and s2["status"] == "unavailable"
    degraded_sum = await repo.get_summary(ORG_B, period="last_30d", now=now + timedelta(minutes=5))
    assert degraded_sum["kpis"]["data_state"] == "unavailable"
    assert degraded_sum["kpis"]["total_leads"] is None
    retained, retained_total = await repo.list_leads(ORG_B, period="last_30d", now=now + timedelta(minutes=5))
    assert retained_total == 1 and len(retained) == 1

    # Upstream recovers -> next sync restores connected status, fresh success detail (not old error!), and verified count!
    flaky_state["fail"] = False
    s3 = await repo.sync_connector(ORG_B, "whatconverts", period="last_30d", now=now + timedelta(minutes=10))
    assert s3["synced"] is True and s3["status"] == "connected" and s3["ingested_count"] == 0
    assert s3["detail"] == "Read-only feed synced."
    recovered_sum = await repo.get_summary(ORG_B, period="last_30d", now=now + timedelta(minutes=10))
    assert recovered_sum["kpis"]["data_state"] == "verified"
    assert recovered_sum["kpis"]["total_leads"] == 1

    # Repeating a bind for the SAME account and credential is idempotent: retains verified
    # coverage, last_synced_at, status, and reported totals without dropping back to Pending!
    rebind_same = await repo.upsert_connector_binding(
        ORG_B,
        connector_key="whatconverts",
        status="pending",
        external_account_ref="acct-rec",
        credential_ref="WC_ENV",
        last_synced_at=None,
        detail="Binding saved; run sync to verify live feed.",
        metadata={},
    )
    assert rebind_same.status != "pending"
    assert rebind_same.last_synced_at is not None
    same_rebind_sum = await repo.get_summary(ORG_B, period="last_30d", now=now + timedelta(minutes=10))
    assert same_rebind_sum["kpis"]["data_state"] == "verified"
    assert same_rebind_sum["kpis"]["total_leads"] == 1

    # 5. Google Sheets missing 'values' or invalid header row fails closed instead of returning verified zero!
    bad_header_conn = GoogleSheetsReadConnector(
        live_fetcher=make_google_sheets_fetcher(
            env={"SH_ENV": "synth-bearer", "REPORTS_WORKSPACE_CONNECTORS": auth_map},
            transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={"values": [["col_a", "col_b"]]})),
        )
    )
    bad_hdr_res = await bad_header_conn.fetch_leads(ORG_A, unbounded_binding, now - timedelta(days=30), now, now=now)
    assert bad_hdr_res.records is None and bad_hdr_res.status == "unavailable"
    assert "missing required lead columns" in bad_hdr_res.detail

    empty_tab_conn = GoogleSheetsReadConnector(
        live_fetcher=make_google_sheets_fetcher(
            env={"SH_ENV": "synth-bearer", "REPORTS_WORKSPACE_CONNECTORS": auth_map},
            transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={"range": "Leads!A:J"})),
        )
    )
    empty_tab_res = await empty_tab_conn.fetch_leads(ORG_A, unbounded_binding, now - timedelta(days=30), now, now=now)
    assert empty_tab_res.records is None and empty_tab_res.status == "unavailable"

    # 6. Out-of-order concurrent syncs: an older sync finishing AFTER a newer sync MUST be abandoned by sync_generation!
    call_num = {"n": 0}
    first_started = asyncio.Event()
    second_done = asyncio.Event()

    async def _out_of_order_fetcher(_ws, _binding, _start, _end):
        call_num["n"] += 1
        my_call = call_num["n"]
        if my_call == 1:
            first_started.set()
            await second_done.wait()
            return []  # stale older sync would have wiped newer lead if not fenced!
        return [
            {
                "lead_name": "Newer Sync Lead",
                "lead_type": "form",
                "channel": "whatconverts",
                "external_lead_id": "newer-1",
                "occurred_at": now - timedelta(days=1),
            }
        ]

    ooo_repo = ReportsRepository(
        org_world,
        connector_registry=ConnectorRegistry(adapters=(WhatConvertsReadConnector(live_fetcher=_out_of_order_fetcher),)),
    )
    t1 = asyncio.create_task(ooo_repo.sync_connector(ORG_B, "whatconverts", period="last_30d", now=now))
    await first_started.wait()
    r2 = await ooo_repo.sync_connector(ORG_B, "whatconverts", period="last_30d", now=now + timedelta(seconds=5))
    second_done.set()
    r1 = await t1
    assert r2["synced"] is True and r2["ingested_count"] == 1
    assert r1["synced"] is False
    ooo_sum = await ooo_repo.get_summary(ORG_B, period="last_30d", now=now + timedelta(seconds=10))
    assert ooo_sum["kpis"]["data_state"] == "verified"
    assert ooo_sum["kpis"]["total_leads"] == 1

    # 7. list_leads deduplicates shared canonical_lead_id to match KPI total_leads, and sync_connector
    # quarantines out-of-window occurred_at records instead of persisting them!
    await canon_repo.record_lead(
        ORG_S,
        lead_name="Shared Lead Dup",
        lead_type="call",
        channel="whatconverts",
        source_connector="whatconverts",
        external_lead_id="dup-wc",
        canonical_lead_id="shared-list-id",
        match_status="matched",
        occurred_at=now - timedelta(days=2),
    )
    await canon_repo.record_lead(
        ORG_S,
        lead_name="Shared Lead Dup",
        lead_type="call",
        channel="google_sheets",
        source_connector="google_sheets",
        external_lead_id="dup-sh",
        canonical_lead_id="shared-list-id",
        match_status="pending_verification",
        occurred_at=now - timedelta(days=2),
    )
    dedup_leads, dedup_total = await canon_repo.list_leads(ORG_S, period="last_30d", now=now)
    dedup_sum = await canon_repo.get_summary(ORG_S, period="last_30d", now=now)
    assert dedup_total == dedup_sum["kpis"]["total_leads"] == 3
    assert len(dedup_leads) == 3

    # Match-status filter applies AFTER canonical dedup: 'shared-list-id' is matched overall, so pending filter omits it!
    pending_filtered, pending_total = await canon_repo.list_leads(
        ORG_S, period="last_30d", match_status="pending_verification", now=now
    )
    assert pending_total == 0 and pending_filtered == []

    # Rolling window >15 min past synced coverage does NOT report a stale verified zero!
    stale_rolling = await canon_repo.get_summary(ORG_S, period="last_30d", now=now + timedelta(hours=2))
    assert stale_rolling["kpis"]["data_state"] == "pending"
    assert stale_rolling["kpis"]["total_leads"] is None

    async def _out_of_window_fetcher(_w, _b, _s, _e):
        return [
            {
                "lead_name": "Too Old Lead",
                "lead_type": "form",
                "channel": "whatconverts",
                "external_lead_id": "old-oob-1",
                "occurred_at": now - timedelta(days=90),
            }
        ]

    oob_repo = ReportsRepository(
        org_world,
        connector_registry=ConnectorRegistry(adapters=(WhatConvertsReadConnector(live_fetcher=_out_of_window_fetcher),)),
    )
    oob_res = await oob_repo.sync_connector(ORG_B, "whatconverts", period="last_7d", now=now)
    assert oob_res["ingested_count"] == 0
    assert oob_res["quarantined_count"] == 1
    assert oob_res["coverage_complete"] is False

    # Bare sheet tab names with digits (e.g. 'Sheet1') are allowed, while A1 cell/row-bounded ranges are rejected.
    from deerflow.reports.live_fetchers import _is_unbounded_sheet_range

    assert _is_unbounded_sheet_range("Sheet1") is True
    assert _is_unbounded_sheet_range("Leads2026") is True
    assert _is_unbounded_sheet_range("'Q1'") is True
    assert _is_unbounded_sheet_range("Leads!A:J") is True
    assert _is_unbounded_sheet_range("A1:J3") is False
    assert _is_unbounded_sheet_range("Leads!A1:J3") is False
    assert _is_unbounded_sheet_range("A1") is False
    assert _is_unbounded_sheet_range("Sheet1!A1") is False
