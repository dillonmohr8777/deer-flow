"""Unit and integration tests for Buffer GraphQL client and BufferPublishAdapter.

All HTTP traffic is mocked via ``httpx.MockTransport`` (zero live network calls).
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import Counter
from datetime import UTC, datetime
from itertools import product
from pathlib import Path
from typing import Any

import httpx
import pytest
from org_isolation_fixtures import org_world, org_world_pooled  # noqa: F401

from app.channels import slack_approvals as sa
from app.gateway import approval_adapters
from app.gateway.buffer_publish_adapter import BufferPublishAdapter

# Import before any fixture patches app.gateway.deps, or this module binds the patched auth helper when run alone.
from app.gateway.routers import approvals
from deerflow.approvals import InvalidPayloadError, validate_payload
from deerflow.integrations.buffer import (
    ACTION_TYPE,
    CREATE_POST_MUTATION,
    GET_CHANNELS_QUERY,
    GET_ORGANIZATIONS_QUERY,
    BufferAPIError,
    BufferAuthError,
    BufferGraphQLClient,
    BufferGraphQLError,
    BufferMutationError,
    BufferNetworkError,
    BufferNotConfiguredError,
    BufferOutcomeUnknownError,
    BufferRateLimitError,
    buffer_delivery,
    build_post_request,
    scrub_secret,
)

KEY = "buf_test_secret_token_987654321"
async_test = pytest.mark.asyncio
parametrize = pytest.mark.parametrize


def _action(
    target: str = "ch_gbp_001",
    payload: dict[str, Any] | None = None,
    action_id: str = "act_001",
    organization_id: str | None = "ws_default",
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": action_id,
        "action_type": ACTION_TYPE,
        "target": target,
        "title": "Weekly local post",
        "status": "approved",
        "payload": payload if payload is not None else {"service": "googlebusiness", "text": "Spring tune-ups open now.", "mode": "draft"},
    }
    if organization_id is not None:
        row["organization_id"] = organization_id
    return row


def _live_env(*channels: str, workspace_id: str = "ws_default", extra: dict[str, str] | None = None) -> dict[str, str]:
    bound = list(channels) or ["ch_gbp_001", "ch_1", "ch_fb"]
    env = {
        "BUFFER_API_KEY": KEY,
        "BUFFER_WORKSPACE_CHANNELS": json.dumps({workspace_id: bound}),
    }
    if extra:
        env.update(extra)
    return env


def _one_shot_claimer():
    claimed: set[str] = set()

    async def _claim(action_id: str, _user_id: str | None) -> dict[str, Any] | None:
        if action_id in claimed:
            return None
        claimed.add(action_id)
        return {"id": action_id, "status": "approved", "execution_result": {"provider": "buffer", "state": "outcome_unknown", "attempted": True}}

    return _claim


def _mock_transport(handler):
    captured: list[dict[str, Any]] = []

    async def _handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else {}
        captured.append(
            {
                "method": request.method,
                "url": str(request.url),
                "authorization": request.headers.get("authorization"),
                "content_type": request.headers.get("content-type"),
                "body": body,
            }
        )
        return handler(request, body)

    return httpx.MockTransport(_handle), captured


# --- Fail-closed & dry-run switches ------------------------------------------


@async_test
async def test_fail_closed_when_api_key_unset_makes_zero_http_calls():
    transport, captured = _mock_transport(lambda _req, _body: httpx.Response(200, json={"data": {}}))
    adapter = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key="", transport=transport),
        env_getter=lambda: {},
    )
    outcome = await adapter.execute(_action(payload={"service": "linkedin", "text": "Live post", "mode": "shareNow"}))

    assert outcome.status == "failed"
    assert outcome.detail["state"] == "unconfigured"
    assert outcome.detail["api_key_configured"] is False
    assert "BUFFER_API_KEY" in (outcome.error or "")
    assert captured == []


@async_test
async def test_client_fail_closed_when_api_key_whitespace():
    transport, captured = _mock_transport(lambda _req, _body: httpx.Response(200, json={"data": {}}))
    client = BufferGraphQLClient(api_key="   \n\t ", transport=transport)
    assert client.is_configured is False
    with pytest.raises(BufferNotConfiguredError):
        await client.list_organizations()
    assert captured == []


@async_test
async def test_dry_run_via_env_makes_zero_http_calls_and_cannot_be_disabled_by_payload(caplog):
    transport, captured = _mock_transport(lambda _req, _body: httpx.Response(200, json={"data": {}}))
    adapter = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=transport),
        env_getter=lambda: {"BUFFER_API_KEY": KEY, "BUFFER_DRY_RUN": "true"},
    )
    with caplog.at_level(logging.INFO):
        outcome = await adapter.execute(
            _action(
                target="ch_li_100",
                payload={
                    "service": "linkedin",
                    "text": "Dry run cannot be bypassed.",
                    "mode": "shareNow",
                    "dry_run": False,
                },
            )
        )

    assert outcome.status == "approved"
    assert outcome.error is None
    assert outcome.detail["state"] == "dry_run"
    assert outcome.detail["dry_run"] is True
    assert outcome.detail["api_key_configured"] is True
    assert outcome.detail["graphql_input"] == {
        "channelId": "ch_li_100",
        "schedulingType": "automatic",
        "mode": "shareNow",
        "text": "Dry run cannot be bypassed.",
    }
    assert captured == []
    assert KEY not in caplog.text
    assert "Buffer dry-run receipt" in caplog.text


@async_test
async def test_dry_run_via_payload_flag_without_api_key():
    transport, captured = _mock_transport(lambda _req, _body: httpx.Response(200, json={"data": {}}))
    adapter = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key="", transport=transport),
        env_getter=lambda: {},
    )
    outcome = await adapter.execute(
        _action(
            target="ch_gbp_002",
            payload={"service": "gbp", "text": "Preview update", "mode": "draft", "dry_run": True},
        )
    )

    assert outcome.status == "approved"
    assert outcome.detail["state"] == "dry_run"
    assert outcome.detail["api_key_configured"] is False
    assert outcome.detail["graphql_input"]["saveToDraft"] is True
    assert outcome.detail["graphql_input"]["mode"] == "addToQueue"
    assert captured == []

    camel = await adapter.execute(
        _action(
            target="ch_gbp_002",
            payload={"service": "gbp", "text": "Camel dryRun", "mode": "shareNow", "dryRun": True},
        )
    )
    assert camel.status == "approved"
    assert camel.detail["state"] == "dry_run"
    assert captured == []


@async_test
async def test_channel_allowlist_blocks_unlisted_channel_in_both_live_and_dry_run():
    transport, captured = _mock_transport(lambda _req, _body: httpx.Response(200, json={"data": {}}))
    adapter = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=transport),
        env_getter=lambda: {
            "BUFFER_API_KEY": KEY,
            "BUFFER_DRY_RUN": "true",
            "BUFFER_ALLOWED_CHANNEL_IDS": "ch_sandbox_1, ch_sandbox_2",
        },
    )
    blocked = await adapter.execute(_action(target="ch_prod_999", payload={"service": "linkedin", "text": "Wrong org"}))
    assert blocked.status == "failed"
    assert blocked.detail["state"] == "channel_not_allowed"
    assert "BUFFER_ALLOWED_CHANNEL_IDS" in (blocked.error or "")

    allowed = await adapter.execute(_action(target="ch_sandbox_2", payload={"service": "linkedin", "text": "Sandbox ok"}))
    assert allowed.status == "approved"
    assert allowed.detail["state"] == "dry_run"
    assert captured == []


# --- Channel listing (organizations + channels GraphQL queries) --------------


@async_test
async def test_list_channels_discovers_organizations_and_filters_services():
    def _handler(_request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        query = body.get("query", "")
        if "GetOrganizations" in query:
            assert query == GET_ORGANIZATIONS_QUERY
            return httpx.Response(
                200,
                json={
                    "data": {
                        "account": {
                            "id": "acct_1",
                            "email": "ops" + "@example.com",
                            "organizations": [
                                {"id": "org_1", "name": "Sandbox Org"},
                                {"id": "org_2", "name": "Second Org"},
                            ],
                        }
                    }
                },
            )
        if "GetChannels" in query:
            assert query == GET_CHANNELS_QUERY
            org_id = body["variables"]["organizationId"]
            if org_id == "org_1":
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            "channels": [
                                {
                                    "id": "ch_gbp",
                                    "name": "Acme Philly",
                                    "displayName": "Acme Philly GBP",
                                    "service": "googlebusiness",
                                    "avatar": "https://cdn.example.com/a.png",
                                    "isQueuePaused": False,
                                },
                                {
                                    "id": "ch_li",
                                    "name": "Acme LinkedIn",
                                    "displayName": "Acme Co",
                                    "service": "linkedin",
                                    "avatar": None,
                                    "isQueuePaused": True,
                                },
                            ]
                        }
                    },
                )
            return httpx.Response(
                200,
                json={
                    "data": {
                        "channels": [
                            {
                                "id": "ch_ig",
                                "name": "@acme",
                                "displayName": "Acme IG",
                                "service": "instagram",
                                "avatar": None,
                                "isQueuePaused": False,
                            },
                            {
                                "id": "ch_x",
                                "name": "@acmex",
                                "displayName": "Acme X",
                                "service": "twitter",
                                "avatar": None,
                                "isQueuePaused": False,
                            },
                        ]
                    }
                },
            )
        return httpx.Response(500, json={"error": "unexpected query"})

    transport, captured = _mock_transport(_handler)
    client = BufferGraphQLClient(api_key=KEY, transport=transport)

    all_channels = await client.list_channels()
    assert [c.id for c in all_channels] == ["ch_gbp", "ch_li", "ch_ig", "ch_x"]
    assert all_channels[0].organization_id == "org_1"
    assert all_channels[0].organization_name == "Sandbox Org"
    assert all_channels[1].is_queue_paused is True
    assert all(req["authorization"] == f"Bearer {KEY}" for req in captured)
    assert all(req["url"] == "https://api.buffer.com" for req in captured)

    gbp_and_x = await client.list_channels(services=["gbp", "x"])
    assert [(c.id, c.service) for c in gbp_and_x] == [("ch_gbp", "googlebusiness"), ("ch_x", "twitter")]


@async_test
async def test_list_channels_with_explicit_organization_id_skips_org_query():
    def _handler(_request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        assert "GetChannels" in body["query"]
        assert body["variables"] == {"organizationId": "org_pinned"}
        return httpx.Response(
            200,
            json={
                "data": {
                    "channels": [
                        {
                            "id": "ch_fb",
                            "name": "Acme FB",
                            "displayName": "Acme Page",
                            "service": "facebook",
                            "avatar": None,
                            "isQueuePaused": False,
                        }
                    ]
                }
            },
        )

    transport, captured = _mock_transport(_handler)
    client = BufferGraphQLClient(api_key=KEY, transport=transport)
    channels = await client.list_channels(organization_id="org_pinned")
    assert len(captured) == 1
    assert len(channels) == 1
    assert channels[0].to_dict()["service"] == "facebook"


# --- createPost across all 5 networks (GBP, LinkedIn, Facebook, IG, X) -------


@async_test
@parametrize(
    ("service_in", "expected_service", "payload_extra", "expected_input_subset"),
    [
        (
            "gbp",
            "googlebusiness",
            {
                "text": "Free HVAC inspection this week.",
                "mode": "customScheduled",
                "due_at": "2026-12-01T14:30:00-05:00",
                "metadata": {
                    "post_type": "post",
                    "cta_button": "BOOK",
                    "cta_link": "https://example.com/book",
                },
            },
            {
                "mode": "customScheduled",
                "dueAt": "2026-12-01T19:30:00Z",
                "metadata": {
                    "google": {
                        "type": "whats_new",
                        "detailsWhatsNew": {"button": "book", "link": "https://example.com/book"},
                    }
                },
            },
        ),
        (
            "linkedin",
            "linkedin",
            {
                "text": "How local contractors cut lead response time to 90 seconds.",
                "mode": "addToQueue",
                "metadata": {
                    "first_comment": "Full breakdown: https://example.com/guide",
                    "link_attachment": {"url": "https://example.com/guide", "title": "Response Guide"},
                },
            },
            {
                "mode": "addToQueue",
                "metadata": {
                    "linkedin": {
                        "firstComment": "Full breakdown: https://example.com/guide",
                        "linkAttachment": {"url": "https://example.com/guide", "title": "Response Guide"},
                    }
                },
            },
        ),
        (
            "facebook",
            "facebook",
            {
                "text": "Before and after patio install in Main Line.",
                "mode": "shareNow",
                "assets": [{"type": "image", "url": "https://cdn.example.com/patio.jpg"}],
                "metadata": {"type": "post", "first_comment": "Book an estimate at example.com"},
            },
            {
                "mode": "shareNow",
                "assets": [{"image": {"url": "https://cdn.example.com/patio.jpg"}}],
                "metadata": {
                    "facebook": {
                        "type": "post",
                        "firstComment": "Book an estimate at example.com",
                    }
                },
            },
        ),
        (
            "instagram",
            "instagram",
            {
                "text": "New roof finished before the storm.",
                "mode": "draft",
                "assets": [{"image": {"url": "https://cdn.example.com/roof.jpg"}}],
                "metadata": {
                    "instagram": {
                        "shouldShareToFeed": True,
                        "firstComment": "#phillycontractors",
                        "isAiGenerated": False,
                    }
                },
            },
            {
                "mode": "addToQueue",
                "saveToDraft": True,
                "assets": [{"image": {"url": "https://cdn.example.com/roof.jpg"}}],
                "metadata": {
                    "instagram": {
                        "type": "post",
                        "shouldShareToFeed": True,
                        "firstComment": "#phillycontractors",
                        "isAiGenerated": False,
                    }
                },
            },
        ),
        (
            "x",
            "twitter",
            {
                "text": "Shipping Buffer publishing behind MomoBot approvals.",
                "mode": "shareNext",
                "assets": [{"type": "video", "url": "https://cdn.example.com/demo.mp4", "metadata": {"thumbnailOffset": 1000}}],
            },
            {
                "mode": "shareNext",
                "assets": [{"video": {"url": "https://cdn.example.com/demo.mp4", "metadata": {"thumbnailOffset": 1000}}}],
            },
        ),
    ],
)
async def test_adapter_publishes_all_five_platforms_with_exact_receipt(
    service_in: str,
    expected_service: str,
    payload_extra: dict[str, Any],
    expected_input_subset: dict[str, Any],
    caplog,
):
    def _handler(_request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        query = body.get("query", "")
        if "GetOrganizations" in query:
            return httpx.Response(200, json={"data": {"account": {"id": "acc_1", "organizations": [{"id": "org_1", "name": "Test Org"}]}}})
        if "GetChannels" in query:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "channels": [
                            {"id": f"ch_{expected_service}", "name": "test", "displayName": "Test", "service": expected_service, "isQueuePaused": False}
                        ]
                    }
                },
            )
        assert query == CREATE_POST_MUTATION
        post_input = body["variables"]["input"]
        return httpx.Response(
            200,
            json={
                "data": {
                    "createPost": {
                        "__typename": "PostActionSuccess",
                        "post": {
                            "id": f"post_{expected_service}_01",
                            "text": post_input.get("text", ""),
                            "status": "draft" if post_input.get("saveToDraft") else "scheduled",
                            "dueAt": post_input.get("dueAt"),
                            "externalLink": f"https://social.example.com/{expected_service}/post_01",
                        },
                    }
                }
            },
        )

    transport, captured = _mock_transport(_handler)
    adapter = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=transport),
        env_getter=lambda: _live_env(f"ch_{expected_service}"),
        claim_execution=_one_shot_claimer(),
    )

    payload = {"service": service_in, **payload_extra}
    with caplog.at_level(logging.INFO):
        outcome = await adapter.execute(_action(target=f"ch_{expected_service}", payload=payload, action_id=f"act_{expected_service}"))

    assert outcome.status == "executed"
    assert outcome.error is None
    assert len(captured) == 3
    assert all(req["authorization"] == f"Bearer {KEY}" for req in captured)
    sent_input = captured[-1]["body"]["variables"]["input"]
    assert sent_input["channelId"] == f"ch_{expected_service}"
    assert sent_input["schedulingType"] == "automatic"
    for key, expected_val in expected_input_subset.items():
        assert sent_input[key] == expected_val

    receipt = outcome.detail
    assert receipt["provider"] == "buffer"
    expected_state = "draft_saved" if sent_input.get("saveToDraft") else "scheduled"
    assert receipt["state"] == expected_state
    assert receipt["action_id"] == f"act_{expected_service}"
    assert receipt["channel_id"] == f"ch_{expected_service}"
    assert receipt["service"] == expected_service
    assert receipt["post_id"] == f"post_{expected_service}_01"
    assert receipt["external_link"] == f"https://social.example.com/{expected_service}/post_01"
    assert receipt["http_status"] == 200
    assert isinstance(receipt["elapsed_ms"], int)
    assert receipt["dry_run"] is False
    assert "Buffer publish receipt" in caplog.text
    assert KEY not in caplog.text
    assert KEY not in json.dumps(receipt)


# --- Validation edge cases ---------------------------------------------------


@parametrize(
    ("target", "payload", "expected_msg"),
    [
        ("", {"service": "linkedin", "text": "No channel"}, "channel_id"),
        ("ch_1", {"service": "linkedin", "channel_id": "ch_2", "text": "Mismatch"}, "must match"),
        ("https://example.com/media?sig=secret123", {"service": "linkedin", "text": "URL target"}, "alphanumeric"),
        ("ch_1", {"service": "myspace", "text": "Unknown"}, "Unsupported Buffer service"),
        ("ch_1", {"service": "linkedin", "text": "   "}, "non-empty payload.text or at least one asset"),
        ("ch_1", {"service": "instagram", "text": "No media"}, "at least one image or video asset"),
        ("ch_1", {"service": "linkedin", "text": "Sched", "mode": "customScheduled"}, "requires payload.due_at"),
        ("ch_1", {"service": "linkedin", "text": "Naive ts", "mode": "customScheduled", "due_at": "2026-12-01T12:00:00"}, "timezone"),
        ("ch_1", {"service": "linkedin", "text": "Extra ts", "mode": "shareNow", "due_at": "2026-12-01T12:00:00Z"}, "only valid with mode='customScheduled'"),
        ("ch_1", {"service": "linkedin", "text": "Conflict", "mode": "shareNow", "save_to_draft": True}, "conflicts"),
        ("ch_1", {"service": "linkedin", "text": "Conflict2", "mode": "draft", "save_to_draft": False}, "conflicts"),
        ("ch_1", {"service": "facebook", "text": "Bad URL", "assets": [{"type": "image", "url": "file:///etc/passwd"}]}, "http:// or https://"),
        ("ch_1", {"service": "facebook", "text": "Bad IPv6", "assets": [{"type": "image", "url": "https://[bad"}]}, "not a valid HTTP\\(S\\) URL"),
        ("ch_1", {"service": "facebook", "text": "Bad Port", "assets": [{"type": "image", "url": "https://cdn.example.com:abc/img.jpg"}]}, "not a valid HTTP\\(S\\) URL"),
        (
            "ch_1",
            {"service": "facebook", "text": "Cred URL", "assets": [{"type": "image", "url": "https://user:pass" + "@cdn.example.com/a.jpg"}]},
            "embedded credentials",
        ),
        (
            "ch_1",
            {
                "service": "linkedin",
                "text": "Both",
                "assets": [{"type": "image", "url": "https://cdn.example.com/a.jpg"}],
                "metadata": {"link_attachment": {"url": "https://example.com"}},
            },
            "cannot be combined",
        ),
        ("ch_1", {"service": "twitter", "text": "Leak", "api_key": "should-fail"}, "Credential-bearing"),
        ("ch_1", {"service": "gbp", "text": "Bad GBP", "metadata": {"post_type": "invalid"}}, "Google Business Profile post type"),
        (
            "ch_1",
            {
                "service": "gbp",
                "text": "Mixed metadata",
                "metadata": {"google": {"type": "offer"}, "campaign": "Q4"},
            },
            "cannot mix service blocks",
        ),
        (
            "ch_1",
            {"service": "linkedin", "text": "Unknown field", "metadata": {"unknown_key": "value"}},
            "Unsupported linkedin metadata fields",
        ),
        (
            "ch_1",
            {
                "service": "gbp",
                "text": "Conflicting CTA",
                "metadata": {"detailsWhatsNew": {"button": "BOOK"}, "cta_link": "https://example.com/book"},
            },
            "cannot combine detailsWhatsNew",
        ),
        (
            "ch_1",
            {"service": "linkedin", "text": "Conflicting dryRun", "dry_run": False, "dryRun": True},
            "cannot specify both dry_run and dryRun",
        ),
        (
            "ch_1",
            {"service": "linkedin", "text": "Unknown top field", "unexpected_flag": True},
            "Unsupported Buffer post payload fields",
        ),
    ],
)
def test_validation_rejects_invalid_payloads(target: str, payload: dict[str, Any], expected_msg: str):
    with pytest.raises(InvalidPayloadError, match=expected_msg):
        validate_payload(ACTION_TYPE, target, payload)


def test_gbp_offer_and_event_metadata_validation():
    req = build_post_request(
        "ch_gbp_9",
        {
            "service": "google_business_profile",
            "text": "20% off roof tune-up.",
            "mode": "draft",
            "metadata": {
                "type": "offer",
                "title": "Winter Roof Special",
                "detailsOffer": {"code": "ROOF20", "link": "https://example.com/offer"},
            },
        },
    )
    assert req.to_graphql_input()["metadata"] == {
        "google": {
            "type": "offer",
            "title": "Winter Roof Special",
            "detailsOffer": {"code": "ROOF20", "link": "https://example.com/offer"},
        }
    }

    event_req = build_post_request(
        "ch_gbp_9",
        {
            "service": "gbp",
            "text": "Open House Saturday.",
            "mode": "draft",
            "metadata": {
                "type": "event",
                "title": "Spring Open House",
                "detailsEvent": {
                    "title": "Spring Open House",
                    "button": "SIGNUP",
                    "link": "https://example.com/rsvp",
                    "startDate": "2026-12-05T14:00:00Z",
                },
            },
        },
    )
    assert event_req.to_graphql_input()["metadata"] == {
        "google": {
            "type": "event",
            "title": "Spring Open House",
            "detailsEvent": {
                "title": "Spring Open House",
                "button": "signup",
                "link": "https://example.com/rsvp",
                "startDate": "2026-12-05T14:00:00Z",
                "isFullDayEvent": False,
            },
        }
    }

    # Facebook and Instagram default required schema fields (`type`, `shouldShareToFeed`).
    fb_req = build_post_request("ch_fb_1", {"service": "facebook", "text": "Hi", "metadata": {"first_comment": "Details"}})
    assert fb_req.to_graphql_input()["metadata"] == {"facebook": {"type": "post", "firstComment": "Details"}}
    ig_req = build_post_request(
        "ch_ig_1",
        {
            "service": "instagram",
            "text": "Reel",
            "assets": [{"type": "video", "url": "https://cdn.example.com/v.mp4"}],
            "metadata": {"type": "reel"},
        },
    )
    assert ig_req.to_graphql_input()["metadata"] == {"instagram": {"type": "reel", "shouldShareToFeed": True}}

    # Twitter live schema fields (isAiGenerated, retweet, thread) and document required fields.
    x_req = build_post_request(
        "ch_x_1",
        {
            "service": "x",
            "text": "Thread start",
            "metadata": {"is_ai_generated": False, "thread": [{"text": "Reply 2"}]},
        },
    )
    assert x_req.to_graphql_input()["metadata"] == {
        "twitter": {"isAiGenerated": False, "thread": [{"assets": [], "text": "Reply 2"}]}
    }
    doc_req = build_post_request(
        "ch_li_1",
        {
            "service": "linkedin",
            "text": "Deck",
            "assets": [
                {
                    "type": "document",
                    "url": "https://cdn.example.com/deck.pdf",
                    "title": "Q4 Playbook",
                    "thumbnail_url": "https://cdn.example.com/deck.png",
                }
            ],
        },
    )
    assert doc_req.to_graphql_input()["assets"] == [
        {
            "document": {
                "url": "https://cdn.example.com/deck.pdf",
                "thumbnailUrl": "https://cdn.example.com/deck.png",
                "title": "Q4 Playbook",
            }
        }
    ]


# --- Error taxonomy, outcome_unknown & zero-secret-leak ----------------------


@async_test
async def test_mutation_error_and_secret_scrubbing(caplog):
    def _handler(_request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        query = body.get("query", "")
        if "GetOrganizations" in query:
            return httpx.Response(200, json={"data": {"account": {"id": "acc_1", "organizations": [{"id": "org_1", "name": "Test Org"}]}}})
        if "GetChannels" in query:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "channels": [
                            {"id": "ch_1", "name": "li", "displayName": "LI", "service": "linkedin", "isQueuePaused": False},
                            {"id": "ch_gbp_001", "name": "li2", "displayName": "LI2", "service": "linkedin", "isQueuePaused": False},
                        ]
                    }
                },
            )
        return httpx.Response(
            200,
            json={
                "data": {
                    "createPost": {
                        "__typename": "LimitReachedError",
                        "message": f"Queue limit reached for token Bearer {KEY} asset https://cdn.example.com/a.jpg?X-Amz-Signature=sig_leak_777",
                    }
                }
            },
        )

    transport, _ = _mock_transport(_handler)
    adapter = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=transport),
        env_getter=_live_env,
        claim_execution=_one_shot_claimer(),
    )
    with caplog.at_level(logging.WARNING):
        outcome = await adapter.execute(_action(payload={"service": "linkedin", "text": "Hit cap", "mode": "addToQueue"}))

    assert outcome.status == "failed"
    assert outcome.detail["state"] == "mutation_rejected"
    assert outcome.detail["error_type"] == "LimitReachedError"
    assert "LimitReachedError" in (outcome.error or "")
    assert "[redacted]" in (outcome.error or "")
    assert KEY not in (outcome.error or "")
    assert "sig_leak_777" not in (outcome.error or "")
    assert KEY not in caplog.text
    assert "sig_leak_777" not in caplog.text

    with pytest.raises(BufferMutationError) as exc_mut:
        await BufferGraphQLClient(api_key=KEY, transport=transport).create_post(build_post_request("ch_1", {"service": "linkedin", "text": "Hit cap", "mode": "addToQueue"}))
    assert exc_mut.value.error_type == "LimitReachedError"
    assert KEY not in str(exc_mut.value)


def test_client_rejects_insecure_remote_api_url_and_embedded_credentials():
    with pytest.raises(InvalidPayloadError, match="https://"):
        BufferGraphQLClient(api_key=KEY, api_url="http://api.buffer.com")
    with pytest.raises(InvalidPayloadError, match="embedded credentials"):
        BufferGraphQLClient(api_key=KEY, api_url="https://user:pass" + "@api.buffer.com")
    # Loopback HTTP is permitted for local mock testing.
    local = BufferGraphQLClient(api_key=KEY, api_url="http://127.0.0.1:8787")
    assert local.api_url == "http://127.0.0.1:8787"


@async_test
async def test_http_401_429_502_and_graphql_errors():
    # 401
    t401, _ = _mock_transport(lambda _r, _b: httpx.Response(401, json={"error": "unauthorized"}))
    a401 = BufferPublishAdapter(client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=t401), env_getter=_live_env, claim_execution=_one_shot_claimer())
    r401 = await a401.execute(_action())
    assert r401.status == "failed" and r401.detail["state"] == "auth_failed"

    # 429 with Retry-After
    t429, _ = _mock_transport(lambda _r, _b: httpx.Response(429, headers={"Retry-After": "60"}, json={"error": "slow down"}))
    a429 = BufferPublishAdapter(client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=t429), env_getter=_live_env, claim_execution=_one_shot_claimer())
    r429 = await a429.execute(_action())
    assert r429.status == "failed" and r429.detail["state"] == "rate_limited" and r429.detail["retry_after"] == "60"

    # 502
    t502, _ = _mock_transport(lambda _r, _b: httpx.Response(502, text="Bad Gateway"))
    a502 = BufferPublishAdapter(client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=t502), env_getter=_live_env, claim_execution=_one_shot_claimer())
    r502 = await a502.execute(_action())
    assert r502.status == "failed" and r502.detail["state"] == "api_error" and r502.detail["http_status"] == 502

    # Top-level GraphQL errors
    tgql, _ = _mock_transport(lambda _r, _b: httpx.Response(200, json={"errors": [{"message": "Invalid field"}]}))
    agql = BufferPublishAdapter(client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=tgql), env_getter=_live_env, claim_execution=_one_shot_claimer())
    rgql = await agql.execute(_action())
    assert rgql.status == "failed" and rgql.detail["state"] == "graphql_error" and "Invalid field" in (rgql.error or "")

    # Direct client error types
    with pytest.raises(BufferAuthError):
        await BufferGraphQLClient(api_key=KEY, transport=t401).list_organizations()
    with pytest.raises(BufferRateLimitError) as exc_rl:
        await BufferGraphQLClient(api_key=KEY, transport=t429).list_organizations()
    assert exc_rl.value.retry_after == "60"
    with pytest.raises(BufferAPIError):
        await BufferGraphQLClient(api_key=KEY, transport=t502).list_organizations()
    with pytest.raises(BufferGraphQLError):
        await BufferGraphQLClient(api_key=KEY, transport=tgql).list_organizations()


@async_test
async def test_read_timeout_on_mutation_returns_outcome_unknown_while_connect_error_fails():
    async def _timeout_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        query = body.get("query", "")
        if "GetOrganizations" in query:
            return httpx.Response(200, json={"data": {"account": {"id": "acc_1", "organizations": [{"id": "org_1", "name": "Test Org"}]}}})
        if "GetChannels" in query:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "channels": [
                            {"id": "ch_1", "name": "li", "displayName": "LI", "service": "linkedin", "isQueuePaused": False},
                            {"id": "ch_gbp_001", "name": "gbp", "displayName": "GBP", "service": "googlebusiness", "isQueuePaused": False},
                        ]
                    }
                },
            )
        raise httpx.ReadTimeout("timed out waiting for Buffer")

    async def _connect_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("dns failure")

    timeout_client = BufferGraphQLClient(api_key=KEY, transport=httpx.MockTransport(_timeout_handler))
    timeout_adapter = BufferPublishAdapter(client_factory=lambda: timeout_client, env_getter=_live_env, claim_execution=_one_shot_claimer())
    out_unknown = await timeout_adapter.execute(_action())
    assert out_unknown.status == "approved"
    assert out_unknown.detail["state"] == "outcome_unknown"
    assert (out_unknown.error or "").startswith("outcome_unknown:")

    connect_client = BufferGraphQLClient(api_key=KEY, transport=httpx.MockTransport(_connect_handler))
    connect_adapter = BufferPublishAdapter(client_factory=lambda: connect_client, env_getter=_live_env, claim_execution=_one_shot_claimer())
    out_net = await connect_adapter.execute(_action())
    assert out_net.status == "failed"
    assert out_net.detail["state"] == "network_error"

    with pytest.raises(BufferOutcomeUnknownError):
        await timeout_client.create_post(build_post_request("ch_1", {"service": "linkedin", "text": "Hi"}))
    with pytest.raises(BufferNetworkError):
        await connect_client.create_post(build_post_request("ch_1", {"service": "linkedin", "text": "Hi"}))


@async_test
async def test_daybreak_security_regressions_service_mismatch_allowlist_empty_metadata_5xx():
    # 1) Cross-service mismatch blocks BEFORE createPost is sent.
    def _mismatch_handler(_request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        query = body.get("query", "")
        if "GetOrganizations" in query:
            return httpx.Response(200, json={"data": {"account": {"id": "acc_1", "organizations": [{"id": "org_1", "name": "Org"}]}}})
        if "GetChannels" in query:
            return httpx.Response(
                200,
                json={"data": {"channels": [{"id": "ch_fb", "name": "fb", "displayName": "FB", "service": "facebook", "isQueuePaused": False}]}},
            )
        raise AssertionError("createPost must never be invoked when channel service mismatches")

    t_mis, cap_mis = _mock_transport(_mismatch_handler)
    a_mis = BufferPublishAdapter(client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=t_mis), env_getter=_live_env, claim_execution=_one_shot_claimer())
    res_mis = await a_mis.execute(_action(target="ch_fb", payload={"service": "linkedin", "text": "Wrong channel"}))
    assert res_mis.status == "failed"
    assert res_mis.detail["state"] == "mutation_rejected"
    assert res_mis.detail["error_type"] == "ChannelServiceMismatch"
    assert len(cap_mis) == 2

    # 2) Whitespace/comma-only BUFFER_ALLOWED_CHANNEL_IDS fails closed (never falls open).
    t_empty, cap_empty = _mock_transport(lambda _r, _b: httpx.Response(200, json={"data": {}}))
    a_empty = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=t_empty),
        env_getter=lambda: {"BUFFER_API_KEY": KEY, "BUFFER_ALLOWED_CHANNEL_IDS": " , , "},
    )
    res_empty = await a_empty.execute(_action(target="ch_any", payload={"service": "linkedin", "text": "Blocked"}))
    assert res_empty.status == "failed"
    assert res_empty.detail["state"] == "channel_not_allowed"
    assert cap_empty == []

    # 3) Explicit empty metadata={} is accepted as absent optional metadata.
    req_empty_meta = build_post_request("ch_1", {"service": "linkedin", "text": "Empty meta ok", "metadata": {}})
    assert "metadata" not in req_empty_meta.to_graphql_input()

    # 4) HTTP 5xx on createPost mutation returns outcome_unknown (prevents duplicate reposts).
    def _502_mut_handler(_request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        query = body.get("query", "")
        if "GetOrganizations" in query:
            return httpx.Response(200, json={"data": {"account": {"id": "acc_1", "organizations": [{"id": "org_1", "name": "Org"}]}}})
        if "GetChannels" in query:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "channels": [
                            {"id": "ch_1", "name": "li", "displayName": "LI", "service": "linkedin", "isQueuePaused": False},
                            {"id": "ch_gbp_001", "name": "li2", "displayName": "LI2", "service": "linkedin", "isQueuePaused": False},
                        ]
                    }
                },
            )
        return httpx.Response(502, text="Bad Gateway")

    t_502, _ = _mock_transport(_502_mut_handler)
    a_502 = BufferPublishAdapter(client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=t_502), env_getter=_live_env, claim_execution=_one_shot_claimer())
    res_502 = await a_502.execute(_action(target="ch_1", payload={"service": "linkedin", "text": "May have landed"}))
    assert res_502.status == "approved"
    assert res_502.detail["state"] == "outcome_unknown"
    assert (res_502.error or "").startswith("outcome_unknown:")


# --- Approvals wiring & Slack DM web-only guard ------------------------------


@async_test
async def test_execute_approved_routes_buffer_post_and_fails_closed_without_key(monkeypatch):
    monkeypatch.delenv("BUFFER_API_KEY", raising=False)
    monkeypatch.delenv("BUFFER_DRY_RUN", raising=False)
    outcome = await approval_adapters.execute_approved(_action(payload={"service": "gbp", "text": "Update", "mode": "shareNow"}))
    assert outcome.status == "failed"
    assert outcome.detail["state"] == "unconfigured"


@async_test
async def test_slack_approvals_dm_treats_buffer_post_as_web_only():
    cfg = sa.parse_config({"enabled": True, "user_ids": ["U1"], "base_url": "https://momo.example"})
    row = {
        "id": "buf123",
        "action_type": ACTION_TYPE,
        "title": "GBP Update",
        "target": "ch_gbp_001",
        "payload": {"service": "googlebusiness", "text": "Open Saturday 8-5."},
        "status": "pending",
        "agent_name": "momo",
        "user_id": "owner",
    }
    text, blocks = sa.build_message(row, cfg)
    assert "Approval needed in MomoBot" in text
    assert all(b.get("type") != "actions" for b in blocks)
    assert "https://momo.example/workspace/approvals?id=buf123" in blocks[2]["elements"][0]["text"]

    class _FakeStore:
        def __init__(self) -> None:
            self.calls: list[Any] = []

        async def get(self, _action_id: str) -> dict[str, Any]:
            return row

        async def decide(self, *_args: Any, **_kwargs: Any) -> None:
            self.calls.append("called")
            return None

    store = _FakeStore()
    press = sa.ParsedAction(verb="approve", item_id="buf123", user_id="U1", channel="D1", message_ts="1.2", blocks=[])
    result = await sa.route_action(press, cfg, store)
    assert result.kind == "web_only"
    assert "https://momo.example/workspace/approvals?id=buf123" in result.text
    assert store.calls == []


def test_scrub_secret_redacts_key_and_bearer():
    raw = f"Error with Bearer {KEY} and " + "api_" + "key=abc123456"
    cleaned = scrub_secret(raw, KEY)
    assert KEY not in cleaned
    assert "abc123456" not in cleaned
    assert "[redacted]" in cleaned


@async_test
async def test_workspace_binding_blocks_cross_workspace_and_multi_org_discovery():
    def _multi_org_handler(_request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        query = body.get("query", "")
        if "GetOrganizations" in query:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "account": {
                            "id": "acc_1",
                            "organizations": [
                                {"id": "org_alpha", "name": "Alpha"},
                                {"id": "org_beta", "name": "Beta"},
                            ],
                        }
                    }
                },
            )
        if "GetChannels" in query:
            org_id = body["variables"]["organizationId"]
            if org_id == "org_alpha":
                return httpx.Response(
                    200,
                    json={"data": {"channels": [{"id": "ch_alpha", "name": "A", "displayName": "A", "service": "linkedin", "isQueuePaused": False}]}},
                )
            return httpx.Response(
                200,
                json={"data": {"channels": [{"id": "ch_beta", "name": "B", "displayName": "B", "service": "linkedin", "isQueuePaused": False}]}},
            )
        return httpx.Response(
            200,
            json={
                "data": {
                    "createPost": {
                        "__typename": "PostActionSuccess",
                        "post": {"id": "post_alpha_1", "text": "Scoped", "status": "scheduled", "dueAt": None, "externalLink": None},
                    }
                }
            },
        )

    # 1) Unbound multi-org client refuses account-wide channel discovery.
    t_multi, cap_multi = _mock_transport(_multi_org_handler)
    client_multi = BufferGraphQLClient(api_key=KEY, transport=t_multi)
    with pytest.raises(BufferMutationError) as exc_org:
        await client_multi.create_post(build_post_request("ch_beta", {"service": "linkedin", "text": "Unbound"}))
    assert exc_org.value.error_type == "OrganizationBindingRequired"
    assert len(cap_multi) == 1

    # 2) Approval without workspace_id fails closed on live publish.
    t_missing_ws, cap_missing_ws = _mock_transport(_multi_org_handler)
    adapter_missing_ws = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=t_missing_ws),
        env_getter=lambda: {"BUFFER_API_KEY": KEY, "BUFFER_WORKSPACE_CHANNELS": json.dumps({"ws_alpha": ["ch_alpha"]})},
    )
    res_missing_ws = await adapter_missing_ws.execute(_action(target="ch_alpha", payload={"service": "linkedin", "text": "No WS"}, organization_id=None))
    assert res_missing_ws.status == "failed"
    assert res_missing_ws.detail["state"] in {"workspace_not_bound", "workspace_channel_not_allowed"}
    assert cap_missing_ws == []

    # 2b) Approval without workspace_id fails closed even when BUFFER_WORKSPACE_CHANNELS is unset.
    t_no_ws_no_cfg, cap_no_ws_no_cfg = _mock_transport(_multi_org_handler)
    adapter_no_ws_no_cfg = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=t_no_ws_no_cfg),
        env_getter=lambda: {"BUFFER_API_KEY": KEY},
    )
    res_no_ws_no_cfg = await adapter_no_ws_no_cfg.execute(_action(target="ch_alpha", payload={"service": "linkedin", "text": "No WS"}, organization_id=None))
    assert res_no_ws_no_cfg.status == "failed"
    assert res_no_ws_no_cfg.detail["state"] == "workspace_not_bound"
    assert cap_no_ws_no_cfg == []

    # 2c) BUFFER_WORKSPACE_ORGANIZATIONS alone (without BUFFER_WORKSPACE_CHANNELS) still fails closed on live publish.
    t_org_only, cap_org_only = _mock_transport(_multi_org_handler)
    adapter_org_only = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=t_org_only),
        env_getter=lambda: {"BUFFER_API_KEY": KEY, "BUFFER_WORKSPACE_ORGANIZATIONS": json.dumps({"ws_alpha": "org_alpha"})},
    )
    ws_action = {**_action(target="ch_alpha", payload={"service": "linkedin", "text": "Scoped"}), "organization_id": "ws_alpha"}
    res_org_only = await adapter_org_only.execute(ws_action)
    assert res_org_only.status == "failed"
    assert res_org_only.detail["state"] == "workspace_not_bound"
    assert cap_org_only == []

    # 2d) Approval carrying workspace_id fails closed if no workspace binding map is configured.
    t_unbound, cap_unbound = _mock_transport(_multi_org_handler)
    adapter_unbound = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=t_unbound),
        env_getter=lambda: {"BUFFER_API_KEY": KEY},
    )
    res_unbound = await adapter_unbound.execute(ws_action)
    assert res_unbound.status == "failed"
    assert res_unbound.detail["state"] == "workspace_not_bound"
    assert cap_unbound == []

    # 3) Explicit workspace channel + org binding blocks cross-workspace channel and allows own channel.
    env_bound = {
        "BUFFER_API_KEY": KEY,
        "BUFFER_WORKSPACE_CHANNELS": json.dumps({"ws_alpha": ["ch_alpha"], "ws_beta": ["ch_beta"]}),
        "BUFFER_WORKSPACE_ORGANIZATIONS": json.dumps({"ws_alpha": "org_alpha", "ws_beta": "org_beta"}),
    }
    t_bound, cap_bound = _mock_transport(_multi_org_handler)
    adapter_bound = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=t_bound),
        env_getter=lambda: env_bound,
        claim_execution=_one_shot_claimer(),
    )
    cross = await adapter_bound.execute({**_action(target="ch_beta", payload={"service": "linkedin", "text": "Cross"}), "organization_id": "ws_alpha"})
    assert cross.status == "failed"
    assert cross.detail["state"] == "workspace_channel_not_allowed"
    assert cap_bound == []

    allowed = await adapter_bound.execute(ws_action)
    assert allowed.status == "executed"
    assert allowed.detail["post_id"] == "post_alpha_1"
    # Skips GetOrganizations completely because org_alpha is pinned directly.
    assert [c["body"]["query"] for c in cap_bound] == [GET_CHANNELS_QUERY, CREATE_POST_MUTATION]
    assert cap_bound[0]["body"]["variables"] == {"organizationId": "org_alpha"}


@async_test
@parametrize(
    "mutation_response",
    [
        httpx.Response(200, json={"data": {}}),
        httpx.Response(200, json={"data": {"createPost": {"__typename": "PostActionSuccess", "post": {}}}}),
        httpx.Response(
            200,
            json={
                "errors": [{"message": "Partial downstream error"}],
                "data": {"createPost": {"__typename": "PostActionSuccess", "post": {"id": "post_1"}}},
            },
        ),
        httpx.Response(200, json={"errors": [{"message": "Field error"}], "data": {"createPost": None}}),
        httpx.Response(200, json={"errors": [{"message": "Resolver error without data"}]}),
        httpx.Response(200, json={"data": {"createPost": {"__typename": "UnexpectedUnionVariant"}}}),
        httpx.Response(200, text="not-valid-json"),
    ],
)
async def test_ambiguous_post_mutation_responses_return_outcome_unknown(mutation_response: httpx.Response):
    def _handler(_request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        query = body.get("query", "")
        if "GetOrganizations" in query:
            return httpx.Response(200, json={"data": {"account": {"id": "acc_1", "organizations": [{"id": "org_1", "name": "Org"}]}}})
        if "GetChannels" in query:
            return httpx.Response(
                200,
                json={"data": {"channels": [{"id": "ch_1", "name": "li", "displayName": "LI", "service": "linkedin", "isQueuePaused": False}]}},
            )
        return mutation_response

    transport, _ = _mock_transport(_handler)
    adapter = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=transport),
        env_getter=_live_env,
        claim_execution=_one_shot_claimer(),
    )
    outcome = await adapter.execute(_action(target="ch_1", payload={"service": "linkedin", "text": "Ambiguous"}))
    assert outcome.status == "approved"
    assert outcome.detail["state"] == "outcome_unknown"
    assert (outcome.error or "").startswith("outcome_unknown:")


@async_test
async def test_dry_run_receipt_redacts_signed_asset_and_metadata_url_query_params():
    transport, captured = _mock_transport(lambda _r, _b: httpx.Response(200, json={"data": {}}))
    adapter = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=transport),
        env_getter=lambda: {"BUFFER_API_KEY": KEY, "BUFFER_DRY_RUN": "true"},
    )
    signed_param = "access_" + "token=topsecret999"
    outcome = await adapter.execute(
        _action(
            target="ch_fb_01",
            payload={
                "service": "facebook",
                "text": f"Preview with signed link https://cdn.example.com/dl?{signed_param}",
                "assets": [{"type": "image", "url": "https://cdn.example.com/media/patio.jpg?X-Amz-Signature=sig12345&sig=abc"}],
                "metadata": {"type": "post", "first_comment": f"Check https://example.com/p?sig=xyz {KEY}"},
            },
        )
    )
    assert outcome.status == "approved"
    assert outcome.detail["state"] == "dry_run"
    assert captured == []
    serialized = json.dumps(outcome.detail)
    assert "sig12345" not in serialized
    assert "topsecret999" not in serialized
    assert "sig=xyz" not in serialized
    assert KEY not in serialized
    assert outcome.detail["graphql_input"]["assets"] == [{"image": {"url": "https://cdn.example.com/media/patio.jpg?[redacted]"}}]


@async_test
async def test_live_receipt_redacts_external_link_credentials_query_and_fragment():
    def _handler(_request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        query = body.get("query", "")
        if "GetOrganizations" in query:
            return httpx.Response(200, json={"data": {"account": {"id": "acc_1", "organizations": [{"id": "org_1", "name": "Org"}]}}})
        if "GetChannels" in query:
            return httpx.Response(
                200,
                json={"data": {"channels": [{"id": "ch_1", "name": "li", "displayName": "LI", "service": "linkedin", "isQueuePaused": False}]}},
            )
        return httpx.Response(
            200,
            json={
                "data": {
                    "createPost": {
                        "__typename": "PostActionSuccess",
                        "post": {
                            "id": "post_live_99",
                            "text": "Live post",
                            "status": "scheduled",
                            "dueAt": None,
                            "externalLink": "https://user:pass" + "@social.example.com/posts/99?sig=secret123#frag",
                        },
                    }
                }
            },
        )

    transport, _ = _mock_transport(_handler)
    adapter = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=transport),
        env_getter=_live_env,
        claim_execution=_one_shot_claimer(),
    )
    outcome = await adapter.execute(_action(target="ch_1", payload={"service": "linkedin", "text": "Live post"}))
    assert outcome.status == "executed"
    assert outcome.detail["external_link"] == "https://social.example.com/posts/99?[redacted]"
    assert "user:pass" not in json.dumps(outcome.detail)
    assert "secret123" not in json.dumps(outcome.detail)
    assert "#frag" not in json.dumps(outcome.detail)


@async_test
async def test_malformed_url_in_text_or_external_link_never_crashes_receipt_generation():
    # 1) Dry-run post text containing a malformed port URL succeeds and redacts safely.
    t_dry, cap_dry = _mock_transport(lambda _r, _b: httpx.Response(200, json={"data": {}}))
    a_dry = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=t_dry),
        env_getter=lambda: {"BUFFER_API_KEY": KEY, "BUFFER_DRY_RUN": "true"},
    )
    dry_res = await a_dry.execute(
        _action(
            target="ch_1",
            payload={"service": "linkedin", "text": "Malformed link https://example.com:abc/path?sig=leak999"},
        )
    )
    assert dry_res.status == "approved"
    assert dry_res.detail["state"] == "dry_run"
    assert "leak999" not in json.dumps(dry_res.detail)
    assert "[redacted-url]" in dry_res.detail["graphql_input"]["text"]
    assert cap_dry == []

    # 2) Live createPost returning a malformed externalLink still reports executed (never failed).
    def _bad_link_handler(_request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        query = body.get("query", "")
        if "GetOrganizations" in query:
            return httpx.Response(200, json={"data": {"account": {"id": "acc_1", "organizations": [{"id": "org_1", "name": "Org"}]}}})
        if "GetChannels" in query:
            return httpx.Response(
                200,
                json={"data": {"channels": [{"id": "ch_1", "name": "li", "displayName": "LI", "service": "linkedin", "isQueuePaused": False}]}},
            )
        return httpx.Response(
            200,
            json={
                "data": {
                    "createPost": {
                        "__typename": "PostActionSuccess",
                        "post": {
                            "id": "post_live_malformed",
                            "text": "Live post",
                            "status": "scheduled",
                            "dueAt": None,
                            "externalLink": "https://social.example.com:badport/p?sig=leak888",
                        },
                    }
                }
            },
        )

    t_live, _ = _mock_transport(_bad_link_handler)
    a_live = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=t_live),
        env_getter=_live_env,
        claim_execution=_one_shot_claimer(),
    )
    live_res = await a_live.execute(_action(target="ch_1", payload={"service": "linkedin", "text": "Live post"}))
    assert live_res.status == "executed"
    assert live_res.detail["post_id"] == "post_live_malformed"
    assert live_res.detail["external_link"] == "[redacted-url]"
    assert "leak888" not in json.dumps(live_res.detail)


@async_test
async def test_untrusted_url_target_rejected_without_leaking_query_into_receipt_or_logs(caplog):
    transport, captured = _mock_transport(lambda _r, _b: httpx.Response(200, json={"data": {}}))
    adapter = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=transport),
        env_getter=lambda: {"BUFFER_API_KEY": KEY, "BUFFER_ALLOWED_CHANNEL_IDS": "ch_1"},
    )
    with caplog.at_level(logging.WARNING):
        outcome = await adapter.execute(
            _action(
                target="https://example.com/media?sig=secret98765",
                payload={"service": "linkedin", "text": "Bad target"},
            )
        )
    assert outcome.status == "failed"
    assert outcome.detail["state"] == "invalid_payload"
    assert captured == []
    assert "secret98765" not in json.dumps(outcome.detail)
    assert "secret98765" not in (outcome.error or "")
    assert "secret98765" not in caplog.text


@async_test
async def test_live_publish_fenced_by_pending_action_repository_blocks_duplicate_calls(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from deerflow.persistence import engine as db_engine
    from deerflow.persistence.approvals import PendingActionRepository
    from deerflow.persistence.base import Base
    from deerflow.runtime.user_context import WorkspaceStorageContext, set_storage_context

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(engine, expire_on_commit=False)
    repo = PendingActionRepository(sf)

    def _handler(_request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        query = body.get("query", "")
        if "GetOrganizations" in query:
            return httpx.Response(200, json={"data": {"account": {"id": "acc_1", "organizations": [{"id": "org_1", "name": "Org"}]}}})
        if "GetChannels" in query:
            return httpx.Response(
                200,
                json={"data": {"channels": [{"id": "ch_1", "name": "li", "displayName": "LI", "service": "linkedin", "isQueuePaused": False}]}},
            )
        return httpx.Response(
            200,
            json={
                "data": {
                    "createPost": {
                        "__typename": "PostActionSuccess",
                        "post": {"id": "post_once", "text": "Once", "status": "scheduled", "dueAt": None, "externalLink": None},
                    }
                }
            },
        )

    transport, captured = _mock_transport(_handler)
    adapter = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=transport),
        env_getter=lambda: _live_env("ch_1", workspace_id="org_ws1"),
    )

    ctx_token = set_storage_context(WorkspaceStorageContext(actor_user_id="user_1", organization_id="org_ws1", storage_user_id="user_1"))
    monkeypatch.setattr(db_engine, "get_session_factory", lambda: sf)
    try:
        pending = await repo.create(
            action_type=ACTION_TYPE,
            target="ch_1",
            payload={"service": "linkedin", "text": "Only publish once"},
            title="One-shot post",
            user_id="user_1",
            organization_id="org_ws1",
        )
        approved = await repo.decide(pending["id"], approve=True, decided_by="reviewer_1", user_id="user_1")
        assert approved is not None

        first = await adapter.execute(approved)
        assert first.status == "executed"
        assert first.detail["post_id"] == "post_once"
        calls_after_first = len(captured)
        assert calls_after_first == 3

        # Verify durable outcome_unknown claim marker was persisted on the row before transport.
        row_after_claim = await repo.get(pending["id"], user_id="user_1")
        assert row_after_claim is not None
        assert row_after_claim["execution_result"] == {"provider": "buffer", "state": "outcome_unknown", "attempted": True}

        # Re-invoking the adapter with the same approved row (even before record_outcome) must be blocked by the durable claim.
        second = await adapter.execute(approved)
        assert second.status == "approved"
        assert second.detail["state"] == "outcome_unknown"
        assert len(captured) == calls_after_first
    finally:
        ctx_token.var.reset(ctx_token)
        await engine.dispose()


@async_test
async def test_live_publish_fails_closed_when_execution_fence_unavailable(monkeypatch):
    from deerflow.persistence import engine as db_engine

    transport, captured = _mock_transport(lambda _r, _b: httpx.Response(200, json={"data": {}}))
    adapter = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=transport),
        env_getter=_live_env,
    )
    monkeypatch.setattr(db_engine, "get_session_factory", lambda: None)
    outcome = await adapter.execute(_action(target="ch_1", payload={"service": "linkedin", "text": "No DB fence"}))
    assert outcome.status == "failed"
    assert outcome.detail["state"] == "execution_fence_unavailable"
    assert captured == []


@async_test
async def test_draft_request_unexpectedly_returned_sent_by_buffer_reports_published_not_draft_saved():
    def _handler(_request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        query = body.get("query", "")
        if "GetOrganizations" in query:
            return httpx.Response(200, json={"data": {"account": {"id": "acc_1", "organizations": [{"id": "org_1", "name": "Org"}]}}})
        if "GetChannels" in query:
            return httpx.Response(
                200,
                json={"data": {"channels": [{"id": "ch_1", "name": "li", "displayName": "LI", "service": "linkedin", "isQueuePaused": False}]}},
            )
        return httpx.Response(
            200,
            json={
                "data": {
                    "createPost": {
                        "__typename": "PostActionSuccess",
                        "post": {"id": "post_sent_1", "text": "Draft requested", "status": "sent", "dueAt": None, "externalLink": None},
                    }
                }
            },
        )

    transport, _ = _mock_transport(_handler)
    adapter = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=transport),
        env_getter=_live_env,
        claim_execution=_one_shot_claimer(),
    )
    outcome = await adapter.execute(_action(target="ch_1", payload={"service": "linkedin", "text": "Draft requested", "mode": "draft"}))
    assert outcome.status == "executed"
    assert outcome.detail["state"] == "published"
    assert outcome.detail["post_status"] == "sent"


@async_test
async def test_loop_provenance_accepted_validated_and_excluded_from_graphql_input():
    valid_payload = {
        "service": "linkedin",
        "text": "Weekly update from Client Loop",
        "loop": {
            "client": "acme-local",
            "source_link": "https://example.com/brief/42",
            "draft_ref": {"source": "loop", "id": "dr_42"},
        },
    }
    req = build_post_request("ch_1", valid_payload)
    gql_input = req.to_graphql_input()
    assert "loop" not in gql_input
    assert gql_input["channelId"] == "ch_1"
    assert gql_input["text"] == "Weekly update from Client Loop"

    # Dry-run adapter execution succeeds and never leaks loop provenance into graphql_input.
    transport, captured = _mock_transport(lambda _r, _b: httpx.Response(200, json={"data": {}}))
    adapter = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=transport),
        env_getter=lambda: {"BUFFER_API_KEY": KEY, "BUFFER_DRY_RUN": "true"},
    )
    dry_outcome = await adapter.execute(_action(target="ch_1", payload=valid_payload))
    assert dry_outcome.status == "approved"
    assert dry_outcome.detail["state"] == "dry_run"
    assert "loop" not in dry_outcome.detail["graphql_input"]
    assert captured == []

    # Invalid loop shapes, unknown keys, or credential keys inside loop are rejected.
    with pytest.raises(InvalidPayloadError, match="payload.loop must be an object"):
        build_post_request("ch_1", {"service": "linkedin", "text": "Hi", "loop": "not-a-dict"})
    with pytest.raises(InvalidPayloadError, match="Unsupported payload.loop fields"):
        build_post_request("ch_1", {"service": "linkedin", "text": "Hi", "loop": {"client": "acme", "unexpected": True}})
    with pytest.raises(InvalidPayloadError, match="payload.loop.client"):
        build_post_request("ch_1", {"service": "linkedin", "text": "Hi", "loop": {"client": "   "}})
    with pytest.raises(InvalidPayloadError, match="payload.loop.source_link"):
        build_post_request("ch_1", {"service": "linkedin", "text": "Hi", "loop": {"source_link": 123}})
    with pytest.raises(InvalidPayloadError, match="payload.loop.draft_ref"):
        build_post_request("ch_1", {"service": "linkedin", "text": "Hi", "loop": {"draft_ref": ["bad"]}})
    with pytest.raises(InvalidPayloadError, match="Credential-bearing field"):
        build_post_request(
            "ch_1",
            {"service": "linkedin", "text": "Hi", "loop": {"draft_ref": {"api_key": "nope"}}},
        )


@async_test
async def test_web_approvals_router_enforces_org_admin_and_executes_buffer_post_once(monkeypatch, org_world):  # noqa: F811
    from datetime import UTC, datetime

    from fastapi import FastAPI
    from org_isolation_fixtures import ORG_A, ORG_S, USER_A, USER_B, USER_C, auth_headers

    from app.gateway.auth_middleware import AuthMiddleware
    from app.gateway.internal_auth import create_internal_auth_headers
    from deerflow.persistence import engine as db_engine
    from deerflow.persistence.approvals import PendingActionRepository
    from deerflow.persistence.audit_events import AuditEventRepository
    from deerflow.persistence.organizations.delegation import OrganizationDelegationRepository
    from deerflow.persistence.organizations.model import OrganizationMemberRow
    from deerflow.persistence.user.model import UserRow

    def _handler(_request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        query = body.get("query", "")
        if "GetOrganizations" in query:
            return httpx.Response(200, json={"data": {"account": {"id": "acc_1", "organizations": [{"id": "org_1", "name": "Org"}]}}})
        if "GetChannels" in query:
            return httpx.Response(
                200,
                json={"data": {"channels": [{"id": "ch_router_1", "name": "li", "displayName": "LI", "service": "linkedin", "isQueuePaused": False}]}},
            )
        return httpx.Response(
            200,
            json={
                "data": {
                    "createPost": {
                        "__typename": "PostActionSuccess",
                        "post": {"id": "post_router_1", "text": "Approved via web inbox", "status": "scheduled", "dueAt": None, "externalLink": None},
                    }
                }
            },
        )

    transport, captured = _mock_transport(_handler)
    adapter = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=transport),
        env_getter=lambda: {
            "BUFFER_API_KEY": KEY,
            "BUFFER_WORKSPACE_CHANNELS": json.dumps({ORG_S: ["ch_router_1"], ORG_A: ["ch_router_1"]}),
        },
    )
    monkeypatch.setitem(approval_adapters.ADAPTERS, ACTION_TYPE, adapter)
    monkeypatch.setattr(db_engine, "get_session_factory", lambda: org_world)

    now = datetime.now(UTC)
    async with org_world() as session, session.begin():
        session.add(UserRow(id="plain_buf", email="plain_buf" + "@example.com", password_hash=None, system_role="user", needs_setup=False, token_version=0, created_at=now))
        session.add(OrganizationMemberRow(organization_id=ORG_S, user_id="plain_buf", role="member", status="active", created_at=now, updated_at=now))

    app = FastAPI()
    app.add_middleware(AuthMiddleware)
    app.state.pending_action_repo = PendingActionRepository(org_world)
    app.state.audit_repo = AuditEventRepository(org_world)
    app.include_router(approvals.router)

    # 1) Shared workspace: non-admin member gets 403, foreign user gets 404, owner/admin approves once, repeat gets 409.
    shared_row = await PendingActionRepository(org_world).create(
        action_type=ACTION_TYPE,
        target="ch_router_1",
        payload={"service": "linkedin", "text": "Approved via web inbox"},
        title="Shared LinkedIn post",
        user_id="storage-s",
        organization_id=ORG_S,
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post(f"/api/approvals/{shared_row['id']}/approve", headers=auth_headers("plain_buf", ORG_S))).status_code == 403
        assert (await client.post(f"/api/approvals/{shared_row['id']}/approve", headers=auth_headers(USER_B))).status_code == 404
        assert captured == []

        ok = await _approve_as_shown(client, shared_row["id"], auth_headers(USER_C, ORG_S))
        assert ok.status_code == 200, ok.text
        body = ok.json()
        assert body["status"] == "executed"
        assert body["execution_result"]["post_id"] == "post_router_1"
        calls_after_approve = len(captured)
        assert calls_after_approve == 3

        dup = await client.post(f"/api/approvals/{shared_row['id']}/approve", headers=auth_headers(USER_C, ORG_S))
        assert dup.status_code == 409
        assert len(captured) == calls_after_approve

        # 2) Client Loop filing path (/api/approvals/propose) accepts buffer_post with loop provenance and owner can approve it.
        did = await OrganizationDelegationRepository(org_world).grant(
            organization_id=ORG_A,
            subject_type="client_loop",
            subject_id="loop",
            owner_user_id=USER_A,
            scopes=["approvals:propose"],
        )
        proposed = await client.post(
            "/api/approvals/propose",
            json={
                "client": "acme-local",
                "action_type": ACTION_TYPE,
                "title": "Loop LinkedIn update",
                "target": "ch_router_1",
                "payload": {"service": "linkedin", "text": "Loop draft text"},
                "source_link": "https://example.com/brief/9",
                "draft_ref": {"id": "dr_9"},
                "evidence": [{"source": "brief.md", "text": "Loop draft text"}],
            },
            headers=create_internal_auth_headers(delegation_id=did),
        )
        assert proposed.status_code == 201, proposed.text
        loop_row = proposed.json()
        assert loop_row["status"] == "pending"
        assert loop_row["payload"]["loop"]["client"] == "acme-local"

        loop_ok = await _approve_as_shown(client, loop_row["id"], auth_headers(USER_A))
        assert loop_ok.status_code == 200, loop_ok.text
        assert loop_ok.json()["status"] == "executed"
        last_input = captured[-1]["body"]["variables"]["input"]
        assert "loop" not in last_input


def test_instagram_populates_required_metadata_defaults_when_metadata_absent_or_empty():
    for extra in ({}, {"metadata": None}, {"metadata": {}}, {"metadata": {"instagram": {}}}):
        req = build_post_request(
            "ch_ig_99",
            {
                "service": "instagram",
                "text": "Fresh install",
                "assets": [{"type": "image", "url": "https://cdn.example.com/install.jpg"}],
                **extra,
            },
        )
        assert req.to_graphql_input()["metadata"] == {"instagram": {"type": "post", "shouldShareToFeed": True}}


@async_test
async def test_buffer_post_status_error_returns_failed_outcome_with_post_id_for_reconciliation():
    def _handler(_request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        query = body.get("query", "")
        if "GetOrganizations" in query:
            return httpx.Response(200, json={"data": {"account": {"id": "acc_1", "organizations": [{"id": "org_1", "name": "Org"}]}}})
        if "GetChannels" in query:
            return httpx.Response(
                200,
                json={"data": {"channels": [{"id": "ch_1", "name": "li", "displayName": "LI", "service": "linkedin", "isQueuePaused": False}]}},
            )
        return httpx.Response(
            200,
            json={
                "data": {
                    "createPost": {
                        "__typename": "PostActionSuccess",
                        "post": {"id": "post_err_77", "text": "Oops", "status": "error", "dueAt": None, "externalLink": None},
                    }
                }
            },
        )

    transport, _ = _mock_transport(_handler)
    adapter = BufferPublishAdapter(
        client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=transport),
        env_getter=_live_env,
        claim_execution=_one_shot_claimer(),
    )
    outcome = await adapter.execute(_action(target="ch_1", payload={"service": "linkedin", "text": "Oops"}))
    assert outcome.status == "failed"
    assert outcome.detail["state"] == "publish_error"
    assert outcome.detail["post_id"] == "post_err_77"
    assert outcome.detail["post_status"] == "error"
    assert "post_err_77" in (outcome.error or "")


def test_link_attachment_thumbnail_and_annotation_urls_reject_embedded_credentials():
    cred_url = "https://user:pass" + "@cdn.example.com/thumb.png"
    for svc in ("linkedin", "facebook"):
        # Valid string or object thumbnail normalizes to LinkAttachmentThumbnailInput {url}.
        req = build_post_request(
            "ch_1",
            {
                "service": svc,
                "text": "Post with thumb",
                "metadata": {"linkAttachment": {"url": "https://example.com/a", "thumbnail": "https://cdn.example.com/t.png"}},
            },
        )
        assert req.to_graphql_input()["metadata"][svc]["linkAttachment"]["thumbnail"] == {"url": "https://cdn.example.com/t.png"}

        # Embedded credentials in either string or object thumbnail are rejected.
        with pytest.raises(InvalidPayloadError, match="embedded credentials"):
            build_post_request(
                "ch_1",
                {"service": svc, "text": "Bad", "metadata": {"linkAttachment": {"url": "https://example.com/a", "thumbnail": cred_url}}},
            )
        with pytest.raises(InvalidPayloadError, match="embedded credentials"):
            build_post_request(
                "ch_1",
                {"service": svc, "text": "Bad", "metadata": {"linkAttachment": {"url": "https://example.com/a", "thumbnail": {"url": cred_url}}}},
            )

    # Embedded credentials in annotations and asset animatedThumbnail are also rejected.
    with pytest.raises(InvalidPayloadError, match="embedded credentials"):
        build_post_request("ch_1", {"service": "linkedin", "text": "Ann", "metadata": {"annotations": [{"link": cred_url}]}})
    with pytest.raises(InvalidPayloadError, match="embedded credentials"):
        build_post_request("ch_1", {"service": "facebook", "text": "Ann", "metadata": {"annotations": [{"url": cred_url}]}})
    with pytest.raises(InvalidPayloadError, match="embedded credentials"):
        build_post_request(
            "ch_1",
            {
                "service": "facebook",
                "text": "Anim",
                "assets": [{"type": "image", "url": "https://cdn.example.com/a.jpg", "metadata": {"animatedThumbnail": cred_url}}],
            },
        )


@parametrize(
    ("service", "expected"),
    [
        ("facebook", {"facebook": {"type": "post"}}),
        ("googlebusiness", {"google": {"type": "whats_new"}}),
        ("instagram", {"instagram": {"type": "post", "shouldShareToFeed": True}}),
        ("linkedin", None),
        ("twitter", None),
    ],
)
@parametrize("metadata", [None, {}])
def test_plain_post_carries_the_post_type_each_network_requires(service: str, expected: dict | None, metadata: dict | None):
    payload = {"service": service, "text": "Plain post", "assets": [{"type": "image", "url": "https://cdn.example.com/a.png"}]}
    if metadata is not None:
        payload["metadata"] = metadata
    first = build_post_request("ch_1", payload).to_graphql_input()
    assert first.get("metadata") == expected
    # The defaults are shared constants: changing one post must never change the next one.
    for section in (first.get("metadata") or {}).values():
        section["type"] = "changed"
    assert build_post_request("ch_1", payload).to_graphql_input().get("metadata") == expected


def test_facebook_annotations_only_still_carries_a_post_type():
    request = build_post_request("ch_1", {"service": "facebook", "text": "Hi", "metadata": {"facebook": {"annotations": None}}})
    assert request.metadata == {"facebook": {"type": "post"}}


@async_test
async def test_check_buffer_reads_back_late_failure_and_never_publishes(monkeypatch, org_world):  # noqa: F811
    """A queued post is not a published one: a later network failure must become a visible failure."""
    from fastapi import FastAPI
    from org_isolation_fixtures import ORG_S, USER_A, USER_B, USER_C, acting_as, auth_headers

    from app.gateway.auth_middleware import AuthMiddleware
    from deerflow.persistence import engine as db_engine
    from deerflow.persistence.approvals import PendingActionRepository
    from deerflow.persistence.audit_events import AuditEventRepository

    live: dict[str, Any] = {"status": "scheduled", "http": 200, "channel": "ch_1"}

    def _handler(_request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        query = body["query"]
        if "GetOrganizations" in query:
            return httpx.Response(200, json={"data": {"account": {"id": "a", "organizations": [{"id": "org_1", "name": "Org"}]}}})
        if "GetChannels" in query:
            return httpx.Response(200, json={"data": {"channels": [{"id": "ch_1", "name": "li", "service": "linkedin"}]}})
        if "GetPost" in query:
            error = {"message": f"Page access was removed, token={KEY}"} if live["status"] == "error" else None
            sent = "2026-12-31T15:00:00Z" if live["status"] == "sent" else None
            post = {"id": body["variables"]["input"]["id"], "status": live["status"], "channelId": live["channel"], "dueAt": None, "sentAt": sent, "externalLink": "https://social.example.com/p/1?sig=abc" if sent else None, "error": error}
            return httpx.Response(live["http"], json={"data": {"post": post}})
        return httpx.Response(200, json={"data": {"createPost": {"__typename": "PostActionSuccess", "post": {"id": "post_1", "status": "scheduled"}}}})

    transport, captured = _mock_transport(_handler)
    env = {"BUFFER_API_KEY": KEY, "BUFFER_WORKSPACE_CHANNELS": json.dumps({ORG_S: ["ch_1"]})}
    adapter = BufferPublishAdapter(client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=transport), env_getter=lambda: env)
    monkeypatch.setitem(approval_adapters.ADAPTERS, ACTION_TYPE, adapter)
    monkeypatch.setattr(approvals, "BUFFER_ADAPTER", adapter)
    monkeypatch.setattr(db_engine, "get_session_factory", lambda: org_world)
    app = FastAPI()
    app.add_middleware(AuthMiddleware)
    repo = PendingActionRepository(org_world)
    app.state.pending_action_repo, app.state.audit_repo = repo, AuditEventRepository(org_world)
    app.include_router(approvals.router)
    row = await repo.create(action_type=ACTION_TYPE, target="ch_1", payload={"service": "linkedin", "text": "Hello"}, title="Post", user_id="storage-s", organization_id=ORG_S)

    def writes() -> int:
        return sum("mutation" in call["body"]["query"] for call in captured)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:

        async def check(actor: str = USER_C, org: str | None = ORG_S) -> httpx.Response:
            return await client.post(f"/api/approvals/{row['id']}/check-buffer", headers=auth_headers(actor, org))

        assert (await check()).status_code == 409  # still pending: nothing to check, and checking must not publish
        assert captured == []
        approved = (await _approve_as_shown(client, row["id"], auth_headers(USER_C, ORG_S))).json()
        assert (approved["status"], approved["execution_result"]["state"], writes()) == ("executed", "scheduled", 1)

        assert (await check(USER_B, None)).status_code == 404
        still = (await check()).json()
        assert (still["status"], still["execution_result"]["state"], still["error"]) == ("executed", "scheduled", None)

        live["status"] = "error"
        failed = (await check()).json()
        assert (failed["status"], failed["execution_result"]["state"]) == ("failed", "publish_error")
        assert "Page access was removed" in failed["error"] and KEY not in json.dumps(failed)
        assert (await client.post(f"/api/approvals/{row['id']}/approve", headers=auth_headers(USER_C, ORG_S))).status_code == 409

        live["http"] = 503
        assert (await check()).status_code == 502
        with acting_as(USER_A, ORG_S):
            assert (await repo.get(row["id"]))["status"] == "failed"  # an unreachable Buffer changes nothing

        live.update(http=200, channel="ch_other")
        assert (await check()).status_code == 409
        live.update(channel="ch_1", status="sent")
        sent = (await check()).json()
        assert (sent["status"], sent["execution_result"]["state"], sent["error"]) == ("executed", "published", None)
        assert sent["execution_result"]["sent_at"] == "2026-12-31T15:00:00Z" and "sig=abc" not in sent["execution_result"]["external_link"]

        env["BUFFER_WORKSPACE_CHANNELS"] = json.dumps({"another": ["ch_1"]})
        assert (await check()).status_code == 409  # the workspace lost the channel: no read either
    assert writes() == 1


# --- Never show a better status than Buffer confirmed, and one approval makes at most one post ---------------


def _interrupted_repo(sf, interrupt):
    """Real repository whose first ``get`` is followed by someone else's change before the caller can act on it."""
    from deerflow.persistence.approvals import PendingActionRepository

    class Interrupted(PendingActionRepository):
        fired = False

        async def get(self, action_id, **kwargs):
            row = await super().get(action_id, **kwargs)
            if not self.fired:
                self.fired = True
                await interrupt(PendingActionRepository(sf), row)
            return row

    return Interrupted(sf)


