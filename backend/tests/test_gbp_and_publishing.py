"""Tests for Google Business Profile (GBP) integration, Maps Policy guard, publishing tools, and router."""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

os.environ.setdefault("AUTH_JWT_SECRET", "test-secret-key-gbp-publishing-suite-min-32")

from app.channels.slack_approvals import WEB_ONLY_TYPES  # noqa: E402
from app.gateway.approval_adapters import execute_approved  # noqa: E402
from app.gateway.gbp_publish_adapter import (  # noqa: E402
    GbpPostPublishAdapter,
    GbpReviewReplyAdapter,
)
from app.gateway.routers import publishing as publishing_router  # noqa: E402
from deerflow.approvals import InvalidPayloadError  # noqa: E402
from deerflow.integrations.gbp import (  # noqa: E402
    GbpClient,
    build_gbp_post_request,
    build_gbp_review_reply_request,
    check_maps_post_policy,
)
from deerflow.runtime.user_context import (  # noqa: E402
    WorkspaceStorageContext,
    reset_current_user,
    reset_storage_context,
    set_current_user,
    set_storage_context,
)
from deerflow.tools.builtins.publishing_tools import (  # noqa: E402
    buffer_list_channels,
    gbp_get_performance,
    gbp_list_locations,
    gbp_list_posts,
    gbp_list_reviews,
)

LOC_ALPHA = "accounts/100001/locations/200001"
async_test = pytest.mark.asyncio
LOC_BETA = "accounts/100002/locations/200002"
REV_ALPHA = f"{LOC_ALPHA}/reviews/rev_abc_123"
REV_BETA = f"{LOC_BETA}/reviews/rev_xyz_999"

TEST_CLIENT_ID = "100000000000-synthetic-client.apps.googleusercontent.com"
TEST_OAUTH_CRED = "synthetic-oauth-val-999"
TEST_REFRESH_VAL = "synthetic-refresh-val-999"
TEST_BEARER_VAL = "synthetic-bearer-val-999"


def _live_gbp_env(workspace_id: str = "ws_alpha", locations: list[str] | None = None) -> dict[str, str]:
    return {
        "GBP_OAUTH_CLIENT_ID": TEST_CLIENT_ID,
        "GBP_OAUTH_CLIENT_SECRET": TEST_OAUTH_CRED,
        "GBP_REFRESH_TOKEN": TEST_REFRESH_VAL,
        "GBP_WORKSPACE_LOCATIONS": json.dumps({workspace_id: locations or [LOC_ALPHA]}),
    }


def _one_shot_claimer(expected_target: str | None = None):
    claimed = {"done": False}

    async def _claim(action_id: str, action_type: str, user_id: str | None):
        if claimed["done"]:
            return None
        claimed["done"] = True
        return {"id": action_id, "action_type": action_type, "target": expected_target or LOC_ALPHA}

    return _claim


def _mock_gbp_transport(handler):
    return httpx.MockTransport(handler)


def _token_ok_response():
    return httpx.Response(200, json={"access_token": TEST_BEARER_VAL, "expires_in": 3600, "token_type": "Bearer"})


# --- Google Oct 6 2026 Maps Policy & Payload Validation ---


def test_maps_post_policy_blocks_phones_emails_urls_and_direct_ctas():
    assert check_maps_post_policy("Spring window maintenance slots are open across Center City 19103 on 2026-11-30.") == []
    assert any("Phone numbers" in v for v in check_maps_post_policy("Reach our desk at (215) 555-0199 for quotes."))
    assert any("Phone numbers" in v for v in check_maps_post_policy("Reach our desk at 2155550199 for quotes."))
    assert any("Phone numbers" in v for v in check_maps_post_policy("Reach our desk at +12155550199 for quotes."))
    assert any("Phone numbers" in v for v in check_maps_post_policy("Desk line 215-555-0199 open daily."))
    assert any("Email addresses" in v for v in check_maps_post_policy("Write hello@example.com for details."))
    assert any("Raw URLs" in v for v in check_maps_post_policy("Visit https://example.com/offer today."))
    assert any("Raw URLs" in v for v in check_maps_post_policy("See www.example.com for availability."))
    assert any("Direct call-to-action" in v for v in check_maps_post_policy("Call now for a seasonal inspection."))
    assert any("Direct call-to-action" in v for v in check_maps_post_policy("Contact us today to book."))


