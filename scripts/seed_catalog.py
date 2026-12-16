# Owner: P3 | default catalog and fee seed command
"""Run the idempotent default catalog/fee seed against the configured database.

Usage:
    python -m scripts.seed_catalog

The command only inserts missing rows. Existing billers, services, and fee
rules are left untouched, so it is safe to run repeatedly and safe against
admin-managed configuration.
"""

from __future__ import annotations

import asyncio

from app.core.config import get_settings
from app.core.database import create_engine_from_settings, create_session_factory
from app.modules.catalog.seed import (
    SeedOutcome,
    SqlAlchemyCatalogSeedStore,
    seed_default_catalog,
)


def _print_outcome(outcome: SeedOutcome) -> None:
    print("PayLink default catalog/fee seed complete.")
    print(f"  Created billers:    {outcome.created_billers or 'none'}")
    print(f"  Existing billers:   {outcome.existing_billers or 'none'}")
    print(f"  Created services:   {outcome.created_services or 'none'}")
    print(f"  Existing services:  {outcome.existing_services or 'none'}")
    print(f"  Created fee rules:  {outcome.created_fee_rules or 'none'}")
    print(f"  Existing fee rules: {outcome.existing_fee_rules or 'none'}")
    if outcome.skipped_fee_rules:
        print(f"  Skipped fee rules:  {outcome.skipped_fee_rules}")
    for note in outcome.notes:
        print(f"  NOTE: {note}")
    print(f"  Total rows created: {outcome.created_count}")


async def main() -> int:
    """Seed the configured database and return a process exit code."""
    engine = create_engine_from_settings(get_settings())
    try:
        session_factory = create_session_factory(engine)
        async with session_factory() as session, session.begin():
            store = SqlAlchemyCatalogSeedStore(session)
            outcome = await seed_default_catalog(store)
    finally:
        await engine.dispose()

    _print_outcome(outcome)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
