# Owner: P3 | biller_integration port
"""Provider-independent contracts and DTOs for external biller integrations."""

from __future__ import annotations

from collections.abc import Mapping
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


class BillerOutcome(StrEnum):
    """Normalized outcome returned by a biller adapter or callback."""

    ACCEPTED = "accepted"
    COMPLETED = "completed"
    FAILED = "failed"
    UNKNOWN = "unknown"


class BillerIntegrationError(Exception):
    """Base error raised across the biller integration boundary."""


class BillerCallbackUnsupportedError(BillerIntegrationError):
    """Raised when callback parsing is invoked for a synchronous-only biller."""


class CallbackVerificationError(BillerIntegrationError):
    """Raised when an incoming provider callback fails signature/auth verification."""


class CallbackValidationError(BillerIntegrationError):
    """Raised when an incoming provider callback payload is invalid."""


class BillerInquiryRequest(BaseModel):
    """Provider-independent input DTO for requesting a bill inquiry."""

    model_config = ConfigDict(extra="forbid")

    biller_code: NonBlankStr
    service_code: NonBlankStr
    customer_account_number: NonBlankStr
    extra_fields: dict[str, str] = Field(default_factory=dict)


class BillerInquiryResult(BaseModel):
    """Normalized bill inquiry response returned by a biller adapter."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    biller_code: NonBlankStr
    service_code: NonBlankStr
    customer_account_number: NonBlankStr
    bill_amount: NonNegativeEgp
    currency: Literal["EGP"] = "EGP"
    biller_reference: str | None = None
    customer_name: str | None = None
    is_payable: bool = True
    reason: str | None = None


class BillerPaymentRequest(BaseModel):
    """Provider-independent input DTO for dispatching a payment to a biller."""

    model_config = ConfigDict(extra="forbid")

    payment_reference: NonBlankStr
    biller_code: NonBlankStr
    service_code: NonBlankStr
    customer_account_number: NonBlankStr
    bill_amount: PositiveEgp
    currency: Literal["EGP"] = "EGP"
    idempotency_key: NonBlankStr
    callback_url: str | None = None


class BillerPaymentResult(BaseModel):
    """Normalized provider outcome returned for pay, query_status, or callbacks."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    outcome: BillerOutcome
    biller_code: NonBlankStr
    payment_reference: NonBlankStr
    provider_reference: str | None = None
    error_code: str | None = None
    reason: str | None = None
    amount: PositiveEgp | None = None
    currency: Literal["EGP"] = "EGP"
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @model_validator(mode="after")
    def _validate_failure_reason(self) -> BillerPaymentResult:
        if self.outcome == BillerOutcome.FAILED:
            has_reason = bool(self.reason and self.reason.strip())
            has_code = bool(self.error_code and self.error_code.strip())
            if not (has_reason or has_code):
                raise ValueError(
                    "Failed biller results must provide either reason or error_code"
                )
        return self


class NormalizedCallbackEvent(BaseModel):
    """Verified, normalized asynchronous biller callback ready for deduplication."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: NonBlankStr
    biller_code: NonBlankStr
    payment_reference: NonBlankStr
    result: BillerPaymentResult

    @model_validator(mode="after")
    def _validate_consistency(self) -> NormalizedCallbackEvent:
        if self.biller_code != self.result.biller_code:
            raise ValueError("Callback biller_code must match result.biller_code")
        if self.payment_reference != self.result.payment_reference:
            raise ValueError(
                "Callback payment_reference must match result.payment_reference"
            )
        return self


class ProviderResultAck(BaseModel):
    """Acknowledgement returned by P2 after processing a normalized provider result."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    payment_reference: NonBlankStr
    accepted: bool = True
    duplicate: bool = False
    payment_state: str | None = None


@runtime_checkable
class BillerPort(Protocol):
    """Provider-independent outbound port implemented by each biller adapter."""

    @property
    def biller_code(self) -> str:
        """Unique uppercase biller identifier handled by this adapter."""
        ...

    async def inquire(self, request: BillerInquiryRequest) -> BillerInquiryResult:
        """Query the external biller for customer bill details and amount due."""
        ...

    async def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
        """Send a payment request to the external biller and return a normalized result."""
        ...

    async def query_status(
        self,
        payment_reference: str,
        provider_reference: str | None = None,
    ) -> BillerPaymentResult:
        """Re-query an external biller for the status of an Unknown payment."""
        ...

    def parse_callback(
        self,
        raw_body: bytes,
        headers: Mapping[str, str],
    ) -> NormalizedCallbackEvent:
        """Verify signature, validate payload, and normalize an async provider callback."""
        ...


@runtime_checkable
class CallbackDeduplicationPort(Protocol):
    """Boundary used by P3 callback handling to ignore duplicate callback events."""

    async def is_processed(self, biller_code: str, event_id: str) -> bool:
        """Return True if the callback event has already been processed."""
        ...

    async def mark_processed(self, biller_code: str, event_id: str) -> None:
        """Record a verified callback event as processed."""
        ...


class CallbackClaimResult(BaseModel):
    """Result of an atomic callback deduplication claim attempt."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    claimed: bool
    payment_state: str | None = None


@runtime_checkable
class TransactionalCallbackDeduplicationPort(CallbackDeduplicationPort, Protocol):
    """Concurrency-safe claim/complete deduplication boundary for callbacks."""

    async def try_claim(
        self,
        *,
        biller_code: str,
        event_id: str,
        payment_reference: str,
        outcome: str,
        provider_reference: str | None = None,
    ) -> CallbackClaimResult:
        """Atomically claim (biller_code, event_id) or return existing state if duplicate."""
        ...

    async def complete_claim(
        self,
        *,
        biller_code: str,
        event_id: str,
        payment_state: str | None,
    ) -> None:
        """Mark a claimed callback event as PROCESSED with its final payment_state."""
        ...


@runtime_checkable
class PaymentResultPort(Protocol):
    """Handoff contract implemented by P2 (PaymentService) for provider results."""

    async def apply_provider_result(
        self,
        result: BillerPaymentResult,
    ) -> ProviderResultAck:
        """Apply a verified, normalized provider result to the Payment lifecycle."""
        ...
