from __future__ import annotations

from sqlalchemy import Numeric

import app.models  # noqa: F401
from app.core.database import Base
from app.modules.accounts.models import AgentModel, CustomerModel, UserModel
from app.modules.payments.models import PaymentModel, PaymentStateHistoryModel
from app.modules.wallet.models import LedgerEntryModel, WalletModel

EXPECTED_TABLES = {
    "users",
    "customers",
    "agents",
    "wallets",
    "ledger_entries",
    "billers",
    "biller_services",
    "fee_rules",
    "payments",
    "payment_state_history",
    "refund_requests",
    "notifications",
    "settlement_records",
    "audit_log",
    "reconciliation_runs",
    "reconciliation_items",
    "biller_callback_events",
}


def test_orm_metadata_when_models_imported_then_all_17_tables_registered() -> None:
    assert set(Base.metadata.tables.keys()) == EXPECTED_TABLES


def test_wallets_table_when_inspected_then_has_no_mutable_balance_columns() -> None:
    wallets = Base.metadata.tables["wallets"]
    column_names = set(wallets.columns.keys())
    assert "available_balance" not in column_names
    assert "held_balance" not in column_names
    assert "balance" not in column_names
    assert wallets.columns["user_id"].nullable is False


def test_monetary_columns_when_inspected_then_use_numeric_12_2() -> None:
    monetary_columns = [
        ("customers", "daily_payment_limit"),
        ("ledger_entries", "amount"),
        ("biller_services", "min_amount"),
        ("biller_services", "max_amount"),
        ("payments", "bill_amount"),
        ("payments", "service_fee"),
        ("payments", "agent_commission"),
        ("payments", "total_amount"),
        ("fee_rules", "fixed_amount"),
        ("fee_rules", "min_fee"),
        ("fee_rules", "tier_threshold"),
        ("fee_rules", "tier_below_fee"),
        ("fee_rules", "tier_above_fee"),
        ("settlement_records", "amount"),
        ("reconciliation_items", "settlement_amount"),
        ("reconciliation_items", "paylink_amount"),
    ]
    for table_name, col_name in monetary_columns:
        col = Base.metadata.tables[table_name].columns[col_name]
        assert isinstance(col.type, Numeric), f"{table_name}.{col_name} must be Numeric"
        assert col.type.precision == 12, f"{table_name}.{col_name} precision must be 12"
        assert col.type.scale == 2, f"{table_name}.{col_name} scale must be 2"


def test_rate_columns_when_inspected_then_use_numeric_5_4() -> None:
    for table_name, col_name in [
        ("agents", "commission_rate"),
        ("fee_rules", "percentage_rate"),
    ]:
        col = Base.metadata.tables[table_name].columns[col_name]
        assert isinstance(col.type, Numeric)
        assert col.type.precision == 5
        assert col.type.scale == 4


def test_keys_constraints_and_indexes_when_inspected_then_match_er_diagram() -> None:
    tables = Base.metadata.tables

    # Primary keys
    for table_name in EXPECTED_TABLES:
        pk_cols = [c.name for c in tables[table_name].primary_key.columns]
        assert pk_cols == ["id"], f"{table_name} must have PK 'id'"

    # Key foreign keys
    assert {fk.column.table.name for fk in tables["ledger_entries"].foreign_keys} == {
        "wallets",
        "payments",
    }
    assert {fk.column.table.name for fk in tables["payments"].foreign_keys} == {
        "wallets",
        "billers",
        "biller_services",
        "agents",
    }
    assert {fk.column.table.name for fk in tables["refund_requests"].foreign_keys} == {
        "payments",
        "customers",
        "users",
    }

    # Unique constraints
    ledger_uqs = {
        c.name: {col.name for col in c.columns}
        for c in tables["ledger_entries"].constraints
        if hasattr(c, "columns") and c.__class__.__name__ == "UniqueConstraint"
    }
    assert "uq_ledger_entries_idempotent_op" in ledger_uqs
    assert ledger_uqs["uq_ledger_entries_idempotent_op"] == {
        "wallet_id",
        "entry_type",
        "balance_type",
        "operation_type",
        "reference_id",
    }

    # Check constraints exist on key financial tables
    ledger_checks = {
        c.name
        for c in tables["ledger_entries"].constraints
        if c.__class__.__name__ == "CheckConstraint"
    }
    assert "ck_ledger_entries_positive_ledger_amount" in ledger_checks
    assert "ck_ledger_entries_valid_operation_type" in ledger_checks

    # Required indexes
    ledger_indexes = {idx.name for idx in tables["ledger_entries"].indexes}
    assert any("wallet_id" in name for name in ledger_indexes)
    assert any("reference_id" in name for name in ledger_indexes)


def test_orm_relationships_when_inspected_then_configured_without_circular_errors() -> None:
    assert hasattr(UserModel, "customer")
    assert hasattr(UserModel, "agent")
    assert hasattr(UserModel, "wallet")
    assert hasattr(CustomerModel, "user")
    assert hasattr(AgentModel, "user")
    assert hasattr(WalletModel, "ledger_entries")
    assert hasattr(LedgerEntryModel, "wallet")
    assert hasattr(PaymentModel, "state_history")
    assert hasattr(PaymentModel, "refund_request")
    assert hasattr(PaymentStateHistoryModel, "payment")