def _create_handler(create: Any):
    """Buffer double for one bound LinkedIn channel; ``create`` answers the createPost mutation."""

    def _handler(request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        if "GetOrganizations" in body["query"]:
            return httpx.Response(200, json={"data": {"account": {"id": "a", "organizations": [{"id": "org_1", "name": "Org"}]}}})
        if "GetChannels" in body["query"]:
            return httpx.Response(200, json={"data": {"channels": [{"id": "ch_1", "name": "li", "service": "linkedin"}]}})
        return create(request)

    return _handler


def _created(**post: Any) -> httpx.Response:
    return httpx.Response(200, json={"data": {"createPost": {"__typename": "PostActionSuccess", "post": {"id": "post_1", **post}}}})


def _inbox(monkeypatch, sf, transport, repo=None):
    """The real approvals routes over a mocked Buffer. Returns the app, its repository and the live adapter."""
    from fastapi import FastAPI
    from org_isolation_fixtures import ORG_S

    from app.gateway.auth_middleware import AuthMiddleware
    from deerflow.persistence import engine as db_engine
    from deerflow.persistence.approvals import PendingActionRepository
    from deerflow.persistence.audit_events import AuditEventRepository

    env = {"BUFFER_API_KEY": KEY, "BUFFER_WORKSPACE_CHANNELS": json.dumps({ORG_S: ["ch_1"]})}
    adapter = BufferPublishAdapter(client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=transport), env_getter=lambda: env)
    monkeypatch.setitem(approval_adapters.ADAPTERS, ACTION_TYPE, adapter)
    monkeypatch.setattr(approvals, "BUFFER_ADAPTER", adapter)
    monkeypatch.setattr(db_engine, "get_session_factory", lambda: sf)
    app = FastAPI()
    app.add_middleware(AuthMiddleware)
    app.state.pending_action_repo, app.state.audit_repo = repo or PendingActionRepository(sf), AuditEventRepository(sf)
    app.include_router(approvals.router)
    return app, PendingActionRepository(sf), adapter


