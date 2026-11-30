"""Offline tests for Fireflies sync, generate_image, Email/Site/WordPress/Ads adapters.

All fixtures and network transports are 100% synthetic (zero real client names,
emails, or credentials).
"""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.channels import slack_approvals as sa
from app.gateway import approval_adapters
from app.gateway.marketing_publish_adapters import (
    SITE_PREVIEW_ACTION_TYPE,
    WORDPRESS_DRAFT_ACTION_TYPE,
    EmailPublishAdapter,
    GoogleAdsDraftAdapter,
    SitePreviewDeployAdapter,
    WordPressDraftAdapter,
    validate_site_preview_payload,
    validate_wordpress_draft_payload,
)
from app.gateway.routers import meetings as meetings_router
from deerflow.approvals import InvalidPayloadError
from deerflow.integrations.fireflies import (
    FirefliesClient,
    WorkspaceFirefliesBinding,
    extract_action_items,
    parse_workspace_bindings,
)
from deerflow.runtime.user_context import (
    WorkspaceStorageContext,
    reset_current_user,
    reset_storage_context,
    set_current_user,
    set_storage_context,
)
from deerflow.tools.builtins.image_gen_tool import _DAILY_COUNTS, _generate_png_bytes, generate_image
from deerflow.tools.builtins.publishing_tools import fireflies_list_meetings

async_test = pytest.mark.asyncio

SYNTH_FF_CRED = "synthetic-ff-key-999"
SYNTH_EMAIL_CRED = "synthetic-resend-key-999"
SYNTH_CF_CRED = "synthetic-cf-key-999"
SYNTH_WP_CRED = "synthetic-wp-pass-999"
SYNTH_IMG_CRED = "synthetic-img-key-999"


def test_fireflies_action_item_extraction_and_authoritative_bindings():
    raw = "**Alex Owner**\n- Connect Google Business Profile (04:12)\n- Publish spring offer (08:30)\n**Taylor AM**\n- Connect Google Business Profile (09:00)\n"
    items = extract_action_items(raw)
    assert items == ["Connect Google Business Profile", "Publish spring offer"]

    bindings = parse_workspace_bindings(
        {
            "FIREFLIES_WORKSPACE_BINDINGS": json.dumps(
                {
                    "ws_alpha": {
                        "channel_ids": ["ch-alpha"],
                        "calendar_series_ids": ["cal-series-alpha"],
                        "transcript_ids": ["ff-allow-1"],
                    }
                }
            )
        }
    )
    assert bindings == {
        "ws_alpha": WorkspaceFirefliesBinding(
            channel_ids=("ch-alpha",),
            calendar_series_ids=("cal-series-alpha",),
            transcript_ids=("ff-allow-1",),
        )
    }


