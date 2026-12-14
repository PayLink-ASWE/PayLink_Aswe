# Owner: P3 | default catalog seed and inquiry PostgreSQL integration tests
"""Real PostgreSQL verification for the default seed and inquiry flow.

These tests are skipped when the POSTGRES_* / DATABASE_URL environment is not
configured. They roll back every change, so they can run against a shared test
database without leaving seed rows behind.
"""

from __future__ import annotations

import asyncio
import os
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import create_engine_from_settings, create_session_factory
from app.modules.biller_integration.factory import BillerAdapterFactory
from app.modules.biller_integration.mocks.aquaco.main import AquaCoMockBiller
from app.modules.biller_integration.mocks.electroco.main import ElectroCoMockBiller
from app.modules.biller_integration.mocks.topupnet.main import TopUpNetMockBiller
from app.modules.catalog.models import BillerModel, BillerServiceModel
from app.modules.catalog.repository import SqlAlchemyCatalogRepository
from app.modules.catalog.seed import (
    DEFAULT_BILLERS,
    SqlAlchemyCatalogSeedStore,
    seed_default_catalog,
)
from app.modules.catalog.service import CatalogService
from app.modules.fees.models import FeeRuleModel
from app.modules.fees.repository import SqlAlchemyFeeRepository
from app.modules.fees.service import FeeService
from app.modules.payments.contracts import BillInquiryCommand
from app.modules.payments.repository import (
    InMemoryPaymentRepository,
    InMemoryTransactionManager,
)

_PG_ENV_NAMES = (
    "POSTGRES_HOST",
    "POSTGRES_DB",
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
)
_PG_CONFIGURED = bool(os.environ.get("DATABASE_URL")) or all(
    os.environ.get(name) for name in _PG_ENV_NAMES
)

pytestmark = pytest.mark.skipif(
    not _PG_CONFIGURED,
    reason="PostgreSQL environment (POSTGRES_* or DATABASE_URL) is not configured",
)


class _UnusedPaymentPort:
    """Placeholder for ports not exercised by bill inquiry."""


def test_seed_is_idempotent_on_postgresql() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        try:
            session_factory = create_session_factory(engine)
            async with session_factory() as session:
                store = SqlAlchemyCatalogSeedStore(session)
                await seed_default_catalog(store)
                await session.flush()

                second = await seed_default_catalog(store)
                await session.flush()

                assert second.created_billers == []
                assert second.created_services == []
                assert second.created_fee_rules == []

                codes = [biller.biller_code for biller in DEFAULT_BILLERS]
                billers = (
                    await session.execute(
                        select(BillerModel).where(
                            BillerModel.biller_code.in_(codes)
                        )
                    )
                ).scalars().all()
                assert len(billers) == len(codes)
                assert {b.biller_code for b in billers} == set(codes)

                biller_ids = [b.id for b in billers]
                services = (
                    await session.execute(
                        select(BillerServiceModel).where(
                            BillerServiceModel.biller_id.in_(biller_ids)
                        )
                    )
                ).scalars().all()
                assert len(services) == 3

                rules = (
                    await session.execute(
                        select(FeeRuleModel).where(
                            FeeRuleModel.biller_id.in_(biller_ids),
                            FeeRuleModel.service_id.is_(None),
                        )
                    )
                ).scalars().all()
                assert len(rules) == 3

                await session.rollback()
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_seeded_catalog_and_fees_drive_inquiry_on_postgresql() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        try:
            session_factory = create_session_factory(engine)
            async with session_factory() as session:
                store = SqlAlchemyCatalogSeedStore(session)
                await seed_default_catalog(store)
                await session.flush()

                # Imported lazily so P3 module-import isolation tests are not
                # affected by pytest collecting this integration test module.
                from app.modules.payments.service import PaymentService

                payment_service = PaymentService(
                    repository=InMemoryPaymentRepository(),
                    tx_manager=InMemoryTransactionManager(),
                    catalog_port=CatalogService(
                        SqlAlchemyCatalogRepository(session)
                    ),
                    fee_port=FeeService(SqlAlchemyFeeRepository(session)),
                    biller_factory=BillerAdapterFactory(
                        [
                            ElectroCoMockBiller(),
                            AquaCoMockBiller(),
                            TopUpNetMockBiller(),
                        ]
                    ),
                    accounts_port=_UnusedPaymentPort(),
                    wallet_port=_UnusedPaymentPort(),
                    fraud_port=_UnusedPaymentPort(),
                )

                breakdown = await payment_service.inquire_bill(
                    BillInquiryCommand(
                        biller_code="ELECTROCO",
                        service_code="POSTPAID_ELECTRICITY",
                        customer_account_number="1234567890",
                    )
                )
                assert breakdown.bill_amount.to_decimal() == Decimal("250.00")
                assert breakdown.service_fee.to_decimal() == Decimal("2.50")
                assert breakdown.total_amount.to_decimal() == Decimal("252.50")
                assert breakdown.currency == "EGP"

                await session.rollback()
        finally:
            await engine.dispose()

    asyncio.run(_run())
