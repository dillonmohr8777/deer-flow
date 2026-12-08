"""Consent line, persona, metadata parsing and session wiring (fake session and model)."""

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fakes import META, bridge_with

from momo_voice import worker
from momo_voice.config import VoiceWorkerConfig
from momo_voice.persona import CONSENT_LINE, DEFAULT_KICKOFF_QUESTIONS, HANDOFF_LINE, build_instructions, opening_instructions
from momo_voice.providers import ProviderNotAllowed
from momo_voice.session import parse_metadata

BACKEND_ROUTER = Path(__file__).resolve().parents[2] / "backend" / "app" / "gateway" / "routers" / "voice.py"
VALID = {"schema": "momo_voice.v1", "conversation_id": "abc123", "client_id": "client-a", "client_name": "Synthetic Alpha", "audience": "client", "user_identity": "user-1"}


def test_consent_line_discloses_ai_and_transcription_and_matches_the_panel():
    assert "AI" in CONSENT_LINE and "transcribed" in CONSENT_LINE and "not recorded" in CONSENT_LINE
    backend = re.search(r'^CONSENT_LINE = "(.*)"$', BACKEND_ROUTER.read_text(encoding="utf-8"), re.M)
    assert backend and backend.group(1) == CONSENT_LINE


def test_opening_and_instructions_lead_with_consent_and_handoff():
    assert CONSENT_LINE in opening_instructions()
    for meta in (META, SimpleNamespace(**{**META.__dict__, "audience": "staff"})):
        text = build_instructions(meta)
        assert CONSENT_LINE in text and HANDOFF_LINE in text and "consent_declined" in text
        assert "cannot send anything" in text and "Synthetic Alpha" in text
    assert "client of the agency" in build_instructions(META)


def test_default_questions_are_unique_and_generic():
    ids = [qid for qid, _ in DEFAULT_KICKOFF_QUESTIONS]
    assert len(ids) == len(set(ids)) >= 5


def test_metadata_parsing():
    meta = parse_metadata(json.dumps(VALID))
    assert (meta.client_id, meta.audience, meta.user_identity) == ("client-a", "client", "user-1")
    for bad in (None, "", "not json", json.dumps([]), json.dumps({**VALID, "schema": "other"}), json.dumps({**VALID, "audience": "admin"}), json.dumps({**VALID, "client_id": "../x y"})):
        with pytest.raises(ValueError):
            parse_metadata(bad)


def test_agent_exposes_exactly_the_read_and_draft_tools():
    bridge, _ = bridge_with()
    agent = worker.build_agent(META, bridge, llm=None)
    assert {tool.info.name for tool in agent.tools} == {"get_engagement", "record_kickoff_answer", "get_report_summary", "get_weekly_update_preview", "request_human", "end_call"}
    assert CONSENT_LINE in agent.instructions


async def test_on_enter_speaks_the_consent_line_first(monkeypatch):
    calls = []
    monkeypatch.setattr(worker.MomoVoiceAgent, "session", property(lambda self: SimpleNamespace(generate_reply=lambda **kw: calls.append(kw))))
    bridge, _ = bridge_with()
    await worker.build_agent(META, bridge, llm=None).on_enter()
    assert calls == [{"instructions": opening_instructions()}]


class FakeSession:
    def __init__(self):
        self.started = None

    async def start(self, agent, **kwargs):
        self.started = (agent, kwargs)


class FakeCtx:
    def __init__(self, metadata):
        self.job = SimpleNamespace(metadata=metadata)
        self.room = SimpleNamespace(local_participant=None)
        self.shutdown_callbacks = []
        self.shutdowns = []

    def add_shutdown_callback(self, callback):
        self.shutdown_callbacks.append(callback)

    def shutdown(self, reason=""):
        self.shutdowns.append(reason)


async def test_session_listens_to_the_token_holder_and_records_no_audio():
    ctx = FakeCtx(json.dumps(VALID))
    session = FakeSession()
    models, fake_model = [], object()
    await worker.run_conversation(ctx, VoiceWorkerConfig(), model_factory=lambda cfg: models.append(cfg) or fake_model, session_factory=lambda: session)
    agent, kwargs = session.started
    assert kwargs["record"] is False
    options = kwargs["room_options"]
    assert options.participant_identity == "user-1" and options.close_on_disconnect is True and options.delete_room_on_close is True
    assert agent.llm is fake_model and len(models) == 1
    for callback in ctx.shutdown_callbacks:
        await callback()


