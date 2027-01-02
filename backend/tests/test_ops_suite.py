"""Offline tests for Fireflies sync, generate_image, Email/Site/WordPress/Ads adapters.

All fixtures and network transports are 100% synthetic (zero real client names,
emails, or credentials).
"""

from __future__ import annotations

import base64
import json
import os
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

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
    FirefliesError,
    WorkspaceFirefliesBinding,
    extract_action_items,
    parse_workspace_bindings,
)
from deerflow.persistence.clients.model import ClientAssignmentRow, ClientRow
from deerflow.runtime.user_context import (
    WorkspaceStorageContext,
    reset_current_user,
    reset_storage_context,
    set_current_user,
    set_storage_context,
)
from deerflow.tools.builtins.image_gen_tool import _generate_png_bytes, _sanitize_filename, generate_image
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
async def test_fireflies_pagination_direct_fetch_and_fail_closed_client_guard(monkeypatch, tmp_path):
    # Simulate 50 raw transcripts on page 0 (including 1 untitled/unparseable row so parsed
    # count is 49 < 50), bound calendar series transcript on page 1, and an older allowlisted ID!
    page_0_noise = [
        {
            "id": f"ff-noise-{i}",
            "title": f"Other Corp Sync mentioning Acme Demo #{i}",
            "date": 1796500000000 - i * 1000,
            "duration": 15,
            "cal_id": f"cal-series-other_{i}",
            "channels": [{"id": "ch-other", "title": "Other"}],
            "transcript_url": f"https://app.fireflies.ai/view/ff-noise-{i}",
            "participants": ["other@example.com"],
            "summary": {"short_summary": "Mentions Acme Demo.", "keywords": ["Acme Demo"]},
        }
        for i in range(49)
    ] + [{"id": "ff-unparseable", "title": ""}]
    page_1_match = [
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
            "id": "ff-prefix-collision",
            "title": "Different Series Sharing Prefix",
            "date": 1796000000001,
            "duration": 18.0,
            "cal_id": "cal-series-alpha_other_20261124T210000Z",
            "channels": [],
            "transcript_url": "https://app.fireflies.ai/view/ff-prefix-collision",
            "participants": ["other@example.com"],
            "summary": {"short_summary": "Must NOT match cal-series-alpha."},
        },
    ]
    direct_allowlisted = {
        "id": "ff-allow-old",
        "title": "Explicitly Allowlisted Archive Call",
        "date": 1795000000000,
        "duration": 22,
        "cal_id": None,
        "channels": [],
        "transcript_url": "https://app.fireflies.ai/view/ff-allow-old",
        "participants": ["owner@example.com"],
        "summary": {"short_summary": "Allowlisted historical recap."},
    }

    def _ff_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        variables = body.get("variables") or {}
        if "SingleTranscript" in body.get("query", ""):
            if variables.get("id") == "ff-allow-old":
                return httpx.Response(200, json={"data": {"transcript": direct_allowlisted}})
            return httpx.Response(200, json={"data": {"transcript": None}})
        skip = int(variables.get("skip") or 0)
        if skip == 0:
            return httpx.Response(200, json={"data": {"transcripts": page_0_noise}})
        if skip == 50:
            return httpx.Response(200, json={"data": {"transcripts": page_1_match}})
        return httpx.Response(200, json={"data": {"transcripts": []}})

    env = {
        "FIREFLIES_API_KEY": SYNTH_FF_CRED,
        "FIREFLIES_WORKSPACE_BINDINGS": json.dumps(
            {
                "ws_alpha": {
                    "calendar_series_ids": ["cal-series-alpha"],
                    "transcript_ids": ["ff-allow-old"],
                }
            }
        ),
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)

    client = FirefliesClient(env=env, transport=httpx.MockTransport(_ff_handler))
    bound, _binding, matched = await client.list_workspace_meetings("ws_alpha")
    assert bound is True
    assert client.last_scan_truncated is False
    # Finds ff-1 on page 2 AND ff-allow-old via direct transcript(id:) lookup; zero noise leaked!
    assert [m.id for m in matched] == ["ff-1", "ff-allow-old"]

    # Hitting the pagination safety cap on a full page surfaces explicit incomplete-scan indicator.
    _b_trunc, _bind_trunc, _m_trunc = await client.list_workspace_meetings("ws_alpha", max_pages=1)
    assert client.last_scan_truncated is True

    # Direct transcript_ids-only workspace propagates Fireflies outage/auth failures instead of returning empty!
    tid_only_env = {
        "FIREFLIES_API_KEY": SYNTH_FF_CRED,
        "FIREFLIES_WORKSPACE_BINDINGS": json.dumps({"ws_tid_only": {"transcript_ids": ["ff-allow-old"]}}),
    }
    failing_client = FirefliesClient(
        env=tid_only_env,
        transport=httpx.MockTransport(lambda _req: httpx.Response(401, json={"error": "unauthorized"})),
    )
    with pytest.raises(FirefliesError, match="HTTP 401"):
        await failing_client.list_workspace_meetings("ws_tid_only")

    # Unbound workspace sees ZERO transcripts (fail closed).
    bound_b, _b, matched_b = await client.list_workspace_meetings("ws_beta")
    assert bound_b is False
    assert matched_b == []

    # Set up real SQLite assignment DB so we can test fail-closed DB-missing AND verified member/client_contact paths.
    db_path = tmp_path / "assignments.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    sf = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(ClientRow.metadata.create_all)
    async with sf() as session, session.begin():
        session.add(
            ClientAssignmentRow(
                organization_id="ws_alpha",
                client_id="cli-1",
                user_id="u-contact",
                role="client_contact",
            )
        )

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
    tok_u = set_current_user(SimpleNamespace(id="u-member", system_role="user"))
    tok_s = set_storage_context(WorkspaceStorageContext(actor_user_id="u-member", storage_user_id="s-1", organization_id="ws_alpha"))
    try:
        # 1. Missing DB session factory -> tool MUST fail closed!
        monkeypatch.setattr("deerflow.persistence.engine.get_session_factory", lambda: None)
        rt_member = SimpleNamespace(context={"user_id": "u-member"})
        no_db_out = json.loads(await fireflies_list_meetings.coroutine(runtime=rt_member, limit=5))
        assert no_db_out["ok"] is False

        # 2. Wire real DB: client_contact assignment (even with system_role="user") MUST be blocked!
        monkeypatch.setattr("deerflow.persistence.engine.get_session_factory", lambda: sf)
        reset_storage_context(tok_s)
        reset_current_user(tok_u)
        tok_u = set_current_user(SimpleNamespace(id="u-contact", system_role="user"))
        tok_s = set_storage_context(WorkspaceStorageContext(actor_user_id="u-contact", storage_user_id="s-1", organization_id="ws_alpha"))
        contact_out = json.loads(await fireflies_list_meetings.coroutine(runtime=SimpleNamespace(context={"user_id": "u-contact"}), limit=5))
        assert contact_out["ok"] is False

        # 3. External system_role="client" gets 403 on HTTP and blocked in tool.
        actor_holder["user"] = SimpleNamespace(id="u-client", system_role="client")
        assert tc.get("/api/meetings/fireflies").status_code == 403

        # 4. Verified non-client workspace member succeeds in BOTH HTTP route and builtin tool.
        reset_storage_context(tok_s)
        reset_current_user(tok_u)
        tok_u = set_current_user(SimpleNamespace(id="u-member", system_role="user"))
        tok_s = set_storage_context(WorkspaceStorageContext(actor_user_id="u-member", storage_user_id="s-1", organization_id="ws_alpha"))
        actor_holder["user"] = SimpleNamespace(id="u-member", system_role="user")
        r = tc.get("/api/meetings/fireflies", headers={"X-Workspace-Id": "ws_alpha"})
        assert r.status_code == 200
        assert [m["id"] for m in r.json()["meetings"]] == ["ff-1", "ff-allow-old"]
        assert tc.get("/api/meetings/fireflies", headers={"X-Workspace-Id": "ws_other"}).status_code == 409

        tool_out = json.loads(await fireflies_list_meetings.coroutine(runtime=rt_member, limit=5))
        assert tool_out["ok"] is True
        assert [m["id"] for m in tool_out["meetings"]] == ["ff-1", "ff-allow-old"]

        # 5. Invalid FIREFLIES_API_URL returns 200 reachable=False instead of HTTP 500.
        monkeypatch.setenv("FIREFLIES_API_URL", "http://insecure.example.com/graphql")
        monkeypatch.setattr(meetings_router, "_get_fireflies_client", lambda: FirefliesClient(env=os.environ))
        bad_url_resp = tc.get("/api/meetings/fireflies")
        assert bad_url_resp.status_code == 200
        assert bad_url_resp.json()["configured"] is True
        assert bad_url_resp.json()["reachable"] is False
        assert bad_url_resp.json()["error"]
    finally:
        reset_storage_context(tok_s)
        reset_current_user(tok_u)
        await engine.dispose()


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
        sent = json.loads(req.content.decode())
        assert sent["from"] == "team@example.com"
        assert sent["text"] == "All green."
        assert "html" not in sent
        assert "reply_to" not in sent
        return httpx.Response(200, json={"id": "msg_123"})

    live_email_env = {
        "EMAIL_RESEND_API_KEY": SYNTH_EMAIL_CRED,
        "EMAIL_WORKSPACE_SENDERS": json.dumps({"ws_alpha": {"from": "team@example.com", "allowed_recipient_domains": ["example.com"]}}),
        "EMAIL_DRY_RUN": "false",
    }
    res_live = await EmailPublishAdapter(env_getter=lambda: live_email_env, transport=httpx.MockTransport(_resend_ok)).execute(
        {
            "id": "e3",
            "organization_id": "ws_alpha",
            "decided_by": "u-owner",
            "target": "ops@example.com",
            "payload": {
                "subject": "Weekly update",
                "body": "All green.",
                "html": "<b>unreviewed stale html</b>",
                "reply_to": "redirect@evil.invalid",
            },
        }
    )
    assert res_live.status == "executed"
    assert res_live.detail["message_id"] == "msg_123"

    # Unbound workspace fails closed even when global EMAIL_FROM_ADDRESS is set!
    unbound_email_env = {
        "EMAIL_RESEND_API_KEY": SYNTH_EMAIL_CRED,
        "EMAIL_FROM_ADDRESS": "global@example.com",
        "EMAIL_DRY_RUN": "false",
    }
    res_unbound_ws = await EmailPublishAdapter(env_getter=lambda: unbound_email_env).execute({"id": "e3u", "organization_id": "ws_other", "decided_by": "u-owner", "target": "ops@example.com", "payload": {"subject": "Hi", "body": "Body"}})
    assert res_unbound_ws.status == "failed"
    assert res_unbound_ws.detail["state"] == "workspace_sender_not_allowed"

    # Slack DM approval cannot dispatch live emails (blocked in BOTH slack_approvals and EmailPublishAdapter).
    monkeypatch.setenv("EMAIL_RESEND_API_KEY", SYNTH_EMAIL_CRED)
    monkeypatch.setenv("EMAIL_WORKSPACE_SENDERS", json.dumps({"ws_alpha": "team@example.com"}))
    assert sa.is_web_only_action_type("email") is True
    res_slack_blocked = await EmailPublishAdapter(env_getter=lambda: live_email_env).execute(
        {"id": "e3b", "organization_id": "ws_alpha", "decided_by": "slack:U123", "target": "ops@example.com", "payload": {"subject": "Weekly", "body": "Body"}}
    )
    assert res_slack_blocked.status == "failed"
    assert res_slack_blocked.detail["state"] == "web_approval_required"

    # Domain restriction blocks non-allowlisted domain AND empty allowed_recipient_domains: [] blocks all domains!
    res_blocked = await EmailPublishAdapter(env_getter=lambda: live_email_env).execute({"id": "e4", "organization_id": "ws_alpha", "decided_by": "u-owner", "target": "other@blocked.invalid", "payload": {"subject": "Hi", "body": "Hello"}})
    assert res_blocked.status == "failed"
    assert res_blocked.detail["state"] == "recipient_domain_blocked"

    empty_dom_env = {
        "EMAIL_RESEND_API_KEY": SYNTH_EMAIL_CRED,
        "EMAIL_WORKSPACE_SENDERS": json.dumps({"ws_alpha": {"from": "team@example.com", "allowed_recipient_domains": []}}),
        "EMAIL_DRY_RUN": "false",
    }
    res_empty_dom = await EmailPublishAdapter(env_getter=lambda: empty_dom_env).execute({"id": "e4b", "organization_id": "ws_alpha", "decided_by": "u-owner", "target": "ops@example.com", "payload": {"subject": "Hi", "body": "Hello"}})
    assert res_empty_dom.status == "failed"
    assert res_empty_dom.detail["state"] == "recipient_domain_blocked"

    bad_dom_env = {
        "EMAIL_RESEND_API_KEY": SYNTH_EMAIL_CRED,
        "EMAIL_WORKSPACE_SENDERS": json.dumps({"ws_alpha": {"from": "team@example.com", "allowed_recipient_domains": "example.com"}}),
        "EMAIL_DRY_RUN": "false",
    }
    res_bad_dom = await EmailPublishAdapter(env_getter=lambda: bad_dom_env).execute({"id": "e4c", "organization_id": "ws_alpha", "decided_by": "u-owner", "target": "ops@example.com", "payload": {"subject": "Hi", "body": "Hello"}})
    assert res_bad_dom.status == "failed"
    assert res_bad_dom.detail["state"] == "config_error"

    # 2. Cloudflare Pages preview: blocks arbitrary/custom production branches and subpaths, allows standalone root preview on 'momo-preview*'.
    with pytest.raises(InvalidPayloadError, match="momo-preview"):
        validate_site_preview_payload("demo-hub", {"html": "<html><body>Hello world</body></html>", "branch": "main"})
    with pytest.raises(InvalidPayloadError, match="momo-preview"):
        validate_site_preview_payload("demo-hub", {"html": "<html><body>Hello world</body></html>", "branch": "release"})
    with pytest.raises(InvalidPayloadError, match="single-page root preview"):
        validate_site_preview_payload("demo-hub", {"html": "<html><body>Hello world</body></html>", "page_path": "spring"})

    def _cf_ok(req: httpx.Request) -> httpx.Response:
        if req.method == "GET" and req.url.path.endswith("/pages/projects/demo-hub"):
            return httpx.Response(200, json={"success": True, "result": {"name": "demo-hub", "production_branch": "release"}})
        return httpx.Response(200, json={"success": True, "result": {"id": "dep-1", "url": "https://momo-preview.demo-hub.pages.dev"}})

    cf_env = {
        "CF_ACCOUNT_ID": "acct-1",
        "CF_API_TOKEN": SYNTH_CF_CRED,
        "CF_PAGES_DRY_RUN": "false",
        "CF_PAGES_WORKSPACE_PROJECTS": json.dumps({"ws_alpha": ["demo-hub"]}),
    }
    cf_res = await SitePreviewDeployAdapter(env_getter=lambda: cf_env, transport=httpx.MockTransport(_cf_ok)).execute(
        {"id": "s1", "organization_id": "ws_alpha", "target": "demo-hub", "payload": {"html": "<html><body>Acme preview page</body></html>"}}
    )
    assert cf_res.status == "executed"
    assert cf_res.detail["branch"] == "momo-preview"
    assert cf_res.detail["preview_url"] == "https://momo-preview.demo-hub.pages.dev"

    # Even when workspace binding omits production_branch, live GET check blocks if project's production_branch == 'momo-preview'!
    def _cf_prod_is_preview(req: httpx.Request) -> httpx.Response:
        assert req.method == "GET"
        return httpx.Response(200, json={"success": True, "result": {"name": "demo-hub", "production_branch": "momo-preview"}})

    cf_prod_blocked = await SitePreviewDeployAdapter(env_getter=lambda: cf_env, transport=httpx.MockTransport(_cf_prod_is_preview)).execute(
        {"id": "s1b", "organization_id": "ws_alpha", "target": "demo-hub", "payload": {"html": "<html><body>Acme preview page</body></html>"}}
    )
    assert cf_prod_blocked.status == "failed"
    assert cf_prod_blocked.detail["state"] == "production_branch_blocked"

    # Operator binding with an invalid non-preview preview_branch is rejected even when payload omits branch!
    bad_cf_env = {
        "CF_ACCOUNT_ID": "acct-1",
        "CF_API_TOKEN": SYNTH_CF_CRED,
        "CF_PAGES_DRY_RUN": "false",
        "CF_PAGES_WORKSPACE_PROJECTS": json.dumps({"ws_alpha": [{"project": "demo-hub", "preview_branch": "production"}]}),
    }
    bad_cf_res = await SitePreviewDeployAdapter(env_getter=lambda: bad_cf_env).execute({"id": "s2", "organization_id": "ws_alpha", "target": "demo-hub", "payload": {"html": "<html><body>Bad binding test</body></html>"}})
    assert bad_cf_res.status == "failed"
    assert bad_cf_res.detail["state"] == "invalid_preview_branch"

    # 3. WordPress draft adapter: refuses live publish status, creates draft cleanly.
    with pytest.raises(InvalidPayloadError, match="never auto-publish"):
        validate_wordpress_draft_payload("https://acme.example.com", {"title": "Post", "content": "<p>Body</p>", "status": "publish"})
    with pytest.raises(InvalidPayloadError, match="query parameters or fragments"):
        validate_wordpress_draft_payload("https://acme.example.com/?p=1", {"title": "Post", "content": "<p>Body</p>"})
    with pytest.raises(InvalidPayloadError, match="query parameters or fragments"):
        validate_wordpress_draft_payload("https://acme.example.com/#top", {"title": "Post", "content": "<p>Body</p>"})

    def _wp_ok(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode())
        assert body["status"] == "draft"
        return httpx.Response(201, json={"id": 42, "status": "draft", "link": "https://acme.example.com/?p=42"})

    wp_env = {
        "WP_DRY_RUN": "false",
        "WP_WORKSPACE_SITES": json.dumps({"ws_alpha": {"site_url": "https://acme.example.com", "username": "editor", "app_password": SYNTH_WP_CRED}}),
    }
    wp_res = await WordPressDraftAdapter(env_getter=lambda: wp_env, transport=httpx.MockTransport(_wp_ok)).execute(
        {"id": "w1", "organization_id": "ws_alpha", "target": "https://acme.example.com", "payload": {"title": "Spring guide", "content": "<p>Tips</p>"}}
    )
    assert wp_res.status == "executed"
    assert wp_res.detail["post_id"] == 42

    # Missing or non-draft WordPress status MUST be treated as outcome_unknown (never draft_created).
    wp_no_status = await WordPressDraftAdapter(
        env_getter=lambda: wp_env,
        transport=httpx.MockTransport(lambda _req: httpx.Response(201, json={"id": 43, "link": "https://acme.example.com/?p=43"})),
    ).execute({"id": "w2", "organization_id": "ws_alpha", "target": "https://acme.example.com", "payload": {"title": "Spring guide", "content": "<p>Tips</p>"}})
    assert wp_no_status.status == "approved"
    assert wp_no_status.detail["state"] == "outcome_unknown"

    # 4. Google Ads draft adapter: enforces PAUSED status, 30-char headlines, budget cap, and workspace binding.
    ads_env = {"GOOGLE_ADS_WORKSPACE_CUSTOMERS": json.dumps({"ws_alpha": ["123-456-7890"]}), "GOOGLE_ADS_MAX_DAILY_BUDGET_USD": "100"}
    ads_adapter = GoogleAdsDraftAdapter(env_getter=lambda: ads_env)
    bad_enabled = await ads_adapter.execute({"id": "a1", "organization_id": "ws_alpha", "target": "123-456-7890", "payload": {"status": "ENABLED", "daily_budget_usd": 50}})
    assert bad_enabled.status == "failed"
    bad_headline = await ads_adapter.execute({"id": "a2", "organization_id": "ws_alpha", "target": "123-456-7890", "payload": {"headlines": ["This headline is definitely way longer than thirty chars"]}})
    assert bad_headline.status == "failed"
    ok_ads = await ads_adapter.execute({"id": "a3", "organization_id": "ws_alpha", "target": "123-456-7890", "payload": {"campaign_name": "Philly AI", "daily_budget_usd": 50, "headlines": ["Local AI Marketing"]}})
    assert ok_ads.status == "approved"
    assert ok_ads.detail["state"] == "ready_to_send"
    assert ok_ads.detail["policy_validated"] is True
    assert ok_ads.detail["status"] == "PAUSED"

    # Legacy descriptive ad_change target preserves manual ready_to_send workflow even when GOOGLE_ADS_WORKSPACE_CUSTOMERS is set.
    legacy_ads = await ads_adapter.execute({"id": "a4", "organization_id": "ws_alpha", "target": "Search - Brand Campaign", "payload": {"action": "adjust_bid"}})
    assert legacy_ads.status == "approved"
    assert legacy_ads.detail["state"] == "ready_to_send"


