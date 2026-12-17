# Owner: P2 (per Executive Appendix E & Section K; original stub header was P4) | hard-case test 2
"""HC-2: Biller timeout (>10s) transitions to Unknown with funds kept held,
never auto-refunded, and progressively retried at 1, 5, and 15 minutes
(FR-13, US-15, Brief §2.5, §2.6, §2.7 #2).
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - register all tables in Base.metadata
from app.core.database import Base
from app.core.errors import InvalidStateTransitionError, register_exception_handlers
from app.core.event_bus import (
    InProcessEventBus,
    PaymentCompleted,
)
from app.core.money import Money
from app.core.security import create_access_token
from app.modules.accounts.models import UserModel
from app.modules.biller_integration.factory import BillerAdapterFactory
from app.modules.biller_integration.port import BillerOutcome
from app.modules.catalog.models import BillerModel, BillerServiceModel
from app.modules.payments.contracts import CreatePaymentCommand
from app.modules.payments.domain import PaymentAggregate
from app.modules.payments.models import PaymentModel
from app.modules.payments.repository import SqlAlchemyPaymentRepository
from app.modules.payments.retry import (
    DEFAULT_RETRY_DELAYS_SECONDS,
    RetrySchedule,
    UnknownPaymentRetryRunner,
    UnknownPaymentRetryWorker,
)
from app.modules.payments.router import (
    build_payment_service,
    get_payment_service,
    get_wallet_lookup_service,
)
from app.modules.payments.router import (
    router as payments_router,
)
from app.modules.payments.states import PaymentStatus, state_for_status
from app.modules.payments.tests.test_payment_service_and_retry import (
    StubBillerAdapter,
    _make_harness,
)
from app.modules.wallet.contracts import TopUpSource
from app.modules.wallet.repository import SqlAlchemyWalletRepository
from app.modules.wallet.service import WalletService


class _AsyncSqliteSessionAdapter:
    """AsyncSession-compatible wrapper delegating SQL execution to sync SQLite."""

    def __init__(self, sync_session: Session) -> None:
        self._sync = sync_session

    def add(self, instance: Any) -> None:
        self._sync.add(instance)

    def add_all(self, instances: Any) -> None:
        self._sync.add_all(instances)

    def in_transaction(self) -> bool:
        return self._sync.in_transaction()

    @asynccontextmanager
    async def begin(self):
        tx = self._sync.begin()
        try:
            yield tx
            tx.commit()
        except Exception:
            tx.rollback()
            raise

    @asynccontextmanager
    async def begin_nested(self):
        nested = self._sync.begin_nested()
        try:
            yield nested
            nested.commit()
        except Exception:
            nested.rollback()
            raise

    async def flush(self) -> None:
        self._sync.flush()

    async def refresh(self, instance: Any, attribute_names: Any = None) -> None:
        self._sync.refresh(instance, attribute_names=attribute_names)

    async def commit(self) -> None:
        self._sync.commit()

    async def rollback(self) -> None:
        self._sync.rollback()

    async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
        return self._sync.execute(statement, *args, **kwargs)


def _sqlite_async_session_factory(db_path: Path):
    engine = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_fks(dbapi_conn: Any, _record: Any) -> None:
        dbapi_conn.isolation_level = None
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    @event.listens_for(engine, "begin")
    def _emit_begin(conn: Any) -> None:
        conn.exec_driver_sql("BEGIN")

    Base.metadata.create_all(engine)
    sync_factory = sessionmaker(bind=engine, expire_on_commit=False)

    @asynccontextmanager
    async def _session_ctx():
        with sync_factory() as sync_session:
            yield _AsyncSqliteSessionAdapter(sync_session)

    return _session_ctx, engine


def test_hc2_timeout_and_transport_error_become_unknown_with_funds_held() -> None:
    h = _make_harness(
        initial_balance=Decimal("500.00"),
        biller_timeout_seconds=0.03,
    )
    api = FastAPI()
    register_exception_handlers(api)
    api.include_router(payments_router)
    api.dependency_overrides[get_payment_service] = lambda: h["svc"]
    api.dependency_overrides[get_wallet_lookup_service] = lambda: h["wallet"]
    client = TestClient(api)
    customer_token = create_access_token(user_id=1, role="CUSTOMER")

    # 1. Timeout (> configured timeout) -> HTTP 202 Unknown, funds held
    h["electro"].sleep_seconds = 0.15
    timeout_res = client.post(
        "/api/v1/payments",
        headers={
            "Authorization": f"Bearer {customer_token}",
            "Idempotency-Key": "hc2-timeout-api-1",
        },
        json={
            "biller_code": "ELECTROCO",
            "service_code": "POSTPAID_ELECTRICITY",
            "customer_account_number": "12345678",
            "bill_amount": "100.00",
        },
    )
    assert timeout_res.status_code == 202
    assert timeout_res.json()["current_state"] == "Unknown"
    assert h["wallet"].available[h["cust_wid"]] == Decimal("397.50")
    assert h["wallet"].held[h["cust_wid"]] == Decimal("102.50")
    assert len(h["pending_events"]) == 1
    assert len(h["failed_events"]) == 0

    # 2. Ambiguous transport error -> Unknown, funds held (never auto-refunded)
    h["electro"].sleep_seconds = 0.0

    async def _exploding_pay(_request):
        raise ConnectionError("Connection reset mid-flight")

    h["electro"].pay = _exploding_pay  # type: ignore[method-assign]
    transport_res = client.post(
        "/api/v1/payments",
        headers={
            "Authorization": f"Bearer {customer_token}",
            "Idempotency-Key": "hc2-transport-api-2",
        },
        json={
            "biller_code": "ELECTROCO",
            "service_code": "POSTPAID_ELECTRICITY",
            "customer_account_number": "12345678",
            "bill_amount": "50.00",
        },
    )
    assert transport_res.status_code == 202
    assert transport_res.json()["current_state"] == "Unknown"
    assert h["wallet"].available[h["cust_wid"]] == Decimal("345.00")
    assert h["wallet"].held[h["cust_wid"]] == Decimal("155.00")
    assert len(h["pending_events"]) == 2
    assert len(h["failed_events"]) == 0


def test_hc2_unknown_state_prohibits_direct_or_automatic_refund() -> None:
    unknown_state = state_for_status(PaymentStatus.UNKNOWN)
    with pytest.raises(InvalidStateTransitionError, match="Unknown"):
        unknown_state.refund()

    agg = PaymentAggregate.create_new(
        payment_reference="PAY-HC2-NO-AUTO-REFUND",
        idempotency_key="hc2-no-auto-refund",
        wallet_id=1,
        biller_id=1,
        service_id=1,
        biller_code="ELECTROCO",
        service_code="POSTPAID_ELECTRICITY",
        customer_account_number="12345678",
        bill_amount=Money(Decimal("100.00")),
        service_fee=Money(Decimal("2.50")),
    )
    agg.hold_funds()
    agg.dispatch_to_biller()
    agg.mark_unknown("Timed out")
    with pytest.raises(InvalidStateTransitionError, match="Unknown"):
        agg.refund("Must not bypass Failed")


def test_hc2_progressive_retry_schedule_1m_5m_15m_and_exhaustion() -> None:
    assert DEFAULT_RETRY_DELAYS_SECONDS == (60, 300, 900)
    schedule = RetrySchedule()
    assert schedule.max_retries == 3

    h = _make_harness(
        initial_balance=Decimal("500.00"),
        biller_timeout_seconds=0.03,
    )
    h["electro"].sleep_seconds = 0.15
    h["electro"].next_query_outcome = BillerOutcome.UNKNOWN

    async def _run() -> None:
        t0 = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
        detail = await h["svc"].pay_bill(
            CreatePaymentCommand(
                actor_user_id=1,
                actor_role="CUSTOMER",
                customer_user_id=1,
                idempotency_key="hc2-exhaust-1",
                biller_code="ELECTROCO",
                service_code="POSTPAID_ELECTRICITY",
                customer_account_number="12345678",
                bill_amount=Money(Decimal("100.00")),
                now=t0,
            )
        )
        assert detail.current_state is PaymentStatus.UNKNOWN
        worker = UnknownPaymentRetryWorker(
            repository=h["repo"],
            biller_factory=h["factory"],
            payment_handler=h["svc"],
        )

        # Boundary checks: 1s before each window is not due yet
        assert await worker.process_due_retries(now=t0 + timedelta(seconds=59)) == []

        # Attempt 1 at +1m (60s)
        r1 = await worker.process_due_retries(now=t0 + timedelta(minutes=1))
        assert len(r1) == 1
        assert r1[0].attempt_number == 1
        assert r1[0].final_state is PaymentStatus.UNKNOWN
        assert r1[0].exhausted is False

        # Not due at +4m59s after attempt 1
        assert await worker.process_due_retries(now=t0 + timedelta(minutes=5, seconds=59)) == []

        # Attempt 2 at +5m (300s after attempt 1 -> t0 + 6m)
        r2 = await worker.process_due_retries(now=t0 + timedelta(minutes=6))
        assert len(r2) == 1
        assert r2[0].attempt_number == 2
        assert r2[0].final_state is PaymentStatus.UNKNOWN
        assert r2[0].exhausted is False

        # Not due at +14m59s after attempt 2
        assert await worker.process_due_retries(now=t0 + timedelta(minutes=20, seconds=59)) == []

        # Attempt 3 at +15m (900s after attempt 2 -> t0 + 21m) -> exhausted, still Unknown!
        r3 = await worker.process_due_retries(now=t0 + timedelta(minutes=21))
        assert len(r3) == 1
        assert r3[0].attempt_number == 3
        assert r3[0].final_state is PaymentStatus.UNKNOWN
        assert r3[0].exhausted is True

        # No 4th retry allowed; payment stays Unknown with funds held for reconciliation
        assert await worker.process_due_retries(now=t0 + timedelta(hours=2)) == []
        persisted = await h["svc"].get_payment_by_reference(detail.payment_reference)
        assert persisted is not None
        assert persisted.current_state is PaymentStatus.UNKNOWN
        assert persisted.retry_count == 3
        assert h["wallet"].held[h["cust_wid"]] == Decimal("102.50")
        assert h["wallet"].available[h["cust_wid"]] == Decimal("397.50")
        assert len(h["failed_events"]) == 0

    asyncio.run(_run())


def test_hc2_retry_resolution_completed_and_failed_updates_ledger_and_events() -> None:
    h = _make_harness(
        initial_balance=Decimal("500.00"),
        biller_timeout_seconds=0.03,
    )
    h["electro"].sleep_seconds = 0.15

    async def _run() -> None:
        t0 = datetime(2026, 12, 15, 11, 0, tzinfo=UTC)
        # 1. Agent Unknown payment -> Retry 1 confirms COMPLETED -> settles + credits 40% commission
        p_ok = await h["svc"].pay_bill(
            CreatePaymentCommand(
                actor_user_id=2,
                actor_role="AGENT",
                customer_user_id=1,
                idempotency_key="hc2-resolve-ok",
                biller_code="ELECTROCO",
                service_code="POSTPAID_ELECTRICITY",
                customer_account_number="12345678",
                bill_amount=Money(Decimal("100.00")),
                agent_id=2,
                now=t0,
            )
        )
        # 2. Customer Unknown payment -> Retry 1 gets FAILED -> Failed -> Refunded, hold released
        p_fail = await h["svc"].pay_bill(
            CreatePaymentCommand(
                actor_user_id=1,
                actor_role="CUSTOMER",
                customer_user_id=1,
                idempotency_key="hc2-resolve-fail",
                biller_code="ELECTROCO",
                service_code="POSTPAID_ELECTRICITY",
                customer_account_number="87654321",
                bill_amount=Money(Decimal("50.00")),
                now=t0 + timedelta(seconds=10),
            )
        )
        assert h["wallet"].held[h["cust_wid"]] == Decimal("155.00")
        assert h["wallet"].available[h["cust_wid"]] == Decimal("345.00")

        worker = UnknownPaymentRetryWorker(
            repository=h["repo"],
            biller_factory=h["factory"],
            payment_handler=h["svc"],
        )

        h["electro"].next_query_outcome = BillerOutcome.COMPLETED
        out_ok = await worker.retry_payment(
            p_ok.payment_reference, now=t0 + timedelta(minutes=1)
        )
        assert out_ok is not None
        assert out_ok.final_state is PaymentStatus.COMPLETED
        assert h["wallet"].available[h["agent_wid"]] == Decimal("1.00")
        assert len(h["completed_events"]) == 1

        h["electro"].next_query_outcome = BillerOutcome.FAILED
        out_fail = await worker.retry_payment(
            p_fail.payment_reference, now=t0 + timedelta(minutes=1, seconds=10)
        )
        assert out_fail is not None
        assert out_fail.final_state is PaymentStatus.REFUNDED
        assert h["wallet"].held[h["cust_wid"]] == Decimal("0.00")
        assert h["wallet"].available[h["cust_wid"]] == Decimal("397.50")
        assert len(h["failed_events"]) == 1

    asyncio.run(_run())


def test_hc2_unknown_retry_runner_executes_against_sqlalchemy_sqlite_and_lifecycle(
    tmp_path: Path,
) -> None:
    session_ctx, engine = _sqlite_async_session_factory(tmp_path / "hc2_retry_runner.db")
    stub_biller = StubBillerAdapter("ELECTROCO")
    stub_biller.next_query_outcome = BillerOutcome.COMPLETED
    factory = BillerAdapterFactory([stub_biller])
    bus = InProcessEventBus()
    completed_events: list[PaymentCompleted] = []
    bus.subscribe(PaymentCompleted, completed_events.append)

    async def _run() -> None:
        t0 = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
        async with session_ctx() as setup_session, setup_session.begin():
            user = UserModel(
                phone_number="01012345678",
                email="hc2-sqlite@example.invalid",
                password_hash="hashed",
                full_name="HC2 SQLite User",
                role="CUSTOMER",
                status="ACTIVE",
            )
            setup_session.add(user)
            await setup_session.flush()

            wallet_svc = WalletService(SqlAlchemyWalletRepository(setup_session))
            wallet = await wallet_svc.create_wallet(user.id)
            await wallet_svc.top_up(
                wallet.wallet_id,
                Money(Decimal("300.00")),
                "HC2-TOPUP-1",
                TopUpSource.SIMULATED_CARD,
            )
            await wallet_svc.hold(
                "PAY-HC2-RUNNER-1",
                wallet.wallet_id,
                Money(Decimal("102.50")),
            )

            biller = BillerModel(
                biller_code="ELECTROCO",
                name="ElectroCo",
                category="ELECTRICITY",
                protocol="REST_JSON",
                status="ACTIVE",
            )
            setup_session.add(biller)
            await setup_session.flush()

            service = BillerServiceModel(
                biller_id=biller.id,
                service_code="POSTPAID_ELECTRICITY",
                service_name="Electricity",
                min_amount=Decimal("5.00"),
                max_amount=Decimal("10000.00"),
                required_fields_spec="[]",
                status="ACTIVE",
            )
            setup_session.add(service)
            await setup_session.flush()

            payment = PaymentModel(
                payment_reference="PAY-HC2-RUNNER-1",
                idempotency_key="idem-hc2-runner-1",
                wallet_id=wallet.wallet_id,
                biller_id=biller.id,
                service_id=service.id,
                customer_account_number="12345678",
                bill_amount=Decimal("100.00"),
                service_fee=Decimal("2.50"),
                agent_commission=Decimal("0.00"),
                total_amount=Decimal("102.50"),
                currency="EGP",
                current_state=PaymentStatus.UNKNOWN.value,
                retry_count=0,
                created_at=t0,
                updated_at=t0,
            )
            setup_session.add(payment)
            wallet_id = wallet.wallet_id

        runner = UnknownPaymentRetryRunner(
            session_factory=session_ctx,  # type: ignore[arg-type]
            biller_factory=factory,
            event_bus=bus,
            payment_service_factory=build_payment_service,
            poll_interval_seconds=60.0,
        )

        # Before 1 minute has elapsed, no retry should execute
        assert await runner.run_once(now=t0 + timedelta(seconds=30)) == []

        # At +1 minute, runner processes the due Unknown payment and commits Completed
        outcomes = await runner.run_once(now=t0 + timedelta(minutes=1))
        assert len(outcomes) == 1
        assert outcomes[0].payment_reference == "PAY-HC2-RUNNER-1"
        assert outcomes[0].attempt_number == 1
        assert outcomes[0].final_state is PaymentStatus.COMPLETED
        assert len(completed_events) == 1
        assert completed_events[0].payment_ref == "PAY-HC2-RUNNER-1"

        async with session_ctx() as verify_session:
            loaded = await SqlAlchemyPaymentRepository(verify_session).get_by_reference(
                "PAY-HC2-RUNNER-1"
            )
            assert loaded is not None
            assert loaded.aggregate.current_state is PaymentStatus.COMPLETED
            assert loaded.aggregate.retry_count == 1
            balances = await WalletService(
                SqlAlchemyWalletRepository(verify_session)
            ).get_balances(wallet_id)
            assert balances.available == Money(Decimal("197.50"))
            assert balances.held == Money(Decimal("0.00"))

        # Verify background start/stop lifecycle works cleanly
        runner.start()
        assert runner.is_running is True
        await runner.stop()
        assert runner.is_running is False

    try:
        asyncio.run(_run())
    finally:
        engine.dispose()
