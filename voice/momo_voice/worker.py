"""LiveKit Agents worker: one Momo voice session per conversation room.

The worker registers with LiveKit under ``VOICE_AGENT_NAME`` and stays
registered. The gateway's join token dispatches it into each new room
(``roomConfig.agents``), so every conversation is its own room, job and
``AgentSession``. Audio is never recorded (``record=False``); the browser
keeps the text transcript and saves it as a draft for the account manager.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from livekit.agents import Agent, AgentServer, AgentSession, JobContext, JobRequest, RunContext, function_tool, room_io

from .bridge import BrowserBridge
from .config import VoiceWorkerConfig
from .persona import build_instructions, opening_instructions
from .providers import ProviderNotAllowed, build_realtime_model, ensure_provider_allowed
from .session import SessionMeta, parse_metadata
from .tools import MomoTools

logger = logging.getLogger("momo_voice")


class MomoVoiceAgent(Agent):
    def __init__(self, meta: SessionMeta, tools: MomoTools, llm: Any = None) -> None:
        super().__init__(instructions=build_instructions(meta), llm=llm)
        self._momo = tools

    async def on_enter(self) -> None:
        # The consent line is the first thing said, before any question.
        self.session.generate_reply(instructions=opening_instructions())

    @function_tool
    async def get_engagement(self, context: RunContext) -> str:
        """Load this client's kickoff questions (and the engagement objective when available). Call before asking kickoff questions."""
        return await self._momo.get_engagement()

    @function_tool
    async def record_kickoff_answer(self, context: RunContext, question: str, answer: str) -> str:
        """Record the person's answer to one kickoff question in the draft note for the account manager. Nothing is sent.

        Args:
            question: The kickoff question that was asked.
            answer: A faithful, short version of the person's answer, in their words where possible.
        """
        return await self._momo.record_kickoff_answer(question, answer)

    @function_tool
    async def get_report_summary(self, context: RunContext) -> str:
        """Read the latest report summary for this client, if one is available to this person."""
        return await self._momo.get_report_summary()

    @function_tool
    async def get_weekly_update_preview(self, context: RunContext, week: int) -> str:
        """Read a preview of the weekly update draft for one week of the engagement (team members only).

        Args:
            week: Engagement week number, 1 or more.
        """
        return await self._momo.get_weekly_update_preview(week)

    @function_tool
    async def request_human(self, context: RunContext, reason: str) -> str:
        """Ask the account manager to reach out. Creates a request in their inbox; sends nothing to anyone.

        Args:
            reason: One or two sentences on what the person needs.
        """
        return await self._momo.request_human(reason)

    @function_tool
    async def end_call(self, context: RunContext, summary: str, consent_declined: bool = False) -> str:
        """End the conversation after saying goodbye. The browser saves the transcript as a draft note.

        Args:
            summary: Two or three sentences summarizing what was discussed and any open items.
            consent_declined: True only if the person declined the AI and transcription notice.
        """
        return await self._momo.end_call(summary, consent_declined)


def build_agent(meta: SessionMeta, bridge: BrowserBridge, llm: Any) -> MomoVoiceAgent:
    return MomoVoiceAgent(meta, MomoTools(bridge, meta), llm=llm)


async def run_conversation(
    ctx: JobContext,
    config: VoiceWorkerConfig,
    *,
    model_factory: Callable[[VoiceWorkerConfig], Any] = build_realtime_model,
    session_factory: Callable[[], Any] = AgentSession,
) -> Any:
    meta = parse_metadata(ctx.job.metadata)
    ensure_provider_allowed(config, meta)  # before any model object (or provider connection) exists
    bridge = BrowserBridge(lambda: ctx.room.local_participant, meta.user_identity, timeout=config.rpc_timeout_seconds)
    agent = build_agent(meta, bridge, model_factory(config))
    session = session_factory()

    # Hard cap on conversation length (cost guard). The browser saves the
    # transcript when the room closes.
    timer = asyncio.get_running_loop().call_later(config.max_minutes * 60, lambda: ctx.shutdown(reason="max_duration"))

    async def _cancel_timer() -> None:
        timer.cancel()

    ctx.add_shutdown_callback(_cancel_timer)
    await session.start(
        agent,
        room=ctx.room,
        # Listen only to the person the token was minted for; close the room when they leave.
        room_options=room_io.RoomOptions(participant_identity=meta.user_identity, close_on_disconnect=True, delete_room_on_close=True),
        # No audio, transcript or trace recording on the LiveKit side, whatever the server default is.
        record=False,
    )
    logger.info("voice session started", extra={"conversation_id": meta.conversation_id, "audience": meta.audience})
    return session


async def screen_request(request: JobRequest, config: VoiceWorkerConfig) -> None:
    """Accept a dispatch only when its metadata is valid and the provider is allowed for that audience."""
    try:
        meta = parse_metadata(request.job.metadata)
    except ValueError:
        logger.warning("rejecting a voice job with invalid metadata")
        await request.reject()
        return
    try:
        ensure_provider_allowed(config, meta)
    except ProviderNotAllowed:
        logger.warning("rejecting a client voice job: the configured provider is not allowed for clients")
        await request.reject()
        return
    await request.accept(name="Momo")


def create_server(config: VoiceWorkerConfig) -> AgentServer:
    server = AgentServer()

    async def on_request(request: JobRequest) -> None:
        await screen_request(request, config)

    @server.rtc_session(agent_name=config.agent_name, on_request=on_request)
    async def entrypoint(ctx: JobContext) -> None:
        await run_conversation(ctx, config)

    return server