def test_build_gbp_post_request_validates_fields_and_cta_rules():
    req = build_gbp_post_request(
        LOC_ALPHA,
        {
            "summary": "Weekly seasonal tune-ups are open for neighborhood homeowners.",
            "topic_type": "whats_new",
            "cta_action": "learn_more",
            "cta_url": "https://example.com/tune-up",
            "media_url": "https://cdn.example.com/photo.jpg",
            "loop": {"client": "acme", "source_link": "https://example.com/brief"},
        },
    )
    body = req.to_google_body()
    assert body["topicType"] == "STANDARD"
    assert body["callToAction"] == {"actionType": "LEARN_MORE", "url": "https://example.com/tune-up"}
    assert body["media"] == [{"mediaFormat": "PHOTO", "sourceUrl": "https://cdn.example.com/photo.jpg"}]
    assert "loop" not in body

    call_req = build_gbp_post_request(LOC_ALPHA, {"summary": "Same-day emergency service is available.", "cta_action": "CALL"})
    assert call_req.to_google_body()["callToAction"] == {"actionType": "CALL"}

    with pytest.raises(InvalidPayloadError, match="cta_url must be omitted"):
        build_gbp_post_request(LOC_ALPHA, {"summary": "Clean copy.", "cta_action": "CALL", "cta_url": "https://example.com"})

    with pytest.raises(InvalidPayloadError, match="cta_url is required"):
        build_gbp_post_request(LOC_ALPHA, {"summary": "Clean copy.", "cta_action": "BOOK"})

    with pytest.raises(InvalidPayloadError, match="Phone numbers"):
        build_gbp_post_request(LOC_ALPHA, {"summary": "Reach us at 215-555-0199."})

    with pytest.raises(InvalidPayloadError, match="Unrecognized gbp_post payload"):
        build_gbp_post_request(LOC_ALPHA, {"summary": "Clean copy.", "bogus_field": 123})

    with pytest.raises(InvalidPayloadError, match="Conflicting values"):
        build_gbp_post_request(LOC_ALPHA, {"summary": "One", "text": "Two"})

    with pytest.raises(InvalidPayloadError, match="accounts/<digits>/locations/<digits>"):
        build_gbp_post_request("accounts/abc/locations/123", {"summary": "Clean copy."})


def test_build_gbp_post_request_event_and_offer_validation():
    req = build_gbp_post_request(
        LOC_ALPHA,
        {
            "summary": "Complimentary diagnostic audit for neighborhood shops all month.",
            "topic_type": "OFFER",
            "event_title": "Spring Diagnostic Offer",
            "event_start_date": "2026-12-01",
            "event_end_date": "2026-12-31",
            "offer_coupon_code": "SPRING26",
            "offer_redeem_url": "https://example.com/redeem",
            "offer_terms": "New commercial bookings only.",
        },
    )
    body = req.to_google_body()
    assert body["topicType"] == "OFFER"
    assert body["event"]["title"] == "Spring Diagnostic Offer"
    assert body["event"]["schedule"]["startDate"] == {"year": 2026, "month": 12, "day": 1}
    assert body["offer"]["couponCode"] == "SPRING26"

    with pytest.raises(InvalidPayloadError, match="on or after"):
        build_gbp_post_request(
            LOC_ALPHA,
            {
                "summary": "Neighborhood open house.",
                "topic_type": "EVENT",
                "event_title": "Open House",
                "event_start_date": "2026-12-10",
                "event_end_date": "2026-12-01",
            },
        )


def test_build_gbp_review_reply_request_validation():
    req = build_gbp_review_reply_request(REV_ALPHA, {"comment": "Thank you for the five-star feedback!"})
    assert req.location_name == LOC_ALPHA
    assert req.to_google_body() == {"comment": "Thank you for the five-star feedback!"}

    with pytest.raises(InvalidPayloadError, match="reviews/<review_id>"):
        build_gbp_review_reply_request(LOC_ALPHA, {"comment": "Thanks"})


# --- GBP Publish Adapters (Safety Gates, Fencing, Live & Failure Modes) ---


@async_test
async def test_gbp_post_adapter_dry_run_cannot_be_overridden_and_makes_zero_http_calls():
    calls = {"n": 0}

    def _handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(500)

    adapter = GbpPostPublishAdapter(
        client_factory=lambda: GbpClient(env=_live_gbp_env(), transport=_mock_gbp_transport(_handler)),
        env_getter=lambda: {**_live_gbp_env(), "GBP_DRY_RUN": "true"},
        claim_execution=_one_shot_claimer(),
    )
    outcome = await adapter.execute(
        {
            "id": "act-dry-1",
            "organization_id": "ws_alpha",
            "target": LOC_ALPHA,
            "payload": {"summary": "Fresh seasonal maintenance update.", "dry_run": False},
        }
    )
    assert outcome.status == "approved"
    assert outcome.detail["state"] == "dry_run"
    assert outcome.detail["dry_run"] is True
    assert calls["n"] == 0


