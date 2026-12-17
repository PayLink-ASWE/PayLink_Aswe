# Owner: P3 | fees admin schemas
"""Pydantic v2 DTOs for runtime fee-rule administration (FR-24 / US-26)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    model_validator,
)
from pydantic_core import PydanticCustomError

from app.modules.fees.contracts import (
    NonBlankStr,
    NonNegativeEgp,
    PositiveEgp,
)

_RATE_QUANTUM = Decimal("0.0001")


def _parse_rate_decimal(value: object) -> Decimal:
    if isinstance(value, (bool, float)):
        raise PydanticCustomError(
            "invalid_rate_type",
            "Percentage rate must use Decimal, int, or str; float and bool are not allowed",
        )
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"Invalid decimal percentage_rate: {value!r}") from exc
    if not dec.is_finite():
        raise ValueError("percentage_rate must be finite")
    exponent = dec.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -4:
        raise ValueError("percentage_rate must have at most 4 decimal places")
    return dec.quantize(_RATE_QUANTUM)


def _validate_rate_bounds(value: Decimal) -> Decimal:
    if not (Decimal("0.0000") <= value <= Decimal("1.0000")):
        raise ValueError("percentage_rate must be between 0.0000 and 1.0000")
    return value


PercentageRate = Annotated[
    Decimal, BeforeValidator(_parse_rate_decimal), AfterValidator(_validate_rate_bounds)
]

PersistedFeeType = Literal["FIXED", "PERCENTAGE", "TIERED"]
FeeRuleStatus = Literal["ACTIVE", "INACTIVE"]


class FeeRuleCreateRequest(BaseModel):
    """Admin payload for creating a runtime fee rule or promotion (FR-24)."""

    model_config = ConfigDict(extra="forbid")

    biller_code: NonBlankStr | None = None
    service_code: NonBlankStr | None = None
    fee_type: PersistedFeeType
    fixed_amount: NonNegativeEgp | None = None
    percentage_rate: PercentageRate | None = None
    min_fee: NonNegativeEgp | None = None
    tier_threshold: PositiveEgp | None = None
    tier_below_fee: NonNegativeEgp | None = None
    tier_above_fee: NonNegativeEgp | None = None
    is_promotional: bool = False
    promo_start_date: datetime | None = None
    promo_end_date: datetime | None = None
    status: FeeRuleStatus = "ACTIVE"
    reason: NonBlankStr

    @model_validator(mode="after")
    def _validate_scope_and_dates(self) -> FeeRuleCreateRequest:
        if self.service_code is not None and self.biller_code is None:
            raise ValueError("biller_code is required when service_code is specified")
        if (
            self.promo_start_date is not None
            and self.promo_end_date is not None
            and self.promo_start_date > self.promo_end_date
        ):
            raise ValueError("promo_start_date must not be after promo_end_date")
        return self


class FeeRuleUpdateRequest(BaseModel):
    """Admin payload for updating an existing fee rule or promotion (FR-24)."""

    model_config = ConfigDict(extra="forbid")

    fee_type: PersistedFeeType | None = None
    fixed_amount: NonNegativeEgp | None = None
    percentage_rate: PercentageRate | None = None
    min_fee: NonNegativeEgp | None = None
    tier_threshold: PositiveEgp | None = None
    tier_below_fee: NonNegativeEgp | None = None
    tier_above_fee: NonNegativeEgp | None = None
    is_promotional: bool | None = None
    promo_start_date: datetime | None = None
    promo_end_date: datetime | None = None
    status: FeeRuleStatus | None = None
    reason: NonBlankStr

    @model_validator(mode="after")
    def _validate_dates(self) -> FeeRuleUpdateRequest:
        if (
            self.promo_start_date is not None
            and self.promo_end_date is not None
            and self.promo_start_date > self.promo_end_date
        ):
            raise ValueError("promo_start_date must not be after promo_end_date")
        return self


class FeeRuleResponse(BaseModel):
    """API response describing a persisted fee rule."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    biller_id: int | None = None
    service_id: int | None = None
    biller_code: str | None = None
    service_code: str | None = None
    fee_type: PersistedFeeType
    fixed_amount: NonNegativeEgp | None = None
    percentage_rate: PercentageRate | None = None
    min_fee: NonNegativeEgp | None = None
    tier_threshold: PositiveEgp | None = None
    tier_below_fee: NonNegativeEgp | None = None
    tier_above_fee: NonNegativeEgp | None = None
    is_promotional: bool
    promo_start_date: datetime | None = None
    promo_end_date: datetime | None = None
    status: FeeRuleStatus
    created_at: datetime | None = None