@async_test
async def test_fireflies_authoritative_workspace_isolation_and_client_block(monkeypatch):
    def _ff_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": {
                    "transcripts": [
                        {
                            "id": "ff-1",
                            "title": "Acme Demo Weekly Sync",
                            "date": 1796000000000,
                            "duration": 32.4,
                            "cal_id": "cal-series-alpha_20261124T210000Z",
                            "channels": [],
                            "transcript_url": "https://app.fireflies.ai/view/ff-1",
                            "participants": ["owner@example.com"],
                            "summary": {
                                "short_summary": "Reviewed GBP rollout.",
                                "action_items": "- Finalize spring offer copy (05:10)",
                                "keywords": ["GBP", "Acme Demo"],
                            },
                        },
                        {
                            "id": "ff-2",
                            "title": "Beta Corp Private Review mentioning Acme Demo",
                            "date": 1796000000000,
                            "duration": 18,
                            "cal_id": "cal-series-beta_20261124T220000Z",
                            "channels": [{"id": "ch-beta", "title": "Beta"}],
                            "transcript_url": "https://app.fireflies.ai/view/ff-2",
                            "participants": ["beta@example.com"],
                            "summary": {
                                "short_summary": "Confidential beta notes that mention Acme Demo.",
                                "keywords": ["Acme Demo"],
                            },
                        },
                        {
                            "id": "ff-3",
                            "title": "Explicitly Allowlisted One-Off",
                            "date": 1796000000000,
                            "duration": 22,
                            "cal_id": None,
                            "channels": [],
                            "transcript_url": "https://app.fireflies.ai/view/ff-3",
                            "participants": ["owner@example.com"],
                            "summary": {"short_summary": "Allowlisted recap."},
                        },
                    ]
                }
            },
        )

    env = {
        "FIREFLIES_API_KEY": SYNTH_FF_CRED,
        "FIREFLIES_WORKSPACE_BINDINGS": json.dumps(
            {
                "ws_alpha": {
                    "calendar_series_ids": ["cal-series-alpha"],
                    "transcript_ids": ["ff-3"],
                }
            }
        ),
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)

    client = FirefliesClient(env=env, transport=httpx.MockTransport(_ff_handler))
    bound, _binding, matched = await client.list_workspace_meetings("ws_alpha")
    assert bound is True
    # Only authoritative cal_id series (ff-1) and explicit transcript allowlist (ff-3) match;
    # ff-2 mentioning "Acme Demo" in title/summary/keywords is NEVER leaked!
    assert [m.id for m in matched] == ["ff-1", "ff-3"]

    # Unbound workspace sees ZERO transcripts (fail closed).
    bound_b, _b, matched_b = await client.list_workspace_meetings("ws_beta")
    assert bound_b is False
    assert matched_b == []

    # Router & tool tests: external client gets 403 on HTTP and blocked in builtin tool; member succeeds.
    app = FastAPI()
    app.include_router(meetings_router.router)
    actor_holder = {"user": SimpleNamespace(id="u-1", system_role="user")}

    async def _fake_user(_req):
        return actor_holder["user"]

    monkeypatch.setattr(meetings_router, "get_current_user_from_request", _fake_user)
    monkeypatch.setattr("app.gateway.client_workspace.is_client_contact", lambda _u: _async_val(False))
    monkeypatch.setattr(meetings_router, "_get_fireflies_client", lambda: FirefliesClient(env=env, transport=httpx.MockTransport(_ff_handler)))
    monkeypatch.setattr("deerflow.integrations.fireflies.FirefliesClient", lambda **kw: FirefliesClient(env=env, transport=httpx.MockTransport(_ff_handler)))

    tc = TestClient(app)
    tok_u = set_current_user(SimpleNamespace(id="u-client", system_role="client"))
    tok_s = set_storage_context(WorkspaceStorageContext(actor_user_id="u-client", storage_user_id="s-1", organization_id="ws_alpha"))
    try:
        actor_holder["user"] = SimpleNamespace(id="u-client", system_role="client")
        assert tc.get("/api/meetings/fireflies").status_code == 403

        # Builtin tool ALSO blocks external client callers!
        client_rt = SimpleNamespace(context={"user_id": "u-client"})
        client_tool_out = json.loads(await fireflies_list_meetings.coroutine(runtime=client_rt, limit=5))
        assert client_tool_out["ok"] is False
        assert "staff only" in client_tool_out["error"]

        # Switch to workspace member -> both HTTP route and builtin tool succeed.
        reset_current_user(tok_u)
        tok_u = set_current_user(SimpleNamespace(id="u-member", system_role="user"))
        actor_holder["user"] = SimpleNamespace(id="u-member", system_role="user")
        r = tc.get("/api/meetings/fireflies")
        assert r.status_code == 200
        body = r.json()
        assert body["configured"] is True
        assert body["workspace_bound"] is True
        assert [m["id"] for m in body["meetings"]] == ["ff-1", "ff-3"]

        rt = SimpleNamespace(context={"user_id": "u-member"})
        tool_out = json.loads(await fireflies_list_meetings.coroutine(runtime=rt, limit=5))
        assert tool_out["ok"] is True
        assert [m["id"] for m in tool_out["meetings"]] == ["ff-1", "ff-3"]
    finally:
        reset_storage_context(tok_s)
        reset_current_user(tok_u)


