"""Initial schema for all 14 PayLink core tables (ER-Diagram baseline).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-06
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    # 1. users
    op.create_table(
        "users",
        sa.Column("id", BigIntPK, autoincrement=True, nullable=False),
        sa.Column("phone_number", sa.String(length=20), nullable=False),
        sa.Column("email", sa.String(length=100), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("full_name", sa.String(length=150), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column(
            "status", sa.String(length=20), server_default="ACTIVE", nullable=False
        ),
        sa.Column("blocked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "role IN ('CUSTOMER', 'AGENT', 'ADMIN', 'SUPPORT', 'SYSTEM')",
            name=op.f("ck_users_valid_user_role"),
        ),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'BLOCKED', 'PENDING')",
            name=op.f("ck_users_valid_user_status"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
        sa.UniqueConstraint("phone_number", name=op.f("uq_users_phone_number")),
    )

    # 2. customers
    op.create_table(
        "customers",
        sa.Column("id", BigIntPK, nullable=False),
        sa.Column(
            "verification_level",
            sa.String(length=20),
            server_default="BASIC",
            nullable=False,
        ),
        sa.Column("national_id", sa.String(length=14), nullable=True),
        sa.Column("kyc_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "daily_payment_limit",
            sa.Numeric(precision=12, scale=2),
            server_default="5000.00",
            nullable=False,
        ),
        sa.CheckConstraint(
            "verification_level IN ('BASIC', 'VERIFIED')",
            name=op.f("ck_customers_valid_verification_level"),
        ),
        sa.CheckConstraint(
            "daily_payment_limit > 0",
            name=op.f("ck_customers_positive_daily_payment_limit"),
        ),
        sa.ForeignKeyConstraint(
            ["id"],
            ["users.id"],
            name=op.f("fk_customers_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customers")),
        sa.UniqueConstraint("national_id", name=op.f("uq_customers_national_id")),
    )

    # 3. agents
    op.create_table(
        "agents",
        sa.Column("id", BigIntPK, nullable=False),
        sa.Column("agency_name", sa.String(length=150), nullable=False),
        sa.Column("terminal_id", sa.String(length=50), nullable=False),
        sa.Column(
            "commission_rate",
            sa.Numeric(precision=5, scale=4),
            server_default="0.4000",
            nullable=False,
        ),
        sa.Column("location_address", sa.String(length=255), nullable=True),
        sa.CheckConstraint(
            "commission_rate >= 0 AND commission_rate <= 1",
            name=op.f("ck_agents_valid_commission_rate"),
        ),
        sa.ForeignKeyConstraint(
            ["id"],
            ["users.id"],
            name=op.f("fk_agents_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agents")),
        sa.UniqueConstraint("terminal_id", name=op.f("uq_agents_terminal_id")),
    )

    # 4. wallets (zero mutable balance columns)
    op.create_table(
        "wallets",
        sa.Column("id", BigIntPK, autoincrement=True, nullable=False),
        sa.Column("user_id", BigIntPK, nullable=False),
        sa.Column(
            "currency", sa.String(length=3), server_default="EGP", nullable=False
        ),
        sa.Column(
            "status", sa.String(length=20), server_default="ACTIVE", nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "currency = 'EGP'",
            name=op.f("ck_wallets_valid_wallet_currency"),
        ),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'FROZEN', 'CLOSED')",
            name=op.f("ck_wallets_valid_wallet_status"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_wallets_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_wallets")),
        sa.UniqueConstraint("user_id", name=op.f("uq_wallets_user_id")),
    )

    # 5. billers
    op.create_table(
        "billers",
        sa.Column("id", BigIntPK, autoincrement=True, nullable=False),
        sa.Column("biller_code", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("category", sa.String(length=30), nullable=False),
        sa.Column("protocol", sa.String(length=30), nullable=False),
        sa.Column(
            "status", sa.String(length=20), server_default="ACTIVE", nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "category IN ('ELECTRICITY', 'WATER', 'MOBILE', 'INTERNET')",
            name=op.f("ck_billers_valid_biller_category"),
        ),
        sa.CheckConstraint(
            "protocol IN ('REST_JSON', 'SOAP_XML', 'REST_ASYNC', 'BATCH_CSV')",
            name=op.f("ck_billers_valid_biller_protocol"),
        ),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'DISABLED')",
            name=op.f("ck_billers_valid_biller_status"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_billers")),
        sa.UniqueConstraint("biller_code", name=op.f("uq_billers_biller_code")),
    )

    # 6. biller_services
    op.create_table(
        "biller_services",
        sa.Column("id", BigIntPK, autoincrement=True, nullable=False),
        sa.Column("biller_id", BigIntPK, nullable=False),
        sa.Column("service_code", sa.String(length=50), nullable=False),
        sa.Column("service_name", sa.String(length=100), nullable=False),
        sa.Column("min_amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("max_amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("required_fields_spec", sa.Text(), nullable=False),
        sa.Column(
            "status", sa.String(length=20), server_default="ACTIVE", nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "min_amount >= 5.00",
            name=op.f("ck_biller_services_valid_service_min_amount"),
        ),
        sa.CheckConstraint(
            "max_amount <= 10000.00",
            name=op.f("ck_biller_services_valid_service_max_amount"),
        ),
        sa.CheckConstraint(
            "max_amount >= min_amount",
            name=op.f("ck_biller_services_valid_service_amount_range"),
        ),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'DISABLED')",
            name=op.f("ck_biller_services_valid_service_status"),
        ),
        sa.ForeignKeyConstraint(
            ["biller_id"],
            ["billers.id"],
            name=op.f("fk_biller_services_biller_id_billers"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_biller_services")),
        sa.UniqueConstraint(
            "biller_id", "service_code", name="uq_biller_service_code"
        ),
    )
    op.create_index(
        op.f("ix_biller_services_biller_id"),
        "biller_services",
        ["biller_id"],
        unique=False,
    )

    # 7. fee_rules
    op.create_table(
        "fee_rules",
        sa.Column("id", BigIntPK, autoincrement=True, nullable=False),
        sa.Column("biller_id", BigIntPK, nullable=True),
        sa.Column("service_id", BigIntPK, nullable=True),
        sa.Column("fee_type", sa.String(length=30), nullable=False),
        sa.Column("fixed_amount", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("percentage_rate", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("min_fee", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("tier_threshold", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("tier_below_fee", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("tier_above_fee", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column(
            "is_promotional",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column("promo_start_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("promo_end_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status", sa.String(length=20), server_default="ACTIVE", nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "fee_type IN ('FIXED', 'PERCENTAGE', 'TIERED')",
            name=op.f("ck_fee_rules_valid_fee_type"),
        ),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'INACTIVE')",
            name=op.f("ck_fee_rules_valid_fee_rule_status"),
        ),
        sa.ForeignKeyConstraint(
            ["biller_id"],
            ["billers.id"],
            name=op.f("fk_fee_rules_biller_id_billers"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["service_id"],
            ["biller_services.id"],
            name=op.f("fk_fee_rules_service_id_biller_services"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fee_rules")),
    )
    op.create_index(
        op.f("ix_fee_rules_biller_id"), "fee_rules", ["biller_id"], unique=False
    )
    op.create_index(
        op.f("ix_fee_rules_service_id"), "fee_rules", ["service_id"], unique=False
    )

    # 8. payments
    op.create_table(
        "payments",
        sa.Column("id", BigIntPK, autoincrement=True, nullable=False),
        sa.Column("payment_reference", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=64), nullable=False),
        sa.Column("wallet_id", BigIntPK, nullable=False),
        sa.Column("biller_id", BigIntPK, nullable=False),
        sa.Column("service_id", BigIntPK, nullable=False),
        sa.Column("agent_id", BigIntPK, nullable=True),
        sa.Column("biller_reference", sa.String(length=100), nullable=True),
        sa.Column("customer_account_number", sa.String(length=100), nullable=False),
        sa.Column("bill_amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("service_fee", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "agent_commission",
            sa.Numeric(precision=12, scale=2),
            server_default="0.00",
            nullable=False,
        ),
        sa.Column("total_amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "currency", sa.String(length=3), server_default="EGP", nullable=False
        ),
        sa.Column(
            "current_state",
            sa.String(length=30),
            server_default="Initiated",
            nullable=False,
        ),
        sa.Column("retry_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "bill_amount > 0", name=op.f("ck_payments_positive_bill_amount")
        ),
        sa.CheckConstraint(
            "service_fee >= 0", name=op.f("ck_payments_nonnegative_service_fee")
        ),
        sa.CheckConstraint(
            "agent_commission >= 0",
            name=op.f("ck_payments_nonnegative_agent_commission"),
        ),
        sa.CheckConstraint(
            "total_amount > 0", name=op.f("ck_payments_positive_total_amount")
        ),
        sa.CheckConstraint(
            "currency = 'EGP'", name=op.f("ck_payments_valid_payment_currency")
        ),
        sa.CheckConstraint(
            "current_state IN ("
            "'Initiated', 'FundsHeld', 'SentToBiller', 'Completed', "
            "'Failed', 'Unknown', 'Rejected', 'Refunded'"
            ")",
            name=op.f("ck_payments_valid_payment_state"),
        ),
        sa.CheckConstraint(
            "retry_count >= 0 AND retry_count <= 3",
            name=op.f("ck_payments_valid_payment_retry_count"),
        ),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["agents.id"],
            name=op.f("fk_payments_agent_id_agents"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["biller_id"],
            ["billers.id"],
            name=op.f("fk_payments_biller_id_billers"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["service_id"],
            ["biller_services.id"],
            name=op.f("fk_payments_service_id_biller_services"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["wallet_id"],
            ["wallets.id"],
            name=op.f("fk_payments_wallet_id_wallets"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payments")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_payments_idempotency_key")),
        sa.UniqueConstraint(
            "payment_reference", name=op.f("uq_payments_payment_reference")
        ),
    )
    op.create_index(
        op.f("ix_payments_agent_id"), "payments", ["agent_id"], unique=False
    )
    op.create_index(
        op.f("ix_payments_biller_id"), "payments", ["biller_id"], unique=False
    )
    op.create_index(
        op.f("ix_payments_current_state"), "payments", ["current_state"], unique=False
    )
    op.create_index(
        op.f("ix_payments_service_id"), "payments", ["service_id"], unique=False
    )
    op.create_index(
        op.f("ix_payments_wallet_id"), "payments", ["wallet_id"], unique=False
    )

    # 9. payment_state_history
    op.create_table(
        "payment_state_history",
        sa.Column("id", BigIntPK, autoincrement=True, nullable=False),
        sa.Column("payment_id", BigIntPK, nullable=False),
        sa.Column("from_state", sa.String(length=30), nullable=True),
        sa.Column("to_state", sa.String(length=30), nullable=False),
        sa.Column("transition_event", sa.String(length=100), nullable=False),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["payment_id"],
            ["payments.id"],
            name=op.f("fk_payment_state_history_payment_id_payments"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_state_history")),
    )
    op.create_index(
        op.f("ix_payment_state_history_payment_id"),
        "payment_state_history",
        ["payment_id"],
        unique=False,
    )

    # 10. ledger_entries (immutable double-entry ledger)
    op.create_table(
        "ledger_entries",
        sa.Column("id", BigIntPK, autoincrement=True, nullable=False),
        sa.Column("wallet_id", BigIntPK, nullable=False),
        sa.Column("entry_type", sa.String(length=10), nullable=False),
        sa.Column("balance_type", sa.String(length=15), nullable=False),
        sa.Column("operation_type", sa.String(length=30), nullable=False),
        sa.Column("amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "currency", sa.String(length=3), server_default="EGP", nullable=False
        ),
        sa.Column("reference_id", sa.String(length=100), nullable=False),
        sa.Column("payment_id", BigIntPK, nullable=True),
        sa.Column("description", sa.String(length=255), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "entry_type IN ('CREDIT', 'DEBIT')",
            name=op.f("ck_ledger_entries_valid_entry_type"),
        ),
        sa.CheckConstraint(
            "balance_type IN ('AVAILABLE', 'HELD')",
            name=op.f("ck_ledger_entries_valid_balance_type"),
        ),
        sa.CheckConstraint(
            "operation_type IN ("
            "'TOPUP', 'PAYMENT_HOLD', 'HOLD_RELEASE', "
            "'PAYMENT_SETTLE', 'FEE_CHARGE', 'COMMISSION_CREDIT', 'REFUND'"
            ")",
            name=op.f("ck_ledger_entries_valid_operation_type"),
        ),
        sa.CheckConstraint(
            "amount > 0",
            name=op.f("ck_ledger_entries_positive_ledger_amount"),
        ),
        sa.CheckConstraint(
            "currency = 'EGP'",
            name=op.f("ck_ledger_entries_valid_ledger_currency"),
        ),
        sa.ForeignKeyConstraint(
            ["payment_id"],
            ["payments.id"],
            name=op.f("fk_ledger_entries_payment_id_payments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["wallet_id"],
            ["wallets.id"],
            name=op.f("fk_ledger_entries_wallet_id_wallets"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ledger_entries")),
        sa.UniqueConstraint(
            "wallet_id",
            "entry_type",
            "balance_type",
            "operation_type",
            "reference_id",
            name="uq_ledger_entries_idempotent_op",
        ),
    )
    op.create_index(
        op.f("ix_ledger_entries_payment_id"),
        "ledger_entries",
        ["payment_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_ledger_entries_reference_id"),
        "ledger_entries",
        ["reference_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_ledger_entries_wallet_id"),
        "ledger_entries",
        ["wallet_id"],
        unique=False,
    )

    # 11. notifications
    op.create_table(
        "notifications",
        sa.Column("id", BigIntPK, autoincrement=True, nullable=False),
        sa.Column("user_id", BigIntPK, nullable=False),
        sa.Column("payment_id", BigIntPK, nullable=True),
        sa.Column("channel", sa.String(length=10), nullable=False),
        sa.Column("recipient", sa.String(length=100), nullable=False),
        sa.Column("message_body", sa.Text(), nullable=False),
        sa.Column(
            "status", sa.String(length=20), server_default="PENDING", nullable=False
        ),
        sa.Column("retry_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_retries", sa.Integer(), server_default="3", nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "channel IN ('SMS', 'PUSH', 'EMAIL')",
            name=op.f("ck_notifications_valid_notification_channel"),
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'SENT', 'FAILED', 'UNDELIVERED')",
            name=op.f("ck_notifications_valid_notification_status"),
        ),
        sa.CheckConstraint(
            "retry_count >= 0",
            name=op.f("ck_notifications_nonnegative_notification_retry"),
        ),
        sa.CheckConstraint(
            "max_retries >= 0",
            name=op.f("ck_notifications_nonnegative_notification_max_retries"),
        ),
        sa.ForeignKeyConstraint(
            ["payment_id"],
            ["payments.id"],
            name=op.f("fk_notifications_payment_id_payments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_notifications_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
    )
    op.create_index(
        op.f("ix_notifications_payment_id"),
        "notifications",
        ["payment_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notifications_user_id"), "notifications", ["user_id"], unique=False
    )

    # 12. settlement_records
    op.create_table(
        "settlement_records",
        sa.Column("id", BigIntPK, autoincrement=True, nullable=False),
        sa.Column("biller_id", BigIntPK, nullable=False),
        sa.Column("settlement_file_name", sa.String(length=150), nullable=False),
        sa.Column("settlement_date", sa.Date(), nullable=False),
        sa.Column("biller_payment_reference", sa.String(length=100), nullable=False),
        sa.Column("paylink_payment_id", BigIntPK, nullable=True),
        sa.Column("amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("reconciliation_status", sa.String(length=30), nullable=False),
        sa.Column("discrepancy_details", sa.Text(), nullable=True),
        sa.Column(
            "processed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "reconciliation_status IN ("
            "'MATCHED', 'DISCREPANCY_AMOUNT', "
            "'MISSING_IN_PAYLINK', 'MISSING_IN_BILLER'"
            ")",
            name=op.f("ck_settlement_records_valid_reconciliation_status"),
        ),
        sa.ForeignKeyConstraint(
            ["biller_id"],
            ["billers.id"],
            name=op.f("fk_settlement_records_biller_id_billers"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["paylink_payment_id"],
            ["payments.id"],
            name=op.f("fk_settlement_records_paylink_payment_id_payments"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_settlement_records")),
    )
    op.create_index(
        op.f("ix_settlement_records_biller_id"),
        "settlement_records",
        ["biller_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_settlement_records_biller_payment_reference"),
        "settlement_records",
        ["biller_payment_reference"],
        unique=False,
    )
    op.create_index(
        op.f("ix_settlement_records_paylink_payment_id"),
        "settlement_records",
        ["paylink_payment_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_settlement_records_settlement_date"),
        "settlement_records",
        ["settlement_date"],
        unique=False,
    )

    # 13. audit_log
    op.create_table(
        "audit_log",
        sa.Column("id", BigIntPK, autoincrement=True, nullable=False),
        sa.Column("actor_id", BigIntPK, nullable=True),
        sa.Column("actor_role", sa.String(length=20), nullable=False),
        sa.Column("action", sa.String(length=100), nullable=False),
        sa.Column("entity_name", sa.String(length=50), nullable=False),
        sa.Column("entity_id", sa.String(length=100), nullable=False),
        sa.Column("change_details", sa.Text(), nullable=True),
        sa.Column("ip_address", sa.String(length=45), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "actor_role IN ('CUSTOMER', 'AGENT', 'ADMIN', 'SUPPORT', 'SYSTEM')",
            name=op.f("ck_audit_log_valid_audit_actor_role"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_audit_log_actor_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_log")),
    )
    op.create_index(
        op.f("ix_audit_log_action"), "audit_log", ["action"], unique=False
    )
    op.create_index(
        op.f("ix_audit_log_actor_id"), "audit_log", ["actor_id"], unique=False
    )
    op.create_index(
        op.f("ix_audit_log_created_at"), "audit_log", ["created_at"], unique=False
    )

    # 14. refund_requests
    op.create_table(
        "refund_requests",
        sa.Column("id", BigIntPK, autoincrement=True, nullable=False),
        sa.Column("payment_id", BigIntPK, nullable=False),
        sa.Column("customer_id", BigIntPK, nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "status", sa.String(length=20), server_default="PENDING", nullable=False
        ),
        sa.Column("reviewed_by", BigIntPK, nullable=True),
        sa.Column("decision_notes", sa.Text(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'APPROVED', 'REJECTED')",
            name=op.f("ck_refund_requests_valid_refund_request_status"),
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name=op.f("fk_refund_requests_customer_id_customers"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["payment_id"],
            ["payments.id"],
            name=op.f("fk_refund_requests_payment_id_payments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"],
            ["users.id"],
            name=op.f("fk_refund_requests_reviewed_by_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_refund_requests")),
        sa.UniqueConstraint("payment_id", name=op.f("uq_refund_requests_payment_id")),
    )
    op.create_index(
        op.f("ix_refund_requests_customer_id"),
        "refund_requests",
        ["customer_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_refund_requests_customer_id"), table_name="refund_requests")
    op.drop_table("refund_requests")

    op.drop_index(op.f("ix_audit_log_created_at"), table_name="audit_log")
    op.drop_index(op.f("ix_audit_log_actor_id"), table_name="audit_log")
    op.drop_index(op.f("ix_audit_log_action"), table_name="audit_log")
    op.drop_table("audit_log")

    op.drop_index(
        op.f("ix_settlement_records_settlement_date"), table_name="settlement_records"
    )
    op.drop_index(
        op.f("ix_settlement_records_paylink_payment_id"),
        table_name="settlement_records",
    )
    op.drop_index(
        op.f("ix_settlement_records_biller_payment_reference"),
        table_name="settlement_records",
    )
    op.drop_index(
        op.f("ix_settlement_records_biller_id"), table_name="settlement_records"
    )
    op.drop_table("settlement_records")

    op.drop_index(op.f("ix_notifications_user_id"), table_name="notifications")
    op.drop_index(op.f("ix_notifications_payment_id"), table_name="notifications")
    op.drop_table("notifications")

    op.drop_index(op.f("ix_ledger_entries_wallet_id"), table_name="ledger_entries")
    op.drop_index(op.f("ix_ledger_entries_reference_id"), table_name="ledger_entries")
    op.drop_index(op.f("ix_ledger_entries_payment_id"), table_name="ledger_entries")
    op.drop_table("ledger_entries")

    op.drop_index(
        op.f("ix_payment_state_history_payment_id"), table_name="payment_state_history"
    )
    op.drop_table("payment_state_history")

    op.drop_index(op.f("ix_payments_wallet_id"), table_name="payments")
    op.drop_index(op.f("ix_payments_service_id"), table_name="payments")
    op.drop_index(op.f("ix_payments_current_state"), table_name="payments")
    op.drop_index(op.f("ix_payments_biller_id"), table_name="payments")
    op.drop_index(op.f("ix_payments_agent_id"), table_name="payments")
    op.drop_table("payments")

    op.drop_index(op.f("ix_fee_rules_service_id"), table_name="fee_rules")
    op.drop_index(op.f("ix_fee_rules_biller_id"), table_name="fee_rules")
    op.drop_table("fee_rules")

    op.drop_index(op.f("ix_biller_services_biller_id"), table_name="biller_services")
    op.drop_table("biller_services")

    op.drop_table("billers")
    op.drop_table("wallets")
    op.drop_table("agents")
    op.drop_table("customers")
    op.drop_table("users")
