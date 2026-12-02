"""Subagent configuration definitions."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from deerflow.config.app_config import AppConfig


@dataclass
class SubagentConfig:
    """Configuration for a subagent.

    Attributes:
        name: Unique identifier for the subagent.
        description: When Claude should delegate to this subagent.
        system_prompt: The system prompt that guides the subagent's behavior.
        tools: Optional list of tool names to allow. If None, inherits all tools.
        disallowed_tools: Optional list of tool names to deny.
        skills: Optional list of skill names to make discoverable and activatable.
                If None, all enabled skills are available. If empty, skills are
                disabled for this subagent. Skill bodies and their allowed-tools
                policies take effect only after activation/loading at runtime.
        model: Model to use - 'inherit' uses parent's model.
        max_turns: Maximum agent turns — model call plus the tools it runs —
            before stopping. Built-in agents use the value set here
            (general-purpose=150, bash=60) unless the global
            ``subagents.max_turns`` is set. ``turn_budget.py`` converts this
            into the LangGraph ``recursion_limit`` that buys that many turns
            through the assembled middleware chain; it is not passed through as
            a super-step count.
        timeout_seconds: Bare fallback execution-time cap. For built-in agents the
            effective limit is the global ``subagents.timeout_seconds`` (default
            1800 = 30 min), layered on by the registry; this 900 only applies
            when no differing global value exists.
    """

    name: str
    description: str
    system_prompt: str | None = None
    tools: list[str] | None = None
    disallowed_tools: list[str] | None = field(default_factory=lambda: ["task"])
    skills: list[str] | None = None
    model: str = "inherit"
    max_turns: int = 50
    timeout_seconds: int = 900


def _default_model_name(app_config: "AppConfig") -> str:
    if not app_config.models:
        raise ValueError("No chat models are configured. Please configure at least one model in config.yaml.")
    return app_config.models[0].name


def resolve_subagent_model_name(
    config: SubagentConfig,
    parent_model: str | None,
    *,
    app_config: "AppConfig | None" = None,
    authz_context: Mapping[str, Any] | None = None,
) -> str:
    """Resolve the configured or inherited model, enforcing the caller's model policy at dispatch."""
    name = parent_model if config.model == "inherit" else config.model
    if name is None or authz_context is not None:
        if app_config is None:
            from deerflow.config import get_app_config

            app_config = get_app_config()
        if name is None:
            name = _default_model_name(app_config)
        if authz_context is not None and getattr(getattr(app_config, "authorization", None), "enabled", False) is True:
            # Lazy import: agent assembly imports the subagent registry.
            from deerflow.agents.lead_agent.agent import _authorize_model_name

            name = _authorize_model_name(name, context=authz_context, app_config=app_config)
    return name