@async_test
async def test_email_site_wordpress_and_google_ads_adapters(monkeypatch):
    assert {SITE_PREVIEW_ACTION_TYPE, WORDPRESS_DRAFT_ACTION_TYPE} <= sa.WEB_ONLY_TYPES
    assert {SITE_PREVIEW_ACTION_TYPE, WORDPRESS_DRAFT_ACTION_TYPE} <= set(approval_adapters._EXTENSION_ADAPTERS.keys())

    # 1. Email adapter: unconfigured -> ready_to_send; dry-run -> approved/dry_run; live -> executed/sent.
    unconf_email = EmailPublishAdapter(env_getter=lambda: {})
    res_unconf = await unconf_email.execute({"id": "e1", "target": "ops@example.com", "payload": {"subject": "Hi", "body": "Hello"}})
    assert res_unconf.status == "approved"
    assert res_unconf.detail["state"] == "ready_to_send"

    dry_env = {"EMAIL_RESEND_API_KEY": SYNTH_EMAIL_CRED, "EMAIL_FROM_ADDRESS": "team@example.com", "EMAIL_DRY_RUN": "true"}
    res_dry = await EmailPublishAdapter(env_getter=lambda: dry_env).execute({"id": "e2", "target": "ops@example.com", "payload": {"subject": "Hi", "body": "Hello"}})
    assert res_dry.status == "approved"
    assert res_dry.detail["state"] == "dry_run"

    def _resend_ok(req: httpx.Request) -> httpx.Response:
        assert req.headers["Authorization"] == f"Bearer {SYNTH_EMAIL_CRED}"
        return httpx.Response(200, json={"id": "msg_123"})

    live_email_env = {
        "EMAIL_RESEND_API_KEY": SYNTH_EMAIL_CRED,
        "EMAIL_FROM_ADDRESS": "team@example.com",
        "EMAIL_DRY_RUN": "false",
        "EMAIL_ALLOWED_RECIPIENT_DOMAINS": "example.com",
    }
    res_live = await EmailPublishAdapter(env_getter=lambda: live_email_env, transport=httpx.MockTransport(_resend_ok)).execute(
        {"id": "e3", "decided_by": "u-owner", "target": "ops@example.com", "payload": {"subject": "Weekly update", "body": "All green."}}
    )
    assert res_live.status == "executed"
    assert res_live.detail["message_id"] == "msg_123"

    # Slack DM approval cannot dispatch live emails (blocked in BOTH slack_approvals and EmailPublishAdapter).
    monkeypatch.setenv("EMAIL_RESEND_API_KEY", SYNTH_EMAIL_CRED)
    monkeypatch.setenv("EMAIL_FROM_ADDRESS", "team@example.com")
    assert sa.is_web_only_action_type("email") is True
    res_slack_blocked = await EmailPublishAdapter(env_getter=lambda: live_email_env).execute(
        {"id": "e3b", "decided_by": "slack:U123", "target": "ops@example.com", "payload": {"subject": "Weekly", "body": "Body"}}
    )
    assert res_slack_blocked.status == "failed"
    assert res_slack_blocked.detail["state"] == "web_approval_required"

    # Domain restriction blocks non-allowlisted domain.
    res_blocked = await EmailPublishAdapter(env_getter=lambda: live_email_env).execute(
        {"id": "e4", "decided_by": "u-owner", "target": "other@blocked.invalid", "payload": {"subject": "Hi", "body": "Hello"}}
    )
    assert res_blocked.status == "failed"
    assert res_blocked.detail["state"] == "recipient_domain_blocked"

    # 2. Cloudflare Pages preview: blocks arbitrary/custom production branches (e.g. 'main', 'release'), allows 'momo-preview*'.
    with pytest.raises(InvalidPayloadError, match="momo-preview"):
        validate_site_preview_payload("demo-hub", {"html": "<html><body>Hello world</body></html>", "branch": "main"})
    with pytest.raises(InvalidPayloadError, match="momo-preview"):
        validate_site_preview_payload("demo-hub", {"html": "<html><body>Hello world</body></html>", "branch": "release"})

    def _cf_ok(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"success": True, "result": {"id": "dep-1", "url": "https://momo-preview.demo-hub.pages.dev"}})

    cf_env = {
        "CF_ACCOUNT_ID": "acct-1",
        "CF_API_TOKEN": SYNTH_CF_CRED,
        "CF_PAGES_DRY_RUN": "false",
        "CF_PAGES_WORKSPACE_PROJECTS": json.dumps({"ws_alpha": [{"project": "demo-hub", "preview_branch": "momo-preview", "production_branch": "release"}]}),
    }
    cf_res = await SitePreviewDeployAdapter(env_getter=lambda: cf_env, transport=httpx.MockTransport(_cf_ok)).execute(
        {"id": "s1", "organization_id": "ws_alpha", "target": "demo-hub", "payload": {"html": "<html><body>Acme preview page</body></html>", "page_path": "spring"}}
    )
    assert cf_res.status == "executed"
    assert cf_res.detail["branch"] == "momo-preview"
    assert cf_res.detail["preview_url"] == "https://momo-preview.demo-hub.pages.dev/spring/"

    # 3. WordPress draft adapter: refuses live publish status, creates draft cleanly.
    with pytest.raises(InvalidPayloadError, match="never auto-publish"):
        validate_wordpress_draft_payload("https://acme.example.com", {"title": "Post", "content": "<p>Body</p>", "status": "publish"})

    def _wp_ok(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode())
        assert body["status"] == "draft"
        return httpx.Response(201, json={"id": 42, "link": "https://acme.example.com/?p=42"})

    wp_env = {
        "WP_DRY_RUN": "false",
        "WP_WORKSPACE_SITES": json.dumps({"ws_alpha": {"site_url": "https://acme.example.com", "username": "editor", "app_password": SYNTH_WP_CRED}}),
    }
    wp_res = await WordPressDraftAdapter(env_getter=lambda: wp_env, transport=httpx.MockTransport(_wp_ok)).execute(
        {"id": "w1", "organization_id": "ws_alpha", "target": "https://acme.example.com", "payload": {"title": "Spring guide", "content": "<p>Tips</p>"}}
    )
    assert wp_res.status == "executed"
    assert wp_res.detail["post_id"] == 42

    # 4. Google Ads draft adapter: enforces PAUSED status, 30-char headlines, budget cap, and workspace binding.
    ads_env = {"GOOGLE_ADS_WORKSPACE_CUSTOMERS": json.dumps({"ws_alpha": ["123-456-7890"]}), "GOOGLE_ADS_MAX_DAILY_BUDGET_USD": "100"}
    ads_adapter = GoogleAdsDraftAdapter(env_getter=lambda: ads_env)
    bad_enabled = await ads_adapter.execute(
        {"id": "a1", "organization_id": "ws_alpha", "target": "123-456-7890", "payload": {"status": "ENABLED", "daily_budget_usd": 50}}
    )
    assert bad_enabled.status == "failed"
    bad_headline = await ads_adapter.execute(
        {"id": "a2", "organization_id": "ws_alpha", "target": "123-456-7890", "payload": {"headlines": ["This headline is definitely way longer than thirty chars"]}}
    )
    assert bad_headline.status == "failed"
    ok_ads = await ads_adapter.execute(
        {"id": "a3", "organization_id": "ws_alpha", "target": "123-456-7890", "payload": {"campaign_name": "Philly AI", "daily_budget_usd": 50, "headlines": ["Local AI Marketing"]}}
    )
    assert ok_ads.status == "approved"
    assert ok_ads.detail["state"] == "dry_run"
    assert ok_ads.detail["status"] == "PAUSED"


