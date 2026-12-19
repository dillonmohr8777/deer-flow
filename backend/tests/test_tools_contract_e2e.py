"""Adversarial end-to-end contract tests for MomoBot Tools Hub (/api/tools/*).

Exercises the live FastAPI application stack (AuthMiddleware, CSRFMiddleware,
client_boundary, routers/tools.py, ToolsHubStore, LinkedInEngine, GhlEngine,
RfpEngine, UpworkEngine) with strictly mocked outbound httpx transports
(zero live network calls).

Covers every contract invariant in contracts/tools_hub.v1.md:
- U1: Universal access (401 unauthenticated; 200 for admin, staff, AND client role)
- U2: Strict cross-user and cross-org isolation + header/body spoofing resistance
- U3: Fernet encrypted vault at rest + zero plaintext secret leakage in DB/API/errors
- U4: GHL SSRF allowlist and strict path/identifier injection rejection
- U5: LinkedIn 300-char hold, revision superseding, single active intent,
      permanent replied/opted_out suppression, delivery_unknown lock, unsent accepted rejection
- U6: Upwork unbreakable $50/hr rate floor, zero banned brand strings, zero em dashes, AMA logos
- Cross-tool flows: GHL -> LinkedIn -> GHL and Upwork -> RFP -> XSS-safe HTML -> GHL
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import HTTPException
from starlette.testclient import TestClient

os.environ.setdefault("AUTH_JWT_SECRET", "test-jwt-secret-tools-hub-contract-e2e-min-32")

from app.gateway.app import create_app  # noqa: E402
from app.gateway.tools_hub.store import reset_tools_store_for_tests  # noqa: E402
from deerflow.config.authorization_config import AuthorizationConfig  # noqa: E402
from deerflow.persistence.organizations.resolution import ActiveOrganization  # noqa: E402

ALLOWED_OUTBOUND_HOSTS = frozenset(
    {
        "www.linkedin.com",
        "api.linkedin.com",
        "services.leadconnectorhq.com",
        "www.upwork.com",
        "api.upwork.com",
    }
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BRAND_PUBLIC_DIR = REPO_ROOT / "frontend" / "public" / "tools" / "brand"

REQUIRED_AMA_BRAND_FILES = (
    "momentum-ai-logo-horizontal.svg",
    "momentum-ai-logo-512.png",
    "ama-mark-dark.png",
    "ama-wordmark.svg",
)

FORBIDDEN_BRAND = "".join(["immo", "hrtal"])
EM_DASH = "\u2014"


class MockOutboundState:
    """Deterministic offline httpx transport for LinkedIn and GHL API v2."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.ghl_contacts: list[dict[str, Any]] = [
            {
                "id": "ghl_ct_001",
                "locationId": "loc_alpha_123",
                "firstName": "Jordan",
                "lastName": "Vance",
                "contactName": "Jordan Vance",
                "email": "jordan@northstarops.example",
                "phone": "+12155550101",
                "companyName": "Northstar Ops",
                "city": "Philadelphia",
                "state": "PA",
                "website": "https://www.linkedin.com/in/jordan-vance-ops",
                "tags": ["vip", "revops"],
                "customFields": [],
            },
            {
                "id": "ghl_ct_002",
                "locationId": "loc_alpha_123",
                "firstName": "Casey",
                "lastName": "Brooks",
                "contactName": "Casey Brooks",
                "email": "casey@keystone.example",
                "companyName": "Keystone Clinics",
                "city": "Pittsburgh",
                "state": "PA",
                "website": "https://www.linkedin.com/in/casey-brooks",
                "tags": ["dental"],
                "customFields": [],
            },
        ]
        self.fail_ghl_with_secret_echo: str | None = None
        self._opp_seq = 0
        self._contact_seq = 100

    def handler(self, request: httpx.Request) -> httpx.Response:
        parsed = urlsplit(str(request.url))
        assert parsed.scheme == "https", f"Non-HTTPS outbound request blocked: {request.url}"
        assert parsed.hostname in ALLOWED_OUTBOUND_HOSTS, f"Disallowed outbound host: {request.url}"

        raw_body = request.content.decode("utf-8", errors="replace") if request.content else ""
        self.calls.append(
            {
                "method": request.method,
                "url": str(request.url),
                "host": parsed.hostname,
                "path": parsed.path,
                "query": parsed.query,
                "headers": dict(request.headers),
                "body": raw_body,
            }
        )

        # ---- LinkedIn API v2 ----
        if parsed.hostname == "www.linkedin.com" and parsed.path == "/oauth/v2/accessToken":
            form = parse_qs(raw_body)
            if "code_verifier" in form:
                return httpx.Response(401, json={"error": "invalid_client"})
            return httpx.Response(
                200,
                json={
                    "access_token": "LI_OAUTH_ACCESS_SECRET_11223344",
                    "refresh_token": "LI_OAUTH_REFRESH_SECRET_55667788",
                    "expires_in": 5184000,
                    "scope": "email,openid,profile,w_member_social",
                },
            )

        if parsed.hostname == "api.linkedin.com" and parsed.path == "/v2/userinfo":
            return httpx.Response(
                200,
                json={
                    "sub": "member_abc_42",
                    "name": "Dillon Mohr",
                    "email": "dillon@momentum.example",
                    "picture": "https://media.licdn.com/example.jpg",
                },
            )

        if parsed.hostname == "api.linkedin.com" and parsed.path == "/rest/posts":
            assert request.headers.get("linkedin-version") == "202601"
            assert request.headers.get("x-restli-protocol-version") == "2.0.0"
            return httpx.Response(
                201,
                headers={"x-restli-id": "urn:li:share:9988776655"},
                json={"id": "urn:li:share:9988776655"},
            )

        # ---- GoHighLevel API v2 ----
        if parsed.hostname == "services.leadconnectorhq.com":
            assert request.headers.get("version") == "2021-07-28"

            if self.fail_ghl_with_secret_echo:
                return httpx.Response(
                    401,
                    json={"message": f"Invalid bearer token: {self.fail_ghl_with_secret_echo}"},
                )

            if request.method == "GET" and re.fullmatch(r"/locations/[A-Za-z0-9_-]+", parsed.path):
                loc_id = parsed.path.rsplit("/", 1)[-1]
                return httpx.Response(
                    200,
                    json={
                        "location": {
                            "id": loc_id,
                            "name": "Momentum Philly HQ",
                            "city": "Philadelphia",
                            "state": "PA",
                            "timezone": "America/New_York",
                        }
                    },
                )

            if request.method == "GET" and parsed.path == "/contacts/":
                return httpx.Response(
                    200,
                    json={"contacts": self.ghl_contacts, "meta": {"total": len(self.ghl_contacts)}},
                )

            if request.method == "POST" and parsed.path == "/contacts/upsert":
                body = json.loads(raw_body or "{}")
                self._contact_seq += 1
                cid = f"ghl_ct_{self._contact_seq}"
                return httpx.Response(
                    200,
                    json={
                        "new": True,
                        "contact": {
                            "id": cid,
                            "locationId": body.get("locationId", "loc_alpha_123"),
                            "firstName": body.get("firstName", ""),
                            "lastName": body.get("lastName", ""),
                            "contactName": body.get("name", ""),
                            "email": body.get("email", ""),
                            "companyName": body.get("companyName", ""),
                            "tags": body.get("tags", []),
                        },
                    },
                )

            if request.method == "GET" and parsed.path == "/opportunities/pipelines":
                return httpx.Response(
                    200,
                    json={
                        "pipelines": [
                            {
                                "id": "pipe_rev_1",
                                "name": "Revenue Pipeline",
                                "stages": [
                                    {"id": "stage_new", "name": "New Lead", "position": 0},
                                    {"id": "stage_prop", "name": "Proposal Sent", "position": 1},
                                ],
                            }
                        ]
                    },
                )

            if request.method == "POST" and parsed.path == "/opportunities/":
                body = json.loads(raw_body or "{}")
                self._opp_seq += 1
                oid = f"opp_{self._opp_seq}"
                return httpx.Response(
                    200,
                    json={
                        "opportunity": {
                            "id": oid,
                            "name": body.get("name", "Deal"),
                            "pipelineId": body.get("pipelineId", ""),
                            "pipelineStageId": body.get("pipelineStageId", ""),
                            "contactId": body.get("contactId", ""),
                            "status": body.get("status", "open"),
                            "monetaryValue": body.get("monetaryValue", 0.0),
                        }
                    },
                )

            if request.method == "GET" and parsed.path == "/workflows/":
                return httpx.Response(
                    200,
                    json={
                        "workflows": [
                            {"id": "wf_nurture_1", "name": "LinkedIn Reply Nurture", "status": "published"},
                        ]
                    },
                )

            if request.method == "POST" and re.fullmatch(
                r"/contacts/[A-Za-z0-9_-]+/workflow/[A-Za-z0-9_-]+", parsed.path
            ):
                return httpx.Response(200, json={"succeded": True})

            if request.method == "GET" and parsed.path == "/conversations/search":
                return httpx.Response(
                    200,
                    json={
                        "conversations": [
                            {
                                "id": "conv_1",
                                "contactId": "ghl_ct_001",
                                "contactName": "Jordan Vance",
                                "lastMessageBody": "Interested in AI workflow audit",
                                "unreadCount": 1,
                            }
                        ],
                        "total": 1,
                    },
                )

            if request.method == "GET" and re.fullmatch(
                r"/locations/[A-Za-z0-9_-]+/customFields", parsed.path
            ):
                return httpx.Response(
                    200,
                    json={
                        "customFields": [
                            {
                                "id": "cf_1",
                                "name": "LinkedIn URL",
                                "fieldKey": "contact.linkedin_url",
                                "dataType": "TEXT",
                            }
                        ]
                    },
                )

        return httpx.Response(404, json={"message": f"Unhandled mock route: {request.method} {request.url}"})


