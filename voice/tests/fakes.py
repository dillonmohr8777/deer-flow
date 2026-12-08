"""Fakes for the voice tests. No network, no LiveKit server, no model provider."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from momo_voice.bridge import BrowserBridge
from momo_voice.session import SessionMeta

META = SessionMeta(conversation_id="c0ffee00c0ffee00c0ffee00c0ffee00", client_id="client-a", client_name="Synthetic Alpha", audience="client", user_identity="user-0123456789abcdef")


class FakeParticipant:
    """Stands in for ``rtc.LocalParticipant``; answers RPCs from a script."""

    def __init__(self, responder: Callable[[str, dict], Any] | None = None) -> None:
        self.calls: list[tuple[str, str, dict, float | None]] = []
        self._responder = responder or (lambda method, payload: {"ok": True})

    async def perform_rpc(self, *, destination_identity: str, method: str, payload: str, response_timeout: float | None = None) -> str:
        body = json.loads(payload)
        self.calls.append((destination_identity, method, body, response_timeout))
        result = self._responder(method, body)
        if isinstance(result, BaseException):
            raise result
        return result if isinstance(result, str) else json.dumps(result)


def bridge_with(responder: Callable[[str, dict], Any] | None = None) -> tuple[BrowserBridge, FakeParticipant]:
    participant = FakeParticipant(responder)
    return BrowserBridge(lambda: participant, META.user_identity, timeout=2.0), participant