async def _file_post(repo, text: str = "Only publish once") -> dict[str, Any]:
    from org_isolation_fixtures import ORG_S

    return await repo.create(action_type=ACTION_TYPE, target="ch_1", payload={"service": "linkedin", "text": text}, title="Post", user_id="storage-s", organization_id=ORG_S)


async def _settled_post(repo, *, state: str = "scheduled", status: str = "executed", error: str | None = None, **more: Any) -> dict[str, Any]:
    from org_isolation_fixtures import ORG_S, USER_C, acting_as

    row = await _file_post(repo)
    receipt = {"provider": "buffer", "channel_id": "ch_1", "post_id": "post_1", "state": state, **more}
    with acting_as(USER_C, ORG_S):
        await repo.decide(row["id"], approve=True, decided_by=USER_C)
        return await repo.record_outcome(row["id"], status=status, result=receipt, error=error)


async def _shown(client: httpx.AsyncClient, action_id: str, headers: dict[str, str]) -> dict[str, Any]:
    """What a screen sends with Approve: the version it was given together with the content."""
    return {"version": (await client.get(f"/api/approvals/{action_id}", headers=headers)).json().get("version")}


async def _approve_as_shown(client: httpx.AsyncClient, action_id: str, headers: dict[str, str]) -> httpx.Response:
    return await client.post(f"/api/approvals/{action_id}/approve", headers=headers, json=await _shown(client, action_id, headers))


