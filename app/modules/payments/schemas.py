# Owner: P2 | payments schemas
"""Pydantic v2 HTTP request and response DTOs for Payment endpoints."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
)
from pydantic_core import PydanticCustomError

from app.modules.payments.contracts import BillInquiryBreakdown, PaymentDetail

_EGP_QUANTUM = Decimal("0.01")


def _require_non_blank(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Value must not be empty or whitespace.")
    return cleaned


def _parse_egp_decimal(value: object) -> Decimal:
    if isinstance(value, (bool, float)):
        raise PydanticCustomError(
            "invalid_monetary_type",
            "Monetary values must use Decimal, int, or str; float and bool are not allowed.",
        )
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"Invalid decimal monetary value: {value!r}") from exc
    if not dec.is_finite():
        raise ValueError("Monetary values must be finite.")
    exponent = dec.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise ValueError("EGP monetary values must have at most 2 decimal places.")
    return dec.quantize(_EGP_QUANTUM)


def _require_positive(value: Decimal) -> Decimal:
    if value <= Decimal("0.00"):
        raise ValueError("Monetary value must be strictly positive.")
    return value


NonBlankStr = Annotated[str, AfterValidator(_require_non_blank)]
PositiveEgp = Annotated[
    Decimal, BeforeValidator(_parse_egp_decimal), AfterValidator(_require_positive)
]


class BillInquiryApiRequest(BaseModel):
    """Inbound payload for bill inquiry (FR-8 / US-10)."""

    model_config = ConfigDict(extra="forbid")

    biller_code: NonBlankStr
    service_code: NonBlankStr
    customer_account_number: NonBlankStr
    extra_fields: dict[str, str] = Field(default_factory=dict)


class BillInquiryApiResponse(BaseModel):
    """Exact decimal EGP bill inquiry breakdown response (FR-8 / US-10)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    biller_code: str
    service_code: str
    customer_account_number: str
    bill_amount: str
    service_fee: str
    total_amount: str
    currency: Literal["EGP"] = "EGP"
    applied_strategy: str
    applied_rule_id: str | None = None
    is_promotional: bool = False
    biller_reference: str | None = None
    customer_name: str | None = None
    is_payable: bool = True
    reason: str | None = None

    @classmethod
    def from_breakdown(cls, breakdown: BillInquiryBreakdown) -> BillInquiryApiResponse:
        return cls(
            biller_code=breakdown.biller_code,
            service_code=breakdown.service_code,
            customer_account_number=breakdown.customer_account_number,
            bill_amount=breakdown.bill_amount.to_str(),
            service_fee=breakdown.service_fee.to_str(),
            total_amount=breakdown.total_amount.to_str(),
            currency="EGP",
            applied_strategy=breakdown.applied_strategy,
            applied_rule_id=breakdown.applied_rule_id,
            is_promotional=breakdown.is_promotional,
            biller_reference=breakdown.biller_reference,
            customer_name=breakdown.customer_name,
            is_payable=breakdown.is_payable,
            reason=breakdown.reason,
        )


class CreatePaymentApiRequest(BaseModel):
    """Inbound payload to initiate a bill payment from wallet (FR-9 .. FR-12)."""

    model_config = ConfigDict(extra="forbid")

    biller_code: NonBlankStr
    service_code: NonBlankStr
    customer_account_number: NonBlankStr
    bill_amount: PositiveEgp
    customer_user_id: int | None = Field(default=None, gt=0)
    extra_fields: dict[str, str] = Field(default_factory=dict)
    callback_url: str | None = None


class StateHistoryApiResponse(BaseModel):
    """Serialized state-transition audit entry for a payment."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    from_state: str | None
    to_state: str
    transition_event: str
    reason: str | None
    created_at: datetime


def _build_state_history_items(detail: PaymentDetail) -> list[StateHistoryApiResponse]:
    return [
        StateHistoryApiResponse(
            from_state=item.from_state,
            to_state=item.to_state,
            transition_event=item.transition_event,
            reason=item.reason,
            created_at=item.created_at,
        )
        for item in detail.state_history
    ]


class PaymentApiResponse(BaseModel):
    """Serialized payment status and breakdown in exact EGP strings."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    payment_reference: str
    idempotency_key: str
    wallet_id: int
    customer_user_id: int | None
    biller_code: str
    service_code: str
    agent_id: int | None
    biller_reference: str | None
    customer_account_number: str
    bill_amount: str
    service_fee: str
    agent_commission: str
    total_amount: str
    currency: str
    current_state: str
    retry_count: int
    created_at: datetime
    updated_at: datetime
    is_duplicate: bool = False
    in_progress: bool = False
    state_history: list[StateHistoryApiResponse] = Field(default_factory=list)

    @classmethod
    def from_detail(cls, detail: PaymentDetail) -> PaymentApiResponse:
        return cls(
            payment_reference=detail.payment_reference,
            idempotency_key=detail.idempotency_key,
            wallet_id=detail.wallet_id,
            customer_user_id=detail.customer_user_id,
            biller_code=detail.biller_code,
            service_code=detail.service_code,
            agent_id=detail.agent_id,
            biller_reference=detail.biller_reference,
            customer_account_number=detail.customer_account_number,
            bill_amount=detail.bill_amount.to_str(),
            service_fee=detail.service_fee.to_str(),
            agent_commission=detail.agent_commission.to_str(),
            total_amount=detail.total_amount.to_str(),
            currency=detail.currency,
            current_state=detail.current_state.value,
            retry_count=detail.retry_count,
            created_at=detail.created_at,
            updated_at=detail.updated_at,
            is_duplicate=detail.is_duplicate,
            in_progress=detail.in_progress,
            state_history=_build_state_history_items(detail),
        )


class PaymentHistoryApiResponse(BaseModel):
    """State-transition history response for a single payment."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    payment_reference: str
    current_state: str
    state_history: list[StateHistoryApiResponse] = Field(default_factory=list)

    @classmethod
    def from_detail(
        cls, detail: PaymentDetail
    ) -> PaymentHistoryApiResponse:
        return cls(
            payment_reference=detail.payment_reference,
            current_state=detail.current_state.value,
            state_history=_build_state_history_items(detail),
        )


class PaymentListApiResponse(BaseModel):
    """Paginated list of payments for a wallet."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    wallet_id: int
    payments: list[PaymentApiResponse]
