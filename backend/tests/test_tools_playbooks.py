"""Unit, contract, security, and slash-skill tests for Playbook Studio."""

from __future__ import annotations

import time
from enum import Enum
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.gateway.routers import tools as tools_router
from app.gateway.tools_hub.playbooks_engine import GRILL_QUESTIONS, PlaybooksEngine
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
            "target_name": 'Acme <script>alert(1)</script><img src=x onerror=alert(1)> County',
            "website_url": "acmecounty.example",
            "track_id": "doj_wcag_2027",
            "contact_name": "Jordan Lee",
        },
    )
    assert brief["track_id"] == "doj_wcag_2027"
    assert brief["website_url"] == "https://acmecounty.example"
    assert "<script>" not in brief["export_html"]
    assert "<img " not in brief["export_html"]
    assert "&lt;script&gt;" in brief["export_html"]
    assert "&lt;img " in brief["export_html"]
    assert "28 CFR 35.200" in brief["clock"]
    assert any("UNVERIFIED / NOT FOUND" in gap for gap in brief["unverified_gaps"])

    for bad_url in (
        "javascript:alert(1)",
        "http://127.0.0.1:8080",
        "http://2130706433",
        "http://0x7f000001",
        "http://[::ffff:127.0.0.1]",
    ):
        with pytest.raises(ToolsError) as exc:
            engine.create_whale_brief("owner-sales", {"target_name": "Bad", "website_url": bad_url})
        assert exc.value.code == "unsafe_url"