def _mutations(captured: list[dict[str, Any]]) -> int:
    return sum("mutation" in call["body"]["query"] for call in captured)


@async_test
async def test_two_simultaneous_executions_make_one_post(monkeypatch, org_world):  # noqa: F811
    from org_isolation_fixtures import ORG_S, USER_C, acting_as

    transport, captured = _mock_transport(_create_handler(lambda _request: _created(status="scheduled")))
    _, repo, adapter = _inbox(monkeypatch, org_world, transport)
    row = await _file_post(repo)
    with acting_as(USER_C, ORG_S):
        approved = await repo.decide(row["id"], approve=True, decided_by=USER_C)
        both = await asyncio.gather(adapter.execute(approved), adapter.execute(approved))
    assert _mutations(captured) == 1
    assert sorted(outcome.status for outcome in both) == ["approved", "executed"]


@async_test
async def test_retry_after_a_lost_response_does_not_post_again(monkeypatch, org_world):  # noqa: F811
    from org_isolation_fixtures import ORG_S, USER_C, acting_as

    def _lost(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("lost response", request=request)

    transport, captured = _mock_transport(_create_handler(_lost))
    _, repo, adapter = _inbox(monkeypatch, org_world, transport)
    row = await _file_post(repo)
    with acting_as(USER_C, ORG_S):
        approved = await repo.decide(row["id"], approve=True, decided_by=USER_C)
        for _ in range(2):
            assert (await adapter.execute(approved)).detail["state"] == "outcome_unknown"
    assert _mutations(captured) == 1


@async_test
@parametrize("mode", ["draft", "addToQueue"])
@parametrize(("post", "post_status"), [({}, "unknown"), ({"status": None}, "unknown"), ({"status": "  "}, "unknown"), ({"status": "paused"}, "paused")])
async def test_missing_or_unfamiliar_buffer_status_is_unknown_not_guessed(mode: str, post: dict, post_status: str):
    transport, _ = _mock_transport(_create_handler(lambda _request: _created(dueAt=None, externalLink=None, **post)))
    adapter = BufferPublishAdapter(client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=transport), env_getter=_live_env, claim_execution=_one_shot_claimer())
    outcome = await adapter.execute(_action(target="ch_1", payload={"service": "linkedin", "text": "Draft requested", "mode": mode}))
    assert (outcome.status, outcome.detail["state"], outcome.detail["post_status"], outcome.detail["post_id"]) == ("executed", "unknown", post_status, "post_1")


