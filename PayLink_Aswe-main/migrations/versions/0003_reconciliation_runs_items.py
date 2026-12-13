"""Add durable reconciliation runs and reconciliation items.

Revision ID: 0003_reconciliation_runs_items
Revises: 0002_notifications_event_id
Create Date: 2026-12-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_reconciliation_runs_items"
down_revision: str | Sequence[str] | None = "0002_notifications_event_id"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "reconciliation_runs",
        sa.Column("id", BigIntPK, autoincrement=True, nullable=False),
        sa.Column("file_name", sa.String(length=150), nullable=False),
        sa.Column("uploaded_by", BigIntPK, nullable=True),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("error_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("row_errors", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by"],
            ["users.id"],
            name=op.f("fk_reconciliation_runs_uploaded_by_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reconciliation_runs")),
    )

    op.create_table(
        "reconciliation_items",
        sa.Column("id", BigIntPK, autoincrement=True, nullable=False),
        sa.Column("run_id", BigIntPK, nullable=False),
        sa.Column("category", sa.String(length=30), nullable=False),
        sa.Column("payment_ref", sa.String(length=100), nullable=True),
        sa.Column("biller_code", sa.String(length=50), nullable=True),
        sa.Column("biller_reference", sa.String(length=100), nullable=True),
        sa.Column(
            "settlement_amount", sa.Numeric(precision=12, scale=2), nullable=True
        ),
        sa.Column(
            "paylink_amount", sa.Numeric(precision=12, scale=2), nullable=True
        ),
        sa.Column("settlement_status", sa.String(length=20), nullable=True),
        sa.Column("paylink_state", sa.String(length=20), nullable=True),
        sa.Column("note", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "review_status",
            sa.String(length=20),
            server_default="OPEN",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "category IN ("
            "'MATCHED', 'MISSING_AT_BILLER', 'MISSING_AT_PAYLINK', "
            "'AMOUNT_MISMATCH', 'STATUS_MISMATCH'"
            ")",
            name=op.f(
                "ck_reconciliation_items_valid_reconciliation_item_category"
            ),
        ),
        sa.CheckConstraint(
            "review_status IN ('OPEN', 'UNDER_REVIEW', 'RESOLVED')",
            name=op.f(
                "ck_reconciliation_items_valid_reconciliation_item_review_status"
            ),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["reconciliation_runs.id"],
            name=op.f(
                "fk_reconciliation_items_run_id_reconciliation_runs"
            ),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reconciliation_items")),
    )
    op.create_index(
        op.f("ix_reconciliation_items_run_id"),
        "reconciliation_items",
        ["run_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_reconciliation_items_category"),
        "reconciliation_items",
        ["category"],
        unique=False,
    )
    op.create_index(
        op.f("ix_reconciliation_items_payment_ref"),
        "reconciliation_items",
        ["payment_ref"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_reconciliation_items_payment_ref"),
        table_name="reconciliation_items",
    )
    op.drop_index(
        op.f("ix_reconciliation_items_category"),
        table_name="reconciliation_items",
    )
    op.drop_index(
        op.f("ix_reconciliation_items_run_id"),
        table_name="reconciliation_items",
    )
    op.drop_table("reconciliation_items")
    op.drop_table("reconciliation_runs")
