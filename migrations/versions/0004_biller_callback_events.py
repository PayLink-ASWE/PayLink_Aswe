"""Add durable biller callback events table for FR-14 deduplication.

Revision ID: 0004_biller_callback_events
Revises: 0003_reconciliation_runs_items
Create Date: 2026-12-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_biller_callback_events"
down_revision: str | Sequence[str] | None = "0003_reconciliation_runs_items"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "biller_callback_events",
        sa.Column("id", BigIntPK, autoincrement=True, nullable=False),
        sa.Column("biller_code", sa.String(length=50), nullable=False),
        sa.Column("event_id", sa.String(length=120), nullable=False),
        sa.Column("payment_reference", sa.String(length=64), nullable=False),
        sa.Column("outcome", sa.String(length=20), nullable=False),
        sa.Column("provider_reference", sa.String(length=100), nullable=True),
        sa.Column(
            "processing_status",
            sa.String(length=20),
            server_default="CLAIMED",
            nullable=False,
        ),
        sa.Column("payment_state", sa.String(length=30), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "processing_status IN ('CLAIMED', 'PROCESSED')",
            name=op.f(
                "ck_biller_callback_events_valid_callback_processing_status"
            ),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_biller_callback_events")),
        sa.UniqueConstraint(
            "biller_code",
            "event_id",
            name="uq_biller_callback_events_biller_event",
        ),
    )
    op.create_index(
        op.f("ix_biller_callback_events_payment_reference"),
        "biller_callback_events",
        ["payment_reference"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_biller_callback_events_payment_reference"),
        table_name="biller_callback_events",
    )
    op.drop_table("biller_callback_events")
