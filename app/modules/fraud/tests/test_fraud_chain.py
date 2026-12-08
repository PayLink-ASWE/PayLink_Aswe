from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.core.config import Settings
from app.core.money import Money
from app.modules.accounts.contracts import RegisterCustomerInput
from app.modules.accounts.service import AccountsService
from app.modules.accounts.tests.test_accounts_service import (
    FakeAccountsRepository,
    StubWalletCreator,
)
from app.modules.fraud.contracts import FraudCheckContext, FraudPort
from app.modules.fraud.service import FraudService


class FakePaymentActivityPort:
    def __init__(self, *, daily_total: Decimal = Decimal("0.00"), recent_count: int = 0) -> None:
        self.daily_total = Money(daily_total)
        self.recent_count = recent_count
        self.daily_calls = 0
        self.velocity_calls = 0

    async def get_daily_payment_total(
        self,
        customer_id: int,
        *,
        day_start: datetime,
        day_end: datetime,
    ) -> Money:
        self.daily_calls += 1
        assert day_end - day_start == timedelta(days=1)
        return self.daily_total

    async def count_recent_payments(
        self,
        customer_id: int,
        *,
        since: datetime,
    ) -> int:
        self.velocity_calls += 1
        return self.recent_count


def _test_settings() -> Settings:
    return Settings()


def _make_context(
    customer_id: int,
    bill_amount: str,
    *,
    service_fee: str = "2.50",
    checked_at: datetime | None = None,
) -> FraudCheckContext:
    bill = Money(Decimal(bill_amount))
    fee = Money(Decimal(service_fee))
    return FraudCheckContext(
        customer_id=customer_id,
        bill_amount=bill,
        service_fee=fee,
        total_amount=bill + fee,
        biller_code="ELECTROCO",
        service_code="ELECTRICITY_BILL",
        checked_at=checked_at or datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc),
    )


def test_fraud_service_when_instantiated_then_conforms_to_fraud_port() -> None:
    accounts = AccountsService(FakeAccountsRepository(), wallet_port=StubWalletCreator())
    svc = FraudService(
        accounts_port=accounts,
        payment_activity_port=FakePaymentActivityPort(),
        settings=_test_settings(),
    )
    assert isinstance(svc, FraudPort)


def test_fraud_chain_when_all_rules_pass_then_allows_and_records_all_four_evaluations() -> None:
    async def _run() -> None:
        accounts = AccountsService(FakeAccountsRepository(), wallet_port=StubWalletCreator())
        cust = await accounts.register_customer(
            RegisterCustomerInput("Sara", "01012345678", "sara@example.com", "Password123!")
        )
        activity = FakePaymentActivityPort(daily_total=Decimal("1000.00"), recent_count=2)
        svc = FraudService(
            accounts_port=accounts,
            payment_activity_port=activity,
            settings=_test_settings(),
        )

        res = await svc.check(_make_context(cust.user_id, "350.00"))
        assert res.allowed is True
        assert res.failed_rule is None
        assert len(res.evaluations) == 4
        assert [e.rule_name for e in res.evaluations] == [
            "account_block_check",
            "single_payment_limit_check",
            "daily_limit_check",
            "velocity_check",
        ]

    asyncio.run(_run())


def test_fraud_chain_when_account_blocked_then_short_circuits_without_querying_activity() -> None:
    async def _run() -> None:
        accounts = AccountsService(FakeAccountsRepository(), wallet_port=StubWalletCreator())
        cust = await accounts.register_customer(
            RegisterCustomerInput("Sara", "01012345678", "sara@example.com", "Password123!")
        )
        now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc)
        await accounts.block_account(cust.user_id, "Manual block")

        activity = FakePaymentActivityPort()
        svc = FraudService(
            accounts_port=accounts,
            payment_activity_port=activity,
            settings=_test_settings(),
        )

        res = await svc.check(_make_context(cust.user_id, "100.00", checked_at=now))
        assert res.allowed is False
        assert res.failed_rule == "account_block_check"
        assert activity.daily_calls == 0
        assert activity.velocity_calls == 0

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("amount", "expected_allowed"),
    [
        ("4.99", False),
        ("5.00", True),
        ("10000.00", True),
        ("10000.01", False),
    ],
)
def test_fraud_chain_when_single_payment_boundaries_then_enforced(
    amount: str, expected_allowed: bool
) -> None:
    async def _run() -> None:
        accounts = AccountsService(FakeAccountsRepository(), wallet_port=StubWalletCreator())
        cust = await accounts.register_customer(
            RegisterCustomerInput("Sara", "01012345678", "sara@example.com", "Password123!")
        )
        await accounts.upgrade_to_verified(cust.user_id, "29901011234567")

        svc = FraudService(
            accounts_port=accounts,
            payment_activity_port=FakePaymentActivityPort(),
            settings=_test_settings(),
        )
        res = await svc.check(_make_context(cust.user_id, amount))
        assert res.allowed is expected_allowed
        if not expected_allowed:
            assert res.failed_rule == "single_payment_limit_check"

    asyncio.run(_run())


