# Owner: P2 | payments states
"""Deterministic State Pattern implementation of the PayLink payment lifecycle.

Strictly enforces the 8 states and 9 transitions defined in Student Brief §2.5
and docs/design/state-payment.md:
  - Initiated -> FundsHeld | Rejected
  - FundsHeld -> SentToBiller
  - SentToBiller -> Completed | Failed | Unknown
  - Unknown -> Completed | Failed
  - Failed -> Refunded
  - Terminal states: Completed, Rejected, Refunded
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from enum import StrEnum

from app.core.errors import InvalidStateTransitionError


class PaymentStatus(StrEnum):
    """Exact 8 payment lifecycle states spelled per Student Brief §2.5."""

    INITIATED = "Initiated"
    FUNDS_HELD = "FundsHeld"
    SENT_TO_BILLER = "SentToBiller"
    COMPLETED = "Completed"
    FAILED = "Failed"
    UNKNOWN = "Unknown"
    REJECTED = "Rejected"
    REFUNDED = "Refunded"


ALLOWED_TRANSITIONS: dict[PaymentStatus, frozenset[PaymentStatus]] = {
    PaymentStatus.INITIATED: frozenset(
        {PaymentStatus.FUNDS_HELD, PaymentStatus.REJECTED}
    ),
    PaymentStatus.FUNDS_HELD: frozenset({PaymentStatus.SENT_TO_BILLER}),
    PaymentStatus.SENT_TO_BILLER: frozenset(
        {PaymentStatus.COMPLETED, PaymentStatus.FAILED, PaymentStatus.UNKNOWN}
    ),
    PaymentStatus.UNKNOWN: frozenset(
        {PaymentStatus.COMPLETED, PaymentStatus.FAILED}
    ),
    PaymentStatus.FAILED: frozenset({PaymentStatus.REFUNDED}),
    PaymentStatus.COMPLETED: frozenset(),
    PaymentStatus.REJECTED: frozenset(),
    PaymentStatus.REFUNDED: frozenset(),
}

TERMINAL_STATES: frozenset[PaymentStatus] = frozenset(
    {PaymentStatus.COMPLETED, PaymentStatus.REJECTED, PaymentStatus.REFUNDED}
)

ACTIVE_QUOTA_STATES: frozenset[PaymentStatus] = frozenset(
    {
        PaymentStatus.FUNDS_HELD,
        PaymentStatus.SENT_TO_BILLER,
        PaymentStatus.UNKNOWN,
        PaymentStatus.COMPLETED,
    }
)

IN_FLIGHT_STATES: frozenset[PaymentStatus] = frozenset(
    {
        PaymentStatus.INITIATED,
        PaymentStatus.FUNDS_HELD,
        PaymentStatus.SENT_TO_BILLER,
    }
)


class PaymentState(ABC):
    """Abstract base State in the Payment lifecycle State Pattern."""

    @property
    @abstractmethod
    def status(self) -> PaymentStatus:
        """Return the enum value represented by this state object."""

    @property
    def is_terminal(self) -> bool:
        """Return True if this state has no outgoing transitions."""
        return False

    @property
    def allowed_next_states(self) -> frozenset[PaymentStatus]:
        """Return all valid target states reachable directly from this state."""
        return ALLOWED_TRANSITIONS[self.status]

    def can_transition_to(self, target: PaymentStatus) -> bool:
        """Return True iff target is permitted directly from the current state."""
        return target in self.allowed_next_states

    def _reject_transition(self, target: PaymentStatus, event: str) -> PaymentState:
        if self.is_terminal:
            raise InvalidStateTransitionError(
                f"Payment is in terminal state '{self.status.value}' and cannot "
                f"transition to '{target.value}' (event={event})."
            )
        if (
            self.status is PaymentStatus.UNKNOWN
            and target is PaymentStatus.REFUNDED
        ):
            raise InvalidStateTransitionError(
                "Payment in 'Unknown' cannot be refunded directly; non-receipt must "
                "first be confirmed via 'Failed' before transitioning to 'Refunded'."
            )
        raise InvalidStateTransitionError(
            f"Transition '{self.status.value}' -> '{target.value}' is not allowed "
            f"(event={event})."
        )

    def hold_funds(self) -> PaymentState:
        """Transition Initiated -> FundsHeld."""
        raise self._reject_transition(PaymentStatus.FUNDS_HELD, "HOLD_FUNDS")

    def reject(self) -> PaymentState:
        """Transition Initiated -> Rejected."""
        raise self._reject_transition(PaymentStatus.REJECTED, "REJECT")

    def dispatch_to_biller(self) -> PaymentState:
        """Transition FundsHeld -> SentToBiller."""
        raise self._reject_transition(PaymentStatus.SENT_TO_BILLER, "DISPATCH_TO_BILLER")

    def confirm(self) -> PaymentState:
        """Transition SentToBiller | Unknown -> Completed."""
        raise self._reject_transition(PaymentStatus.COMPLETED, "BILLER_CONFIRMED")

    def fail(self) -> PaymentState:
        """Transition SentToBiller | Unknown -> Failed."""
        raise self._reject_transition(PaymentStatus.FAILED, "BILLER_FAILED")

    def mark_unknown(self) -> PaymentState:
        """Transition SentToBiller -> Unknown."""
        raise self._reject_transition(PaymentStatus.UNKNOWN, "BILLER_TIMEOUT")

    def refund(self) -> PaymentState:
        """Transition Failed -> Refunded."""
        raise self._reject_transition(PaymentStatus.REFUNDED, "RELEASE_HOLD")


class InitiatedState(PaymentState):
    """Initial state while pre-checks, fraud screening, and hold reservation run."""

    @property
    def status(self) -> PaymentStatus:
        return PaymentStatus.INITIATED

    def hold_funds(self) -> PaymentState:
        return FundsHeldState()

    def reject(self) -> PaymentState:
        return RejectedState()


class FundsHeldState(PaymentState):
    """Funds have been moved from available to held balance prior to biller call."""

    @property
    def status(self) -> PaymentStatus:
        return PaymentStatus.FUNDS_HELD

    def dispatch_to_biller(self) -> PaymentState:
        return SentToBillerState()


class SentToBillerState(PaymentState):
    """Payment request has been dispatched to the external biller adapter."""

    @property
    def status(self) -> PaymentStatus:
        return PaymentStatus.SENT_TO_BILLER

    def confirm(self) -> PaymentState:
        return CompletedState()

    def fail(self) -> PaymentState:
        return FailedState()

    def mark_unknown(self) -> PaymentState:
        return UnknownState()


class UnknownState(PaymentState):
    """Biller timed out (>10s); funds stay held awaiting retries or reconciliation."""

    @property
    def status(self) -> PaymentStatus:
        return PaymentStatus.UNKNOWN

    def confirm(self) -> PaymentState:
        return CompletedState()

    def fail(self) -> PaymentState:
        return FailedState()


class FailedState(PaymentState):
    """Biller refused payment or reconciliation proved non-receipt; ready to release."""

    @property
    def status(self) -> PaymentStatus:
        return PaymentStatus.FAILED

    def refund(self) -> PaymentState:
        return RefundedState()


class CompletedState(PaymentState):
    """Terminal state: biller confirmed receipt and held funds were settled."""

    @property
    def status(self) -> PaymentStatus:
        return PaymentStatus.COMPLETED

    @property
    def is_terminal(self) -> bool:
        return True


class RejectedState(PaymentState):
    """Terminal state: pre-checks or balance check failed; zero funds held."""

    @property
    def status(self) -> PaymentStatus:
        return PaymentStatus.REJECTED

    @property
    def is_terminal(self) -> bool:
        return True


class RefundedState(PaymentState):
    """Terminal state: held funds released back to customer available balance."""

    @property
    def status(self) -> PaymentStatus:
        return PaymentStatus.REFUNDED

    @property
    def is_terminal(self) -> bool:
        return True


_STATE_BY_STATUS: dict[PaymentStatus, type[PaymentState]] = {
    PaymentStatus.INITIATED: InitiatedState,
    PaymentStatus.FUNDS_HELD: FundsHeldState,
    PaymentStatus.SENT_TO_BILLER: SentToBillerState,
    PaymentStatus.COMPLETED: CompletedState,
    PaymentStatus.FAILED: FailedState,
    PaymentStatus.UNKNOWN: UnknownState,
    PaymentStatus.REJECTED: RejectedState,
    PaymentStatus.REFUNDED: RefundedState,
}


def state_for_status(status: PaymentStatus | str) -> PaymentState:
    """Instantiate the concrete PaymentState corresponding to a status name."""
    parsed = status if isinstance(status, PaymentStatus) else PaymentStatus(status)
    return _STATE_BY_STATUS[parsed]()
