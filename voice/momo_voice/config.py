"""Worker settings, read from environment variables only.

Nothing secret lives here. Provider credentials are read by the provider SDKs
themselves (``GOOGLE_APPLICATION_CREDENTIALS`` for Vertex AI, ``OPENAI_API_KEY``
for OpenAI) and LiveKit credentials by the LiveKit Agents CLI
(``LIVEKIT_URL``, ``LIVEKIT_API_KEY``, ``LIVEKIT_API_SECRET``).
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

Provider = Literal["gemini", "openai"]
PROVIDERS: tuple[Provider, ...] = ("gemini", "openai")

DEFAULT_AGENT_NAME = "momo-voice"
DEFAULT_GEMINI_MODEL = "gemini-3.8-live"
DEFAULT_GEMINI_LOCATION = "us-central1"
DEFAULT_GEMINI_VOICE = "Puck"
DEFAULT_OPENAI_MODEL = "gpt-realtime-2.1-mini"
DEFAULT_OPENAI_VOICE = "marin"
DEFAULT_RPC_TIMEOUT_SECONDS = 8.0
DEFAULT_MAX_MINUTES = 30

_AGENT_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class ConfigError(ValueError):
    """The worker cannot start with these settings."""


@dataclass(frozen=True)
class VoiceWorkerConfig:
    provider: Provider = "gemini"
    agent_name: str = DEFAULT_AGENT_NAME
    gemini_model: str = DEFAULT_GEMINI_MODEL
    gemini_project: str = ""
    gemini_location: str = DEFAULT_GEMINI_LOCATION
    gemini_voice: str = DEFAULT_GEMINI_VOICE
    openai_model: str = DEFAULT_OPENAI_MODEL
    openai_voice: str = DEFAULT_OPENAI_VOICE
    rpc_timeout_seconds: float = DEFAULT_RPC_TIMEOUT_SECONDS
    max_minutes: int = DEFAULT_MAX_MINUTES

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> VoiceWorkerConfig:
        env = os.environ if env is None else env

        def read(name: str, default: str) -> str:
            value = (env.get(name) or "").strip()
            return value or default

        provider = read("VOICE_PROVIDER", "gemini").lower()
        if provider not in PROVIDERS:
            raise ConfigError(f"VOICE_PROVIDER must be one of {', '.join(PROVIDERS)}")
        agent_name = read("VOICE_AGENT_NAME", DEFAULT_AGENT_NAME)
        if not _AGENT_NAME.match(agent_name):
            raise ConfigError("VOICE_AGENT_NAME may only use letters, digits, '-' and '_'")
        try:
            timeout = float(read("VOICE_RPC_TIMEOUT_SECONDS", str(DEFAULT_RPC_TIMEOUT_SECONDS)))
        except ValueError as exc:
            raise ConfigError("VOICE_RPC_TIMEOUT_SECONDS must be a number") from exc
        if not 1.0 <= timeout <= 30.0:
            raise ConfigError("VOICE_RPC_TIMEOUT_SECONDS must be between 1 and 30")
        try:
            max_minutes = int(read("VOICE_MAX_MINUTES", str(DEFAULT_MAX_MINUTES)))
        except ValueError as exc:
            raise ConfigError("VOICE_MAX_MINUTES must be a whole number") from exc
        if not 1 <= max_minutes <= 120:
            raise ConfigError("VOICE_MAX_MINUTES must be between 1 and 120")
        return cls(
            provider=provider,  # type: ignore[arg-type]
            agent_name=agent_name,
            gemini_model=read("VOICE_GEMINI_MODEL", DEFAULT_GEMINI_MODEL),
            gemini_project=read("GOOGLE_CLOUD_PROJECT", ""),
            gemini_location=read("GOOGLE_CLOUD_LOCATION", DEFAULT_GEMINI_LOCATION),
            gemini_voice=read("VOICE_GEMINI_VOICE", DEFAULT_GEMINI_VOICE),
            openai_model=read("VOICE_OPENAI_MODEL", DEFAULT_OPENAI_MODEL),
            openai_voice=read("VOICE_OPENAI_VOICE", DEFAULT_OPENAI_VOICE),
            rpc_timeout_seconds=timeout,
            max_minutes=max_minutes,
        )
