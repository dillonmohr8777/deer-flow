from __future__ import annotations

import re
import uuid
from collections import Counter
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from deerflow.persistence.organizations.resolution import organization_from_owned_parent
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.subagent_batches.model import SubagentBatchItemRow, SubagentBatchRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.runtime.user_context import resolve_organization_id
from deerflow.subagents.acceptance_checks import AcceptanceVerdict, validate_acceptance_verdict
from deerflow.subagents.batch_runtime import BatchItemInput
from deerflow.subagents.report_contract import normalize_acceptance_criteria
from deerflow.utils.time import coerce_iso

BATCH_ACTIVE_STATUSES = ("queued", "running", "paused")
BATCH_TERMINAL_STATUSES = ("completed", "failed", "cancelled")
ITEM_ACTIVE_STATUSES = ("queued", "leased", "running")
ITEM_TERMINAL_STATUSES = ("succeeded", "failed", "cancelled")
_SHORT_BATCH_ID = re.compile(r"[0-9a-f]{6,31}")
_CANONICAL_CLIENT_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,95}\Z")
_BATCH_PUBLIC_FIELDS = (
    "id",
    "thread_id",
    "title",
    "subagent_type",
    "status",
    "total_items",
    "max_live_items",
    "max_running_items",
    "max_attempts",
    "created_at",
    "updated_at",
    "completed_at",
)
_BATCH_TIMESTAMP_FIELDS = ("created_at", "updated_at", "completed_at")
_ITEM_PUBLIC_FIELDS = (
    "id",
    "batch_id",
    "item_key",
    "position",
    "status",
    "attempt",
    "model_name",
    "result_preview",
    "result_truncated",
    "error",
    "stop_reason",
    "token_usage",
    "acceptance_criteria",
    "started_at",
    "completed_at",
    "created_at",
    "updated_at",
)
_ITEM_TIMESTAMP_FIELDS = ("started_at", "completed_at", "created_at", "updated_at")


def _batch_organization_visible(batch: SubagentBatchRow) -> bool:
    """Defense-in-depth beside every existing ``user_id`` ownership check.

    ``persistence/AGENTS.md``: add the organization filter only when
    :func:`resolve_organization_id` is non-null (internal callers, the batch
    worker's recovery/claim loop, and background work keep the plain
    ``user_id`` filter alone). Strict equality intentionally excludes a
    NULL-organization (quarantined, pre-rebackfill) row even when its
    ``user_id`` matches -- the same quarantine semantics ``organization_for_write``
    and the M3 migration strategy use elsewhere.
    """
    organization_id = resolve_organization_id()
    return organization_id is None or batch.organization_id == organization_id


