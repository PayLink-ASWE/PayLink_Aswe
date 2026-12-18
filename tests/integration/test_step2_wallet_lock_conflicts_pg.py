# Owner: P2 | STEP 2 real-PostgreSQL concurrency regression
"""STEP 2: concurrent same-wallet / multi-user payments stay exactly-once.

Requires PostgreSQL settings (POSTGRES_* or DATABASE_URL).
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
from sqlalchemy import func, select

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
from app.modules.payments.models import PaymentModel
from app.modules.payments.repository import (
    SqlAlchemyPaymentRepository,
    SqlAlchemyTransactionManager,
)
from app.modules.payments.service import PaymentService
from app.modules.payments.states import PaymentStatus
from app.modules.wallet.contracts import TopUpSource
from app.modules.wallet.models import LedgerEntryModel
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


@pytest.fixture(autouse=True)
def _relax_velocity(monkeypatch: pytest.MonkeyPatch) -> None:
    """Allow eight same-user payments in one test window (fraud default is 5)."""
    monkeypatch.setenv("VELOCITY_MAX_PAYMENTS", "50")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


class InstantBillerAdapter:
    biller_code: ClassVar[str] = "AQUACO"

    async def inquire(self, request: BillerInquiryRequest) -> BillerInquiryResult:
        return BillerInquiryResult(
            biller_code="AQUACO",
            service_code=request.service_code,
            customer_account_number=request.customer_account_number,
            bill_amount=Decimal("5.00"),
        )

    async def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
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
    ) -> NormalizedCallbackEvent:  # pragma: no cover
        raise NotImplementedError


async def _prepare(session_factory, count: int, initial: Decimal) -> list[tuple[int, int]]:
    async with session_factory() as session, session.begin():
        await seed_default_catalog(SqlAlchemyCatalogSeedStore(session))
    out: list[tuple[int, int]] = []
    for i in range(count):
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
            suffix = uuid.uuid4().hex[:10]
            cust = await accounts_svc.register_customer(
                RegisterCustomerInput(
                    full_name="STEP2 Customer",
                    phone_number=f"012{uuid.uuid4().int % 10**8:08d}",
                    email=f"step2_{suffix}@example.com",
                    password="Password123!",
                )
            )
            wallet = await wallet_svc.get_wallet_by_user_id(cust.user_id)
            await wallet_svc.top_up(
                wallet.wallet_id,
                Money(initial),
                f"STEP2-TOP-{suffix}",
                TopUpSource.SIMULATED_CARD,
            )
            out.append((cust.user_id, wallet.wallet_id))
    return out


def _wire(session_factory, settings):
    async def _make():
        session = session_factory()
        audit = AuditService(AuditRepository(session))
        wallet = WalletService(
            SqlAlchemyWalletRepository(session), audit_recorder=audit.record
        )
        accounts = AccountsService(
            SqlAlchemyAccountsRepository(session),
            wallet_port=wallet,
            audit_recorder=audit.record,
        )
        catalog = CatalogService(
            SqlAlchemyCatalogRepository(session), audit_port=audit
        )
        fees = FeeService(SqlAlchemyFeeRepository(session))
        repo = SqlAlchemyPaymentRepository(session)
        fraud = FraudService(
            accounts_port=accounts, payment_activity_port=repo, settings=settings
        )
        svc = PaymentService(
            repository=repo,
            tx_manager=SqlAlchemyTransactionManager(session),
            catalog_port=catalog,
            fee_port=fees,
            biller_factory=BillerAdapterFactory([InstantBillerAdapter()]),
            accounts_port=accounts,
            wallet_port=wallet,
            fraud_port=fraud,
            audit_port=audit,
            event_bus=InProcessEventBus(),
            biller_timeout_seconds=30.0,
        )
        return session, svc

    return _make


async def _pay(
    session_factory, settings, user_id: int, idem: str
):
    session, svc = await _wire(session_factory, settings)()
    try:
        return await svc.pay_bill(
            CreatePaymentCommand(
                actor_user_id=user_id,
                actor_role="CUSTOMER",
                customer_user_id=user_id,
                idempotency_key=idem,
                biller_code="AQUACO",
                service_code="WATER_BILL",
                customer_account_number="87654321",
                bill_amount=Money(Decimal("5.00")),
                extra_fields={"water_account_number": "87654321"},
            )
        )
    finally:
        if session.in_transaction():
            await session.rollback()
        await session.close()


async def _balances(session_factory, wallet_id: int):
    async with session_factory() as session, session.begin():
        return await SqlAlchemyWalletRepository(session).get_balances(wallet_id)


async def _counts(session_factory, wallet_id: int):
    async with session_factory() as session, session.begin():
        pay_stmt = (
            select(func.count())
            .select_from(PaymentModel)
            .where(PaymentModel.wallet_id == wallet_id)
        )
        led_stmt = (
            select(func.count())
            .select_from(LedgerEntryModel)
            .where(LedgerEntryModel.wallet_id == wallet_id)
        )
        return (await session.execute(pay_stmt)).scalar_one(), (
            await session.execute(led_stmt)
        ).scalar_one()


def test_step2_eight_concurrent_same_wallet_unique_keys() -> None:
    async def _run() -> None:
        settings = get_settings()
        engine = create_engine_from_settings(settings)
        factory = create_session_factory(engine)
        (user_id, wallet_id) = (await _prepare(factory, 1, Decimal("1000.00")))[0]
        suffix = uuid.uuid4().hex[:8]

        results = await asyncio.gather(
            *(
                asyncio.wait_for(
                    _pay(factory, settings, user_id, f"s2-same-{suffix}-{i}"),
                    timeout=60.0,
                )
                for i in range(8)
            ),
            return_exceptions=True,
        )
        bad = [r for r in results if isinstance(r, BaseException)]
        assert not bad, f"payments failed: {bad!r}"
        assert all(r.current_state is PaymentStatus.COMPLETED for r in results)

        available, held = await _balances(factory, wallet_id)
        assert available.to_decimal() == Decimal("940.00")
        assert held.to_decimal() == Decimal("0.00")

        pay_count, led_count = await _counts(factory, wallet_id)
        assert pay_count == 8
        # 1 top-up + 8 * (2 hold + 2 settle) = 33
        assert led_count == 33

        async with factory() as session, session.begin():
            rows = (
                await session.execute(
                    select(
                        LedgerEntryModel.reference_id,
                        LedgerEntryModel.operation_type,
                        LedgerEntryModel.entry_type,
                        LedgerEntryModel.balance_type,
                        LedgerEntryModel.amount,
                    ).where(LedgerEntryModel.wallet_id == wallet_id)
                )
            ).all()
            assert len(rows) == len(set(rows)), "duplicate ledger rows detected"

        await engine.dispose()

    asyncio.run(_run())


def test_step2_eight_concurrent_same_idempotency_key() -> None:
    """Same key submitted 8x concurrently must charge once."""
    async def _run() -> None:
        settings = get_settings()
        engine = create_engine_from_settings(settings)
        factory = create_session_factory(engine)
        (user_id, wallet_id) = (await _prepare(factory, 1, Decimal("1000.00")))[0]
        idem = f"s2-idem-{uuid.uuid4().hex[:10]}"

        results = await asyncio.gather(
            *(
                asyncio.wait_for(_pay(factory, settings, user_id, idem), timeout=60.0)
                for _ in range(8)
            ),
            return_exceptions=True,
        )
        bad = [r for r in results if isinstance(r, BaseException)]
        assert not bad, f"payments failed: {bad!r}"

        available, held = await _balances(factory, wallet_id)
        assert available.to_decimal() == Decimal("992.50")
        assert held.to_decimal() == Decimal("0.00")

        pay_count, led_count = await _counts(factory, wallet_id)
        assert pay_count == 1
        assert led_count == 5  # 1 top-up + 2 hold + 2 settle

        await engine.dispose()

    asyncio.run(_run())


def test_step2_eight_users_concurrent() -> None:
    async def _run() -> None:
        settings = get_settings()
        engine = create_engine_from_settings(settings)
        factory = create_session_factory(engine)
        users = await _prepare(factory, 8, Decimal("1000.00"))
        suffix = uuid.uuid4().hex[:8]

        results = await asyncio.gather(
            *(
                asyncio.wait_for(
                    _pay(factory, settings, uid, f"s2-users-{suffix}-{uid}"),
                    timeout=60.0,
                )
                for uid, _ in users
            ),
            return_exceptions=True,
        )
        bad = [r for r in results if isinstance(r, BaseException)]
        assert not bad, f"payments failed: {bad!r}"
        assert all(r.current_state is PaymentStatus.COMPLETED for r in results)

        for _, wallet_id in users:
            available, held = await _balances(factory, wallet_id)
            assert available.to_decimal() == Decimal("992.50")
            assert held.to_decimal() == Decimal("0.00")

        for _, wallet_id in users:
            pay_count, _ = await _counts(factory, wallet_id)
            assert pay_count == 1

        await engine.dispose()

    asyncio.run(_run())
