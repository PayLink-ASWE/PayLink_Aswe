# Owner: P2 | cross-module protocol conformance and port integration tests
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.core.money import Money
from app.modules.biller_integration.port import BillerOutcome, BillerPaymentResult
from app.modules.fraud.rules import PaymentActivityPort
from app.modules.payments.contracts import (
    CreatePaymentCommand,
    PaymentCommandPort,
    PaymentQueryPort,
    PaymentResultPort,
)
from app.modules.payments.repository import (
    InMemoryPaymentRepository,
    SqlAlchemyPaymentRepository,
)
from app.modules.payments.retry import RetrySchedule
from app.modules.payments.tests.test_payment_service_and_retry import _make_harness


def test_p2_implementations_conform_to_all_team_protocols() -> None:
    from app.modules.payments.service import PaymentService

    h = _make_harness()
    assert isinstance(h["svc"], PaymentCommandPort)
    assert isinstance(h["svc"], PaymentQueryPort)
    assert isinstance(h["svc"], PaymentResultPort)
    assert isinstance(h["repo"], PaymentActivityPort)
    assert callable(getattr(h["repo"], "list_payments", None))
    assert callable(getattr(SqlAlchemyPaymentRepository, "list_payments", None))
    assert issubclass(PaymentService, object)
    assert isinstance(InMemoryPaymentRepository(), PaymentActivityPort)


def test_payment_activity_port_q02_daily_total_and_reconciliation_source() -> None:
    h = _make_harness(initial_balance=Decimal("1000.00"))
    t0 = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)

    async def _run() -> None:
        # 1. Completed payment (100.00 EGP bill) -> counts toward daily limit
        p1 = await h["svc"].pay_bill(
            CreatePaymentCommand(
                actor_user_id=1,
                actor_role="CUSTOMER",
                customer_user_id=1,
                idempotency_key="idem-q02-1",
                biller_code="ELECTROCO",
                service_code="POSTPAID_ELECTRICITY",
                customer_account_number="12345678",
                bill_amount=Money(Decimal("100.00")),
                now=t0,
            )
        )
        # 2. Failed/Refunded payment (150.00 EGP bill) -> excluded from daily limit
        h["electro"].next_outcome = BillerOutcome.FAILED
        p2 = await h["svc"].pay_bill(
            CreatePaymentCommand(
                actor_user_id=1,
                actor_role="CUSTOMER",
                customer_user_id=1,
                idempotency_key="idem-q02-2",
                biller_code="ELECTROCO",
                service_code="POSTPAID_ELECTRICITY",
                customer_account_number="12345678",
                bill_amount=Money(Decimal("150.00")),
                now=t0 + timedelta(minutes=1),
            )
        )
        # 3. Unknown payment (200.00 EGP bill) -> counts toward daily limit (Q-02)
        h["electro"].next_outcome = BillerOutcome.UNKNOWN
        p3 = await h["svc"].pay_bill(
            CreatePaymentCommand(
                actor_user_id=1,
                actor_role="CUSTOMER",
                customer_user_id=1,
                idempotency_key="idem-q02-3",
                biller_code="ELECTROCO",
                service_code="POSTPAID_ELECTRICITY",
                customer_account_number="12345678",
                bill_amount=Money(Decimal("200.00")),
                now=t0 + timedelta(minutes=2),
            )
        )

        day_start = datetime(2026, 12, 13, 0, 0, tzinfo=UTC)
        day_end = datetime(2026, 12, 14, 0, 0, tzinfo=UTC)
        daily_total = await h["repo"].get_daily_payment_total(
            1, day_start=day_start, day_end=day_end
        )
        assert daily_total == Money(Decimal("300.00"))

        recent = await h["repo"].count_recent_payments(
            1, since=t0 - timedelta(seconds=1)
        )
        assert recent == 3

        snapshots = await h["repo"].list_payments(
            period_start=day_start, period_end=day_end
        )
        by_ref = {s.payment_ref: s for s in snapshots}
        assert by_ref[p1.payment_reference].state == "Completed"
        assert by_ref[p1.payment_reference].amount == Decimal("100.00")
        assert by_ref[p2.payment_reference].state == "Refunded"
        assert by_ref[p3.payment_reference].state == "Unknown"

        # Unknown -> Failed -> Refunded via reconciliation/callback result
        ack = await h["svc"].apply_provider_result(
            BillerPaymentResult(
                outcome=BillerOutcome.FAILED,
                biller_code="ELECTROCO",
                payment_reference=p3.payment_reference,
                error_code="RECON_NOT_FOUND",
                reason="Missing in biller settlement file",
            )
        )
        assert ack.payment_state == "Refunded"

    asyncio.run(_run())


def test_retry_schedule_intervals_are_1_5_15_minutes() -> None:
    schedule = RetrySchedule()
    assert schedule.max_retries == 3
    assert schedule.delay_for_attempt(0) == timedelta(minutes=1)
    assert schedule.delay_for_attempt(1) == timedelta(minutes=5)
    assert schedule.delay_for_attempt(2) == timedelta(minutes=15)
    assert schedule.delay_for_attempt(3) is None
