# Owner: P2 | money-flow defect regression tests (real PostgreSQL)
"""Regression coverage for dispatch-boundary and wallet-lock-order defects.

Runs only when PostgreSQL settings are configured (POSTGRES_* or DATABASE_URL).
"""

from __future__ import annotations

import asyncio
import inspect
import os
import uuid
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from decimal import Decimal
from typing import ClassVar

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError

from app.core import database
from app.core.config import Settings, get_settings
from app.core.database import create_engine_from_settings, create_session_factory
from app.core.errors import register_exception_handlers
from app.core.event_bus import InProcessEventBus
from app.core.money import Money
from app.core.security import create_access_token
from app.modules.accounts.contracts import RegisterCustomerInput
from app.modules.accounts.models import AgentModel, UserModel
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
from app.modules.payments.router import (
    get_biller_adapter_factory,
    get_db_session,
)
from app.modules.payments.router import (
    router as payments_router,
)
from app.modules.payments.service import PaymentService, biller_call_started
from app.modules.payments.states import ALLOWED_TRANSITIONS, PaymentStatus
from app.modules.wallet.contracts import TopUpSource
from app.modules.wallet.domain import OperationType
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

_BILL = Decimal("5.00")
_FEE = Decimal("2.50")
_TOTAL = Decimal("7.50")
_COMMISSION = Decimal("1.00")


