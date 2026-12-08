"""Read-only Agent-to-Agent (A2A) discovery router (/.well-known/agent.json)."""

from fastapi import APIRouter, HTTPException

from deerflow.config.app_config import get_app_config

router = APIRouter(tags=["a2a"])


@router.get("/.well-known/agent.json")
async def get_agent_card() -> dict:
    """Return the public A2A Agent Card when a2a.enabled is true; otherwise 404."""
    cfg = get_app_config().a2a
    if not cfg.enabled:
        raise HTTPException(status_code=404, detail="A2A discovery is disabled")
    return {
        "name": cfg.name,
        "description": cfg.description,
        "url": cfg.url,
        "version": cfg.version,
        "protocolVersion": cfg.protocol_version,
        "capabilities": {
            "streaming": cfg.streaming,
            "pushNotifications": cfg.push_notifications,
            "stateTransitionHistory": cfg.state_transition_history,
        },
        "authentication": {
            "schemes": list(cfg.authentication_schemes),
        },
        "defaultInputModes": ["text/plain", "application/json"],
        "defaultOutputModes": ["text/plain", "application/json"],
        "skills": [s.model_dump() for s in cfg.skills],
    }
