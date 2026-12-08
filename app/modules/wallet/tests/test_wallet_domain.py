from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.money import InvalidMoneyError, Money
from app.modules.wallet.contracts import (
    InsufficientFundsError,
    WalletInactiveError,
    WalletStatus,
)
from app.modules.wallet.domain import (
    BalanceType,
    EntryType,
    OperationType,
    WalletDomain,
    ensure_positive_money,
)
from app.modules.wallet.ledger import (
    LedgerPosting,
    build_commission_entries,
    build_hold_entries,
    build_release_entries,
    build_settle_entries,
    build_topup_entries,
    compute_balances_from_entries,
)


def test_ledger_when_topup_hold_settle_then_balances_derive_accurately() -> None:
    entries: list[LedgerPosting] = []
    entries.extend(
        build_topup_entries(
            wallet_id=1,
            amount=Money(Decimal("500.00")),
            reference_id="TOP-1",
            description="Card top-up",
        )
    )
    entries.extend(
        build_hold_entries(
            wallet_id=1,
            amount=Money(Decimal("352.50")),
            reference_id="PAY-1",
            payment_id=10,
        )
    )
    available, held = compute_balances_from_entries(entries)
    assert available == Money(Decimal("147.50"))
    assert held == Money(Decimal("352.50"))

    entries.extend(
        build_settle_entries(
            wallet_id=1,
            bill_amount=Money(Decimal("350.00")),
            service_fee=Money(Decimal("2.50")),
            reference_id="PAY-1",
            payment_id=10,
        )
    )
    available_after, held_after = compute_balances_from_entries(entries)
    assert available_after == Money(Decimal("147.50"))
    assert held_after == Money.zero()


def test_ledger_when_hold_then_release_then_available_restored() -> None:
    entries: list[LedgerPosting] = []
    entries.extend(
        build_topup_entries(wallet_id=1, amount=Money(Decimal("200.00")), reference_id="T-1")
    )
    entries.extend(
        build_hold_entries(wallet_id=1, amount=Money(Decimal("80.00")), reference_id="P-1")
    )
    entries.extend(
        build_release_entries(
            wallet_id=1,
            amount=Money(Decimal("80.00")),
            reference_id="P-1",
            reason="AquaCo refusal",
        )
    )
    available, held = compute_balances_from_entries(entries)
    assert available == Money(Decimal("200.00"))
    assert held == Money.zero()


def test_ledger_when_settle_zero_fee_then_skips_fee_charge_entry() -> None:
    entries = build_settle_entries(
        wallet_id=1,
        bill_amount=Money(Decimal("100.00")),
        service_fee=Money.zero(),
        reference_id="PAY-PROMO",
    )
    assert len(entries) == 1
    assert entries[0].operation_type == OperationType.PAYMENT_SETTLE
    assert entries[0].entry_type == EntryType.DEBIT
    assert entries[0].balance_type == BalanceType.HELD


def test_ledger_when_commission_zero_then_returns_empty_entries() -> None:
    assert build_commission_entries(
        agent_wallet_id=2,
        amount=Money.zero(),
        reference_id="PAY-PROMO",
    ) == []

    comm_entries = build_commission_entries(
        agent_wallet_id=2,
        amount=Money(Decimal("1.00")),
        reference_id="PAY-1",
        payment_id=10,
    )
    assert len(comm_entries) == 1
    assert comm_entries[0].operation_type == OperationType.COMMISSION_CREDIT
    assert comm_entries[0].entry_type == EntryType.CREDIT
    assert comm_entries[0].balance_type == BalanceType.AVAILABLE


def test_wallet_domain_when_insufficient_or_inactive_then_raises() -> None:
    active_wallet = WalletDomain(
        wallet_id=1,
        user_id=10,
        currency="EGP",
        status=WalletStatus.ACTIVE,
        available=Money(Decimal("100.00")),
        held=Money.zero(),
    )
    active_wallet.ensure_can_hold(Money(Decimal("100.00")))

    with pytest.raises(InsufficientFundsError):
        active_wallet.ensure_can_hold(Money(Decimal("100.01")))

    frozen_wallet = WalletDomain(
        wallet_id=1,
        user_id=10,
        currency="EGP",
        status=WalletStatus.FROZEN,
        available=Money(Decimal("100.00")),
        held=Money.zero(),
    )
    with pytest.raises(WalletInactiveError):
        frozen_wallet.ensure_active()


def test_ensure_positive_money_when_zero_then_raises_invalid_money() -> None:
    with pytest.raises(InvalidMoneyError):
        ensure_positive_money(Money.zero())