@async_test
async def test_generate_image_tool_never_overwrites_and_enforces_daily_limit(monkeypatch, tmp_path):
    _DAILY_COUNTS.clear()
    png_stub_1 = b"\x89PNG\r\n\x1a\n" + b"1" * 32
    png_stub_2 = b"\x89PNG\r\n\x1a\n" + b"2" * 32
    b64_png = base64.b64encode(png_stub_1).decode("ascii")

    def _img_handler(req: httpx.Request) -> httpx.Response:
        assert req.headers["Authorization"] == f"Bearer {SYNTH_IMG_CRED}"
        return httpx.Response(200, json={"data": [{"b64_json": b64_png}]})

    raw = await _generate_png_bytes(
        prompt="Clean minimalist studio shot of local coffee shop storefront",
        size="1024x1024",
        quality="medium",
        env={"OPENAI_IMAGE_API_KEY": SYNTH_IMG_CRED},
        transport=httpx.MockTransport(_img_handler),
    )
    assert raw == png_stub_1

    monkeypatch.setenv("OPENAI_IMAGE_API_KEY", SYNTH_IMG_CRED)
    monkeypatch.setenv("MOMO_IMAGE_DAILY_LIMIT", "2")
    outputs_seq = iter([png_stub_1, png_stub_2])
    monkeypatch.setattr("deerflow.tools.builtins.image_gen_tool._generate_png_bytes", lambda **kw: _async_val(next(outputs_seq)))

    out_dir = tmp_path / "outputs"
    out_dir.mkdir()
    tok_u = set_current_user(SimpleNamespace(id="u-img", system_role="user"))
    tok_s = set_storage_context(WorkspaceStorageContext(actor_user_id="u-img", storage_user_id="s-img", organization_id="ws_img_1"))
    try:
        rt = SimpleNamespace(context={"user_id": "u-img"}, state={"thread_data": {"outputs_path": str(out_dir)}})
        first = json.loads(await generate_image.coroutine(runtime=rt, prompt="Modern editorial graphic for GBP post", filename="creative.png"))
        assert first["ok"] is True
        assert first["virtual_path"] == "/mnt/user-data/outputs/creative.png"
        assert (out_dir / "creative.png").read_bytes() == png_stub_1

        # Second call with the same filename allocates a unique file instead of overwriting creative.png!
        second = json.loads(await generate_image.coroutine(runtime=rt, prompt="Second editorial graphic for GBP post", filename="creative.png"))
        assert second["ok"] is True
        assert second["virtual_path"] == "/mnt/user-data/outputs/creative-2.png"
        assert (out_dir / "creative.png").read_bytes() == png_stub_1
        assert (out_dir / "creative-2.png").read_bytes() == png_stub_2

        # Third call in same workspace hits daily limit (2/day).
        third = json.loads(await generate_image.coroutine(runtime=rt, prompt="Third graphic exceeding quota", filename="creative.png"))
        assert third["ok"] is False
        assert "daily image generation limit" in third["error"]
    finally:
        reset_storage_context(tok_s)
        reset_current_user(tok_u)


async def _async_val(val):
    return val
