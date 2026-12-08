from __future__ import annotations

import inspect
from datetime import datetime, timezone
from decimal import Decimal

from app.core.money import Money
from app.modules.accounts.contracts import (
    AccountProfile,
    AccountsPort,
    AgentProfile,
    CustomerProfile,
    RegisterAgentInput,
    RegisterCustomerInput,
    UserRole,
    UserStatus,
    VerificationLevel,
)
from app.modules.fraud.contracts import (
    FraudCheckContext,
    FraudCheckResult,
    FraudPort,
    RuleEvaluation,
)
from app.modules.wallet.contracts import (
    CommissionResult,
    HoldResult,
    ReleaseResult,
    SettleResult,
    TopUpResult,
    TopUpSource,
    WalletBalances,
    WalletPort,
    WalletStatus,
    WalletSummary,
)


def test_wallet_port_when_inspected_then_exposes_required_async_operations() -> None:
    required_methods = {
        "create_wallet",
        "get_wallet_by_user_id",
        "get_balances",
        "get_ledger_entries",
        "hold",
        "settle",
        "release",
        "top_up",
        "credit_commission",
    }
    for name in required_methods:
        fn = getattr(WalletPort, name)
        assert inspect.iscoroutinefunction(fn), f"WalletPort.{name} must be async"

    balances = WalletBalances(
        wallet_id=1,
        available=Money(Decimal("500.00")),
        held=Money(Decimal("100.00")),
        currency="EGP",
        status=WalletStatus.ACTIVE,
    )
    assert balances.available.to_decimal() == Decimal("500.00")
    assert balances.held.to_decimal() == Decimal("100.00")

    summary = WalletSummary(1, 10, "EGP", WalletStatus.ACTIVE)
    assert summary.status == WalletStatus.ACTIVE

    hold_res = HoldResult(
        "PAY-1", 1, Money(Decimal("50.00")), Money(Decimal("450.00")), Money(Decimal("150.00"))
    )
    settle_res = SettleResult(
        "PAY-1",
        1,
        Money(Decimal("47.50")),
        Money(Decimal("2.50")),
        Money(Decimal("450.00")),
        Money(Decimal("100.00")),
    )
    release_res = ReleaseResult(
        "PAY-1",
        1,
        Money(Decimal("50.00")),
        "Biller refused",
        Money(Decimal("500.00")),
        Money(Decimal("100.00")),
    )
    topup_res = TopUpResult(
        1, Money(Decimal("200.00")), "TOP-1", TopUpSource.SIMULATED_CARD, Money(Decimal("700.00"))
    )
    comm_res = CommissionResult(
        "PAY-1", 2, Money(Decimal("1.00")), Money(Decimal("1.00"))
    )
    assert hold_res.held_amount.to_decimal() == Decimal("50.00")
    assert settle_res.service_fee.to_decimal() == Decimal("2.50")
    assert release_res.reason == "Biller refused"
    assert topup_res.source == TopUpSource.SIMULATED_CARD
    assert comm_res.commission_amount.to_decimal() == Decimal("1.00")


def test_accounts_port_when_inspected_then_exposes_required_async_operations() -> None:
    required_methods = {
        "get_account_by_id",
        "get_account_by_phone",
        "get_account_by_email",
        "get_customer_profile",
        "get_agent_profile",
        "register_customer",
        "register_agent",
        "upgrade_to_verified",
        "block_account",
        "unblock_account",
        "is_account_blocked",
    }
    for name in required_methods:
        fn = getattr(AccountsPort, name)
        assert inspect.iscoroutinefunction(fn), f"AccountsPort.{name} must be async"

    now = datetime.now(timezone.utc)
    acc = AccountProfile(
        user_id=1,
        full_name="Sara Ahmed",
        phone_number="01012345678",
        email="sara@example.com",
        role=UserRole.CUSTOMER,
        status=UserStatus.ACTIVE,
        blocked_until=None,
    )
    cust = CustomerProfile(
        user_id=1,
        verification_level=VerificationLevel.BASIC,
        national_id=None,
        daily_payment_limit=Money(Decimal("5000.00")),
        kyc_verified_at=None,
        status=UserStatus.ACTIVE,
        blocked_until=None,
    )
    agent = AgentProfile(
        user_id=2,
        agency_name="Cairo Shop",
        terminal_id="TERM-01",
        commission_rate=Decimal("0.4000"),
        location_address="Cairo",
        status=UserStatus.ACTIVE,
    )
    reg = RegisterCustomerInput("Sara", "01012345678", "sara@example.com", "secret")
    agent_reg = RegisterAgentInput(
        "Ali", "01099999999", "ali@example.com", "secret", "Shop", "TERM-01"
    )
    assert acc.role == UserRole.CUSTOMER
    assert cust.daily_payment_limit.to_decimal() == Decimal("5000.00")
    assert agent.commission_rate == Decimal("0.4000")
    assert reg.email == "sara@example.com"
    assert agent_reg.terminal_id == "TERM-01"
    assert now.tzinfo is not None


def test_fraud_port_when_inspected_then_exposes_async_check_and_dtos() -> None:
    assert inspect.iscoroutinefunction(FraudPort.check)

    ctx = FraudCheckContext(
        customer_id=1,
        bill_amount=Money(Decimal("350.00")),
        service_fee=Money(Decimal("2.50")),
        total_amount=Money(Decimal("352.50")),
        biller_code="ELECTROCO",
        service_code="ELECTRICITY_BILL",
    )
    res = FraudCheckResult(
        allowed=True,
        evaluations=(RuleEvaluation(rule_name="account_block", passed=True),),
    )
    assert ctx.total_amount.to_decimal() == Decimal("352.50")
    assert res.allowed is True
    assert res.evaluations[0].passed is True
