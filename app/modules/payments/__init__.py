# Owner: P2 | payments package marker
"""PayLink Payment Core Domain & Orchestration module."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.modules.payments.contracts import (
    BillerUnavailableForPaymentError,
    BillInquiryBreakdown,
    BillInquiryCommand,
    CreatePaymentCommand,
    PaymentCommandPort,
    PaymentDetail,
    PaymentDuplicateInFlightError,
    PaymentError,
    PaymentInquiryError,
    PaymentNotFoundError,
    PaymentQueryPort,
    PaymentRejectedError,
    PaymentVelocityBlockedError,
    StateHistoryItem,
)
from app.modules.payments.domain import (
    PaymentAggregate,
    StateTransitionRecord,
    calculate_agent_commission,
    generate_payment_reference,
)
from app.modules.payments.retry import (
    DEFAULT_RETRY_DELAYS_SECONDS,
    RetrySchedule,
    UnknownPaymentRetryWorker,
    UnknownRetryOutcome,
)
from app.modules.payments.states import (
    ACTIVE_QUOTA_STATES,
    ALLOWED_TRANSITIONS,
    IN_FLIGHT_STATES,
    TERMINAL_STATES,
    PaymentState,
    PaymentStatus,
    state_for_status,
)

if TYPE_CHECKING:
    from app.modules.payments.service import PaymentService


def __getattr__(name: str) -> Any:
    """Lazily expose PaymentService so importing models/contracts doesn't load service."""
    if name == "PaymentService":
        from app.modules.payments.service import PaymentService

        return PaymentService
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ACTIVE_QUOTA_STATES",
    "ALLOWED_TRANSITIONS",
    "DEFAULT_RETRY_DELAYS_SECONDS",
    "IN_FLIGHT_STATES",
    "TERMINAL_STATES",
    "BillInquiryBreakdown",
    "BillInquiryCommand",
    "BillerUnavailableForPaymentError",
    "CreatePaymentCommand",
    "PaymentAggregate",
    "PaymentCommandPort",
    "PaymentDetail",
    "PaymentDuplicateInFlightError",
    "PaymentError",
    "PaymentInquiryError",
    "PaymentNotFoundError",
    "PaymentQueryPort",
    "PaymentRejectedError",
    "PaymentService",
    "PaymentState",
    "PaymentStatus",
    "PaymentVelocityBlockedError",
    "RetrySchedule",
    "StateHistoryItem",
    "StateTransitionRecord",
    "UnknownPaymentRetryWorker",
    "UnknownRetryOutcome",
    "calculate_agent_commission",
    "generate_payment_reference",
    "state_for_status",
]
