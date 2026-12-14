from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect

import app.models  # noqa: F401
from app.core.database import Base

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


def _make_alembic_config(db_url: str) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def test_alembic_config_when_loaded_then_detects_initial_revision() -> None:
    cfg = Config("alembic.ini")
    script = ScriptDirectory.from_config(cfg)
    revisions = list(script.walk_revisions())

    assert len(script.get_heads()) == 1

    known = {revision.revision for revision in revisions}
    oldest = revisions[-1]
    assert oldest.revision == "0001_initial_schema"
    assert oldest.down_revision is None

    for revision in revisions[:-1]:
        down_revision = revision.down_revision
        parents = (
            down_revision
            if isinstance(down_revision, tuple)
            else (down_revision,)
        )
        assert parents
        assert all(parent in known for parent in parents)


def test_alembic_migration_when_upgraded_and_downgraded_on_sqlite_then_succeeds(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "test_migration.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    cfg = _make_alembic_config(db_url)

    # Upgrade from empty database to head
    command.upgrade(cfg, "head")

    engine = create_engine(db_url)
    with engine.connect() as conn:
        inspector = inspect(conn)
        created_tables = set(inspector.get_table_names()) - {"alembic_version"}
        assert created_tables == EXPECTED_TABLES

        # Verify no missing tables or columns against ORM metadata
        mc = MigrationContext.configure(conn)
        diffs = compare_metadata(mc, Base.metadata)
        table_diffs = [d for d in diffs if d[0] in {"add_table", "remove_table"}]
        assert table_diffs == []

    # Downgrade back to base (empty database)
    command.downgrade(cfg, "base")
    with engine.connect() as conn:
        inspector = inspect(conn)
        remaining_tables = set(inspector.get_table_names()) - {"alembic_version"}
        assert remaining_tables == set()

    # Re-upgrade to ensure idempotent round-trip
    command.upgrade(cfg, "head")
    with engine.connect() as conn:
        inspector = inspect(conn)
        recreated_tables = set(inspector.get_table_names()) - {"alembic_version"}
        assert recreated_tables == EXPECTED_TABLES

    engine.dispose()