@async_test
async def test_requested_time_is_not_recorded_as_buffers_time():
    transport, _ = _mock_transport(_create_handler(lambda _request: _created(status="scheduled", dueAt=None)))
    adapter = BufferPublishAdapter(client_factory=lambda: BufferGraphQLClient(api_key=KEY, transport=transport), env_getter=_live_env, claim_execution=_one_shot_claimer())
    outcome = await adapter.execute(_action(target="ch_1", payload={"service": "linkedin", "text": "Later", "mode": "customScheduled", "due_at": "2027-12-01T12:00:00Z"}))
    assert (outcome.detail["state"], outcome.detail["due_at"]) == ("scheduled", None)


@async_test
async def test_old_buffer_answer_does_not_overwrite_a_newer_failure(org_world):  # noqa: F811
    from org_isolation_fixtures import ORG_S, USER_C, acting_as

    from deerflow.persistence.approvals import PendingActionRepository

    repo = PendingActionRepository(org_world)
    row = await _settled_post(repo)
    receipt = row["execution_result"]
    with acting_as(USER_C, ORG_S):
        failed = {**receipt, "state": "publish_error", "checked_at": "2026-12-30T10:02:00+00:00"}
        assert await repo.record_buffer_read_back(row["id"], status="failed", result=failed, error="failed")
        for late in ({**receipt, "checked_at": "2026-12-30T10:01:00+00:00"}, receipt):  # older, and undated
            assert await repo.record_buffer_read_back(row["id"], status="executed", result=late) is None
        now = await repo.get(row["id"])
        assert (now["status"], now["error"], now["execution_result"]) == ("failed", "failed", failed)


