"""Realtime model adapters: Gemini Live on Vertex AI (default) or OpenAI Realtime.

Pick with ``VOICE_PROVIDER=gemini|openai``. Both are speech-to-speech models
driven by the same ``AgentSession``; only the model object differs.

Gemini session resumption is switched off. ``livekit-plugins-google`` 1.9.1
always sends ``SessionResumptionConfig`` when it opens a Live session, which
asks Vertex AI to keep session state so a dropped socket can resume. The
subclasses below remove that field from the connect config, so nothing is
kept server-side for resumption. A dropped connection starts a fresh model
session instead (the plugin replays the chat context it holds in memory).
The plugin version is pinned in ``pyproject.toml`` because this override
depends on its private ``_build_connect_config``; ``tests/test_providers.py``
fails if a plugin upgrade changes that.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from livekit.plugins.google.realtime.realtime_api import RealtimeModel as _GeminiRealtimeModel
from livekit.plugins.google.realtime.realtime_api import RealtimeSession as _GeminiRealtimeSession
from livekit.plugins.openai.realtime import RealtimeModel as _OpenAIRealtimeModel

from .config import ConfigError, VoiceWorkerConfig
from .session import SessionMeta


class ProviderNotAllowed(ConfigError):
    """This conversation may not use the configured provider."""


def ensure_provider_allowed(config: VoiceWorkerConfig, meta: SessionMeta) -> None:
    """Keep client audio on the zero-retention path.

    Client conversations run on Gemini on Vertex AI with session resumption off.
    ``VOICE_PROVIDER=openai`` is refused for the client audience unless the
    gateway's ``voice.allow_openai_for_clients`` is true (carried in the signed
    token metadata). Staff conversations are not restricted.
    """
    if meta.no_phi:
        raise ProviderNotAllowed("Voice conversations are not allowed for no-PHI clients or workspaces")
    if config.provider == "openai" and meta.audience == "client" and not meta.allow_openai_for_clients:
        raise ProviderNotAllowed("OpenAI Realtime is not allowed for client conversations (voice.allow_openai_for_clients is false)")


class NoResumptionGeminiSession(_GeminiRealtimeSession):
    """Gemini Live session that never asks the server to keep resumable state."""

    def _build_connect_config(self):  # noqa: ANN202 - plugin's own return type
        conf = super()._build_connect_config()
        conf.session_resumption = None
        return conf


class NoResumptionGeminiModel(_GeminiRealtimeModel):
    """Gemini realtime model whose sessions have resumption off."""

    def session(self, *, turn_detection_disabled: bool = False) -> NoResumptionGeminiSession:
        sess = NoResumptionGeminiSession(self)
        self._sessions.add(sess)
        return sess


def build_realtime_model(
    config: VoiceWorkerConfig,
    *,
    gemini_factory: Callable[..., Any] = NoResumptionGeminiModel,
    openai_factory: Callable[..., Any] = _OpenAIRealtimeModel,
) -> Any:
    """Return the realtime model for ``config.provider``. Factories are injectable for tests."""
    if config.provider == "gemini":
        if not config.gemini_project:
            raise ConfigError("GOOGLE_CLOUD_PROJECT is required for Gemini Live on Vertex AI")
        # Vertex AI only: client conversations never go to the consumer Gemini API.
        return gemini_factory(
            model=config.gemini_model,
            vertexai=True,
            project=config.gemini_project,
            location=config.gemini_location,
            voice=config.gemini_voice,
        )
    if config.provider == "openai":
        return openai_factory(model=config.openai_model, voice=config.openai_voice)
    raise ConfigError(f"unknown provider {config.provider!r}")
