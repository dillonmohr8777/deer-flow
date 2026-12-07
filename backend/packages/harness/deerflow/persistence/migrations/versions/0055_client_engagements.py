"""client_engagements: one engagement record per client (signed scope, kickoff,
promises, week plan, work log).

Revision ID: 0055_client_engagements
Revises: 0054_no_phi_flag

Additive: a new table only. Skips creation when the table already exists
(a fresh database built from ``Base.metadata``), mirroring 0051.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0055_client_engagements"
down_revision: str | Sequence[str] | None = "0054_no_phi_flag"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "client_engagements"
_ORG_INDEX = "ix_client_engagements_organization_id"


def upgrade() -> None:
    if _TABLE in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        _TABLE,
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("organization_id", sa.String(64), nullable=True),
        sa.Column("client_id", sa.String(64), nullable=False),
        sa.Column("signed_scope", sa.JSON(), nullable=False),
        sa.Column("kickoff", sa.JSON(), nullable=False),
        sa.Column("promises", sa.JSON(), nullable=False),
        sa.Column("week_plan", sa.JSON(), nullable=False),
        sa.Column("work_log", sa.JSON(), nullable=False),
        sa.Column("next_call", sa.JSON(), nullable=False),
        sa.Column("dashboard_url", sa.String(1024), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_by_user_id", sa.String(64), nullable=True),
        sa.Column("updated_by_user_id", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("client_id", name="uq_client_engagements_client_id"),
    )
    op.create_index(_ORG_INDEX, _TABLE, ["organization_id"])


def downgrade() -> None:
    if _TABLE in sa.inspect(op.get_bind()).get_table_names():
        op.drop_index(_ORG_INDEX, table_name=_TABLE)
        op.drop_table(_TABLE)