async def test_bad_metadata_never_builds_a_model():
    models = []
    with pytest.raises(ValueError):
        await worker.run_conversation(FakeCtx("{}"), VoiceWorkerConfig(), model_factory=lambda cfg: models.append(cfg), session_factory=FakeSession)
    assert models == []


def test_server_builds_without_credentials():
    assert worker.create_server(VoiceWorkerConfig()) is not None


# -- client audiences stay on the zero-retention provider path ---------------


class FakeRequest:
    def __init__(self, metadata):
        self.job = SimpleNamespace(metadata=metadata)
        self.outcome = None

    async def accept(self, **kwargs):
        self.outcome = "accepted"

    async def reject(self):
        self.outcome = "rejected"


OPENAI = VoiceWorkerConfig(provider="openai")


def test_the_allow_flag_defaults_to_false_and_only_a_real_true_counts():
    assert parse_metadata(json.dumps(VALID)).allow_openai_for_clients is False
    for odd in ("true", 1, "yes", None, [True]):
        assert parse_metadata(json.dumps({**VALID, "allow_openai_for_clients": odd})).allow_openai_for_clients is False
    assert parse_metadata(json.dumps({**VALID, "allow_openai_for_clients": True})).allow_openai_for_clients is True


async def test_openai_is_refused_for_clients_before_any_model_is_built():
    models = []
    client_meta = json.dumps({**VALID, "audience": "client"})
    with pytest.raises(ProviderNotAllowed):
        await worker.run_conversation(FakeCtx(client_meta), OPENAI, model_factory=lambda cfg: models.append(cfg), session_factory=FakeSession)
    assert models == []
    request = FakeRequest(client_meta)
    await worker.screen_request(request, OPENAI)
    assert request.outcome == "rejected"


async def test_openai_for_clients_needs_the_explicit_gateway_flag():
    models, session = [], FakeSession()
    flagged = json.dumps({**VALID, "audience": "client", "allow_openai_for_clients": True})
    await worker.run_conversation(FakeCtx(flagged), OPENAI, model_factory=lambda cfg: models.append(cfg) or object(), session_factory=lambda: session)
    assert len(models) == 1 and session.started is not None
    request = FakeRequest(flagged)
    await worker.screen_request(request, OPENAI)
    assert request.outcome == "accepted"


async def test_staff_and_gemini_are_not_affected_by_the_client_rule():
    for config, audience in ((OPENAI, "staff"), (VoiceWorkerConfig(provider="gemini"), "client"), (VoiceWorkerConfig(provider="gemini"), "staff")):
        request = FakeRequest(json.dumps({**VALID, "audience": audience}))
        await worker.screen_request(request, config)
        assert request.outcome == "accepted", (config.provider, audience)
    bad = FakeRequest("{}")
    await worker.screen_request(bad, VoiceWorkerConfig())
    assert bad.outcome == "rejected"


async def test_no_phi_metadata_is_refused_in_worker_before_any_model_exists():
    for bad_value in ("true", 1, None, [False]):
        with pytest.raises(ValueError):
            parse_metadata(json.dumps({**VALID, "no_phi": bad_value}))
    assert parse_metadata(json.dumps({**VALID, "no_phi": False})).no_phi is False
    assert parse_metadata(json.dumps({**VALID, "no_phi": True})).no_phi is True

    for config in (VoiceWorkerConfig(provider="gemini"), OPENAI):
        for audience in ("client", "staff"):
            flagged = json.dumps({**VALID, "audience": audience, "no_phi": True, "allow_openai_for_clients": True})
            models = []
            with pytest.raises(ProviderNotAllowed):
                await worker.run_conversation(FakeCtx(flagged), config, model_factory=lambda cfg: models.append(cfg), session_factory=FakeSession)
            assert models == []
            request = FakeRequest(flagged)
            await worker.screen_request(request, config)
            assert request.outcome == "rejected"