@pytest.fixture
def _umask_022():
    """The outputs walk rejects group-writable ancestors; don't depend on the runner's umask."""
    old = os.umask(0o022)
    try:
        yield
    finally:
        os.umask(old)


@async_test
@pytest.mark.usefixtures("_umask_022")
async def test_generate_image_tool_durable_quota_png_suffix_and_unique_files(monkeypatch, tmp_path):
    # Long filename truncates stem BEFORE appending .png so suffix is never lost.
    long_name = _sanitize_filename("a" * 130 + ".png")
    assert long_name.endswith(".png")
    assert len(long_name) == 96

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

    # Durable SQL quota shared across sessions/restarts.
    db_path = tmp_path / "quota.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    sf = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("deerflow.persistence.engine.get_session_factory", lambda: sf)
    monkeypatch.setenv("OPENAI_IMAGE_API_KEY", SYNTH_IMG_CRED)
    monkeypatch.setenv("MOMO_IMAGE_DAILY_LIMIT", "2")
    outputs_seq = iter([png_stub_1, png_stub_2])
    monkeypatch.setattr("deerflow.tools.builtins.image_gen_tool._generate_png_bytes", lambda **kw: _async_val(next(outputs_seq)))

    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path / "df-home"))
    from deerflow.config.paths import get_paths

    out_dir = get_paths().sandbox_outputs_dir("thread-img-1", user_id="s-img")
    out_dir.mkdir(parents=True, exist_ok=True)
    tok_u = set_current_user(SimpleNamespace(id="u-img", system_role="user"))
    tok_s = set_storage_context(WorkspaceStorageContext(actor_user_id="u-img", storage_user_id="s-img", organization_id="ws_img_1"))
    try:
        rt = SimpleNamespace(context={"user_id": "u-img", "thread_id": "thread-img-1"}, state={"thread_data": {"outputs_path": str(out_dir)}})
        first = json.loads(await generate_image.coroutine(runtime=rt, prompt="Modern editorial graphic for GBP post", filename="creative.png"))
        assert first["ok"] is True
        assert first["virtual_path"] == "/mnt/user-data/outputs/creative.png"
        assert (out_dir / "creative.png").read_bytes() == png_stub_1

        # Second call with same filename allocates creative-2.png without overwriting creative.png!
        second = json.loads(await generate_image.coroutine(runtime=rt, prompt="Second editorial graphic for GBP post", filename="creative.png"))
        assert second["ok"] is True
        assert second["virtual_path"] == "/mnt/user-data/outputs/creative-2.png"
        assert (out_dir / "creative.png").read_bytes() == png_stub_1
        assert (out_dir / "creative-2.png").read_bytes() == png_stub_2

        # Third call hits durable daily limit (2/day) even against a brand-new engine session (simulating worker restart)!
        engine_restarted = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
        sf_restarted = async_sessionmaker(engine_restarted, expire_on_commit=False)
        monkeypatch.setattr("deerflow.persistence.engine.get_session_factory", lambda: sf_restarted)
        try:
            third = json.loads(await generate_image.coroutine(runtime=rt, prompt="Third graphic exceeding quota", filename="creative.png"))
            assert third["ok"] is False
            assert "daily image generation limit" in third["error"]

            # Concurrent SQLite reservations (6 racing callers, limit=2) must allow EXACTLY 2!
            import asyncio

            from deerflow.tools.builtins.image_gen_tool import _reserve_quota_durable

            race_results = await asyncio.gather(*[_reserve_quota_durable("ws_img_race", 2, {}) for _ in range(6)])
            assert sum(1 for ok, _used, _day in race_results if ok) == 2

            # Timeout (outcome unknown) MUST NOT refund quota so repeated timeouts cannot exceed daily cost cap.
            monkeypatch.setenv("MOMO_IMAGE_DAILY_LIMIT", "1")

            async def _boom_timeout(**_kw):
                raise RuntimeError("Image generation request timed out (outcome unknown; quota reservation retained)")

            monkeypatch.setattr("deerflow.tools.builtins.image_gen_tool._generate_png_bytes", _boom_timeout)
            reset_storage_context(tok_s)
            tok_s = set_storage_context(WorkspaceStorageContext(actor_user_id="u-img", storage_user_id="s-img", organization_id="ws_img_timeout"))
            t1 = json.loads(await generate_image.coroutine(runtime=rt, prompt="Timeout test image generation", filename="t1.png"))
            assert t1["ok"] is False
            t2 = json.loads(await generate_image.coroutine(runtime=rt, prompt="Second attempt after timeout", filename="t2.png"))
            assert t2["ok"] is False
            assert "daily image generation limit" in t2["error"]
        finally:
            await engine_restarted.dispose()

        # Without SQL persistence, distinct thread output dirs in the SAME workspace still share ONE quota file!
        monkeypatch.setattr("deerflow.persistence.engine.get_session_factory", lambda: None)
        monkeypatch.setenv("MOMO_IMAGE_QUOTA_PATH", str(tmp_path / "shared-quota.json"))
        monkeypatch.setenv("MOMO_IMAGE_DAILY_LIMIT", "1")
        monkeypatch.setattr("deerflow.tools.builtins.image_gen_tool._generate_png_bytes", lambda **kw: _async_val(png_stub_1))
        thread_a_out = get_paths().sandbox_outputs_dir("thread-a", user_id="s-img")
        thread_b_out = get_paths().sandbox_outputs_dir("thread-b", user_id="s-img")
        thread_a_out.mkdir(parents=True, exist_ok=True)
        thread_b_out.mkdir(parents=True, exist_ok=True)
        rt_a = SimpleNamespace(context={"user_id": "u-img", "thread_id": "thread-a"}, state={"thread_data": {"outputs_path": str(thread_a_out)}})
        rt_b = SimpleNamespace(context={"user_id": "u-img", "thread_id": "thread-b"}, state={"thread_data": {"outputs_path": str(thread_b_out)}})
        res_a = json.loads(await generate_image.coroutine(runtime=rt_a, prompt="Thread A image generation", filename="a.png"))
        assert res_a["ok"] is True
        res_b = json.loads(await generate_image.coroutine(runtime=rt_b, prompt="Thread B image generation", filename="b.png"))
        assert res_b["ok"] is False
        assert "daily image generation limit" in res_b["error"]
    finally:
        reset_storage_context(tok_s)
        reset_current_user(tok_u)
        await engine.dispose()


async def _async_val(val):
    return val
