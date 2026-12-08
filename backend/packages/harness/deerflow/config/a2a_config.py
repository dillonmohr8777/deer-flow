"""Configuration for Agent-to-Agent (A2A) discovery card exposure."""

from pydantic import BaseModel, Field


class A2ASkillConfig(BaseModel):
    """Public capability advertised in the A2A agent card."""

    id: str = Field(description="Stable machine identifier for the skill")
    name: str = Field(description="Human-readable skill name")
    description: str = Field(default="", description="Short public description of what this skill does")
    tags: list[str] = Field(default_factory=list, description="Public discovery tags")


class A2AConfig(BaseModel):
    """Read-only A2A Agent Card configuration (disabled by default)."""

    enabled: bool = Field(default=False, description="Expose /.well-known/agent.json discovery card")
    name: str = Field(default="DeerFlow Agent", description="Public agent display name")
    description: str = Field(default="Persistent agent runtime with governed tools and isolated sandboxes.", description="Public agent summary")
    url: str = Field(default="", description="Canonical public base URL of this agent")
    version: str = Field(default="1.0.0", description="Published agent version")
    protocol_version: str = Field(default="0.2.0", description="A2A protocol version")
    streaming: bool = Field(default=True, description="Whether streaming responses are supported")
    push_notifications: bool = Field(default=False, description="Whether push notifications are supported")
    state_transition_history: bool = Field(default=True, description="Whether run state history is persisted")
    authentication_schemes: list[str] = Field(default_factory=lambda: ["Bearer"], description="Supported auth schemes")
    skills: list[A2ASkillConfig] = Field(default_factory=list, description="Public skills advertised in the card")


_a2a_config: A2AConfig | None = None


def get_a2a_config() -> A2AConfig:
    """Return active A2A config or disabled defaults."""
    global _a2a_config
    if _a2a_config is None:
        _a2a_config = A2AConfig()
    return _a2a_config


def load_a2a_config_from_dict(data: dict) -> A2AConfig:
    """Load A2A config from a dict (called during AppConfig loading)."""
    global _a2a_config
    _a2a_config = A2AConfig.model_validate(data)
    return _a2a_config


def reset_a2a_config() -> None:
    """Reset singleton cache for isolated tests."""
    global _a2a_config
    _a2a_config = None
