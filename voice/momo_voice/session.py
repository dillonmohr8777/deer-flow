"""Job metadata minted by the gateway (``POST /api/voice/session``)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Literal

SCHEMA = "momo_voice.v1"
_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
MAX_CLIENT_NAME = 120


@dataclass(frozen=True)
class SessionMeta:
    conversation_id: str
    client_id: str
    client_name: str
    audience: Literal["client", "staff"]
    user_identity: str
    # Copied from the gateway's ``voice.allow_openai_for_clients``. Missing or
    # not a real boolean means False, so an old or odd token never opens OpenAI.
    allow_openai_for_clients: bool = False
    # Set by the gateway no-PHI check. A True value (or non-boolean value) is
    # refused before any realtime model connection is opened.
    no_phi: bool = False


def parse_metadata(raw: str | None) -> SessionMeta:
    """Validate the dispatch metadata. Anything unexpected raises ``ValueError``."""
    try:
        data = json.loads(raw or "")
    except json.JSONDecodeError as exc:
        raise ValueError("metadata is not JSON") from exc
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise ValueError("metadata schema mismatch")
    fields = {}
    for key in ("conversation_id", "client_id", "user_identity"):
        value = data.get(key)
        if not isinstance(value, str) or not _ID.match(value):
            raise ValueError(f"metadata {key} is invalid")
        fields[key] = value
    audience = data.get("audience")
    if audience not in ("client", "staff"):
        raise ValueError("metadata audience is invalid")
    name = data.get("client_name")
    name = name.strip()[:MAX_CLIENT_NAME] if isinstance(name, str) else ""
    allow_openai = data.get("allow_openai_for_clients") is True
    raw_no_phi = data.get("no_phi", False)
    if not isinstance(raw_no_phi, bool):
        raise ValueError("metadata no_phi is invalid")
    return SessionMeta(client_name=name, audience=audience, allow_openai_for_clients=allow_openai, no_phi=raw_no_phi, **fields)
