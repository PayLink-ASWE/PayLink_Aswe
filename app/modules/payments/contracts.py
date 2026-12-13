# Owner: P2 | payments contracts
"""Public ports, commands, read models, and exceptions exposed by Payments."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol, runtime_checkable

from app.core.errors import (
    ConflictError,
    DomainValidationError,
    PayLinkError,
    RateLimitExceededError,
    ResourceNotFoundError,
    UpstreamUnavailableError,
)
from app.core.money import Money
from app.modules.biller_integration.port import (
    BillerPaymentResult,
    PaymentResultPort,
    ProviderResultAck,
)
from app.modules.payments.states import PaymentStatus


class PaymentError(PayLinkError):
    """Base error for payment orchestration operations."""


class PaymentNotFoundError(ResourceNotFoundError):
    """Raised when a payment cannot be found by reference or ID."""

    default_code = "payment_not_found"


class PaymentRejectedError(PayLinkError):
    """Raised when a payment is created and transitions to Rejected."""

    default_code = "payment_rejected"
    default_status_code = 422

    def __init__(
        self,
        message: str,
        *,
        payment_reference: str,
        code: str | None = None,
        status_code: int = 422,
        failed_rule: str | None = None,
    ) -> None:
        details: dict[str, object] = {
            "payment_reference": payment_reference,
            "payment_state": PaymentStatus.REJECTED.value,
        }
        if failed_rule is not None:
            details["failed_rule"] = failed_rule
        super().__init__(
            message,
            code=code or self.default_code,
            status_code=status_code,
            details=details,
        )
        self.payment_reference = payment_reference
        self.failed_rule = failed_rule


class PaymentVelocityBlockedError(RateLimitExceededError):
    """Raised when velocity fraud rule triggers a 10-minute account block."""

    def __init__(
        self,
        message: str,
        *,
        payment_reference: str,
        blocked_until: datetime | None = None,
    ) -> None:
        details: dict[str, object] = {
            "payment_reference": payment_reference,
            "payment_state": PaymentStatus.REJECTED.value,
        }
        if blocked_until is not None:
            details["blocked_until"] = blocked_until.isoformat()
        super().__init__(message, details=details)
        self.payment_reference = payment_reference
        self.blocked_until = blocked_until


class PaymentInquiryError(DomainValidationError):
    """Raised when a bill inquiry fails input or biller validation."""

    default_code = "bill_inquiry_failed"


class BillerUnavailableForPaymentError(UpstreamUnavailableError):
    """Raised when a biller/service is disabled or unreachable during inquiry."""

    default_code = "biller_unavailable"


class PaymentDuplicateInFlightError(ConflictError):
    """Raised optionally if caller requests strict conflict on in-flight duplicates."""

    default_code = "payment_in_flight"


@dataclass(frozen=True, slots=True)
class BillInquiryCommand:
    """Command for FR-8 / US-10 bill inquiry."""

    biller_code: str
    service_code: str
    customer_account_number: str
    extra_fields: dict[str, str] = field(default_factory=dict)
    quoted_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class BillInquiryBreakdown:
    """Result of FR-8 / US-10 bill inquiry with exact EGP amount, fee, and total."""

    biller_code: str
    service_code: str
    customer_account_number: str
    bill_amount: Money
    service_fee: Money
    total_amount: Money
    currency: str
    applied_strategy: str
    applied_rule_id: str | None = None
    is_promotional: bool = False
    biller_reference: str | None = None
    customer_name: str | None = None
    is_payable: bool = True
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class CreatePaymentCommand:
    """Command to initiate and process a wallet bill payment (FR-9 .. FR-12)."""

    actor_user_id: int
    actor_role: str
    customer_user_id: int
    idempotency_key: str
    biller_code: str
    service_code: str
    customer_account_number: str
    bill_amount: Money
    extra_fields: dict[str, str] = field(default_factory=dict)
    agent_id: int | None = None
    callback_url: str | None = None
    now: datetime | None = None


@dataclass(frozen=True, slots=True)
class StateHistoryItem:
    """Read-only projection of a payment_state_history row (FR-20)."""

    from_state: str | None
    to_state: str
    transition_event: str
    reason: str | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class PaymentDetail:
    """Full payment read projection including state transition history."""

    id: int | None
    payment_reference: str
    idempotency_key: str
    wallet_id: int
    customer_user_id: int | None
    biller_code: str
    service_code: str
    agent_id: int | None
    biller_reference: str | None
    customer_account_number: str
    bill_amount: Money
    service_fee: Money
    agent_commission: Money
    total_amount: Money
    currency: str
    current_state: PaymentStatus
    retry_count: int
    created_at: datetime
    updated_at: datetime
    state_history: tuple[StateHistoryItem, ...] = ()
    is_duplicate: bool = False
    in_progress: bool = False


@runtime_checkable
class PaymentCommandPort(Protocol):
    """Inbound use-case port for bill inquiry and payment execution."""

    async def inquire_bill(self, command: BillInquiryCommand) -> BillInquiryBreakdown: ...

    async def pay_bill(self, command: CreatePaymentCommand) -> PaymentDetail: ...


@runtime_checkable
class PaymentQueryPort(Protocol):
    """Read-only port exposed by P2 for payment lookups and Support FR-20 search."""

    async def get_payment_by_reference(
        self, payment_reference: str
    ) -> PaymentDetail | None: ...

    async def list_payments_for_wallet(
        self,
        wallet_id: int,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[PaymentDetail]: ...


__all__ = [
    "BillInquiryBreakdown",
    "BillInquiryCommand",
    "BillerPaymentResult",
    "BillerUnavailableForPaymentError",
    "CreatePaymentCommand",
    "PaymentCommandPort",
    "PaymentDetail",
    "PaymentDuplicateInFlightError",
    "PaymentError",
    "PaymentInquiryError",
    "PaymentNotFoundError",
    "PaymentQueryPort",
    "PaymentRejectedError",
    "PaymentResultPort",
    "PaymentVelocityBlockedError",
    "ProviderResultAck",
    "StateHistoryItem",
]
