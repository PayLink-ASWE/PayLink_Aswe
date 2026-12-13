# Owner: P2 | payments domain
"""Payment domain aggregate, invariants, commission calculation, and transition log."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from app.core.errors import DomainValidationError
from app.core.money import DEFAULT_ROUNDING, Money
from app.modules.payments.states import PaymentState, PaymentStatus, state_for_status

DEFAULT_COMMISSION_RATE = Decimal("0.4000")
MAX_UNKNOWN_RETRIES = 3


def generate_payment_reference(*, now: datetime | None = None) -> str:
    """Generate a unique, human-readable payment reference (<= 64 chars)."""
    stamp = (now or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%d%H%M%S")
    token = uuid.uuid4().hex[:10].upper()
    return f"PAY-{stamp}-{token}"


def calculate_agent_commission(
    service_fee: Money,
    *,
    has_agent: bool,
    commission_rate: Decimal = DEFAULT_COMMISSION_RATE,
) -> Money:
    """Compute agent commission (40% of earned service fee, 0.00 EGP on promos/no agent)."""
    if not has_agent:
        return Money.zero()
    if service_fee.to_decimal() == Decimal("0.00"):
        return Money.zero()
    if commission_rate < Decimal(0) or commission_rate > Decimal(1):
        raise DomainValidationError(
            f"commission_rate must be between 0 and 1, got {commission_rate}."
        )
    return service_fee.multiply(commission_rate, rounding=DEFAULT_ROUNDING)


@dataclass(frozen=True, slots=True)
class StateTransitionRecord:
    """Immutable audit record capturing a single payment lifecycle transition."""

    from_state: PaymentStatus | None
    to_state: PaymentStatus
    transition_event: str
    reason: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(slots=True)
class PaymentAggregate:
    """Domain entity encapsulating payment amounts, State Pattern, and history."""

    payment_reference: str
    idempotency_key: str
    wallet_id: int
    biller_id: int
    service_id: int
    biller_code: str
    service_code: str
    customer_account_number: str
    bill_amount: Money
    service_fee: Money
    agent_commission: Money
    total_amount: Money
    agent_id: int | None = None
    biller_reference: str | None = None
    currency: str = "EGP"
    id: int | None = None
    retry_count: int = 0
    _state: PaymentState = field(default_factory=lambda: state_for_status(PaymentStatus.INITIATED))
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    pending_transitions: list[StateTransitionRecord] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.payment_reference.strip():
            raise DomainValidationError("payment_reference must not be empty.")
        if not self.idempotency_key.strip():
            raise DomainValidationError("idempotency_key must not be empty.")
        if not self.customer_account_number.strip():
            raise DomainValidationError("customer_account_number must not be empty.")
        if self.currency != "EGP":
            raise DomainValidationError(f"Unsupported payment currency: {self.currency!r}.")
        if self.bill_amount.to_decimal() <= Decimal("0.00"):
            raise DomainValidationError("bill_amount must be strictly positive.")
        if self.total_amount != (self.bill_amount + self.service_fee):
            raise DomainValidationError(
                "total_amount must equal bill_amount + service_fee."
            )
        if not (0 <= self.retry_count <= MAX_UNKNOWN_RETRIES):
            raise DomainValidationError(
                f"retry_count must be between 0 and {MAX_UNKNOWN_RETRIES}."
            )

    @classmethod
    def create_new(
        cls,
        *,
        payment_reference: str,
        idempotency_key: str,
        wallet_id: int,
        biller_id: int,
        service_id: int,
        biller_code: str,
        service_code: str,
        customer_account_number: str,
        bill_amount: Money,
        service_fee: Money,
        agent_id: int | None = None,
        commission_rate: Decimal = DEFAULT_COMMISSION_RATE,
        now: datetime | None = None,
    ) -> PaymentAggregate:
        """Instantiate a new Payment in Initiated state with initial history entry."""
        timestamp = (now or datetime.now(UTC)).astimezone(UTC)
        commission = calculate_agent_commission(
            service_fee,
            has_agent=agent_id is not None,
            commission_rate=commission_rate,
        )
        total = bill_amount + service_fee
        agg = cls(
            payment_reference=payment_reference.strip(),
            idempotency_key=idempotency_key.strip(),
            wallet_id=wallet_id,
            biller_id=biller_id,
            service_id=service_id,
            biller_code=biller_code.strip().upper(),
            service_code=service_code.strip().upper(),
            customer_account_number=customer_account_number.strip(),
            bill_amount=bill_amount,
            service_fee=service_fee,
            agent_commission=commission,
            total_amount=total,
            agent_id=agent_id,
            created_at=timestamp,
            updated_at=timestamp,
        )
        agg.pending_transitions.append(
            StateTransitionRecord(
                from_state=None,
                to_state=PaymentStatus.INITIATED,
                transition_event="PAYMENT_INITIATED",
                reason="Payment request created",
                created_at=timestamp,
            )
        )
        return agg

    @property
    def current_state(self) -> PaymentStatus:
        """Current lifecycle status enum."""
        return self._state.status

    @property
    def state(self) -> PaymentState:
        """Current concrete State Pattern instance."""
        return self._state

    @property
    def is_terminal(self) -> bool:
        """Return True if the payment has reached a terminal state."""
        return self._state.is_terminal

    def can_transition_to(self, next_state: PaymentStatus) -> bool:
        """Return True iff transitioning directly to next_state is valid."""
        return self._state.can_transition_to(next_state)

    def _record_transition(
        self,
        new_state: PaymentState,
        *,
        event: str,
        reason: str | None = None,
        now: datetime | None = None,
    ) -> StateTransitionRecord:
        timestamp = (now or datetime.now(UTC)).astimezone(UTC)
        previous = self._state.status
        self._state = new_state
        self.updated_at = timestamp
        record = StateTransitionRecord(
            from_state=previous,
            to_state=new_state.status,
            transition_event=event,
            reason=reason,
            created_at=timestamp,
        )
        self.pending_transitions.append(record)
        return record

    def hold_funds(self, *, now: datetime | None = None) -> StateTransitionRecord:
        """Transition Initiated -> FundsHeld."""
        next_state = self._state.hold_funds()
        return self._record_transition(
            next_state,
            event="HOLD_FUNDS",
            reason="Fraud checks passed and wallet funds reserved",
            now=now,
        )

    def reject(self, reason: str, *, now: datetime | None = None) -> StateTransitionRecord:
        """Transition Initiated -> Rejected."""
        next_state = self._state.reject()
        return self._record_transition(
            next_state,
            event="PAYMENT_REJECTED",
            reason=reason.strip() or "Payment rejected",
            now=now,
        )

    def dispatch_to_biller(
        self, *, now: datetime | None = None
    ) -> StateTransitionRecord:
        """Transition FundsHeld -> SentToBiller."""
        next_state = self._state.dispatch_to_biller()
        return self._record_transition(
            next_state,
            event="DISPATCH_TO_BILLER",
            reason="Dispatched payment request to biller adapter",
            now=now,
        )

    def confirm(
        self,
        *,
        biller_reference: str | None = None,
        reason: str = "Biller confirmed payment",
        now: datetime | None = None,
    ) -> StateTransitionRecord:
        """Transition SentToBiller | Unknown -> Completed."""
        next_state = self._state.confirm()
        if biller_reference and biller_reference.strip():
            self.biller_reference = biller_reference.strip()
        return self._record_transition(
            next_state,
            event="BILLER_CONFIRMED",
            reason=reason,
            now=now,
        )

    def fail(
        self,
        reason: str,
        *,
        biller_reference: str | None = None,
        now: datetime | None = None,
    ) -> StateTransitionRecord:
        """Transition SentToBiller | Unknown -> Failed."""
        next_state = self._state.fail()
        if biller_reference and biller_reference.strip():
            self.biller_reference = biller_reference.strip()
        return self._record_transition(
            next_state,
            event="BILLER_FAILED",
            reason=reason.strip() or "Biller refused payment",
            now=now,
        )

    def mark_unknown(
        self,
        reason: str = "Biller call timed out (>10s)",
        *,
        biller_reference: str | None = None,
        now: datetime | None = None,
    ) -> StateTransitionRecord:
        """Transition SentToBiller -> Unknown."""
        next_state = self._state.mark_unknown()
        if biller_reference and biller_reference.strip():
            self.biller_reference = biller_reference.strip()
        return self._record_transition(
            next_state,
            event="BILLER_TIMEOUT",
            reason=reason.strip() or "Biller call timed out",
            now=now,
        )

    def refund(
        self,
        reason: str = "Hold released to wallet after payment failure",
        *,
        now: datetime | None = None,
    ) -> StateTransitionRecord:
        """Transition Failed -> Refunded."""
        next_state = self._state.refund()
        return self._record_transition(
            next_state,
            event="HOLD_RELEASED",
            reason=reason.strip() or "Hold released to wallet",
            now=now,
        )

    def increment_retry(self, *, now: datetime | None = None) -> int:
        """Increment retry_count (up to MAX_UNKNOWN_RETRIES) while in Unknown."""
        if self.current_state is not PaymentStatus.UNKNOWN:
            raise DomainValidationError(
                "Only payments in 'Unknown' state can record re-query attempts."
            )
        if self.retry_count >= MAX_UNKNOWN_RETRIES:
            raise DomainValidationError(
                f"Maximum retry count ({MAX_UNKNOWN_RETRIES}) already reached."
            )
        self.retry_count += 1
        self.updated_at = (now or datetime.now(UTC)).astimezone(UTC)
        return self.retry_count
