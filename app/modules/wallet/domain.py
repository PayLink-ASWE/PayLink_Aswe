# Owner: P1 | wallet domain
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from app.core.money import InvalidMoneyError, Money
from app.modules.wallet.contracts import (
    HoldNotFoundError,
    InsufficientFundsError,
    WalletInactiveError,
    WalletStatus,
)


class EntryType(StrEnum):
    """Accounting classification of an immutable ledger entry."""

    CREDIT = "CREDIT"
    DEBIT = "DEBIT"


class BalanceType(StrEnum):
    """Target wallet bucket updated by a ledger entry."""

    AVAILABLE = "AVAILABLE"
    HELD = "HELD"


class OperationType(StrEnum):
    """Business operation recorded in ledger_entries (ER-Diagram)."""

    TOPUP = "TOPUP"
    PAYMENT_HOLD = "PAYMENT_HOLD"
    HOLD_RELEASE = "HOLD_RELEASE"
    PAYMENT_SETTLE = "PAYMENT_SETTLE"
    FEE_CHARGE = "FEE_CHARGE"
    COMMISSION_CREDIT = "COMMISSION_CREDIT"
    REFUND = "REFUND"


def ensure_positive_money(amount: Money, *, label: str = "amount") -> Money:
    """Enforce strictly positive (> 0.00 EGP) monetary amount for ledger rows."""
    if not isinstance(amount, Money):
        raise TypeError(f"{label} must be a Money instance.")
    if amount.to_decimal() <= Decimal("0.00"):
        raise InvalidMoneyError(f"{label} must be greater than 0.00 EGP.")
    return amount


@dataclass(frozen=True, slots=True)
class WalletDomain:
    """Pure domain entity encapsulating wallet invariants (no DB/API coupling)."""

    wallet_id: int
    user_id: int
    currency: str
    status: WalletStatus
    available: Money
    held: Money

    def ensure_active(self) -> None:
        """Reject operations on FROZEN or CLOSED wallets."""
        if self.status != WalletStatus.ACTIVE:
            raise WalletInactiveError(
                f"Wallet {self.wallet_id} is {self.status.value} and cannot transact."
            )

    def ensure_can_hold(self, amount: Money) -> None:
        """Validate wallet status, positive hold amount, and available balance."""
        self.ensure_active()
        ensure_positive_money(amount, label="hold amount")
        if self.available < amount:
            raise InsufficientFundsError(
                f"Insufficient available balance: have {self.available.to_str()} EGP, "
                f"need {amount.to_str()} EGP."
            )

    def ensure_can_settle_or_release(self, amount: Money) -> None:
        """Validate positive amount and sufficient held balance."""
        ensure_positive_money(amount, label="held amount")
        if self.held < amount:
            raise HoldNotFoundError(
                f"Held balance {self.held.to_str()} EGP is less than "
                f"requested {amount.to_str()} EGP."
            )