class SubagentBatchRepository:
    """Durable batch/item state with lease-based multi-worker claiming."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    @staticmethod
    def _batch_dict(row: SubagentBatchRow) -> dict[str, Any]:
        """Return the stable owner-facing projection, never execution context."""
        data = {key: getattr(row, key) for key in _BATCH_PUBLIC_FIELDS}
        for key in _BATCH_TIMESTAMP_FIELDS:
            if data.get(key) is not None:
                data[key] = coerce_iso(data[key])
        return data

    @staticmethod
    def _execution_batch_dict(row: SubagentBatchRow) -> dict[str, Any]:
        """Return worker-only fields required to reconstruct an execution."""
        return {
            "id": row.id,
            "user_id": row.user_id,
            "organization_id": row.organization_id,
            "thread_id": row.thread_id,
            "run_id": row.run_id,
            "max_attempts": row.max_attempts,
            "execution_spec": row.execution_spec,
        }

    @staticmethod
    def _item_dict(row: SubagentBatchItemRow, *, include_result: bool = False) -> dict[str, Any]:
        data = {key: getattr(row, key) for key in _ITEM_PUBLIC_FIELDS}
        data["acceptance_verdict"] = validate_acceptance_verdict(row.acceptance_verdict)
        if include_result:
            data["result"] = row.result
        for key in _ITEM_TIMESTAMP_FIELDS:
            if data.get(key) is not None:
                data[key] = coerce_iso(data[key])
        return data

    async def create_batch(
        self,
        *,
        batch_id: str,
        user_id: str,
        thread_id: str,
        run_id: str | None,
        tool_call_id: str | None,
        submission_key: str,
        title: str,
        subagent_type: str,
        items: list[BatchItemInput],
        max_live_items: int,
        max_running_items: int,
        max_attempts: int,
        execution_spec: dict[str, Any],
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        batch = SubagentBatchRow(
            id=batch_id,
            user_id=user_id,
            thread_id=thread_id,
            run_id=run_id,
            tool_call_id=tool_call_id,
            submission_key=submission_key,
            title=title,
            subagent_type=subagent_type,
            status="queued",
            total_items=len(items),
            max_live_items=max_live_items,
            max_running_items=max_running_items,
            max_attempts=max_attempts,
            execution_spec=execution_spec,
            created_at=now,
            updated_at=now,
        )
        rows = [
            SubagentBatchItemRow(
                id=f"batch-item-{uuid.uuid4().hex}",
                batch_id=batch_id,
                item_key=item["key"],
                position=position,
                prompt=item["prompt"],
                acceptance_criteria=normalize_acceptance_criteria(item.get("acceptance_criteria")) or None,
                status="pending",
                attempt=0,
                result_truncated=False,
                created_at=now,
                updated_at=now,
            )
            for position, item in enumerate(items)
        ]
        async with self._sf() as session:
            try:
                thread = (await session.execute(select(ThreadMetaRow).where(ThreadMetaRow.thread_id == thread_id).with_for_update())).scalar_one_or_none()
                batch.organization_id = organization_from_owned_parent(thread, user_id, parent_name="thread")
                if run_id is not None:
                    run = (await session.execute(select(RunRow).where(RunRow.run_id == run_id).with_for_update())).scalar_one_or_none()
                    if run is not None:
                        if run.thread_id != thread_id:
                            raise ValueError("run belongs to a different thread")
                        run_organization_id = organization_from_owned_parent(run, user_id, parent_name="run")
                        if batch.organization_id is not None and run_organization_id != batch.organization_id:
                            raise ValueError("run has conflicting organization ownership")
                session.add(batch)
                # The models intentionally do not declare an ORM relationship;
                # flush the parent explicitly so SQLite's immediate FK check
                # never observes item inserts before their batch row. Keep the
                # flush inside the idempotency handler: a duplicate submission
                # key can fail here before commit.
                await session.flush()
                session.add_all(rows)
                await session.commit()
            except IntegrityError:
                await session.rollback()
                existing = (
                    await session.execute(
                        select(SubagentBatchRow).where(
                            SubagentBatchRow.user_id == user_id,
                            SubagentBatchRow.submission_key == submission_key,
                        )
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    return await self._with_counts(session, existing)
                raise
            return await self._with_counts(session, batch)

    async def _counts(self, session: AsyncSession, batch_id: str) -> Counter[str]:
        rows = await session.execute(select(SubagentBatchItemRow.status, func.count()).where(SubagentBatchItemRow.batch_id == batch_id).group_by(SubagentBatchItemRow.status))
        return Counter({status: int(count) for status, count in rows})

    async def _with_counts(self, session: AsyncSession, batch: SubagentBatchRow) -> dict[str, Any]:
        counts = await self._counts(session, batch.id)
        data = self._batch_dict(batch)
        data["counts"] = {status: counts.get(status, 0) for status in ("pending", "queued", "leased", "running", "succeeded", "failed", "cancelled")}
        return data

    async def get_batch(self, batch_id: str, *, user_id: str) -> dict[str, Any] | None:
        async with self._sf() as session:
            batch = await session.get(SubagentBatchRow, batch_id)
            if batch is None or batch.user_id != user_id or not _batch_organization_visible(batch):
                return None
            return await self._with_counts(session, batch)

    async def owns_parent(self, *, thread_id: str, run_id: str, user_id: str) -> bool:
        """Strict owner-scoped admission for fixed operator packet tools."""
        async with self._sf() as session:
            thread = await session.get(ThreadMetaRow, thread_id)
            run = await session.get(RunRow, run_id)
            if thread is None or run is None or thread.user_id != user_id or run.user_id != user_id or run.thread_id != thread_id or thread.organization_id != run.organization_id:
                return False
            organization_id = resolve_organization_id()
            return organization_id is None or thread.organization_id == organization_id

    async def owns_thread_for_fleet_project(self, *, thread_id: str, user_id: str) -> bool:
        """Project batches require a real thread in the active organization."""
        organization_id = resolve_organization_id()
        if not organization_id:
            return False
        async with self._sf() as session:
            thread = await session.get(ThreadMetaRow, thread_id)
            return bool(thread and thread.user_id == user_id and thread.organization_id == organization_id)

    @staticmethod
    async def _locked_fleet_batch(session: AsyncSession, batch_id: str) -> SubagentBatchRow | None:
        """Row-lock a batch by full id, or by a unique hex prefix of it (the short id Slack shows)."""
        if _SHORT_BATCH_ID.fullmatch(batch_id):
            rows = (await session.execute(select(SubagentBatchRow).where(SubagentBatchRow.id.like(f"fleet-batch-{batch_id}%")).limit(2).with_for_update())).scalars().all()
            return rows[0] if len(rows) == 1 else None
        return (await session.execute(select(SubagentBatchRow).where(SubagentBatchRow.id == batch_id).with_for_update())).scalar_one_or_none()

    async def reject_fleet_batch(self, batch_id: str, *, approver_id: str, now: datetime) -> dict[str, Any] | None:
        """Cancel a still-pending fleet batch (pending -> rejected). Already approved batches are left alone; None if absent."""
        async with self._sf() as session:
            batch = await self._locked_fleet_batch(session, batch_id)
            spec = batch.execution_spec if batch is not None else None
            if batch is None or not _batch_organization_visible(batch) or not isinstance(spec, dict) or spec.get("executor") != "fleet" or spec.get("approval_state") not in ("pending", "approved", "rejected"):
                return None
            if spec["approval_state"] == "pending":
                batch.execution_spec = {**spec, "approval_state": "rejected", "rejected_by": approver_id, "rejected_at": now.isoformat()}
                batch.status = "cancelled"
                batch.completed_at = now
                batch.updated_at = now
                for item in (await session.execute(select(SubagentBatchItemRow).where(SubagentBatchItemRow.batch_id == batch.id, SubagentBatchItemRow.status.not_in(ITEM_TERMINAL_STATUSES)).with_for_update())).scalars():
                    item.status, item.error, item.cancel_requested_at, item.completed_at, item.updated_at = "cancelled", "Rejected by approver", now, now, now
                await session.commit()
            return {**await self._with_counts(session, batch), "approval_state": batch.execution_spec["approval_state"]}

    async def desktop_results_to_notify(self, *, since: datetime, limit: int = 20) -> list[dict[str, Any]]:
        """Finished desktop batches that carry a Slack origin and were not announced yet (background caller, no org filter)."""
        async with self._sf() as session:
            batches = (
                (
                    await session.execute(
                        select(SubagentBatchRow).where(SubagentBatchRow.subagent_type == "fleet-desktop", SubagentBatchRow.status.in_(("completed", "failed")), SubagentBatchRow.completed_at >= since).order_by(SubagentBatchRow.completed_at)
                    )
                )
                .scalars()
                .all()
            )
            out: list[dict[str, Any]] = []
            for batch in batches:
                spec = batch.execution_spec if isinstance(batch.execution_spec, dict) else {}
                if not isinstance(spec.get("slack_origin"), dict) or spec.get("notified_at"):
                    continue
                item = (await session.execute(select(SubagentBatchItemRow).where(SubagentBatchItemRow.batch_id == batch.id).order_by(SubagentBatchItemRow.position).limit(1))).scalar_one_or_none()
                out.append({"id": batch.id, "user_id": batch.user_id, "status": batch.status, "spec": spec, "result": item.result if item else None, "error": item.error if item else None})
                if len(out) >= limit:
                    break
            return out

    async def mark_desktop_notified(self, batch_id: str, *, now: datetime) -> None:
        async with self._sf() as session:
            batch = await session.get(SubagentBatchRow, batch_id, with_for_update=True)
            if batch is not None and isinstance(batch.execution_spec, dict):
                batch.execution_spec = {**batch.execution_spec, "notified_at": now.isoformat()}
                await session.commit()

    async def approve_fleet_batch(self, batch_id: str, *, approver_id: str, now: datetime) -> dict[str, Any] | None:
        """Flip a fleet batch's ``approval_state`` pending -> approved (idempotent). None if absent or not an approval-gated batch."""
        async with self._sf() as session:
            batch = await self._locked_fleet_batch(session, batch_id)
            spec = batch.execution_spec if batch is not None else None
            if batch is None or not _batch_organization_visible(batch) or not isinstance(spec, dict) or spec.get("executor") != "fleet" or spec.get("approval_state") not in ("pending", "approved"):
                return None
            if spec["approval_state"] == "pending":
                batch.execution_spec = {**spec, "approval_state": "approved", "approved_by": approver_id, "approved_at": now.isoformat()}
                batch.updated_at = now
                await session.commit()
            return {**await self._with_counts(session, batch), "approval_state": batch.execution_spec["approval_state"], "approved_by": batch.execution_spec.get("approved_by")}

    async def owns_fleet_item_lease(self, item_id: str, *, lease_owner: str, owner_id: str, organization_id: str) -> bool:
        """Authorize a lease mutation against its immutable batch owner/org."""
        if not item_id or not lease_owner or not owner_id or not organization_id:
            return False
        async with self._sf() as session:
            spec = (
                await session.execute(
                    select(SubagentBatchRow.execution_spec)
                    .join(SubagentBatchItemRow, SubagentBatchItemRow.batch_id == SubagentBatchRow.id)
                    .where(
                        SubagentBatchItemRow.id == item_id,
                        SubagentBatchItemRow.lease_owner == lease_owner,
                        SubagentBatchRow.user_id == owner_id,
                        SubagentBatchRow.organization_id == organization_id,
                    )
                )
            ).scalar_one_or_none()
            return isinstance(spec, dict) and spec.get("executor") == "fleet"

    async def verify_private_fleet_lease(self, item_id: str, *, lease_owner: str, owner_id: str, now: datetime) -> dict[str, Any] | None:
        """Read one joined durable lease without exposing its prompt or result.

        The caller must establish internal delegation and scope separately.
        This query only trusts current rows and the server-selected storage
        owner, never a worker's claim body or previously returned projection.
        """
        organization_id = resolve_organization_id()
        if not organization_id or not item_id or not lease_owner or not owner_id:
            return None
        async with self._sf() as session:
            row = (
                await session.execute(
                    select(SubagentBatchItemRow, SubagentBatchRow)
                    .join(SubagentBatchRow, SubagentBatchItemRow.batch_id == SubagentBatchRow.id)
                    .where(
                        SubagentBatchItemRow.id == item_id,
                        SubagentBatchItemRow.lease_owner == lease_owner,
                        SubagentBatchItemRow.status == "running",
                        SubagentBatchItemRow.cancel_requested_at.is_(None),
                        SubagentBatchRow.status == "running",
                        SubagentBatchRow.user_id == owner_id,
                        SubagentBatchRow.organization_id == organization_id,
                    )
                )
            ).one_or_none()
            if row is None:
                return None
            item, batch = row
            expires = item.lease_expires_at
            if expires is None:
                return None
            # SQLite discards tzinfo on read; fleet leases are written in UTC.
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=UTC)
            if expires <= now:
                return None
            spec = batch.execution_spec
            if not isinstance(spec, dict):
                return None
            client_id = spec.get("client_id")
            project = spec.get("project")
            source_ref = spec.get("source_ref")
            if (
                not isinstance(client_id, str)
                or not _CANONICAL_CLIENT_ID.fullmatch(client_id)
                or not isinstance(project, str)
                or batch.subagent_type != f"fleet-haiku@{project}"
                or source_ref != f"client-operations-canonical:client/{client_id}"
                or spec.get("executor") != "fleet"
                or spec.get("lane") != "haiku"
                or spec.get("data_class") != "private"
                or spec.get("output_policy") != "draft-only"
            ):
                return None
            return {
                "item_id": item.id,
                "lease_owner": item.lease_owner,
                "owner_id": batch.user_id,
                "client_id": client_id,
                "source_ref": source_ref,
                "status": item.status,
                "lease_expires_at": expires.timestamp(),
                "executor": spec["executor"],
                "lane": spec["lane"],
                "data_class": spec["data_class"],
                "output_policy": spec["output_policy"],
                "cancel_requested": False,
            }

    async def get_batch_by_submission_key(self, submission_key: str, *, user_id: str) -> dict[str, Any] | None:
        async with self._sf() as session:
            batch = (
                await session.execute(
                    select(SubagentBatchRow).where(
                        SubagentBatchRow.user_id == user_id,
                        SubagentBatchRow.submission_key == submission_key,
                    )
                )
            ).scalar_one_or_none()
            if batch is None or not _batch_organization_visible(batch):
                return None
            return {**await self._with_counts(session, batch), "parent_run_id": batch.run_id}

    async def list_by_thread(self, thread_id: str, *, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
        async with self._sf() as session:
            stmt = select(SubagentBatchRow).where(
                SubagentBatchRow.thread_id == thread_id,
                SubagentBatchRow.user_id == user_id,
            )
            organization_id = resolve_organization_id()
            if organization_id is not None:
                stmt = stmt.where(SubagentBatchRow.organization_id == organization_id)
            stmt = stmt.order_by(SubagentBatchRow.created_at.desc(), SubagentBatchRow.id.desc()).limit(limit)
            rows = list((await session.execute(stmt)).scalars())
            return [await self._with_counts(session, row) for row in rows]

    async def list_items(
        self,
        batch_id: str,
        *,
        user_id: str,
        offset: int = 0,
        limit: int = 100,
        status: str | None = None,
        include_prompt: bool = False,
        include_result: bool = False,
    ) -> list[dict[str, Any]] | None:
        async with self._sf() as session:
            batch = await session.get(SubagentBatchRow, batch_id)
            if batch is None or batch.user_id != user_id or not _batch_organization_visible(batch):
                return None
            stmt = select(SubagentBatchItemRow).where(SubagentBatchItemRow.batch_id == batch_id)
            if status is not None:
                stmt = stmt.where(SubagentBatchItemRow.status == status)
            stmt = stmt.order_by(SubagentBatchItemRow.position).offset(offset).limit(limit)
            rows = list((await session.execute(stmt)).scalars())
            values = []
            for row in rows:
                value = self._item_dict(row, include_result=include_result)
                if include_prompt:
                    value["prompt"] = row.prompt
                values.append(value)
            return values

    async def claim_items(
        self,
        *,
        now: datetime,
        lease_owner: str,
        lease_seconds: int,
        limit: int,
        executor: str = "native",
        lanes: Collection[str] | None = None,
        owner_id: str | None = None,
        organization_id: str | None = None,
        batch_id: str | None = None,
        workspace_only: bool | None = None,
    ) -> list[dict[str, Any]]:
        """Promote pending work and atomically claim runnable items.

        A batch declares who runs it in ``execution_spec["executor"]``:
        ``"native"`` (default) is the Gateway's own subagent runtime, ``"fleet"``
        is a remote host claiming over ``/api/fleet/work``. Each claimer only
        sees its own executor's batches, so one item is never run by both.
        ``lanes`` further restricts fleet claims to ``execution_spec["lane"]``.
        ``workspace_only`` partitions workspace and ordinary hosts before any
        item is promoted or leased; None retains the internal caller contract.
        """
        if limit <= 0:
            return []
        if owner_id is not None and not organization_id:
            return []
        claimed: list[dict[str, Any]] = []
        async with self._sf() as session:
            stmt = select(SubagentBatchRow).where(SubagentBatchRow.status.in_(("queued", "running")))
            if owner_id is not None:
                stmt = stmt.where(SubagentBatchRow.user_id == owner_id, SubagentBatchRow.organization_id == organization_id)
            if batch_id is not None:
                stmt = stmt.where(SubagentBatchRow.id == batch_id)
            if workspace_only is not None:
                workspace = SubagentBatchRow.execution_spec["workspace"].as_string()
                stmt = stmt.where(workspace.is_not(None) if workspace_only else workspace.is_(None))
            batches = list((await session.execute(stmt.order_by(SubagentBatchRow.created_at, SubagentBatchRow.id).with_for_update(skip_locked=True))).scalars())
            for batch in batches:
                if len(claimed) >= limit:
                    break
                spec = batch.execution_spec or {}
                if spec.get("executor", "native") != executor:
                    continue
                if lanes is not None and spec.get("lane") not in lanes:
                    continue
                # Desktop jobs wait for an org owner/admin approval before any host may lease them.
                if spec.get("approval_state") == "pending":
                    continue
                # An older or manually inserted paid row must not gain implicit
                # retries even if a host neglects its own admission check.
                if executor == "fleet" and spec.get("lane") == "ultrafast" and batch.max_attempts != 1:
                    continue

                expired = list(
                    (
                        await session.execute(
                            select(SubagentBatchItemRow)
                            .where(
                                SubagentBatchItemRow.batch_id == batch.id,
                                SubagentBatchItemRow.status.in_(("leased", "running")),
                                SubagentBatchItemRow.lease_expires_at < now,
                            )
                            .with_for_update(skip_locked=True)
                        )
                    ).scalars()
                )
                for item in expired:
                    item.lease_owner = None
                    item.lease_expires_at = None
                    item.updated_at = now
                    if item.cancel_requested_at is not None:
                        item.status = "cancelled"
                        item.completed_at = now
                    elif item.attempt >= batch.max_attempts:
                        item.status = "failed"
                        item.error = item.error or "Execution lease expired after the maximum retry count"
                        item.completed_at = now
                    else:
                        item.status = "queued"
                        item.error = "Previous worker lease expired; retrying"

                counts = await self._counts(session, batch.id)
                live = counts["queued"] + counts["leased"] + counts["running"]
                promote_count = max(0, batch.max_live_items - live)
                if promote_count:
                    pending = list(
                        (
                            await session.execute(
                                select(SubagentBatchItemRow)
                                .where(
                                    SubagentBatchItemRow.batch_id == batch.id,
                                    SubagentBatchItemRow.status == "pending",
                                )
                                .order_by(SubagentBatchItemRow.position)
                                .limit(promote_count)
                                .with_for_update(skip_locked=True)
                            )
                        ).scalars()
                    )
                    for item in pending:
                        item.status = "queued"
                        item.updated_at = now

                counts = await self._counts(session, batch.id)
                batch_available = max(0, batch.max_running_items - counts["leased"] - counts["running"])
                take = min(limit - len(claimed), batch_available)
                if take <= 0:
                    continue
                runnable = list(
                    (
                        await session.execute(
                            select(SubagentBatchItemRow)
                            .where(
                                SubagentBatchItemRow.batch_id == batch.id,
                                SubagentBatchItemRow.status == "queued",
                                SubagentBatchItemRow.cancel_requested_at.is_(None),
                            )
                            .order_by(SubagentBatchItemRow.position)
                            .limit(take)
                            .with_for_update(skip_locked=True)
                        )
                    ).scalars()
                )
                expires_at = now + timedelta(seconds=lease_seconds)
                for item in runnable:
                    item.status = "leased"
                    item.attempt += 1
                    item.lease_owner = lease_owner
                    item.lease_expires_at = expires_at
                    item.started_at = now
                    item.updated_at = now
                    item.error = None
                    value = self._item_dict(item)
                    value["prompt"] = item.prompt
                    value["batch"] = self._execution_batch_dict(batch)
                    claimed.append(value)
                if runnable:
                    batch.status = "running"
                    batch.updated_at = now
            await session.commit()
        return claimed

    async def renew_item_lease(
        self,
        item_id: str,
        *,
        lease_owner: str,
        lease_seconds: int,
        now: datetime,
    ) -> dict[str, bool]:
        async with self._sf() as session:
            item = (
                await session.execute(
                    select(SubagentBatchItemRow)
                    .where(
                        SubagentBatchItemRow.id == item_id,
                        SubagentBatchItemRow.status.in_(("leased", "running")),
                        SubagentBatchItemRow.lease_owner == lease_owner,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if item is None:
                return {"valid": False, "cancel_requested": True}
            batch = await session.get(SubagentBatchRow, item.batch_id)
            cancel_requested = item.cancel_requested_at is not None or batch is None or batch.status == "cancelled"
            if not cancel_requested:
                item.lease_expires_at = now + timedelta(seconds=lease_seconds)
                item.updated_at = now
                await session.commit()
            return {"valid": not cancel_requested, "cancel_requested": cancel_requested}

    async def mark_item_running(self, item_id: str, *, lease_owner: str, now: datetime) -> bool:
        async with self._sf() as session:
            item = (
                await session.execute(
                    select(SubagentBatchItemRow)
                    .where(
                        SubagentBatchItemRow.id == item_id,
                        SubagentBatchItemRow.status == "leased",
                        SubagentBatchItemRow.lease_owner == lease_owner,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if item is None or item.cancel_requested_at is not None:
                return False
            item.status = "running"
            item.started_at = now
            item.updated_at = now
            await session.commit()
            return True

    async def finalize_item(
        self,
        item_id: str,
        *,
        lease_owner: str,
        succeeded: bool,
        result: str | None,
        result_preview: str | None,
        result_truncated: bool,
        error: str | None,
        stop_reason: str | None,
        token_usage: dict[str, Any] | None,
        model_name: str | None,
        completed_at: datetime,
        acceptance_verdict: AcceptanceVerdict | None = None,
    ) -> bool:
        async with self._sf() as session:
            item = (
                await session.execute(
                    select(SubagentBatchItemRow)
                    .where(
                        SubagentBatchItemRow.id == item_id,
                        SubagentBatchItemRow.status.in_(("leased", "running")),
                        SubagentBatchItemRow.lease_owner == lease_owner,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if item is None:
                return False
            batch = await session.get(SubagentBatchRow, item.batch_id, with_for_update=True)
            cancelled = item.cancel_requested_at is not None or batch is None or batch.status == "cancelled"
            item.lease_owner = None
            item.lease_expires_at = None
            item.model_name = model_name
            item.stop_reason = stop_reason
            item.token_usage = token_usage
            item.updated_at = completed_at
            item.acceptance_verdict = None
            if cancelled:
                item.status = "cancelled"
                item.error = "Cancelled by user"
                item.completed_at = completed_at
            elif succeeded:
                item.status = "succeeded"
                item.acceptance_verdict = validate_acceptance_verdict(acceptance_verdict)
                item.result = result
                item.result_preview = result_preview
                item.result_truncated = result_truncated
                item.error = None
                item.completed_at = completed_at
            elif item.attempt < batch.max_attempts:
                item.status = "queued"
                item.error = error
                item.started_at = None
            else:
                item.status = "failed"
                item.error = error
                item.completed_at = completed_at
            if batch is not None:
                await self._refresh_batch_status(session, batch, now=completed_at)
            await session.commit()
            return True

    async def requeue_item_after_admission_failure(
        self,
        item_id: str,
        *,
        lease_owner: str,
        error: str | None,
        now: datetime,
    ) -> bool:
        """Undo a claim rejected before execution admission.

        Claiming increments ``attempt`` so crash recovery can bound real
        executions. A process-wide capacity rejection happens before an
        execution starts, so it must release the lease and restore that
        attempt instead of consuming the batch's retry budget.
        """
        async with self._sf() as session:
            item = (
                await session.execute(
                    select(SubagentBatchItemRow)
                    .where(
                        SubagentBatchItemRow.id == item_id,
                        SubagentBatchItemRow.status.in_(("leased", "running")),
                        SubagentBatchItemRow.lease_owner == lease_owner,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if item is None:
                return False
            batch = await session.get(SubagentBatchRow, item.batch_id, with_for_update=True)
            # Ultrafast is a paid, single-attempt route. Once execution is
            # marked running, an uncertain provider outcome must never be
            # converted back into a fresh attempt via the admission release.
            spec = batch.execution_spec if batch is not None else None
            if item.status == "running" and isinstance(spec, dict) and spec.get("lane") == "ultrafast":
                return False
            cancelled = item.cancel_requested_at is not None or batch is None or batch.status == "cancelled"
            item.lease_owner = None
            item.lease_expires_at = None
            item.updated_at = now
            if cancelled:
                item.status = "cancelled"
                item.error = "Cancelled by user"
                item.completed_at = now
            else:
                item.status = "queued"
                item.attempt = max(0, item.attempt - 1)
                item.started_at = None
                item.error = error
            if batch is not None:
                await self._refresh_batch_status(session, batch, now=now)
            await session.commit()
            return True

    async def _refresh_batch_status(self, session: AsyncSession, batch: SubagentBatchRow, *, now: datetime) -> None:
        counts = await self._counts(session, batch.id)
        terminal = sum(counts[state] for state in ITEM_TERMINAL_STATUSES)
        if terminal >= batch.total_items:
            if batch.status != "cancelled":
                batch.status = "failed" if counts["failed"] > 0 and counts["succeeded"] == 0 else "completed"
            batch.completed_at = now
        elif batch.status not in ("paused", "cancelled"):
            batch.status = "running"
        batch.updated_at = now

    async def pause_batch(self, batch_id: str, *, user_id: str) -> dict[str, Any] | None:
        return await self._set_control(batch_id, user_id=user_id, action="pause")

    async def resume_batch(self, batch_id: str, *, user_id: str) -> dict[str, Any] | None:
        return await self._set_control(batch_id, user_id=user_id, action="resume")

    async def cancel_batch(self, batch_id: str, *, user_id: str) -> dict[str, Any] | None:
        return await self._set_control(batch_id, user_id=user_id, action="cancel")

    async def _set_control(self, batch_id: str, *, user_id: str, action: str) -> dict[str, Any] | None:
        now = datetime.now(UTC)
        async with self._sf() as session:
            batch = await session.get(SubagentBatchRow, batch_id, with_for_update=True)
            if batch is None or batch.user_id != user_id or not _batch_organization_visible(batch):
                return None
            if action == "pause" and batch.status in ("queued", "running"):
                batch.status = "paused"
            elif action == "resume" and batch.status == "paused":
                batch.status = "queued"
            elif action == "cancel" and batch.status not in BATCH_TERMINAL_STATUSES:
                batch.status = "cancelled"
                batch.completed_at = now
                items = list(
                    (
                        await session.execute(
                            select(SubagentBatchItemRow)
                            .where(
                                SubagentBatchItemRow.batch_id == batch_id,
                                SubagentBatchItemRow.status.not_in(ITEM_TERMINAL_STATUSES),
                            )
                            .with_for_update()
                        )
                    ).scalars()
                )
                for item in items:
                    item.cancel_requested_at = now
                    item.updated_at = now
                    item.status = "cancelled"
                    item.error = "Cancelled by user"
                    item.lease_owner = None
                    item.lease_expires_at = None
                    item.completed_at = now
            batch.updated_at = now
            await session.commit()
            return await self._with_counts(session, batch)

    async def retry_item(self, batch_id: str, item_id: str, *, user_id: str) -> dict[str, Any] | None:
        now = datetime.now(UTC)
        async with self._sf() as session:
            batch = await session.get(SubagentBatchRow, batch_id, with_for_update=True)
            if batch is None or batch.user_id != user_id:
                return None
            item = await session.get(SubagentBatchItemRow, item_id, with_for_update=True)
            if item is None or item.batch_id != batch_id or item.status != "failed":
                return None
            item.status = "pending"
            item.attempt = 0
            item.error = None
            item.result = None
            item.result_preview = None
            item.result_truncated = False
            item.acceptance_verdict = None
            item.completed_at = None
            item.cancel_requested_at = None
            item.updated_at = now
            batch.status = "queued"
            batch.completed_at = None
            batch.updated_at = now
            await session.commit()
            return self._item_dict(item)
