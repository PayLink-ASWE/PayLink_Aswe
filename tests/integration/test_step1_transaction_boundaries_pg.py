# Owner: P2 | STEP 1 real-PostgreSQL regression
"""Prove payment phases commit independently and no DB tx/lock survives the biller await.

Runs only when PostgreSQL settings are configured (POSTGRES_* or DATABASE_URL).
Run inside the compose network, e.g.:

    docker run --rm --network paylink_aswe_default \\
      -e POSTGRES_HOST=db -e POSTGRES_DB=paylink -e POSTGRES_USER=paylink \\
      -e POSTGRES_PASSWORD=paylink -v <repo>:/work -w /work \\
      paylink_aswe-app python -m pytest -q \\
      tests/integration/test_step1_transaction_boundaries_pg.py
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from typing import ClassVar

import pytest
from sqlalchemy import event, select

from app.core.config import get_settings
from app.core.database import create_engine_from_settings, create_session_factory
from app.core.event_bus import InProcessEventBus
from app.core.money import Money
from app.modules.accounts.contracts import RegisterCustomerInput
from app.modules.accounts.repository import SqlAlchemyAccountsRepository
from app.modules.accounts.service import AccountsService
from app.modules.audit.repository import AuditRepository
from app.modules.audit.service import AuditService
from app.modules.biller_integration.factory import BillerAdapterFactory
from app.modules.biller_integration.port import (
    BillerInquiryRequest,
    BillerInquiryResult,
    BillerOutcome,
    BillerPaymentRequest,
    BillerPaymentResult,
    NormalizedCallbackEvent,
)
from app.modules.catalog.repository import SqlAlchemyCatalogRepository
from app.modules.catalog.seed import SqlAlchemyCatalogSeedStore, seed_default_catalog
from app.modules.catalog.service import CatalogService
from app.modules.fees.repository import SqlAlchemyFeeRepository
from app.modules.fees.service import FeeService
from app.modules.fraud.service import FraudService
from app.modules.payments.contracts import CreatePaymentCommand
from app.modules.payments.repository import (
    SqlAlchemyPaymentRepository,
    SqlAlchemyTransactionManager,
)
from app.modules.payments.service import PaymentService
from app.modules.payments.states import PaymentStatus
from app.modules.wallet.contracts import TopUpSource
from app.modules.wallet.models import WalletModel
from app.modules.wallet.repository import SqlAlchemyWalletRepository
from app.modules.wallet.service import WalletService

_PG_ENV_NAMES = ("POSTGRES_HOST", "POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD")
_PG_CONFIGURED = bool(os.environ.get("DATABASE_URL")) or all(
    os.environ.get(name) for name in _PG_ENV_NAMES
)
pytestmark = pytest.mark.skipif(
    not _PG_CONFIGURED,
    reason="PostgreSQL environment (POSTGRES_* or DATABASE_URL) is not configured",
)


class BlockingBillerAdapter:
    """BillerPort whose pay() blocks until the test releases it."""

    biller_code: ClassVar[str] = "AQUACO"

    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def inquire(self, request: BillerInquiryRequest) -> BillerInquiryResult:
        return BillerInquiryResult(
            biller_code="AQUACO",
            service_code=request.service_code,
            customer_account_number=request.customer_account_number,
            bill_amount=Decimal("5.00"),
        )

    async def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
        self.entered.set()
        await self.release.wait()
        return BillerPaymentResult(
            outcome=BillerOutcome.COMPLETED,
            biller_code="AQUACO",
            payment_reference=request.payment_reference,
            provider_reference=f"PROV-{request.payment_reference}",
            occurred_at=datetime.now(UTC),
        )

    async def query_status(
        self,
        payment_reference: str,
        provider_reference: str | None = None,
    ) -> BillerPaymentResult:
        return BillerPaymentResult(
            outcome=BillerOutcome.COMPLETED,
            biller_code="AQUACO",
            payment_reference=payment_reference,
            provider_reference=provider_reference,
        )

    def parse_callback(
        self, raw_body: bytes, headers: Mapping[str, str]
    ) -> NormalizedCallbackEvent:  # pragma: no cover - not used
        raise NotImplementedError


def test_phases_commit_and_no_lock_during_biller_await() -> None:
    """STEP 1: real PostgreSQL proof of transaction and lock boundaries."""

    async def _run() -> None:
        settings = get_settings()
        engine = create_engine_from_settings(settings)
        session_factory = create_session_factory(engine)

        # Record emitted SQL so we can prove there are no SAVEPOINT phases.
        emitted: list[str] = []

        def _record(
            conn: object,
            cursor: object,
            statement: str,
            parameters: object,
            many: bool,
            context: object,
        ) -> None:
            emitted.append(statement.strip().upper())

        event.listen(engine.sync_engine, "before_cursor_execute", _record)

        user_id: int
        wallet_id: int
        suffix = uuid.uuid4().hex[:8].upper()

        # Seed catalog + fee rules + a funded customer.
        async with session_factory() as session, session.begin():
            await seed_default_catalog(SqlAlchemyCatalogSeedStore(session))

        async with session_factory() as session, session.begin():
            audit = AuditService(AuditRepository(session))
            wallet_svc = WalletService(
                SqlAlchemyWalletRepository(session), audit_recorder=audit.record
            )
            accounts_svc = AccountsService(
                SqlAlchemyAccountsRepository(session),
                wallet_port=wallet_svc,
                audit_recorder=audit.record,
            )
            cust = await accounts_svc.register_customer(
                RegisterCustomerInput(
                    full_name="STEP1 Customer",
                    phone_number=f"011{uuid.uuid4().int % 10**8:08d}",
                    email=f"step1_{suffix.lower()}@example.com",
                    password="Password123!",
                )
            )
            user_id = cust.user_id
            wallet_summary = await wallet_svc.get_wallet_by_user_id(user_id)
            wallet_id = wallet_summary.wallet_id
            await wallet_svc.top_up(
                wallet_id,
                Money(Decimal("1000.00")),
                f"STEP1-TOP-{suffix}",
                TopUpSource.SIMULATED_CARD,
            )

        blocking = BlockingBillerAdapter()
        factory = BillerAdapterFactory([blocking])

        # Wire service on its own session; this is the "request" session.
        async with session_factory() as session:
            audit = AuditService(AuditRepository(session))
            wallet_svc = WalletService(
                SqlAlchemyWalletRepository(session), audit_recorder=audit.record
            )
            accounts_svc = AccountsService(
                SqlAlchemyAccountsRepository(session),
                wallet_port=wallet_svc,
                audit_recorder=audit.record,
            )
            catalog_svc = CatalogService(
                SqlAlchemyCatalogRepository(session), audit_port=audit
            )
            fees_svc = FeeService(SqlAlchemyFeeRepository(session))
            pay_repo = SqlAlchemyPaymentRepository(session)
            fraud_svc = FraudService(
                accounts_port=accounts_svc,
                payment_activity_port=pay_repo,
                settings=settings,
            )
            service = PaymentService(
                repository=pay_repo,
                tx_manager=SqlAlchemyTransactionManager(session),
                catalog_port=catalog_svc,
                fee_port=fees_svc,
                biller_factory=factory,
                accounts_port=accounts_svc,
                wallet_port=wallet_svc,
                fraud_port=fraud_svc,
                audit_port=audit,
                event_bus=InProcessEventBus(),
                biller_timeout_seconds=30.0,
            )

            command = CreatePaymentCommand(
                actor_user_id=user_id,
                actor_role="CUSTOMER",
                customer_user_id=user_id,
                idempotency_key=f"step1-idem-{suffix}",
                biller_code="AQUACO",
                service_code="WATER_BILL",
                customer_account_number="87654321",
                bill_amount=Money(Decimal("5.00")),
                extra_fields={"water_account_number": "87654321"},
            )

            task = asyncio.create_task(service.pay_bill(command))

            # Wait until the biller HTTP await is actually in progress.
            await asyncio.wait_for(blocking.entered.wait(), timeout=20.0)

            # 1. The request session must have NO open transaction while awaiting.
            assert session.in_transaction() is False, (
                "request session still has an open transaction during biller call"
            )

            # 2. A second independent connection must be able to lock the wallet
            #    immediately (no lock retained across the biller await).
            second_engine = create_engine_from_settings(settings)
            second_factory = create_session_factory(second_engine)
            try:
                async with second_factory() as second:
                    got = await asyncio.wait_for(
                        second.execute(
                            select(WalletModel.id).where(WalletModel.id == wallet_id).with_for_update()
                        ),
                        timeout=2.0,
                    )
                    assert got.scalar_one() == wallet_id
                    await second.commit()
            finally:
                await second_engine.dispose()

            # Let the biller respond.
            blocking.release.set()
            detail = await asyncio.wait_for(task, timeout=20.0)

            assert detail.current_state is PaymentStatus.COMPLETED

        # 3. Every phase used a real BEGIN/COMMIT, never a SAVEPOINT.
        savepoints = [s for s in emitted if s.startswith("SAVEPOINT")]
        assert not savepoints, f"phases used SAVEPOINT(s): {savepoints[:5]}"

        # 4. Money safety: 1000.00 - (5.00 + 2.50 fee) = 992.50, zero held.
        async with session_factory() as session, session.begin():
            available, held = await SqlAlchemyWalletRepository(session).get_balances(
                wallet_id
            )
            assert available.to_decimal() == Decimal("992.50")
            assert held.to_decimal() == Decimal("0.00")

        await engine.dispose()

    asyncio.run(_run())