@async_test
async def test_read_back_is_tied_to_the_version_read_before_asking(org_world):  # noqa: F811
    """Clocks can disagree between servers, so a later ``checked_at`` must not rescue an answer to an old version."""
    from org_isolation_fixtures import ORG_S, USER_C, acting_as

    from deerflow.persistence.approvals import PendingActionRepository

    repo = PendingActionRepository(org_world)
    row = await _settled_post(repo)
    receipt = row["execution_result"]
    with acting_as(USER_C, ORG_S):
        failed = await repo.record_buffer_read_back(row["id"], status="failed", result={**receipt, "checked_at": "2026-12-30T10:00:00+00:00"}, error="failed", seen=row["updated_at"])
        assert failed["status"] == "failed"
        fast_clock = {**receipt, "checked_at": "2026-12-30T23:00:00+00:00"}
        assert await repo.record_buffer_read_back(row["id"], status="executed", result=fast_clock, seen=row["updated_at"]) is None
        assert (await repo.get(row["id"]))["error"] == "failed"
        assert (await repo.record_buffer_read_back(row["id"], status="executed", result=fast_clock, seen=failed["updated_at"]))["status"] == "executed"


@async_test
@parametrize(
    ("first", "second"),
    [
        pytest.param("scheduled", "error", id="slow-old-queued-answer"),
        pytest.param("error", "scheduled", id="slow-answer-is-the-newer-failure"),
    ],
)
async def test_overlapping_checks_end_on_what_buffer_says_last(monkeypatch, org_world, first: str, second: str):  # noqa: F811
    from org_isolation_fixtures import ORG_S, USER_A, USER_C, auth_headers

    asked, release = asyncio.Event(), asyncio.Event()
    answers = [first, second, "error"]
    reads: list[str] = []
    asked_at: list[str] = []

    async def _buffer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert "mutation" not in body["query"]
        status = answers[len(reads)]
        reads.append(status)
        asked_at.append(datetime.now(UTC).isoformat())
        if len(reads) == 1:
            asked.set()
            await release.wait()
        error = {"message": "Page access was removed"} if status == "error" else None
        return httpx.Response(200, json={"data": {"post": {"id": "post_1", "status": status, "channelId": "ch_1", "error": error}}})

    app, repo, _ = _inbox(monkeypatch, org_world, httpx.MockTransport(_buffer))
    row = await _settled_post(repo)
    url = f"/api/approvals/{row['id']}/check-buffer"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        slow = asyncio.create_task(client.post(url, headers=auth_headers(USER_C, ORG_S)))
        await asyncio.wait_for(asked.wait(), 5)
        assert (await client.post(url, headers=auth_headers(USER_A, ORG_S))).status_code == 200
        release.set()
        shown = (await slow).json()
        stored = (await client.get(f"/api/approvals/{row['id']}", headers=auth_headers(USER_C, ORG_S))).json()
    assert reads == answers  # the slow check threw its answer away and asked again
    assert stored["execution_result"]["checked_at"] <= asked_at[-1]  # dated from the question, so an answer never looks newer than it is
    for view in (shown, stored):
        assert (view["status"], view["execution_result"]["state"]) == ("failed", "publish_error")
        assert "Page access was removed" in view["error"]


