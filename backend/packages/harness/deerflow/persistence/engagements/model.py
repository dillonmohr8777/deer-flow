"""ORM model for the client engagement record (migration ``0055_client_engagements``).

One row per client. Like ``clients`` it is organization-owned and carries no
``user_id``: ``organization_id`` is the client's own (agency) organization,
copied from ``clients.organization_id`` when the row is created. The engagement
sections are JSON documents whose shape is validated by
``deerflow.persistence.engagements.schema`` before every write.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from deerflow.persistence.base import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class EngagementRow(Base):
    __tablename__ = "client_engagements"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    organization_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False)
    signed_scope: Mapped[dict] = mapped_column(JSON, default=dict)
    kickoff: Mapped[dict] = mapped_column(JSON, default=dict)
    promises: Mapped[list] = mapped_column(JSON, default=list)
    week_plan: Mapped[list] = mapped_column(JSON, default=list)
    work_log: Mapped[list] = mapped_column(JSON, default=list)
    next_call: Mapped[dict] = mapped_column(JSON, default=dict)
    dashboard_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    created_by_user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_by_user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, onupdate=_utc_now)

    __table_args__ = (UniqueConstraint("client_id", name="uq_client_engagements_client_id"),)
