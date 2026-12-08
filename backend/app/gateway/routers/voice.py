"""Talk to Momo: LiveKit room join tokens for the browser voice panel.

``POST /api/voice/session`` mints the join token. It is off (404) unless
``config.yaml -> voice.enabled`` is true. When on, an authenticated person who
can see the client in the portal roster (a client contact for their own
client, or staff with access to that client) gets a short-lived LiveKit join
token for a fresh room. The token also dispatches the ``voice/`` worker into
that room, so every conversation is its own room and agent session.

``GET /api/voice/session`` only says whether voice is on (``{"enabled": bool}``)
so the panel can stay hidden while it is off. It returns no token and no data.

What the token does not carry: no gateway credential. The voice agent's tools
run in the caller's browser through LiveKit participant RPC, using the
caller's existing session, so the agent can never reach more than the person
talking to it already can. See ``voice/README.md``.

The LiveKit API key and secret are read from environment variables named in
config (``LIVEKIT_API_KEY`` / ``LIVEKIT_API_SECRET`` by default), never from
config.yaml. Tokens are signed with the backend's existing ``pyjwt``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
import uuid
from collections import deque
from datetime import UTC, datetime
from typing import Any

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select

from app.gateway.deps import get_config, record_audit_event
from app.gateway.no_phi import configured_no_phi_slugs, organization_is_no_phi
from app.gateway.routers import client_portal
from deerflow.persistence.clients.model import ClientRow
from deerflow.persistence.organizations.model import OrganizationRow

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/voice", tags=["voice"])

# Said by the agent first and shown in the panel before the microphone opens.
CONSENT_LINE = "Hi, I'm Momo, an AI assistant. This conversation is transcribed so your account manager can review it, and the audio is not recorded."
TOKEN_SCHEMA = "momo_voice.v1"
MAX_CLIENT_NAME = 120


class VoiceConfig(BaseModel):
    """``voice:`` block of config.yaml. Anything invalid means voice stays off."""

    model_config = ConfigDict(extra="ignore")

    enabled: bool = False
    livekit_url: str = Field(default="", max_length=512)
    agent_name: str = Field(default="momo-voice", min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    token_ttl_seconds: int = Field(default=600, ge=60, le=3600)
    api_key_env: str = Field(default="LIVEKIT_API_KEY", min_length=1, max_length=64)
    api_secret_env: str = Field(default="LIVEKIT_API_SECRET", min_length=1, max_length=64)
    # Per-person cap on minting join tokens (each one starts a billed model session).
    session_limit: int = Field(default=6, ge=1, le=100)
    session_limit_window_seconds: int = Field(default=600, ge=60, le=3600)
    # Client conversations stay on the zero-retention provider path (Gemini on
    # Vertex AI, session resumption off). The worker refuses VOICE_PROVIDER=openai
    # for the client audience unless this is true; the flag travels in the signed
    # token metadata so the gateway config is the one place that decides.
    allow_openai_for_clients: bool = False


def voice_settings(config: Any) -> VoiceConfig:
    raw = getattr(config, "voice", None)
    if isinstance(raw, VoiceConfig):
        return raw
    if hasattr(raw, "model_dump"):
        raw = raw.model_dump()
    if not isinstance(raw, dict):
        return VoiceConfig()
    try:
        return VoiceConfig.model_validate(raw)
    except ValidationError:
        logger.warning("voice config is invalid; voice stays disabled")
        return VoiceConfig()


# In-memory, per gateway process, like the login limiter in ``auth.py``: a
# restart or a second replica resets the count, which only loosens the cap.
_mint_times: dict[str, deque[float]] = {}
_mint_lock = threading.Lock()


def _now() -> float:
    return time.monotonic()


def reset_session_limits() -> None:
    with _mint_lock:
        _mint_times.clear()


def _claim_session_slot(actor: str, limit: int, window_seconds: int) -> int:
    """Record one mint for *actor*, or return the seconds until a slot frees up (0 means recorded)."""
    now = _now()
    with _mint_lock:
        # Drop actors whose newest mint is outside the window so the map cannot grow without bound.
        for key in [k for k, times in _mint_times.items() if not times or now - times[-1] >= window_seconds]:
            del _mint_times[key]
        times = _mint_times.setdefault(actor, deque())
        while times and now - times[0] >= window_seconds:
            times.popleft()
        if len(times) >= limit:
            return max(1, int(window_seconds - (now - times[0])) + 1)
        times.append(now)
        return 0


class VoiceSessionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: str = Field(min_length=1, max_length=64)


def mint_join_token(*, api_key: str, api_secret: str, identity: str, room: str, ttl_seconds: int, agent_name: str, metadata: dict, now: int | None = None) -> str:
    """LiveKit access token (HS256) in the claim layout of LiveKit's own ``AccessToken``.

    Join grant for exactly one room, microphone only, data channel on (for RPC
    and transcripts). ``roomConfig.agents`` dispatches the named worker when
    the room is first created, which is why every conversation gets a new room.
    """
    issued = int(time.time()) if now is None else now
    claims = {
        "iss": api_key,
        "sub": identity,
        "nbf": issued,
        "exp": issued + ttl_seconds,
        "video": {
            "roomJoin": True,
            "room": room,
            "canPublish": True,
            "canSubscribe": True,
            "canPublishData": True,
            "canPublishSources": ["microphone"],
        },
        "roomConfig": {
            "emptyTimeout": 60,
            "departureTimeout": 20,
            "agents": [{"agentName": agent_name, "metadata": json.dumps(metadata, separators=(",", ":"))}],
        },
    }
    return jwt.encode(claims, api_secret, algorithm="HS256")


@router.get("/session")
async def voice_status(response: Response, config=Depends(get_config)) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return {"enabled": voice_settings(config).enabled}


async def _voice_client_is_no_phi(org: str, client_id: str, config: Any) -> bool:
    """Fail-closed no-PHI check for voice sessions: workspace, client row, or bound customer workspace."""
    if await organization_is_no_phi(org, config):
        return True
    slugs = configured_no_phi_slugs(config)
    async with client_portal._sf()() as session:
        org_row = (
            await session.execute(
                select(OrganizationRow.slug, OrganizationRow.no_phi, ClientRow.no_phi)
                .outerjoin(ClientRow, ClientRow.id == OrganizationRow.customer_client_id)
                .where(OrganizationRow.id == org)
            )
        ).first()
        if org_row is None:
            return True
        org_slug, org_flag, bound_client_flag = org_row
        if bool(org_flag) or bool(bound_client_flag) or str(org_slug or "").strip().lower() in slugs:
            return True
        client_flag = await session.scalar(select(ClientRow.no_phi).where(ClientRow.id == client_id))
        if client_flag is None or bool(client_flag):
            return True
        bound_orgs = (
            await session.execute(
                select(OrganizationRow.no_phi, OrganizationRow.slug).where(
                    OrganizationRow.customer_client_id == client_id,
                    OrganizationRow.status == "active",
                )
            )
        ).all()
    return any(bool(bound_flag) or str(slug or "").strip().lower() in slugs for bound_flag, slug in bound_orgs)


@router.post("/session")
async def create_voice_session(body: VoiceSessionBody, request: Request, response: Response, config=Depends(get_config)) -> dict:
    response.headers["Cache-Control"] = "no-store"
    settings = voice_settings(config)
    if not settings.enabled:
        raise HTTPException(404, "Not found")
    # Same admission as the portal roster: client contacts see their own
    # client, staff see the clients they may work on. Anything else is 404.
    actor, org, admin, external = await client_portal._identity(request)
    clients = await client_portal._client_ids(actor, org, admin, external)
    if body.client_id not in clients:
        raise HTTPException(404, "Client not found")
    if await _voice_client_is_no_phi(org, body.client_id, config):
        raise HTTPException(404, "Client not found")
    api_key = os.environ.get(settings.api_key_env, "")
    api_secret = os.environ.get(settings.api_secret_env, "")
    if not settings.livekit_url or not api_key or not api_secret:
        raise HTTPException(503, "Voice is not configured on this server")

    retry_after = _claim_session_slot(actor, settings.session_limit, settings.session_limit_window_seconds)
    if retry_after:
        raise HTTPException(429, "Too many voice conversations started. Try again later.", headers={"Retry-After": str(retry_after), "Cache-Control": "no-store"})

    conversation_id = uuid.uuid4().hex
    room = f"momo-voice-{conversation_id}"
    # Pseudonymous: LiveKit (and its logs) never see the account id.
    identity = "user-" + hashlib.sha256(f"{actor}:{conversation_id}".encode()).hexdigest()[:16]
    audience = "client" if external else "staff"
    metadata = {
        "schema": TOKEN_SCHEMA,
        "conversation_id": conversation_id,
        "client_id": body.client_id,
        "client_name": str(clients[body.client_id] or "")[:MAX_CLIENT_NAME],
        "audience": audience,
        "user_identity": identity,
        "allow_openai_for_clients": settings.allow_openai_for_clients,
        "no_phi": False,
    }
    issued = int(time.time())
    token = mint_join_token(api_key=api_key, api_secret=api_secret, identity=identity, room=room, ttl_seconds=settings.token_ttl_seconds, agent_name=settings.agent_name, metadata=metadata, now=issued)
    await record_audit_event(
        request,
        action="voice.session_created",
        outcome="success",
        actor_user_id=actor,
        organization_id=org,
        target_type="client",
        target_id=body.client_id,
        details={"conversation_id": conversation_id, "audience": audience, "ttl_seconds": settings.token_ttl_seconds},
    )
    return {
        "url": settings.livekit_url,
        "token": token,
        "room": room,
        "identity": identity,
        "conversation_id": conversation_id,
        "client_id": body.client_id,
        "audience": audience,
        "expires_at": datetime.fromtimestamp(issued + settings.token_ttl_seconds, UTC).isoformat(),
        "consent": CONSENT_LINE,
    }