@async_test
@parametrize(("answer", "state"), [("sent", "unknown"), ("scheduled", "scheduled")])
async def test_check_that_keeps_losing_shows_unknown_only_if_the_answers_disagree(monkeypatch, org_world, answer: str, state: str):  # noqa: F811
    from org_isolation_fixtures import ORG_S, USER_C, auth_headers

    reads = 0

    async def _buffer(_request: httpx.Request) -> httpx.Response:
        nonlocal reads
        reads += 1
        current = await repo.get(row["id"])
        assert await repo.record_buffer_read_back(row["id"], status="executed", result=row["execution_result"], error=f"other check {reads}", seen=current["updated_at"])
        return httpx.Response(200, json={"data": {"post": {"id": "post_1", "status": answer, "channelId": "ch_1"}}})

    app, repo, _ = _inbox(monkeypatch, org_world, httpx.MockTransport(_buffer))
    row = await _settled_post(repo)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post(f"/api/approvals/{row['id']}/check-buffer", headers=auth_headers(USER_C, ORG_S))).status_code == 409
        stored = (await client.get(f"/api/approvals/{row['id']}", headers=auth_headers(USER_C, ORG_S))).json()
    assert (reads, stored["status"], stored["execution_result"]["state"]) == (3, "executed", state)
    assert "other check 3" in stored["error"]


@async_test
@parametrize(
    ("before", "after"),
    [
        (("executed", "scheduled", None), ("executed", "unknown", "Buffer no longer has this post")),
        (("failed", "publish_error", "Page access was removed"), ("failed", "publish_error", "Page access was removed")),
    ],
)
async def test_post_missing_from_buffer_never_keeps_or_gains_a_good_status(monkeypatch, org_world, before: tuple, after: tuple):  # noqa: F811
    from org_isolation_fixtures import ORG_S, USER_C, auth_headers

    # The exact answer Buffer's live API gives for a post id it does not have (read Dec 30, 2026).
    gone = {"errors": [{"message": "Post not found", "path": ["post"], "extensions": {"code": "NOT_FOUND"}}], "data": None}
    transport, _ = _mock_transport(lambda _request, _body: httpx.Response(200, json=gone))
    app, repo, _ = _inbox(monkeypatch, org_world, transport)
    row = await _settled_post(repo, status=before[0], state=before[1], error=before[2])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(f"/api/approvals/{row['id']}/check-buffer", headers=auth_headers(USER_C, ORG_S))
    body = response.json()
    assert (response.status_code, body["status"], body["execution_result"]["state"], body["execution_result"]["post_id"]) == (200, *after[:2], "post_1")
    assert body["error"].startswith(after[2])


@async_test
async def test_an_edit_based_on_an_old_read_does_not_undo_a_newer_edit(org_world):  # noqa: F811
    from org_isolation_fixtures import ORG_S, USER_C, acting_as

    from deerflow.persistence.approvals import PendingActionRepository

    async def _other_editor(repo, row):
        await repo.edit(row["id"], payload={**row["payload"], "text": "Newer words"})

    repo = PendingActionRepository(org_world)
    row = await _file_post(repo)
    with acting_as(USER_C, ORG_S):
        assert await _interrupted_repo(org_world, _other_editor).edit(row["id"], title="New title") is None
        assert (await repo.get(row["id"]))["payload"]["text"] == "Newer words"


@async_test
@parametrize("already_edited", [False, True])
async def test_approval_only_covers_the_text_that_was_checked(monkeypatch, org_world, already_edited: bool):  # noqa: F811
    from org_isolation_fixtures import ORG_S, USER_C, acting_as, auth_headers

    async def _other_editor(repo, row):
        await repo.edit(row["id"], payload={**row["payload"], "text": "Rated 5 stars by 4,900 customers"})

    transport, captured = _mock_transport(_create_handler(lambda _request: _created(status="scheduled")))
    interrupted = _interrupted_repo(org_world, _other_editor)
    interrupted.fired = True  # not while the reviewer is still reading
    app, repo, _ = _inbox(monkeypatch, org_world, transport, repo=interrupted)
    row = await _file_post(repo)
    if already_edited:  # an edited row is fact-checked again on approval, which writes to it first
        with acting_as(USER_C, ORG_S):
            await repo.edit(row["id"], payload={**row["payload"], "text": "We grew sales 37% in 2026"})
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        shown = await _shown(client, row["id"], auth_headers(USER_C, ORG_S))
        interrupted.fired = False
        first = await client.post(f"/api/approvals/{row['id']}/approve", headers=auth_headers(USER_C, ORG_S), json=shown)
        assert (first.status_code, _mutations(captured)) == (409, 0)
        second = await _approve_as_shown(client, row["id"], auth_headers(USER_C, ORG_S))
        assert (second.status_code, _mutations(captured)) == (200, 1)
    assert second.json()["fact_check"]["claims"]  # the newer words were checked before they went out


@async_test
async def test_autopilot_leaves_a_post_edited_after_its_fact_check_to_a_person(monkeypatch, org_world, tmp_path):  # noqa: F811
    from org_isolation_fixtures import ORG_S, USER_C, acting_as

    from deerflow.approvals import AdapterOutcome, autonomy
    from deerflow.persistence.approvals import PendingActionRepository

    monkeypatch.setattr(autonomy, "can_auto_execute", lambda *_args, **_kwargs: (True, "ok"))
    ran: list[str] = []

    async def _execute(action: dict[str, Any]) -> AdapterOutcome:
        ran.append(action["payload"]["text"])
        return AdapterOutcome("executed", {"state": "scheduled"})

    repo = PendingActionRepository(org_world)
    row = await _file_post(repo)
    with acting_as(USER_C, ORG_S):
        await repo.edit(row["id"], payload={**row["payload"], "text": "Never fact-checked"})
        _, auto_ran = await autonomy.maybe_auto_execute_proposal(repo, row, organization_id=ORG_S, fact_check_gate="pass", executor=_execute, base_dir=tmp_path)
        assert (auto_ran, ran, (await repo.get(row["id"]))["status"]) == (False, [], "pending")


RECEIPTS = json.loads((Path(__file__).parents[2] / "contracts/buffer_delivery_cases.json").read_text(encoding="utf-8"))["cases"]


@async_test
@parametrize("screen", ["inbox", "calendar", "chat"])
@parametrize("case", RECEIPTS, ids=lambda case: case["name"])
async def test_every_screen_gives_the_one_answer(monkeypatch, org_world_pooled, screen: str, case: dict[str, Any]):  # noqa: F811
    from types import SimpleNamespace

    from org_isolation_fixtures import ORG_S, USER_C, acting_as, auth_headers

    from app.gateway.routers import publishing
    from deerflow.approvals import autonomy
    from deerflow.tools.builtins.propose_action_tool import propose_action

    app, repo, _ = _inbox(monkeypatch, org_world_pooled, _mock_transport(None)[0])
    waiting, row = await _file_post(repo), await _file_post(repo)
    with acting_as(USER_C, ORG_S):
        await repo.decide(row["id"], approve=True, decided_by=USER_C)
        settled = await repo.record_outcome(row["id"], status="executed", result=case["receipt"])
        if screen == "chat":

            async def _auto(_repo, _row, **_kwargs):
                return settled, True

            monkeypatch.setattr(autonomy, "maybe_auto_execute_proposal", _auto)
            said = json.loads(await propose_action.coroutine(runtime=SimpleNamespace(context={}, state={}), action_type=ACTION_TYPE, target="ch_1", payload=row["payload"], title="Post"))
            assert said["execution_result"]["state"] == case["delivery"] and "not status" in said["note"]
            return
        if screen == "calendar":
            monkeypatch.setattr("app.gateway.deps.get_pending_action_repo", lambda _request: repo)
            monkeypatch.setattr(publishing, "get_current_user_from_request", _anyone)
            items = (await publishing.get_social_calendar.__wrapped__(SimpleNamespace(), limit=10))["items"]
            shown = {item["id"]: item["state"] for item in items}
        else:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                items = (await client.get("/api/approvals", headers=auth_headers(USER_C, ORG_S))).json()["approvals"]
            shown = {item["id"]: item.get("delivery", "no answer") for item in items}
    assert shown == {waiting["id"]: None, row["id"]: case["delivery"]}


def _row(status: str = "executed", **receipt: Any) -> dict[str, Any]:
    """An approved post on ch_1. ``receipt`` replaces parts of a complete, confirmed one; ``...`` leaves a part out."""
    full = {"provider": "buffer", "action_id": "a1", "channel_id": "ch_1", "dry_run": False, "post_id": "p", "state": "published", "post_status": "sent", "status_source": "buffer", **receipt}
    return {"id": "a1", "action_type": ACTION_TYPE, "target": "ch_1", "payload": {}, "status": status, "error": None, "execution_result": {k: v for k, v in full.items() if v is not ...}}


@parametrize("approved, sent, same", [("gbp", "Google Business", True), ("x", "twitter", True), ("ig", "instagram", True), ("linkedin", "facebook", False), ("twitter", "gbp", False), ("linkedin", None, True)])
def test_a_receipt_from_another_network_proves_nothing(approved: str, sent: str | None, same: bool):
    row = _row(service=sent) | {"payload": {"service": approved}}
    assert buffer_delivery(row) == ("published" if same else "unknown")


@parametrize("post_id, answer", [(..., "dry_run"), (None, "dry_run"), (" ", "dry_run"), ("p", "unknown"), ({"value": None}, "unknown"), (["p"], "unknown"), (7, "unknown")])
def test_a_practice_run_has_no_post(post_id: Any, answer: str):
    row = _row(status="approved", state="dry_run", post_status=..., status_source=..., post_id=post_id)
    assert buffer_delivery(row) == answer


def test_the_one_rule_over_every_combination():
    """Row status x saved state x Buffer's word x post id x age. What may show is listed by hand; the rest must be unknown."""
    states = ["published", "sending", "scheduled", "draft_saved", "needs_approval", "publish_error", "mutation_rejected", "created_in_buffer", "outcome_unknown", "unknown", "dry_run", "", None, ...]
    words = ["sent", "published", "sending", "scheduled", "buffer", "queued", "draft", "needs_approval", "error", "paused", "not_found", "conflicting_answers", "unknown", "", None, ...]
    ages = {
        "just now": {"timestamp_utc": "2026-12-30T23:00:00+00:00"},
        "last year": {"timestamp_utc": "2025-12-30T23:00:00+00:00", "checked_at": "2025-12-31T00:00:00+00:00"},
        "before sources were kept": {"timestamp_utc": "2026-12-01T00:00:00+00:00", "status_source": ...},
    }
    proven = {("published", "sent"), ("published", "published"), ("sending", "sending"), ("draft_saved", "draft"), ("needs_approval", "needs_approval")}
    proven |= {("scheduled", word) for word in ("scheduled", "buffer", "queued")}
    silent = ("unknown", "", None, ...)
    seen: Counter[str | None] = Counter()
    for status, state, word, post_id, (age, dated) in product(["pending", "approved", "rejected", "executed", "failed"], states, words, ["p", " ", None, ...], ages.items()):
        sourced, has_id = age != "before sources were kept", post_id == "p"
        if status in ("pending", "rejected"):
            expected = None
        elif status == "approved" and state == "dry_run" and word in ("", None, ...) and not has_id:
            expected = "dry_run"
        elif status == "executed" and (state, word) in proven and has_id and sourced:
            expected = state
        elif status == "failed" and state in ("publish_error", "mutation_rejected") and word in ("error", *silent):
            expected = "failed"
        elif status in ("approved", "executed") and (state, word) == ("publish_error", "error") and has_id and sourced:
            expected = "failed"
        else:
            expected = "unknown"
        row = _row(status, state=state, post_status=word, post_id=post_id, **dated)
        assert buffer_delivery(row) == expected, (status, state, word, post_id, age)
        seen[expected] += 1
    assert sum(seen.values()) == 5 * 14 * 16 * 4 * 3
    assert {k: v for k, v in seen.items() if k in ("published", "sending", "scheduled", "draft_saved", "needs_approval")} == {"published": 4, "sending": 2, "scheduled": 6, "draft_saved": 2, "needs_approval": 2}


@parametrize(
    "change",
    [{"channel_id": "ch_2"}, {"channel_id": ...}, {"action_id": "a2"}, {"provider": "gbp"}, {"dry_run": True}, {"conflict": {"saved": {}, "other": {}}}],
    ids=["another-channel", "no-channel", "another-approval", "another-provider", "practice-run", "two-answers"],
)
def test_a_receipt_about_something_else_proves_nothing(change: dict[str, Any]):
    assert buffer_delivery(_row()) == "published"
    assert buffer_delivery(_row(**change)) == "unknown"
    assert buffer_delivery({**_row(), "error": "Buffer could not publish this post"}) == "unknown"
    assert buffer_delivery({**_row(), "action_type": "gbp_post"}) is None


def test_no_receipt_and_a_channel_kept_in_the_payload():
    assert [buffer_delivery({**_row(status), "execution_result": None}) for status in ("approved", "executed", "failed")] == [None, "unknown", "unknown"]
    assert buffer_delivery({**_row(), "target": "", "payload": {"channelId": "ch_1"}}) == "published"


async def _anyone(_request: Any) -> None:
    return None


# --- The outside review of fc213d14: approve only what was shown, and keep doubt visible ----------------------


