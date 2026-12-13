# Owner: P1 | wallet contracts
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol, runtime_checkable

from app.core.money import Money


class WalletStatus(StrEnum):
    """Operational lifecycle status of a PayLink wallet."""

    ACTIVE = "ACTIVE"
    FROZEN = "FROZEN"
    CLOSED = "CLOSED"


class TopUpSource(StrEnum):
    """Supported funding sources for wallet top-ups (FR-4)."""

    SIMULATED_CARD = "SIMULATED_CARD"
    AGENT_CASH = "AGENT_CASH"


class WalletError(Exception):
    """Base domain exception for wallet operations."""


class WalletNotFoundError(WalletError):
    """Raised when a target wallet does not exist."""


class WalletInactiveError(WalletError):
    """Raised when a wallet is FROZEN or CLOSED."""


class InsufficientFundsError(WalletError):
    """Raised when available balance is lower than the requested hold amount."""


class HoldNotFoundError(WalletError):
    """Raised when settling or releasing a hold that has no matching active hold."""


class DuplicateLedgerOperationError(WalletError):
    """Raised when an operation with the same idempotent reference already exists."""


@dataclass(frozen=True, slots=True)
class WalletSummary:
    """Lightweight wallet identity and status representation."""

    wallet_id: int
    user_id: int
    currency: str
    status: WalletStatus


@dataclass(frozen=True, slots=True)
class WalletBalances:
    """Ledger-derived wallet balances (FR-3, FR-5)."""

    wallet_id: int
    available: Money
    held: Money
    currency: str
    status: WalletStatus


@dataclass(frozen=True, slots=True)
class HoldResult:
    """Outcome of reserving funds from available to held balance."""

    payment_ref: str
    wallet_id: int
    held_amount: Money
    available_after: Money
    held_after: Money


@dataclass(frozen=True, slots=True)
class SettleResult:
    """Outcome of settling held funds upon payment completion."""

    payment_ref: str
    wallet_id: int
    bill_amount: Money
    service_fee: Money
    available_after: Money
    held_after: Money


@dataclass(frozen=True, slots=True)
class ReleaseResult:
    """Outcome of releasing held funds back to available balance on failure."""

    payment_ref: str
    wallet_id: int
    released_amount: Money
    reason: str
    available_after: Money
    held_after: Money


@dataclass(frozen=True, slots=True)
class TopUpResult:
    """Outcome of crediting funds into a wallet's available balance."""

    wallet_id: int
    amount: Money
    reference_id: str
    source: TopUpSource
    available_after: Money


@dataclass(frozen=True, slots=True)
class CommissionResult:
    """Outcome of crediting an agent's 40% commission upon payment completion."""

    payment_ref: str
    agent_wallet_id: int
    commission_amount: Money
    available_after: Money


@dataclass(frozen=True, slots=True)
class LedgerEntryRecord:
    """Read-only projection of an immutable ledger entry (FR-3, FR-5)."""

    entry_id: int
    wallet_id: int
    entry_type: str
    balance_type: str
    operation_type: str
    amount: Money
    currency: str
    reference_id: str
    payment_id: int | None
    description: str | None
    created_at: datetime


@runtime_checkable
class WalletPort(Protocol):
    """Public interface exposed by the Wallet module to Accounts and Payments."""

    async def create_wallet(
        self,
        user_id: int,
        currency: str = "EGP",
    ) -> WalletSummary: ...

    async def get_wallet_by_user_id(self, user_id: int) -> WalletSummary: ...

    async def get_balances(self, wallet_id: int) -> WalletBalances: ...

    async def get_ledger_entries(
        self,
        wallet_id: int,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[LedgerEntryRecord]: ...

    async def hold(
        self,
        payment_ref: str,
        wallet_id: int,
        amount: Money,
        *,
        payment_id: int | None = None,
    ) -> HoldResult: ...

    async def settle(
        self,
        payment_ref: str,
        wallet_id: int,
        bill_amount: Money,
        service_fee: Money,
        *,
        payment_id: int | None = None,
    ) -> SettleResult: ...

    async def release(
        self,
        payment_ref: str,
        wallet_id: int,
        amount: Money,
        reason: str,
        *,
        payment_id: int | None = None,
    ) -> ReleaseResult: ...

    async def top_up(
        self,
        wallet_id: int,
        amount: Money,
        reference_id: str,
        source: TopUpSource,
        *,
        agent_id: int | None = None,
        description: str | None = None,
    ) -> TopUpResult: ...

    async def credit_commission(
        self,
        payment_ref: str,
        agent_wallet_id: int,
        amount: Money,
        *,
        payment_id: int | None = None,
    ) -> CommissionResult: ...
