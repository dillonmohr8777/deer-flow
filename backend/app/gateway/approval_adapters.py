"""Execution adapters for approved actions. Nothing here runs before approval.

``execute_approved`` is the single door: the router calls it only for the
caller that won the pending->approved compare-and-set. Email and ad changes are
deliberate stubs (no live writes) that leave the row ``approved`` with
``detail.state == "ready_to_send"`` until a real integration is wired.
"""

from __future__ import annotations

import logging
from typing import Any

from app.gateway.buffer_publish_adapter import ACTION_TYPE as BUFFER_POST_ACTION_TYPE
from app.gateway.buffer_publish_adapter import BufferPublishAdapter
from app.gateway.composio_approval_adapter import ComposioAdapter
from app.gateway.gbp_publish_adapter import (
    GBP_HOURS_UPDATE_ACTION_TYPE,
    GBP_PHOTO_ACTION_TYPE,
    GBP_POST_ACTION_TYPE,
    GBP_QA_ANSWER_ACTION_TYPE,
    GBP_REVIEW_REPLY_ACTION_TYPE,
    GbpHoursUpdateAdapter,
    GbpPhotoPublishAdapter,
    GbpPostPublishAdapter,
    GbpQaAnswerAdapter,
    GbpReviewReplyAdapter,
)
from app.gateway.marketing_publish_adapters import (
    META_AD_CHANGE_ACTION_TYPE,
    SITE_PREVIEW_ACTION_TYPE,
    WORDPRESS_DRAFT_ACTION_TYPE,
    EmailPublishAdapter,
    GoogleAdsDraftAdapter,
    MetaAdsChangeAdapter,
    SitePreviewDeployAdapter,
    WordPressDraftAdapter,
)
from deerflow.approvals import ActionAdapter, AdapterOutcome

logger = logging.getLogger(__name__)


class SlackAdapter:
    """Post as the configured Slack bot via the IM channel service. No "sent using" footer is added."""

    async def execute(self, action: dict[str, Any]) -> AdapterOutcome:
        from app.channels.message_bus import OutboundMessage
        from app.channels.service import get_channel_service
        from app.channels.slack import SlackSendOutcomeUnknown

        service = get_channel_service()
        channel = service.get_channel("slack") if service is not None else None
        # SlackChannel.send() returns silently when it has no web client, so check first.
        if channel is None or getattr(channel, "_web_client", None) is None:
            return AdapterOutcome("failed", error="Slack is not configured on this Gateway")
        payload = action["payload"]
        thread_ts = payload.get("thread_ts")
        message = OutboundMessage(
            channel_name="slack",
            chat_id=action["target"],
            thread_id=action.get("thread_id") or "",
            text=payload["text"],
            thread_ts=thread_ts if isinstance(thread_ts, str) and thread_ts else None,
        )
        try:
            await channel.send(message)
        except SlackSendOutcomeUnknown:
            return AdapterOutcome("approved", message.metadata["slack_delivery"], error="outcome_unknown: reconcile Slack destination before retrying")
        except Exception as exc:
            logger.exception("Approved Slack action %s failed", action["id"])
            return AdapterOutcome("failed", error=f"Slack send failed: {type(exc).__name__}")
        return AdapterOutcome("executed", message.metadata.get("slack_delivery", {"channel": action["target"]}))


class ReadyToSendStub:
    """Marks the action ready; performs no external write."""

    def __init__(self, reason: str) -> None:
        self._reason = reason

    async def execute(self, action: dict[str, Any]) -> AdapterOutcome:
        return AdapterOutcome("approved", {"state": "ready_to_send", "note": self._reason})


ADAPTERS: dict[str, ActionAdapter] = {
    "slack_message": SlackAdapter(),
    "email": EmailPublishAdapter(),
    "ad_change": GoogleAdsDraftAdapter(),
    "other": ReadyToSendStub("Approved. No executor exists for this type; handle it manually."),
}


# Adapters contributed by extensions (see ``deerflow.approvals.register_action_type``). Startup-only.
_EXTENSION_ADAPTERS: dict[str, ActionAdapter] = {}


def register_adapter(action_type: str, adapter: ActionAdapter) -> None:
    _EXTENSION_ADAPTERS[action_type] = adapter


register_adapter("composio_tool_call", ComposioAdapter())
BUFFER_ADAPTER = BufferPublishAdapter()
register_adapter(BUFFER_POST_ACTION_TYPE, BUFFER_ADAPTER)
register_adapter(GBP_POST_ACTION_TYPE, GbpPostPublishAdapter())
register_adapter(GBP_REVIEW_REPLY_ACTION_TYPE, GbpReviewReplyAdapter())
register_adapter(GBP_PHOTO_ACTION_TYPE, GbpPhotoPublishAdapter())
register_adapter(GBP_QA_ANSWER_ACTION_TYPE, GbpQaAnswerAdapter())
register_adapter(GBP_HOURS_UPDATE_ACTION_TYPE, GbpHoursUpdateAdapter())
register_adapter(META_AD_CHANGE_ACTION_TYPE, MetaAdsChangeAdapter())
register_adapter(SITE_PREVIEW_ACTION_TYPE, SitePreviewDeployAdapter())
register_adapter(WORDPRESS_DRAFT_ACTION_TYPE, WordPressDraftAdapter())


async def execute_approved(action: dict[str, Any]) -> AdapterOutcome:
    from deerflow.approvals.autonomy import is_kill_switch_active
    from deerflow.runtime.user_context import resolve_organization_id

    ws_id = str(action.get("organization_id") or action.get("workspace_id") or resolve_organization_id() or "").strip()
    if ws_id and is_kill_switch_active(ws_id):
        return AdapterOutcome(
            "failed",
            {
                "state": "kill_switch_active",
                "action_id": str(action.get("id") or ""),
                "workspace_id": ws_id,
            },
            error="Workspace emergency kill switch is active; all outbound executions are halted.",
        )
    adapter = ADAPTERS.get(action["action_type"]) or _EXTENSION_ADAPTERS.get(action["action_type"])
    if adapter is None:
        return AdapterOutcome("failed", error=f"No adapter for {action['action_type']!r}")
    try:
        return await adapter.execute(action)
    except Exception as exc:
        logger.exception("Adapter crashed for approved action %s", action["id"])
        return AdapterOutcome("failed", error=f"Adapter error: {type(exc).__name__}")