@pytest.fixture(autouse=True)
def _relax_velocity(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Allow the repeated concurrency rounds in T5 inside one fraud window."""
    monkeypatch.setenv("VELOCITY_MAX_PAYMENTS", "50")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture()
def session_factory_setup() -> Iterator[tuple[Settings, object, object]]:
    """Provide a real async engine/session factory for every money-flow test."""
    settings = get_settings()
    engine = create_engine_from_settings(settings)
    factory = create_session_factory(engine)
    yield settings, engine, factory


class _SqlstateError(Exception):
    """Minimal asyncpg-like error carrying a SQLSTATE for router retry tests."""

    def __init__(self, sqlstate: str) -> None:
        super().__init__(f"{sqlstate}: injected database error")
        self.sqlstate = sqlstate


class CountingBillerAdapter:
    """In-process biller that counts pay() calls and can inject a failure."""

    biller_code: ClassVar[str] = "AQUACO"

    def __init__(
        self,
        *,
        pay_error: BaseException | None = None,
        block: bool = False,
    ) -> None:
        self.pay_calls = 0
        self.pay_error = pay_error
        self.block = block
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def inquire(self, request: BillerInquiryRequest) -> BillerInquiryResult:
        return BillerInquiryResult(
            biller_code="AQUACO",
            service_code=request.service_code,
            customer_account_number=request.customer_account_number,
            bill_amount=_BILL,
        )

    async def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
        self.pay_calls += 1
        self.entered.set()
        if self.pay_error is not None:
            raise self.pay_error
        if self.block:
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


def _sqlstate_error(sqlstate: str) -> DBAPIError:
    """Build a DBAPIError carrying the SQLSTATE the router inspects."""
    return DBAPIError("SELECT 1", {}, _SqlstateError(sqlstate))


async def _prepare_customer(
    session_factory, *, initial: Decimal = Decimal("1000.00")
) -> tuple[int, int]:
    async with session_factory() as session, session.begin():
        await seed_default_catalog(SqlAlchemyCatalogSeedStore(session))

    async with session_factory() as session, session.begin():
        audit = AuditService(AuditRepository(session))
        wallet = WalletService(
            SqlAlchemyWalletRepository(session), audit_recorder=audit.record
        )
        accounts = AccountsService(
            SqlAlchemyAccountsRepository(session),
            wallet_port=wallet,
            audit_recorder=audit.record,
        )
        tag = uuid.uuid4().hex[:10]
        profile = await accounts.register_customer(
            RegisterCustomerInput(
                full_name="Money Flow Customer",
                phone_number=f"015{uuid.uuid4().int % 10**8:08d}",
                email=f"mf_{tag}@example.com",
                password="Password123!",
            )
        )
        summary = await wallet.get_wallet_by_user_id(profile.user_id)
        await wallet.top_up(
            summary.wallet_id,
            Money(initial),
            f"MF-TOP-{tag}",
            TopUpSource.SIMULATED_CARD,
        )
        return profile.user_id, summary.wallet_id


async def _prepare_agents(session_factory) -> tuple[int, int, int, int]:
    """Create two users that are both customers (fraud) and agents (commission)."""
    user_ids: list[int] = []
    wallet_ids: list[int] = []
    for index in range(2):
        user_id, wallet_id = await _prepare_customer(session_factory)
        user_ids.append(user_id)
        wallet_ids.append(wallet_id)
        async with session_factory() as session, session.begin():
            user = await session.get(UserModel, user_id)
            assert user is not None
            user.role = "AGENT"
            session.add(
                AgentModel(
                    id=user_id,
                    agency_name=f"Money Flow Agency {index}",
                    terminal_id=f"MF-TERM-{uuid.uuid4().hex[:12]}",
                    commission_rate=Decimal("0.4000"),
                )
            )
    return user_ids[0], wallet_ids[0], user_ids[1], wallet_ids[1]


def _wire_service(
    session_factory,
    settings: Settings,
    biller_factory: BillerAdapterFactory,
    *,
    recovery_factory=None,
):
    """Build the real PaymentService; recovery_factory is used when supported."""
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
    catalog = CatalogService(SqlAlchemyCatalogRepository(session), audit_port=audit)
    fees = FeeService(SqlAlchemyFeeRepository(session))
    repo = SqlAlchemyPaymentRepository(session)
    fraud = FraudService(
        accounts_port=accounts, payment_activity_port=repo, settings=settings
    )
    kwargs = {
        "repository": repo,
        "tx_manager": SqlAlchemyTransactionManager(session),
        "catalog_port": catalog,
        "fee_port": fees,
        "biller_factory": biller_factory,
        "accounts_port": accounts,
        "wallet_port": wallet,
        "fraud_port": fraud,
        "audit_port": audit,
        "event_bus": InProcessEventBus(),
        "biller_timeout_seconds": 30.0,
    }
    if recovery_factory is not None and "session_factory" in inspect.signature(
        PaymentService.__init__
    ).parameters:
        kwargs["session_factory"] = recovery_factory
    return session, PaymentService(**kwargs)


async def _close(session) -> None:
    if session.in_transaction():
        await session.rollback()
    await session.close()


def _command(user_id: int, idem: str, *, agent_id: int | None = None) -> CreatePaymentCommand:
    return CreatePaymentCommand(
        actor_user_id=agent_id if agent_id is not None else user_id,
        actor_role="AGENT" if agent_id is not None else "CUSTOMER",
        customer_user_id=user_id,
        idempotency_key=idem,
        biller_code="AQUACO",
        service_code="WATER_BILL",
        customer_account_number="87654321",
        bill_amount=Money(_BILL),
        extra_fields={"water_account_number": "87654321"},
        agent_id=agent_id,
    )


async def _payment_by_key(session_factory, idem: str) -> PaymentModel | None:
    async with session_factory() as session, session.begin():
        stmt = select(PaymentModel).where(PaymentModel.idempotency_key == idem)
        model = (await session.execute(stmt)).scalar_one_or_none()
        if model is None:
            return None
        session.expunge(model)
        return model


async def _state_by_key(session_factory, idem: str) -> PaymentStatus | str | None:
    model = await _payment_by_key(session_factory, idem)
    return model.current_state if model is not None else None


async def _balances(session_factory, wallet_id: int) -> tuple[Decimal, Decimal]:
    async with session_factory() as session, session.begin():
        available, held = await SqlAlchemyWalletRepository(session).get_balances(
            wallet_id
        )
        return available.to_decimal(), held.to_decimal()


async def _payment_count(session_factory, idem: str) -> int:
    async with session_factory() as session, session.begin():
        stmt = (
            select(func.count())
            .select_from(PaymentModel)
            .where(PaymentModel.idempotency_key == idem)
        )
        return int((await session.execute(stmt)).scalar_one())


async def _hold_count(
    session_factory,
    reference: str | None = None,
    *,
    wallet_id: int | None = None,
) -> int:
    async with session_factory() as session, session.begin():
        stmt = (
            select(func.count())
            .select_from(LedgerEntryModel)
            .where(
                LedgerEntryModel.operation_type == OperationType.PAYMENT_HOLD.value,
                LedgerEntryModel.balance_type == "HELD",
            )
        )
        if reference is not None:
            stmt = stmt.where(LedgerEntryModel.reference_id == reference)
        if wallet_id is not None:
            stmt = stmt.where(LedgerEntryModel.wallet_id == wallet_id)
        return int((await session.execute(stmt)).scalar_one())


async def _operation_count(
    session_factory, operation: OperationType, reference: str
) -> int:
    async with session_factory() as session, session.begin():
        stmt = select(func.count()).select_from(LedgerEntryModel).where(
            LedgerEntryModel.operation_type == operation.value,
            LedgerEntryModel.reference_id == reference,
        )
        return int((await session.execute(stmt)).scalar_one())


def _router_app(session_factory, adapter: CountingBillerAdapter, user_id: int):
    """Mount the real payments router with real services on real DB sessions."""

    async def _db_override():
        async with session_factory() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise
            if session.in_transaction():
                await session.commit()

    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(payments_router)
    app.dependency_overrides[get_db_session] = _db_override
    app.dependency_overrides[get_biller_adapter_factory] = lambda: BillerAdapterFactory(
        [adapter]
    )
    token = create_access_token(user_id=user_id, role="CUSTOMER")
    return app, {"Authorization": f"Bearer {token}"}


def _pay_request(user_id: int, idem: str) -> dict[str, object]:
    return {
        "biller_code": "AQUACO",
        "service_code": "WATER_BILL",
        "customer_account_number": "87654321",
        "bill_amount": "5.00",
        "customer_user_id": user_id,
        "extra_fields": {"water_account_number": "87654321"},
    }


class _CountCalls:
    """Wrapper counting how many times service.pay_bill was attempted."""

    def __init__(self, service) -> None:
        self.calls = 0
        self._service = service

    async def pay_bill(self, command: CreatePaymentCommand):
        self.calls += 1
        return await self._service.pay_bill(command)


def test_t1_40p01_before_dispatch_is_retried_once(
    session_factory_setup, monkeypatch: pytest.MonkeyPatch
):
    """T1: pre-biller 40P01 -> retry, one biller call, one payment, one hold."""
    _settings, engine, factory = session_factory_setup

    async def _run() -> None:
        user_id, wallet_id = await _prepare_customer(factory)
        adapter = CountingBillerAdapter()
        app, headers = _router_app(factory, adapter, user_id)

        state = {"raised": False}
        original = SqlAlchemyPaymentRepository.save_updates

        async def _inject(self, aggregate, **kwargs):
            if (
                aggregate.current_state is PaymentStatus.SENT_TO_BILLER
                and not state["raised"]
                and not biller_call_started()
            ):
                state["raised"] = True
                raise _sqlstate_error("40P01")
            return await original(self, aggregate, **kwargs)

        monkeypatch.setattr(SqlAlchemyPaymentRepository, "save_updates", _inject)
        monkeypatch.setattr(database, "get_session_factory", lambda: factory)
        idem = f"t1-{uuid.uuid4().hex[:10]}"
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/v1/payments",
                headers={**headers, "Idempotency-Key": idem},
                json=_pay_request(user_id, idem),
            )

        assert state["raised"] is True
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["current_state"] == "Completed"
        assert adapter.pay_calls == 1
        assert (await _payment_count(factory, idem)) == 1
        assert (await _hold_count(factory, body["payment_reference"])) == 1
        available, held = await _balances(factory, wallet_id)
        assert available == Decimal("992.50")
        assert held == Decimal("0.00")
        assert "DISPATCH_TO_BILLER" in [
            item["transition_event"] for item in body["state_history"]
        ]

        await engine.dispose()

    asyncio.run(_run())


def test_t2_40p01_after_dispatch_is_not_retried(
    session_factory_setup, monkeypatch: pytest.MonkeyPatch
):
    """T2: post-dispatch 40P01 re-raised, no retry, no second biller call."""
    _settings, engine, factory = session_factory_setup

    async def _run() -> None:
        user_id, wallet_id = await _prepare_customer(factory)
        adapter = CountingBillerAdapter()
        app, headers = _router_app(factory, adapter, user_id)
        original = SqlAlchemyPaymentRepository.get_by_reference
        state = {"raised": False}

        async def _inject(
            self, reference: str, *, for_update: bool = False
        ):
            if (
                for_update
                and biller_call_started()
                and not state["raised"]
            ):
                state["raised"] = True
                raise _sqlstate_error("40P01")
            return await original(self, reference, for_update=for_update)

        monkeypatch.setattr(SqlAlchemyPaymentRepository, "get_by_reference", _inject)
        monkeypatch.setattr(database, "get_session_factory", lambda: factory)
        idem = f"t2-{uuid.uuid4().hex[:10]}"
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            with pytest.raises(DBAPIError):
                await client.post(
                    "/api/v1/payments",
                    headers={**headers, "Idempotency-Key": idem},
                    json=_pay_request(user_id, idem),
                )

        assert state["raised"] is True
        assert adapter.pay_calls == 1
        model = await _payment_by_key(factory, idem)
        assert model is not None
        assert model.current_state == PaymentStatus.UNKNOWN.value
        assert (await _hold_count(factory, model.payment_reference)) == 1
        available, held = await _balances(factory, wallet_id)
        assert available == Decimal("992.50")
        assert held == _TOTAL

        await engine.dispose()

    asyncio.run(_run())


def test_t3_cancellation_after_dispatch_marks_unknown(session_factory_setup):
    """T3: cancellation during biller call -> Unknown, hold kept, no refund."""
    settings, engine, factory = session_factory_setup

    async def _run() -> None:
        assert PaymentStatus.UNKNOWN in ALLOWED_TRANSITIONS[
            PaymentStatus.SENT_TO_BILLER
        ]
        user_id, wallet_id = await _prepare_customer(factory)
        adapter = CountingBillerAdapter(pay_error=asyncio.CancelledError())
        session, service = _wire_service(
            factory,
            settings,
            BillerAdapterFactory([adapter]),
            recovery_factory=factory,
        )
        idem = f"t3-{uuid.uuid4().hex[:10]}"
        try:
            with pytest.raises(asyncio.CancelledError):
                await service.pay_bill(_command(user_id, idem))
        finally:
            await _close(session)

        model = await _payment_by_key(factory, idem)
        assert model is not None
        assert model.current_state == PaymentStatus.UNKNOWN.value
        assert (await _hold_count(factory, model.payment_reference)) == 1
        assert (
            await _operation_count(
                factory, OperationType.HOLD_RELEASE, model.payment_reference
            )
        ) == 0
        available, held = await _balances(factory, wallet_id)
        assert available == Decimal("992.50")
        assert held == _TOTAL

        await engine.dispose()

    asyncio.run(_run())


def test_t3b_unexpected_exception_after_dispatch_marks_unknown(
    session_factory_setup, monkeypatch: pytest.MonkeyPatch
):
    """T3b: unexpected exception in phase 3 after dispatch -> Unknown, hold kept."""
    settings, engine, factory = session_factory_setup

    async def _run() -> None:
        user_id, wallet_id = await _prepare_customer(factory)
        adapter = CountingBillerAdapter()
        session, service = _wire_service(
            factory,
            settings,
            BillerAdapterFactory([adapter]),
            recovery_factory=factory,
        )
        original = SqlAlchemyPaymentRepository.save_updates
        state = {"raised": False}

        async def _inject(self, aggregate, **kwargs):
            if (
                biller_call_started()
                and aggregate.current_state is PaymentStatus.COMPLETED
                and not state["raised"]
            ):
                state["raised"] = True
                raise RuntimeError("forced phase-3 db error")
            return await original(self, aggregate, **kwargs)

        idem = f"t3b-{uuid.uuid4().hex[:10]}"
        try:
            monkeypatch.setattr(SqlAlchemyPaymentRepository, "save_updates", _inject)
            with pytest.raises(RuntimeError, match="forced phase-3 db error"):
                await service.pay_bill(_command(user_id, idem))
        finally:
            await _close(session)

        assert state["raised"] is True
        model = await _payment_by_key(factory, idem)
        assert model is not None
        assert model.current_state == PaymentStatus.UNKNOWN.value
        assert (await _hold_count(factory, model.payment_reference)) == 1
        assert (
            await _operation_count(
                factory, OperationType.HOLD_RELEASE, model.payment_reference
            )
        ) == 0
        available, held = await _balances(factory, wallet_id)
        assert available == Decimal("992.50")
        assert held == _TOTAL

        await engine.dispose()

    asyncio.run(_run())


def test_t4_exception_before_dispatch_commit_rolls_back_all(
    session_factory_setup, monkeypatch: pytest.MonkeyPatch
):
    """T4: failure before dispatch commit leaves no payment row and no hold."""
    settings, engine, factory = session_factory_setup

    async def _run() -> None:
        user_id, wallet_id = await _prepare_customer(factory)
        adapter = CountingBillerAdapter()
        session, service = _wire_service(
            factory, settings, BillerAdapterFactory([adapter])
        )
        original = SqlAlchemyPaymentRepository.save_updates

        async def _inject(self, aggregate, **kwargs):
            if aggregate.current_state is PaymentStatus.SENT_TO_BILLER:
                raise RuntimeError("forced before dispatch commit")
            return await original(self, aggregate, **kwargs)

        idem = f"t4-{uuid.uuid4().hex[:10]}"
        try:
            monkeypatch.setattr(SqlAlchemyPaymentRepository, "save_updates", _inject)
            with pytest.raises(RuntimeError, match="forced before dispatch commit"):
                await service.pay_bill(_command(user_id, idem))
        finally:
            await _close(session)

        assert await _payment_by_key(factory, idem) is None
        assert (await _hold_count(factory, wallet_id=wallet_id)) == 0
        assert adapter.pay_calls == 0
        available, held = await _balances(factory, wallet_id)
        assert available == Decimal("1000.00")
        assert held == Decimal("0.00")

        await engine.dispose()

    asyncio.run(_run())


def test_t5_opposite_role_concurrent_payments_lock_in_order(
    session_factory_setup, monkeypatch: pytest.MonkeyPatch
):
    """T5: repeated cross-role payments never deadlock and settle exactly once."""
    settings, engine, factory = session_factory_setup

    async def _run() -> None:
        u1, w1, u2, w2 = await _prepare_agents(factory)
        suffix = uuid.uuid4().hex[:8]
        lock_calls: list[list[int]] = []
        original_lock = SqlAlchemyPaymentRepository.lock_wallets

        async def _record_locks(self, wallet_ids: list[int]) -> None:
            lock_calls.append(list(wallet_ids))
            await original_lock(self, wallet_ids)

        monkeypatch.setattr(
            SqlAlchemyPaymentRepository, "lock_wallets", _record_locks
        )

        for round_no in range(3):
            idem_1 = f"t5-{suffix}-{round_no}-a"
            idem_2 = f"t5-{suffix}-{round_no}-b"

            async def _pay(agent_id: int, customer_id: int, idem: str):
                session, service = _wire_service(
                    factory,
                    settings,
                    BillerAdapterFactory([CountingBillerAdapter()]),
                    recovery_factory=factory,
                )
                try:
                    return await service.pay_bill(
                        _command(customer_id, idem, agent_id=agent_id)
                    )
                finally:
                    await _close(session)

            results = await asyncio.gather(
                asyncio.wait_for(_pay(u1, u2, idem_1), timeout=60.0),
                asyncio.wait_for(_pay(u2, u1, idem_2), timeout=60.0),
                return_exceptions=True,
            )
            bad = [r for r in results if isinstance(r, BaseException)]
            assert not bad, f"round {round_no} failed: {bad!r}"
            assert all(r.current_state is PaymentStatus.COMPLETED for r in results)

            for wallet_id in (w1, w2):
                available, held = await _balances(factory, wallet_id)
                expected = Decimal("1000.00") - (round_no + 1) * (
                    _TOTAL - _COMMISSION
                )
                assert available == expected
                assert held == Decimal("0.00")

        expected_pair = sorted([w1, w2])
        pair_locks = [ids for ids in lock_calls if ids == expected_pair]
        assert len(pair_locks) == 12, (
            f"expected both phase 1+2 and phase 3 to lock both wallets in order: {lock_calls!r}"
        )
        assert all(ids == sorted(ids) for ids in lock_calls), (
            f"wallet locks were not requested in ascending id order: {lock_calls!r}"
        )

        await engine.dispose()

    asyncio.run(_run())
