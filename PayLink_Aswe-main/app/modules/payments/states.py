"""Payment lifecycle states and guarded transitions (P2)."""
from enum import StrEnum


class PaymentState(StrEnum):
    INITIATED = "Initiated"
    FUNDS_HELD = "FundsHeld"
    SENT_TO_BILLER = "SentToBiller"
    COMPLETED = "Completed"
    FAILED = "Failed"
    UNKNOWN = "Unknown"
    REJECTED = "Rejected"
    REFUNDED = "Refunded"


FINAL_STATES = {PaymentState.COMPLETED, PaymentState.REJECTED, PaymentState.REFUNDED}
ALLOWED_TRANSITIONS = {
    PaymentState.INITIATED: {PaymentState.FUNDS_HELD, PaymentState.REJECTED},
    PaymentState.FUNDS_HELD: {PaymentState.SENT_TO_BILLER, PaymentState.FAILED},
    PaymentState.SENT_TO_BILLER: {
        PaymentState.COMPLETED, PaymentState.FAILED, PaymentState.UNKNOWN
    },
    PaymentState.UNKNOWN: {PaymentState.COMPLETED, PaymentState.FAILED},
    PaymentState.FAILED: {PaymentState.REFUNDED},
    PaymentState.COMPLETED: set(),
    PaymentState.REJECTED: set(),
    PaymentState.REFUNDED: set(),
}


class InvalidPaymentTransition(ValueError):
    pass


def ensure_transition(current: str | PaymentState, target: str | PaymentState) -> None:
    source = PaymentState(current)
    destination = PaymentState(target)
    if destination not in ALLOWED_TRANSITIONS[source]:
        raise InvalidPaymentTransition(
            f"Payment cannot transition from {source.value} to {destination.value}."
        )