@async_test
async def test_gbp_post_adapter_fails_closed_when_unconfigured_or_unbound():
    # Unconfigured fails closed
    unconf = GbpPostPublishAdapter(
        client_factory=lambda: GbpClient(env={}),
        env_getter=lambda: {"GBP_WORKSPACE_LOCATIONS": json.dumps({"ws_alpha": [LOC_ALPHA]})},
        claim_execution=_one_shot_claimer(),
    )
    res_unconf = await unconf.execute(
        {"id": "act-1", "organization_id": "ws_alpha", "target": LOC_ALPHA, "payload": {"summary": "Clean update."}}
    )
    assert res_unconf.status == "failed"
    assert res_unconf.detail["state"] == "unconfigured"

    # Cross-workspace binding blocked
    bound = GbpPostPublishAdapter(
        client_factory=lambda: GbpClient(env=_live_gbp_env("ws_alpha", [LOC_ALPHA])),
        env_getter=lambda: _live_gbp_env("ws_alpha", [LOC_ALPHA]),
        claim_execution=_one_shot_claimer(),
    )
    res_cross = await bound.execute(
        {"id": "act-2", "organization_id": "ws_alpha", "target": LOC_BETA, "payload": {"summary": "Clean update."}}
    )
    assert res_cross.status == "failed"
    assert res_cross.detail["state"] == "workspace_location_not_allowed"

    # Global allowlist blocks even in dry-run
    allowlist_adapter = GbpPostPublishAdapter(
        client_factory=lambda: GbpClient(env=_live_gbp_env()),
        env_getter=lambda: {**_live_gbp_env(), "GBP_DRY_RUN": "true", "GBP_ALLOWED_LOCATION_NAMES": LOC_BETA},
        claim_execution=_one_shot_claimer(),
    )
    res_allow = await allowlist_adapter.execute(
        {"id": "act-3", "organization_id": "ws_alpha", "target": LOC_ALPHA, "payload": {"summary": "Clean update."}}
    )
    assert res_allow.status == "failed"
    assert res_allow.detail["state"] == "location_not_allowed"

    # Blank allowlist fails closed
    blank_allow = GbpPostPublishAdapter(
        client_factory=lambda: GbpClient(env=_live_gbp_env()),
        env_getter=lambda: {**_live_gbp_env(), "GBP_ALLOWED_LOCATION_NAMES": " , , "},
        claim_execution=_one_shot_claimer(),
    )
    res_blank = await blank_allow.execute(
        {"id": "act-4", "organization_id": "ws_alpha", "target": LOC_ALPHA, "payload": {"summary": "Clean update."}}
    )
    assert res_blank.status == "failed"
    assert res_blank.detail["state"] == "invalid_workspace_binding"


