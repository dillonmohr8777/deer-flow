"""Provider selection and the Gemini no-resumption override. Fake factories; no provider is called."""

import pytest
from livekit.plugins.google.realtime import realtime_api

from momo_voice import providers
from momo_voice.config import ConfigError, VoiceWorkerConfig


def test_defaults_pick_gemini_with_configured_models():
    config = VoiceWorkerConfig.from_env({})
    assert config.provider == "gemini"
    assert config.agent_name == "momo-voice"
    assert config.gemini_model == "gemini-3.8-live"
    assert config.openai_model == "gpt-realtime-2.1-mini"
    assert config.max_minutes == 30


def test_env_switches_provider_and_models():
    config = VoiceWorkerConfig.from_env({"VOICE_PROVIDER": "OpenAI", "VOICE_OPENAI_MODEL": "realtime-test-model", "VOICE_AGENT_NAME": "momo-voice-staging"})
    assert config.provider == "openai" and config.openai_model == "realtime-test-model" and config.agent_name == "momo-voice-staging"


@pytest.mark.parametrize(
    "env",
    [
        {"VOICE_PROVIDER": "somethingelse"},
        {"VOICE_AGENT_NAME": "bad name!"},
        {"VOICE_RPC_TIMEOUT_SECONDS": "0"},
        {"VOICE_RPC_TIMEOUT_SECONDS": "soon"},
        {"VOICE_MAX_MINUTES": "0"},
        {"VOICE_MAX_MINUTES": "500"},
    ],
)
def test_bad_env_refuses_to_start(env):
    with pytest.raises(ConfigError):
        VoiceWorkerConfig.from_env(env)


class Recorder:
    def __init__(self):
        self.kwargs = None

    def __call__(self, **kwargs):
        self.kwargs = kwargs
        return ("model", kwargs)


def test_gemini_is_vertex_only_with_model_from_config():
    gemini, openai = Recorder(), Recorder()
    config = VoiceWorkerConfig.from_env({"GOOGLE_CLOUD_PROJECT": "synthetic-project", "VOICE_GEMINI_MODEL": "gemini-live-test"})
    providers.build_realtime_model(config, gemini_factory=gemini, openai_factory=openai)
    assert openai.kwargs is None
    assert gemini.kwargs == {"model": "gemini-live-test", "vertexai": True, "project": "synthetic-project", "location": "us-central1", "voice": "Puck"}


def test_gemini_without_project_fails_closed():
    with pytest.raises(ConfigError):
        providers.build_realtime_model(VoiceWorkerConfig.from_env({}), gemini_factory=Recorder(), openai_factory=Recorder())


def test_openai_uses_model_from_config():
    gemini, openai = Recorder(), Recorder()
    providers.build_realtime_model(VoiceWorkerConfig.from_env({"VOICE_PROVIDER": "openai"}), gemini_factory=gemini, openai_factory=openai)
    assert gemini.kwargs is None
    assert openai.kwargs == {"model": "gpt-realtime-2.1-mini", "voice": "marin"}


async def test_gemini_session_resumption_is_off_in_the_real_connect_config(monkeypatch):
    """Builds the plugin's real connect config without opening a socket.

    The base plugin turns resumption on; our session must turn it off. If a
    plugin upgrade changes either fact, this test fails.
    """

    async def no_network(self):
        return None

    monkeypatch.setattr(realtime_api.RealtimeSession, "_main_task", no_network)
    # api_key path only so no cloud credential lookup happens in the test.
    model = providers.NoResumptionGeminiModel(model="gemini-live-test", api_key="synthetic-not-a-key")
    session = model.session()
    try:
        assert isinstance(session, providers.NoResumptionGeminiSession)
        assert realtime_api.RealtimeSession._build_connect_config(session).session_resumption is not None
        assert session._build_connect_config().session_resumption is None
    finally:
        await session.aclose()
