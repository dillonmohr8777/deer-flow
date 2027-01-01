"""Agent-to-browser calls over LiveKit participant RPC.

The agent holds no gateway credential. Every tool call becomes an RPC to the
person's own browser tab, which runs a fixed handler for each method against
the gateway with that person's existing session (``frontend/src/core/voice``).
The browser decides the client id, the endpoint and what is written; the agent
only supplies the spoken content. So the agent can never read or write more
than the person in the conversation already can.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any, Protocol

from livekit import rtc

logger = logging.getLogger("momo_voice.bridge")

# The full list. The browser registers handlers for exactly these names.
METHODS = frozenset(
    {
        "momo.get_engagement",
        "momo.record_kickoff_answer",
        "momo.get_report_summary",
        "momo.get_weekly_update_preview",
        "momo.request_human",
        "momo.end_call",
    }
)
# LiveKit RPC payloads are capped at 15 KiB; stay under it.
MAX_PAYLOAD_BYTES = 14_000


class RpcCaller(Protocol):
    async def perform_rpc(self, *, destination_identity: str, method: str, payload: str, response_timeout: float | None = None) -> str: ...


class BrowserBridge:
    def __init__(self, participant: Callable[[], RpcCaller], destination_identity: str, *, timeout: float = 8.0) -> None:
        # A getter, because the room's local participant exists only once the job has connected.
        self._participant = participant
        self._destination = destination_identity
        self._timeout = timeout

    async def call(self, method: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Call one browser method. Never raises for transport problems: returns ``{"ok": False, ...}``."""
        if method not in METHODS:
            raise ValueError(f"unknown bridge method {method!r}")
        body = json.dumps(payload or {}, separators=(",", ":"), ensure_ascii=False)
        if len(body.encode("utf-8")) > MAX_PAYLOAD_BYTES:
            return {"ok": False, "reason": "too_large"}
        try:
            raw = await self._participant().perform_rpc(destination_identity=self._destination, method=method, payload=body, response_timeout=self._timeout)
        except rtc.RpcError as exc:
            logger.info("bridge %s failed: rpc error %s", method, exc.code)
            return {"ok": False, "reason": "rpc_error", "code": exc.code}
        except TimeoutError:
            return {"ok": False, "reason": "timeout"}
        except Exception:  # noqa: BLE001 - a broken tab must not crash the voice session
            logger.exception("bridge %s failed", method)
            return {"ok": False, "reason": "unavailable"}
        try:
            data = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return {"ok": False, "reason": "bad_response"}
        if not isinstance(data, dict) or not isinstance(data.get("ok"), bool):
            return {"ok": False, "reason": "bad_response"}
        return data
