# Owner: P1 | wallet ledger
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from app.core.money import InvalidMoneyError, Money
from app.modules.wallet.domain import (
    BalanceType,
    EntryType,
    OperationType,
    ensure_positive_money,
)


@dataclass(frozen=True, slots=True)
class LedgerPosting:
    """Immutable value object representing a single double-entry ledger line."""

    wallet_id: int
    entry_type: EntryType
    balance_type: BalanceType
    operation_type: OperationType
    amount: Money
    reference_id: str
    payment_id: int | None = None
    description: str | None = None

    def __post_init__(self) -> None:
        ensure_positive_money(self.amount, label="ledger amount")
        if not self.reference_id.strip():
            raise InvalidMoneyError("Ledger reference_id cannot be empty.")


def build_topup_entries(
    *,
    wallet_id: int,
    amount: Money,
    reference_id: str,
    description: str | None = None,
) -> list[LedgerPosting]:
    """Build immutable credit entry for wallet top-up."""
    ensure_positive_money(amount, label="top-up amount")
    return [
        LedgerPosting(
            wallet_id=wallet_id,
            entry_type=EntryType.CREDIT,
            balance_type=BalanceType.AVAILABLE,
            operation_type=OperationType.TOPUP,
            amount=amount,
            reference_id=reference_id,
            description=description or "Wallet top-up",
        )
    ]


def build_hold_entries(
    *,
    wallet_id: int,
    amount: Money,
    reference_id: str,
    payment_id: int | None = None,
) -> list[LedgerPosting]:
    """Build balanced AVAILABLE->HELD double-entry pair for PAYMENT_HOLD."""
    ensure_positive_money(amount, label="hold amount")
    return [
        LedgerPosting(
            wallet_id=wallet_id,
            entry_type=EntryType.DEBIT,
            balance_type=BalanceType.AVAILABLE,
            operation_type=OperationType.PAYMENT_HOLD,
            amount=amount,
            reference_id=reference_id,
            payment_id=payment_id,
            description=f"Hold funds for {reference_id}",
        ),
        LedgerPosting(
            wallet_id=wallet_id,
            entry_type=EntryType.CREDIT,
            balance_type=BalanceType.HELD,
            operation_type=OperationType.PAYMENT_HOLD,
            amount=amount,
            reference_id=reference_id,
            payment_id=payment_id,
            description=f"Reserve held funds for {reference_id}",
        ),
    ]


def build_settle_entries(
    *,
    wallet_id: int,
    bill_amount: Money,
    service_fee: Money,
    reference_id: str,
    payment_id: int | None = None,
) -> list[LedgerPosting]:
    """Build HELD debit entries for bill settlement and optional service fee."""
    ensure_positive_money(bill_amount, label="bill_amount")
    entries = [
        LedgerPosting(
            wallet_id=wallet_id,
            entry_type=EntryType.DEBIT,
            balance_type=BalanceType.HELD,
            operation_type=OperationType.PAYMENT_SETTLE,
            amount=bill_amount,
            reference_id=reference_id,
            payment_id=payment_id,
            description=f"Settle bill payment {reference_id}",
        )
    ]
    if service_fee.to_decimal() > Decimal("0.00"):
        entries.append(
            LedgerPosting(
                wallet_id=wallet_id,
                entry_type=EntryType.DEBIT,
                balance_type=BalanceType.HELD,
                operation_type=OperationType.FEE_CHARGE,
                amount=service_fee,
                reference_id=reference_id,
                payment_id=payment_id,
                description=f"Service fee for {reference_id}",
            )
        )
    return entries


def build_release_entries(
    *,
    wallet_id: int,
    amount: Money,
    reference_id: str,
    reason: str,
    payment_id: int | None = None,
) -> list[LedgerPosting]:
    """Build balanced HELD->AVAILABLE double-entry pair for HOLD_RELEASE."""
    ensure_positive_money(amount, label="release amount")
    return [
        LedgerPosting(
            wallet_id=wallet_id,
            entry_type=EntryType.DEBIT,
            balance_type=BalanceType.HELD,
            operation_type=OperationType.HOLD_RELEASE,
            amount=amount,
            reference_id=reference_id,
            payment_id=payment_id,
            description=f"Release hold for {reference_id}: {reason}",
        ),
        LedgerPosting(
            wallet_id=wallet_id,
            entry_type=EntryType.CREDIT,
            balance_type=BalanceType.AVAILABLE,
            operation_type=OperationType.HOLD_RELEASE,
            amount=amount,
            reference_id=reference_id,
            payment_id=payment_id,
            description=f"Return released funds for {reference_id}",
        ),
    ]


def build_commission_entries(
    *,
    agent_wallet_id: int,
    amount: Money,
    reference_id: str,
    payment_id: int | None = None,
) -> list[LedgerPosting]:
    """Build CREDIT AVAILABLE entry for agent commission (skip if 0.00 EGP per Q-08)."""
    if amount.to_decimal() == Decimal("0.00"):
        return []
    return [
        LedgerPosting(
            wallet_id=agent_wallet_id,
            entry_type=EntryType.CREDIT,
            balance_type=BalanceType.AVAILABLE,
            operation_type=OperationType.COMMISSION_CREDIT,
            amount=amount,
            reference_id=reference_id,
            payment_id=payment_id,
            description=f"Agent commission for {reference_id}",
        )
    ]


def compute_balances_from_entries(
    entries: Iterable[LedgerPosting],
) -> tuple[Money, Money]:
    """Derive (available, held) balances from immutable ledger postings."""
    available_raw = Decimal("0.00")
    held_raw = Decimal("0.00")

    for entry in entries:
        signed = (
            entry.amount.to_decimal()
            if entry.entry_type == EntryType.CREDIT
            else -entry.amount.to_decimal()
        )
        if entry.balance_type == BalanceType.AVAILABLE:
            available_raw += signed
        elif entry.balance_type == BalanceType.HELD:
            held_raw += signed

    if available_raw < Decimal("0.00") or held_raw < Decimal("0.00"):
        raise InvalidMoneyError(
            f"Ledger invariant violated: available={available_raw}, held={held_raw}."
        )
    return Money(available_raw), Money(held_raw)