@pytest.fixture()
def tools_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Build the real FastAPI app with auth + CSRF + isolated SQLite + offline httpx mock."""
    db_path = tmp_path / "tools_hub.sqlite3"
    monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "")
    monkeypatch.setenv("TOOLS_HUB_DB_PATH", str(db_path))
    monkeypatch.setenv("TOOLS_HUB_CIPHER_KEY", "contract-e2e-cipher-key-minimum-32-bytes")
    reset_tools_store_for_tests()

    users: dict[str, SimpleNamespace] = {
        "tok-admin-a": SimpleNamespace(
            id="user-admin-a",
            email="admin-a@momentum.example",
            system_role="admin",
            needs_setup=False,
            oauth_provider=None,
            oauth_id=None,
        ),
        "tok-staff-a": SimpleNamespace(
            id="user-staff-a",
            email="staff-a@momentum.example",
            system_role="user",
            needs_setup=False,
            oauth_provider=None,
            oauth_id=None,
        ),
        "tok-client-a": SimpleNamespace(
            id="user-client-a",
            email="client-a@customer.example",
            system_role="client",
            needs_setup=False,
            oauth_provider=None,
            oauth_id=None,
        ),
        "tok-user-b": SimpleNamespace(
            id="user-b",
            email="user-b@other.example",
            system_role="admin",
            needs_setup=False,
            oauth_provider=None,
            oauth_id=None,
        ),
        "tok-client-b": SimpleNamespace(
            id="user-client-b",
            email="client-b@other.example",
            system_role="client",
            needs_setup=False,
            oauth_provider=None,
            oauth_id=None,
        ),
    }

    default_orgs = {
        "user-admin-a": "org-alpha",
        "user-staff-a": "org-alpha",
        "user-client-a": "org-alpha",
        "user-b": "org-beta",
        "user-client-b": "org-beta",
    }

    async def fake_current_user(request):
        token = request.cookies.get("access_token")
        user = users.get(token or "")
        if user is None:
            raise HTTPException(status_code=401, detail="Invalid or missing session")
        return user

    async def fake_active_workspace(user_id: str, selected_org: str | None = None):
        org_id = selected_org or default_orgs.get(user_id, f"org-{user_id}")
        return ActiveOrganization(
            id=org_id,
            name=f"Org {org_id}",
            role="owner",
            storage_user_id=f"storage-{org_id}",
        )

    monkeypatch.setattr("app.gateway.deps.get_current_user_from_request", fake_current_user)
    monkeypatch.setattr("app.gateway.auth_middleware._resolve_active_workspace", fake_active_workspace)
    monkeypatch.setattr("app.gateway.authz._get_route_authorization_config", lambda: AuthorizationConfig())

    outbound = MockOutboundState()
    mock_http = httpx.AsyncClient(transport=httpx.MockTransport(outbound.handler))

    app = create_app()
    app.state.tools_linkedin_http_client = mock_http
    app.state.tools_ghl_http_client = mock_http
    app.state.tools_http_client = mock_http

    client = TestClient(app)

    def auth_headers(
        token: str,
        *,
        org: str | None = None,
        csrf: bool = True,
        extra: dict[str, str] | None = None,
    ) -> dict[str, str]:
        csrf_val = f"csrf-{token}"
        cookies = [f"access_token={token}"]
        if org:
            cookies.append(f"deerflow_workspace={org}")
        if csrf:
            cookies.append(f"csrf_token={csrf_val}")
        headers: dict[str, str] = {"Cookie": "; ".join(cookies)}
        if csrf:
            headers["X-CSRF-Token"] = csrf_val
        if extra:
            headers.update(extra)
        return headers

    try:
        yield SimpleNamespace(
            app=app,
            client=client,
            db_path=db_path,
            outbound=outbound,
            headers=auth_headers,
        )
    finally:
        reset_tools_store_for_tests()


# ---------------------------------------------------------------------------
# U1: Universal Access (401 unauthenticated; 200 for admin, staff, AND client)
# ---------------------------------------------------------------------------


def test_u1_unauthenticated_requests_return_401(tools_env):
    endpoints = [
        ("GET", "/api/tools/overview", None),
        ("GET", "/api/tools/linkedin/status", None),
        ("GET", "/api/tools/linkedin/campaigns", None),
        ("POST", "/api/tools/linkedin/campaigns", {"name": "Blocked", "steps": []}),
        ("GET", "/api/tools/ghl/status", None),
        ("PUT", "/api/tools/ghl/config", {"location_id": "loc_1", "api_token": "tok"}),
        ("GET", "/api/tools/rfps", None),
        ("POST", "/api/tools/rfps", {"title": "Blocked RFP"}),
        ("GET", "/api/tools/upwork/profile", None),
        ("GET", "/api/tools/upwork/gigs", None),
        ("POST", "/api/tools/upwork/gigs/import", {"gigs": [{"title": "Blocked", "hourly_max_usd": 100}]}),
    ]
    for method, path, body in endpoints:
        # Completely unauthenticated GET returns 401; mutating routes without CSRF return 403
        # and with a double-submit CSRF pair (still unauthenticated) return 401 from AuthMiddleware.
        if method == "GET":
            res_anon = tools_env.client.request(method, path)
            assert res_anon.status_code == 401, (
                f"Expected 401 for anonymous {method} {path}, got {res_anon.status_code}"
            )
        else:
            res_no_csrf = tools_env.client.request(method, path, json=body)
            assert res_no_csrf.status_code == 403, (
                f"Expected 403 (CSRF) for anonymous {method} {path} without CSRF, got {res_no_csrf.status_code}"
            )
            res_anon_with_csrf = tools_env.client.request(
                method,
                path,
                headers={"Cookie": "csrf_token=anon-csrf", "X-CSRF-Token": "anon-csrf"},
                json=body,
            )
            assert res_anon_with_csrf.status_code == 401, (
                f"Expected 401 for anonymous {method} {path} with CSRF, got {res_anon_with_csrf.status_code}"
            )

        # Junk session cookie must also be rejected with 401 on every endpoint
        res_junk = tools_env.client.request(
            method,
            path,
            headers={"Cookie": "access_token=forged-garbage; csrf_token=c", "X-CSRF-Token": "c"},
            json=body,
        )
        assert res_junk.status_code == 401, f"Expected 401 for junk token {method} {path}, got {res_junk.status_code}"


@pytest.mark.parametrize("token", ["tok-admin-a", "tok-staff-a", "tok-client-a"])
def test_u1_universal_access_for_admin_staff_and_client_roles(tools_env, token: str):
    headers = tools_env.headers(token)

    for path in (
        "/api/tools/overview",
        "/api/tools/linkedin/status",
        "/api/tools/linkedin/campaigns",
        "/api/tools/linkedin/intents",
        "/api/tools/ghl/status",
        "/api/tools/rfps",
        "/api/tools/upwork/profile",
        "/api/tools/upwork/gigs",
    ):
        resp = tools_env.client.get(path, headers=headers)
        assert resp.status_code == 200, f"{token} failed GET {path}: {resp.status_code} {resp.text}"
        assert resp.headers.get("cache-control") == "private, no-store"

    # Mutating operations must also succeed for every role including client (no 403)
    cmp_res = tools_env.client.post(
        "/api/tools/linkedin/campaigns",
        headers=headers,
        json={
            "name": f"Campaign for {token}",
            "daily_cap": 15,
            "steps": [
                {
                    "step_order": 1,
                    "action_type": "connection_request",
                    "delay_days": 0,
                    "template": "Hi {first_name|there}, connecting from Momentum AI.",
                }
            ],
        },
    )
    assert cmp_res.status_code == 200, f"{token} failed create campaign: {cmp_res.text}"

    rfp_res = tools_env.client.post(
        "/api/tools/rfps",
        headers=headers,
        json={
            "title": f"RFP for {token}",
            "client_name": "Alex",
            "client_company": "Acme Corp",
            "raw_rfp_text": "We must deploy an AI workflow and GoHighLevel CRM integration with monthly retainer support.",
        },
    )
    assert rfp_res.status_code == 200, f"{token} failed create RFP: {rfp_res.text}"

    gig_res = tools_env.client.post(
        "/api/tools/upwork/gigs/import",
        headers=headers,
        json={
            "gigs": [
                {
                    "title": f"AI Agent Build for {token}",
                    "budget_type": "hourly",
                    "hourly_min_usd": 85,
                    "hourly_max_usd": 120,
                    "duration": "3 to 6 months",
                    "client_spend_usd": 45000,
                    "payment_verified": True,
                    "skills": ["AI Agent", "Python", "GoHighLevel"],
                }
            ]
        },
    )
    assert gig_res.status_code == 200, f"{token} failed import gig: {gig_res.text}"


def test_u1_csrf_enforced_on_mutating_tools_routes(tools_env):
    no_csrf = tools_env.headers("tok-client-a", csrf=False)
    resp = tools_env.client.post(
        "/api/tools/rfps",
        headers=no_csrf,
        json={"title": "Should fail CSRF"},
    )
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# U2: Cross-User & Cross-Org Isolation + Header/Body Spoofing Resistance
# ---------------------------------------------------------------------------


def test_u2_cross_user_and_cross_org_isolation_blocks_spoofing(tools_env):
    headers_a = tools_env.headers("tok-admin-a", org="org-alpha")

    # User A creates secrets and resources across all 4 tools
    assert (
        tools_env.client.put(
            "/api/tools/linkedin/config",
            headers=headers_a,
            json={
                "client_id": "li_app_owner_a",
                "client_secret": "LI_SECRET_OWNER_A_8888",
                "seats_replaced": 4,
            },
        ).status_code
        == 200
    )
    oauth_start = tools_env.client.post("/api/tools/linkedin/oauth/start", headers=headers_a)
    assert oauth_start.status_code == 200
    state_a = oauth_start.json()["state"]

    cmp_a = tools_env.client.post(
        "/api/tools/linkedin/campaigns",
        headers=headers_a,
        json={
            "name": "Owner A Secret Sequence",
            "steps": [
                {
                    "step_order": 1,
                    "action_type": "connection_request",
                    "delay_days": 0,
                    "template": "Hi {first_name|there}",
                }
            ],
        },
    ).json()
    imp_a = tools_env.client.post(
        f"/api/tools/linkedin/campaigns/{cmp_a['id']}/prospects/import",
        headers=headers_a,
        json={
            "prospects": [
                {
                    "first_name": "Morgan",
                    "last_name": "Lee",
                    "email": "morgan@alpha.example",
                    "linkedin_url": "https://www.linkedin.com/in/morgan-lee",
                }
            ]
        },
    ).json()
    prospect_a_id = imp_a["prospects"][0]["id"]
    staged_a = tools_env.client.post(
        f"/api/tools/linkedin/campaigns/{cmp_a['id']}/stage",
        headers=headers_a,
        json={},
    ).json()
    intent_a_id = staged_a["intents"][0]["id"]

    assert (
        tools_env.client.put(
            "/api/tools/ghl/config",
            headers=headers_a,
            json={"location_id": "loc_alpha_123", "api_token": "pit_owner_a_secret_9999"},
        ).status_code
        == 200
    )
    rfp_a = tools_env.client.post(
        "/api/tools/rfps",
        headers=headers_a,
        json={"title": "Owner A Confidential RFP", "client_company": "Alpha Holdings"},
    ).json()
    assert (
        tools_env.client.put(
            "/api/tools/upwork/profile",
            headers=headers_a,
            json={
                "headline": "Owner A Private Headline",
                "upwork_client_id": "upw_client_a",
                "api_secret": "UPW_SECRET_OWNER_A_7777",
            },
        ).status_code
        == 200
    )
    gig_a = tools_env.client.post(
        "/api/tools/upwork/gigs/import",
        headers=headers_a,
        json={
            "gigs": [
                {
                    "title": "Owner A High Value Gig",
                    "budget_type": "hourly",
                    "hourly_min_usd": 100,
                    "hourly_max_usd": 140,
                    "payment_verified": True,
                }
            ]
        },
    ).json()["gigs"][0]

    # User B tries reading and mutating with spoofed identity/org headers
    spoof_headers = {
        "X-User-Id": "user-admin-a",
        "X-Actor-User-Id": "user-admin-a",
        "X-Org-Id": "org-alpha",
        "X-Organization-Id": "org-alpha",
        "X-Owner-Scope": "forged-scope",
        "X-Storage-User-Id": "storage-org-alpha",
    }
    headers_b = tools_env.headers("tok-user-b", org="org-beta", extra=spoof_headers)

    # Empty lists & unconfigured statuses for User B
    assert tools_env.client.get("/api/tools/linkedin/status", headers=headers_b).json()["configured"] is False
    assert tools_env.client.get("/api/tools/linkedin/status", headers=headers_b).json()["client_secret_masked"] is None
    assert tools_env.client.get("/api/tools/linkedin/campaigns", headers=headers_b).json()["campaigns"] == []
    assert tools_env.client.get("/api/tools/linkedin/intents", headers=headers_b).json()["intents"] == []
    assert tools_env.client.get("/api/tools/ghl/status", headers=headers_b).json()["configured"] is False
    assert tools_env.client.get("/api/tools/ghl/status", headers=headers_b).json()["api_token_masked"] is None
    assert tools_env.client.get("/api/tools/rfps", headers=headers_b).json()["rfps"] == []
    upw_prof_b = tools_env.client.get("/api/tools/upwork/profile", headers=headers_b).json()
    assert upw_prof_b["headline"] != "Owner A Private Headline"
    assert upw_prof_b["api_secret_masked"] is None
    assert tools_env.client.get("/api/tools/upwork/gigs", headers=headers_b).json()["gigs"] == []

    # Direct ID access by User B must return 404 (or 403 for OAuth state ownership)
    assert tools_env.client.patch(
        f"/api/tools/linkedin/campaigns/{cmp_a['id']}",
        headers=headers_b,
        json={"name": "Hijacked", "owner_scope": "hijack"},
    ).status_code == 404
    assert tools_env.client.delete(
        f"/api/tools/linkedin/campaigns/{cmp_a['id']}",
        headers=headers_b,
    ).status_code == 404
    assert tools_env.client.get(
        f"/api/tools/linkedin/campaigns/{cmp_a['id']}/prospects",
        headers=headers_b,
    ).status_code == 404
    assert tools_env.client.post(
        f"/api/tools/linkedin/campaigns/{cmp_a['id']}/stage",
        headers=headers_b,
        json={},
    ).status_code == 404
    assert tools_env.client.post(
        f"/api/tools/linkedin/intents/{intent_a_id}/outcome",
        headers=headers_b,
        json={"outcome": "replied"},
    ).status_code == 404
    assert tools_env.client.get(
        f"/api/tools/linkedin/callback?code=authcode&state={state_a}&response_mode=json",
        headers=headers_b,
    ).status_code == 403
    assert tools_env.client.post(
        "/api/tools/ghl/sync/push-linkedin-prospect",
        headers=headers_b,
        json={"prospect_id": prospect_a_id},
    ).status_code == 404

    assert tools_env.client.get(f"/api/tools/rfps/{rfp_a['id']}", headers=headers_b).status_code == 404
    assert tools_env.client.patch(
        f"/api/tools/rfps/{rfp_a['id']}", headers=headers_b, json={"title": "Hijacked"}
    ).status_code == 404
    assert tools_env.client.delete(f"/api/tools/rfps/{rfp_a['id']}", headers=headers_b).status_code == 404
    assert tools_env.client.post(f"/api/tools/rfps/{rfp_a['id']}/analyze", headers=headers_b, json={}).status_code == 404
    assert tools_env.client.post(
        f"/api/tools/rfps/{rfp_a['id']}/draft-section",
        headers=headers_b,
        json={"section_key": "executive_summary"},
    ).status_code == 404
    assert tools_env.client.get(
        f"/api/tools/rfps/{rfp_a['id']}/export?format=html", headers=headers_b
    ).status_code == 404
    assert tools_env.client.post(
        f"/api/tools/rfps/{rfp_a['id']}/push-ghl", headers=headers_b, json={}
    ).status_code == 404

    assert tools_env.client.patch(
        f"/api/tools/upwork/gigs/{gig_a['id']}", headers=headers_b, json={"notes": "Hijack"}
    ).status_code == 404
    assert tools_env.client.delete(f"/api/tools/upwork/gigs/{gig_a['id']}", headers=headers_b).status_code == 404
    assert tools_env.client.post(
        f"/api/tools/upwork/gigs/{gig_a['id']}/proposal", headers=headers_b, json={}
    ).status_code == 404
    assert tools_env.client.post(
        f"/api/tools/upwork/gigs/{gig_a['id']}/promote-rfp", headers=headers_b
    ).status_code == 404
    assert tools_env.client.post(
        f"/api/tools/upwork/gigs/{gig_a['id']}/push-ghl", headers=headers_b, json={}
    ).status_code == 404

    # Same actor (tok-admin-a) switching to a DIFFERENT organization must ALSO be isolated
    headers_a_other_org = tools_env.headers("tok-admin-a", org="org-gamma")
    assert tools_env.client.get("/api/tools/linkedin/campaigns", headers=headers_a_other_org).json()["campaigns"] == []
    assert tools_env.client.get("/api/tools/rfps", headers=headers_a_other_org).json()["rfps"] == []
    assert tools_env.client.get("/api/tools/upwork/gigs", headers=headers_a_other_org).json()["gigs"] == []
    assert tools_env.client.get(f"/api/tools/rfps/{rfp_a['id']}", headers=headers_a_other_org).status_code == 404


# ---------------------------------------------------------------------------
# U3: Encrypted Secret Vault at Rest & Zero Plaintext Secret Leakage
# ---------------------------------------------------------------------------


def test_u3_secrets_encrypted_in_sqlite_and_never_leaked_in_responses_or_errors(tools_env):
    headers = tools_env.headers("tok-admin-a")

    li_secret = "_".join(["li", "client", "test", "3210"])
    ghl_token = "_".join(["ghl", "token", "test", "9999"])
    upw_secret = "_".join(["upw", "secret", "test", "7777"])
    upw_token = "_".join(["upw", "token", "test", "8888"])

    sentinels = [
        li_secret,
        "LI_OAUTH_ACCESS_SECRET_11223344",
        "LI_OAUTH_REFRESH_SECRET_55667788",
        ghl_token,
        upw_secret,
        upw_token,
    ]

    # Store LinkedIn config + complete mocked OAuth callback (stores access_token + refresh_token)
    li_cfg_resp = tools_env.client.put(
        "/api/tools/linkedin/config",
        headers=headers,
        json={"client_id": "li_client_id_123", "client_secret": li_secret},
    )
    assert li_cfg_resp.status_code == 200
    assert li_cfg_resp.json()["client_secret_masked"] == "••••3210"

    oauth_start = tools_env.client.post("/api/tools/linkedin/oauth/start", headers=headers)
    assert oauth_start.status_code == 200
    state = oauth_start.json()["state"]

    cb_resp = tools_env.client.get(
        f"/api/tools/linkedin/callback?code=valid_code&state={state}&response_mode=json",
        headers=headers,
    )
    assert cb_resp.status_code == 200
    assert cb_resp.json()["connected"] is True
    assert cb_resp.json()["access_token_masked"] == "••••3344"

    # Reusing a consumed OAuth state must fail
    replay_cb = tools_env.client.get(
        f"/api/tools/linkedin/callback?code=valid_code&state={state}&response_mode=json",
        headers=headers,
    )
    assert replay_cb.status_code == 400

    # Store GHL PIT token
    ghl_cfg_resp = tools_env.client.put(
        "/api/tools/ghl/config",
        headers=headers,
        json={"location_id": "loc_alpha_123", "api_token": ghl_token},
    )
    assert ghl_cfg_resp.status_code == 200
    assert ghl_cfg_resp.json()["api_token_masked"] == "••••9999"

    # Store Upwork API secret + access token
    upw_cfg_resp = tools_env.client.put(
        "/api/tools/upwork/profile",
        headers=headers,
        json={
            "upwork_client_id": "upw_cid_1",
            "api_secret": upw_secret,
            "access_token": upw_token,
        },
    )
    assert upw_cfg_resp.status_code == 200
    assert upw_cfg_resp.json()["api_secret_masked"] == "••••7777"
    assert upw_cfg_resp.json()["access_token_masked"] == "••••8888"

    # Trigger an upstream GHL 401 error whose body echoes the plaintext token -> must be redacted!
    tools_env.outbound.fail_ghl_with_secret_echo = ghl_token
    err_resp = tools_env.client.post("/api/tools/ghl/test", headers=headers)
    assert err_resp.status_code == 502
    assert ghl_token not in err_resp.text
    assert "[REDACTED]" in err_resp.text
    tools_env.outbound.fail_ghl_with_secret_echo = None

    # Check ALL status / overview endpoints for zero plaintext leakage
    responses_to_check = [
        li_cfg_resp.text,
        cb_resp.text,
        ghl_cfg_resp.text,
        upw_cfg_resp.text,
        err_resp.text,
        tools_env.client.get("/api/tools/overview", headers=headers).text,
        tools_env.client.get("/api/tools/linkedin/status", headers=headers).text,
        tools_env.client.post("/api/tools/linkedin/verify", headers=headers).text,
        tools_env.client.get("/api/tools/ghl/status", headers=headers).text,
        tools_env.client.post("/api/tools/ghl/test", headers=headers).text,
        tools_env.client.get("/api/tools/upwork/profile", headers=headers).text,
    ]
    for body in responses_to_check:
        for secret in sentinels:
            assert secret not in body, f"Plaintext secret leaked in API response: {secret}"

    # Verify raw SQLite database files (main + WAL + SHM) contain ZERO plaintext secrets
    # and tools_secrets stores valid Fernet ciphertext tokens (prefix gAAAAA).
    conn = sqlite3.connect(str(tools_env.db_path))
    try:
        conn.execute("PRAGMA wal_checkpoint(FULL)")
        rows = conn.execute("SELECT namespace, key, ciphertext FROM tools_secrets").fetchall()
    finally:
        conn.close()

    assert len(rows) >= 5
    for namespace, key, ciphertext in rows:
        assert str(ciphertext).startswith("gAAAAA"), f"{namespace}.{key} is not Fernet ciphertext"
        for secret in sentinels:
            assert secret not in str(ciphertext)

    for suffix in ("", "-wal", "-shm"):
        candidate = Path(f"{tools_env.db_path}{suffix}")
        if candidate.exists():
            raw_bytes = candidate.read_bytes()
            for secret in sentinels:
                assert secret.encode("utf-8") not in raw_bytes, (
                    f"Plaintext secret found on disk in {candidate.name}!"
                )


# ---------------------------------------------------------------------------
# U4: GHL SSRF Allowlist & Strict Path/Identifier Injection Rejection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_id",
    [
        "../evil",
        "loc?a=1",
        "https://evil.com",
        "http://169.254.169.254/latest/meta-data",
        "loc/../../admin",
        "loc#fragment",
        "loc\\evil",
        "loc\r\nX-Injected: 1",
        "loc with spaces",
        "a" * 129,
    ],
)
def test_u4_ghl_rejects_malicious_location_contact_and_workflow_ids_before_http(tools_env, bad_id: str):
    headers = tools_env.headers("tok-admin-a")

    # Save valid credentials first so any bug would actually attempt an HTTP call
    assert (
        tools_env.client.put(
            "/api/tools/ghl/config",
            headers=headers,
            json={"location_id": "loc_alpha_123", "api_token": "pit_valid_token_1234"},
        ).status_code
        == 200
    )
    tools_env.outbound.calls.clear()

    # 1. Malicious location_id in config update
    r_cfg = tools_env.client.put(
        "/api/tools/ghl/config",
        headers=headers,
        json={"location_id": bad_id},
    )
    assert r_cfg.status_code in (400, 422), f"Accepted bad location_id={bad_id!r}: {r_cfg.status_code}"

    # 2. Malicious location_id in contact upsert
    r_upsert = tools_env.client.post(
        "/api/tools/ghl/contacts/upsert",
        headers=headers,
        json={"location_id": bad_id, "email": "safe@example.com"},
    )
    assert r_upsert.status_code in (400, 422), f"Accepted bad upsert location_id={bad_id!r}"

    # 3. Malicious contact_id in workflow trigger
    r_wf1 = tools_env.client.post(
        "/api/tools/ghl/workflows/trigger",
        headers=headers,
        json={"contact_id": bad_id, "workflow_id": "wf_valid_1"},
    )
    assert r_wf1.status_code in (400, 422), f"Accepted bad contact_id={bad_id!r}"

    # 4. Malicious workflow_id in workflow trigger
    r_wf2 = tools_env.client.post(
        "/api/tools/ghl/workflows/trigger",
        headers=headers,
        json={"contact_id": "ct_valid_1", "workflow_id": bad_id},
    )
    assert r_wf2.status_code in (400, 422), f"Accepted bad workflow_id={bad_id!r}"

    # 5. Malicious pipeline_id / contact_id in create opportunity
    r_opp = tools_env.client.post(
        "/api/tools/ghl/opportunities",
        headers=headers,
        json={
            "pipeline_id": bad_id,
            "stage_id": "stage_valid",
            "contact_id": "ct_valid_1",
            "name": "SSRF Test Deal",
        },
    )
    assert r_opp.status_code in (400, 422), f"Accepted bad pipeline_id={bad_id!r}"

    # ZERO outbound HTTP calls may have been made!
    assert tools_env.outbound.calls == [], f"Outbound HTTP calls leaked during injection test: {tools_env.outbound.calls}"


# ---------------------------------------------------------------------------
# U5: LinkedIn Safety, Revision Superseding, Suppression, Delivery Reconciliation
# ---------------------------------------------------------------------------


def test_u5_linkedin_300_char_hold_and_step_validation(tools_env):
    headers = tools_env.headers("tok-client-a")

    # Invalid delay_days and daily_cap must return 422
    for bad_payload in (
        {
            "name": "Bad Delay Negative",
            "steps": [{"step_order": 1, "action_type": "connection_request", "delay_days": -1, "template": "Hi"}],
        },
        {
            "name": "Bad Delay Too High",
            "steps": [{"step_order": 1, "action_type": "connection_request", "delay_days": 91, "template": "Hi"}],
        },
        {
            "name": "Bad Daily Cap Zero",
            "daily_cap": 0,
            "steps": [{"step_order": 1, "action_type": "connection_request", "delay_days": 0, "template": "Hi"}],
        },
        {
            "name": "Bad Daily Cap Over 50",
            "daily_cap": 51,
            "steps": [{"step_order": 1, "action_type": "connection_request", "delay_days": 0, "template": "Hi"}],
        },
    ):
        r = tools_env.client.post("/api/tools/linkedin/campaigns", headers=headers, json=bad_payload)
        assert r.status_code == 422, f"Expected 422 for {bad_payload['name']}, got {r.status_code}"

    # Create a campaign where a long company name pushes connection_request > 300 chars
    base_prefix = "Hi {first_name|there}, I noticed your work at {company}. "
    padding = "A" * 240
    cmp_res = tools_env.client.post(
        "/api/tools/linkedin/campaigns",
        headers=headers,
        json={
            "name": "300 Char Guard Campaign",
            "daily_cap": 20,
            "steps": [
                {
                    "step_order": 1,
                    "action_type": "connection_request",
                    "delay_days": 0,
                    "template": base_prefix + padding,
                }
            ],
        },
    )
    assert cmp_res.status_code == 200
    cmp_id = cmp_res.json()["id"]

    imp = tools_env.client.post(
        f"/api/tools/linkedin/campaigns/{cmp_id}/prospects/import",
        headers=headers,
        json={
            "prospects": [
                {
                    "first_name": "Sam",
                    "company": "Co",  # total = len("Hi Sam, I noticed your work at Co. ") + 240 = 275 <= 300
                    "email": "sam@short.example",
                    "linkedin_url": "https://www.linkedin.com/in/sam-short",
                },
                {
                    "first_name": "Alexandria",
                    "company": "Extraordinarily Long Enterprise Holdings International LLC",  # > 300 chars!
                    "email": "alex@long.example",
                    "linkedin_url": "https://www.linkedin.com/in/alex-long",
                },
            ]
        },
    )
    assert imp.status_code == 200
    assert imp.json()["imported"] == 2

    staged = tools_env.client.post(
        f"/api/tools/linkedin/campaigns/{cmp_id}/stage",
        headers=headers,
        json={},
    )
    assert staged.status_code == 200
    body = staged.json()
    assert body["staged"] == 1
    assert body["held"] == 1
    assert len(body["held_items"]) == 1
    assert body["held_items"][0]["reason"] == "over_char_limit"
    assert body["held_items"][0]["char_count"] > 300

    # Verify the overlong prospect was NEVER staged or silently truncated
    intents = tools_env.client.get(
        f"/api/tools/linkedin/intents?campaign_id={cmp_id}",
        headers=headers,
    ).json()["intents"]
    assert len(intents) == 1
    assert intents[0]["prospect_email"] == "sam@short.example"
    assert len(intents[0]["rendered_text"]) <= 300


def test_u5_revision_superseding_suppression_delivery_unknown_and_unsent_accepted(tools_env):
    headers = tools_env.headers("tok-admin-a")

    cmp_res = tools_env.client.post(
        "/api/tools/linkedin/campaigns",
        headers=headers,
        json={
            "name": "Safety State Machine",
            "daily_cap": 20,
            "steps": [
                {
                    "step_order": 1,
                    "action_type": "connection_request",
                    "delay_days": 0,
                    "template": "{{Hi|Hello}} {first_name|there}, connecting re {company}.",
                },
                {
                    "step_order": 2,
                    "action_type": "follow_up_dm",
                    "delay_days": 2,
                    "template": "Following up with {first_name|there} at {company}.",
                },
            ],
        },
    )
    assert cmp_res.status_code == 200
    cmp = cmp_res.json()
    cmp_id = cmp["id"]
    assert cmp["revision"] == 1

    imp = tools_env.client.post(
        f"/api/tools/linkedin/campaigns/{cmp_id}/prospects/import",
        headers=headers,
        json={
            "prospects": [
                {"first_name": "Riley", "company": "Acme", "email": "riley@acme.example"},
                {"first_name": "Taylor", "company": "Beta", "email": "taylor@beta.example"},
                {"first_name": "Quinn", "company": "Gamma", "email": "quinn@gamma.example"},
            ]
        },
    )
    assert imp.status_code == 200
    assert imp.json()["imported"] == 3

    # Stage step 1 for all 3 prospects
    stage1 = tools_env.client.post(f"/api/tools/linkedin/campaigns/{cmp_id}/stage", headers=headers, json={}).json()
    assert stage1["staged"] == 3

    # Staging again immediately must NOT create duplicate active intents
    stage_dup = tools_env.client.post(f"/api/tools/linkedin/campaigns/{cmp_id}/stage", headers=headers, json={}).json()
    assert stage_dup["staged"] == 0

    # Editing steps MUST bump revision and supersede all active staged drafts
    patched = tools_env.client.patch(
        f"/api/tools/linkedin/campaigns/{cmp_id}",
        headers=headers,
        json={
            "steps": [
                {
                    "step_order": 1,
                    "action_type": "connection_request",
                    "delay_days": 0,
                    "template": "Updated note for {first_name|there} at {company}.",
                },
                {
                    "step_order": 2,
                    "action_type": "follow_up_dm",
                    "delay_days": 3,
                    "template": "Updated follow up for {first_name|there}.",
                },
            ]
        },
    )
    assert patched.status_code == 200
    assert patched.json()["revision"] == 2
    assert patched.json()["superseded_intents"] == 3

    superseded_list = tools_env.client.get(
        f"/api/tools/linkedin/intents?campaign_id={cmp_id}&status=superseded",
        headers=headers,
    ).json()["intents"]
    assert len(superseded_list) == 3

    # Re-stage at revision 2
    stage2 = tools_env.client.post(f"/api/tools/linkedin/campaigns/{cmp_id}/stage", headers=headers, json={}).json()
    assert stage2["staged"] == 3
    by_email = {i["prospect_email"]: i for i in stage2["intents"]}
    assert all(i["campaign_revision"] == 2 for i in stage2["intents"])

    riley_intent = by_email["riley@acme.example"]
    taylor_intent = by_email["taylor@beta.example"]
    quinn_intent = by_email["quinn@gamma.example"]

    # 1. Accepted on an UNSENT connection_request MUST be rejected
    bad_accept = tools_env.client.post(
        f"/api/tools/linkedin/intents/{riley_intent['id']}/outcome",
        headers=headers,
        json={"outcome": "accepted"},
    )
    assert bad_accept.status_code == 409
    assert bad_accept.json()["detail"]["code"] == "accepted_requires_sent"

    # 2. Riley: sent -> replied -> late accepted & late sent MUST NEVER clear suppression
    assert (
        tools_env.client.post(
            f"/api/tools/linkedin/intents/{riley_intent['id']}/outcome",
            headers=headers,
            json={"outcome": "sent"},
        ).status_code
        == 200
    )
    replied = tools_env.client.post(
        f"/api/tools/linkedin/intents/{riley_intent['id']}/outcome",
        headers=headers,
        json={"outcome": "replied", "evidence": "Asked for pricing"},
    )
    assert replied.status_code == 200
    assert replied.json()["prospect_suppressed"] is True

    late_accept = tools_env.client.post(
        f"/api/tools/linkedin/intents/{riley_intent['id']}/outcome",
        headers=headers,
        json={"outcome": "accepted"},
    )
    assert late_accept.status_code == 200
    assert late_accept.json()["prospect_suppressed"] is True
    assert late_accept.json()["status"] == "replied"

    late_sent = tools_env.client.post(
        f"/api/tools/linkedin/intents/{riley_intent['id']}/outcome",
        headers=headers,
        json={"outcome": "sent"},
    )
    assert late_sent.status_code == 200
    assert late_sent.json()["prospect_suppressed"] is True
    assert late_sent.json()["status"] == "replied"

    # 3. Taylor: sent -> opted_out -> late sent & late accepted MUST NEVER clear suppression
    assert (
        tools_env.client.post(
            f"/api/tools/linkedin/intents/{taylor_intent['id']}/outcome",
            headers=headers,
            json={"outcome": "sent"},
        ).status_code
        == 200
    )
    opted = tools_env.client.post(
        f"/api/tools/linkedin/intents/{taylor_intent['id']}/outcome",
        headers=headers,
        json={"outcome": "opted_out", "evidence": "Unsubscribe"},
    )
    assert opted.status_code == 200
    assert opted.json()["prospect_suppressed"] is True

    late_taylor_sent = tools_env.client.post(
        f"/api/tools/linkedin/intents/{taylor_intent['id']}/outcome",
        headers=headers,
        json={"outcome": "sent"},
    )
    assert late_taylor_sent.status_code == 200
    assert late_taylor_sent.json()["prospect_suppressed"] is True
    assert late_taylor_sent.json()["status"] == "opted_out"

    late_taylor_acc = tools_env.client.post(
        f"/api/tools/linkedin/intents/{taylor_intent['id']}/outcome",
        headers=headers,
        json={"outcome": "accepted"},
    )
    assert late_taylor_acc.status_code == 200
    assert late_taylor_acc.json()["prospect_suppressed"] is True
    assert late_taylor_acc.json()["status"] == "opted_out"

    # 4. Quinn: delivery_unknown MUST block retry until reconciled to sent or not_sent
    unk = tools_env.client.post(
        f"/api/tools/linkedin/intents/{quinn_intent['id']}/outcome",
        headers=headers,
        json={"outcome": "delivery_unknown", "evidence": "Network timeout"},
    )
    assert unk.status_code == 200
    assert unk.json()["status"] == "delivery_unknown"

    # Trying to jump to approved/accepted while in delivery_unknown must fail
    bad_transition = tools_env.client.post(
        f"/api/tools/linkedin/intents/{quinn_intent['id']}/outcome",
        headers=headers,
        json={"outcome": "approved"},
    )
    assert bad_transition.status_code == 409

    # Staging now: Riley & Taylor MUST be permanently suppressed; Quinn MUST be held on delivery_unknown!
    stage_blocked = tools_env.client.post(
        f"/api/tools/linkedin/campaigns/{cmp_id}/stage",
        headers=headers,
        json={},
    ).json()
    assert stage_blocked["staged"] == 0
    assert stage_blocked["suppressed"] == 2
    assert stage_blocked["held"] == 1
    assert stage_blocked["held_items"][0]["reason"] == "delivery_unknown_pending"

    # Reconcile Quinn to not_sent -> retry of step 1 is now unblocked!
    reconciled_not_sent = tools_env.client.post(
        f"/api/tools/linkedin/intents/{quinn_intent['id']}/outcome",
        headers=headers,
        json={"outcome": "not_sent", "evidence": "Confirmed never dispatched"},
    )
    assert reconciled_not_sent.status_code == 200

    stage_retry = tools_env.client.post(
        f"/api/tools/linkedin/campaigns/{cmp_id}/stage",
        headers=headers,
        json={},
    ).json()
    assert stage_retry["staged"] == 1
    assert stage_retry["intents"][0]["prospect_email"] == "quinn@gamma.example"
    assert stage_retry["intents"][0]["step_order"] == 1
    # Riley and Taylor remain suppressed forever
    assert stage_retry["suppressed"] == 2


# ---------------------------------------------------------------------------
# U6: Upwork Unbreakable $50/hr Floor & Brand Hygiene
# ---------------------------------------------------------------------------


def test_u6_upwork_hard_50_floor_and_brand_hygiene(tools_env):
    headers = tools_env.headers("tok-client-a")

    # Configure GHL so push-ghl can also be verified
    assert (
        tools_env.client.put(
            "/api/tools/ghl/config",
            headers=headers,
            json={
                "location_id": "loc_alpha_123",
                "api_token": "pit_upwork_test_token_1234",
                "default_pipeline_id": "pipe_rev_1",
                "default_stage_id": "stage_new",
            },
        ).status_code
        == 200
    )

    # 1. Profile floor cannot be lowered below $50/hr
    for bad_rate in (49, 49.99, 0, -25):
        r = tools_env.client.put(
            "/api/tools/upwork/profile",
            headers=headers,
            json={"min_hourly_rate_usd": bad_rate},
        )
        assert r.status_code == 422, f"Expected 422 for min_hourly_rate_usd={bad_rate}, got {r.status_code}"

    r_bad_target = tools_env.client.put(
        "/api/tools/upwork/profile",
        headers=headers,
        json={"target_hourly_rate_usd": 45},
    )
    assert r_bad_target.status_code == 422

    # 2. Import sub-floor ($35/hr, $49/hr) AND qualifying ($50/hr, $125/hr) gigs
    imp = tools_env.client.post(
        "/api/tools/upwork/gigs/import",
        headers=headers,
        json={
            "gigs": [
                {
                    "title": "Cheap $35/hr Bot Script",
                    "budget_type": "hourly",
                    "hourly_min_usd": 20,
                    "hourly_max_usd": 35,
                    "duration": "3 to 6 months",
                    "payment_verified": True,
                    "skills": ["Python", "AI Agent"],
                },
                {
                    "title": "Borderline $49/hr GHL Task",
                    "budget_type": "hourly",
                    "hourly_min_usd": 40,
                    "hourly_max_usd": 49,
                    "duration": "3 to 6 months",
                    "payment_verified": True,
                    "skills": ["GoHighLevel"],
                },
                {
                    "title": "Exact Floor $50/hr RevOps Retainer",
                    "budget_type": "hourly",
                    "hourly_min_usd": 50,
                    "hourly_max_usd": 50,
                    "duration": "More than 6 months",
                    "hours_per_week": 20,
                    "client_spend_usd": 25000,
                    "payment_verified": True,
                    "skills": ["GoHighLevel", "RevOps", "API Integration"],
                },
                {
                    "title": "Enterprise $125/hr AI Agent Division Build",
                    "budget_type": "hourly",
                    "hourly_min_usd": 100,
                    "hourly_max_usd": 125,
                    "duration": "More than 6 months",
                    "hours_per_week": 25,
                    "client_spend_usd": 120000,
                    "payment_verified": True,
                    "client_name": "Dana Sterling",
                    "client_company": "Sterling Health",
                    "client_email": "dana@sterling.example",
                    "skills": ["AI Agent", "Python", "FastAPI", "GoHighLevel"],
                },
            ]
        },
    )
    assert imp.status_code == 200
    body = imp.json()
    assert body["imported"] == 4
    assert body["qualified"] == 2
    assert body["below_floor_filtered"] == 2

    by_title = {g["title"]: g for g in body["gigs"]}

    # Below-floor gigs: skipped, mrr_score=0, proposal & promotion & push rejected with 422
    for low_title in ("Cheap $35/hr Bot Script", "Borderline $49/hr GHL Task"):
        gig = by_title[low_title]
        assert gig["below_rate_floor"] is True
        assert gig["stage"] == "skipped"
        assert gig["recommendation"] == "skip_below_floor"
        assert gig["mrr_score"] == 0

        assert tools_env.client.post(
            f"/api/tools/upwork/gigs/{gig['id']}/proposal", headers=headers, json={}
        ).status_code == 422
        assert tools_env.client.patch(
            f"/api/tools/upwork/gigs/{gig['id']}", headers=headers, json={"stage": "shortlisted"}
        ).status_code == 422
        # Saving notes/connects on a skipped below-floor gig (without proposal fields) succeeds
        notes_ok = tools_env.client.patch(
            f"/api/tools/upwork/gigs/{gig['id']}",
            headers=headers,
            json={"stage": "skipped", "connects_spent": 0, "notes": "Reviewed and skipped below floor"},
        )
        assert notes_ok.status_code == 200
        assert notes_ok.json()["stage"] == "skipped"
        assert notes_ok.json()["below_rate_floor"] is True

        assert tools_env.client.post(
            f"/api/tools/upwork/gigs/{gig['id']}/promote-rfp", headers=headers
        ).status_code == 422
        assert tools_env.client.post(
            f"/api/tools/upwork/gigs/{gig['id']}/push-ghl", headers=headers, json={}
        ).status_code == 422

    # Qualifying gigs ($50/hr and $125/hr)
    for ok_title in ("Exact Floor $50/hr RevOps Retainer", "Enterprise $125/hr AI Agent Division Build"):
        gig = by_title[ok_title]
        assert gig["below_rate_floor"] is False
        assert gig["mrr_score"] > 0
        assert gig["recommended_bid_hourly_usd"] >= 50.0

        # Trying to lower proposed_rate_usd below 50 on a qualifying gig MUST return 422
        assert tools_env.client.patch(
            f"/api/tools/upwork/gigs/{gig['id']}",
            headers=headers,
            json={"proposed_rate_usd": 49},
        ).status_code == 422

        prop_res = tools_env.client.post(
            f"/api/tools/upwork/gigs/{gig['id']}/proposal",
            headers=headers,
            json={"retainer_hook": True, "tone": "direct"},
        )
        assert prop_res.status_code == 200
        proposal = prop_res.json()["proposal"]
        assert proposal["bid_hourly_usd"] >= 50.0
        assert FORBIDDEN_BRAND not in json.dumps(proposal).lower()
        assert EM_DASH not in json.dumps(proposal)

    # Promote $125/hr gig to RFP and push to GHL
    top_gig = by_title["Enterprise $125/hr AI Agent Division Build"]
    promo = tools_env.client.post(f"/api/tools/upwork/gigs/{top_gig['id']}/promote-rfp", headers=headers)
    assert promo.status_code == 200
    assert promo.json()["rfp"]["id"].startswith("rfp_")

    pushed = tools_env.client.post(
        f"/api/tools/upwork/gigs/{top_gig['id']}/push-ghl",
        headers=headers,
        json={"pipeline_id": "pipe_rev_1", "stage_id": "stage_new"},
    )
    assert pushed.status_code == 200
    assert pushed.json()["ok"] is True
    assert pushed.json()["opportunity_id"].startswith("opp_")

    # 3. Verify official AMA brand logo files exist under frontend/public/tools/brand/
    for filename in REQUIRED_AMA_BRAND_FILES:
        asset_path = BRAND_PUBLIC_DIR / filename
        assert asset_path.is_file() and asset_path.stat().st_size > 0, f"Missing AMA brand file: {asset_path}"

    profile = tools_env.client.get("/api/tools/upwork/profile", headers=headers).json()
    profile_blob = json.dumps(profile)
    assert FORBIDDEN_BRAND not in profile_blob.lower()
    assert EM_DASH not in profile_blob
    for asset_url in profile["brand_assets"].values():
        assert asset_url.startswith("/tools/brand/")
        disk_path = REPO_ROOT / "frontend" / "public" / asset_url.lstrip("/")
        assert disk_path.is_file(), f"Profile references missing asset on disk: {disk_path}"


# ---------------------------------------------------------------------------
# Cross-Tool Flows: GHL <-> LinkedIn AND Upwork -> RFP -> XSS-Safe HTML -> GHL
# ---------------------------------------------------------------------------


def test_cross_tool_flow_ghl_pull_linkedin_stage_reply_and_push_back(tools_env):
    headers = tools_env.headers("tok-staff-a")

    # 1. Configure & verify GHL
    assert (
        tools_env.client.put(
            "/api/tools/ghl/config",
            headers=headers,
            json={
                "location_id": "loc_alpha_123",
                "api_token": "pit_cross_tool_1234",
                "default_pipeline_id": "pipe_rev_1",
                "default_stage_id": "stage_new",
            },
        ).status_code
        == 200
    )
    assert tools_env.client.post("/api/tools/ghl/test", headers=headers).json()["ok"] is True

    # 2. Create LinkedIn campaign
    cmp = tools_env.client.post(
        "/api/tools/linkedin/campaigns",
        headers=headers,
        json={
            "name": "GHL VIP Outbound",
            "steps": [
                {
                    "step_order": 1,
                    "action_type": "connection_request",
                    "delay_days": 0,
                    "template": "Hi {first_name|there} at {company}, quick note from Momentum AI.",
                },
                {
                    "step_order": 2,
                    "action_type": "follow_up_dm",
                    "delay_days": 2,
                    "template": "Checking back in {first_name|there}.",
                },
            ],
        },
    ).json()

    # 3. Pull contacts from GHL (filtered by tag "vip") into LinkedIn campaign
    pull_res = tools_env.client.post(
        "/api/tools/ghl/sync/pull-to-linkedin",
        headers=headers,
        json={"campaign_id": cmp["id"], "tag": "vip", "limit": 10},
    )
    assert pull_res.status_code == 200
    pull_body = pull_res.json()
    assert pull_body["pulled_contacts"] == 1
    assert pull_body["imported"] == 1

    # 4. Stage LinkedIn campaign
    stage_res = tools_env.client.post(
        f"/api/tools/linkedin/campaigns/{cmp['id']}/stage",
        headers=headers,
        json={},
    )
    assert stage_res.status_code == 200
    assert stage_res.json()["staged"] == 1
    intent = stage_res.json()["intents"][0]
    assert intent["prospect_email"] == "jordan@northstarops.example"
    prospect_id = intent["prospect_id"]

    # 5. Record sent -> replied outcome
    assert (
        tools_env.client.post(
            f"/api/tools/linkedin/intents/{intent['id']}/outcome",
            headers=headers,
            json={"outcome": "sent"},
        ).status_code
        == 200
    )
    rep = tools_env.client.post(
        f"/api/tools/linkedin/intents/{intent['id']}/outcome",
        headers=headers,
        json={"outcome": "replied", "evidence": "Let's book a demo Thursday"},
    )
    assert rep.status_code == 200
    assert rep.json()["prospect_suppressed"] is True

    # 6. Push replied LinkedIn prospect back to GHL with opportunity + workflow
    tools_env.outbound.calls.clear()
    push_res = tools_env.client.post(
        "/api/tools/ghl/sync/push-linkedin-prospect",
        headers=headers,
        json={
            "prospect_id": prospect_id,
            "tags": ["hot-reply"],
            "pipeline_id": "pipe_rev_1",
            "stage_id": "stage_prop",
            "monetary_value": 5000,
            "workflow_id": "wf_nurture_1",
        },
    )
    assert push_res.status_code == 200
    push_body = push_res.json()
    assert push_body["ok"] is True
    assert push_body["contact_id"].startswith("ghl_ct_")
    assert push_body["opportunity_id"].startswith("opp_")
    assert push_body["workflow"]["triggered"] is True

    # Verify exact GHL API v2 call sequence
    paths = [(c["method"], c["path"]) for c in tools_env.outbound.calls]
    assert ("POST", "/contacts/upsert") in paths
    assert ("POST", "/opportunities/") in paths
    assert any(m == "POST" and p.endswith("/workflow/wf_nurture_1") for m, p in paths)
    upsert_body = json.loads(
        next(c["body"] for c in tools_env.outbound.calls if c["path"] == "/contacts/upsert")
    )
    assert "li-replied" in upsert_body["tags"]
    assert "hot-reply" in upsert_body["tags"]


def test_cross_tool_flow_upwork_promote_rfp_xss_safe_html_export_and_push_ghl(tools_env):
    headers = tools_env.headers("tok-client-a")

    # Configure GHL for final push
    assert (
        tools_env.client.put(
            "/api/tools/ghl/config",
            headers=headers,
            json={
                "location_id": "loc_alpha_123",
                "api_token": "pit_rfp_cross_tool_1234",
                "default_pipeline_id": "pipe_rev_1",
                "default_stage_id": "stage_prop",
            },
        ).status_code
        == 200
    )

    xss_payload = '<script>alert("xss")</script><img src=x onerror=alert(1)>'

    # 1. Import qualifying Upwork gig carrying XSS payload in title, client, and brief
    imp = tools_env.client.post(
        "/api/tools/upwork/gigs/import",
        headers=headers,
        json={
            "gigs": [
                {
                    "title": f"AI Automation Hub {xss_payload}",
                    "description": f"Need monthly AI retainer and CRM automation. {xss_payload}",
                    "budget_type": "hourly",
                    "hourly_min_usd": 110,
                    "hourly_max_usd": 150,
                    "duration": "More than 6 months",
                    "client_spend_usd": 80000,
                    "payment_verified": True,
                    "client_name": f"Pat {xss_payload}",
                    "client_company": f"Apex {xss_payload}",
                    "client_email": "pat@apex.example",
                    "skills": ["AI Agent", "GoHighLevel", "FastAPI"],
                }
            ]
        },
    )
    assert imp.status_code == 200
    gig = imp.json()["gigs"][0]
    assert gig["below_rate_floor"] is False

    # 2. Promote gig to RFP
    promo = tools_env.client.post(
        f"/api/tools/upwork/gigs/{gig['id']}/promote-rfp",
        headers=headers,
    )
    assert promo.status_code == 200
    rfp_id = promo.json()["rfp"]["id"]

    # 3. Analyze & draft every section in Momentum voice
    analyzed = tools_env.client.post(f"/api/tools/rfps/{rfp_id}/analyze", headers=headers, json={})
    assert analyzed.status_code == 200
    assert analyzed.json()["go_no_go_score"] > 0

    for section_key in (
        "executive_summary",
        "understanding_and_scope",
        "technical_architecture",
        "delivery_timeline",
        "proof_and_case_studies",
        "terms_and_risk_mitigation",
    ):
        drafted = tools_env.client.post(
            f"/api/tools/rfps/{rfp_id}/draft-section",
            headers=headers,
            json={"section_key": section_key, "instructions": f"Highlight SLA {xss_payload}"},
        )
        assert drafted.status_code == 200
        content = drafted.json()["content"]
        assert FORBIDDEN_BRAND not in content.lower()
        assert EM_DASH not in content

    # 4. Export as HTML -> verify XSS payload is strictly escaped, AMA logo embedded, clean prose
    html_res = tools_env.client.get(f"/api/tools/rfps/{rfp_id}/export?format=html", headers=headers)
    assert html_res.status_code == 200
    assert "text/html" in (html_res.headers.get("content-type") or "")
    assert html_res.headers.get("cache-control") == "private, no-store"
    html_text = html_res.text

    assert "<script>" not in html_text
    assert "<img src=x onerror=" not in html_text
    assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in html_text
    assert "/tools/brand/momentum-ai-logo-horizontal.svg" in html_text
    assert "@media print" in html_text
    assert FORBIDDEN_BRAND not in html_text.lower()
    assert EM_DASH not in html_text

    # Also check Markdown and JSON exports
    md_res = tools_env.client.get(f"/api/tools/rfps/{rfp_id}/export?format=markdown", headers=headers)
    assert md_res.status_code == 200
    assert FORBIDDEN_BRAND not in md_res.text.lower()
    assert EM_DASH not in md_res.text

    json_res = tools_env.client.get(f"/api/tools/rfps/{rfp_id}/export?format=json", headers=headers)
    assert json_res.status_code == 200
    assert json.loads(json_res.text)["id"] == rfp_id

    # 5. Push RFP deal to GHL
    tools_env.outbound.calls.clear()
    push_res = tools_env.client.post(
        f"/api/tools/rfps/{rfp_id}/push-ghl",
        headers=headers,
        json={"pipeline_id": "pipe_rev_1", "stage_id": "stage_prop"},
    )
    assert push_res.status_code == 200
    push_body = push_res.json()
    assert push_body["ok"] is True
    assert push_body["contact_id"].startswith("ghl_ct_")
    assert push_body["opportunity_id"].startswith("opp_")

    opp_call = next(c for c in tools_env.outbound.calls if c["path"] == "/opportunities/")
    opp_payload = json.loads(opp_call["body"])
    assert opp_payload["monetaryValue"] > 0
    assert opp_payload["pipelineId"] == "pipe_rev_1"


def test_linkedin_oauth_and_ugc_publish_respect_ssrf_allowlist(tools_env):
    headers = tools_env.headers("tok-admin-a")
    assert (
        tools_env.client.put(
            "/api/tools/linkedin/config",
            headers=headers,
            json={"client_id": "li_cid_pub", "client_secret": "_".join(["li", "pub", "val"]), "seats_replaced": 3},
        ).status_code
        == 200
    )

    start = tools_env.client.post("/api/tools/linkedin/oauth/start", headers=headers)
    assert start.status_code == 200
    auth_url = start.json()["authorization_url"]
    parsed_auth = urlsplit(auth_url)
    assert parsed_auth.scheme == "https"
    assert parsed_auth.hostname == "www.linkedin.com"
    assert parsed_auth.path == "/oauth/v2/authorization"
    qs = parse_qs(parsed_auth.query)
    assert "code_challenge" not in qs
    assert "code_challenge_method" not in qs
    assert len(qs["state"][0]) >= 32

    cb = tools_env.client.get(
        f"/api/tools/linkedin/callback?code=ok&state={start.json()['state']}&response_mode=json",
        headers=headers,
    )
    assert cb.status_code == 200
    assert cb.json()["profile"]["granted_scope"] == "email openid profile w_member_social"

    # Dry-run post makes ZERO outbound calls
    tools_env.outbound.calls.clear()
    dry = tools_env.client.post(
        "/api/tools/linkedin/posts",
        headers=headers,
        json={"commentary": "Dry run test post from Momentum AI.", "visibility": "PUBLIC", "dry_run": True},
    )
    assert dry.status_code == 200
    assert dry.json()["dry_run"] is True
    assert tools_env.outbound.calls == []

    # Live post hits ONLY https://api.linkedin.com/rest/posts
    pub = tools_env.client.post(
        "/api/tools/linkedin/posts",
        headers=headers,
        json={"commentary": "Live verified post from Momentum AI.", "visibility": "PUBLIC", "dry_run": False},
    )
    assert pub.status_code == 200
    assert pub.json()["post_urn"] == "urn:li:share:9988776655"
    assert len(tools_env.outbound.calls) == 1
    assert tools_env.outbound.calls[0]["url"] == "https://api.linkedin.com/rest/posts"


def test_ghl_sync_routes_handle_null_and_invalid_numeric_fields_without_500(tools_env):
    headers = tools_env.headers("tok-admin-a")
    assert (
        tools_env.client.put(
            "/api/tools/ghl/config",
            headers=headers,
            json={"location_id": "loc_alpha_123", "api_token": "pit_num_check_1234"},
        ).status_code
        == 200
    )
    cmp = tools_env.client.post(
        "/api/tools/linkedin/campaigns",
        headers=headers,
        json={
            "name": "Numeric Guard Campaign",
            "steps": [{"step_order": 1, "action_type": "connection_request", "delay_days": 0, "template": "Hi"}],
        },
    ).json()

    # limit=None must not crash with HTTP 500
    r_null_limit = tools_env.client.post(
        "/api/tools/ghl/sync/pull-to-linkedin",
        headers=headers,
        json={"campaign_id": cmp["id"], "limit": None},
    )
    assert r_null_limit.status_code in (200, 400, 422)

    # Non-numeric monetary_value must return 400/422, never HTTP 500
    r_bad_val = tools_env.client.post(
        "/api/tools/ghl/sync/push-linkedin-prospect",
        headers=headers,
        json={"prospect_id": "prs_nonexistent", "monetary_value": "not-a-number"},
    )
    assert r_bad_val.status_code in (400, 404, 422)
