"""Unit and cross-engine integration tests for GhlEngine, RfpEngine, and UpworkEngine."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.gateway.tools_hub.ghl_engine import GHL_API_BASE, GHL_API_VERSION, GhlEngine
from app.gateway.tools_hub.linkedin_engine import LinkedInEngine
from app.gateway.tools_hub.rfp_engine import BRAND_LOGO_HORIZONTAL_SVG, VALID_SECTION_KEYS, RfpEngine
from app.gateway.tools_hub.store import ToolsError, ToolsHubStore, compute_owner_scope
from app.gateway.tools_hub.upwork_engine import (
    BELOW_FLOOR_REJECTION_REASON,
    MIN_HOURLY_RATE_USD,
    UpworkEngine,
)

FORBIDDEN_BRAND = "".join(["immo", "hrtal"])
EM_DASH = "\u2014"


def _make_store(tmp_path: Path) -> ToolsHubStore:
    return ToolsHubStore(
        db_path=tmp_path / "tools_engines_test.sqlite3",
        cipher_key="unit-test-vault-cipher-key-2026",
    )


def _assert_clean_copy(text: str) -> None:
    assert FORBIDDEN_BRAND not in text.lower()
    assert EM_DASH not in text


# ---------------------------------------------------------------------------
# GoHighLevel (GHL) API v2 Engine Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ghl_full_api_v2_flow_and_secret_vault(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    owner_a = compute_owner_scope("user-a", "org-a", "user-a")
    owner_b = compute_owner_scope("user-b", "org-b", "user-b")
    secret_token = "pit-super-secret-ghl-token-987654321"
    recorded: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        recorded.append(
            {
                "method": request.method,
                "url": str(request.url),
                "headers": dict(request.headers),
                "body": json.loads(request.content.decode("utf-8")) if request.content else None,
            }
        )
        assert str(request.url).startswith(f"{GHL_API_BASE}/")
        assert request.headers.get("version") == GHL_API_VERSION
        assert request.headers.get("authorization") == f"Bearer {secret_token}"

        path = request.url.path
        if request.method == "GET" and path == "/locations/loc_abc123":
            return httpx.Response(
                200,
                json={"location": {"id": "loc_abc123", "name": "Momentum Philly HQ", "city": "Philadelphia", "state": "PA"}},
            )
        if request.method == "GET" and path == "/contacts/":
            return httpx.Response(
                200,
                json={
                    "contacts": [
                        {
                            "id": "cnt_1",
                            "locationId": "loc_abc123",
                            "firstName": "Sarah",
                            "lastName": "Vance",
                            "email": "sarah@acme.io",
                            "companyName": "Acme Roofing",
                            "website": "https://www.linkedin.com/in/sarah-vance",
                            "tags": ["vip", "roofing"],
                        },
                        {
                            "id": "cnt_2",
                            "locationId": "loc_abc123",
                            "firstName": "Tom",
                            "lastName": "Bell",
                            "email": "tom@other.io",
                            "companyName": "Other Co",
                            "tags": ["cold"],
                        },
                    ],
                    "meta": {"total": 2},
                },
            )
        if request.method == "POST" and path == "/contacts/upsert":
            return httpx.Response(
                200,
                json={
                    "new": True,
                    "contact": {
                        "id": "cnt_upserted_99",
                        "locationId": "loc_abc123",
                        "firstName": "Alex",
                        "lastName": "Rivera",
                        "email": "alex@growth.co",
                        "companyName": "Growth Co",
                        "tags": ["linkedin", "momobot"],
                    },
                },
            )
        if request.method == "GET" and path == "/opportunities/pipelines":
            return httpx.Response(
                200,
                json={
                    "pipelines": [
                        {
                            "id": "pipe_main",
                            "name": "AI Retainers",
                            "stages": [
                                {"id": "stg_lead", "name": "New Lead", "position": 0},
                                {"id": "stg_prop", "name": "Proposal Sent", "position": 1},
                            ],
                        }
                    ]
                },
            )
        if request.method == "POST" and path == "/opportunities/":
            return httpx.Response(
                201,
                json={
                    "opportunity": {
                        "id": "opp_42",
                        "name": "Growth Co Retainer",
                        "pipelineId": "pipe_main",
                        "pipelineStageId": "stg_prop",
                        "contactId": "cnt_upserted_99",
                        "monetaryValue": 15000.0,
                        "status": "open",
                    }
                },
            )
        if request.method == "GET" and path == "/workflows/":
            return httpx.Response(
                200,
                json={"workflows": [{"id": "wf_welcome_1", "name": "AI Follow-Up Sequence", "status": "published"}]},
            )
        if request.method == "POST" and path == "/contacts/cnt_upserted_99/workflow/wf_welcome_1":
            return httpx.Response(200, json={"succeded": True})
        if request.method == "GET" and path == "/conversations/search":
            return httpx.Response(
                200,
                json={
                    "conversations": [
                        {
                            "id": "conv_1",
                            "contactId": "cnt_1",
                            "contactName": "Sarah Vance",
                            "lastMessageBody": "Send over the proposal",
                            "unreadCount": 1,
                        }
                    ],
                    "total": 1,
                },
            )
        if request.method == "GET" and path == "/locations/loc_abc123/customFields":
            return httpx.Response(
                200,
                json={"customFields": [{"id": "cf_1", "name": "LinkedIn URL", "fieldKey": "contact.linkedin_url", "dataType": "TEXT"}]},
            )
        return httpx.Response(404, json={"message": f"Unexpected mock route: {request.method} {path}"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ghl = GhlEngine(store=store, http_client=client)

        status = ghl.update_config(
            owner_a,
            {
                "api_token": secret_token,
                "location_id": "loc_abc123",
                "default_pipeline_id": "pipe_main",
                "default_stage_id": "stg_prop",
            },
        )
        assert status["configured"] is True
        assert status["api_token_masked"] == "••••4321"
        assert secret_token not in json.dumps(status)

        # Verify Fernet encryption at rest (zero plaintext secret in SQLite file)
        raw_db_bytes = store.db_path.read_bytes()
        assert secret_token.encode("utf-8") not in raw_db_bytes

        # Owner B is completely isolated from Owner A's GHL credentials
        status_b = ghl.get_status(owner_b)
        assert status_b["configured"] is False
        assert status_b["api_token_masked"] is None
        with pytest.raises(ToolsError) as exc_b:
            await ghl.test_connection(owner_b)
        assert exc_b.value.status_code == 400

        test_res = await ghl.test_connection(owner_a)
        assert test_res["ok"] is True
        assert test_res["location_name"] == "Momentum Philly HQ"

        contacts_res = await ghl.list_contacts(owner_a, query="Sarah", limit=10)
        assert contacts_res["total"] == 2
        assert contacts_res["contacts"][0]["linkedin_url"] == "https://www.linkedin.com/in/sarah-vance"

        upsert_res = await ghl.upsert_contact(
            owner_a,
            {"first_name": "Alex", "last_name": "Rivera", "email": "alex@growth.co", "company_name": "Growth Co"},
        )
        assert upsert_res["contact_id"] == "cnt_upserted_99"

        pipes = await ghl.list_pipelines(owner_a)
        assert pipes["total"] == 1
        assert pipes["pipelines"][0]["stages"][1]["id"] == "stg_prop"

        opp = await ghl.create_opportunity(
            owner_a,
            {"contact_id": "cnt_upserted_99", "name": "Growth Co Retainer", "monetary_value": 15000},
        )
        assert opp["opportunity_id"] == "opp_42"

        workflows = await ghl.list_workflows(owner_a)
        assert workflows["workflows"][0]["id"] == "wf_welcome_1"

        # Dry run must NOT issue an outbound HTTP request
        calls_before_dry = len(recorded)
        dry_res = await ghl.trigger_workflow(owner_a, "cnt_upserted_99", "wf_welcome_1", dry_run=True)
        assert dry_res["dry_run"] is True
        assert dry_res["triggered"] is False
        assert len(recorded) == calls_before_dry

        # Live workflow trigger sends POST /contacts/{contactId}/workflow/{workflowId}
        live_res = await ghl.trigger_workflow(owner_a, "cnt_upserted_99", "wf_welcome_1", dry_run=False)
        assert live_res["triggered"] is True
        assert len(recorded) == calls_before_dry + 1

        convs = await ghl.list_conversations(owner_a, query="proposal", limit=5)
        assert convs["total"] == 1
        assert convs["conversations"][0]["contact_id"] == "cnt_1"

        fields = await ghl.list_custom_fields(owner_a)
        assert fields["custom_fields"][0]["field_key"] == "contact.linkedin_url"

        metrics = ghl.get_metrics(owner_a)
        assert metrics["connected"] is True
        assert metrics["contacts_synced"] == 1
        assert metrics["opportunities_created"] == 1
        assert metrics["workflows_triggered"] == 1

        # Disconnect deletes secret & config
        disc = ghl.disconnect(owner_a)
        assert disc["disconnected"] is True
        assert ghl.get_status(owner_a)["configured"] is False


@pytest.mark.asyncio
async def test_ghl_rejects_ssrf_path_injection_before_http(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    owner = compute_owner_scope("user-sec", "org-sec", "user-sec")
    http_calls = 0

    def fail_transport(request: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail_transport)) as client:
        ghl = GhlEngine(store=store, http_client=client)

        malicious_ids = [
            "../evil",
            "loc?a=1",
            "https://evil.com",
            "abc/def",
            "loc#fragment",
            "loc\nX-Injected: 1",
            "a" * 129,
        ]
        for bad_id in malicious_ids:
            with pytest.raises(ToolsError) as exc:
                ghl.update_config(owner, {"api_token": "pit-test-1234", "location_id": bad_id})
            assert exc.value.status_code == 400

        # Save a valid config, then attempt injection via workflow and opportunity IDs
        ghl.update_config(owner, {"api_token": "pit-test-1234", "location_id": "loc_valid_1"})

        for bad_id in malicious_ids:
            with pytest.raises(ToolsError) as exc:
                await ghl.trigger_workflow(owner, bad_id, "wf_valid", dry_run=False)
            assert exc.value.status_code == 400

            with pytest.raises(ToolsError) as exc2:
                await ghl.trigger_workflow(owner, "cnt_valid", bad_id, dry_run=False)
            assert exc2.value.status_code == 400

            with pytest.raises(ToolsError) as exc3:
                await ghl.create_opportunity(
                    owner,
                    {"pipeline_id": bad_id, "contact_id": "cnt_valid", "name": "Test"},
                )
            assert exc3.value.status_code == 400

        assert http_calls == 0


@pytest.mark.asyncio
async def test_ghl_error_redacts_secret_token(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    owner = compute_owner_scope("user-err", None, "user-err")
    secret_token = "pit-leaked-in-upstream-error-7777"

    def error_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": f"Invalid bearer token {secret_token}"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(error_handler)) as client:
        ghl = GhlEngine(store=store, http_client=client)
        ghl.update_config(owner, {"api_token": secret_token, "location_id": "loc_err_1"})

        with pytest.raises(ToolsError) as exc:
            await ghl.test_connection(owner)
        assert exc.value.status_code == 502
        assert secret_token not in exc.value.message
        assert "[REDACTED]" in exc.value.message
        assert secret_token not in str(ghl.get_status(owner)["last_error"])


@pytest.mark.asyncio
async def test_ghl_linkedin_bidirectional_sync(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    owner = compute_owner_scope("user-sync", "org-sync", "user-sync")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/contacts/":
            return httpx.Response(
                200,
                json={
                    "contacts": [
                        {
                            "id": "cnt_ghl_1",
                            "firstName": "Maya",
                            "lastName": "Lin",
                            "email": "maya@design.co",
                            "companyName": "Design Co",
                            "website": "https://www.linkedin.com/in/maya-lin",
                            "tags": ["outbound-ready", "agency"],
                        },
                        {
                            "id": "cnt_ghl_2",
                            "firstName": "Ignore",
                            "lastName": "Me",
                            "email": "ignore@other.co",
                            "tags": ["do-not-sync"],
                        },
                    ]
                },
            )
        if request.method == "POST" and request.url.path == "/contacts/upsert":
            return httpx.Response(200, json={"contact": {"id": "cnt_ghl_1", "email": "maya@design.co"}})
        if request.method == "POST" and request.url.path == "/opportunities/":
            return httpx.Response(201, json={"opportunity": {"id": "opp_li_1", "monetaryValue": 5000.0}})
        if request.method == "POST" and request.url.path == "/contacts/cnt_ghl_1/workflow/wf_li_reply":
            return httpx.Response(200, json={"succeded": True})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ghl = GhlEngine(store=store, http_client=client)
        linkedin = LinkedInEngine(store=store, http_client=client)

        ghl.update_config(owner, {"api_token": "pit-sync-token-1111", "location_id": "loc_sync_1"})
        campaign = linkedin.create_campaign(
            owner,
            {
                "name": "GHL Outbound Sync",
                "daily_cap": 15,
                "steps": [
                    {
                        "step_order": 1,
                        "action_type": "connection_request",
                        "delay_days": 0,
                        "template": "Hi {first_name|there}, saw {company} in our network.",
                    }
                ],
            },
        )

        pull_res = await ghl.pull_contacts_to_linkedin(
            owner,
            linkedin=linkedin,
            campaign_id=campaign["id"],
            tag="outbound-ready",
        )
        assert pull_res["pulled_contacts"] == 1
        assert pull_res["imported"] == 1

        prospects = linkedin.list_prospects(owner, campaign["id"])
        assert len(prospects) == 1
        prospect_id = prospects[0]["id"]

        push_res = await ghl.push_linkedin_prospect(
            owner,
            linkedin=linkedin,
            prospect_id=prospect_id,
            tags=["replied-hot"],
            pipeline_id="pipe_main",
            stage_id="stg_qualified",
            monetary_value=5000.0,
            workflow_id="wf_li_reply",
        )
        assert push_res["ok"] is True
        assert push_res["contact_id"] == "cnt_ghl_1"
        assert push_res["opportunity_id"] == "opp_li_1"
        assert push_res["workflow_triggered"] is True


# ---------------------------------------------------------------------------
# RFP & Proposal Builder Engine Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rfp_parse_score_draft_pricing_xss_export_and_ghl(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    owner_a = compute_owner_scope("rfp-user-a", "org-1", "rfp-user-a")
    owner_b = compute_owner_scope("rfp-user-b", "org-2", "rfp-user-b")
    rfp_engine = RfpEngine(store=store)

    strong_rfp_text = """
    # Request for Proposal: Multi-Location AI Agent and GoHighLevel CRM Automation
    Submission deadline: 2027-06-15
    Estimated budget: $35,000 implementation plus $4,500/mo ongoing monthly retainer for optimization.

    Mandatory Requirements:
    - Must integrate with GoHighLevel API v2 for contact sync and opportunity pipelines.
    - Must deploy an AI agent workflow with encrypted credential vault and audit logs.
    - Should include LinkedIn outbound sequencing and weekly executive reporting dashboard.

    Evaluation Criteria:
    - Technical Architecture (40%)
    - Delivery Timeline (25%)
    - Commercial Value (35%)

    Deliverables:
    - Production GoHighLevel API v2 sync engine and pipeline workflows
    - Custom AI agent assistant and operator runbook
    - Monthly ongoing optimization and KPI reporting
    """

    created = rfp_engine.create_rfp(
        owner_a,
        {
            "title": "Apex AI & GHL Transformation",
            "client_name": "Jordan Patel",
            "client_company": "Apex Services",
            "client_email": "jordan@apex.example",
            "raw_rfp_text": strong_rfp_text,
        },
    )
    assert created["go_no_go_score"] >= 72
    assert created["recommendation"] == "go"
    assert created["analysis"]["mandatory_requirements_count"] >= 2
    assert len(created["compliance_matrix"]) >= 3
    assert "2027-06-15" in created["analysis"]["deadlines"]
    assert created["analysis"]["breakdown"]["scope_alignment"] > 15
    assert created["analysis"]["breakdown"]["mrr_expansion_potential"] > 15

    # Low-budget, high-risk RFP must score no_go
    weak_rfp = rfp_engine.create_rfp(
        owner_a,
        {
            "title": "Tiny Urgent Brochure Site",
            "client_company": "Lowball LLC",
            "budget_hint": "$800",
            "raw_rfp_text": (
                "Need this tomorrow in 24 hours. Budget is $800 fixed fee regardless of scope. "
                "Unlimited revisions required with liquidated damages and performance bond."
            ),
        },
    )
    assert weak_rfp["go_no_go_score"] < 48
    assert weak_rfp["recommendation"] == "no_go"
    assert len(weak_rfp["analysis"]["risk_flags"]) >= 3

    # Update pricing server-side calculation
    updated = rfp_engine.update_rfp(
        owner_a,
        created["id"],
        {
            "pricing_items": [
                {"name": "Phase 1 Build", "billing_type": "one_time", "quantity": 1, "unit_price_usd": 12000},
                {"name": "Location Onboarding", "billing_type": "one_time", "quantity": 3, "unit_price_usd": 1000},
                {"name": "Monthly AI Retainer", "billing_type": "monthly_mrr", "quantity": 1, "unit_price_usd": 4500},
            ]
        },
    )
    assert updated["one_time_total_usd"] == 15000.0
    assert updated["monthly_mrr_usd"] == 4500.0
    assert updated["total_value_usd"] == 15000.0 + (4500.0 * 12)
    assert updated["pricing_summary"]["twelve_month_value_usd"] == 69000.0

    # Draft all 6 sections cleanly (zero forbidden brand / em dash)
    for section_key in VALID_SECTION_KEYS:
        res = rfp_engine.draft_section(owner_a, created["id"], section_key, instructions="Focus on fast Phase 1 ROI.")
        assert len(res["content"]) > 40
        _assert_clean_copy(res["content"])

    with pytest.raises(ToolsError) as bad_sec:
        rfp_engine.draft_section(owner_a, created["id"], "nonexistent_section")
    assert bad_sec.value.status_code == 400

    # XSS escape verification on HTML export
    xss_payload = '<script>alert("xss")</script><img src=x onerror=alert(1)>'
    rfp_engine.update_rfp(
        owner_a,
        created["id"],
        {
            "title": f"Proposal {xss_payload}",
            "client_name": xss_payload,
            "sections": {"executive_summary": f"Summary with {xss_payload}"},
        },
    )
    html_out, html_mime, html_name = rfp_engine.export_rfp(owner_a, created["id"], fmt="html")
    assert html_mime.startswith("text/html")
    assert html_name.endswith(".html")
    assert BRAND_LOGO_HORIZONTAL_SVG in html_out
    assert "@media print" in html_out
    assert "<script>" not in html_out
    assert "onerror=alert(1)>" not in html_out
    assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in html_out
    _assert_clean_copy(html_out)

    md_out, md_mime, md_name = rfp_engine.export_rfp(owner_a, created["id"], fmt="markdown")
    assert md_mime.startswith("text/markdown")
    assert md_name.endswith(".md")
    _assert_clean_copy(md_out)

    json_out, json_mime, json_name = rfp_engine.export_rfp(owner_a, created["id"], fmt="json")
    assert json_mime.startswith("application/json")
    assert json_name.endswith(".json")
    assert json.loads(json_out)["id"] == created["id"]

    # Owner isolation
    assert rfp_engine.list_rfps(owner_b) == []
    with pytest.raises(ToolsError) as iso_exc:
        rfp_engine.get_rfp(owner_b, created["id"])
    assert iso_exc.value.status_code == 404

    # Push RFP to GHL
    def ghl_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/contacts/upsert":
            return httpx.Response(200, json={"contact": {"id": "cnt_rfp_1"}})
        if request.url.path == "/opportunities/":
            body = json.loads(request.content.decode("utf-8"))
            assert body["monetaryValue"] == 69000.0
            return httpx.Response(201, json={"opportunity": {"id": "opp_rfp_1", "monetaryValue": 69000.0}})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(ghl_handler)) as client:
        ghl = GhlEngine(store=store, http_client=client)
        ghl.update_config(owner_a, {"api_token": "pit-rfp-ghl-2222", "location_id": "loc_rfp_1", "default_pipeline_id": "pipe_rfp"})
        push_res = await rfp_engine.push_rfp_to_ghl(owner_a, created["id"], ghl=ghl)
        assert push_res["ok"] is True
        assert push_res["contact_id"] == "cnt_rfp_1"
        assert push_res["opportunity_id"] == "opp_rfp_1"
        assert push_res["rfp"]["ghl_opportunity_id"] == "opp_rfp_1"

    metrics = rfp_engine.get_metrics(owner_a)
    assert metrics["total_rfps"] == 2
    assert metrics["go_count"] == 1
    assert metrics["no_go_count"] == 1
    assert metrics["pipeline_value_usd"] >= 69000.0


# ---------------------------------------------------------------------------
# Upwork MRR Gig Engine + Hard $50/hr Floor + Momentum AI AMA Profile Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_upwork_hard_50_floor_profile_gigs_proposals_and_promotions(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    owner_a = compute_owner_scope("upwork-user-a", "org-a", "upwork-user-a")
    owner_b = compute_owner_scope("upwork-user-b", "org-b", "upwork-user-b")

    upwork = UpworkEngine(store=store)
    rfp_engine = RfpEngine(store=store)

    assert MIN_HOURLY_RATE_USD == 50.0

    # 1. Default Momentum AI AMA Profile Kit
    profile = upwork.get_profile(owner_a)
    assert profile["agency_name"] == "Momentum AI"
    assert profile["min_hourly_rate_usd"] == 50.0
    assert profile["target_hourly_rate_usd"] == 125.0
    assert profile["brand_assets"]["logo_horizontal_svg"] == "/tools/brand/momentum-ai-logo-horizontal.svg"
    assert profile["brand_assets"]["logo_square_png"] == "/tools/brand/momentum-ai-logo-512.png"
    assert profile["brand_assets"]["mark_dark_png"] == "/tools/brand/ama-mark-dark.png"
    assert profile["brand_assets"]["wordmark_svg"] == "/tools/brand/ama-wordmark.svg"
    assert len(profile["specialized_profiles"]) == 4
    assert [t["monthly_usd"] for t in profile["retainer_tiers"]] == [2500.0, 5000.0, 8500.0]
    _assert_clean_copy(json.dumps(profile))

    # 2. Hard $50/hr floor on profile update (rejects < 50 with HTTP 422)
    for bad_rate in (49.99, 49, 25, 0, -10, float("nan"), float("inf")):
        with pytest.raises(ToolsError) as exc:
            upwork.update_profile(owner_a, {"min_hourly_rate_usd": bad_rate})
        assert exc.value.status_code == 422

    with pytest.raises(ToolsError) as exc_target:
        upwork.update_profile(owner_a, {"target_hourly_rate_usd": 45})
    assert exc_target.value.status_code == 422
    assert exc_target.value.code == "rate_below_floor"

    # Store encrypted Upwork API secret and verify zero plaintext leakage
    upwork_secret = "upwork-oauth-secret-xyz9988"
    updated_prof = upwork.update_profile(
        owner_a,
        {
            "min_hourly_rate_usd": 50.0,
            "target_hourly_rate_usd": 135.0,
            "api_key": "upwork-client-key-1234",
            "api_secret": upwork_secret,
        },
    )
    assert updated_prof["api_configured"] is True
    assert updated_prof["api_secret_masked"] == "••••9988"
    assert upwork_secret not in json.dumps(updated_prof)
    assert upwork_secret.encode("utf-8") not in store.db_path.read_bytes()

    # 3. Import gigs via structured list, raw pasted Upwork listing, AND CSV
    raw_upwork_post = """
    Senior AI Agent & GoHighLevel API v2 Automation Architect
    Hourly: $85.00 - $150.00
    More than 6 months, 30+ hrs/week
    Payment verified
    $120K+ spent
    12 Connects
    We need a long-term partner to build production AI agents, GoHighLevel CRM pipelines, and LinkedIn outbound sync on an ongoing monthly basis.
    Skills: GoHighLevel, Python, FastAPI, AI Agent, LinkedIn
    https://www.upwork.com/jobs/~01highmrr123
    ---
    Cheap Quick Zapier Fix
    Hourly: $25.00 - $45.00
    Less than 1 month
    """

    csv_batch = (
        "title,budget_type,hourly_min,hourly_max,fixed_budget,estimated_hours,duration,client_spend,payment_verified,connects,skills\n"
        "Low Fixed Logo Edit,fixed,,,300,,Less than 1 month,500,true,8,Design\n"
        "Underpaid Fixed CRM Migration,fixed,,,1200,40,1 to 3 months,5000,true,12,GoHighLevel\n"
        "Boundary Rate Exact 50hr AI Support,hourly,50,50,,,3 to 6 months,25000,true,8,AI Agent\n"
    )

    imp = upwork.import_gigs(
        owner_a,
        gigs=[
            {
                "title": "Below Floor $49/hr Hourly Gig",
                "contract_type": "hourly",
                "hourly_min_usd": 35,
                "hourly_max_usd": 49,
                "payment_verified": True,
                "client_spend_usd": 100000,
            },
            {
                "title": "Fixed Retainer-Ready CRM RevOps Build",
                "contract_type": "fixed",
                "fixed_budget_usd": 4500,
                "estimated_hours": 35,
                "duration": "3 to 6 months ongoing retainer",
                "payment_verified": True,
                "client_spend_usd": 40000,
                "skills": ["GoHighLevel", "RevOps", "Webhook"],
            },
        ],
        raw_text=raw_upwork_post,
        csv_text=csv_batch,
    )
    assert imp["imported"] == 7
    assert imp["qualified"] == 3
    assert imp["skipped_below_floor"] == 4

    all_gigs = upwork.list_gigs(owner_a)
    assert all_gigs["total"] == 7
    by_title = {g["title"]: g for g in all_gigs["gigs"]}

    # Verify EVERY below-floor gig is strictly skipped with mrr_score=0
    for low_title in (
        "Below Floor $49/hr Hourly Gig",
        "Cheap Quick Zapier Fix",
        "Low Fixed Logo Edit",
        "Underpaid Fixed CRM Migration",
    ):
        g = by_title[low_title]
        assert g["below_rate_floor"] is True
        assert g["recommendation"] == "skip_below_floor"
        assert g["stage"] == "skipped"
        assert g["mrr_score"] == 0
        assert g["rejection_reason"] == BELOW_FLOOR_REJECTION_REASON

        # Refuses proposal generation, promotion, GHL push, and stage advance with 422!
        with pytest.raises(ToolsError) as prop_err:
            upwork.generate_proposal(owner_a, g["id"])
        assert prop_err.value.status_code == 422
        assert prop_err.value.code == "rate_below_floor"

        with pytest.raises(ToolsError) as stage_err:
            upwork.update_gig(owner_a, g["id"], {"stage": "applied"})
        assert stage_err.value.status_code == 422

        with pytest.raises(ToolsError) as prom_err:
            upwork.promote_to_rfp(owner_a, g["id"], rfp_engine)
        assert prom_err.value.status_code == 422

    # Verify qualifying gigs (>= $50/hr)
    top_gig = by_title["Senior AI Agent & GoHighLevel API v2 Automation Architect"]
    assert top_gig["below_rate_floor"] is False
    assert top_gig["mrr_score"] >= 75
    assert top_gig["recommendation"] == "apply_now"
    assert top_gig["recommended_bid_hourly_usd"] >= 50.0
    assert top_gig["estimated_monthly_mrr_usd"] > 0

    exact_50_gig = by_title["Boundary Rate Exact 50hr AI Support"]
    assert exact_50_gig["below_rate_floor"] is False
    assert exact_50_gig["mrr_score"] > 0
    assert exact_50_gig["recommended_bid_hourly_usd"] >= 50.0

    # Reject updating proposed_rate_usd < 50 with HTTP 422
    with pytest.raises(ToolsError) as rate_err:
        upwork.update_gig(owner_a, top_gig["id"], {"proposed_rate_usd": 49.5})
    assert rate_err.value.status_code == 422
    assert rate_err.value.code == "rate_below_floor"

    # Generate Land-and-Expand MRR proposal on qualifying gig
    prop_res = upwork.generate_proposal(
        owner_a,
        top_gig["id"],
        retainer_hook=True,
        tone="direct",
        custom_angle="We can audit your existing GHL location in the first 48 hours.",
    )
    assert prop_res["recommended_bid_hourly_usd"] >= 50.0
    assert "Phase 1" in prop_res["proposal_text"]
    assert "Phase 2" in prop_res["proposal_text"]
    assert len(prop_res["screening_answers"]) >= 3
    assert len(prop_res["loom_outline"]) == 4
    _assert_clean_copy(json.dumps(prop_res))

    # Promote qualifying gig -> full RFP
    promo = upwork.promote_to_rfp(owner_a, top_gig["id"], rfp_engine)
    assert promo["rfp"]["source"] == "upwork"
    assert promo["rfp"]["source_upwork_gig_id"] == top_gig["id"]
    assert promo["gig"]["rfp_id"] == promo["rfp"]["id"]

    # Push qualifying gig -> GHL
    def ghl_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/contacts/upsert":
            return httpx.Response(200, json={"contact": {"id": "cnt_upw_1"}})
        if request.url.path == "/opportunities/":
            return httpx.Response(201, json={"opportunity": {"id": "opp_upw_1"}})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(ghl_handler)) as client:
        ghl = GhlEngine(store=store, http_client=client)
        ghl.update_config(owner_a, {"api_token": "pit-upw-ghl-3333", "location_id": "loc_upw_1", "default_pipeline_id": "pipe_upw"})
        ghl_push = await upwork.push_gig_to_ghl(owner_a, top_gig["id"], ghl=ghl)
        assert ghl_push["ok"] is True
        assert ghl_push["opportunity_id"] == "opp_upw_1"
        assert ghl_push["gig"]["ghl_opportunity_id"] == "opp_upw_1"

    # Verify qualified_only filter & owner isolation
    qual_only = upwork.list_gigs(owner_a, qualified_only=True)
    assert qual_only["total"] == 3
    assert all(not g["below_rate_floor"] for g in qual_only["gigs"])

    assert upwork.list_gigs(owner_b)["total"] == 0
    with pytest.raises(ToolsError) as iso_gig:
        upwork.get_gig(owner_b, top_gig["id"])
    assert iso_gig.value.status_code == 404


def test_upwork_adversarial_edge_cases(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    owner = compute_owner_scope("upwork-edge", "org-edge", "upwork-edge")
    upwork = UpworkEngine(store=store)

    # Boolean rate values must be rejected as invalid numbers (422)
    with pytest.raises(ToolsError) as bool_exc:
        upwork.update_profile(owner, {"min_hourly_rate_usd": True})
    assert bool_exc.value.status_code == 422

    # Pasted fixed-price range with 'Budget:' must be parsed as fixed (< $500 -> below floor), NOT $300-$450/hr
    res = upwork.import_gigs(
        owner,
        raw_text="Quick Landing Page Tweaks\nBudget: $300 - $450\nLess than 1 month",
    )
    assert res["imported"] == 1
    assert res["skipped_below_floor"] == 1
    gig = res["gigs"][0]
    assert gig["contract_type"] == "fixed"
    assert gig["below_rate_floor"] is True
    assert gig["stage"] == "skipped"
    assert gig["mrr_score"] == 0

    # String hours_per_week + custom screening_questions answered cleanly
    res2 = upwork.import_gigs(
        owner,
        gigs=[
            {
                "title": "Ongoing AI Automation Engineer",
                "contract_type": "hourly",
                "hourly_min_usd": 90,
                "hourly_max_usd": 140,
                "hours_per_week": "30+ hrs/week",
                "duration": "More than 6 months",
                "payment_verified": True,
                "client_spend_usd": 60000,
                "client_rating": 4.9,
                "screening_questions": [
                    "Have you built GoHighLevel API v2 integrations?",
                    "Can you support a monthly optimization retainer?",
                ],
            }
        ],
    )
    assert res2["qualified"] == 1
    qual_gig = res2["gigs"][0]
    prop = upwork.generate_proposal(owner, qual_gig["id"], tone="technical")
    assert len(prop["screening_answers"]) == 2
    assert prop["screening_answers"][0]["question"] == "Have you built GoHighLevel API v2 integrations?"
    _assert_clean_copy(json.dumps(prop))

    # Raising personal floor to $75/hr filters $60/hr gigs while preserving >= $50 hard floor
    upwork.update_profile(owner, {"min_hourly_rate_usd": 75.0})
    res3 = upwork.import_gigs(
        owner,
        gigs=[{"title": "Mid-Rate $60/hr Task", "contract_type": "hourly", "hourly_min_usd": 55, "hourly_max_usd": 60}],
    )
    assert res3["skipped_below_floor"] == 1
    assert res3["gigs"][0]["below_rate_floor"] is True
    assert "$75/hr" in res3["gigs"][0]["rejection_reason"]


@pytest.mark.asyncio
async def test_pool_b_redos_input_caps_negative_rates_refresh_clear_and_ghl_ints(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    owner = compute_owner_scope("pool-b-sec", "org-sec", "pool-b-sec")
    rfp_engine = RfpEngine(store=store)
    upwork = UpworkEngine(store=store)

    # 1. ReDoS regression: pathological whitespace/digit payloads complete in < 0.2s
    redos_rfp_payload = ("a" + " " * 20_000 + "%\n") + ("9" * 20_000 + " hours\n") + ("$" + " " * 10_000 + "9" * 10_000)
    t0 = time.monotonic()
    rfp = rfp_engine.create_rfp(owner, {"title": "ReDoS Safety RFP", "raw_rfp_text": redos_rfp_payload})
    rfp_elapsed = time.monotonic() - t0
    assert rfp["id"].startswith("rfp_")
    assert rfp_elapsed < 0.2, f"RFP analysis took {rfp_elapsed:.3f}s (expected < 0.2s)"

    t1 = time.monotonic()
    upw_redos = upwork.import_gigs(
        owner,
        raw_text="ReDoS Safety Gig\n" + ("a" + " " * 15_000 + "%\n") + ("9" * 15_000 + " hrs/week\n"),
    )
    upw_elapsed = time.monotonic() - t1
    assert upw_redos["imported"] == 1
    assert upw_elapsed < 0.2, f"Upwork raw_text parse took {upw_elapsed:.3f}s (expected < 0.2s)"

    # 2. Input size caps (> 100k raw_rfp_text / raw_text / csv_text, > 20k gig description) raise 422
    with pytest.raises(ToolsError) as rfp_cap:
        rfp_engine.create_rfp(owner, {"title": "Oversized RFP", "raw_rfp_text": "x" * 100_001})
    assert rfp_cap.value.status_code == 422
    assert rfp_cap.value.code == "input_too_large"

    with pytest.raises(ToolsError) as raw_cap:
        upwork.import_gigs(owner, raw_text="x" * 100_001)
    assert raw_cap.value.status_code == 422
    assert raw_cap.value.code == "input_too_large"

    with pytest.raises(ToolsError) as csv_cap:
        upwork.import_gigs(owner, csv_text="title\n" + "x" * 100_001)
    assert csv_cap.value.status_code == 422
    assert csv_cap.value.code == "input_too_large"

    with pytest.raises(ToolsError) as desc_cap:
        upwork.import_gigs(owner, gigs=[{"title": "Huge Desc", "description": "d" * 20_001}])
    assert desc_cap.value.status_code == 422
    assert desc_cap.value.code == "input_too_large"

    # 3. Negative rates / budgets / hours NEVER slip through as qualified
    neg_imp = upwork.import_gigs(
        owner,
        gigs=[
            {"title": "Negative Hourly Rate", "contract_type": "hourly", "hourly_rate_usd": -5},
            {"title": "Negative Min High Max", "contract_type": "hourly", "hourly_min_usd": -5, "hourly_max_usd": 120},
            {
                "title": "Negative Fixed Budget With Retainer",
                "contract_type": "fixed",
                "fixed_budget_usd": -500,
                "duration": "More than 6 months ongoing retainer",
            },
            {
                "title": "Negative Estimated Hours",
                "contract_type": "fixed",
                "fixed_budget_usd": 3000,
                "estimated_hours": -10,
            },
        ],
    )
    assert neg_imp["imported"] == 4
    assert neg_imp["qualified"] == 0
    assert neg_imp["skipped_below_floor"] == 4
    for neg_gig in neg_imp["gigs"]:
        assert neg_gig["below_rate_floor"] is True
        assert neg_gig["stage"] == "skipped"
        assert neg_gig["mrr_score"] == 0
        assert neg_gig["recommendation"] == "skip_below_floor"
        with pytest.raises(ToolsError) as prop_err:
            upwork.generate_proposal(owner, neg_gig["id"])
        assert prop_err.value.status_code == 422

    # 4. Passing refresh_token="" clears the stored refresh token cleanly
    upwork.update_profile(owner, {"refresh_token": "upw-refresh-secret-abc123"})
    assert store.get_secret(owner, "upwork", "refresh_token") == "upw-refresh-secret-abc123"
    upwork.update_profile(owner, {"refresh_token": ""})
    assert store.get_secret(owner, "upwork", "refresh_token") is None

    # 5. Malformed upstream GHL int fields (meta.total, stage.position, unreadCount) never HTTP 500
    def malformed_ghl_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/contacts/":
            return httpx.Response(200, json={"contacts": [{"id": "c1", "firstName": "Pat"}], "meta": {"total": "not-an-int"}})
        if request.url.path == "/opportunities/pipelines":
            return httpx.Response(
                200,
                json={"pipelines": [{"id": "p1", "name": "Sales", "stages": [{"id": "s1", "name": "New", "position": "bad-pos"}]}]},
            )
        if request.url.path == "/conversations/search":
            return httpx.Response(
                200,
                json={"conversations": [{"id": "cv1", "contactId": "c1", "unreadCount": "NaN"}], "total": "oops"},
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(malformed_ghl_handler)) as client:
        ghl = GhlEngine(store=store, http_client=client)
        ghl.update_config(owner, {"api_token": "pit-malformed-test-1234", "location_id": "loc_malformed_1"})
        contacts = await ghl.list_contacts(owner)
        assert contacts["total"] == 1
        pipelines = await ghl.list_pipelines(owner)
        assert pipelines["pipelines"][0]["stages"][0]["position"] == 0
        convs = await ghl.list_conversations(owner)
        assert convs["total"] == 1
        assert convs["conversations"][0]["unread_count"] == 0


