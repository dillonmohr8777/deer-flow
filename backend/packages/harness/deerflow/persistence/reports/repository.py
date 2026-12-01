"""Async repository for workspace-scoped Reports & Leads."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
import weakref
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from deerflow.persistence.reports.model import (
    ReportConnectorBindingRow,
    ReportLeadRecordRow,
    ReportReviewDocCommentRow,
    ReportReviewDocRow,
    ReportsBase,
    ReportWorkspaceSettingRow,
)
from deerflow.reports.connectors import (
    DEFAULT_CONNECTOR_REGISTRY,
    ConnectorBindingContext,
    ConnectorHealthSnapshot,
    ConnectorRegistry,
)
from deerflow.reports.live_fetchers import validate_credential_ref_name
from deerflow.reports.schema import (
    DEFAULT_APPOINTMENT_LABEL,
    VALID_CONNECTOR_KEYS,
    VALID_CONNECTOR_STATUSES,
    VALID_MATCH_CONFIDENCES,
    VALID_MATCH_STATUSES,
    VALID_PERIODS,
    VALID_REVIEW_DOC_STATUSES,
    ConnectorKey,
    ConnectorStatus,
    LeadCategory,
    MatchConfidence,
    MatchStatus,
    ReportingPeriod,
    ReviewDocStatus,
    aggregate_lead_kpis,
    canonical_lead_identity,
    deduplicate_verified_leads,
    resolve_period_window,
    validate_google_doc_url,
    validate_lead_category,
)


def _utc_iso(ts: datetime | None) -> str | None:
    if ts is None:
        return None
    if ts.tzinfo is None:
        return ts.replace(tzinfo=UTC).isoformat()
    return ts.astimezone(UTC).isoformat()


def _utc_dt(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=UTC)
    return ts.astimezone(UTC)


def _lead_to_dict(row: ReportLeadRecordRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "workspace_id": row.workspace_id,
        "lead_name": row.lead_name,
        "lead_type": row.lead_type,
        "channel": row.channel,
        "source_connector": row.source_connector,
        "campaign_name": row.campaign_name,
        "external_lead_id": row.external_lead_id,
        "canonical_lead_id": row.canonical_lead_id,
        "match_status": row.match_status,
        "match_confidence": row.match_confidence,
        "occurred_at": _utc_iso(row.occurred_at),
        "notes": row.notes,
        "created_at": _utc_iso(row.created_at),
    }


def _comment_row_to_dict(row: ReportReviewDocCommentRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "author_id": row.author_id,
        "author_label": row.author_label,
        "body": row.body,
        "created_at": _utc_iso(row.created_at) or "",
    }


def _review_doc_to_dict(row: ReportReviewDocRow, *, comments: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    legacy_comments = [c for c in (row.comments_json or []) if isinstance(c, dict)] if isinstance(row.comments_json, list) else []
    merged: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in legacy_comments:
        cid = str(item.get("id") or "")
        if cid and cid in seen_ids:
            continue
        if cid:
            seen_ids.add(cid)
        merged.append(dict(item))
    for item in comments or []:
        cid = str(item.get("id") or "")
        if cid and cid in seen_ids:
            continue
        if cid:
            seen_ids.add(cid)
        merged.append(dict(item))
    merged.sort(key=lambda c: (str(c.get("created_at") or ""), str(c.get("id") or "")))
    return {
        "id": row.id,
        "workspace_id": row.workspace_id,
        "title": row.title,
        "doc_url": row.doc_url,
        "period_key": row.period_key,
        "status": row.status,
        "created_by": row.created_by,
        "decided_by": row.decided_by,
        "decided_at": _utc_iso(row.decided_at),
        "comments": merged,
        "created_at": _utc_iso(row.created_at),
        "updated_at": _utc_iso(row.updated_at),
    }


class ReportsRepository:
    """Strictly workspace-scoped read/write repository for Reports & Leads."""

    _initialized_binds: weakref.WeakSet[Any] = weakref.WeakSet()

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        connector_registry: ConnectorRegistry | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.connector_registry = connector_registry or DEFAULT_CONNECTOR_REGISTRY
        self._schema_lock = asyncio.Lock()

    async def ensure_tables(self) -> None:
        """Idempotently create workspace Reports & Leads tables once per engine.

        Serializes first-time schema creation across multi-worker PostgreSQL processes
        using a transaction-scoped advisory lock so concurrent workers never race on DDL.
        """
        bind = self.session_factory.kw.get("bind")
        if bind is not None and bind in self._initialized_binds:
            return
        async with self._schema_lock:
            if bind is not None and bind in self._initialized_binds:
                return
            if bind is not None:
                async with bind.begin() as conn:
                    if conn.dialect.name == "postgresql":
                        await conn.execute(text("SELECT pg_advisory_xact_lock(742910384)"))
                    await conn.run_sync(ReportsBase.metadata.create_all)
                self._initialized_binds.add(bind)
                return
            async with self.session_factory() as session:
                conn = await session.connection()
                if conn.dialect.name == "postgresql":
                    await conn.execute(text("SELECT pg_advisory_xact_lock(742910384)"))
                await conn.run_sync(ReportsBase.metadata.create_all)
                await session.commit()

    async def get_appointment_label(self, workspace_id: str) -> str:
        await self.ensure_tables()
        async with self.session_factory() as session:
            row = await session.get(ReportWorkspaceSettingRow, workspace_id)
            if row and row.appointment_label.strip():
                return row.appointment_label.strip()
        return DEFAULT_APPOINTMENT_LABEL

    async def set_appointment_label(self, workspace_id: str, label: str, *, updated_by: str | None = None) -> str:
        await self.ensure_tables()
        cleaned = label.strip()
        if not cleaned or len(cleaned) > 80:
            raise ValueError("appointment_label must be between 1 and 80 characters")
        now = datetime.now(UTC)
        async with self.session_factory() as session, session.begin():
            row = await session.get(ReportWorkspaceSettingRow, workspace_id)
            if row is None:
                row = ReportWorkspaceSettingRow(
                    workspace_id=workspace_id,
                    appointment_label=cleaned,
                    updated_by=updated_by,
                    updated_at=now,
                )
                session.add(row)
            else:
                row.appointment_label = cleaned
                row.updated_by = updated_by
                row.updated_at = now
        return cleaned

    async def upsert_connector_binding(
        self,
        workspace_id: str,
        *,
        connector_key: ConnectorKey,
        status: ConnectorStatus,
        external_account_ref: str | None = None,
        credential_ref: str | None = None,
        last_synced_at: datetime | None = None,
        detail: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> ConnectorHealthSnapshot:
        await self.ensure_tables()
        if connector_key not in VALID_CONNECTOR_KEYS:
            raise ValueError(f"Unsupported connector_key: {connector_key}")
        if status not in VALID_CONNECTOR_STATUSES:
            raise ValueError(f"Unsupported connector status: {status}")
        credential_ref = validate_credential_ref_name(credential_ref)
        now = datetime.now(UTC)
        synced = _utc_dt(last_synced_at) if last_synced_at is not None else None
        async with self.session_factory() as session, session.begin():
            existing = (
                await session.execute(
                    select(ReportConnectorBindingRow)
                    .where(
                        ReportConnectorBindingRow.workspace_id == workspace_id,
                        ReportConnectorBindingRow.connector_key == connector_key,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if existing is None:
                existing = ReportConnectorBindingRow(
                    id=str(uuid.uuid4()),
                    workspace_id=workspace_id,
                    connector_key=connector_key,
                    status=status,
                    external_account_ref=external_account_ref,
                    credential_ref=credential_ref,
                    last_synced_at=synced,
                    detail=detail,
                    metadata_json=dict(metadata or {}),
                    created_at=now,
                    updated_at=now,
                )
                session.add(existing)
            else:
                binding_changed = (
                    existing.external_account_ref != external_account_ref
                    or existing.credential_ref != credential_ref
                )
                prev_gen = int((existing.metadata_json or {}).get("sync_generation") or 0)
                if binding_changed:
                    # Isolate new binding: purge old account's leads and clear old coverage before accepting new syncs.
                    await session.execute(
                        delete(ReportLeadRecordRow).where(
                            ReportLeadRecordRow.workspace_id == workspace_id,
                            ReportLeadRecordRow.source_connector == connector_key,
                        )
                    )
                    base_meta = dict(metadata or {})
                    for cov_key in ("synced_window_start", "synced_window_end", "coverage_complete", "quarantined_count"):
                        base_meta.pop(cov_key, None)
                    base_meta["sync_generation"] = prev_gen + 1
                    existing.metadata_json = base_meta
                    existing.status = status
                    existing.external_account_ref = external_account_ref
                    existing.credential_ref = credential_ref
                    existing.last_synced_at = synced
                    existing.detail = detail
                    existing.updated_at = now
                else:
                    # Idempotent re-bind for the same account and credential: preserve verified
                    # sync metadata, timestamp, and status unless the caller supplies explicit updates.
                    if metadata:
                        merged_meta = dict(existing.metadata_json or {})
                        merged_meta.update(metadata)
                        merged_meta["sync_generation"] = prev_gen + 1
                        existing.metadata_json = merged_meta
                    if synced is not None:
                        existing.last_synced_at = synced
                    if status != "pending" or existing.last_synced_at is None:
                        existing.status = status
                        existing.detail = detail
                    existing.updated_at = now
            binding = ConnectorBindingContext(
                workspace_id=existing.workspace_id,
                connector_key=existing.connector_key,  # type: ignore[arg-type]
                status=existing.status,  # type: ignore[arg-type]
                external_account_ref=existing.external_account_ref,
                credential_ref=existing.credential_ref,
                last_synced_at=existing.last_synced_at,
                detail=existing.detail,
                metadata=dict(existing.metadata_json or {}),
            )
        adapter = self.connector_registry.get(connector_key)
        return await adapter.check_health(workspace_id, binding, now=now)

    async def list_connectors(self, workspace_id: str, *, now: datetime | None = None) -> list[dict[str, Any]]:
        await self.ensure_tables()
        async with self.session_factory() as session:
            rows = (await session.scalars(select(ReportConnectorBindingRow).where(ReportConnectorBindingRow.workspace_id == workspace_id))).all()
        by_key: dict[str, ConnectorBindingContext] = {
            row.connector_key: ConnectorBindingContext(
                workspace_id=row.workspace_id,
                connector_key=row.connector_key,  # type: ignore[arg-type]
                status=row.status,  # type: ignore[arg-type]
                external_account_ref=row.external_account_ref,
                credential_ref=row.credential_ref,
                last_synced_at=row.last_synced_at,
                detail=row.detail,
                metadata=dict(row.metadata_json or {}),
            )
            for row in rows
        }
        snapshots: list[dict[str, Any]] = []
        for adapter in self.connector_registry.all():
            snap = await adapter.check_health(workspace_id, by_key.get(adapter.key), now=now)
            snapshots.append(snap.to_dict())
        return snapshots

    async def record_lead(
        self,
        workspace_id: str,
        *,
        lead_name: str,
        lead_type: str,
        channel: str,
        source_connector: ConnectorKey,
        occurred_at: datetime,
        campaign_name: str = "",
        external_lead_id: str | None = None,
        canonical_lead_id: str | None = None,
        match_status: MatchStatus = "pending_verification",
        match_confidence: MatchConfidence = "unverified",
        notes: str = "",
    ) -> dict[str, Any]:
        await self.ensure_tables()
        category: LeadCategory = validate_lead_category(lead_type)
        if source_connector not in VALID_CONNECTOR_KEYS:
            raise ValueError(f"Unsupported source_connector: {source_connector}")
        if match_status not in VALID_MATCH_STATUSES:
            raise ValueError(f"Unsupported match_status: {match_status}")
        if match_confidence not in VALID_MATCH_CONFIDENCES:
            raise ValueError(f"Unsupported match_confidence: {match_confidence}")
        cleaned_name = lead_name.strip()
        if not cleaned_name:
            raise ValueError("lead_name must be non-empty")
        now = datetime.now(UTC)
        row = ReportLeadRecordRow(
            id=str(uuid.uuid4()),
            workspace_id=workspace_id,
            lead_name=cleaned_name[:255],
            lead_type=category,
            channel=(channel.strip() or "unknown")[:64],
            source_connector=source_connector,
            campaign_name=campaign_name.strip()[:255],
            external_lead_id=external_lead_id.strip()[:128] if external_lead_id else None,
            canonical_lead_id=canonical_lead_id.strip()[:128] if canonical_lead_id else None,
            match_status=match_status,
            match_confidence=match_confidence,
            occurred_at=_utc_dt(occurred_at),
            notes=notes.strip(),
            created_at=now,
            updated_at=now,
        )
        async with self.session_factory() as session, session.begin():
            session.add(row)
        return _lead_to_dict(row)

    async def list_leads(
        self,
        workspace_id: str,
        *,
        period: ReportingPeriod = "last_30d",
        lead_type: LeadCategory | None = None,
        match_status: MatchStatus | None = None,
        channel: str | None = None,
        allowed_connectors: list[str] | tuple[str, ...] | None = None,
        limit: int = 100,
        offset: int = 0,
        now: datetime | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        await self.ensure_tables()
        if period not in VALID_PERIODS:
            raise ValueError(f"Unsupported reporting period: {period}")
        if lead_type is not None:
            lead_type = validate_lead_category(lead_type)
        if match_status is not None and match_status not in VALID_MATCH_STATUSES:
            raise ValueError(f"Unsupported match_status: {match_status}")
        if allowed_connectors is not None and not allowed_connectors:
            return [], 0
        start_at, end_at = resolve_period_window(period, now=now)
        filters = [
            ReportLeadRecordRow.workspace_id == workspace_id,
            ReportLeadRecordRow.occurred_at >= start_at,
            ReportLeadRecordRow.occurred_at <= end_at,
        ]
        if allowed_connectors is not None:
            filters.append(ReportLeadRecordRow.source_connector.in_(list(allowed_connectors)))
        async with self.session_factory() as session:
            # Load in the same ascending order used by get_summary so canonical-ID deduplication
            # selects the identical representative lead_type across summary and list views.
            rows = (
                await session.scalars(
                    select(ReportLeadRecordRow)
                    .where(*filters)
                    .order_by(ReportLeadRecordRow.occurred_at.asc(), ReportLeadRecordRow.id.asc())
                )
            ).all()

        # Deduplicate rows sharing an explicit canonical_lead_id and resolve merged match_status
        # BEFORE applying lead_type/match_status/channel filters so filtered lists match KPIs.
        deduped_by_key: dict[str, dict[str, Any]] = {}
        for idx, row in enumerate(rows):
            rec = _lead_to_dict(row)
            key = canonical_lead_identity(rec, fallback_index=idx)
            existing = deduped_by_key.get(key)
            if existing is None:
                deduped_by_key[key] = rec
            elif existing["match_status"] != "matched" and rec["match_status"] == "matched":
                # Preserve representative lead_type while promoting merged match_status to matched.
                deduped_by_key[key] = {**existing, "match_status": "matched", "match_confidence": rec["match_confidence"]}

        deduped = sorted(
            deduped_by_key.values(),
            key=lambda item: (item["occurred_at"] or "", item["id"]),
            reverse=True,
        )
        if lead_type is not None:
            deduped = [rec for rec in deduped if rec["lead_type"] == lead_type]
        if match_status is not None:
            deduped = [rec for rec in deduped if rec["match_status"] == match_status]
        if channel is not None and channel.strip():
            ch_val = channel.strip()
            deduped = [rec for rec in deduped if rec["channel"] == ch_val]
        total = len(deduped)
        return deduped[offset : offset + limit], total

    async def get_summary(
        self,
        workspace_id: str,
        *,
        period: ReportingPeriod = "last_30d",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if period not in VALID_PERIODS:
            raise ValueError(f"Unsupported reporting period: {period}")
        anchor = _utc_dt(now) if now is not None else datetime.now(UTC)
        start_at, end_at = resolve_period_window(period, now=anchor)
        connectors = await self.list_connectors(workspace_id, now=anchor)
        appointment_label = await self.get_appointment_label(workspace_id)
        async with self.session_factory() as session:
            lead_rows = (
                await session.scalars(
                    select(ReportLeadRecordRow)
                    .where(
                        ReportLeadRecordRow.workspace_id == workspace_id,
                        ReportLeadRecordRow.occurred_at >= start_at,
                        ReportLeadRecordRow.occurred_at <= end_at,
                    )
                    .order_by(ReportLeadRecordRow.occurred_at.asc(), ReportLeadRecordRow.id.asc())
                )
            ).all()
            doc_rows = (await session.scalars(select(ReportReviewDocRow).where(ReportReviewDocRow.workspace_id == workspace_id))).all()

        lead_dicts = [_lead_to_dict(row) for row in lead_rows]
        kpi_summary = aggregate_lead_kpis(
            lead_dicts,
            connectors,
            appointment_label=appointment_label,
            period_start=start_at,
            period_end=end_at,
            period_key=period,
        )

        verified_sources = set(kpi_summary.connected_lead_sources)
        deduped = deduplicate_verified_leads(lead_dicts, verified_sources) if verified_sources else {}
        matched_count = sum(1 for _category, is_matched in deduped.values() if is_matched)
        connector_counts = {
            "connected": sum(1 for item in connectors if item["status"] == "connected"),
            "stale": sum(1 for item in connectors if item["status"] == "stale"),
            "pending": sum(1 for item in connectors if item["status"] == "pending"),
            "unavailable": sum(1 for item in connectors if item["status"] == "unavailable"),
        }
        review_counts = {
            "total": len(doc_rows),
            "pending_review": sum(1 for doc in doc_rows if doc.status == "pending_review"),
            "approved": sum(1 for doc in doc_rows if doc.status == "approved"),
            "needs_edits": sum(1 for doc in doc_rows if doc.status == "needs_edits"),
        }
        return {
            "workspace_id": workspace_id,
            "period": period,
            "window_start": start_at.isoformat(),
            "window_end": end_at.isoformat(),
            "kpis": {
                "total_leads": kpi_summary.total_leads,
                "forms": kpi_summary.forms,
                "calls": kpi_summary.calls,
                "appointments": kpi_summary.appointments,
                "appointment_label": kpi_summary.appointment_label,
                "matched_leads": matched_count if kpi_summary.total_leads is not None else None,
                "data_state": kpi_summary.data_state,
                "connected_lead_sources": list(kpi_summary.connected_lead_sources),
                "pending_lead_sources": list(kpi_summary.pending_lead_sources),
                "unavailable_lead_sources": list(kpi_summary.unavailable_lead_sources),
                "excluded_non_lead_signals": list(kpi_summary.excluded_non_lead_signals),
            },
            "connectors_summary": connector_counts,
            "review_docs_summary": review_counts,
        }

    async def sync_connector(
        self,
        workspace_id: str,
        connector_key: ConnectorKey,
        *,
        period: ReportingPeriod = "last_30d",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Run a Plane 0 read sync for one bound connector and persist verified leads.

        Keeps the binding fail-closed (never marks ``last_synced_at``) when no live
        fetcher is wired or the feed returns ``records=None``.
        """
        await self.ensure_tables()
        if connector_key not in VALID_CONNECTOR_KEYS:
            raise ValueError(f"Unsupported connector_key: {connector_key}")
        if period not in VALID_PERIODS:
            raise ValueError(f"Unsupported reporting period: {period}")
        anchor = _utc_dt(now) if now is not None else datetime.now(UTC)
        start_at, end_at = resolve_period_window(period, now=anchor)

        my_sync_generation: int | None = None
        async with self.session_factory() as session, session.begin():
            existing = (
                await session.execute(
                    select(ReportConnectorBindingRow)
                    .where(
                        ReportConnectorBindingRow.workspace_id == workspace_id,
                        ReportConnectorBindingRow.connector_key == connector_key,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if existing is not None:
                start_meta = dict(existing.metadata_json or {})
                my_sync_generation = int(start_meta.get("sync_generation") or 0) + 1
                start_meta["sync_generation"] = my_sync_generation
                existing.metadata_json = start_meta

        expected_binding_id = existing.id if existing is not None else None
        expected_account_ref = existing.external_account_ref if existing is not None else None
        expected_cred_ref = existing.credential_ref if existing is not None else None
        binding = (
            ConnectorBindingContext(
                workspace_id=existing.workspace_id,
                connector_key=existing.connector_key,  # type: ignore[arg-type]
                status=existing.status,  # type: ignore[arg-type]
                external_account_ref=existing.external_account_ref,
                credential_ref=existing.credential_ref,
                last_synced_at=existing.last_synced_at,
                detail=existing.detail,
                metadata=dict(existing.metadata_json or {}),
            )
            if existing is not None
            else None
        )
        adapter = self.connector_registry.get(connector_key)
        read_result = await adapter.fetch_leads(
            workspace_id,
            binding,
            start_at,
            end_at,
            now=anchor,
            quarantine_invalid=True,
        )
        if read_result.records is None:
            if read_result.status == "unavailable" and expected_binding_id is not None:
                # Persist degraded feed state on live-read failure ONLY if this sync generation
                # is still current, so a late failed fetch can never overwrite a newer successful sync.
                async with self.session_factory() as session, session.begin():
                    failed_row = (
                        await session.execute(
                            select(ReportConnectorBindingRow)
                            .where(
                                ReportConnectorBindingRow.workspace_id == workspace_id,
                                ReportConnectorBindingRow.connector_key == connector_key,
                            )
                            .with_for_update()
                        )
                    ).scalar_one_or_none()
                    if (
                        failed_row is not None
                        and failed_row.id == expected_binding_id
                        and failed_row.external_account_ref == expected_account_ref
                        and failed_row.credential_ref == expected_cred_ref
                        and int((failed_row.metadata_json or {}).get("sync_generation") or 0) == my_sync_generation
                    ):
                        meta = dict(failed_row.metadata_json or {})
                        meta["coverage_complete"] = False
                        meta.pop("synced_window_start", None)
                        meta.pop("synced_window_end", None)
                        failed_row.metadata_json = meta
                        failed_row.status = "unavailable"
                        failed_row.detail = read_result.detail or "Live feed sync failed."
                        failed_row.updated_at = anchor
            return {
                "connector_key": connector_key,
                "synced": False,
                "status": read_result.status,
                "ingested_count": None,
                "updated_count": 0,
                "removed_count": 0,
                "quarantined_count": read_result.quarantined_count,
                "coverage_complete": False,
                "detail": read_result.detail,
            }

        synced_at = _utc_dt(read_result.synced_at) if read_result.synced_at is not None else anchor
        ingested = 0
        updated = 0
        removed = 0
        quarantined = read_result.quarantined_count
        seen_row_ids: set[str] = set()
        batch_key_counts: dict[str, int] = {}
        async with self.session_factory() as session, session.begin():
            # Fence sync writes under the binding row lock BEFORE mutating any leads:
            # if the binding was removed, rebound, or superseded by a newer sync generation,
            # abandon the stale fetch result cleanly without mutating newer leads or coverage.
            row_to_update = (
                await session.execute(
                    select(ReportConnectorBindingRow)
                    .where(
                        ReportConnectorBindingRow.workspace_id == workspace_id,
                        ReportConnectorBindingRow.connector_key == connector_key,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if (
                row_to_update is None
                or row_to_update.id != expected_binding_id
                or row_to_update.external_account_ref != expected_account_ref
                or row_to_update.credential_ref != expected_cred_ref
                or int((row_to_update.metadata_json or {}).get("sync_generation") or 0) != my_sync_generation
            ):
                return {
                    "connector_key": connector_key,
                    "synced": False,
                    "status": "pending",
                    "ingested_count": None,
                    "updated_count": 0,
                    "removed_count": 0,
                    "quarantined_count": 0,
                    "coverage_complete": False,
                    "detail": "Connector binding or sync generation changed during sync; abandoned stale fetch result.",
                }

            for item in read_result.records:
                lead_name = str(item.get("lead_name") or "").strip()
                if not lead_name:
                    quarantined += 1
                    continue
                raw_occurred = item.get("occurred_at")
                occurred_at: datetime | None = None
                if isinstance(raw_occurred, datetime):
                    occurred_at = _utc_dt(raw_occurred)
                elif isinstance(raw_occurred, str) and raw_occurred.strip():
                    try:
                        occurred_at = _utc_dt(datetime.fromisoformat(raw_occurred.strip().replace("Z", "+00:00")))
                    except ValueError:
                        occurred_at = None
                if occurred_at is None or occurred_at < start_at or occurred_at > end_at:
                    # Never fabricate dates or persist records outside the requested sync window.
                    quarantined += 1
                    continue

                try:
                    category = validate_lead_category(item.get("lead_type"))
                except ValueError:
                    # Quarantine invalid or non-lead categories rather than aborting sync.
                    quarantined += 1
                    continue
                channel_val = (str(item.get("channel") or connector_key).strip() or "unknown")[:64]
                campaign_val = str(item.get("campaign_name") or "").strip()[:255]
                notes_val = str(item.get("notes") or "").strip()
                match_status = str(item.get("match_status") or "pending_verification")
                if match_status not in VALID_MATCH_STATUSES:
                    match_status = "pending_verification"
                match_confidence = str(item.get("match_confidence") or "unverified")
                if match_confidence not in VALID_MATCH_CONFIDENCES:
                    match_confidence = "unverified"

                raw_ext_id = str(item.get("external_lead_id")).strip()[:128] if item.get("external_lead_id") else ""
                canonical_id = str(item.get("canonical_lead_id")).strip()[:128] if item.get("canonical_lead_id") else None
                if raw_ext_id:
                    ext_id = raw_ext_id
                else:
                    # Deterministic fallback deduplication key when provider omits external_lead_id.
                    fp_src = f"{connector_key}|{category}|{channel_val.lower()}|{campaign_val.lower()}|{lead_name.lower()}|{occurred_at.isoformat()}|{canonical_id or ''}"
                    base_fp = f"syn:{hashlib.sha256(fp_src.encode('utf-8')).hexdigest()[:32]}"
                    occ_idx = batch_key_counts.get(base_fp, 0) + 1
                    batch_key_counts[base_fp] = occ_idx
                    ext_id = base_fp if occ_idx == 1 else f"{base_fp}#{occ_idx}"

                dup = (
                    await session.execute(
                        select(ReportLeadRecordRow)
                        .where(
                            ReportLeadRecordRow.workspace_id == workspace_id,
                            ReportLeadRecordRow.source_connector == connector_key,
                            ReportLeadRecordRow.external_lead_id == ext_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if dup is not None:
                    seen_row_ids.add(dup.id)
                    changed = False
                    for attr, new_val in (
                        ("lead_name", lead_name[:255]),
                        ("lead_type", category),
                        ("channel", channel_val),
                        ("campaign_name", campaign_val),
                        ("canonical_lead_id", canonical_id),
                        ("match_status", match_status),
                        ("match_confidence", match_confidence),
                        ("occurred_at", occurred_at),
                        ("notes", notes_val),
                    ):
                        cur_val = getattr(dup, attr)
                        if attr == "occurred_at" and isinstance(cur_val, datetime):
                            cur_val = _utc_dt(cur_val)
                        if cur_val != new_val:
                            setattr(dup, attr, new_val)
                            changed = True
                    if changed:
                        dup.updated_at = synced_at
                        updated += 1
                    continue

                new_id = str(uuid.uuid4())
                seen_row_ids.add(new_id)
                session.add(
                    ReportLeadRecordRow(
                        id=new_id,
                        workspace_id=workspace_id,
                        lead_name=lead_name[:255],
                        lead_type=category,
                        channel=channel_val,
                        source_connector=connector_key,
                        campaign_name=campaign_val,
                        external_lead_id=ext_id,
                        canonical_lead_id=canonical_id,
                        match_status=match_status,
                        match_confidence=match_confidence,
                        occurred_at=occurred_at,
                        notes=notes_val,
                        created_at=synced_at,
                        updated_at=synced_at,
                    )
                )
                ingested += 1

            # Reconcile window against completed fetch: remove records in [start_at, end_at]
            # no longer returned upstream, only when the fetch had zero quarantined rows.
            if quarantined == 0:
                await session.flush()
                stale_conditions = [
                    ReportLeadRecordRow.workspace_id == workspace_id,
                    ReportLeadRecordRow.source_connector == connector_key,
                    ReportLeadRecordRow.occurred_at >= start_at,
                    ReportLeadRecordRow.occurred_at <= end_at,
                ]
                if seen_row_ids:
                    stale_conditions.append(ReportLeadRecordRow.id.notin_(seen_row_ids))
                del_res = await session.execute(
                    delete(ReportLeadRecordRow).where(*stale_conditions).execution_options(synchronize_session=False)
                )
                removed = int(del_res.rowcount or 0)

            meta = dict(row_to_update.metadata_json or {})
            if quarantined > 0:
                # Incomplete coverage: do not mark window verified while records were quarantined.
                meta.pop("synced_window_start", None)
                meta.pop("synced_window_end", None)
                meta["coverage_complete"] = False
                meta["quarantined_count"] = quarantined
                row_to_update.detail = (
                    f"Sync incomplete: {quarantined} undated or invalid lead record(s) quarantined; "
                    "resolve rejected records before period counts are fully verified."
                )
            else:
                cov_start = start_at
                cov_end = end_at
                prev_s_raw = meta.get("synced_window_start")
                prev_e_raw = meta.get("synced_window_end")
                if (
                    meta.get("coverage_complete", True) is not False
                    and isinstance(prev_s_raw, str)
                    and isinstance(prev_e_raw, str)
                ):
                    try:
                        prev_s = _utc_dt(datetime.fromisoformat(prev_s_raw.replace("Z", "+00:00")))
                        prev_e = _utc_dt(datetime.fromisoformat(prev_e_raw.replace("Z", "+00:00")))
                        if prev_s <= cov_end and cov_start <= prev_e:
                            cov_start = min(prev_s, cov_start)
                            cov_end = max(prev_e, cov_end)
                    except ValueError:
                        pass
                meta["synced_window_start"] = cov_start.isoformat()
                meta["synced_window_end"] = cov_end.isoformat()
                meta["coverage_complete"] = True
                meta["quarantined_count"] = 0
                row_to_update.detail = read_result.detail
            row_to_update.metadata_json = meta
            row_to_update.status = "connected"
            row_to_update.last_synced_at = synced_at
            row_to_update.updated_at = synced_at
        return {
            "connector_key": connector_key,
            "synced": True,
            "status": "connected",
            "ingested_count": ingested,
            "updated_count": updated,
            "removed_count": removed,
            "quarantined_count": quarantined,
            "coverage_complete": quarantined == 0,
            "detail": (
                f"Sync incomplete: {quarantined} record(s) quarantined."
                if quarantined > 0
                else read_result.detail
            ),
        }

    async def _load_comments_by_doc(
        self,
        session: AsyncSession,
        workspace_id: str,
        doc_ids: list[str],
    ) -> dict[str, list[dict[str, Any]]]:
        if not doc_ids:
            return {}
        rows = (
            await session.scalars(
                select(ReportReviewDocCommentRow)
                .where(
                    ReportReviewDocCommentRow.workspace_id == workspace_id,
                    ReportReviewDocCommentRow.review_doc_id.in_(doc_ids),
                )
                .order_by(ReportReviewDocCommentRow.created_at.asc(), ReportReviewDocCommentRow.id.asc())
            )
        ).all()
        grouped: dict[str, list[dict[str, Any]]] = {}
        for c in rows:
            grouped.setdefault(c.review_doc_id, []).append(_comment_row_to_dict(c))
        return grouped

    async def list_review_docs(
        self,
        workspace_id: str,
        *,
        period: ReportingPeriod | None = None,
        status: ReviewDocStatus | None = None,
    ) -> list[dict[str, Any]]:
        await self.ensure_tables()
        if period is not None and period not in VALID_PERIODS:
            raise ValueError(f"Unsupported reporting period: {period}")
        if status is not None and status not in VALID_REVIEW_DOC_STATUSES:
            raise ValueError(f"Unsupported review doc status: {status}")
        filters = [ReportReviewDocRow.workspace_id == workspace_id]
        if period is not None:
            filters.append(ReportReviewDocRow.period_key == period)
        if status is not None:
            filters.append(ReportReviewDocRow.status == status)
        async with self.session_factory() as session:
            rows = (await session.scalars(select(ReportReviewDocRow).where(*filters).order_by(ReportReviewDocRow.created_at.desc(), ReportReviewDocRow.id.desc()))).all()
            comments_map = await self._load_comments_by_doc(session, workspace_id, [r.id for r in rows])
        return [_review_doc_to_dict(row, comments=comments_map.get(row.id)) for row in rows]

    async def get_review_doc(self, workspace_id: str, doc_id: str) -> dict[str, Any] | None:
        await self.ensure_tables()
        async with self.session_factory() as session:
            row = (
                await session.execute(
                    select(ReportReviewDocRow).where(
                        ReportReviewDocRow.id == doc_id,
                        ReportReviewDocRow.workspace_id == workspace_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            comments_map = await self._load_comments_by_doc(session, workspace_id, [row.id])
        return _review_doc_to_dict(row, comments=comments_map.get(row.id))

    async def create_review_doc(
        self,
        workspace_id: str,
        *,
        title: str,
        doc_url: str,
        period_key: ReportingPeriod,
        created_by: str,
    ) -> dict[str, Any]:
        await self.ensure_tables()
        cleaned_title = title.strip()
        if not cleaned_title:
            raise ValueError("Review document title is required")
        if len(cleaned_title) > 255:
            raise ValueError("Review document title must be at most 255 characters")
        if period_key not in VALID_PERIODS:
            raise ValueError(f"Unsupported reporting period: {period_key}")
        validated_url = validate_google_doc_url(doc_url)
        now = datetime.now(UTC)
        row = ReportReviewDocRow(
            id=str(uuid.uuid4()),
            workspace_id=workspace_id,
            title=cleaned_title,
            doc_url=validated_url,
            period_key=period_key,
            status="pending_review",
            created_by=created_by,
            decided_by=None,
            decided_at=None,
            comments_json=[],
            created_at=now,
            updated_at=now,
        )
        async with self.session_factory() as session, session.begin():
            session.add(row)
        return _review_doc_to_dict(row)

    async def update_review_doc(
        self,
        workspace_id: str,
        doc_id: str,
        *,
        actor_id: str,
        actor_label: str,
        status: ReviewDocStatus | None = None,
        comment: str | None = None,
    ) -> dict[str, Any] | None:
        await self.ensure_tables()
        cleaned_comment = comment.strip() if comment is not None else ""
        if status is None and not cleaned_comment:
            raise ValueError("Provide a status update or a non-empty comment")
        if status is not None and status not in VALID_REVIEW_DOC_STATUSES:
            raise ValueError(f"Unsupported review doc status: {status}")
        if len(cleaned_comment) > 4000:
            raise ValueError("Comment must be at most 4000 characters")
        now = datetime.now(UTC)
        async with self.session_factory() as session, session.begin():
            row = (
                await session.execute(
                    select(ReportReviewDocRow)
                    .where(
                        ReportReviewDocRow.id == doc_id,
                        ReportReviewDocRow.workspace_id == workspace_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            if cleaned_comment:
                session.add(
                    ReportReviewDocCommentRow(
                        id=str(uuid.uuid4()),
                        review_doc_id=row.id,
                        workspace_id=workspace_id,
                        author_id=actor_id,
                        author_label=(actor_label.strip() or "Team member")[:128],
                        body=cleaned_comment,
                        created_at=now,
                    )
                )
                await session.flush()
            if status is not None:
                row.status = status
                if status in ("approved", "needs_edits"):
                    row.decided_by = actor_id
                    row.decided_at = now
                else:
                    row.decided_by = None
                    row.decided_at = None
            row.updated_at = now
            comments_map = await self._load_comments_by_doc(session, workspace_id, [row.id])
            return _review_doc_to_dict(row, comments=comments_map.get(row.id))
