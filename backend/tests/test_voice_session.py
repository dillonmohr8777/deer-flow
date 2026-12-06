"""POST /api/voice/session: off by default, own client only, short-lived LiveKit token."""

import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import jwt
import pytest
import yaml
from fastapi import FastAPI
from org_isolation_fixtures import ORG_S, USER_A, USER_B, USER_C, auth_headers, org_world  # noqa: F401
from test_client_portal import _seed

from app.gateway.auth_middleware import AuthMiddleware
from app.gateway.deps import get_config
from app.gateway.routers import voice
from deerflow.persistence.audit_events import AuditEventRepository

URL = "/api/voice/session"
SECRET = "synthetic-test-secret-not-a-real-key-0123456789"
KEY = "synthetic-test-key"
pytestmark = pytest.mark.asyncio
ENABLED = {"enabled": True, "livekit_url": "ws://livekit.test:7880", "agent_name": "momo-voice", "token_ttl_seconds": 300}


def _app(sf, voice_config):
    app = FastAPI()
    app.add_middleware(AuthMiddleware)
    app.state.audit_repo = AuditEventRepository(sf)
    app.include_router(voice.router)
    app.dependency_overrides[get_config] = lambda: SimpleNamespace(voice=voice_config)
    return app


def _http(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.fixture
def livekit_env(monkeypatch):
    monkeypatch.setenv("LIVEKIT_API_KEY", KEY)
    monkeypatch.setenv("LIVEKIT_API_SECRET", SECRET)


@pytest.mark.parametrize("voice_config", [None, {}, {"enabled": False, "livekit_url": "ws://livekit.test:7880"}, {"enabled": True, "token_ttl_seconds": 5}])
async def test_disabled_or_invalid_config_is_404(org_world, livekit_env, voice_config):  # noqa: F811
    await _seed(org_world)
    async with _http(_app(org_world, voice_config)) as client:
        response = await client.post(URL, headers=auth_headers(USER_A, ORG_S), json={"client_id": "client-a"})
    assert response.status_code == 404


async def test_client_contact_gets_token_for_own_client_only(org_world, livekit_env):  # noqa: F811
    await _seed(org_world)
    async with _http(_app(org_world, ENABLED)) as client:
        own = await client.post(URL, headers=auth_headers(USER_B, ORG_S), json={"client_id": "client-a"})
        other = await client.post(URL, headers=auth_headers(USER_B, ORG_S), json={"client_id": "client-b"})
        unknown = await client.post(URL, headers=auth_headers(USER_B, ORG_S), json={"client_id": "client-missing"})
    assert own.status_code == 200, own.text
    assert own.headers["cache-control"] == "no-store"
    assert other.status_code == 404 and unknown.status_code == 404
    body = own.json()
    assert body["audience"] == "client" and body["url"] == ENABLED["livekit_url"]
    assert body["consent"] == voice.CONSENT_LINE and "AI" in body["consent"] and "transcribed" in body["consent"]
    claims = jwt.decode(body["token"], SECRET, algorithms=["HS256"])
    assert claims["iss"] == KEY and claims["sub"] == body["identity"]
    assert claims["exp"] - claims["nbf"] == 300
    assert claims["video"] == {"roomJoin": True, "room": body["room"], "canPublish": True, "canSubscribe": True, "canPublishData": True, "canPublishSources": ["microphone"]}
    dispatch = claims["roomConfig"]["agents"]
    assert [d["agentName"] for d in dispatch] == ["momo-voice"]
    metadata = json.loads(dispatch[0]["metadata"])
    assert metadata == {
        "schema": "momo_voice.v1",
        "conversation_id": body["conversation_id"],
        "client_id": "client-a",
        "client_name": "Synthetic Alpha",
        "audience": "client",
        "user_identity": body["identity"],
    }
    # No account id and no gateway credential travel to LiveKit.
    assert USER_B not in body["token"] and USER_B not in json.dumps(claims)


async def test_contact_of_another_client_is_denied(org_world, livekit_env):  # noqa: F811
    await _seed(org_world)  # USER_C is the client-b contact.
    async with _http(_app(org_world, ENABLED)) as client:
        denied = await client.post(URL, headers=auth_headers(USER_C, ORG_S), json={"client_id": "client-a"})
        allowed = await client.post(URL, headers=auth_headers(USER_C, ORG_S), json={"client_id": "client-b"})
    assert denied.status_code == 404
    assert allowed.status_code == 200 and allowed.json()["audience"] == "client"


async def test_staff_with_access_gets_staff_audience_and_fresh_rooms(org_world, livekit_env):  # noqa: F811
    await _seed(org_world)
    async with _http(_app(org_world, ENABLED)) as client:
        first = await client.post(URL, headers=auth_headers(USER_A, ORG_S), json={"client_id": "client-a"})
        second = await client.post(URL, headers=auth_headers(USER_A, ORG_S), json={"client_id": "client-a"})
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["audience"] == "staff"
    assert first.json()["room"] != second.json()["room"]
    assert first.json()["identity"] != second.json()["identity"]


async def test_missing_livekit_secret_is_503_not_a_token(org_world, monkeypatch):  # noqa: F811
    await _seed(org_world)
    monkeypatch.setenv("LIVEKIT_API_KEY", KEY)
    monkeypatch.delenv("LIVEKIT_API_SECRET", raising=False)
    async with _http(_app(org_world, ENABLED)) as client:
        response = await client.post(URL, headers=auth_headers(USER_A, ORG_S), json={"client_id": "client-a"})
    assert response.status_code == 503
    assert "token" not in response.json()


async def test_unauthenticated_and_extra_fields_are_rejected(org_world, livekit_env):  # noqa: F811
    await _seed(org_world)
    async with _http(_app(org_world, ENABLED)) as client:
        anonymous = await client.post(URL, json={"client_id": "client-a"})
        extra = await client.post(URL, headers=auth_headers(USER_B, ORG_S), json={"client_id": "client-a", "room": "chosen-by-caller"})
    assert anonymous.status_code == 401
    assert extra.status_code == 422


async def test_shipped_example_config_keeps_voice_off():
    example = yaml.safe_load((Path(__file__).resolve().parents[2] / "config.example.yaml").read_text(encoding="utf-8"))
    settings = voice.voice_settings(SimpleNamespace(voice=example["voice"]))
    assert settings.enabled is False
    assert settings.api_key_env == "LIVEKIT_API_KEY" and settings.api_secret_env == "LIVEKIT_API_SECRET"
    assert not any(isinstance(value, str) and "secret" in value.lower() and value not in {"LIVEKIT_API_SECRET"} for value in example["voice"].values())


async def test_status_says_only_whether_voice_is_on(org_world, livekit_env):  # noqa: F811
    await _seed(org_world)
    async with _http(_app(org_world, None)) as client:
        off = await client.get(URL, headers=auth_headers(USER_B, ORG_S))
        anonymous = await client.get(URL)
    async with _http(_app(org_world, ENABLED)) as client:
        on = await client.get(URL, headers=auth_headers(USER_B, ORG_S))
    assert off.status_code == 200 and off.json() == {"enabled": False}
    assert on.status_code == 200 and on.json() == {"enabled": True}
    assert on.headers["cache-control"] == "no-store"
    assert anonymous.status_code == 401
