"""Responsiveness, VAD, binary streaming, barge-in, and concurrency tests for voice_live."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from org_isolation_fixtures import ORG_S, STORAGE_USERS, USER_A, auth_headers, org_world  # noqa: F401
from starlette.websockets import WebSocketDisconnect

from app.gateway.auth_middleware import AuthMiddleware
from app.gateway.deps import get_config
from app.gateway.routers import voice_live
from deerflow.persistence.audit_events import AuditEventRepository
from deerflow.persistence.projects.model import ProjectRow

LIVE_WS_URL = "/api/workspace-voice/live"
SYNTHETIC_API_KEY = "-".join(["synthetic", "live", "resp", "placeholder"])


def _app(sf):
    app = FastAPI()
    app.add_middleware(AuthMiddleware)
    app.state.audit_repo = AuditEventRepository(sf)
    app.include_router(voice_live.router)
    app.dependency_overrides[get_config] = lambda: SimpleNamespace(no_phi=SimpleNamespace(organization_slugs=()))
    return app


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    voice_live.reset_session_limits()
    for var in (
        voice_live.GEMINI_LIVE_API_KEY_ENV,
        voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV,
        voice_live.GEMINI_LIVE_THINKING_LEVEL_ENV,
        voice_live.GEMINI_LIVE_SILENCE_MS_ENV,
        voice_live.GEMINI_LIVE_PREFIX_PADDING_MS_ENV,
    ):
        monkeypatch.delenv(var, raising=False)
    yield
    voice_live.reset_session_limits()


def _install_fake_ws_auth(monkeypatch):
    async def fake_ws_auth(websocket):
        uid = websocket.cookies.get("access_token")
        if not uid:
            return None
        return SimpleNamespace(id=uid, system_role="user", email=f"{uid}@example.com")

    monkeypatch.setattr(voice_live, "_authenticate_ws", fake_ws_auth)


class _AsyncFakeGeminiWS:
    """Interactive in-memory stand-in for Gemini Live upstream WebSocket."""

    def __init__(self, scripted_messages: list[dict] | None = None, *, hold_open: bool = False) -> None:
        self.sent: list[dict] = []
        self.sent_times: list[float] = []
        self._setup_reply = {"setupComplete": {}}
        self._setup_sent = False
        self._queue: asyncio.Queue[dict | None] = asyncio.Queue()
        for msg in scripted_messages or []:
            self._queue.put_nowait(msg)
        if not hold_open:
            self._queue.put_nowait(None)

    def push_server_message(self, msg: dict | None) -> None:
        self._queue.put_nowait(msg)

    async def send(self, payload: str) -> None:
        self.sent.append(json.loads(payload))
        self.sent_times.append(time.monotonic())

    async def recv(self) -> str:
        if not self._setup_sent:
            self._setup_sent = True
            return json.dumps(self._setup_reply)
        msg = await self._queue.get()
        if msg is None:
            raise RuntimeError("Closed")
        return json.dumps(msg)

    def __aiter__(self):
        return self

    async def __anext__(self) -> str:
        msg = await self._queue.get()
        if msg is None:
            raise StopAsyncIteration
        return json.dumps(msg)


@pytest_asyncio.fixture
async def voice_world(org_world):  # noqa: F811
    now = datetime.now(UTC)
    async with org_world() as session:
        session.add(
            ProjectRow(
                id="proj-resp-1",
                user_id=STORAGE_USERS[ORG_S],
                organization_id=ORG_S,
                name="Speed Lab",
                instructions="Keep replies snappy.",
                status="active",
                created_at=now,
                updated_at=now,
            )
        )
        await session.commit()
    return org_world


def test_setup_uses_minimal_thinking_snappy_vad_barge_in_and_compression(monkeypatch):
    setup = voice_live._build_gemini_live_setup(
        model="models/gemini-4-live",
        voice_name="Aoede",
        system_prompt="Be concise.",
    )["setup"]

    gen_cfg = setup["generationConfig"]
    assert gen_cfg["responseModalities"] == ["AUDIO"]
    assert gen_cfg["thinkingConfig"] == {"thinkingLevel": "MINIMAL"}
    assert "thinkingBudget" not in gen_cfg["thinkingConfig"]

    rt_cfg = setup["realtimeInputConfig"]
    assert rt_cfg["activityHandling"] == "START_OF_ACTIVITY_INTERRUPTS"
    vad = rt_cfg["automaticActivityDetection"]
    assert vad["disabled"] is False
    assert vad["startOfSpeechSensitivity"] == "START_SENSITIVITY_HIGH"
    assert vad["endOfSpeechSensitivity"] == "END_SENSITIVITY_HIGH"
    assert vad["prefixPaddingMs"] == 60
    assert 300 <= vad["silenceDurationMs"] <= 450
    assert vad["silenceDurationMs"] == 320
    assert setup["contextWindowCompression"] == {"slidingWindow": {}}

    # Unsupported XHIGH thinking level must fall back safely to MINIMAL; ms values must clamp.
    monkeypatch.setenv(voice_live.GEMINI_LIVE_THINKING_LEVEL_ENV, "XHIGH")
    monkeypatch.setenv(voice_live.GEMINI_LIVE_SILENCE_MS_ENV, "50")
    monkeypatch.setenv(voice_live.GEMINI_LIVE_PREFIX_PADDING_MS_ENV, "9999")
    clamped = voice_live._build_gemini_live_setup(
        model="models/gemini-4-live",
        voice_name="Aoede",
        system_prompt="Be concise.",
    )["setup"]
    assert clamped["generationConfig"]["thinkingConfig"]["thinkingLevel"] == "MINIMAL"
    assert clamped["realtimeInputConfig"]["automaticActivityDetection"]["silenceDurationMs"] == voice_live.MIN_VAD_SILENCE_DURATION_MS
    assert clamped["realtimeInputConfig"]["automaticActivityDetection"]["prefixPaddingMs"] == voice_live.MAX_VAD_PREFIX_PADDING_MS


def test_connect_gemini_live_disables_permessage_deflate_and_keeps_header_auth(monkeypatch):
    captured: dict = {}

    def fake_ws_connect(url, **kwargs):
        captured["url"] = url
        captured["kwargs"] = kwargs
        return "sentinel-cm"

    monkeypatch.setattr(voice_live.websockets, "connect", fake_ws_connect)
    res = voice_live._connect_gemini_live(SYNTHETIC_API_KEY)
    assert res == "sentinel-cm"
    assert SYNTHETIC_API_KEY not in captured["url"]
    assert captured["kwargs"]["additional_headers"] == {"x-goog-api-key": SYNTHETIC_API_KEY}
    assert captured["kwargs"]["compression"] is None
    assert voice_live.MAX_WS_FRAMES_PER_SESSION >= 100_000


def test_binary_audio_bidirectional_and_oversized_frame_rejection(voice_world, monkeypatch):
    monkeypatch.setenv(voice_live.GEMINI_LIVE_API_KEY_ENV, SYNTHETIC_API_KEY)
    monkeypatch.setenv(voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV, ORG_S)
    _install_fake_ws_auth(monkeypatch)

    fake_ws = _AsyncFakeGeminiWS(hold_open=True)

    @asynccontextmanager
    async def fake_connect(_api_key: str):
        yield fake_ws

    monkeypatch.setattr(voice_live, "_connect_gemini_live", fake_connect)

    outbound_pcm = b"\x01\x02\x03\x04" * 256  # 1024 bytes (32ms @ 16kHz PCM16)
    inbound_pcm = b"\x10\x20\x30\x40" * 128

    client = TestClient(_app(voice_world))
    with client.websocket_connect(f"{LIVE_WS_URL}?auto_greet=0&binary_audio=1", headers=auth_headers(USER_A, ORG_S)) as ws:
        state_evt = ws.receive_json()
        assert state_evt["type"] == "state_update"
        ready_evt = ws.receive_json()
        assert ready_evt["type"] == "ready"
        assert ready_evt["binary_audio"] is True
        assert ready_evt["vad_silence_ms"] == 320

        # Browser -> Backend binary PCM16 frame forwarded to Gemini without JSON parse overhead.
        ws.send_bytes(outbound_pcm)
        ws.send_json({"type": "barge_in"})

        # Oversized binary frame must be rejected cleanly and never forwarded.
        ws.send_bytes(b"\x00" * (voice_live.MAX_AUDIO_RAW_BYTES + 2))
        err_evt = ws.receive_json()
        assert err_evt["type"] == "error"

        # Backend -> Browser raw binary PCM24k when binary_audio=1 is enabled.
        fake_ws.push_server_message(
            {
                "serverContent": {
                    "modelTurn": {
                        "parts": [{"inlineData": {"data": base64.b64encode(inbound_pcm).decode("ascii")}}]
                    }
                }
            }
        )
        received_pcm = ws.receive_bytes()
        assert received_pcm == inbound_pcm

        fake_ws.push_server_message({"goAway": {"timeLeft": "45s"}})
        go_away_evt = ws.receive_json()
        assert go_away_evt == {"type": "go_away", "time_left": "45s"}

        fake_ws.push_server_message(None)

    audio_msgs = [m for m in fake_ws.sent if "realtimeInput" in m and "audio" in m["realtimeInput"]]
    assert len(audio_msgs) == 1
    assert audio_msgs[0]["realtimeInput"]["audio"]["mimeType"] == "audio/pcm;rate=16000"
    assert base64.b64decode(audio_msgs[0]["realtimeInput"]["audio"]["data"]) == outbound_pcm


def test_interrupted_event_preserves_input_transcript_and_drops_stale_audio(voice_world, monkeypatch):
    monkeypatch.setenv(voice_live.GEMINI_LIVE_API_KEY_ENV, SYNTHETIC_API_KEY)
    monkeypatch.setenv(voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV, ORG_S)
    _install_fake_ws_auth(monkeypatch)

    fake_ws = _AsyncFakeGeminiWS(
        [
            {
                "serverContent": {
                    "interrupted": True,
                    "inputTranscription": {"text": "Hold on, check DNS instead"},
                    "modelTurn": {"parts": [{"inlineData": {"data": "AAAA"}}]},
                }
            }
        ]
    )

    @asynccontextmanager
    async def fake_connect(_api_key: str):
        yield fake_ws

    monkeypatch.setattr(voice_live, "_connect_gemini_live", fake_connect)

    events: list[dict] = []
    client = TestClient(_app(voice_world))
    with client.websocket_connect(f"{LIVE_WS_URL}?auto_greet=0", headers=auth_headers(USER_A, ORG_S)) as ws:
        while True:
            try:
                events.append(ws.receive_json())
            except WebSocketDisconnect:
                break

    event_types = [e["type"] for e in events]
    assert "interrupted" in event_types
    assert any(e["type"] == "input_transcript" and "check DNS instead" in e["text"] for e in events)
    # Stale modelTurn audio in the same interrupted frame must NEVER be forwarded.
    assert not any(e["type"] == "audio" for e in events)


def test_refresh_state_does_not_block_mic_audio_streaming(voice_world, monkeypatch):
    monkeypatch.setenv(voice_live.GEMINI_LIVE_API_KEY_ENV, SYNTHETIC_API_KEY)
    monkeypatch.setenv(voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV, ORG_S)
    _install_fake_ws_auth(monkeypatch)

    oauth_calls = 0

    async def slow_refresh_oauth(*_args, **_kwargs):
        nonlocal oauth_calls
        oauth_calls += 1
        if oauth_calls > 1:
            await asyncio.sleep(0.25)
        return voice_live._default_google_oauth_rows("ready")

    monkeypatch.setattr(voice_live, "_fetch_google_oauth_status", slow_refresh_oauth)

    fake_ws = _AsyncFakeGeminiWS(hold_open=True)

    @asynccontextmanager
    async def fake_connect(_api_key: str):
        yield fake_ws

    monkeypatch.setattr(voice_live, "_connect_gemini_live", fake_connect)

    client = TestClient(_app(voice_world))
    with client.websocket_connect(f"{LIVE_WS_URL}?auto_greet=0", headers=auth_headers(USER_A, ORG_S)) as ws:
        assert ws.receive_json()["type"] == "state_update"
        assert ws.receive_json()["type"] == "ready"

        t_start = time.monotonic()
        ws.send_json({"type": "refresh_state"})
        ws.send_bytes(b"\x01\x02" * 256)

        # Wait for the refresh state_update to confirm both completed cleanly.
        refresh_evt = ws.receive_json()
        assert refresh_evt["type"] == "state_update"
        t_refresh_done = time.monotonic()
        fake_ws.push_server_message(None)

    audio_indices = [i for i, m in enumerate(fake_ws.sent) if "realtimeInput" in m and "audio" in m["realtimeInput"]]
    assert len(audio_indices) == 1
    audio_forwarded_at = fake_ws.sent_times[audio_indices[0]]
    # Audio must have reached Gemini well BEFORE the 250ms OAuth refresh finished.
    assert (audio_forwarded_at - t_start) < 0.12
    assert (t_refresh_done - audio_forwarded_at) > 0.1


def test_startup_parallelizes_context_oauth_and_gemini_handshake(voice_world, monkeypatch):
    monkeypatch.setenv(voice_live.GEMINI_LIVE_API_KEY_ENV, SYNTHETIC_API_KEY)
    monkeypatch.setenv(voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV, ORG_S)
    _install_fake_ws_auth(monkeypatch)

    orig_load = voice_live._load_workspace_context

    async def slow_ctx(*args, **kwargs):
        await asyncio.sleep(0.14)
        return await orig_load(*args, **kwargs)

    async def slow_oauth(*_args, **_kwargs):
        await asyncio.sleep(0.14)
        return voice_live._default_google_oauth_rows("ready")

    fake_ws = _AsyncFakeGeminiWS([{"serverContent": {"turnComplete": True}}])

    @asynccontextmanager
    async def slow_connect(_api_key: str):
        await asyncio.sleep(0.14)
        yield fake_ws

    monkeypatch.setattr(voice_live, "_load_workspace_context", slow_ctx)
    monkeypatch.setattr(voice_live, "_fetch_google_oauth_status", slow_oauth)
    monkeypatch.setattr(voice_live, "_connect_gemini_live", slow_connect)

    client = TestClient(_app(voice_world))
    t0 = time.monotonic()
    with client.websocket_connect(f"{LIVE_WS_URL}?auto_greet=0", headers=auth_headers(USER_A, ORG_S)) as ws:
        assert ws.receive_json()["type"] == "state_update"
        assert ws.receive_json()["type"] == "ready"
        ready_elapsed = time.monotonic() - t0
        while True:
            try:
                ws.receive_json()
            except WebSocketDisconnect:
                break

    # Three 140ms startup steps serially would take >= 420ms; parallel should finish well under 330ms.
    assert ready_elapsed < 0.33


def test_distinct_parallel_tool_calls_run_concurrently(voice_world, monkeypatch):
    monkeypatch.setenv(voice_live.GEMINI_LIVE_API_KEY_ENV, SYNTHETIC_API_KEY)
    monkeypatch.setenv(voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV, ORG_S)
    _install_fake_ws_auth(monkeypatch)

    async def slow_dns(_domain: str):
        await asyncio.sleep(0.12)
        return {"ok": True, "domain": "example.com", "dns_changed": False, "dns_provider": "Cloudflare"}

    async def slow_yt(_handle: str):
        await asyncio.sleep(0.12)
        return {"ok": True, "handle": "@demo", "found": False, "status": "not_claimed_yet"}

    monkeypatch.setattr(voice_live, "_check_google_dns_records", slow_dns)
    monkeypatch.setattr(voice_live, "_check_youtube_channel_handle", slow_yt)

    fake_ws = _AsyncFakeGeminiWS(
        [
            {
                "toolCall": {
                    "functionCalls": [
                        {"id": "t1", "name": "check_google_workspace_dns", "args": {"domain": "example.com"}},
                        {"id": "t2", "name": "check_youtube_channel", "args": {"handle": "@demo"}},
                    ]
                }
            },
            {"serverContent": {"turnComplete": True}},
        ]
    )

    @asynccontextmanager
    async def fake_connect(_api_key: str):
        yield fake_ws

    monkeypatch.setattr(voice_live, "_connect_gemini_live", fake_connect)

    events: list[dict] = []
    client = TestClient(_app(voice_world))
    t0 = time.monotonic()
    with client.websocket_connect(f"{LIVE_WS_URL}?auto_greet=0", headers=auth_headers(USER_A, ORG_S)) as ws:
        while True:
            try:
                events.append(ws.receive_json())
            except WebSocketDisconnect:
                break
    elapsed = time.monotonic() - t0

    tool_names = [e["name"] for e in events if e["type"] == "tool_event"]
    assert set(tool_names) == {"check_google_workspace_dns", "check_youtube_channel"}
    tool_replies = [m for m in fake_ws.sent if "toolResponse" in m]
    assert len(tool_replies) == 1
    assert len(tool_replies[0]["toolResponse"]["functionResponses"]) == 2
    # Two 120ms tools ran concurrently rather than serially (>=240ms + overhead).
    assert elapsed < 0.23


def test_startup_failure_cancels_or_closes_upstream_gemini_socket_without_leak(voice_world, monkeypatch):
    monkeypatch.setenv(voice_live.GEMINI_LIVE_API_KEY_ENV, SYNTHETIC_API_KEY)
    monkeypatch.setenv(voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV, ORG_S)
    _install_fake_ws_auth(monkeypatch)

    # Case A: Gemini connect already entered, then _load_workspace_context fails -> __aexit__ MUST close the socket.
    aexit_called = 0

    class _TrackedConnect:
        async def __aenter__(self):
            return _AsyncFakeGeminiWS(hold_open=True)

        async def __aexit__(self, *_exc):
            nonlocal aexit_called
            aexit_called += 1
            return False

    async def failing_ctx_after_delay(*_args, **_kwargs):
        await asyncio.sleep(0.03)
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(voice_live, "_connect_gemini_live", lambda _k: _TrackedConnect())
    monkeypatch.setattr(voice_live, "_load_workspace_context", failing_ctx_after_delay)

    client = TestClient(_app(voice_world))
    with client.websocket_connect(f"{LIVE_WS_URL}?auto_greet=0", headers=auth_headers(USER_A, ORG_S)) as ws:
        err = ws.receive_json()
        assert err["type"] == "error"
    assert aexit_called == 1

    # Case B: _load_workspace_context fails immediately while Gemini handshake is still pending -> task cancelled cleanly.
    connect_cancelled = False

    class _PendingConnect:
        async def __aenter__(self):
            nonlocal connect_cancelled
            try:
                await asyncio.sleep(5.0)
            except asyncio.CancelledError:
                connect_cancelled = True
                raise

        async def __aexit__(self, *_exc):
            return False

    async def failing_ctx_immediately(*_args, **_kwargs):
        raise RuntimeError("immediate context failure")

    monkeypatch.setattr(voice_live, "_connect_gemini_live", lambda _k: _PendingConnect())
    monkeypatch.setattr(voice_live, "_load_workspace_context", failing_ctx_immediately)

    with client.websocket_connect(f"{LIVE_WS_URL}?auto_greet=0", headers=auth_headers(USER_A, ORG_S)) as ws:
        err = ws.receive_json()
        assert err["type"] == "error"
    assert connect_cancelled is True


def test_concurrent_tool_exception_returns_scrubbed_error_without_stalling_siblings(voice_world, monkeypatch):
    monkeypatch.setenv(voice_live.GEMINI_LIVE_API_KEY_ENV, SYNTHETIC_API_KEY)
    monkeypatch.setenv(voice_live.GEMINI_LIVE_ALLOWED_ORGS_ENV, ORG_S)
    _install_fake_ws_auth(monkeypatch)

    async def exploding_dns(_domain: str):
        raise RuntimeError(f"upstream crash {SYNTHETIC_API_KEY}")

    async def healthy_yt(_handle: str):
        return {"ok": True, "handle": "@healthy", "found": True, "status": "live"}

    monkeypatch.setattr(voice_live, "_check_google_dns_records", exploding_dns)
    monkeypatch.setattr(voice_live, "_check_youtube_channel_handle", healthy_yt)

    fake_ws = _AsyncFakeGeminiWS(
        [
            {
                "toolCall": {
                    "functionCalls": [
                        {"id": "t-boom", "name": "check_google_workspace_dns", "args": {"domain": "example.com"}},
                        {"id": "t-ok", "name": "check_youtube_channel", "args": {"handle": "@healthy"}},
                    ]
                }
            },
            {"serverContent": {"turnComplete": True}},
        ]
    )

    @asynccontextmanager
    async def fake_connect(_api_key: str):
        yield fake_ws

    monkeypatch.setattr(voice_live, "_connect_gemini_live", fake_connect)

    events: list[dict] = []
    client = TestClient(_app(voice_world))
    with client.websocket_connect(f"{LIVE_WS_URL}?auto_greet=0", headers=auth_headers(USER_A, ORG_S)) as ws:
        while True:
            try:
                events.append(ws.receive_json())
            except WebSocketDisconnect:
                break

    tool_replies = [m for m in fake_ws.sent if "toolResponse" in m]
    assert len(tool_replies) == 1
    by_name = {r["name"]: r["response"] for r in tool_replies[0]["toolResponse"]["functionResponses"]}
    assert by_name["check_google_workspace_dns"] == {"ok": False, "error": "RuntimeError"}
    assert by_name["check_youtube_channel"]["ok"] is True
    assert SYNTHETIC_API_KEY not in json.dumps(tool_replies)
    assert SYNTHETIC_API_KEY not in json.dumps(events)
