"""Add P2 idempotency fingerprint and Unknown retry metadata."""
from collections.abc import Sequence
import sqlalchemy as sa
from alembic import op

revision: str = "0004_payment_orchestration_fields"
down_revision: str | Sequence[str] | None = "0003_reconciliation_runs_items"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("payments", sa.Column("request_hash", sa.String(length=64), nullable=True))
    op.add_column("payments", sa.Column("provider_reference", sa.String(length=100), nullable=True))
    op.add_column("payments", sa.Column("failure_reason", sa.String(length=255), nullable=True))
    op.add_column("payments", sa.Column("dispatch_timestamp", sa.DateTime(timezone=True), nullable=True))
    op.add_column("payments", sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_payments_next_retry_at", "payments", ["next_retry_at"], unique=False)
    # Backfill existing Phase 1 rows before enforcing the request fingerprint.
    op.execute("UPDATE payments SET request_hash = '0000000000000000000000000000000000000000000000000000000000000000' WHERE request_hash IS NULL")
    with op.batch_alter_table("payments") as batch_op:
        batch_op.alter_column("request_hash", existing_type=sa.String(length=64), nullable=False)


def downgrade() -> None:
    op.drop_index("ix_payments_next_retry_at", table_name="payments")
    op.drop_column("payments", "next_retry_at")
    op.drop_column("payments", "dispatch_timestamp")
    op.drop_column("payments", "failure_reason")
    op.drop_column("payments", "provider_reference")
    op.drop_column("payments", "request_hash")
