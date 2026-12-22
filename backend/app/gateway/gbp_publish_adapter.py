"""Approvals-gated Google Business Profile publish adapters (`gbp_post` & `gbp_review_reply`).

Nothing here mutates Google Business Profile before an active workspace
owner/admin wins the ``pending -> approved`` CAS in the web Approvals inbox.

Safety switches (evaluated on every execution):
1. ``GBP_ALLOWED_LOCATION_NAMES``: optional comma-separated allowlist of
   ``accounts/<id>/locations/<id>`` resource names. Unlisted locations fail
   closed in both dry-run and live modes.
2. ``GBP_WORKSPACE_LOCATIONS``: JSON map ``{workspace_id: [location_names]}``.
   When configured, unlisted workspace/location pairs fail closed in dry-run and
   live modes. Live publishing ALWAYS requires an explicit workspace binding.
3. ``GBP_DRY_RUN`` (env) or ``payload.dry_run=True``: validates and returns a
   dry-run receipt with ``status="approved"`` and ``state="dry_run"`` with zero
   HTTP requests. Operator-set ``GBP_DRY_RUN=true`` cannot be disabled by a payload.
4. OAuth credentials (``GBP_OAUTH_CLIENT_ID``, ``GBP_OAUTH_CLIENT_SECRET``,
   ``GBP_REFRESH_TOKEN``): required for live publishing; missing fails closed
   with zero network calls.
5. Pre-transport durable claim (`PendingActionRepository.claim_gbp_execution`)
   fences live writes to at-most-once delivery; ambiguous/timeout/5xx transport
   outcomes settle as ``approved`` with ``state="outcome_unknown"``.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from deerflow.approvals import AdapterOutcome, InvalidPayloadError
from deerflow.integrations.gbp import (
    GBP_HOURS_UPDATE_ACTION_TYPE,
    GBP_PHOTO_ACTION_TYPE,
    GBP_POST_ACTION_TYPE,
    GBP_QA_ANSWER_ACTION_TYPE,
    GBP_REVIEW_REPLY_ACTION_TYPE,
    GbpAPIError,
    GbpAuthError,
    GbpClient,
    GbpNetworkError,
    GbpNotConfiguredError,
    GbpOutcomeUnknownError,
    GbpRateLimitError,
    build_gbp_hours_update_request,
    build_gbp_photo_request,
    build_gbp_post_request,
    build_gbp_qa_answer_request,
    build_gbp_review_reply_request,
    env_gbp_dry_run_enabled,
    parse_allowed_location_names,
    parse_workspace_location_map,
    sanitize_gbp_receipt_value,
    scrub_gbp_secret,
)

logger = logging.getLogger(__name__)


class _BaseGbpAdapter:
    action_type: str = ""

    def __init__(
        self,
        *,
        client_factory: Callable[[], GbpClient] | None = None,
        env_getter: Callable[[], Mapping[str, str]] | None = None,
        dry_run: bool | None = None,
        claim_execution: Callable[[str, str, str | None], Awaitable[dict[str, Any] | None]] | None = None,
    ) -> None:
        self._client_factory = client_factory
        self._env_getter = env_getter
        self._dry_run_override = dry_run
        self._claim_execution = claim_execution

    def _env(self) -> Mapping[str, str]:
        return os.environ if self._env_getter is None else self._env_getter()

    def _client(self, env: Mapping[str, str]) -> GbpClient:
        if self._client_factory is not None:
            return self._client_factory()
        return GbpClient(env=env)

    async def _claim_live_execution(self, action_id: str, user_id: str | None) -> dict[str, Any] | None:
        if self._claim_execution is not None:
            return await self._claim_execution(action_id, self.action_type, user_id)
        from deerflow.persistence.approvals import PendingActionRepository
        from deerflow.persistence.engine import get_session_factory

        factory = get_session_factory()
        if factory is None:
            raise RuntimeError("PendingActionRepository session factory is unavailable")
        repo = PendingActionRepository(factory)
        return await repo.claim_gbp_execution(action_id, action_type=self.action_type)

    def _check_policy_gates(
        self,
        *,
        action_id: str,
        workspace_id: str,
        location_name: str,
        payload_dry_run: bool,
        env: Mapping[str, str],
        client: GbpClient,
    ) -> tuple[bool, AdapterOutcome | None]:
        secrets = client.secrets_for_scrubbing
        safe_loc = str(sanitize_gbp_receipt_value(location_name, secrets_to_mask=secrets))
        safe_ws = str(sanitize_gbp_receipt_value(workspace_id, secrets_to_mask=secrets))
        try:
            allowed_locations = parse_allowed_location_names(env)
            workspace_locations = parse_workspace_location_map(env)
        except InvalidPayloadError as exc:
            err = scrub_gbp_secret(str(exc), secrets)
            return False, AdapterOutcome(
                "failed",
                {
                    "provider": "gbp",
                    "state": "invalid_workspace_binding",
                    "action_id": action_id,
                    "location_name": safe_loc,
                    "timestamp_utc": datetime.now(UTC).isoformat(),
                },
                error=err,
            )

        if allowed_locations is not None and location_name not in allowed_locations:
            err = f"GBP location {safe_loc!r} is not in GBP_ALLOWED_LOCATION_NAMES"
            return False, AdapterOutcome(
                "failed",
                {
                    "provider": "gbp",
                    "state": "location_not_allowed",
                    "action_id": action_id,
                    "location_name": safe_loc,
                    "timestamp_utc": datetime.now(UTC).isoformat(),
                },
                error=err,
            )

        if workspace_locations is not None:
            ws_allowed = workspace_locations.get(workspace_id) if workspace_id else None
            if not ws_allowed or location_name not in ws_allowed:
                err = f"GBP location {safe_loc!r} is not bound to workspace {safe_ws or '<unset>'!r}"
                return False, AdapterOutcome(
                    "failed",
                    {
                        "provider": "gbp",
                        "state": "workspace_location_not_allowed",
                        "action_id": action_id,
                        "location_name": safe_loc,
                        "timestamp_utc": datetime.now(UTC).isoformat(),
                    },
                    error=err,
                )

        is_dry_run = bool(self._dry_run_override) or env_gbp_dry_run_enabled(env) or payload_dry_run
        if is_dry_run:
            return True, None

        if not client.is_configured:
            err = "GBP OAuth credentials are not configured; refusing to write to Google Business Profile"
            return False, AdapterOutcome(
                "failed",
                {
                    "provider": "gbp",
                    "state": "unconfigured",
                    "action_id": action_id,
                    "location_name": safe_loc,
                    "dry_run": False,
                    "configured": False,
                    "timestamp_utc": datetime.now(UTC).isoformat(),
                },
                error=err,
            )

        if not workspace_id:
            return False, AdapterOutcome(
                "failed",
                {
                    "provider": "gbp",
                    "state": "workspace_not_bound",
                    "action_id": action_id,
                    "location_name": safe_loc,
                    "timestamp_utc": datetime.now(UTC).isoformat(),
                },
                error="Live Google Business Profile publishing requires an approval scoped to a workspace/organization_id",
            )

        if workspace_locations is None:
            return False, AdapterOutcome(
                "failed",
                {
                    "provider": "gbp",
                    "state": "workspace_not_bound",
                    "action_id": action_id,
                    "location_name": safe_loc,
                    "timestamp_utc": datetime.now(UTC).isoformat(),
                },
                error=(
                    f"Workspace {safe_ws!r} has no explicit GBP location binding "
                    "(configure GBP_WORKSPACE_LOCATIONS before live publishing)"
                ),
            )

        return False, None


class GbpPostPublishAdapter(_BaseGbpAdapter):
    """Execute an approved ``gbp_post`` action through Google Business Profile v4 localPosts API."""

    action_type = GBP_POST_ACTION_TYPE

    async def execute(self, action: dict[str, Any]) -> AdapterOutcome:
        action_id = str(action.get("id") or "")
        env = self._env()
        client = self._client(env)
        secrets = client.secrets_for_scrubbing

        try:
            request = build_gbp_post_request(str(action.get("target") or ""), action.get("payload"))
        except InvalidPayloadError as exc:
            err = scrub_gbp_secret(str(exc), secrets)
            return AdapterOutcome(
                "failed",
                {
                    "provider": "gbp",
                    "state": "invalid_payload",
                    "action_id": action_id,
                    "timestamp_utc": datetime.now(UTC).isoformat(),
                },
                error=err,
            )

        workspace_id = str(action.get("organization_id") or action.get("workspace_id") or "").strip()
        is_dry_run, blocked = self._check_policy_gates(
            action_id=action_id,
            workspace_id=workspace_id,
            location_name=request.location_name,
            payload_dry_run=request.dry_run,
            env=env,
            client=client,
        )
        if blocked is not None:
            return blocked

        if is_dry_run:
            result = await client.create_local_post(request, dry_run=True)
            return AdapterOutcome("approved", result.to_receipt(action_id=action_id, secrets_to_mask=secrets))

        base_receipt = {
            "provider": "gbp",
            "action_id": action_id,
            "location_name": request.location_name,
            "topic_type": request.topic_type,
            "dry_run": False,
            "configured": True,
            "timestamp_utc": datetime.now(UTC).isoformat(),
        }

        try:
            claimed = await self._claim_live_execution(action_id, str(action.get("user_id") or "") or None)
        except Exception as exc:
            err = scrub_gbp_secret(f"Failed to claim GBP post execution fence: {type(exc).__name__}", secrets)
            return AdapterOutcome("failed", {**base_receipt, "state": "claim_failed"}, error=err)
        if claimed is None:
            return AdapterOutcome(
                "approved",
                {**base_receipt, "state": "outcome_unknown", "attempted": True},
                error="outcome_unknown: GBP post execution was already claimed; reconcile GBP before retrying",
            )
        if str(claimed.get("target") or "").strip() != request.location_name:
            return AdapterOutcome(
                "failed",
                {**base_receipt, "state": "claim_mismatch"},
                error="Claimed approval row target does not match validated GBP location",
            )

        try:
            result = await client.create_local_post(request, dry_run=False)
        except GbpOutcomeUnknownError as exc:
            err = scrub_gbp_secret(str(exc), secrets)
            return AdapterOutcome("approved", {**base_receipt, "state": "outcome_unknown", "attempted": True}, error=err)
        except (GbpNotConfiguredError, GbpAuthError, GbpRateLimitError, GbpAPIError, GbpNetworkError) as exc:
            err = scrub_gbp_secret(str(exc), secrets)
            state = "rate_limited" if isinstance(exc, GbpRateLimitError) else ("auth_error" if isinstance(exc, GbpAuthError) else "api_error")
            return AdapterOutcome("failed", {**base_receipt, "state": state}, error=err)

        receipt = result.to_receipt(action_id=action_id, secrets_to_mask=secrets)
        post_state = (result.state or "").strip().upper()
        logger.info(
            "GBP post publish receipt: action_id=%s location=%s post_name=%s post_state=%s http_status=%s elapsed_ms=%s",
            action_id,
            request.location_name,
            result.post_name,
            post_state or "UNSPECIFIED",
            result.http_status,
            result.elapsed_ms,
        )
        if post_state == "REJECTED":
            return AdapterOutcome(
                "failed",
                receipt,
                error="Google Business Profile rejected this post (state=REJECTED).",
            )
        if post_state == "LIVE":
            return AdapterOutcome("executed", receipt)
        return AdapterOutcome("approved", receipt)


class GbpReviewReplyAdapter(_BaseGbpAdapter):
    """Execute an approved ``gbp_review_reply`` action through Google Business Profile v4 reviews API."""

    action_type = GBP_REVIEW_REPLY_ACTION_TYPE

    async def execute(self, action: dict[str, Any]) -> AdapterOutcome:
        action_id = str(action.get("id") or "")
        env = self._env()
        client = self._client(env)
        secrets = client.secrets_for_scrubbing

        try:
            request = build_gbp_review_reply_request(str(action.get("target") or ""), action.get("payload"))
        except InvalidPayloadError as exc:
            err = scrub_gbp_secret(str(exc), secrets)
            return AdapterOutcome(
                "failed",
                {
                    "provider": "gbp",
                    "state": "invalid_payload",
                    "action_id": action_id,
                    "timestamp_utc": datetime.now(UTC).isoformat(),
                },
                error=err,
            )

        workspace_id = str(action.get("organization_id") or action.get("workspace_id") or "").strip()
        is_dry_run, blocked = self._check_policy_gates(
            action_id=action_id,
            workspace_id=workspace_id,
            location_name=request.location_name,
            payload_dry_run=request.dry_run,
            env=env,
            client=client,
        )
        if blocked is not None:
            return blocked

        if is_dry_run:
            result = await client.reply_to_review(request, dry_run=True)
            return AdapterOutcome("approved", result.to_receipt(action_id=action_id, secrets_to_mask=secrets))

        base_receipt = {
            "provider": "gbp",
            "action_id": action_id,
            "review_name": request.review_name,
            "location_name": request.location_name,
            "dry_run": False,
            "configured": True,
            "timestamp_utc": datetime.now(UTC).isoformat(),
        }

        try:
            claimed = await self._claim_live_execution(action_id, str(action.get("user_id") or "") or None)
        except Exception as exc:
            err = scrub_gbp_secret(f"Failed to claim GBP review reply fence: {type(exc).__name__}", secrets)
            return AdapterOutcome("failed", {**base_receipt, "state": "claim_failed"}, error=err)
        if claimed is None:
            return AdapterOutcome(
                "approved",
                {**base_receipt, "state": "outcome_unknown", "attempted": True},
                error="outcome_unknown: GBP review reply execution was already claimed; reconcile GBP before retrying",
            )
        if str(claimed.get("target") or "").strip() != request.review_name:
            return AdapterOutcome(
                "failed",
                {**base_receipt, "state": "claim_mismatch"},
                error="Claimed approval row target does not match validated GBP review name",
            )

        try:
            result = await client.reply_to_review(request, dry_run=False)
        except GbpOutcomeUnknownError as exc:
            err = scrub_gbp_secret(str(exc), secrets)
            return AdapterOutcome("approved", {**base_receipt, "state": "outcome_unknown", "attempted": True}, error=err)
        except (GbpNotConfiguredError, GbpAuthError, GbpRateLimitError, GbpAPIError, GbpNetworkError) as exc:
            err = scrub_gbp_secret(str(exc), secrets)
            state = "rate_limited" if isinstance(exc, GbpRateLimitError) else ("auth_error" if isinstance(exc, GbpAuthError) else "api_error")
            return AdapterOutcome("failed", {**base_receipt, "state": state}, error=err)

        receipt = result.to_receipt(action_id=action_id, secrets_to_mask=secrets)
        logger.info(
            "GBP review reply receipt: action_id=%s review=%s http_status=%s elapsed_ms=%s",
            action_id,
            request.review_name,
            result.http_status,
            result.elapsed_ms,
        )
        return AdapterOutcome("executed", receipt)


class GbpPhotoPublishAdapter(_BaseGbpAdapter):
    """Execute an approved ``gbp_photo`` upload through Google Business Profile v4 media API."""

    action_type = GBP_PHOTO_ACTION_TYPE

    async def execute(self, action: dict[str, Any]) -> AdapterOutcome:
        action_id = str(action.get("id") or "")
        env = self._env()
        client = self._client(env)
        secrets = client.secrets_for_scrubbing
        try:
            request = build_gbp_photo_request(str(action.get("target") or ""), action.get("payload"))
        except InvalidPayloadError as exc:
            return AdapterOutcome("failed", {"provider": "gbp", "state": "invalid_payload", "action_id": action_id}, error=scrub_gbp_secret(str(exc), secrets))
        workspace_id = str(action.get("organization_id") or action.get("workspace_id") or "").strip()
        is_dry_run, blocked = self._check_policy_gates(
            action_id=action_id,
            workspace_id=workspace_id,
            location_name=request.location_name,
            payload_dry_run=request.dry_run,
            env=env,
            client=client,
        )
        if blocked is not None:
            return blocked
        if is_dry_run:
            result = await client.upload_photo(request, dry_run=True)
            return AdapterOutcome("approved", result.to_receipt(action_id=action_id, secrets_to_mask=secrets))
        base_receipt = {"provider": "gbp", "action_id": action_id, "location_name": request.location_name, "category": request.category, "dry_run": False, "configured": True}
        try:
            claimed = await self._claim_live_execution(action_id, str(action.get("user_id") or "") or None)
        except Exception as exc:
            return AdapterOutcome("failed", {**base_receipt, "state": "claim_failed"}, error=scrub_gbp_secret(f"Failed to claim GBP photo fence: {type(exc).__name__}", secrets))
        if claimed is None:
            return AdapterOutcome("approved", {**base_receipt, "state": "outcome_unknown", "attempted": True}, error="outcome_unknown: GBP photo execution already claimed")
        try:
            result = await client.upload_photo(request, dry_run=False)
        except GbpOutcomeUnknownError as exc:
            return AdapterOutcome("approved", {**base_receipt, "state": "outcome_unknown", "attempted": True}, error=scrub_gbp_secret(str(exc), secrets))
        except (GbpNotConfiguredError, GbpAuthError, GbpRateLimitError, GbpAPIError, GbpNetworkError) as exc:
            return AdapterOutcome("failed", {**base_receipt, "state": "api_error"}, error=scrub_gbp_secret(str(exc), secrets))
        return AdapterOutcome("executed", result.to_receipt(action_id=action_id, secrets_to_mask=secrets))


class GbpQaAnswerAdapter(_BaseGbpAdapter):
    """Execute an approved ``gbp_qa_answer`` through Google Business Profile Q&A API."""

    action_type = GBP_QA_ANSWER_ACTION_TYPE

    async def execute(self, action: dict[str, Any]) -> AdapterOutcome:
        action_id = str(action.get("id") or "")
        env = self._env()
        client = self._client(env)
        secrets = client.secrets_for_scrubbing
        try:
            request = build_gbp_qa_answer_request(str(action.get("target") or ""), action.get("payload"))
        except InvalidPayloadError as exc:
            return AdapterOutcome("failed", {"provider": "gbp", "state": "invalid_payload", "action_id": action_id}, error=scrub_gbp_secret(str(exc), secrets))
        workspace_id = str(action.get("organization_id") or action.get("workspace_id") or "").strip()
        is_dry_run, blocked = self._check_policy_gates(
            action_id=action_id,
            workspace_id=workspace_id,
            location_name=request.location_name,
            payload_dry_run=request.dry_run,
            env=env,
            client=client,
        )
        if blocked is not None:
            return blocked
        if is_dry_run:
            result = await client.answer_question(request, dry_run=True)
            return AdapterOutcome("approved", result.to_receipt(action_id=action_id, secrets_to_mask=secrets))
        base_receipt = {"provider": "gbp", "action_id": action_id, "question_name": request.question_name, "location_name": request.location_name, "dry_run": False, "configured": True}
        try:
            claimed = await self._claim_live_execution(action_id, str(action.get("user_id") or "") or None)
        except Exception as exc:
            return AdapterOutcome("failed", {**base_receipt, "state": "claim_failed"}, error=scrub_gbp_secret(f"Failed to claim GBP Q&A fence: {type(exc).__name__}", secrets))
        if claimed is None:
            return AdapterOutcome("approved", {**base_receipt, "state": "outcome_unknown", "attempted": True}, error="outcome_unknown: GBP Q&A execution already claimed")
        try:
            result = await client.answer_question(request, dry_run=False)
        except GbpOutcomeUnknownError as exc:
            return AdapterOutcome("approved", {**base_receipt, "state": "outcome_unknown", "attempted": True}, error=scrub_gbp_secret(str(exc), secrets))
        except (GbpNotConfiguredError, GbpAuthError, GbpRateLimitError, GbpAPIError, GbpNetworkError) as exc:
            return AdapterOutcome("failed", {**base_receipt, "state": "api_error"}, error=scrub_gbp_secret(str(exc), secrets))
        return AdapterOutcome("executed", result.to_receipt(action_id=action_id, secrets_to_mask=secrets))


class GbpHoursUpdateAdapter(_BaseGbpAdapter):
    """Execute an approved ``gbp_hours_update`` (regular or holiday special hours)."""

    action_type = GBP_HOURS_UPDATE_ACTION_TYPE

    async def execute(self, action: dict[str, Any]) -> AdapterOutcome:
        action_id = str(action.get("id") or "")
        env = self._env()
        client = self._client(env)
        secrets = client.secrets_for_scrubbing
        try:
            request = build_gbp_hours_update_request(str(action.get("target") or ""), action.get("payload"))
        except InvalidPayloadError as exc:
            return AdapterOutcome("failed", {"provider": "gbp", "state": "invalid_payload", "action_id": action_id}, error=scrub_gbp_secret(str(exc), secrets))
        workspace_id = str(action.get("organization_id") or action.get("workspace_id") or "").strip()
        is_dry_run, blocked = self._check_policy_gates(
            action_id=action_id,
            workspace_id=workspace_id,
            location_name=request.location_name,
            payload_dry_run=request.dry_run,
            env=env,
            client=client,
        )
        if blocked is not None:
            return blocked
        if is_dry_run:
            result = await client.update_hours(request, dry_run=True)
            return AdapterOutcome("approved", result.to_receipt(action_id=action_id, secrets_to_mask=secrets))
        base_receipt = {"provider": "gbp", "action_id": action_id, "location_name": request.location_name, "dry_run": False, "configured": True}
        try:
            claimed = await self._claim_live_execution(action_id, str(action.get("user_id") or "") or None)
        except Exception as exc:
            return AdapterOutcome("failed", {**base_receipt, "state": "claim_failed"}, error=scrub_gbp_secret(f"Failed to claim GBP hours fence: {type(exc).__name__}", secrets))
        if claimed is None:
            return AdapterOutcome("approved", {**base_receipt, "state": "outcome_unknown", "attempted": True}, error="outcome_unknown: GBP hours execution already claimed")
        try:
            result = await client.update_hours(request, dry_run=False)
        except GbpOutcomeUnknownError as exc:
            return AdapterOutcome("approved", {**base_receipt, "state": "outcome_unknown", "attempted": True}, error=scrub_gbp_secret(str(exc), secrets))
        except (GbpNotConfiguredError, GbpAuthError, GbpRateLimitError, GbpAPIError, GbpNetworkError) as exc:
            return AdapterOutcome("failed", {**base_receipt, "state": "api_error"}, error=scrub_gbp_secret(str(exc), secrets))
        return AdapterOutcome("executed", result.to_receipt(action_id=action_id, secrets_to_mask=secrets))


__all__ = [
    "GBP_HOURS_UPDATE_ACTION_TYPE",
    "GBP_PHOTO_ACTION_TYPE",
    "GBP_POST_ACTION_TYPE",
    "GBP_QA_ANSWER_ACTION_TYPE",
    "GBP_REVIEW_REPLY_ACTION_TYPE",
    "GbpHoursUpdateAdapter",
    "GbpPhotoPublishAdapter",
    "GbpPostPublishAdapter",
    "GbpQaAnswerAdapter",
    "GbpReviewReplyAdapter",
]
