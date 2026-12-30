"""Comprehensive unit & adversarial tests for Workspace Autonomy Policy, Kill Switch,
Pro/Max Tiers, Maya 1-Prompt Profile Connect, GBP Photos/Q&A/Hours, Full Social Buffer
(TikTok/YouTube/Reddit), Meta Ads Caps, AEO Audit, and 17hats Scope Intake.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.gateway import approval_adapters  # noqa: E402
from app.gateway.client_boundary import is_client_allowed_route  # noqa: E402
from app.gateway.gbp_publish_adapter import (  # noqa: E402
    GbpHoursUpdateAdapter,
    GbpPhotoPublishAdapter,
    GbpQaAnswerAdapter,
)
from app.gateway.marketing_publish_adapters import (  # noqa: E402
    GoogleAdsDraftAdapter,
    MetaAdsChangeAdapter,
)
from app.gateway.routers import autonomy as autonomy_router  # noqa: E402
from app.gateway.routers import publishing as publishing_router  # noqa: E402
from app.gateway.routers.voice_live import WorkspaceVoiceSessionState  # noqa: E402
from deerflow.approvals.autonomy import (  # noqa: E402
    can_auto_execute,
    check_ad_spend_guard,
    is_kill_switch_active,
    load_autonomy_policy,
    record_ad_spend,
    set_kill_switch,
    update_autonomy_policy,
)
from deerflow.approvals.workflow import InvalidPayloadError  # noqa: E402
from deerflow.config.momobot_max_config import MomobotMaxConfig, tier_capabilities  # noqa: E402
from deerflow.integrations.aeo_audit import (  # noqa: E402
    AI_ANSWER_ENGINES,
    _is_public_https_url,
    _is_public_ip,
    analyze_aeo_html,
)
from deerflow.integrations.buffer import build_post_request  # noqa: E402
from deerflow.integrations.gbp import (  # noqa: E402
    GBP_HOURS_UPDATE_ACTION_TYPE,
    GBP_PHOTO_ACTION_TYPE,
    GBP_QA_ANSWER_ACTION_TYPE,
    GbpClient,
    build_gbp_hours_update_request,
    build_gbp_photo_request,
    build_gbp_qa_answer_request,
)
from deerflow.persistence.engagements.intake import parse_client_intake  # noqa: E402


def _mock_transport(handler):
    captured: list[tuple[str, str, dict]] = []

    async def _dispatch(request: httpx.Request) -> httpx.Response:
        body: dict = {}
        if request.content:
            try:
                parsed = json.loads(request.content.decode("utf-8"))
                if isinstance(parsed, dict):
                    body = parsed
            except (UnicodeDecodeError, json.JSONDecodeError):
                body = {}
        captured.append((request.method, str(request.url), body))
        return handler(request, body)

    return httpx.MockTransport(_dispatch), captured


# --- 1. Tiers, Autonomy Policy, Spend Caps, and Kill Switch ---


def test_pro_and_max_tier_resolution_and_capabilities():
    cfg = MomobotMaxConfig(enabled=True, clients=["acme-max"], pro_clients=["pine-pro"])
    assert cfg.tier_for(("acme-max",)) == "max"
    assert cfg.tier_for(("pine-pro",)) == "pro"
    assert cfg.tier_for(("other",)) == "base"
    assert cfg.unlocked_for(("acme-max",)) is True
    assert cfg.unlocked_for(("pine-pro",)) is False

    assert "aeo" in tier_capabilities("pro")
    assert "google_ads" not in tier_capabilities("pro")
    assert "google_ads" in tier_capabilities("max")
    assert "autonomous_mode" in tier_capabilities("max")


def test_autonomy_policy_requires_explicit_full_approval_and_blocks_traversal(tmp_path):
    with pytest.raises(ValueError):
        load_autonomy_policy("valid-org", base_dir=tmp_path)
        update_autonomy_policy("../escape", actor_user_id="admin-1", tier="max", base_dir=tmp_path)

    default = load_autonomy_policy("org-alpha", base_dir=tmp_path)
    assert default.execution_mode == "approve_first"
    assert default.full_approval_granted is False
    assert default.kill_switch_active is False

    # Fail closed: cannot flip to full_approval_autopilot without full_approval_granted=True.
    with pytest.raises(ValueError, match="full_approval_granted"):
        update_autonomy_policy(
            "org-alpha",
            actor_user_id="admin-1",
            tier="max",
            execution_mode="full_approval_autopilot",
            full_approval_granted=False,
            base_dir=tmp_path,
        )

    granted = update_autonomy_policy(
        "org-alpha",
        actor_user_id="admin-1",
        tier="max",
        view_mode="client",
        execution_mode="full_approval_autopilot",
        full_approval_granted=True,
        daily_ad_spend_cap_usd=75.0,
        monthly_ad_spend_cap_usd=1500.0,
        max_budget_delta_pct=20.0,
        base_dir=tmp_path,
    )
    assert granted.tier == "max"
    assert granted.view_mode == "client"
    assert granted.full_approval_granted is True
    assert granted.full_approval_granted_by == "admin-1"

    ok, why = can_auto_execute(granted, "gbp_hours_update")
    assert ok is True
    assert why == "full_approval_autopilot_allowed"

    # Disabled channel blocks autopilot even when full approval is granted.
    updated = update_autonomy_policy(
        "org-alpha",
        actor_user_id="admin-1",
        enabled_channels={"google_ads": False},
        allowed_auto_action_types=["gbp_post", "ad_change"],
        base_dir=tmp_path,
    )
    ok_ads, why_ads = can_auto_execute(updated, "ad_change")
    assert ok_ads is False
    assert "channel_disabled_in_scope" in why_ads


@pytest.mark.asyncio
async def test_kill_switch_halts_execute_approved_fail_closed(monkeypatch, tmp_path):
    from deerflow.config import paths as paths_mod

    monkeypatch.setattr(paths_mod, "get_paths", lambda: type("P", (), {"base_dir": tmp_path})())
    set_kill_switch("org-kill", active=True, actor_user_id="owner-1", reason="Urgent stop")
    assert is_kill_switch_active("org-kill") is True

    outcome = await approval_adapters.execute_approved(
        {
            "id": "act-kill-1",
            "organization_id": "org-kill",
            "action_type": "other",
            "target": "anywhere",
            "payload": {},
        }
    )
    assert outcome.status == "failed"
    assert outcome.detail["state"] == "kill_switch_active"
    assert "kill switch" in (outcome.error or "").lower()


def test_ad_spend_guard_enforces_daily_monthly_and_delta_caps(tmp_path):
    update_autonomy_policy(
        "org-spend",
        actor_user_id="owner-1",
        tier="max",
        daily_ad_spend_cap_usd=100.0,
        monthly_ad_spend_cap_usd=150.0,
        max_budget_delta_pct=20.0,
        base_dir=tmp_path,
    )
    ok, _ = check_ad_spend_guard("org-spend", daily_budget_usd=60.0, previous_daily_budget_usd=55.0, base_dir=tmp_path)
    assert ok is True

    # Exceeds max_budget_delta_pct (50 -> 80 is +60% > 20%).
    ok_delta, msg_delta = check_ad_spend_guard("org-spend", daily_budget_usd=80.0, previous_daily_budget_usd=50.0, base_dir=tmp_path)
    assert ok_delta is False
    assert "max_budget_delta_pct" in msg_delta

    # Cumulative ledger pushes past daily cap.
    record_ad_spend("org-spend", 70.0, base_dir=tmp_path)
    ok_cum, msg_cum = check_ad_spend_guard("org-spend", daily_budget_usd=40.0, base_dir=tmp_path)
    assert ok_cum is False
    assert "daily cap" in msg_cum


# --- 2. Maya One-Prompt Profile Connect, Admin-Gated Autonomy, & Scope Intake ---


@pytest.mark.asyncio
async def test_maya_connect_all_profiles_and_admin_autonomy_gate(monkeypatch, tmp_path):
    from deerflow.config import paths as paths_mod

    monkeypatch.setattr(paths_mod, "get_paths", lambda: type("P", (), {"base_dir": tmp_path})())
    update_autonomy_policy(
        "org-maya",
        actor_user_id="owner-1",
        tier="max",
        enabled_channels={"google_ads": False},
    )

    # Non-admin member cannot mutate autonomy via Maya.
    member_state = WorkspaceVoiceSessionState(
        workspace_id="org-maya",
        workspace_name="Pine Street Bikes",
        actor_user_id="member-1",
        is_org_admin=False,
    )
    denied = await member_state.run_tool(
        "configure_workspace_autonomy",
        {"execution_mode": "full_approval_autopilot", "full_approval_granted": True},
    )
    assert denied["ok"] is False
    assert "owner or admin" in denied["error"].lower()

    # Active org owner/admin CAN configure autonomy and connect all profiles in 1 prompt.
    admin_state = WorkspaceVoiceSessionState(
        workspace_id="org-maya",
        workspace_name="Pine Street Bikes",
        actor_user_id="owner-1",
        is_org_admin=True,
    )
    res = await admin_state.run_tool("connect_all_profiles", {})
    assert res["ok"] is True
    assert res["oauth_bypassed"] is False
    assert res["total_in_scope"] >= 10
    # google_ads was turned off in workspace scope, so it is skipped rather than queued!
    queued_ids = {item["id"] for item in res["next_clicks"]}
    assert "googleads" not in queued_ids
    assert admin_state.profile_connect_plan is not None
    assert len(admin_state.pending_google_connects) >= 1

    # Admin enables full-approval autopilot via Maya.
    cfg_res = await admin_state.run_tool(
        "configure_workspace_autonomy",
        {
            "tier": "max",
            "view_mode": "client",
            "execution_mode": "full_approval_autopilot",
            "full_approval_granted": True,
            "daily_ad_spend_cap_usd": 80,
        },
    )
    assert cfg_res["ok"] is True
    snap = admin_state.snapshot()
    assert snap["autonomy_policy"]["execution_mode"] == "full_approval_autopilot"
    assert snap["autonomy_policy"]["view_mode"] == "client"
    assert snap["autonomy_policy"]["daily_ad_spend_cap_usd"] == 80.0

    # Maya scope intake honors negative client preferences ("I hate Google Ads").
    scope_res = await admin_state.run_tool(
        "ingest_client_scope",
        {
            "quote_text": "17hats Quote #99123: MomoBot Max $2,000/month — AEO, GBP, Meta Ads, LinkedIn.",
            "sales_notes": "Client said: I hate Google Ads, never run Google Ads. Focus on AEO and Meta Ads.",
            "signed": True,
        },
    )
    assert scope_res["ok"] is True
    assert scope_res["tier"] == "max"
    assert scope_res["enabled_channels"]["google_ads"] is False
    assert scope_res["enabled_channels"]["aeo"] is True
    assert scope_res["enabled_channels"]["meta_ads"] is True
    assert "google_ads" in scope_res["excluded_channels"]

    # Non-platform org admin cannot self-upgrade a pro workspace to max via Maya.
    pro_admin = WorkspaceVoiceSessionState(
        workspace_id="org-pro-only",
        workspace_name="Pro Bike Shop",
        actor_user_id="owner-2",
        is_org_admin=True,
        is_platform_admin=False,
    )
    denied_tier = await pro_admin.run_tool("configure_workspace_autonomy", {"tier": "max"})
    assert denied_tier["ok"] is False
    assert "platform admin" in denied_tier["error"].lower()

    # Unsigned or non-platform scope intake must NOT downgrade an existing Max workspace.
    update_autonomy_policy("org-max-keep", actor_user_id="platform-1", tier="max")
    max_non_plat = WorkspaceVoiceSessionState(
        workspace_id="org-max-keep",
        workspace_name="Max Bike Shop",
        actor_user_id="owner-3",
        is_org_admin=True,
        is_platform_admin=False,
    )
    await max_non_plat.run_tool(
        "ingest_client_scope",
        {"quote_text": "17hats Quote #4410: GBP weekly updates.", "signed": False},
    )
    assert load_autonomy_policy("org-max-keep").tier == "max"
    await max_non_plat.run_tool(
        "ingest_client_scope",
        {"quote_text": "17hats Quote #4410: GBP weekly updates.", "signed": True},
    )
    assert load_autonomy_policy("org-max-keep").tier == "max"
    # Even a platform admin running sparse scope notes must NOT accidentally downgrade a Max workspace.
    max_plat = WorkspaceVoiceSessionState(
        workspace_id="org-max-keep",
        workspace_name="Max Bike Shop",
        actor_user_id="platform-1",
        is_org_admin=True,
        is_platform_admin=True,
    )
    await max_plat.run_tool(
        "ingest_client_scope",
        {"quote_text": "$500 setup fee for onboarding.", "signed": True},
    )
    assert load_autonomy_policy("org-max-keep").tier == "max"

    # Mid-session admin revocation via check_admin_roles immediately blocks autonomy writes.
    revoked_state = WorkspaceVoiceSessionState(
        workspace_id="org-maya",
        workspace_name="Pine Street Bikes",
        actor_user_id="owner-1",
        is_org_admin=True,
        check_admin_roles=AsyncMock(return_value=(False, False)),
    )
    revoked_res = await revoked_state.run_tool("configure_workspace_autonomy", {"view_mode": "agency"})
    assert revoked_res["ok"] is False
    assert "owner or admin" in revoked_res["error"].lower()


# --- 3. GBP Photos, Q&A, and Holiday Special Hours ---


@pytest.mark.asyncio
async def test_gbp_photo_qa_and_holiday_hours_adapters():
    loc = "accounts/12345/locations/67890"
    q_name = f"{loc}/questions/q_abc123"

    # Payload validation checks
    photo_req = build_gbp_photo_request(loc, {"media_url": "https://cdn.example.com/shop.jpg", "category": "EXTERIOR"})
    assert photo_req.category == "EXTERIOR"

    qa_req = build_gbp_qa_answer_request(q_name, {"answer": "Yes, we offer same-day bike tune-ups!"})
    assert qa_req.location_name == loc

    hours_req = build_gbp_hours_update_request(
        loc,
        {
            "special_hours": [
                {"date": "2026-12-24", "open_time": "09:00", "close_time": "13:00"},
                {"date": "2026-12-25", "closed": True},
            ],
            "note": "Pine Street Bikes holiday hours",
        },
    )
    body, mask = hours_req.to_google_body()
    assert mask == "specialHours"
    assert len(body["specialHours"]["specialHourPeriods"]) == 2
    assert body["specialHours"]["specialHourPeriods"][1]["closed"] is True

    with pytest.raises(InvalidPayloadError):
        build_gbp_hours_update_request(loc, {"special_hours": [{"date": "2026-12-24", "open_time": "25:99", "close_time": "13:00"}]})
    # String "false" for closed must fail closed rather than coerce to True!
    with pytest.raises(InvalidPayloadError, match="boolean"):
        build_gbp_hours_update_request(loc, {"special_hours": [{"date": "2026-12-24", "closed": "false"}]})
    # Partial week regular_hours must be rejected so it can never wipe other days!
    with pytest.raises(InvalidPayloadError, match="all 7 days"):
        build_gbp_hours_update_request(loc, {"regular_hours": [{"day": "SATURDAY", "open_time": "10:00", "close_time": "16:00"}]})
    # Full 7-day regular_hours with closed Sunday + overnight Friday (18:00 -> 02:00 closes SATURDAY) succeeds.
    full_week = build_gbp_hours_update_request(
        loc,
        {
            "regular_hours": [
                {"day": "MONDAY", "open_time": "09:00", "close_time": "17:00"},
                {"day": "TUESDAY", "open_time": "09:00", "close_time": "17:00"},
                {"day": "WEDNESDAY", "open_time": "09:00", "close_time": "17:00"},
                {"day": "THURSDAY", "open_time": "09:00", "close_time": "17:00"},
                {"day": "FRIDAY", "open_time": "18:00", "close_time": "02:00"},
                {"day": "SATURDAY", "open_time": "10:00", "close_time": "16:00"},
                {"day": "SUNDAY", "closed": True},
            ]
        },
    )
    week_body, week_mask = full_week.to_google_body()
    assert week_mask == "regularHours"
    assert len(week_body["regularHours"]["periods"]) == 6
    fri_period = next(p for p in week_body["regularHours"]["periods"] if p["openDay"] == "FRIDAY")
    assert fri_period["closeDay"] == "SATURDAY"

    # Live mocked transport execution across all 3 new adapters (including specialHours merge!)
    def _handler(req: httpx.Request, _body: dict) -> httpx.Response:
        url = str(req.url)
        if "oauth2.googleapis.com" in url:
            return httpx.Response(200, json={"access_token": "tok_test_123", "expires_in": 3600})
        if url.endswith("/media"):
            return httpx.Response(200, json={"name": f"{loc}/media/m_1", "googleUrl": "https://lh3.googleusercontent.com/m_1"})
        if "answers:upsert" in url:
            return httpx.Response(200, json={"name": f"{q_name}/answers/owner", "text": "Yes!"})
        if req.method == "GET" and "readMask=specialHours" in url:
            return httpx.Response(
                200,
                json={
                    "name": "locations/67890",
                    "specialHours": {
                        "specialHourPeriods": [
                            {"startDate": {"year": 2027, "month": 1, "day": 1}, "endDate": {"year": 2027, "month": 1, "day": 1}, "closed": True}
                        ]
                    },
                },
            )
        if "updateMask=specialHours" in url:
            return httpx.Response(200, json={"name": "locations/67890", "specialHours": _body.get("specialHours", {})})
        return httpx.Response(404, json={"error": "not found"})

    transport, captured = _mock_transport(_handler)
    env = {
        "GBP_OAUTH_CLIENT_ID": "cid",
        "GBP_OAUTH_CLIENT_SECRET": "csec",
        "GBP_REFRESH_TOKEN": "rtok",
        "GBP_WORKSPACE_LOCATIONS": json.dumps({"ws-1": [loc]}),
    }

    async def _claim(action_id: str, action_type: str, _uid: str | None):
        return {"id": action_id, "action_type": action_type, "target": loc}

    photo_adapter = GbpPhotoPublishAdapter(
        client_factory=lambda: GbpClient(env=env, transport=transport),
        env_getter=lambda: env,
        claim_execution=_claim,
    )
    out_photo = await photo_adapter.execute(
        {
            "id": "a1",
            "organization_id": "ws-1",
            "action_type": GBP_PHOTO_ACTION_TYPE,
            "target": loc,
            "payload": {"media_url": "https://cdn.example.com/shop.jpg", "category": "EXTERIOR"},
        }
    )
    assert out_photo.status == "executed"
    assert out_photo.detail["media_name"].endswith("/media/m_1")

    qa_adapter = GbpQaAnswerAdapter(
        client_factory=lambda: GbpClient(env=env, transport=transport),
        env_getter=lambda: env,
        claim_execution=_claim,
    )
    out_qa = await qa_adapter.execute(
        {
            "id": "a2",
            "organization_id": "ws-1",
            "action_type": GBP_QA_ANSWER_ACTION_TYPE,
            "target": q_name,
            "payload": {"answer": "Yes, same-day tune-ups are available!"},
        }
    )
    assert out_qa.status == "executed"

    hours_adapter = GbpHoursUpdateAdapter(
        client_factory=lambda: GbpClient(env=env, transport=transport),
        env_getter=lambda: env,
        claim_execution=_claim,
    )
    out_hours = await hours_adapter.execute(
        {
            "id": "a3",
            "organization_id": "ws-1",
            "action_type": GBP_HOURS_UPDATE_ACTION_TYPE,
            "target": loc,
            "payload": {
                "special_hours": [
                    {"date": "2026-12-24", "open_time": "09:00", "close_time": "13:00"},
                    {"date": "2026-12-25", "closed": True},
                ]
            },
        }
    )
    assert out_hours.status == "executed"
    assert out_hours.detail["update_mask"] == "specialHours"
    # Verify specialHours merge preserved existing Jan 1 holiday alongside Dec 24 & Dec 25!
    patch_calls = [b for m, u, b in captured if m == "PATCH" and "updateMask=specialHours" in u]
    assert len(patch_calls) == 1
    assert len(patch_calls[0]["specialHours"]["specialHourPeriods"]) == 3

    # If reading existing specialHours fails (e.g. HTTP 503), refuse to overwrite holidays fail-closed!
    def _fail_get_handler(req: httpx.Request, _body: dict) -> httpx.Response:
        url = str(req.url)
        if "oauth2.googleapis.com" in url:
            return httpx.Response(200, json={"access_token": "tok_test_123", "expires_in": 3600})
        if req.method == "GET" and "readMask=specialHours" in url:
            return httpx.Response(503, json={"error": "unavailable"})
        return httpx.Response(200, json={"name": "locations/67890"})

    fail_transport, fail_captured = _mock_transport(_fail_get_handler)
    fail_hours_adapter = GbpHoursUpdateAdapter(
        client_factory=lambda: GbpClient(env=env, transport=fail_transport),
        env_getter=lambda: env,
        claim_execution=_claim,
    )
    out_fail_merge = await fail_hours_adapter.execute(
        {
            "id": "a4",
            "organization_id": "ws-1",
            "action_type": GBP_HOURS_UPDATE_ACTION_TYPE,
            "target": loc,
            "payload": {"special_hours": [{"date": "2026-12-25", "closed": True}]},
        }
    )
    assert out_fail_merge.status == "failed"
    assert not any(m == "PATCH" for m, _u, _b in fail_captured)


# --- 4. Full Social Buffer (TikTok, YouTube, Reddit) ---


@pytest.mark.parametrize("service", ["tiktok", "youtube", "reddit"])
def test_buffer_supports_max_flyer_social_networks(service):
    req = build_post_request(
        "ch_social_1",
        {"service": service, "text": f"Approved weekly {service} post for Pine Street Bikes"},
    )
    assert req.service == service


# --- 5. Budget-Capped Google Ads & Meta Ads Adapters ---


@pytest.mark.asyncio
async def test_google_and_meta_ads_enforce_workspace_spend_caps(monkeypatch, tmp_path):
    from deerflow.config import paths as paths_mod

    monkeypatch.setattr(paths_mod, "get_paths", lambda: type("P", (), {"base_dir": tmp_path})())
    update_autonomy_policy(
        "ws-ads",
        actor_user_id="owner-1",
        tier="max",
        daily_ad_spend_cap_usd=60.0,
        max_budget_delta_pct=20.0,
    )

    g_adapter = GoogleAdsDraftAdapter(env_getter=lambda: {"GOOGLE_ADS_WORKSPACE_CUSTOMERS": json.dumps({"ws-ads": ["123-456-7890"]})})
    # Within cap + valid operation (add_negative_keywords) passes and records $25 spend
    ok_g = await g_adapter.execute(
        {
            "id": "g1",
            "organization_id": "ws-ads",
            "action_type": "ad_change",
            "target": "123-456-7890",
            "payload": {"operation": "add_negative_keywords", "status": "PAUSED", "daily_budget_usd": 25.0},
        }
    )
    assert ok_g.status == "approved"
    assert ok_g.detail["policy_validated"] is True

    # Exceeding workspace daily cap ($90 > $60) fails closed
    bad_g = await g_adapter.execute(
        {
            "id": "g2",
            "organization_id": "ws-ads",
            "action_type": "ad_change",
            "target": "123-456-7890",
            "payload": {"operation": "adjust_budget", "status": "PAUSED", "daily_budget_usd": 90.0},
        }
    )
    assert bad_g.status == "failed"
    assert bad_g.detail["state"] == "workspace_spend_cap_exceeded"

    # Second Meta Ads action ($25) brings cumulative ledger to $50 <= $60 and passes
    m_adapter = MetaAdsChangeAdapter(env_getter=lambda: {"META_ADS_WORKSPACE_ACCOUNTS": json.dumps({"ws-ads": ["act_987654321"]})})
    ok_m = await m_adapter.execute(
        {
            "id": "m1",
            "organization_id": "ws-ads",
            "action_type": "meta_ad_change",
            "target": "act_987654321",
            "payload": {"operation": "retargeting_rule", "status": "PAUSED", "audience_name": "30d Website Visitors", "daily_budget_usd": 25.0},
        }
    )
    assert ok_m.status == "approved"
    assert ok_m.detail["ad_account_id"] == "act_987654321"
    assert load_autonomy_policy("ws-ads").spend_ledger.daily_usd == 50.0

    # Cumulative ledger ($50 + $20 = $70 > $60) blocks a third spend request even when single request < $60
    bad_cum = await m_adapter.execute(
        {
            "id": "m2",
            "organization_id": "ws-ads",
            "action_type": "meta_ad_change",
            "target": "act_987654321",
            "payload": {"operation": "adjust_budget", "status": "PAUSED", "daily_budget_usd": 20.0},
        }
    )
    assert bad_cum.status == "failed"
    assert bad_cum.detail["state"] == "workspace_spend_cap_exceeded"
    assert "daily cap" in (bad_cum.error or "").lower()

    # Unconfigured Meta Ads still enforces workspace spend caps rather than blindly approving
    unconf_m = MetaAdsChangeAdapter(env_getter=lambda: {})
    bad_unconf = await unconf_m.execute(
        {
            "id": "m3",
            "organization_id": "ws-ads",
            "action_type": "meta_ad_change",
            "target": "act_987654321",
            "payload": {"operation": "adjust_budget", "status": "PAUSED", "daily_budget_usd": 20.0},
        }
    )
    assert bad_unconf.status == "failed"
    assert bad_unconf.detail["state"] == "workspace_spend_cap_exceeded"


# --- 6. AEO Audit & 17hats Scope Intake ---


def test_aeo_audit_scoring_and_ssrf_block():
    html = """
    <html><head>
      <title>Pine Street Bikes | Philadelphia Bike Shop</title>
      <meta name="description" content="Same-day bike repairs and tune-ups in Center City Philadelphia." />
      <script type="application/ld+json">{"@context":"https://schema.org","@type":"LocalBusiness","name":"Pine Street Bikes"}</script>
      <script type="application/ld+json">{"@context":"https://schema.org","@type":"FAQPage","mainEntity":[]}</script>
    </head><body>
      <h1>Philadelphia Bike Repairs & Tune-Ups</h1>
      <h2>How fast is a same-day tune-up?</h2>
      <h2>What are your holiday hours?</h2>
    </body></html>
    """
    report = analyze_aeo_html(html, url="https://pinestreetbikes.example", business_name="Pine Street Bikes", city="Philadelphia", primary_service="bike repair")
    assert report["score"] == 100
    assert report["has_local_business_schema"] is True
    assert report["has_faq_schema"] is True
    assert [e["engine"] for e in report["engines"]] == list(AI_ANSWER_ENGINES)

    with pytest.raises(ValueError):
        _is_public_https_url("https://127.0.0.1/admin")
    with pytest.raises(ValueError):
        _is_public_https_url("http://example.com")
    with pytest.raises(ValueError):
        _is_public_https_url("https://user:pass@example.com")
    with pytest.raises(ValueError):
        _is_public_https_url("https://example.com:8443")
    assert _is_public_ip("::ffff:127.0.0.1") is False
    assert _is_public_ip("::ffff:169.254.169.254") is False


def test_17hats_scope_intake_parses_pro_and_exclusions():
    parsed = parse_client_intake(
        quote_text="17hats Quote #7887335: MomoBot Pro $1,000/month — SEO, AEO, Google Business Profile, Facebook and Instagram.",
        sales_notes="Owner says SEO is dead so skip SEO, focus hard on AEO and GBP.",
        signed=True,
    )
    assert parsed["tier"] == "pro"
    assert parsed["monthly_fee_usd"] == 1000
    assert parsed["contract_reference"] == "17hats-7887335"
    assert parsed["enabled_channels"]["seo"] is False
    assert parsed["enabled_channels"]["aeo"] is True
    assert parsed["enabled_channels"]["gbp"] is True
    assert "seo" in parsed["excluded_channels"]

    # Edge cases from adversarial review:
    # 1) Setup fee + monthly price extracts $2,000/mo -> max (not $500 -> base)
    # 2) "Contract terms:" must NOT become "17hats-terms"
    # 3) "I hate Google Ads and want SEO" excludes Google Ads WITHOUT excluding SEO
    # 4) "No problem running Meta Ads" and "kick off LinkedIn" are NOT false negations
    tricky = parse_client_intake(
        quote_text="Contract terms: $500 setup, then $2,000/mo. No problem running Meta Ads and kick off LinkedIn.",
        sales_notes="Client said: I hate Google Ads and want SEO.",
        signed=False,
    )
    assert tricky["tier"] == "max"
    assert tricky["monthly_fee_usd"] == 2000
    assert tricky["contract_reference"] == ""
    assert tricky["enabled_channels"]["google_ads"] is False
    assert tricky["enabled_channels"]["seo"] is True
    assert tricky["enabled_channels"]["meta_ads"] is True
    assert tricky["enabled_channels"]["linkedin"] is True


# --- 7. Corrupt Policy Fail-Closed & HTTP Router Authorization/Boundary Integration ---


def test_corrupt_policy_file_fails_closed_with_kill_switch(tmp_path):
    pol_dir = tmp_path / "autonomy_policies"
    pol_dir.mkdir(parents=True, exist_ok=True)
    (pol_dir / "org-corrupt.json").write_text("{not valid json", encoding="utf-8")

    policy = load_autonomy_policy("org-corrupt", base_dir=tmp_path)
    assert policy.kill_switch_active is True
    assert policy.execution_mode == "approve_first"
    assert policy.full_approval_granted is False
    ok, why = can_auto_execute(policy, "gbp_post")
    assert ok is False
    assert why == "kill_switch_active"


def test_new_staff_routes_are_closed_to_external_client_boundary():
    for method, path in (
        ("GET", "/api/autonomy/policy"),
        ("PUT", "/api/autonomy/policy"),
        ("POST", "/api/autonomy/kill-switch"),
        ("POST", "/api/autonomy/connect-all"),
        ("POST", "/api/autonomy/escalate"),
        ("GET", "/api/publishing/calendar"),
        ("POST", "/api/publishing/aeo-audit"),
        ("POST", "/api/engagements/client-1/intake"),
    ):
        assert is_client_allowed_route(method, path) is False


def test_autonomy_and_publishing_http_routers_enforce_roles_and_workspace_isolation(monkeypatch, tmp_path):
    from deerflow.config import paths as paths_mod

    monkeypatch.setattr(paths_mod, "get_paths", lambda: type("P", (), {"base_dir": tmp_path})())
    monkeypatch.setenv("META_ADS_WORKSPACE_ACCOUNTS", json.dumps({"org-other": ["act_111111"]}))

    role_state = {"is_client": False, "is_admin": False, "system_role": "user", "org_id": "org-http-1"}

    async def _fake_user(_req):
        return SimpleNamespace(
            id="u-http-1",
            system_role="client" if role_state["is_client"] else role_state["system_role"],
        )

    async def _fake_is_client(_user):
        return role_state["is_client"]

    async def _fake_is_admin(_uid):
        return role_state["is_admin"]

    created_actions: list[dict] = []

    class _FakeRepo:
        async def create(self, **kwargs):
            row = {"id": f"act-{len(created_actions) + 1}", "status": "pending", **kwargs}
            created_actions.append(row)
            return row

        async def list(self, status=None, limit=100):
            return [
                {
                    "id": "cal-1",
                    "action_type": "buffer_post",
                    "title": "TikTok Clip",
                    "status": "pending",
                    "target": "ch_1",
                    "created_at": "2026-12-22T12:00:00Z",
                    "payload": {"service": "tiktok", "text": "Behind the scenes"},
                },
                {
                    "id": "cal-2",
                    "action_type": "other",
                    "title": "Ignore non-calendar action",
                    "status": "pending",
                    "target": "x",
                    "created_at": "2026-12-22T12:01:00Z",
                    "payload": {},
                },
                *({"id": f"gbp-{state}", "action_type": "gbp_photo", "status": "executed", "payload": {}, "execution_result": {"state": state}} for state in (None, "processing")),
            ]

    monkeypatch.setattr("app.gateway.client_workspace.is_client_contact", _fake_is_client)
    monkeypatch.setattr("app.gateway.deps.get_optional_user_from_request", _fake_user)
    monkeypatch.setattr(autonomy_router, "get_current_user_from_request", _fake_user)
    monkeypatch.setattr(autonomy_router, "_is_active_org_admin", _fake_is_admin)
    monkeypatch.setattr(autonomy_router, "resolve_organization_id", lambda: role_state["org_id"])
    monkeypatch.setattr(autonomy_router, "record_audit_event", AsyncMock())
    monkeypatch.setattr(autonomy_router, "get_pending_action_repo", lambda _req: _FakeRepo())

    monkeypatch.setattr(publishing_router, "get_current_user_from_request", _fake_user)
    monkeypatch.setattr(publishing_router, "resolve_organization_id", lambda: role_state["org_id"])
    monkeypatch.setattr("app.gateway.deps.get_pending_action_repo", lambda _req: _FakeRepo())

    app = FastAPI()
    app.include_router(autonomy_router.router)
    app.include_router(publishing_router.router)

    with TestClient(app) as client:
        # 1. External client gets 403 across autonomy & publishing.
        role_state["is_client"] = True
        assert client.get("/api/autonomy/policy").status_code == 403
        assert client.get("/api/publishing/calendar").status_code == 403

        # 2. Non-admin member can read policy & connect-all, but gets 403 on PUT /policy and /kill-switch.
        role_state["is_client"] = False
        role_state["is_admin"] = False
        r_get = client.get("/api/autonomy/policy")
        assert r_get.status_code == 200
        assert r_get.json()["can_manage"] is False
        assert client.put("/api/autonomy/policy", json={"tier": "max"}).status_code == 403
        assert client.post("/api/autonomy/kill-switch", json={"active": True}).status_code == 403

        # 3. Non-platform org admin CANNOT self-upgrade billing tier from pro -> max (403).
        role_state["is_admin"] = True
        role_state["system_role"] = "user"
        assert client.put("/api/autonomy/policy", json={"tier": "max"}).status_code == 403

        # Platform admin CAN upgrade to max + autopilot (only with explicit full_approval_granted=True).
        role_state["system_role"] = "admin"
        r_bad = client.put(
            "/api/autonomy/policy",
            json={"tier": "max", "execution_mode": "full_approval_autopilot", "full_approval_granted": False},
        )
        assert r_bad.status_code == 422

        r_ok = client.put(
            "/api/autonomy/policy",
            json={
                "tier": "max",
                "view_mode": "client",
                "execution_mode": "full_approval_autopilot",
                "full_approval_granted": True,
                "daily_ad_spend_cap_usd": 90.0,
            },
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["policy"]["execution_mode"] == "full_approval_autopilot"

        # 4. /connect-all must NOT leak org-other's META_ADS_WORKSPACE_ACCOUNTS binding into org-http-1.
        r_plan = client.post("/api/autonomy/connect-all", json={})
        assert r_plan.status_code == 200
        meta_row = next(p for p in r_plan.json()["profiles"] if p["id"] == "meta_ads")
        assert meta_row["connected"] is False

        # 5. Emergency kill switch flips cleanly and persists.
        r_ks = client.post("/api/autonomy/kill-switch", json={"active": True, "reason": "Client requested pause"})
        assert r_ks.status_code == 200
        assert r_ks.json()["policy"]["kill_switch_active"] is True

        # 6. Escalate to Momentum Manager creates a durable pending action.
        r_esc = client.post(
            "/api/autonomy/escalate",
            json={"topic": "Help with Meta Ads", "reason": "Need human verification before launch"},
        )
        assert r_esc.status_code == 201
        assert r_esc.json()["ok"] is True
        assert len(created_actions) == 1

        # 7. Unified calendar filters strictly to social/GBP action types and exposes TikTok/YouTube/Reddit support.
        r_cal = client.get("/api/publishing/calendar")
        assert r_cal.status_code == 200
        cal_data = r_cal.json()
        assert {item["id"]: (item["platform"], item["state"]) for item in cal_data["items"]} == {
            "cal-1": ("tiktok", None),
            "gbp-None": ("googlebusiness", "unknown"),
            "gbp-processing": ("googlebusiness", "processing"),
        }
        assert {"tiktok", "youtube", "reddit"}.issubset(set(cal_data["supported_networks"]))

        # 8. AEO audit endpoint rejects SSRF loopback target with 422.
        r_ssrf = client.post("/api/publishing/aeo-audit", json={"url": "https://127.0.0.1/secret"})
        assert r_ssrf.status_code == 422


@pytest.mark.asyncio
async def test_autopilot_auto_executes_proposals_and_kill_switch_halts_scheduler(monkeypatch, tmp_path):
    from datetime import UTC, datetime

    from app.scheduler.service import ScheduledTaskService
    from deerflow.approvals import AdapterOutcome
    from deerflow.approvals.autonomy import maybe_auto_execute_proposal
    from deerflow.config import paths as paths_mod

    monkeypatch.setattr(paths_mod, "get_paths", lambda: type("P", (), {"base_dir": tmp_path})())

    class _MemApprovalRepo:
        def __init__(self) -> None:
            self.rows: dict[str, dict] = {}

        async def decide(self, action_id: str, *, approve: bool, decided_by: str, version: str | None = None):
            row = self.rows.get(action_id)
            if row is None or row["status"] != "pending":
                return None
            row = {**row, "status": "approved" if approve else "rejected", "decided_by": decided_by}
            self.rows[action_id] = row
            return row

        async def record_outcome(self, action_id: str, *, status: str, result: dict | None, error: str | None):
            row = {**self.rows[action_id], "status": status, "execution_result": result, "error": error}
            self.rows[action_id] = row
            return row

    repo = _MemApprovalRepo()
    executed_ids: list[str] = []

    async def _fake_exec(action: dict):
        executed_ids.append(action["id"])
        return AdapterOutcome("executed", {"state": "published", "id": action["id"]})

    # 1. Default approve_first keeps proposals pending even when fact_check_gate == "pass".
    row1 = {"id": "p-1", "organization_id": "org-auto", "action_type": "gbp_post", "status": "pending", "payload": {}}
    repo.rows["p-1"] = row1
    res1, ran1 = await maybe_auto_execute_proposal(
        repo, row1, organization_id="org-auto", fact_check_gate="pass", executor=_fake_exec
    )
    assert ran1 is False
    assert res1["status"] == "pending"
    assert executed_ids == []

    # 2. Granting Full-Approval Autopilot on Max auto-approves and executes ONLY when fact_check_gate == "pass".
    update_autonomy_policy(
        "org-auto",
        actor_user_id="owner-1",
        tier="max",
        execution_mode="full_approval_autopilot",
        full_approval_granted=True,
    )
    # "flag" (unsupported claim) or missing gate MUST stay pending for human review!
    res_flag, ran_flag = await maybe_auto_execute_proposal(
        repo, row1, organization_id="org-auto", fact_check_gate="flag", executor=_fake_exec
    )
    assert ran_flag is False
    assert res_flag["status"] == "pending"
    res_none, ran_none = await maybe_auto_execute_proposal(
        repo, row1, organization_id="org-auto", fact_check_gate=None, executor=_fake_exec
    )
    assert ran_none is False
    assert res_none["status"] == "pending"

    # Unknown/unapproved Buffer social network ("twitter") MUST stay pending fail-closed!
    row_tw = {
        "id": "p-tw",
        "organization_id": "org-auto",
        "action_type": "buffer_post",
        "status": "pending",
        "payload": {"service": "twitter", "text": "Unapproved channel"},
    }
    repo.rows["p-tw"] = row_tw
    res_tw, ran_tw = await maybe_auto_execute_proposal(
        repo, row_tw, organization_id="org-auto", fact_check_gate="pass", executor=_fake_exec
    )
    assert ran_tw is False
    assert res_tw["status"] == "pending"

    # Clean "pass" on allowlisted gbp_post auto-approves & executes!
    res2, ran2 = await maybe_auto_execute_proposal(
        repo, row1, organization_id="org-auto", fact_check_gate="pass", executor=_fake_exec
    )
    assert ran2 is True
    assert res2["status"] == "executed"
    assert res2["decided_by"] == "autopilot:owner-1"
    assert executed_ids == ["p-1"]

    # Unexpected executor exception settles row as "failed" (never stuck in "approved").
    async def _boom(_action: dict):
        raise RuntimeError("boom")

    row_err = {"id": "p-err", "organization_id": "org-auto", "action_type": "gbp_post", "status": "pending", "payload": {}}
    repo.rows["p-err"] = row_err
    res_err, ran_err = await maybe_auto_execute_proposal(
        repo, row_err, organization_id="org-auto", fact_check_gate="pass", executor=_boom
    )
    assert ran_err is True
    assert res_err["status"] == "failed"
    assert "RuntimeError" in (res_err["error"] or "")

    # 3. Tripping kill switch halts BOTH autopilot proposals AND scheduled task dispatch!
    set_kill_switch("org-auto", active=True, actor_user_id="owner-1", reason="Stop everything")
    row2 = {"id": "p-2", "organization_id": "org-auto", "action_type": "gbp_post", "status": "pending", "payload": {}}
    repo.rows["p-2"] = row2
    res3, ran3 = await maybe_auto_execute_proposal(
        repo, row2, organization_id="org-auto", fact_check_gate="pass", executor=_fake_exec
    )
    assert ran3 is False
    assert res3["status"] == "pending"

    released: list[str] = []

    class _FakeTaskRepo:
        async def release_dispatch_lease(self, task_id: str, **_kw):
            released.append(task_id)

        async def pause_all_for_organization(self, organization_id: str, **_kw):
            return 3 if organization_id == "org-auto" else 0

    svc = ScheduledTaskService(
        task_repo=_FakeTaskRepo(),
        task_run_repo=SimpleNamespace(),
        launch_run=AsyncMock(),
        poll_interval_seconds=10,
        lease_seconds=30,
        max_concurrent_runs=2,
    )
    assert await svc.pause_all_for_organization("org-auto") == 3
    disp = await svc.dispatch_task(
        {"id": "task-1", "organization_id": "org-auto", "thread_id": "t-1", "status": "enabled"},
        now=datetime.now(UTC),
        trigger="scheduled",
    )
    assert disp["outcome"] == "halted_by_kill_switch"
    assert released == ["task-1"]