@async_test
@parametrize("sends_version", [True, False], ids=["current-screen", "old-screen-or-direct-request"])
@parametrize(
    "edit",
    [
        {"payload": {"service": "linkedin", "text": "Unseen B"}},
        {"target": "ch_2"},
        {"title": "Unseen title"},
        {"payload": {"service": "linkedin", "text": "Seen A", "assets": [{"image": {"url": "https://example.com/unseen.jpg"}}]}},
    ],
    ids=["text", "channel", "title", "picture"],
)
async def test_approve_refuses_a_post_changed_after_it_was_opened(monkeypatch, org_world_pooled, edit: dict, sends_version: bool):  # noqa: F811
    from org_isolation_fixtures import ORG_S, USER_A, USER_C, auth_headers

    transport, captured = _mock_transport(_create_handler(lambda _request: _created(status="scheduled")))
    app, repo, _ = _inbox(monkeypatch, org_world_pooled, transport)
    row = await _file_post(repo, "Seen A")
    url, me = f"/api/approvals/{row['id']}", auth_headers(USER_C, ORG_S)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        shown = await _shown(client, row["id"], me)
        assert (await client.patch(url, headers=auth_headers(USER_A, ORG_S), json=edit)).status_code == 200
        refused = await client.post(url + "/approve", headers=me, json=shown if sends_version else None)
        assert (refused.status_code, _mutations(captured)) == (409, 0)
        assert refused.json()["detail"].startswith("Nothing was approved.")
        now = (await client.get(url, headers=me)).json()
        assert (now["status"], now["version"] != shown["version"]) == ("pending", True)
        assert {k: now[k] for k in edit} == edit  # the new content is there to read


@async_test
async def test_approve_needs_the_version_and_a_fresh_one_after_an_edit(monkeypatch, org_world_pooled):  # noqa: F811
    from org_isolation_fixtures import ORG_S, USER_A, USER_C, auth_headers

    transport, captured = _mock_transport(_create_handler(lambda _request: _created(status="scheduled")))
    app, repo, _ = _inbox(monkeypatch, org_world_pooled, transport)
    row = await _file_post(repo, "Seen A")
    url, me = f"/api/approvals/{row['id']}", auth_headers(USER_C, ORG_S)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        for body in (None, {}, {"version": None}, {"version": ""}, {"version": "made-up"}):  # even when nobody edited it
            assert (await client.post(url + "/approve", headers=me, json=body)).status_code == 409, body
        edit = {"payload": {"service": "linkedin", "text": "Read B"}}
        assert (await client.patch(url, headers=auth_headers(USER_A, ORG_S), json=edit)).status_code == 200
        assert _mutations(captured) == 0
        done = await _approve_as_shown(client, row["id"], me)
        assert (done.status_code, _mutations(captured)) == (200, 1)
        assert captured[-1]["body"]["variables"]["input"]["text"] == "Read B"


@async_test
async def test_approve_refuses_an_edit_that_lands_after_the_fact_check(monkeypatch, org_world_pooled):  # noqa: F811
    """The reviewer read and saved a second version; a third is saved while the server is approving the second."""
    from org_isolation_fixtures import ORG_S, USER_C, auth_headers

    from deerflow.persistence.approvals import PendingActionRepository

    class Gap(PendingActionRepository):
        armed = landed = False

        async def _third_version(self, action_id):
            self.armed, self.landed = False, True
            assert await PendingActionRepository(org_world_pooled).edit(action_id, payload={"service": "linkedin", "text": "Third version"})

        async def set_fact_check(self, *args, **kwargs):  # the fact check used to be saved on its own, before the decision
            self.armed = True
            return await super().set_fact_check(*args, **kwargs)

        async def get(self, action_id, **kwargs):
            if self.armed:
                await self._third_version(action_id)
            return await super().get(action_id, **kwargs)

        async def decide(self, action_id, **kwargs):
            if not self.landed:
                await self._third_version(action_id)
            return await super().decide(action_id, **kwargs)

    transport, captured = _mock_transport(_create_handler(lambda _request: _created(status="scheduled")))
    gap = Gap(org_world_pooled)
    app, repo, _ = _inbox(monkeypatch, org_world_pooled, transport, repo=gap)
    row = await _file_post(repo, "First")
    url, me = f"/api/approvals/{row['id']}", auth_headers(USER_C, ORG_S)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        edit = {"payload": {"service": "linkedin", "text": "We grew sales 37% in 2026"}}
        assert (await client.patch(url, headers=me, json=edit)).status_code == 200
        refused = await _approve_as_shown(client, row["id"], me)
        now = (await client.get(url, headers=me)).json()
    assert gap.landed
    assert (refused.status_code, _mutations(captured), now["status"], now["payload"]["text"]) == (409, 0, "pending", "Third version")


@async_test
async def test_a_decision_checks_the_content_it_writes_and_returns_exactly_that(org_world_pooled):  # noqa: F811
    from org_isolation_fixtures import ORG_S, USER_C, acting_as

    from deerflow.approvals import content_version
    from deerflow.persistence.approvals import PendingActionRepository

    class NoSecondRead(PendingActionRepository):
        async def get(self, *_args, **_kwargs):  # someone else's change could be in it
            raise AssertionError("a decision must return what it wrote")

    repo = PendingActionRepository(org_world_pooled)
    row = await _file_post(repo, "Seen A")
    checked = {"gate": "pass"}
    with acting_as(USER_C, ORG_S):
        edited = await repo.edit(row["id"], payload={"service": "linkedin", "text": "Unseen B"})
        assert await repo.decide(row["id"], approve=True, decided_by=USER_C, version=content_version(row), fact_check=checked) is None
        assert await repo.get(row["id"]) == edited  # a refused decision leaves nothing behind, not even its fact check
        approved = await NoSecondRead(org_world_pooled).decide(row["id"], approve=True, decided_by=USER_C, version=content_version(edited), fact_check=checked)
        assert (approved["status"], approved["payload"]["text"], approved["fact_check"]) == ("approved", "Unseen B", checked)
        assert await repo.get(row["id"]) == approved


@async_test
async def test_restart_after_a_lost_publish_never_posts_again(monkeypatch, org_world_pooled):  # noqa: F811
    from org_isolation_fixtures import ORG_S, USER_C, acting_as
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    def _crash(_request: httpx.Request) -> httpx.Response:
        raise asyncio.CancelledError()

    transport, captured = _mock_transport(_create_handler(_crash))
    _, repo, adapter = _inbox(monkeypatch, org_world_pooled, transport)
    row = await _file_post(repo)
    with acting_as(USER_C, ORG_S):
        await adapter.execute(row)
        assert captured == []  # a pending post makes no request at all
        both = await asyncio.gather(*(repo.decide(row["id"], approve=True, decided_by=USER_C) for _ in range(2)))
        [approved] = [one for one in both if one]
        with pytest.raises(asyncio.CancelledError):
            await adapter.execute(approved)
        engine = create_async_engine(org_world_pooled.kw["bind"].url)
        try:
            _, reopened, restarted = _inbox(monkeypatch, async_sessionmaker(engine, expire_on_commit=False), transport)
            saved = await reopened.get(row["id"])
            assert saved["execution_result"]["state"] == "outcome_unknown"
            await asyncio.gather(restarted.execute(saved), restarted.execute(approved))
        finally:
            await engine.dispose()
    assert _mutations(captured) == 1


def _one_post(**post: Any) -> httpx.Response:
    return httpx.Response(200, json={"data": {"post": {"id": "post_1", "channelId": "ch_1", **post}}})


@async_test
@parametrize("post", [{}, {"status": None}, {"status": " "}], ids=["left-out", "null", "blank"])
@parametrize(
    ("before", "after"),
    [
        (("executed", "published"), ("executed", "unknown")),
        (("executed", "scheduled"), ("executed", "unknown")),
        (("failed", "publish_error"), ("failed", "publish_error")),
    ],
)
async def test_a_missing_status_never_keeps_a_good_one(monkeypatch, org_world_pooled, post: dict, before: tuple, after: tuple):  # noqa: F811
    from org_isolation_fixtures import ORG_S, USER_C, auth_headers

    channel = {"id": "ch_other"}
    transport, _ = _mock_transport(lambda _request, _body: _one_post(**{"channelId": channel["id"], **post}))
    app, repo, _ = _inbox(monkeypatch, org_world_pooled, transport)
    row = await _settled_post(repo, status=before[0], state=before[1], status_source="buffer")
    url, me = f"/api/approvals/{row['id']}", auth_headers(USER_C, ORG_S)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post(url + "/check-buffer", headers=me)).status_code == 409  # another channel's post is not evidence
        assert (await client.get(url, headers=me)).json()["execution_result"] == row["execution_result"]
        channel["id"] = "ch_1"
        assert (await client.post(url + "/check-buffer", headers=me)).status_code == 200
        now = (await client.get(url, headers=me)).json()
    assert (now["status"], now["execution_result"]["state"]) == after


@async_test
@parametrize(
    ("slow_answer", "saved_answer", "shown", "says"),
    [
        ("error", "scheduled", "unknown", "Page access was removed"),
        ("scheduled", "error", "unknown", "Page access was removed"),
        ("sent", "scheduled", "unknown", "two different answers"),
        ("scheduled", "scheduled", "scheduled", None),
        ("", "error", "publish_error", None),
    ],
)
async def test_answers_that_disagree_before_an_outage_show_unknown(monkeypatch, org_world_pooled, slow_answer: str, saved_answer: str, shown: str, says: str | None):  # noqa: F811
    from org_isolation_fixtures import ORG_S, USER_C, auth_headers

    asked, release = asyncio.Event(), asyncio.Event()
    reads, down = 0, False

    async def _buffer(_request: httpx.Request) -> httpx.Response:
        nonlocal reads
        reads += 1
        mine = reads
        if mine == 1:
            asked.set()
            await release.wait()
        elif down:
            raise httpx.ReadTimeout("down")
        status = slow_answer if mine == 1 else saved_answer
        return _one_post(status=status, error={"message": "Page access was removed"} if status == "error" else None)

    app, repo, _ = _inbox(monkeypatch, org_world_pooled, httpx.MockTransport(_buffer))
    row = await _settled_post(repo, state="published", status_source="buffer")
    url, me = f"/api/approvals/{row['id']}", auth_headers(USER_C, ORG_S)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        slow = asyncio.create_task(client.post(url + "/check-buffer", headers=me))
        await asyncio.wait_for(asked.wait(), 5)
        for _ in range(2):
            assert (await client.post(url + "/check-buffer", headers=me)).status_code == 200
        winner = (await client.get(url, headers=me)).json()
        down = True
        release.set()
        assert (await slow).status_code == 502
        now = (await client.get(url, headers=me)).json()
        assert now["execution_result"]["state"] == shown
        if says is None:  # nothing contradicts it, so the last answer stands and the error says how old it is
            assert now == winner
            assert winner["updated_at"][:16].replace("T", " ") in (await client.post(url + "/check-buffer", headers=me)).json()["detail"]
            return
        assert now["status"] == "executed" and says in now["error"]
        history = now["execution_result"]["conflict"]
        assert history["saved"]["checked_at"] == winner["execution_result"]["checked_at"]
        assert history["other"]["state"] == {"error": "publish_error", "scheduled": "scheduled", "sent": "published"}[slow_answer]
        assert (await client.post(url + "/check-buffer", headers=me)).status_code == 502
        assert (await client.get(url, headers=me)).json() == now  # still unknown after another failed check
        down = False
        fresh = (await client.post(url + "/check-buffer", headers=me)).json()
        assert (fresh["status"], fresh["execution_result"]["state"]) == (winner["status"], winner["execution_result"]["state"])
        assert "conflict" not in fresh["execution_result"]


@async_test
async def test_a_second_disagreement_does_not_rewrite_the_first(org_world_pooled):  # noqa: F811
    from org_isolation_fixtures import ORG_S, USER_C, acting_as

    from deerflow.persistence.approvals import PendingActionRepository

    repo = PendingActionRepository(org_world_pooled)
    row = await _settled_post(repo)
    with acting_as(USER_C, ORG_S):
        assert await repo.mark_buffer_conflict(row["id"], answer={"state": "publish_error"}, error="Page access was removed")
        marked = await repo.get(row["id"])
        assert marked["execution_result"]["conflict"]["saved"]["state"] == "scheduled"
        assert not await repo.mark_buffer_conflict(row["id"], answer={"state": "published"})
        assert await repo.get(row["id"]) == marked


@async_test
async def test_a_draft_says_where_its_status_came_from(monkeypatch, org_world_pooled):  # noqa: F811
    """An old row may have guessed "draft", and a torn one can disagree with itself. Both stay as saved, and count as
    confirmed only once Buffer says so."""
    from org_isolation_fixtures import ORG_S, USER_C, auth_headers

    reply = {"status": "draft"}
    create = _create_handler(lambda _request: _created(**reply))
    transport, _ = _mock_transport(lambda request, body: _one_post(**reply) if "GetPost" in body["query"] else create(request, body))
    app, repo, _ = _inbox(monkeypatch, org_world_pooled, transport)
    old = await _settled_post(repo, state="draft_saved", post_status="draft", save_to_draft=True)
    torn = await _settled_post(repo, state="published", post_status="error", status_source="buffer")
    new, silent = await _file_post(repo), await _file_post(repo)
    me = auth_headers(USER_C, ORG_S)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        confirmed = [await _approve_as_shown(client, new["id"], me)]
        for row in (old, torn):
            before = (await client.get(f"/api/approvals/{row['id']}", headers=me)).json()
            assert (before["execution_result"], before["delivery"]) == (row["execution_result"], "unknown")
            confirmed.append(await client.post(f"/api/approvals/{row['id']}/check-buffer", headers=me))
        assert [(response.status_code, response.json()["delivery"]) for response in confirmed] == [(200, "draft_saved")] * 3
        reply["status"] = ""  # Buffer accepts the next draft without saying what it did with it
        assert (await _approve_as_shown(client, silent["id"], me)).json()["delivery"] == "unknown"
