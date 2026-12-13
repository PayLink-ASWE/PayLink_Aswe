import pytest

from app.modules.payments.states import (
    InvalidPaymentTransition, PaymentState, ensure_transition,
)


def test_happy_path_state_transitions():
    ensure_transition(PaymentState.INITIATED, PaymentState.FUNDS_HELD)
    ensure_transition(PaymentState.FUNDS_HELD, PaymentState.SENT_TO_BILLER)
    ensure_transition(PaymentState.SENT_TO_BILLER, PaymentState.COMPLETED)


def test_unknown_keeps_only_confirmed_outcomes():
    ensure_transition(PaymentState.UNKNOWN, PaymentState.COMPLETED)
    ensure_transition(PaymentState.UNKNOWN, PaymentState.FAILED)
    with pytest.raises(InvalidPaymentTransition):
        ensure_transition(PaymentState.UNKNOWN, PaymentState.REFUNDED)


def test_terminal_states_cannot_transition():
    with pytest.raises(InvalidPaymentTransition):
        ensure_transition(PaymentState.COMPLETED, PaymentState.FAILED)
    with pytest.raises(InvalidPaymentTransition):
        ensure_transition(PaymentState.REJECTED, PaymentState.FUNDS_HELD)
