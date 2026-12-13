# Owner: P3 | fees contracts
"""Public contracts and DTOs for fee quotation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Annotated, Literal, Protocol, runtime_checkable

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)
from pydantic_core import PydanticCustomError

_EGP_QUANTUM = Decimal("0.01")


def _require_non_blank(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Value must not be empty or whitespace")
    return cleaned


def _parse_egp_decimal(value: object) -> Decimal:
    if isinstance(value, (bool, float)):
        raise PydanticCustomError(
            "invalid_monetary_type",
            "Monetary values must use Decimal, int, or str; float and bool are not allowed",
        )
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"Invalid decimal monetary value: {value!r}") from exc
    if not dec.is_finite():
        raise ValueError("Monetary values must be finite")
    exponent = dec.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise ValueError("EGP monetary values must have at most 2 decimal places")
    return dec.quantize(_EGP_QUANTUM)


def _require_non_negative(value: Decimal) -> Decimal:
    if value < Decimal("0.00"):
        raise ValueError("Monetary value must be zero or positive")
    return value


def _require_positive(value: Decimal) -> Decimal:
    if value <= Decimal("0.00"):
        raise ValueError("Monetary value must be strictly positive")
    return value


NonBlankStr = Annotated[str, AfterValidator(_require_non_blank)]
NonNegativeEgp = Annotated[
    Decimal, BeforeValidator(_parse_egp_decimal), AfterValidator(_require_non_negative)
]
PositiveEgp = Annotated[
    Decimal, BeforeValidator(_parse_egp_decimal), AfterValidator(_require_positive)
]


class FeeStrategyType(StrEnum):
    """Supported fee calculation strategy identifiers."""

    FIXED = "FIXED"
    PERCENTAGE = "PERCENTAGE"
    TIERED = "TIERED"
    PROMOTION = "PROMOTION"


class FeeRuleNotFoundError(LookupError):
    """Raised when no active fee rule applies to the requested biller or category."""


class FeeConfigurationError(ValueError):
    """Raised when a fee rule configuration is incomplete or invalid."""


@dataclass(frozen=True, slots=True)
class FeeRuleSpec:
    """Domain DTO representing an active fee rule snapshot decoupled from ORM."""

    rule_id: str
    strategy_type: FeeStrategyType
    biller_id: int | None = None
    service_id: int | None = None
    fixed_amount: Decimal | None = None
    percentage_rate: Decimal | None = None
    min_fee: Decimal | None = None
    tier_threshold: Decimal | None = None
    tier_below_fee: Decimal | None = None
    tier_above_fee: Decimal | None = None
    is_promotional: bool = False
    promo_start_date: datetime | None = None
    promo_end_date: datetime | None = None
    status: str = "ACTIVE"


class FeeQuoteRequest(BaseModel):
    """Input DTO for requesting a service fee quotation."""

    model_config = ConfigDict(extra="forbid")

    biller_code: NonBlankStr
    category: NonBlankStr
    service_code: NonBlankStr | None = None
    bill_amount: PositiveEgp
    currency: Literal["EGP"] = "EGP"
    quoted_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class FeeQuoteResult(BaseModel):
    """Output DTO returned by FeePort containing fee, total, and applied strategy."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    bill_amount: PositiveEgp
    fee_amount: NonNegativeEgp
    total_amount: PositiveEgp
    currency: Literal["EGP"] = "EGP"
    applied_strategy: FeeStrategyType
    applied_rule_id: str | None = None
    is_promotional: bool = False

    @model_validator(mode="after")
    def _validate_total_amount(self) -> FeeQuoteResult:
        expected_total = (self.bill_amount + self.fee_amount).quantize(_EGP_QUANTUM)
        if self.total_amount != expected_total:
            raise ValueError(
                f"total_amount ({self.total_amount}) must equal "
                f"bill_amount + fee_amount ({expected_total})"
            )
        return self


@runtime_checkable
class FeePort(Protocol):
    """Public outbound/inbound contract for quoting service fees."""

    async def quote(self, request: FeeQuoteRequest) -> FeeQuoteResult:
        """Calculate the service fee and total amount for the given bill."""
        ...
