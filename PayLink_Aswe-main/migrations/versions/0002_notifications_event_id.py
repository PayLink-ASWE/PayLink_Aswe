"""Add durable notification dedupe key and last delivery error.

Revision ID: 0002_notifications_event_id
Revises: 0001_initial_schema
Create Date: 2026-12-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_notifications_event_id"
down_revision: str | Sequence[str] | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # batch_alter_table keeps SQLite compatible while emitting plain ALTER TABLE
    # statements on PostgreSQL.
    with op.batch_alter_table("notifications") as batch_op:
        batch_op.add_column(
            sa.Column("event_id", sa.String(length=100), nullable=True)
        )
        batch_op.add_column(sa.Column("last_error", sa.Text(), nullable=True))
        batch_op.create_unique_constraint(
            "uq_notifications_event_id_channel",
            ["event_id", "channel"],
        )


def downgrade() -> None:
    with op.batch_alter_table("notifications") as batch_op:
        batch_op.drop_constraint(
            "uq_notifications_event_id_channel",
            type_="unique",
        )
        batch_op.drop_column("last_error")
        batch_op.drop_column("event_id")