def test_fraud_chain_when_daily_limit_exceeded_for_basic_and_verified_then_rejected() -> None:
    async def _run() -> None:
        accounts = AccountsService(FakeAccountsRepository(), wallet_port=StubWalletCreator())
        cust = await accounts.register_customer(
            RegisterCustomerInput("Sara", "01012345678", "sara@example.com", "Password123!")
        )

        # Basic limit is 5,000.00 EGP
        svc_over = FraudService(
            accounts_port=accounts,
            payment_activity_port=FakePaymentActivityPort(daily_total=Decimal("4900.00")),
            settings=_test_settings(),
        )
        res = await svc_over.check(_make_context(cust.user_id, "100.01"))
        assert res.allowed is False
        assert res.failed_rule == "daily_limit_check"

        # Upgrade to Verified -> limit becomes 30,000.00 EGP
        await accounts.upgrade_to_verified(cust.user_id, "29901011234567")
        res_verified_ok = await svc_over.check(_make_context(cust.user_id, "100.01"))
        assert res_verified_ok.allowed is True

        svc_verified_over = FraudService(
            accounts_port=accounts,
            payment_activity_port=FakePaymentActivityPort(daily_total=Decimal("29500.00")),
            settings=_test_settings(),
        )
        res_verified_fail = await svc_verified_over.check(_make_context(cust.user_id, "500.01"))
        assert res_verified_fail.allowed is False
        assert res_verified_fail.failed_rule == "daily_limit_check"

    asyncio.run(_run())


def test_fraud_chain_when_velocity_exceeds_5_in_60s_then_blocks_for_10_minutes() -> None:
    async def _run() -> None:
        accounts = AccountsService(FakeAccountsRepository(), wallet_port=StubWalletCreator())
        cust = await accounts.register_customer(
            RegisterCustomerInput("Sara", "01012345678", "sara@example.com", "Password123!")
        )
        now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc)

        # 5th payment (4 prior) passes
        svc_5th = FraudService(
            accounts_port=accounts,
            payment_activity_port=FakePaymentActivityPort(recent_count=4),
            settings=_test_settings(),
        )
        res_5th = await svc_5th.check(_make_context(cust.user_id, "50.00", checked_at=now))
        assert res_5th.allowed is True

        # 6th payment (5 prior) triggers 10-minute block
        svc_6th = FraudService(
            accounts_port=accounts,
            payment_activity_port=FakePaymentActivityPort(recent_count=5),
            settings=_test_settings(),
        )
        res_6th = await svc_6th.check(_make_context(cust.user_id, "50.00", checked_at=now))
        assert res_6th.allowed is False
        assert res_6th.failed_rule == "velocity_check"
        assert res_6th.blocked_until == now + timedelta(minutes=10)

        # Subsequent attempt within 10 minutes is blocked at Handler 1
        res_during = await svc_5th.check(
            _make_context(cust.user_id, "50.00", checked_at=now + timedelta(minutes=5))
        )
        assert res_during.allowed is False
        assert res_during.failed_rule == "account_block_check"

        # After 10 minutes expire, account is unblocked
        res_after = await svc_5th.check(
            _make_context(cust.user_id, "50.00", checked_at=now + timedelta(minutes=10, seconds=1))
        )
        assert res_after.allowed is True

    asyncio.run(_run())
