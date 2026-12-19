"""Unit, contract, security, and slash-skill tests for Playbook Studio."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.gateway.routers import tools as tools_router
from app.gateway.tools_hub.playbooks_engine import PlaybooksEngine
from app.gateway.tools_hub.store import ToolsError, ToolsHubStore, reset_tools_store_for_tests
from deerflow.skills.slash import parse_slash_skill_reference


@pytest.fixture()
def store(tmp_path: Path) -> ToolsHubStore:
    reset_tools_store_for_tests()
    return ToolsHubStore(db_path=tmp_path / "tools_playbooks.sqlite3", cipher_key="synthetic-test-key-playbooks-32bytes")


@pytest.fixture()
def engine(store: ToolsHubStore) -> PlaybooksEngine:
    return PlaybooksEngine(store=store)


def test_whale_brief_escapes_html_and_rejects_unsafe_urls(engine: PlaybooksEngine) -> None:
    brief = engine.create_whale_brief(
        "owner-sales",
        {
            "target_name": "Acme <script>alert(1)</script> County",
            "website_url": "acmecounty.gov",
            "track_id": "doj_wcag_2027",
            "contact_name": "Jordan Lee",
        },
    )
    assert brief["track_id"] == "doj_wcag_2027"
    assert brief["website_url"] == "https://acmecounty.gov"
    assert "<script>" not in brief["export_html"]
    assert "&lt;script&gt;" in brief["export_html"]
    assert any("UNVERIFIED / NOT FOUND" in gap for gap in brief["unverified_gaps"])

    with pytest.raises(ToolsError) as exc:
        engine.create_whale_brief("owner-sales", {"target_name": "Bad", "website_url": "javascript:alert(1)"})
    assert exc.value.code == "unsafe_url"

    with pytest.raises(ToolsError) as priv_exc:
        engine.create_whale_brief("owner-sales", {"target_name": "Local", "website_url": "http://127.0.0.1:8080"})
    assert priv_exc.value.code == "unsafe_url"


def test_grill_me_scores_deal_and_sop_modes_honestly(engine: PlaybooksEngine) -> None:
    ready = engine.evaluate_grill_me(
        "owner-sales",
        {
            "mode": "deal",
            "subject": "Northstar Plumbing",
            "answers": {
                "champion_authority": "verified_eb",
                "quantified_bleed": "hard_numbers",
                "pricing_alignment": "on_sheet",
                "incumbent_friction": "mapped",
                "liability_compliance": "cleared",
            },
        },
    )
    assert ready["score"] == 100
    assert ready["verdict"] == "READY"
    assert ready["missing_answers"] == []

    held = engine.evaluate_grill_me("owner-ops", {"mode": "sop", "subject": "Summit Dental Kickoff", "answers": {}})
    assert held["score"] == 0
    assert held["verdict"] == "HOLD"
    assert len(held["missing_answers"]) == 5


def test_fast_quote_enforces_price_floors_and_ama_gates(engine: PlaybooksEngine) -> None:
    on_sheet = engine.create_fast_quote(
        "owner-sales",
        {
            "prospect_name": "Summit HVAC",
            "tier_id": "growth_ai_ops",
            "monthly_usd": 1500,
            "setup_usd": 2500,
            "term_months": 6,
            "core_trigger": "20 missed after-hours calls/week",
        },
    )
    assert on_sheet["approval_status"] == "ON_SHEET_READY"
    assert on_sheet["total_contract_value_usd"] == 11500.0
    assert on_sheet["ama_liability_gate_required"] is True
    assert on_sheet["never_hold_client_money"] is True

    escalated = engine.create_fast_quote(
        "owner-sales",
        {
            "prospect_name": "Discount Co",
            "tier_id": "ama_wholesale_seat",
            "seats": 2,
            "monthly_usd": 250,
            "setup_usd": 500,
            "custom_scope": "Custom ERP middleware",
        },
    )
    assert escalated["approval_status"] == "NEEDS_LEADERSHIP_APPROVAL"
    assert len(escalated["escalation_reasons"]) == 4


def test_showrunner_preflight_and_teardown_scope_creep_detector(engine: PlaybooksEngine) -> None:
    green = engine.run_showrunner_preflight("owner-sandbox", {"session_name": "Tuesday Sandbox", "sandbox_isolation_locked": True})
    assert green["verdict"] == "GREEN_READY_TO_PRESENT"

    red = engine.run_showrunner_preflight("owner-sandbox", {"session_name": "Unsafe Demo", "sandbox_isolation_locked": False})
    assert red["verdict"] == "RED_FIX_BEFORE_SHOW"

    sow = engine.create_teardown_sow(
        "owner-sandbox",
        {
            "prospect_name": "Regional Clinic",
            "website_url": "clinic-demo.org",
            "workflow_summary": "Sync NetSuite ERP with HIPAA PHI records and hold client money in escrow",
            "sprint_fee_usd": 1500,
        },
    )
    assert sow["requires_engineering_signoff"] is True
    triggers = {flag["trigger"] for flag in sow["scope_flags"]}
    assert {"erp", "netsuite", "hipaa", "phi", "hold client money", "sprint_floor"}.issubset(triggers)


def test_account_pulse_missing_ne_zero_ship_gate_and_partner_pulse(engine: PlaybooksEngine) -> None:
    engine.upsert_ops_account(
        "owner-ops",
        {
            "name": "Alpha Heating",
            "owner": "Sam",
            "monthly_retainer_usd": 3500,
            "slack_response_hours": 52,
            "overdue_tasks": 3,
            "revision_loops": 3,
            "onboarding_complete": False,
            "kpi_report_sent": False,
            "renewal_days": 20,
            "required_cc": "ops@example.com",
        },
    )
    engine.upsert_ops_account(
        "owner-ops",
        {
            "name": "Beta Dental",
            "owner": "Taylor",
            "monthly_retainer_usd": 2000,
        },
    )
    engine.upsert_ops_account(
        "owner-ops",
        {
            "name": "Gamma Roofing",
            "owner": "Alex",
            "monthly_retainer_usd": 2500,
            "slack_response_hours": 4,
            "overdue_tasks": 0,
            "revision_loops": 0,
            "onboarding_complete": True,
            "kpi_report_sent": True,
            "renewal_days": 120,
        },
    )

    state = engine.get_state("owner-ops")
    pulse = state["account_pulse"]
    by_name = {a["name"]: a for a in pulse["accounts"]}
    assert by_name["Alpha Heating"]["status"] == "RED"
    assert by_name["Beta Dental"]["status"] == "DATA_MISSING"
    assert by_name["Gamma Roofing"]["status"] == "GREEN"
    assert pulse["revenue_at_risk_usd"] == 3500.0

    synthetic_token = "".join(["sk", "-", "1234567890", "abcdef1234"])
    blocked = engine.run_ship_gate(
        "owner-ops",
        {
            "target_client": "Alpha Heating",
            "deliverable_title": "Monthly Recap",
            "draft_text": f"Update \u2014 this illustrative concept mentions Beta Dental, key {synthetic_token}, and [TBD] price.",
            "cc_list": "someoneelse@example.com",
        },
    )
    assert blocked["verdict"] == "BLOCKED"
    rows = {r["id"]: r for r in blocked["rows"]}
    assert rows["client_firewall"]["status"] == "FAIL"
    assert rows["voice_hygiene"]["status"] == "FAIL"
    assert rows["secrets_pii"]["status"] == "FAIL"
    assert rows["placeholders_links"]["status"] == "FAIL"
    assert rows["outcome_roi"]["status"] == "WARN"
    assert rows["holds_cc"]["status"] == "FAIL"
    assert blocked["human_signoff_required"] == 6

    clean = engine.run_ship_gate(
        "owner-ops",
        {
            "target_client": "Alpha Heating",
            "deliverable_title": "Clean Recap",
            "draft_text": "Alpha Heating generated 42 qualified leads and 11 booked jobs this month at $38 CPA.",
            "cc_list": "ops@example.com",
        },
    )
    assert clean["verdict"] == "PASS"
    assert clean["human_signoff_required"] == 0

    partner = engine.generate_partner_pulse("owner-ops", {"week_label": "2026-12-19", "decisions_needed": "Approve Alpha save call"})
    assert len(partner["summary_lines"]) == 5
    assert "Alpha Heating" in partner["export_html"]
    assert "Beta Dental" in partner["missing_data_accounts"]


def test_strict_owner_scope_isolation_via_http_router(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reset_tools_store_for_tests()
    monkeypatch.setenv("TOOLS_HUB_DB_PATH", str(tmp_path / "router_playbooks.sqlite3"))
    monkeypatch.setenv("TOOLS_HUB_CIPHER_KEY", "synthetic-router-key-32bytes-0001")

    active_owner = {"scope": "user-a"}

    async def fake_scope(_request, *, require_browser_session: bool = False) -> str:
        return active_owner["scope"]

    monkeypatch.setattr(tools_router, "_resolve_owner_scope", fake_scope)

    app = FastAPI()
    app.include_router(tools_router.router)
    client = TestClient(app)

    res = client.post("/api/tools/playbooks/whale-brief", json={"target_name": "Owner A Prospect", "track_id": "bluwave_pe"})
    assert res.status_code == 200
    assert res.headers.get("cache-control") == "private, no-store"
    brief_id = res.json()["id"]

    # Owner B must see 0 of Owner A's briefs and get 404 trying to delete it
    active_owner["scope"] = "user-b"
    state_b = client.get("/api/tools/playbooks/state")
    assert state_b.status_code == 200
    assert state_b.json()["whale_briefs"] == []
    del_b = client.delete(f"/api/tools/playbooks/whale-brief/{brief_id}")
    assert del_b.status_code == 404

    # Overview includes playbooks metrics
    active_owner["scope"] = "user-a"
    overview = client.get("/api/tools/overview")
    assert overview.status_code == 200
    assert overview.json()["playbooks"]["whale_briefs_count"] == 1


def test_new_public_skills_exist_and_parse_as_slash_commands() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    for skill_name in ("whale-brief", "grill-me", "be-ambitious", "ship-gate"):
        skill_file = repo_root / "skills" / "public" / skill_name / "SKILL.md"
        assert skill_file.is_file(), f"Missing skill file: {skill_file}"
        text = skill_file.read_text(encoding="utf-8")
        assert "\u2014" not in text
        ref = parse_slash_skill_reference(f"/{skill_name} test target")
        assert ref is not None
        assert ref.name == skill_name