@async_test
async def test_gbp_post_adapter_live_publish_and_single_claim_fence():
    requests_seen: list[tuple[str, str]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append((request.method, str(request.url)))
        if "oauth2.googleapis.com/token" in str(request.url):
            return _token_ok_response()
        if request.method == "POST" and f"/{LOC_ALPHA}/localPosts" in str(request.url):
            assert request.headers["Authorization"] == f"Bearer {TEST_BEARER_VAL}"
            body = json.loads(request.content.decode())
            assert body["summary"] == "Neighborhood spring tune-up checklist is live."
            return httpx.Response(
                200,
                json={
                    "name": f"{LOC_ALPHA}/localPosts/post_777",
                    "state": "LIVE",
                    "searchUrl": "https://local.google.com/place?id=777",
                },
            )
        return httpx.Response(404)

    claimer = _one_shot_claimer(LOC_ALPHA)
    adapter = GbpPostPublishAdapter(
        client_factory=lambda: GbpClient(env=_live_gbp_env(), transport=_mock_gbp_transport(_handler)),
        env_getter=_live_gbp_env,
        claim_execution=claimer,
    )
    action = {
        "id": "act-live-1",
        "organization_id": "ws_alpha",
        "target": LOC_ALPHA,
        "payload": {
            "summary": "Neighborhood spring tune-up checklist is live.",
            "cta_action": "LEARN_MORE",
            "cta_url": "https://example.com/checklist",
        },
    }
    first = await adapter.execute(action)
    assert first.status == "executed"
    assert first.detail["post_name"] == f"{LOC_ALPHA}/localPosts/post_777"
    assert first.detail["search_url"] == "https://local.google.com/place?id=777"
    assert TEST_BEARER_VAL not in json.dumps(first.detail)
    assert TEST_REFRESH_VAL not in json.dumps(first.detail)

    # Second attempt on same claimed row refuses transport and settles outcome_unknown.
    count_before = len(requests_seen)
    second = await adapter.execute(action)
    assert second.status == "approved"
    assert second.detail["state"] == "outcome_unknown"
    assert len(requests_seen) == count_before


@async_test
async def test_gbp_post_adapter_settles_processing_and_rejected_states_distinctly():
    def _make_handler(google_state: str):
        def _handler(request: httpx.Request) -> httpx.Response:
            if "oauth2.googleapis.com/token" in str(request.url):
                return _token_ok_response()
            if request.method == "POST" and f"/{LOC_ALPHA}/localPosts" in str(request.url):
                return httpx.Response(
                    200,
                    json={"name": f"{LOC_ALPHA}/localPosts/post_state", "state": google_state},
                )
            return httpx.Response(404)

        return _handler

    proc_adapter = GbpPostPublishAdapter(
        client_factory=lambda: GbpClient(env=_live_gbp_env(), transport=_mock_gbp_transport(_make_handler("PROCESSING"))),
        env_getter=_live_gbp_env,
        claim_execution=_one_shot_claimer(LOC_ALPHA),
    )
    proc_res = await proc_adapter.execute(
        {"id": "act-proc", "organization_id": "ws_alpha", "target": LOC_ALPHA, "payload": {"summary": "Processing update."}}
    )
    assert proc_res.status == "approved"
    assert proc_res.detail["state"] == "processing"
    assert proc_res.detail["google_state"] == "PROCESSING"

    rej_adapter = GbpPostPublishAdapter(
        client_factory=lambda: GbpClient(env=_live_gbp_env(), transport=_mock_gbp_transport(_make_handler("REJECTED"))),
        env_getter=_live_gbp_env,
        claim_execution=_one_shot_claimer(LOC_ALPHA),
    )
    rej_res = await rej_adapter.execute(
        {"id": "act-rej", "organization_id": "ws_alpha", "target": LOC_ALPHA, "payload": {"summary": "Rejected update."}}
    )
    assert rej_res.status == "failed"
    assert rej_res.detail["state"] == "rejected"
    assert rej_res.detail["google_state"] == "REJECTED"
    assert "REJECTED" in (rej_res.error or "")


@async_test
async def test_gbp_post_adapter_timeout_and_5xx_settle_outcome_unknown_and_scrub_secrets():
    def _timeout_handler(request: httpx.Request) -> httpx.Response:
        if "oauth2.googleapis.com/token" in str(request.url):
            return _token_ok_response()
        raise httpx.ReadTimeout("timed out with " + TEST_BEARER_VAL)

    timeout_adapter = GbpPostPublishAdapter(
        client_factory=lambda: GbpClient(env=_live_gbp_env(), transport=_mock_gbp_transport(_timeout_handler)),
        env_getter=_live_gbp_env,
        claim_execution=_one_shot_claimer(LOC_ALPHA),
    )
    res_timeout = await timeout_adapter.execute(
        {"id": "act-to", "organization_id": "ws_alpha", "target": LOC_ALPHA, "payload": {"summary": "Clean post."}}
    )
    assert res_timeout.status == "approved"
    assert res_timeout.detail["state"] == "outcome_unknown"
    assert TEST_BEARER_VAL not in (res_timeout.error or "")

    def _err502_handler(request: httpx.Request) -> httpx.Response:
        if "oauth2.googleapis.com/token" in str(request.url):
            return _token_ok_response()
        return httpx.Response(502, json={"error": {"message": f"upstream leak {TEST_OAUTH_CRED} {TEST_REFRESH_VAL}"}})

    adapter_502 = GbpPostPublishAdapter(
        client_factory=lambda: GbpClient(env=_live_gbp_env(), transport=_mock_gbp_transport(_err502_handler)),
        env_getter=_live_gbp_env,
        claim_execution=_one_shot_claimer(LOC_ALPHA),
    )
    res_502 = await adapter_502.execute(
        {"id": "act-502", "organization_id": "ws_alpha", "target": LOC_ALPHA, "payload": {"summary": "Clean post."}}
    )
    assert res_502.status == "approved"
    assert res_502.detail["state"] == "outcome_unknown"
    assert TEST_OAUTH_CRED not in (res_502.error or "")
    assert TEST_REFRESH_VAL not in (res_502.error or "")


@async_test
async def test_gbp_review_reply_adapter_live_publish_and_web_only_gate(monkeypatch):
    assert {"buffer_post", "gbp_post", "gbp_review_reply"} <= WEB_ONLY_TYPES

    def _handler(request: httpx.Request) -> httpx.Response:
        if "oauth2.googleapis.com/token" in str(request.url):
            return _token_ok_response()
        if request.method == "PUT" and f"/{REV_ALPHA}/reply" in str(request.url):
            body = json.loads(request.content.decode())
            assert body == {"comment": "Appreciate your kind words!"}
            return httpx.Response(200, json={"comment": body["comment"], "updateTime": "2026-11-30T15:00:00Z"})
        return httpx.Response(404)

    adapter = GbpReviewReplyAdapter(
        client_factory=lambda: GbpClient(env=_live_gbp_env(), transport=_mock_gbp_transport(_handler)),
        env_getter=_live_gbp_env,
        claim_execution=_one_shot_claimer(REV_ALPHA),
    )
    outcome = await adapter.execute(
        {
            "id": "act-rev-1",
            "organization_id": "ws_alpha",
            "target": REV_ALPHA,
            "payload": {"comment": "Appreciate your kind words!"},
        }
    )
    assert outcome.status == "executed"
    assert outcome.detail["update_time"] == "2026-11-30T15:00:00Z"

    # Cross-workspace review reply rejected
    cross = await adapter.execute(
        {
            "id": "act-rev-2",
            "organization_id": "ws_alpha",
            "target": REV_BETA,
            "payload": {"comment": "Should fail."},
        }
    )
    assert cross.status == "failed"
    assert cross.detail["state"] == "workspace_location_not_allowed"

    # execute_approved routes gbp_post and fails closed without credentials
    for k in ("GBP_OAUTH_CLIENT_ID", "GBP_OAUTH_CLIENT_SECRET", "GBP_REFRESH_TOKEN", "GBP_DRY_RUN"):
        monkeypatch.delenv(k, raising=False)
    routed = await execute_approved(
        {
            "id": "act-route-1",
            "action_type": "gbp_post",
            "organization_id": "ws_alpha",
            "target": LOC_ALPHA,
            "payload": {"summary": "Clean post."},
        }
    )
    assert routed.status == "failed"
    assert routed.detail["state"] == "unconfigured"


# --- Read-Only Publishing Agent Tools ---


@async_test
async def test_publishing_read_tools_enforce_workspace_isolation_and_read_gbp_data(monkeypatch):
    def _gbp_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "oauth2.googleapis.com/token" in url:
            return _token_ok_response()
        if "mybusinessbusinessinformation.googleapis.com/v1/locations/200001" in url:
            return httpx.Response(
                200,
                json={
                    "name": "locations/200001",
                    "title": "Acme Neighborhood Co",
                    "websiteUri": "https://acme.example.com",
                    "phoneNumbers": {"primaryPhone": "(215) 555-0100"},
                    "storefrontAddress": {
                        "addressLines": ["100 Market St"],
                        "locality": "Philadelphia",
                        "administrativeArea": "PA",
                        "postalCode": "19103",
                    },
                    "metadata": {"hasVoiceOfMerchant": True},
                },
            )
        if f"/{LOC_ALPHA}/localPosts" in url:
            return httpx.Response(
                200,
                json={"localPosts": [{"name": f"{LOC_ALPHA}/localPosts/p1", "topicType": "STANDARD", "state": "LIVE", "summary": "Hello neighborhood."}]},
            )
        if f"/{LOC_ALPHA}/reviews" in url:
            return httpx.Response(
                200,
                json={
                    "averageRating": 4.9,
                    "totalReviewCount": 14,
                    "reviews": [{"name": REV_ALPHA, "reviewId": "rev_abc_123", "starRating": "FIVE", "comment": "Great work!"}],
                },
            )
        if "businessprofileperformance.googleapis.com/v1/locations/200001:fetchMultiDailyMetricsTimeSeries" in url:
            return httpx.Response(
                200,
                json={
                    "multiDailyMetricTimeSeries": [
                        {
                            "dailyMetricTimeSeries": [
                                {"dailyMetric": "WEBSITE_CLICKS", "timeSeries": {"datedValues": [{"value": "12"}, {"value": "8"}]}},
                                {"dailyMetric": "CALL_CLICKS", "timeSeries": {"datedValues": [{"value": "5"}]}},
                            ]
                        }
                    ]
                },
            )
        return httpx.Response(404)

    for k, v in _live_gbp_env("ws_alpha", [LOC_ALPHA]).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("GBP_DRY_RUN", "true")
    monkeypatch.setenv("BUFFER_API_KEY", "buf_test_key_123")
    monkeypatch.setenv("BUFFER_WORKSPACE_CHANNELS", json.dumps({"ws_alpha": ["ch_alpha_1"]}))

    import deerflow.tools.builtins.publishing_tools as pt_mod

    monkeypatch.setattr(pt_mod, "GbpClient", lambda env=None: GbpClient(env=env, transport=_mock_gbp_transport(_gbp_handler)))

    def _buf_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        if "GetOrganizations" in body["query"]:
            return httpx.Response(200, json={"data": {"account": {"id": "a1", "email": "ops@example.com", "organizations": [{"id": "org_1", "name": "Org 1"}]}}})
        return httpx.Response(
            200,
            json={
                "data": {
                    "channels": [
                        {"id": "ch_alpha_1", "name": "acme-li", "displayName": "Acme Co", "service": "linkedin", "isQueuePaused": False},
                        {"id": "ch_beta_secret", "name": "other-co", "displayName": "Other Co", "service": "linkedin", "isQueuePaused": False},
                    ]
                }
            },
        )

    from deerflow.integrations.buffer import BufferGraphQLClient

    monkeypatch.setattr(pt_mod, "BufferGraphQLClient", lambda env=None: BufferGraphQLClient(env=env, transport=_mock_gbp_transport(_buf_handler)))

    tok_storage = set_storage_context(WorkspaceStorageContext(actor_user_id="u-alpha", storage_user_id="storage-alpha", organization_id="ws_alpha"))
    runtime = SimpleNamespace(context={"user_id": "storage-alpha", "organization_id": "ws_alpha"})
    try:
        # Buffer tool returns ONLY ch_alpha_1, never ch_beta_secret
        buf_res = json.loads(await buffer_list_channels.coroutine(runtime=runtime))
        assert buf_res["ok"] is True
        assert [c["id"] for c in buf_res["channels"]] == ["ch_alpha_1"]

        # GBP tools return location, posts, reviews, performance
        loc_res = json.loads(await gbp_list_locations.coroutine(runtime=runtime))
        assert loc_res["ok"] is True
        assert loc_res["locations"][0]["title"] == "Acme Neighborhood Co"

        posts_res = json.loads(await gbp_list_posts.coroutine(runtime=runtime))
        assert posts_res["ok"] is True and posts_res["count"] == 1

        rev_res = json.loads(await gbp_list_reviews.coroutine(runtime=runtime))
        assert rev_res["ok"] is True and rev_res["average_rating"] == 4.9

        perf_res = json.loads(await gbp_get_performance.coroutine(runtime=runtime, days=30))
        assert perf_res["ok"] is True and perf_res["totals"]["WEBSITE_CLICKS"] == 20 and perf_res["totals"]["CALL_CLICKS"] == 5

        # Foreign location fails closed
        foreign_res = json.loads(await gbp_list_posts.coroutine(runtime=runtime, location_name=LOC_BETA))
        assert foreign_res["ok"] is False
        assert "not bound" in foreign_res["error"]
    finally:
        reset_storage_context(tok_storage)


# --- Publishing FastAPI Router (/api/publishing/status & /api/publishing/gbp/overview) ---


def test_publishing_router_scopes_workspace_and_blocks_client_role(monkeypatch):
    app = FastAPI()
    app.include_router(publishing_router.router)

    actor_holder = {"user": SimpleNamespace(id="u-member", system_role="user")}

    async def _fake_get_user(request):
        return actor_holder["user"]

    monkeypatch.setattr(publishing_router, "get_current_user_from_request", _fake_get_user)
    monkeypatch.setattr("app.gateway.client_workspace.is_client_contact", lambda u: _async_bool(u.system_role == "client"))

    for k, v in _live_gbp_env("ws_alpha", [LOC_ALPHA]).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("GBP_DRY_RUN", "true")
    monkeypatch.setenv("BUFFER_API_KEY", "buf_secret_token")
    monkeypatch.setenv("BUFFER_DRY_RUN", "true")
    monkeypatch.setenv("BUFFER_WORKSPACE_CHANNELS", json.dumps({"ws_alpha": ["ch_alpha_1"]}))

    def _buf_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        if "GetOrganizations" in body["query"]:
            return httpx.Response(200, json={"data": {"account": {"id": "a1", "email": "ops@example.com", "organizations": [{"id": "org_1", "name": "Org 1"}]}}})
        return httpx.Response(
            200,
            json={
                "data": {
                    "channels": [
                        {"id": "ch_alpha_1", "name": "acme-li", "displayName": "Acme Co", "service": "linkedin", "isQueuePaused": False},
                        {"id": "ch_other", "name": "other", "displayName": "Other", "service": "linkedin", "isQueuePaused": False},
                    ]
                }
            },
        )

    def _gbp_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "oauth2.googleapis.com/token" in url:
            return _token_ok_response()
        if "localPosts" in url:
            return httpx.Response(200, json={"localPosts": []})
        if "reviews" in url:
            return httpx.Response(200, json={"averageRating": 5.0, "totalReviewCount": 2, "reviews": []})
        if "fetchMultiDailyMetricsTimeSeries" in url:
            return httpx.Response(200, json={"multiDailyMetricTimeSeries": []})
        if "locations/200001" in url:
            return httpx.Response(200, json={"name": "locations/200001", "title": "Acme Neighborhood Co"})
        return httpx.Response(404)

    from deerflow.integrations.buffer import BufferGraphQLClient

    monkeypatch.setattr(publishing_router, "_get_buffer_client", lambda: BufferGraphQLClient(env=os.environ, transport=_mock_gbp_transport(_buf_handler)))
    monkeypatch.setattr(publishing_router, "_get_gbp_client", lambda: GbpClient(env=os.environ, transport=_mock_gbp_transport(_gbp_handler)))

    client = TestClient(app)

    # 1) External client role gets 403
    actor_holder["user"] = SimpleNamespace(id="u-client", system_role="client")
    tok_u = set_current_user(actor_holder["user"])
    tok_s = set_storage_context(WorkspaceStorageContext(actor_user_id="u-client", storage_user_id="s-alpha", organization_id="ws_alpha"))
    try:
        r_client = client.get("/api/publishing/status")
        assert r_client.status_code == 403

        # 2) Workspace member gets ONLY ws_alpha channels & locations, no account_channel_count
        actor_holder["user"] = SimpleNamespace(id="u-member", system_role="user")
        r_user = client.get("/api/publishing/status")
        assert r_user.status_code == 200
        body = r_user.json()
        assert body["workspace_id"] == "ws_alpha"
        assert [c["id"] for c in body["buffer"]["channels"]] == ["ch_alpha_1"]
        assert body["buffer"]["account_channel_count"] is None
        assert [loc["name"] for loc in body["gbp"]["locations"]] == [LOC_ALPHA]

        # 3) Admin gets account_channel_count too
        actor_holder["user"] = SimpleNamespace(id="u-admin", system_role="admin")
        r_admin = client.get("/api/publishing/status")
        assert r_admin.status_code == 200
        assert r_admin.json()["buffer"]["account_channel_count"] == 2

        # 4) GBP overview succeeds for bound location and returns 404 for unbound foreign location
        r_ov = client.get("/api/publishing/gbp/overview")
        assert r_ov.status_code == 200
        assert r_ov.json()["location"]["title"] == "Acme Neighborhood Co"
        assert r_ov.json()["average_rating"] == 5.0

        r_foreign = client.get("/api/publishing/gbp/overview", params={"location_name": LOC_BETA})
        assert r_foreign.status_code == 404
    finally:
        reset_storage_context(tok_s)
        reset_current_user(tok_u)


async def _async_bool(val: bool) -> bool:
    return val


@async_test
async def test_propose_action_gbp_post_uses_active_shared_workspace_organization(monkeypatch, tmp_path):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from deerflow.persistence.approvals import PendingActionRepository
    from deerflow.persistence.approvals.model import PendingActionRow
    from deerflow.runtime.user_context import (
        WorkspaceStorageContext,
        reset_current_user,
        reset_storage_context,
        set_current_user,
        set_storage_context,
    )
    from deerflow.tools.builtins.propose_action_tool import propose_action

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'shared_approvals.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(PendingActionRow.metadata.create_all, tables=[PendingActionRow.__table__])
    sf = async_sessionmaker(engine, expire_on_commit=False)

    monkeypatch.setattr("deerflow.persistence.engine.get_session_factory", lambda: sf)

    shared_org = "org-shared-team-42"
    member_user = SimpleNamespace(id="member-u-1", system_role="user")
    tok_u = set_current_user(member_user)
    tok_s = set_storage_context(
        WorkspaceStorageContext(
            actor_user_id="member-u-1",
            storage_user_id="shared-storage-u-9",
            organization_id=shared_org,
        )
    )
    try:
        runtime = SimpleNamespace(context={"thread_id": "t-shared", "run_id": "r-shared", "agent_name": "momobot-max"})
        raw_out = await propose_action.coroutine(
            runtime=runtime,
            action_type="gbp_post",
            title="Weekly GBP update",
            target=LOC_ALPHA,
            payload={"summary": "Fresh seasonal maintenance checklist is available."},
        )
        out = json.loads(raw_out)
        assert out["status"] == "pending_approval"

        repo = PendingActionRepository(sf)
        visible = await repo.list(status="pending", user_id="shared-storage-u-9")
        assert len(visible) == 1
        row = visible[0]
        assert row["id"] == out["id"]
        assert row["organization_id"] == shared_org

        def _ok_handler(request: httpx.Request) -> httpx.Response:
            if "oauth2.googleapis.com/token" in str(request.url):
                return _token_ok_response()
            if request.method == "POST" and f"/{LOC_ALPHA}/localPosts" in str(request.url):
                return httpx.Response(
                    200,
                    json={"name": f"{LOC_ALPHA}/localPosts/post_shared_1", "state": "LIVE"},
                )
            return httpx.Response(404)

        env = _live_gbp_env(workspace_id=shared_org, locations=[LOC_ALPHA])
        adapter = GbpPostPublishAdapter(
            client_factory=lambda: GbpClient(env=env, transport=_mock_gbp_transport(_ok_handler)),
            env_getter=lambda: env,
        )
        # Transition pending -> approved first via repo, then execute adapter through real claim_gbp_execution
        approved = await repo.decide(row["id"], approve=True, decided_by="member-u-1", user_id="shared-storage-u-9")
        assert approved is not None
        outcome = await adapter.execute(approved)
        assert outcome.status == "executed"
        assert outcome.detail["post_name"] == f"{LOC_ALPHA}/localPosts/post_shared_1"
    finally:
        reset_storage_context(tok_s)
        reset_current_user(tok_u)
        await engine.dispose()


def test_resolve_gbp_effective_status_avoids_buffer_contradiction():
    from app.gateway.routers.publishing import (
        BufferChannelSummary,
        BufferStatusResponse,
        GbpStatusResponse,
        _resolve_gbp_effective_status,
    )

    buffer_gbp = BufferStatusResponse(
        configured=True,
        reachable=True,
        dry_run=False,
        workspace_bound=True,
        bound_channel_ids=["ch-gbp-1"],
        channels=[
            BufferChannelSummary(
                id="ch-gbp-1",
                service="googlebusiness",
                name="Example Home Services",
                display_name="Example Home Services",
            )
        ],
    )
    gbp_unconfigured = GbpStatusResponse(
        configured=False,
        reachable=False,
        dry_run=True,
        workspace_bound=False,
    )
    mode, summary = _resolve_gbp_effective_status(buffer_gbp, gbp_unconfigured)
    assert mode == "buffer_drafts_ready"
    assert "Example Home Services" in summary
    assert "via Buffer" in summary

    gbp_direct = GbpStatusResponse(
        configured=True,
        reachable=True,
        dry_run=False,
        workspace_bound=True,
        bound_location_names=[LOC_ALPHA],
    )
    mode_both, summary_both = _resolve_gbp_effective_status(buffer_gbp, gbp_direct)
    assert mode_both == "direct_and_buffer"
    assert "directly and through Buffer" in summary_both

    # Direct live + Buffer dry-run must state Buffer is in dry-run simulation mode.
    buffer_gbp_dry = buffer_gbp.model_copy(update={"dry_run": True})
    mode_both_dry, summary_both_dry = _resolve_gbp_effective_status(buffer_gbp_dry, gbp_direct)
    assert mode_both_dry == "direct_and_buffer"
    assert "dry-run simulation mode" in summary_both_dry

    # Direct bound but unreachable + Buffer GBP live stays buffer_drafts_ready and notes direct unreachability.
    gbp_unreachable = GbpStatusResponse(
        configured=True,
        reachable=False,
        dry_run=False,
        workspace_bound=True,
        bound_location_names=[LOC_ALPHA],
        error="HTTP 503",
    )
    mode_fallback, summary_fallback = _resolve_gbp_effective_status(buffer_gbp, gbp_unreachable)
    assert mode_fallback == "buffer_drafts_ready"
    assert "unreachable" in summary_fallback

    # Direct bound but unreachable + no Buffer reports direct_unavailable instead of not_connected.
    buffer_empty = BufferStatusResponse(
        configured=False,
        reachable=False,
        dry_run=True,
        workspace_bound=False,
    )
    mode_unavail, _ = _resolve_gbp_effective_status(buffer_empty, gbp_unreachable)
    assert mode_unavail == "direct_unavailable"

    # Paused Buffer GBP queue must not report drafts ready.
    buffer_paused = buffer_gbp.model_copy(
        update={
            "channels": [
                BufferChannelSummary(
                    id="ch-gbp-1",
                    service="googlebusiness",
                    name="Example Home Services",
                    display_name="Example Home Services",
                    is_queue_paused=True,
                )
            ]
        }
    )
    mode_paused, summary_paused = _resolve_gbp_effective_status(buffer_paused, gbp_unconfigured)
    assert mode_paused == "not_connected"
    assert "paused" in summary_paused

    # Control characters and oversized display names are sanitized and bounded.
    buffer_noisy = buffer_gbp.model_copy(
        update={
            "channels": [
                BufferChannelSummary(
                    id="ch-gbp-1",
                    service="googlebusiness",
                    name="Example",
                    display_name="Example\n\x00" + ("X" * 300),
                )
            ]
        }
    )
    _, summary_noisy = _resolve_gbp_effective_status(buffer_noisy, gbp_unconfigured)
    assert "\n" not in summary_noisy and "\x00" not in summary_noisy
    assert len(summary_noisy) < 350

    mode_direct, _ = _resolve_gbp_effective_status(buffer_empty, gbp_direct)
    assert mode_direct == "direct_only"

    mode_none, _ = _resolve_gbp_effective_status(buffer_empty, gbp_unconfigured)
    assert mode_none == "not_connected"

    # Regression for DB-001: unbound GBP channel in Buffer must NOT be reported as ready
    buffer_unbound_gbp = BufferStatusResponse(
        configured=True,
        reachable=True,
        dry_run=False,
        workspace_bound=True,
        bound_channel_ids=["ch-facebook"],
        channels=[
            BufferChannelSummary(
                id="ch-gbp",
                service="googlebusiness",
                name="Other Brand",
                display_name="Other Brand",
            )
        ],
    )
    mode_unbound, _ = _resolve_gbp_effective_status(buffer_unbound_gbp, gbp_unconfigured)
    assert mode_unbound == "not_connected"

    # Regression for Pass-2 DB-001: dry-run direct GBP must NOT be reported as live direct_only
    gbp_direct_dry_run = GbpStatusResponse(
        configured=True,
        reachable=True,
        dry_run=True,
        workspace_bound=True,
        bound_location_names=[LOC_ALPHA],
    )
    mode_dry, summary_dry = _resolve_gbp_effective_status(buffer_empty, gbp_direct_dry_run)
    assert mode_dry == "direct_dry_run"
    assert "dry-run simulation" in summary_dry
    assert "live reviews" not in summary_dry.lower()
