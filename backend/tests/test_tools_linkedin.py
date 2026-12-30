"""Comprehensive tests for Tools Hub store, LinkedIn Dev + Outreach engine, and /api/tools/* router."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

os.environ.setdefault("AUTH_JWT_SECRET", "test-secret-key-tools-hub-linkedin-min-32-chars")

from app.gateway.auth_disabled import AUTH_SOURCE_PAT  # noqa: E402
from app.gateway.auth_middleware import AuthMiddleware  # noqa: E402
from app.gateway.authz import AuthorizationConfig  # noqa: E402
from app.gateway.routers import tools as tools_router  # noqa: E402
from app.gateway.tools_hub.linkedin_engine import (  # noqa: E402
    CONNECTION_REQUEST_MAX_CHARS,
    LINKEDIN_API_VERSION,
    LINKEDIN_RESTLI_PROTOCOL_VERSION,
    WE_CONNECT_SEAT_PRICE_USD,
    LinkedInEngine,
)
from app.gateway.tools_hub.store import (  # noqa: E402
    ToolsError,
    ToolsHubStore,
    compute_owner_scope,
    get_tools_store,
    reset_tools_store_for_tests,
)
from deerflow.persistence.organizations.identity import private_organization_id  # noqa: E402


def _make_store(tmp_path: Path, key: str = "unit-test-cipher-key-32-bytes-long") -> ToolsHubStore:
    return ToolsHubStore(db_path=tmp_path / "tools_hub.sqlite3", cipher_key=key)


def _mock_linkedin_transport(recorded_requests: list[httpx.Request] | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if recorded_requests is not None:
            recorded_requests.append(request)
        url = str(request.url)
        if url == "https://www.linkedin.com/oauth/v2/accessToken":
            body = parse_qs(request.content.decode("utf-8"))
            if body.get("code") == ["bad-code"]:
                return httpx.Response(400, json={"error": "invalid_grant"})
            if "code_verifier" in body:
                # LinkedIn rejects PKCE code_verifier on confidential client_secret apps with 401
                return httpx.Response(401, json={"error": "invalid_client"})
            return httpx.Response(
                200,
                json={
                    "access_token": "li-access-token-secret-9876",
                    "refresh_token": "li-refresh-token-secret-5432",
                    "expires_in": 5184000,
                    "scope": "email,openid,profile,w_member_social",
                },
            )
        if url == "https://api.linkedin.com/v2/userinfo":
            auth_header = request.headers.get("authorization", "")
            if "revoked-token" in auth_header:
                return httpx.Response(401, json={"message": "Unauthorized"})
            return httpx.Response(
                200,
                json={
                    "sub": "abc123member",
                    "name": "Jordan Rivera",
                    "email": "jordan@momentumai.test",
                    "picture": "https://media.licdn.com/avatar.jpg",
                },
            )
        if url == "https://api.linkedin.com/rest/posts":
            assert request.headers.get("Linkedin-Version") == LINKEDIN_API_VERSION
            assert request.headers.get("X-Restli-Protocol-Version") == LINKEDIN_RESTLI_PROTOCOL_VERSION
            return httpx.Response(
                201,
                headers={"x-restli-id": "urn:li:share:778899001122"},
                json={"id": "urn:li:share:778899001122"},
            )
        return httpx.Response(404, json={"error": "unexpected_url", "url": url})

    return httpx.MockTransport(handler)


# ---------------------------------------------------------------------------
# 1. Encrypted Secret Vault & Store Invariants (U2 & U3)
# ---------------------------------------------------------------------------


def test_store_encrypts_secrets_with_fernet_and_never_writes_plaintext(tmp_path: Path):
    db_file = tmp_path / "vault.sqlite3"
    store = ToolsHubStore(db_path=db_file, cipher_key="cipher-secret-alpha")
    owner = compute_owner_scope("user-a", "org-a", "user-a")
    secret_value = "li_secret_super_sensitive_998877"

    store.set_secret(owner, "linkedin", "client_secret", secret_value)
    assert store.get_secret(owner, "linkedin", "client_secret") == secret_value
    assert store.mask_secret(secret_value) == "••••8877"
    assert store.mask_secret("abc") == "••••"
    assert store.mask_secret("") is None
    assert store.mask_secret(None) is None

    raw_bytes = db_file.read_bytes()
    assert secret_value.encode("utf-8") not in raw_bytes

    # Decrypting with a different cipher key fails cleanly with ToolsError
    wrong_store = ToolsHubStore(db_path=db_file, cipher_key="cipher-secret-wrong")
    with pytest.raises(ToolsError) as exc_info:
        wrong_store.get_secret(owner, "linkedin", "client_secret")
    assert exc_info.value.code == "secret_decrypt_failed"
    assert exc_info.value.status_code == 500


def test_store_local_key_file_fallback_and_singleton_reset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("TOOLS_HUB_CIPHER_KEY", raising=False)
    monkeypatch.delenv("AUTH_JWT_SECRET", raising=False)
    db_file = tmp_path / "fallback.sqlite3"
    monkeypatch.setenv("TOOLS_HUB_DB_PATH", str(db_file))
    reset_tools_store_for_tests()

    sample_token = "-".join(["demo", "token", "value"])
    store = get_tools_store()
    store.set_secret("owner-1", "linkedin", "access_token", sample_token)
    assert store.get_secret("owner-1", "linkedin", "access_token") == sample_token

    key_file = tmp_path / ".tools_hub.key"
    assert key_file.exists()
    assert (key_file.stat().st_mode & 0o777) == 0o600

    # Reloading singleton after reset reads the persisted local key file seamlessly
    reset_tools_store_for_tests()
    reloaded = get_tools_store()
    assert reloaded.get_secret("owner-1", "linkedin", "access_token") == sample_token
    reset_tools_store_for_tests()


def test_owner_scope_hash_is_strict_and_distinct():
    s1 = compute_owner_scope("u1", "org-1", "u1")
    s2 = compute_owner_scope("u2", "org-1", "u2")
    s3 = compute_owner_scope("u1", "org-2", "u1")
    assert len(s1) == 64
    assert len({s1, s2, s3}) == 3


# ---------------------------------------------------------------------------
# 2. LinkedIn Developer API v2 OAuth PKCE, Verify, and UGC Post Publisher
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_linkedin_oauth_pkce_verify_publish_and_disconnect(tmp_path: Path):
    store = _make_store(tmp_path)
    recorded: list[httpx.Request] = []
    async with httpx.AsyncClient(transport=_mock_linkedin_transport(recorded)) as client:
        engine = LinkedInEngine(store, http_client=client)
        owner = compute_owner_scope("user-1", "org-1", "user-1")
        other_owner = compute_owner_scope("user-2", "org-2", "user-2")
        base_url = "https://momobot.needmomentum.com"

        # Configure LinkedIn Developer App + We-Connect savings calc
        status = engine.update_config(
            owner,
            {
                "client_id": "86clientid123",
                "client_secret": "WPL_AP1.secretvalue4321",
                "daily_cap": 25,
                "seats_replaced": 4,
                "quiet_hours_start": 21,
                "quiet_hours_end": 7,
            },
            base_url,
        )
        assert status["configured"] is True
        assert status["connected"] is False
        assert status["client_secret_masked"] == "••••4321"
        assert "WPL_AP1.secretvalue4321" not in json.dumps(status)
        assert status["redirect_uri"] == "https://momobot.needmomentum.com/api/tools/linkedin/callback"
        assert status["monthly_savings_usd"] == 4 * WE_CONNECT_SEAT_PRICE_USD
        assert status["we_connect_monthly_savings_usd"] == 316
        assert status["we_connect_annual_savings_usd"] == 3792

        # Start confidential-client OAuth 2.0 flow (no PKCE params; LinkedIn returns 401 with PKCE + client_secret)
        oauth_start = engine.start_oauth(owner, base_url)
        parsed = urlparse(oauth_start["authorization_url"])
        assert parsed.scheme == "https"
        assert parsed.netloc == "www.linkedin.com"
        assert parsed.path == "/oauth/v2/authorization"
        qs = parse_qs(parsed.query)
        assert qs["client_id"] == ["86clientid123"]
        assert "code_challenge" not in qs
        assert "code_challenge_method" not in qs
        assert len(qs["state"][0]) >= 32
        state = oauth_start["state"]

        # Cross-user state hijack must be rejected with 403
        with pytest.raises(ToolsError) as cross_err:
            await engine.handle_callback(other_owner, code="auth-code-1", state=state)
        assert cross_err.value.status_code == 403

        # Legitimate owner completes callback (verifying no code_verifier sent and comma scopes normalized)
        cb = await engine.handle_callback(owner, code="auth-code-1", state=state)
        assert cb["connected"] is True
        assert cb["access_token_masked"] == "••••9876"
        assert "li-access-token-secret-9876" not in json.dumps(cb)
        assert cb["profile"]["person_urn"] == "urn:li:person:abc123member"
        assert cb["profile"]["granted_scope"] == "email openid profile w_member_social"
        token_req = next(r for r in recorded if str(r.url) == "https://www.linkedin.com/oauth/v2/accessToken")
        token_form = parse_qs(token_req.content.decode("utf-8"))
        assert "code_verifier" not in token_form
        assert token_form["client_id"] == ["86clientid123"]
        assert token_form["client_secret"] == ["WPL_AP1.secretvalue4321"]

        # Single-use state replay must be rejected
        with pytest.raises(ToolsError) as replay_err:
            await engine.handle_callback(owner, code="auth-code-1", state=state)
        assert replay_err.value.code == "oauth_state_used"

        # Verify connection
        verified = await engine.verify_connection(owner, base_url)
        assert verified["verified"] is True
        assert verified["connected"] is True
        assert verified["member_urn"] == "urn:li:person:abc123member"
        assert verified["profile_name"] == "Jordan Rivera"

        # Dry-run post makes zero network requests
        before_count = len(recorded)
        dry = await engine.publish_post(owner, "Shipping practical AI systems.", visibility="PUBLIC", dry_run=True)
        assert dry["dry_run"] is True
        assert dry["published"] is False
        assert dry["payload"]["author"] == "urn:li:person:abc123member"
        assert len(recorded) == before_count

        # Live publish hits /rest/posts with exact LinkedIn version headers
        pub = await engine.publish_post(owner, "Shipping practical AI systems.", visibility="PUBLIC", dry_run=False)
        assert pub["published"] is True
        assert pub["post_urn"] == "urn:li:share:778899001122"

        # A 2xx without a post id is not a confirmed post, so nothing may call it published.
        no_id = httpx.MockTransport(lambda _request: httpx.Response(201, json={}))
        async with httpx.AsyncClient(transport=no_id) as quiet:
            unconfirmed = await LinkedInEngine(store, http_client=quiet).publish_post(owner, "Shipping practical AI systems.", visibility="PUBLIC", dry_run=False)
        assert (unconfirmed["published"], unconfirmed["published_at"], unconfirmed["post_urn"]) == (False, None, None)

        # Post > 3000 chars rejected
        with pytest.raises(ToolsError) as over_err:
            await engine.publish_post(owner, "x" * 3001, visibility="PUBLIC", dry_run=False)
        assert over_err.value.status_code == 422
        assert over_err.value.code == "post_over_char_limit"

        # Disconnect clears tokens and profile
        disc = engine.disconnect(owner)
        assert disc["disconnected"] is True
        after_status = engine.get_status(owner, base_url)
        assert after_status["connected"] is False
        assert after_status["access_token_masked"] is None


@pytest.mark.asyncio
async def test_linkedin_expired_oauth_state_rejected(tmp_path: Path):
    store = _make_store(tmp_path)
    async with httpx.AsyncClient(transport=_mock_linkedin_transport()) as client:
        engine = LinkedInEngine(store, http_client=client)
        owner = compute_owner_scope("u-exp", "org-exp", "u-exp")
        engine.update_config(owner, {"client_id": "cid", "client_secret": "csec"}, "https://example.test")
        started = engine.start_oauth(owner, "https://example.test")

        expired_iso = (datetime.now(UTC) - timedelta(minutes=5)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        with store.connect() as conn:
            conn.execute(
                "UPDATE linkedin_oauth_states SET expires_at = ? WHERE state = ?",
                (expired_iso, started["state"]),
            )

        with pytest.raises(ToolsError) as exc_info:
            await engine.handle_callback(owner, code="code-1", state=started["state"])
        assert exc_info.value.code == "oauth_state_expired"


def test_linkedin_config_and_step_validation_limits(tmp_path: Path):
    store = _make_store(tmp_path)
    engine = LinkedInEngine(store)
    owner = compute_owner_scope("u-val", "org-val", "u-val")

    for bad_cap in (0, 51, -5, True, float("nan"), float("inf")):
        with pytest.raises(ToolsError) as err:
            engine.update_config(owner, {"daily_cap": bad_cap}, "https://example.test")
        assert err.value.status_code == 422

    for bad_delay in (-1, 91, True, float("inf"), 1.5):
        with pytest.raises(ToolsError) as err:
            engine.create_campaign(
                owner,
                {
                    "name": "Bad Delay Campaign",
                    "daily_cap": 20,
                    "steps": [{"step_order": 1, "action_type": "connection_request", "delay_days": bad_delay, "template": "Hi"}],
                },
            )
        assert err.value.status_code == 422

    with pytest.raises(ToolsError) as err:
        engine.create_campaign(
            owner,
            {
                "name": "Bad Workflow ID",
                "daily_cap": 20,
                "steps": [
                    {
                        "step_order": 1,
                        "action_type": "ghl_workflow",
                        "delay_days": 1,
                        "template": "",
                        "ghl_workflow_id": "../evil?x=1",
                    }
                ],
            },
        )
    assert err.value.status_code == 422


# ---------------------------------------------------------------------------
# 3. Renderer, Deterministic Spintax, CSV/JSON Deduplication, and U5 Invariants
# ---------------------------------------------------------------------------


def test_render_preview_placeholders_and_deterministic_spintax(tmp_path: Path):
    engine = LinkedInEngine(_make_store(tmp_path))
    template = "{{Hi|Hey|Hello}} {first_name|there}, saw your work at {company|your company} in {city}, {state}."
    prospect = {
        "id": "prs_1",
        "first_name": "Alex",
        "company": "Apex Plumbing",
        "city": "Philadelphia",
        "state": "PA",
    }

    r1 = engine.render_preview("connection_request", template, prospect)
    r2 = engine.render_preview("connection_request", template, prospect)
    assert r1["rendered"] == r2["rendered"]
    assert r1["rendered"] == r1["rendered_text"]
    assert r1["rendered"].endswith("Alex, saw your work at Apex Plumbing in Philadelphia, PA.")
    assert r1["within_limit"] is True
    assert r1["char_limit"] == CONNECTION_REQUEST_MAX_CHARS

    # Fallback when first_name is blank
    r_fallback = engine.render_preview("connection_request", "Hello {first_name|there}!", {"id": "prs_blank"})
    assert r_fallback["rendered"] == "Hello there!"

    # Over 300-char connection request flagged
    long_res = engine.render_preview("connection_request", "A" * 305, prospect)
    assert long_res["within_limit"] is False
    assert long_res["over_limit"] is True
    assert long_res["reason"] == "over_char_limit"


def test_csv_and_json_prospect_import_deduplication(tmp_path: Path):
    engine = LinkedInEngine(_make_store(tmp_path))
    owner = compute_owner_scope("u-csv", "org-csv", "u-csv")
    cmp = engine.create_campaign(
        owner,
        {
            "name": "Philly Founders",
            "daily_cap": 20,
            "steps": [{"step_order": 1, "action_type": "connection_request", "delay_days": 0, "template": "Hi {first_name|there}"}],
        },
    )

    csv_text = (
        "first_name,last_name,email,company,title,city,state,linkedin_url\n"
        "Dana,Park,DANA@Example.com,Keystone Solar,Founder,Philadelphia,PA,https://linkedin.com/in/danapark/?trk=abc\n"
        "Dana Dup,Park,dana@example.com,Keystone Solar,Founder,Philadelphia,PA,https://www.linkedin.com/in/different\n"
        "Sam,Lee,sam@acme.io,Acme Ops,VP Sales,Austin,TX,http://www.linkedin.com/in/samlee/\n"
    )
    res1 = engine.import_prospects(
        owner,
        cmp["id"],
        csv_text=csv_text,
        prospects=[
            {
                "first_name": "Sam Dup",
                "email": "other@acme.io",
                "linkedin_url": "https://www.linkedin.com/in/samlee?lipi=xyz",
            }
        ],
    )
    assert res1["imported"] == 2
    assert res1["duplicates_skipped"] == 2
    assert res1["total_prospects"] == 2

    # Second import with already-existing URL skips duplicates cleanly
    res2 = engine.import_prospects(
        owner,
        cmp["id"],
        prospects=[
            {
                "first_name": "Dana Again",
                "linkedin_url": "https://www.linkedin.com/in/danapark",
            },
            {
                "first_name": "Morgan",
                "last_name": "Cole",
                "email": "morgan@cole.co",
                "linkedin_url": "https://www.linkedin.com/in/morgancole",
            },
        ],
    )
    assert res2["imported"] == 1
    assert res2["duplicates_skipped"] == 1
    assert res2["total_prospects"] == 3


def test_u5_invariants_over_char_limit_revision_dedup_suppression_and_reconciliation(tmp_path: Path):
    engine = LinkedInEngine(_make_store(tmp_path))
    owner = compute_owner_scope("u-u5", "org-u5", "u-u5")

    # 1. Create campaign with connection_request note that exceeds 300 chars for one long company name
    cmp = engine.create_campaign(
        owner,
        {
            "name": "U5 Hardening",
            "daily_cap": 10,
            "steps": [
                {
                    "step_order": 1,
                    "action_type": "connection_request",
                    "delay_days": 0,
                    "template": "Hi {first_name|there}, I noticed {company} is scaling fast. " + ("x" * 220),
                },
                {
                    "step_order": 2,
                    "action_type": "follow_up_dm",
                    "delay_days": 3,
                    "template": "Following up, {first_name|there}!",
                },
            ],
        },
    )
    imported = engine.import_prospects(
        owner,
        cmp["id"],
        prospects=[
            {"first_name": "Short", "company": "Acme", "linkedin_url": "https://www.linkedin.com/in/short"},
            {
                "first_name": "LongName",
                "company": "Extraordinarily Long Regional Commercial Logistics And Industrial Services Corporation LLC",
                "linkedin_url": "https://www.linkedin.com/in/longname",
            },
            {"first_name": "OptOut", "company": "Beta", "linkedin_url": "https://www.linkedin.com/in/optout"},
            {"first_name": "Unknown", "company": "Gamma", "linkedin_url": "https://www.linkedin.com/in/unknown"},
        ],
    )
    assert imported["imported"] == 4

    # Stage step 1: LongName must be HELD with reason="over_char_limit" and NEVER staged/truncated
    stage1 = engine.stage_campaign(owner, cmp["id"], step_order=1)
    assert stage1["staged"] == 3
    assert stage1["held"] == 1
    assert stage1["held_items"][0]["reason"] == "over_char_limit"
    assert stage1["held_items"][0]["char_count"] > CONNECTION_REQUEST_MAX_CHARS
    for intent in stage1["intents"]:
        assert intent["char_count"] <= CONNECTION_REQUEST_MAX_CHARS
        assert intent["prospect_first_name"] != "LongName"

    # Re-staging immediately must NOT duplicate active intents (<= 1 active per campaign/prospect/step)
    stage_dup = engine.stage_campaign(owner, cmp["id"], step_order=1)
    assert stage_dup["staged"] == 0

    # 2. Editing steps bumps revision and supersedes prior staged intents
    updated = engine.update_campaign(
        owner,
        cmp["id"],
        {
            "steps": [
                {
                    "step_order": 1,
                    "action_type": "connection_request",
                    "delay_days": 0,
                    "template": "{{Hi|Hey}} {first_name|there}, quick note for {company}.",
                },
                {
                    "step_order": 2,
                    "action_type": "follow_up_dm",
                    "delay_days": 2,
                    "template": "Checking in, {first_name|there}.",
                },
            ]
        },
    )
    assert updated["revision"] == 2
    assert updated["superseded_intents"] == 3
    superseded = engine.list_intents(owner, campaign_id=cmp["id"], status="superseded")
    assert len(superseded) == 3

    # Re-stage on revision 2 (now LongName fits <= 300 chars and all 4 stage cleanly)
    stage2 = engine.stage_campaign(owner, cmp["id"], step_order=1)
    assert stage2["staged"] == 4
    assert stage2["revision"] == 2
    by_name = {i["prospect_first_name"]: i for i in stage2["intents"]}

    # 3. `accepted` MUST be rejected on an unsent connection request
    short_intent = by_name["Short"]
    with pytest.raises(ToolsError) as acc_err:
        engine.record_outcome(owner, short_intent["id"], "accepted")
    assert acc_err.value.code == "accepted_requires_sent"
    assert acc_err.value.status_code == 409

    # Mark sent -> accepted -> replied -> late sent & late accepted NEVER clear suppression
    engine.record_outcome(owner, short_intent["id"], "sent")
    acc_ok = engine.record_outcome(owner, short_intent["id"], "accepted")
    assert acc_ok["status"] == "accepted"

    replied = engine.record_outcome(owner, short_intent["id"], "replied", evidence="Interested next Tuesday")
    assert replied["prospect"]["suppressed"] is True
    assert replied["prospect"]["suppression_reason"] == "replied"

    late_sent = engine.record_outcome(owner, short_intent["id"], "sent", evidence="late webhook")
    assert late_sent["prospect"]["suppressed"] is True
    assert late_sent["prospect"]["status"] == "replied"

    late_acc = engine.record_outcome(owner, short_intent["id"], "accepted", evidence="late webhook")
    assert late_acc["prospect"]["suppressed"] is True
    assert late_acc["prospect"]["status"] == "replied"

    # Opted out also permanently suppresses even after late sent
    optout_intent = by_name["OptOut"]
    opted = engine.record_outcome(owner, optout_intent["id"], "opted_out", evidence="Please remove me")
    assert opted["prospect"]["suppressed"] is True
    late_opt_sent = engine.record_outcome(owner, optout_intent["id"], "sent")
    assert late_opt_sent["prospect"]["suppressed"] is True
    assert late_opt_sent["prospect"]["status"] == "opted_out"

    # Staging step 2 permanently skips BOTH Short (replied) and OptOut (opted_out)
    step2_stage = engine.stage_campaign(owner, cmp["id"], step_order=2)
    staged_names_s2 = {i["prospect_first_name"] for i in step2_stage["intents"]}
    assert "Short" not in staged_names_s2
    assert "OptOut" not in staged_names_s2
    assert step2_stage["suppressed"] == 2

    # 4. `delivery_unknown` blocks retry until explicitly reconciled to `sent` or `not_sent`
    unknown_intent = by_name["Unknown"]
    engine.record_outcome(owner, unknown_intent["id"], "delivery_unknown", evidence="network timeout")

    # Trying to jump directly to approved/accepted/replied fails while delivery_unknown
    with pytest.raises(ToolsError) as unk_err:
        engine.record_outcome(owner, unknown_intent["id"], "approved")
    assert unk_err.value.code == "delivery_unknown_reconciliation_required"
    assert unk_err.value.status_code == 409

    # Staging while delivery_unknown holds the prospect instead of retrying
    stage_while_unknown = engine.stage_campaign(owner, cmp["id"], step_order=1)
    assert stage_while_unknown["staged"] == 0
    assert any(
        item["prospect_id"] == unknown_intent["prospect_id"] and item["reason"] == "delivery_unknown_pending"
        for item in stage_while_unknown["held_items"]
    )

    # Reconciling to not_sent releases the active lock so a fresh retry stages cleanly
    reconciled = engine.record_outcome(owner, unknown_intent["id"], "not_sent", evidence="confirmed not delivered")
    assert reconciled["status"] == "not_sent"
    assert reconciled["active"] is False

    retry_stage = engine.stage_campaign(owner, cmp["id"], step_order=1)
    assert retry_stage["staged"] == 1
    assert retry_stage["intents"][0]["prospect_id"] == unknown_intent["prospect_id"]


def test_daily_cap_enforced_when_staging(tmp_path: Path):
    engine = LinkedInEngine(_make_store(tmp_path))
    owner = compute_owner_scope("u-cap", "org-cap", "u-cap")
    cmp = engine.create_campaign(
        owner,
        {
            "name": "Capped",
            "daily_cap": 2,
            "steps": [{"step_order": 1, "action_type": "connection_request", "delay_days": 0, "template": "Hi {first_name}"}],
        },
    )
    engine.import_prospects(
        owner,
        cmp["id"],
        prospects=[
            {"first_name": f"Lead{i}", "linkedin_url": f"https://www.linkedin.com/in/lead{i}"}
            for i in range(4)
        ],
    )
    res = engine.stage_campaign(owner, cmp["id"], step_order=1)
    assert res["staged"] == 2
    assert sum(1 for item in res["skipped_items"] if item["reason"] == "daily_cap_reached") == 2


# ---------------------------------------------------------------------------
# 4. FastAPI Router Integration: Auth, Client Role Access (U1), Isolation (U2),
#    Cache-Control, and OAuth Callback Session Binding
# ---------------------------------------------------------------------------


@pytest.fixture
def tools_test_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TOOLS_HUB_DB_PATH", str(tmp_path / "router_tools.sqlite3"))
    monkeypatch.setenv("TOOLS_HUB_CIPHER_KEY", "router-test-cipher-key-32-chars")
    monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "")
    reset_tools_store_for_tests()

    active_user = {
        "id": "user-alpha",
        "email": "alpha@example.test",
        "system_role": "client",
        "org_id": private_organization_id("user-alpha"),
        "authenticated": True,
    }

    async def current_user(request):
        if not active_user["authenticated"]:
            from fastapi import HTTPException

            raise HTTPException(status_code=401, detail="Not authenticated")
        return SimpleNamespace(
            id=active_user["id"],
            email=active_user["email"],
            system_role=active_user["system_role"],
            needs_setup=False,
            oauth_provider=None,
            oauth_id=None,
        )

    async def active_organization(user_id, _selected=None):
        from deerflow.persistence.organizations.resolution import ActiveOrganization

        return ActiveOrganization(
            id=active_user["org_id"],
            name="Test Org",
            role="owner",
            storage_user_id=None,
        )

    monkeypatch.setattr("app.gateway.deps.get_current_user_from_request", current_user)
    monkeypatch.setattr("app.gateway.auth_middleware._resolve_active_workspace", active_organization)
    monkeypatch.setattr("app.gateway.authz._get_route_authorization_config", lambda: AuthorizationConfig())

    app = FastAPI()
    app.add_middleware(AuthMiddleware)
    app.include_router(tools_router.router)
    app.state.tools_http_client = httpx.AsyncClient(transport=_mock_linkedin_transport())

    yield app, active_user
    reset_tools_store_for_tests()


def test_router_unauthenticated_401_client_role_200_and_cache_control(tools_test_app):
    app, active_user = tools_test_app

    # Unauthenticated -> 401
    anon_client = TestClient(app)
    r_unauth = anon_client.get("/api/tools/overview")
    assert r_unauth.status_code == 401

    # Client role -> 200 (U1: Tools is accessible to EVERYONE)
    active_user["system_role"] = "client"
    client = TestClient(app, cookies={"access_token": "valid-session"})
    r_overview = client.get("/api/tools/overview")
    assert r_overview.status_code == 200
    assert r_overview.headers.get("cache-control") == "private, no-store"
    body = r_overview.json()
    assert "linkedin" in body
    assert body["we_connect_monthly_savings_usd"] == 79

    r_status = client.get("/api/tools/linkedin/status")
    assert r_status.status_code == 200
    assert r_status.headers.get("cache-control") == "private, no-store"


def test_router_strict_per_owner_isolation_even_with_spoofed_headers(tools_test_app):
    app, active_user = tools_test_app
    client = TestClient(app, cookies={"access_token": "valid-session"})

    # User A saves secret and creates campaign + prospect
    r_cfg = client.put(
        "/api/tools/linkedin/config",
        json={"client_id": "cid-user-a", "client_secret": "secret-only-user-a-9999", "seats_replaced": 3},
    )
    assert r_cfg.status_code == 200
    assert r_cfg.json()["client_secret_masked"] == "••••9999"
    assert "secret-only-user-a-9999" not in r_cfg.text

    r_cmp = client.post(
        "/api/tools/linkedin/campaigns",
        json={
            "name": "Alpha Secret Campaign",
            "daily_cap": 15,
            "steps": [{"step_order": 1, "action_type": "connection_request", "delay_days": 0, "template": "Hi {first_name}"}],
        },
    )
    assert r_cmp.status_code == 200
    cmp_id = r_cmp.json()["id"]

    # Switch to User B and spoof User A headers
    active_user["id"] = "user-beta"
    active_user["email"] = "beta@example.test"
    active_user["org_id"] = private_organization_id("user-beta")

    spoof_headers = {
        "X-User-Id": "user-alpha",
        "X-Org-Id": private_organization_id("user-alpha"),
        "X-Owner-Scope": "user-alpha",
    }
    r_b_status = client.get("/api/tools/linkedin/status", headers=spoof_headers)
    assert r_b_status.status_code == 200
    assert r_b_status.json()["configured"] is False
    assert r_b_status.json()["client_secret_masked"] is None

    r_b_list = client.get("/api/tools/linkedin/campaigns", headers=spoof_headers)
    assert r_b_list.status_code == 200
    assert r_b_list.json()["campaigns"] == []

    r_b_patch = client.patch(f"/api/tools/linkedin/campaigns/{cmp_id}", json={"name": "Hijacked"}, headers=spoof_headers)
    assert r_b_patch.status_code == 404


def test_router_oauth_callback_json_and_browser_redirect(tools_test_app):
    app, _ = tools_test_app
    client = TestClient(app, cookies={"access_token": "valid-session"})

    client.put(
        "/api/tools/linkedin/config",
        json={"client_id": "cid-1", "client_secret": "csec-1"},
    )
    started1 = client.post("/api/tools/linkedin/oauth/start").json()
    cb_json = client.get(
        f"/api/tools/linkedin/callback?code=ok-code&state={started1['state']}",
        headers={"Accept": "application/json"},
    )
    assert cb_json.status_code == 200
    assert cb_json.headers.get("cache-control") == "private, no-store"
    assert cb_json.json()["connected"] is True

    # Browser HTML request redirects back to /workspace/tools?tab=linkedin&oauth=connected
    started2 = client.post("/api/tools/linkedin/oauth/start").json()
    cb_html = client.get(
        f"/api/tools/linkedin/callback?code=ok-code&state={started2['state']}",
        headers={"Accept": "text/html,application/xhtml+xml"},
        follow_redirects=False,
    )
    assert cb_html.status_code == 302
    assert cb_html.headers["location"] == "/workspace/tools?tab=linkedin&oauth=connected"
    assert cb_html.headers.get("cache-control") == "private, no-store"


def test_router_callback_rejects_non_session_auth_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TOOLS_HUB_DB_PATH", str(tmp_path / "pat_test.sqlite3"))
    reset_tools_store_for_tests()

    app = FastAPI()

    @app.middleware("http")
    async def stamp_pat(request, call_next):
        request.state.user = SimpleNamespace(id="u-pat", system_role="user")
        request.state.auth_source = AUTH_SOURCE_PAT
        return await call_next(request)

    app.include_router(tools_router.router)
    client = TestClient(app)
    r = client.get("/api/tools/linkedin/callback?code=abc&state=xyz")
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "browser_session_required"
    reset_tools_store_for_tests()


def test_brand_hygiene_zero_banned_strings_or_em_dashes_in_backend_core():
    banned_brand = "".join(["IMMO", "HRTAL"])
    root = Path(__file__).resolve().parents[1]
    files = [
        root / "app/gateway/tools_hub/__init__.py",
        root / "app/gateway/tools_hub/store.py",
        root / "app/gateway/tools_hub/linkedin_engine.py",
        root / "app/gateway/routers/tools.py",
    ]
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert banned_brand not in text.upper(), f"Banned token in {path}"
        assert "\u2014" not in text, f"Em dash found in {path}"


# ---------------------------------------------------------------------------
# 5. Pool B Regression Tests (Reactivation Guard, Opt-Out Priority,
#    Cross-Campaign Suppression, Masked Secret Guard, Malformed expires_in,
#    HTML Export CSP/nosniff Headers)
# ---------------------------------------------------------------------------


def test_p1_reactivation_guard_supersedes_staged_sibling_on_sent_and_409s_on_conflict(tmp_path: Path):
    engine = LinkedInEngine(_make_store(tmp_path))
    owner = compute_owner_scope("u-react", "org-react", "u-react")
    cmp = engine.create_campaign(
        owner,
        {
            "name": "Reactivation Guard",
            "daily_cap": 20,
            "steps": [{"step_order": 1, "action_type": "connection_request", "delay_days": 0, "template": "Hi {first_name}"}],
        },
    )
    engine.import_prospects(
        owner,
        cmp["id"],
        prospects=[
            {"first_name": "Alice", "linkedin_url": "https://www.linkedin.com/in/alice-react"},
            {"first_name": "Bob", "linkedin_url": "https://www.linkedin.com/in/bob-react"},
            {"first_name": "Cara", "linkedin_url": "https://www.linkedin.com/in/cara-react"},
            {"first_name": "Devon", "linkedin_url": "https://www.linkedin.com/in/devon-react"},
            {"first_name": "Elena", "linkedin_url": "https://www.linkedin.com/in/elena-react"},
            {"first_name": "Frank", "linkedin_url": "https://www.linkedin.com/in/frank-react"},
        ],
    )
    s1 = engine.stage_campaign(owner, cmp["id"], step_order=1)
    by_name_1 = {i["prospect_first_name"]: i for i in s1["intents"]}

    # Mark all 6 initial intents as not_sent (active=0) and stage fresh retries (active=1)
    for name in ("Alice", "Bob", "Cara", "Devon", "Elena", "Frank"):
        r_ns = engine.record_outcome(owner, by_name_1[name]["id"], "not_sent")
        assert r_ns["active"] is False

    s2 = engine.stage_campaign(owner, cmp["id"], step_order=1)
    assert s2["staged"] == 6
    by_name_2 = {i["prospect_first_name"]: i for i in s2["intents"]}

    # Case 1: Late `sent` on inactive Alice intent supersedes staged sibling B without IntegrityError
    alice_sent = engine.record_outcome(owner, by_name_1["Alice"]["id"], "sent", evidence="late delivery")
    assert alice_sent["status"] == "sent"
    assert alice_sent["active"] is True
    alice_intents = {i["id"]: i for i in engine.list_intents(owner, campaign_id=cmp["id"]) if i["prospect_first_name"] == "Alice"}
    assert alice_intents[by_name_2["Alice"]["id"]]["status"] == "superseded"
    assert alice_intents[by_name_2["Alice"]["id"]]["active"] is False
    assert sum(1 for i in alice_intents.values() if i["active"]) == 1

    # Case 2: Non-suppression conflict -> 409 active_intent_exists
    with pytest.raises(ToolsError) as bob_err:
        engine.record_outcome(owner, by_name_1["Bob"]["id"], "approved")
    assert bob_err.value.code == "active_intent_exists"
    assert bob_err.value.status_code == 409

    engine.record_outcome(owner, by_name_2["Bob"]["id"], "sent")
    with pytest.raises(ToolsError) as bob_sent_err:
        engine.record_outcome(owner, by_name_1["Bob"]["id"], "sent")
    assert bob_sent_err.value.code == "active_intent_exists"
    assert bob_sent_err.value.status_code == 409

    # Case 3: Late `sent` on inactive Cara intent while suppressed + active sibling -> absorbed cleanly (200, active=0)
    engine.record_outcome(owner, by_name_2["Cara"]["id"], "opted_out")
    cara_late = engine.record_outcome(owner, by_name_1["Cara"]["id"], "sent", evidence="late webhook")
    assert cara_late["late_event_absorbed"] is True
    assert cara_late["active"] is False
    assert cara_late["prospect"]["suppressed"] is True
    assert cara_late["prospect"]["status"] == "opted_out"
    cara_intents = [i for i in engine.list_intents(owner, campaign_id=cmp["id"]) if i["prospect_first_name"] == "Cara"]
    assert sum(1 for i in cara_intents if i["active"]) == 1

    # Case 4: `opted_out` on inactive Devon intent with active `staged` sibling -> supersedes sibling, suppresses prospect
    devon_opt = engine.record_outcome(owner, by_name_1["Devon"]["id"], "opted_out", evidence="stop")
    assert devon_opt["status"] == "opted_out"
    assert devon_opt["active"] is True
    assert devon_opt["prospect"]["suppressed"] is True
    devon_intents = {i["id"]: i for i in engine.list_intents(owner, campaign_id=cmp["id"]) if i["prospect_first_name"] == "Devon"}
    assert devon_intents[by_name_2["Devon"]["id"]]["status"] == "superseded"
    assert sum(1 for i in devon_intents.values() if i["active"]) == 1

    # Case 5: `opted_out` on inactive Elena intent with active `sent` sibling -> succeeds (200, active=0), suppresses prospect
    engine.record_outcome(owner, by_name_2["Elena"]["id"], "sent")
    elena_opt = engine.record_outcome(owner, by_name_1["Elena"]["id"], "opted_out", evidence="unsubscribe")
    assert elena_opt["status"] == "opted_out"
    assert elena_opt["active"] is False
    assert elena_opt["prospect"]["suppressed"] is True
    assert elena_opt["prospect"]["status"] == "opted_out"
    elena_intents = [i for i in engine.list_intents(owner, campaign_id=cmp["id"]) if i["prospect_first_name"] == "Elena"]
    assert sum(1 for i in elena_intents if i["active"]) == 1

    # Case 6: `replied` on inactive Frank intent with active `sent` sibling -> succeeds (200, active=0), suppresses prospect
    engine.record_outcome(owner, by_name_2["Frank"]["id"], "sent")
    frank_rep = engine.record_outcome(owner, by_name_1["Frank"]["id"], "replied", evidence="Let's talk")
    assert frank_rep["status"] == "replied"
    assert frank_rep["active"] is False
    assert frank_rep["prospect"]["suppressed"] is True
    assert frank_rep["prospect"]["status"] == "replied"
    frank_intents = [i for i in engine.list_intents(owner, campaign_id=cmp["id"]) if i["prospect_first_name"] == "Frank"]
    assert sum(1 for i in frank_intents if i["active"]) == 1


def test_p2_opted_out_never_downgraded_to_replied_and_suppresses_cross_campaign(tmp_path: Path):
    engine = LinkedInEngine(_make_store(tmp_path))
    owner_a = compute_owner_scope("u-opt-a", "org-opt-a", "u-opt-a")
    owner_b = compute_owner_scope("u-opt-b", "org-opt-b", "u-opt-b")

    cmp1 = engine.create_campaign(
        owner_a,
        {
            "name": "Campaign 1",
            "daily_cap": 10,
            "steps": [{"step_order": 1, "action_type": "connection_request", "delay_days": 0, "template": "Hi {first_name}"}],
        },
    )
    engine.import_prospects(
        owner_a,
        cmp1["id"],
        prospects=[
            {
                "first_name": "Nora",
                "email": "nora@example.test",
                "linkedin_url": "https://www.linkedin.com/in/nora-optout/",
            }
        ],
    )
    staged1 = engine.stage_campaign(owner_a, cmp1["id"], step_order=1)
    intent1 = staged1["intents"][0]

    # Mark opted_out, then record a later `replied` -> prospect must remain opted_out (never downgraded)
    r_opt = engine.record_outcome(owner_a, intent1["id"], "opted_out", evidence="Stop messaging")
    assert r_opt["prospect"]["status"] == "opted_out"
    assert r_opt["prospect"]["suppression_reason"] == "opted_out"

    r_rep = engine.record_outcome(owner_a, intent1["id"], "replied", evidence="replied stop")
    assert r_rep["prospect"]["suppressed"] is True
    assert r_rep["prospect"]["status"] == "opted_out"
    assert r_rep["prospect"]["suppression_reason"] == "opted_out"

    # Importing Nora into a brand new campaign (matched by URL or by email) must stay suppressed at stage time
    cmp2 = engine.create_campaign(
        owner_a,
        {
            "name": "Campaign 2",
            "daily_cap": 10,
            "steps": [{"step_order": 1, "action_type": "connection_request", "delay_days": 0, "template": "New pitch {first_name}"}],
        },
    )
    engine.import_prospects(
        owner_a,
        cmp2["id"],
        prospects=[
            {
                "first_name": "Nora URL Match",
                "linkedin_url": "http://linkedin.com/in/nora-optout?trk=reimport",
            },
            {
                "first_name": "Nora Email Match",
                "email": "NORA@EXAMPLE.TEST",
            },
            {
                "first_name": "Fresh Contact",
                "email": "fresh@example.test",
                "linkedin_url": "https://www.linkedin.com/in/fresh-lead",
            },
        ],
    )
    staged2 = engine.stage_campaign(owner_a, cmp2["id"], step_order=1)
    assert staged2["staged"] == 1
    assert staged2["suppressed"] == 2
    assert staged2["intents"][0]["prospect_first_name"] == "Fresh Contact"

    # Owner B is isolated from Owner A's suppression (U2)
    cmp_b = engine.create_campaign(
        owner_b,
        {
            "name": "Owner B Campaign",
            "daily_cap": 10,
            "steps": [{"step_order": 1, "action_type": "connection_request", "delay_days": 0, "template": "Hi {first_name}"}],
        },
    )
    engine.import_prospects(
        owner_b,
        cmp_b["id"],
        prospects=[{"first_name": "Nora", "email": "nora@example.test", "linkedin_url": "https://www.linkedin.com/in/nora-optout"}],
    )
    staged_b = engine.stage_campaign(owner_b, cmp_b["id"], step_order=1)
    assert staged_b["staged"] == 1


@pytest.mark.asyncio
async def test_p2_masked_secret_roundtrip_and_malformed_expires_in_safe(tmp_path: Path):
    store = _make_store(tmp_path)
    expires_values = iter([5184000, "bad"])

    def expires_handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://www.linkedin.com/oauth/v2/accessToken":
            return httpx.Response(
                200,
                json={"access_token": "-".join(["demo", "safe", "val"]), "expires_in": next(expires_values)},
            )
        if str(request.url) == "https://api.linkedin.com/v2/userinfo":
            return httpx.Response(200, json={"sub": "sub1", "name": "Test User"})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(expires_handler)) as client:
        engine = LinkedInEngine(store, http_client=client)
        owner = compute_owner_scope("u-mask", "org-mask", "u-mask")
        demo_secret = "-".join(["demo", "val", "9876"])

        engine.update_config(owner, {"client_id": "cid-1", "client_secret": demo_secret}, "https://example.test")
        # Round-tripping the masked preview must NOT overwrite the real secret
        engine.update_config(owner, {"client_secret": "••••9876", "seats_replaced": 2}, "https://example.test")
        assert store.get_secret(owner, "linkedin", "client_secret") == demo_secret

        # 1. Numeric expires_in=5184000 (60 days)
        before_num = datetime.now(UTC)
        started_num = engine.start_oauth(owner, "https://example.test")
        cb_num = await engine.handle_callback(owner, code="ok-1", state=started_num["state"])
        assert cb_num["connected"] is True
        exp_num = datetime.fromisoformat(cb_num["token_expires_at"].replace("Z", "+00:00"))
        assert timedelta(days=59) <= (exp_num - before_num) <= timedelta(days=61)

        # 2. Malformed expires_in="bad" defaults cleanly to 60 days (5184000s)
        before_bad = datetime.now(UTC)
        started_bad = engine.start_oauth(owner, "https://example.test")
        cb_bad = await engine.handle_callback(owner, code="ok-2", state=started_bad["state"])
        assert cb_bad["connected"] is True
        exp_bad = datetime.fromisoformat(cb_bad["token_expires_at"].replace("Z", "+00:00"))
        assert timedelta(days=59) <= (exp_bad - before_bad) <= timedelta(days=61)


def _mp_load_key_worker(dir_str: str) -> str:
    from app.gateway.tools_hub.store import _load_or_create_local_key

    return _load_or_create_local_key(Path(dir_str))


def test_p2_local_key_recovers_zero_byte_file_and_serializes_concurrent_workers(
    tmp_path: Path,
):
    from concurrent.futures import ProcessPoolExecutor

    from app.gateway.tools_hub.store import _KEY_FILENAME, _load_or_create_local_key

    # Pre-existing 0-byte key file recovers atomically under flock across 6 concurrent processes
    dir_empty = tmp_path / "zero_byte_concurrent"
    dir_empty.mkdir()
    empty_file = dir_empty / _KEY_FILENAME
    empty_file.write_text("", encoding="utf-8")

    with ProcessPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_mp_load_key_worker, [str(dir_empty)] * 6))

    assert len(set(results)) == 1
    on_disk = empty_file.read_text(encoding="utf-8").strip()
    assert results[0] == on_disk
    assert len(on_disk) >= 32
    assert (empty_file.stat().st_mode & 0o777) == 0o600

    # Corrupt non-UTF-8 key file raises structured ToolsError(vault_key_unreadable, 500)
    dir_corrupt = tmp_path / "corrupt"
    dir_corrupt.mkdir()
    (dir_corrupt / _KEY_FILENAME).write_bytes(b"\xff\xfe\xfd")
    with pytest.raises(ToolsError) as err:
        _load_or_create_local_key(dir_corrupt)
    assert err.value.code == "vault_key_unreadable"
    assert err.value.status_code == 500


def test_p2_rfp_html_export_sets_sandbox_csp_and_nosniff_headers(tools_test_app):
    app, _ = tools_test_app
    client = TestClient(app, cookies={"access_token": "valid-session"})

    created = client.post(
        "/api/tools/rfps",
        json={
            "title": "Defense In Depth RFP",
            "client_name": "Taylor",
            "client_company": "Keystone Health",
            "raw_rfp_text": "Must deliver AI voice workflow and CRM sync within 30 days. Budget $25,000.",
        },
    )
    assert created.status_code == 200
    rfp_id = created.json()["id"]

    exported = client.get(f"/api/tools/rfps/{rfp_id}/export?format=html")
    assert exported.status_code == 200
    assert exported.headers.get("cache-control") == "private, no-store"
    assert (
        exported.headers.get("content-security-policy")
        == "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:"
    )
    assert exported.headers.get("x-content-type-options") == "nosniff"


def test_router_derive_base_url_honors_forwarded_proto_without_forwarded_host(tools_test_app):
    app, _ = tools_test_app
    client = TestClient(app, cookies={"access_token": "valid-session"})

    client.put(
        "/api/tools/linkedin/config",
        json={"client_id": "cid-nginx", "client_secret": "-".join(["demo", "nginx", "sec"])},
    )

    # Production nginx sends X-Forwarded-Proto: https + Host without X-Forwarded-Host
    proxy_headers = {
        "Host": "momobot.needmomentum.com",
        "X-Forwarded-Proto": "https",
    }
    status_res = client.get("/api/tools/linkedin/status", headers=proxy_headers)
    assert status_res.status_code == 200
    assert status_res.json()["redirect_uri"] == "https://momobot.needmomentum.com/api/tools/linkedin/callback"

    start_res = client.post("/api/tools/linkedin/oauth/start", headers=proxy_headers)
    assert start_res.status_code == 200
    assert start_res.json()["redirect_uri"] == "https://momobot.needmomentum.com/api/tools/linkedin/callback"
    qs = parse_qs(urlparse(start_res.json()["authorization_url"]).query)
    assert qs["redirect_uri"] == ["https://momobot.needmomentum.com/api/tools/linkedin/callback"]
    assert "code_challenge" not in qs
    assert "code_challenge_method" not in qs
