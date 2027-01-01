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


@pytest.fixture(autouse=True)
def _fresh_limits():
    voice.reset_session_limits()
    yield
    voice.reset_session_limits()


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
        "allow_openai_for_clients": False,
        "no_phi": False,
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


async def test_minting_is_rate_limited_per_person_with_retry_after(org_world, livekit_env, monkeypatch):  # noqa: F811
    await _seed(org_world)
    clock = {"now": 1000.0}
    monkeypatch.setattr(voice, "_now", lambda: clock["now"])
    config = {**ENABLED, "session_limit": 3, "session_limit_window_seconds": 600}
    async with _http(_app(org_world, config)) as client:
        mine = auth_headers(USER_B, ORG_S)
        for _ in range(3):
            clock["now"] += 10
            assert (await client.post(URL, headers=mine, json={"client_id": "client-a"})).status_code == 200
        clock["now"] += 10
        blocked = await client.post(URL, headers=mine, json={"client_id": "client-a"})
        assert blocked.status_code == 429
        assert "token" not in blocked.text
        # First mint was at t=1010, so the slot frees at t=1610; now is t=1040.
        assert blocked.headers["retry-after"] == "571"
        assert blocked.headers["cache-control"] == "no-store"
        # Another person is not affected, and neither is a denied request.
        assert (await client.post(URL, headers=auth_headers(USER_C, ORG_S), json={"client_id": "client-b"})).status_code == 200
        assert (await client.post(URL, headers=mine, json={"client_id": "client-b"})).status_code == 404
        # After the window the first slot frees up again.
        clock["now"] = 1010.0 + 600
        assert (await client.post(URL, headers=mine, json={"client_id": "client-a"})).status_code == 200
        assert (await client.post(URL, headers=mine, json={"client_id": "client-a"})).status_code == 429


async def test_default_limit_is_six_per_ten_minutes_and_failed_attempts_do_not_count(org_world, livekit_env, monkeypatch):  # noqa: F811
    assert voice.voice_settings(SimpleNamespace(voice=ENABLED)).session_limit == 6
    assert voice.voice_settings(SimpleNamespace(voice=ENABLED)).session_limit_window_seconds == 600
    await _seed(org_world)
    async with _http(_app(org_world, ENABLED)) as client:
        headers = auth_headers(USER_A, ORG_S)
        statuses = [(await client.post(URL, headers=headers, json={"client_id": "client-a"})).status_code for _ in range(7)]
        # A 503 (LiveKit secret missing) must not use up a slot either.
        voice.reset_session_limits()
        monkeypatch.delenv("LIVEKIT_API_SECRET")
        for _ in range(8):
            assert (await client.post(URL, headers=headers, json={"client_id": "client-a"})).status_code == 503
        monkeypatch.setenv("LIVEKIT_API_SECRET", SECRET)
        assert (await client.post(URL, headers=headers, json={"client_id": "client-a"})).status_code == 200
    assert statuses == [200] * 6 + [429]


async def test_openai_for_clients_flag_is_off_by_default_and_travels_in_the_signed_metadata(org_world, livekit_env):  # noqa: F811
    await _seed(org_world)
    assert voice.voice_settings(SimpleNamespace(voice=ENABLED)).allow_openai_for_clients is False
    seen = []
    for value in (None, True):
        voice.reset_session_limits()
        config = ENABLED if value is None else {**ENABLED, "allow_openai_for_clients": value}
        async with _http(_app(org_world, config)) as client:
            response = await client.post(URL, headers=auth_headers(USER_B, ORG_S), json={"client_id": "client-a"})
        claims = jwt.decode(response.json()["token"], SECRET, algorithms=["HS256"])
        seen.append(json.loads(claims["roomConfig"]["agents"][0]["metadata"])["allow_openai_for_clients"])
    assert seen == [False, True]


async def test_the_panel_notice_uses_the_same_words_as_the_gateway_and_the_worker():
    root = Path(__file__).resolve().parents[2]
    panel_words = (root / "frontend/src/core/voice/voice.ts").read_text(encoding="utf-8")
    persona = (root / "voice/momo_voice/persona.py").read_text(encoding="utf-8")
    assert voice.CONSENT_LINE in panel_words
    assert voice.CONSENT_LINE in persona


async def test_no_phi_client_or_workspace_cannot_mint_voice_token(org_world, livekit_env):  # noqa: F811
    from sqlalchemy import update

    from deerflow.persistence.clients.model import ClientRow
    from deerflow.persistence.organizations.model import OrganizationRow

    await _seed(org_world)
    async with org_world() as session:
        await session.execute(update(ClientRow).where(ClientRow.id == "client-a").values(no_phi=True))
        await session.commit()

    async with _http(_app(org_world, ENABLED)) as client:
        flagged_staff = await client.post(URL, headers=auth_headers(USER_A, ORG_S), json={"client_id": "client-a"})
        flagged_client = await client.post(URL, headers=auth_headers(USER_B, ORG_S), json={"client_id": "client-a"})
        unflagged = await client.post(URL, headers=auth_headers(USER_C, ORG_S), json={"client_id": "client-b"})
    assert flagged_staff.status_code == 404
    assert flagged_client.status_code == 404
    assert unflagged.status_code == 200

    # Flagging the workspace itself also blocks every client in it.
    async with org_world() as session:
        await session.execute(update(OrganizationRow).where(OrganizationRow.id == ORG_S).values(no_phi=True))
        await session.commit()
    async with _http(_app(org_world, ENABLED)) as client:
        ws_flagged = await client.post(URL, headers=auth_headers(USER_C, ORG_S), json={"client_id": "client-b"})
    assert ws_flagged.status_code == 404