def test_grill_me_walks_every_option_in_both_modes(engine: PlaybooksEngine) -> None:
    # Regression test: every option across both deal and sop modes must evaluate cleanly with valid score
    for mode, questions in GRILL_QUESTIONS.items():
        for question in questions:
            for opt in question["options"]:
                assert "score" in opt
                res = engine.evaluate_grill_me(
                    "owner-grill",
                    {"mode": mode, "subject": f"{mode}-{question['id']}-{opt['id']}", "answers": {question["id"]: opt["id"]}},
                )
                assert 0 <= res["score"] <= 100

    ready = engine.evaluate_grill_me(
        "owner-sales",
        {
            "mode": "deal",
            "subject": "Northstar Plumbing Demo",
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

    held = engine.evaluate_grill_me("owner-ops", {"mode": "sop", "subject": "Demo Dental Kickoff", "answers": {}})
    assert held["score"] == 0
    assert held["verdict"] == "HOLD"
    assert len(held["missing_answers"]) == 5


def test_fast_quote_enforces_price_floors_bounds_and_ama_gates(engine: PlaybooksEngine) -> None:
    on_sheet = engine.create_fast_quote(
        "owner-sales",
        {
            "prospect_name": "Demo Service Co",
            "tier_id": "growth_ai_ops",
            "monthly_usd": 2000,
            "setup_usd": 3000,
            "term_months": 6,
            "core_trigger": "20 missed after-hours calls/week",
        },
    )
    assert on_sheet["approval_status"] == "ON_SHEET_READY"
    assert on_sheet["unit_monthly_usd"] == 2000.0
    assert on_sheet["total_monthly_usd"] == 2000.0
    assert on_sheet["total_contract_value_usd"] == 15000.0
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
    assert escalated["unit_monthly_usd"] == 250.0
    assert escalated["total_monthly_usd"] == 500.0
    assert len(escalated["escalation_reasons"]) == 4

    # Reject NaN, Infinity, overflow, boolean, negatives, exponent/underscore/hex strings with 422
    for bad_payload in (
        {"prospect_name": "Bad", "tier_id": "growth_ai_ops", "monthly_usd": float("inf")},
        {"prospect_name": "Bad", "tier_id": "growth_ai_ops", "monthly_usd": float("nan")},
        {"prospect_name": "Bad", "tier_id": "growth_ai_ops", "monthly_usd": 1e308, "seats": 500},
        {"prospect_name": "Bad", "tier_id": "growth_ai_ops", "monthly_usd": -100},
        {"prospect_name": "Bad", "tier_id": "growth_ai_ops", "monthly_usd": "1e3"},
        {"prospect_name": "Bad", "tier_id": "growth_ai_ops", "monthly_usd": "1_000"},
        {"prospect_name": "Bad", "tier_id": "growth_ai_ops", "monthly_usd": "0x10"},
        {"prospect_name": "Bad", "tier_id": "growth_ai_ops", "seats": float("inf")},
        {"prospect_name": "Bad", "tier_id": "growth_ai_ops", "seats": True},
    ):
        with pytest.raises(ToolsError) as exc:
            engine.create_fast_quote("owner-sales", bad_payload)
        assert exc.value.status_code == 422


def test_showrunner_preflight_uses_persisted_lock_and_teardown_flags_scope_creep(engine: PlaybooksEngine) -> None:
    green = engine.run_showrunner_preflight("owner-sandbox", {"session_name": "Tuesday Sandbox"})
    assert green["verdict"] == "GREEN_READY_TO_PRESENT"
    checks = {c["id"]: c for c in green["checks"]}
    assert checks["pii_scrub"]["status"] == "MANUAL_CHECK"

    # Non-bool lock rejected with 422
    with pytest.raises(ToolsError) as exc:
        engine.set_sandbox_isolation("owner-sandbox", "false")  # type: ignore[arg-type]
    assert exc.value.status_code == 422

    # Unlock via server state; preflight must ignore client-attested sandbox_isolation_locked=True
    engine.set_sandbox_isolation("owner-sandbox", False)
    red = engine.run_showrunner_preflight(
        "owner-sandbox",
        {"session_name": "Unsafe Demo", "sandbox_isolation_locked": True},
    )
    assert red["verdict"] == "RED_FIX_BEFORE_SHOW"
    assert red["sandbox_isolation_locked"] is False

    sow = engine.create_teardown_sow(
        "owner-sandbox",
        {
            "prospect_name": "Regional Clinic Demo",
            "website_url": "clinic-demo.example",
            "workflow_summary": "Sync NetSuite ERP with HIPAA PHI records and hold client money in escrow",
            "sprint_fee_usd": 1500,
        },
    )
    assert sow["requires_engineering_signoff"] is True
    triggers = {flag["trigger"] for flag in sow["scope_flags"]}
    assert {"erp", "netsuite", "hipaa", "phi", "hold client money", "sprint_floor"}.issubset(triggers)


def test_account_pulse_ship_gate_firewall_signoff_and_partner_pulse(
    engine: PlaybooksEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Negative telemetry must return 422
    with pytest.raises(ToolsError) as neg_exc:
        engine.upsert_ops_account("owner-ops", {"name": "Bad Telemetry", "slack_response_hours": -5})
    assert neg_exc.value.status_code == 422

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
            "name": "Acme Co.",
            "owner": "Taylor",
            "monthly_retainer_usd": 2000,
        },
    )
    # Prefix entry "Alpha" should NOT false-fail drafts for "Alpha Heating"
    engine.upsert_ops_account(
        "owner-ops",
        {
            "name": "Alpha",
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
    assert by_name["Acme Co."]["status"] == "DATA_MISSING"
    assert by_name["Alpha"]["status"] == "GREEN"
    assert pulse["revenue_at_risk_usd"] == 3500.0

    # Oversized other_client_names rejected with 422
    with pytest.raises(ToolsError) as cap_exc:
        engine.run_ship_gate(
            "owner-ops",
            {
                "target_client": "Alpha Heating",
                "draft_text": "Hello",
                "other_client_names": [f"Client {i}" for i in range(205)],
            },
        )
    assert cap_exc.value.status_code == 422

    # Env-configured banned brand + punctuated foreign client ("Acme Co.") + exact CC mismatch ("jimbob@example.com.evil")
    monkeypatch.setenv("TOOLS_SHIP_GATE_BANNED_BRANDS", "separate-brand-x")
    synthetic_token = "".join(["sk", "-", "1234567890", "abcdef1234"])
    blocked = engine.run_ship_gate(
        "owner-ops",
        {
            "target_client": "Alpha Heating",
            "deliverable_title": "Monthly Recap",
            "draft_text": (
                f"Update \u2014 this illustrative concept mentions Acme Co. renewed and separate-brand-x, "
                f"key {synthetic_token}, and [TBD] price."
            ),
            "cc_list": "fakeops@example.com.evil",
        },
    )
    assert blocked["verdict"] == "BLOCKED"
    rows = {r["id"]: r for r in blocked["rows"]}
    assert rows["client_firewall"]["status"] == "FAIL"
    assert "Acme Co." in rows["client_firewall"]["detail"]
    assert "separate-brand-x" in rows["client_firewall"]["detail"]
    assert rows["voice_hygiene"]["status"] == "FAIL"
    assert rows["secrets_pii"]["status"] == "FAIL"
    assert rows["placeholders_links"]["status"] == "FAIL"
    assert rows["outcome_roi"]["status"] == "WARN"
    assert rows["holds_cc"]["status"] == "FAIL"

    # Signing off a BLOCKED report must fail with 422
    with pytest.raises(ToolsError) as blk_exc:
        engine.record_ship_gate_signoff("owner-ops", blocked["id"], ["outcome_roi"])
    assert blk_exc.value.status_code == 422

    # ReDoS regression: adversarial 40k payload "a-" * 20000 must stay linear (<200ms)
    t0 = time.perf_counter()
    redos_res = engine.run_ship_gate(
        "owner-ops",
        {
            "target_client": "Alpha Heating",
            "deliverable_title": "Adversarial Timing Check",
            "draft_text": "a-" * 20000,
            "cc_list": "ops@example.com",
        },
    )
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.2, f"run_ship_gate took {elapsed:.3f}s on adversarial input"
    assert redos_res["rows"][3]["id"] == "placeholders_links"
    assert redos_res["rows"][3]["status"] == "PASS"

    # Checkmark ✓ must NOT be flagged as emoji
    check_clean = engine.run_ship_gate(
        "owner-ops",
        {
            "target_client": "Alpha Heating",
            "deliverable_title": "Checkmark Clean",
            "draft_text": "Alpha Heating generated 42 leads ✓ and 11 booked calls at $38 CPA.",
            "cc_list": "ops@example.com",
        },
    )
    assert check_clean["verdict"] == "PASS"

    # Oversized signoff payload rejected with 422
    with pytest.raises(ToolsError) as big_so_exc:
        engine.record_ship_gate_signoff("owner-ops", blocked["id"], [f"row_{i}" for i in range(60)])
    assert big_so_exc.value.status_code == 422

    # Clean draft for Alpha Heating must NOT false-fail on roster prefix "Alpha"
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

    # FIX_REQUIRED run supports persistent server-side sign-off
    warn_run = engine.run_ship_gate(
        "owner-ops",
        {
            "target_client": "Alpha Heating",
            "deliverable_title": "No Metrics Update",
            "draft_text": "Alpha Heating monthly check-in call is confirmed for Friday.",
            "cc_list": "ops@example.com",
        },
    )
    assert warn_run["verdict"] == "FIX_REQUIRED"
    signed = engine.record_ship_gate_signoff("owner-ops", warn_run["id"], ["outcome_roi"])
    assert signed["signed_off_rows"] == ["outcome_roi"]
    assert signed["signed_off_at"] is not None
    reloaded = engine.get_state("owner-ops")["ship_gate_runs"][0]
    assert reloaded["signed_off_at"] == signed["signed_off_at"]

    partner = engine.generate_partner_pulse("owner-ops", {"week_label": "2026-12-19", "decisions_needed": "Approve Alpha save call"})
    assert len(partner["summary_lines"]) == 5
    assert "Alpha Heating" in partner["export_html"]
    assert "Acme Co." in partner["missing_data_accounts"]


def test_strict_owner_scope_isolation_and_staff_boundary_via_http_router(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_tools_store_for_tests()
    monkeypatch.setenv("TOOLS_HUB_DB_PATH", str(tmp_path / "router_playbooks.sqlite3"))
    monkeypatch.setenv("TOOLS_HUB_CIPHER_KEY", "synthetic-router-key-32bytes-0001")

    active_owner = {"scope": "user-a", "role": "admin"}

    async def fake_scope(request, *, require_browser_session: bool = False) -> str:
        request.state.user = SimpleNamespace(system_role=active_owner["role"])
        return active_owner["scope"]

    monkeypatch.setattr(tools_router, "_resolve_owner_scope", fake_scope)

    app = FastAPI()
    app.include_router(tools_router.router)
    client = TestClient(app)

    res = client.post("/api/tools/playbooks/whale-brief", json={"target_name": "Owner A Prospect", "track_id": "pe_portfolio_rollup"})
    assert res.status_code == 200
    assert res.headers.get("cache-control") == "private, no-store"
    brief_id = res.json()["id"]

    # Sandbox-lock must reject string "false" with 422
    bad_lock = client.put("/api/tools/playbooks/showrunner/sandbox-lock", json={"locked": "false"})
    assert bad_lock.status_code == 422

    # Owner B (staff) must see 0 of Owner A's briefs and get 404 trying to delete it
    active_owner["scope"] = "user-b"
    state_b = client.get("/api/tools/playbooks/state")
    assert state_b.status_code == 200
    assert state_b.json()["whale_briefs"] == []
    del_b = client.delete(f"/api/tools/playbooks/whale-brief/{brief_id}")
    assert del_b.status_code == 404

    # Default-deny: client, empty, None, and unknown roles all get 403 staff_only and no playbooks in overview
    for non_staff_role in ("client", "", None, "guest"):
        active_owner["scope"] = f"non-staff-{non_staff_role}"
        active_owner["role"] = non_staff_role
        denied_state = client.get("/api/tools/playbooks/state")
        assert denied_state.status_code == 403
        assert denied_state.json()["detail"]["code"] == "staff_only"
        denied_overview = client.get("/api/tools/overview")
        assert denied_overview.status_code == 200
        assert "playbooks" not in denied_overview.json()

    # Staff roles (admin, exec, user, and Enum role via real get_auth_context) all succeed
    class _RoleEnum(str, Enum):  # noqa: UP042
        ADMIN = "admin"

    for staff_role in ("admin", "exec", "user", _RoleEnum.ADMIN):
        active_owner["scope"] = "user-a"
        active_owner["role"] = staff_role
        overview = client.get("/api/tools/overview")
        assert overview.status_code == 200
        pb = overview.json()["playbooks"]
        assert pb["status"] == "ok"
        assert pb["whale_briefs_count"] == 1
        assert pb["showrunner_pass_rate_pct"] is None

    # Exercise get_auth_context path directly (not only request.state.user)
    monkeypatch.setattr(
        tools_router,
        "get_auth_context",
        lambda _req: SimpleNamespace(user=SimpleNamespace(system_role=_RoleEnum.ADMIN)),
    )
    active_owner["role"] = "client"
    assert client.get("/api/tools/playbooks/state").status_code == 200
    monkeypatch.setattr(
        tools_router,
        "get_auth_context",
        lambda _req: SimpleNamespace(user=SimpleNamespace(system_role="client")),
    )
    assert client.get("/api/tools/playbooks/state").status_code == 403
    monkeypatch.setattr(tools_router, "get_auth_context", lambda _req: None)
    active_owner["role"] = "admin"

    # Overview fallback on engine error must fail closed (sandbox_isolation_locked=None, status=unavailable)
    def broken_engine():
        raise RuntimeError("simulated db failure")

    monkeypatch.setattr(tools_router, "get_playbooks_engine", broken_engine)
    fallback_overview = client.get("/api/tools/overview")
    assert fallback_overview.status_code == 200
    pb_fallback = fallback_overview.json()["playbooks"]
    assert pb_fallback["status"] == "unavailable"
    assert pb_fallback["sandbox_isolation_locked"] is None
    assert pb_fallback["showrunner_pass_rate_pct"] is None


def test_private_config_overlay_overrides_public_defaults(
    engine: PlaybooksEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = tmp_path / "playbooks-private.json"
    cfg.write_text(
        (
            '{"sprint_floor_usd": 4000, "quote_tiers": {"growth_ai_ops": '
            '{"label": "Custom Private Tier", "min_monthly_usd": 3333, '
            '"default_monthly_usd": 3333, "min_setup_usd": 1000, '
            '"default_setup_usd": 1000, "min_seats": 1, "deliverables": ["Custom"]}}}'
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("TOOLS_PLAYBOOKS_CONFIG_PATH", str(cfg))
    state = engine.get_state("owner-private")
    tier_map = {t["id"]: t for t in state["quote_tiers"]}
    assert tier_map["growth_ai_ops"]["label"] == "Custom Private Tier"
    assert tier_map["growth_ai_ops"]["min_monthly_usd"] == 3333
    sow = engine.create_teardown_sow(
        "owner-private",
        {"prospect_name": "Overlay Co", "workflow_summary": "Simple intake", "sprint_fee_usd": 3000},
    )
    assert sow["requires_engineering_signoff"] is True
    assert any(f["trigger"] == "sprint_floor" for f in sow["scope_flags"])

    # Malformed new overlay tier must be skipped safely without raising 500
    bad_cfg = tmp_path / "playbooks-bad.json"
    bad_cfg.write_text(
        '{"quote_tiers": {"broken_tier": {"label": "Missing Numeric Fields"}}}',
        encoding="utf-8",
    )
    monkeypatch.setenv("TOOLS_PLAYBOOKS_CONFIG_PATH", str(bad_cfg))
    safe_state = engine.get_state("owner-private")
    assert all(t["id"] != "broken_tier" for t in safe_state["quote_tiers"])
    with pytest.raises(ToolsError) as bad_tier_exc:
        engine.create_fast_quote("owner-private", {"prospect_name": "X", "tier_id": "broken_tier"})
    assert bad_tier_exc.value.status_code == 422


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
