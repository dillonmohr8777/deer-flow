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
    return SessionMeta(client_name=name, audience=audience, **fields)
