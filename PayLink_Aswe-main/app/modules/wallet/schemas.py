# Owner: P1 | wallet schemas
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.money import FloatNotAllowedError, InvalidMoneyError, parse_egp
from app.modules.wallet.contracts import TopUpSource, WalletStatus


class WalletBalanceResponse(BaseModel):
    """Response schema for GET /wallet (FR-3)."""

    model_config = ConfigDict(from_attributes=True)

    wallet_id: int
    available_balance: str
    held_balance: str
    currency: str
    status: WalletStatus


class LedgerEntryResponse(BaseModel):
    """Response schema for a single ledger entry in GET /wallet/ledger (FR-3, FR-5)."""

    entry_id: int
    wallet_id: int
    entry_type: str
    balance_type: str
    operation_type: str
    amount: str
    currency: str
    reference_id: str
    payment_id: int | None
    description: str | None
    created_at: datetime


class LedgerHistoryResponse(BaseModel):
    """Paginated ledger history response for GET /wallet/ledger."""

    wallet_id: int
    entries: list[LedgerEntryResponse]


class TopUpRequest(BaseModel):
    """Request schema for POST /wallet/topups (FR-4)."""

    amount: Decimal
    reference_id: str = Field(min_length=1, max_length=100)
    source: TopUpSource
    agent_id: int | None = None
    description: str | None = Field(default=None, max_length=255)

    @field_validator("amount", mode="before")
    @classmethod
    def reject_float_amount(cls, value: object) -> Decimal:
        try:
            return parse_egp(value)  # type: ignore[arg-type]
        except (FloatNotAllowedError, InvalidMoneyError, TypeError) as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("amount")
    @classmethod
    def require_positive_amount(cls, value: Decimal) -> Decimal:
        if value <= Decimal("0.00"):
            raise ValueError("Top-up amount must be greater than 0.00 EGP.")
        return value


class TopUpResponse(BaseModel):
    """Response schema for POST /wallet/topups."""

    wallet_id: int
    amount: str
    reference_id: str
    source: TopUpSource
    available_balance: str
