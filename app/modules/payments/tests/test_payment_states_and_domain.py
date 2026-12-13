# Owner: P2 | payment state machine, domain, security, and error tests
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.core.errors import (
    AuthenticationError,
    DomainValidationError,
    InvalidStateTransitionError,
    PayLinkError,
)
from app.core.money import Money
from app.core.security import (
    create_access_token,
    decode_access_token,
    extract_bearer_token,
    verify_password,
)
from app.modules.accounts.domain import hash_password
from app.modules.payments.domain import (
    PaymentAggregate,
    calculate_agent_commission,
    generate_payment_reference,
)
from app.modules.payments.states import (
    ALLOWED_TRANSITIONS,
    TERMINAL_STATES,
    PaymentStatus,
    state_for_status,
)


def _trigger_transition(state, target: PaymentStatus):
    if target is PaymentStatus.FUNDS_HELD:
        return state.hold_funds()
    if target is PaymentStatus.REJECTED:
        return state.reject()
    if target is PaymentStatus.SENT_TO_BILLER:
        return state.dispatch_to_biller()
    if target is PaymentStatus.COMPLETED:
        return state.confirm()
    if target is PaymentStatus.FAILED:
        return state.fail()
    if target is PaymentStatus.UNKNOWN:
        return state.mark_unknown()
    if target is PaymentStatus.REFUNDED:
        return state.refund()
    raise AssertionError(f"Unexpected target {target}")


def test_state_machine_enforces_exact_9_allowed_transitions_across_all_64_pairs() -> None:
    allowed_count = sum(len(targets) for targets in ALLOWED_TRANSITIONS.values())
    assert allowed_count == 9

    for source in PaymentStatus:
        state = state_for_status(source)
        assert state.is_terminal is (source in TERMINAL_STATES)
        for target in PaymentStatus:
            if target in ALLOWED_TRANSITIONS[source]:
                assert state.can_transition_to(target) is True
                next_state = _trigger_transition(state, target)
                assert next_state.status is target
            else:
                assert state.can_transition_to(target) is False
                if target is not PaymentStatus.INITIATED:
                    with pytest.raises(InvalidStateTransitionError):
                        _trigger_transition(state, target)


def test_unknown_state_never_allows_direct_refund() -> None:
    unknown = state_for_status(PaymentStatus.UNKNOWN)
    with pytest.raises(InvalidStateTransitionError, match="Unknown"):
        unknown.refund()


def test_payment_aggregate_commission_and_lifecycle_history() -> None:
    agg = PaymentAggregate.create_new(
        payment_reference=generate_payment_reference(),
        idempotency_key="idem-agg-1",
        wallet_id=1,
        biller_id=10,
        service_id=20,
        biller_code="electroco",
        service_code="postpaid_electricity",
        customer_account_number="1234567890",
        bill_amount=Money(Decimal("350.00")),
        service_fee=Money(Decimal("2.50")),
        agent_id=99,
    )
    assert agg.current_state is PaymentStatus.INITIATED
    assert agg.total_amount == Money(Decimal("352.50"))
    assert agg.agent_commission == Money(Decimal("1.00"))
    assert len(agg.pending_transitions) == 1

    agg.hold_funds()
    agg.dispatch_to_biller()
    agg.mark_unknown("Timeout >10s")
    agg.confirm(biller_reference="ELC-999")
    assert agg.current_state is PaymentStatus.COMPLETED
    assert agg.biller_reference == "ELC-999"
    assert agg.is_terminal is True
    assert [t.to_state for t in agg.pending_transitions] == [
        PaymentStatus.INITIATED,
        PaymentStatus.FUNDS_HELD,
        PaymentStatus.SENT_TO_BILLER,
        PaymentStatus.UNKNOWN,
        PaymentStatus.COMPLETED,
    ]


def test_agent_commission_is_zero_on_promotional_zero_fee() -> None:
    assert calculate_agent_commission(Money.zero(), has_agent=True) == Money.zero()
    assert calculate_agent_commission(Money(Decimal("2.50")), has_agent=False) == Money.zero()
    assert calculate_agent_commission(Money(Decimal("1.00")), has_agent=True) == Money(
        Decimal("0.40")
    )


def test_payment_aggregate_rejects_invalid_amounts_and_retry_bounds() -> None:
    with pytest.raises(DomainValidationError):
        PaymentAggregate.create_new(
            payment_reference="PAY-ZERO",
            idempotency_key="idem-zero",
            wallet_id=1,
            biller_id=1,
            service_id=1,
            biller_code="ELECTROCO",
            service_code="BILL",
            customer_account_number="123",
            bill_amount=Money.zero(),
            service_fee=Money.zero(),
        )

    agg = PaymentAggregate.create_new(
        payment_reference="PAY-RETRY",
        idempotency_key="idem-retry",
        wallet_id=1,
        biller_id=1,
        service_id=1,
        biller_code="ELECTROCO",
        service_code="BILL",
        customer_account_number="123",
        bill_amount=Money(Decimal("50.00")),
        service_fee=Money(Decimal("2.50")),
    )
    with pytest.raises(DomainValidationError):
        agg.increment_retry()


def test_security_jwt_and_password_verification() -> None:
    pwd_hash = hash_password("SecretPass123!")
    assert verify_password("SecretPass123!", pwd_hash) is True
    assert verify_password("WrongPass!", pwd_hash) is False

    now = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
    token = create_access_token(
        user_id=42,
        role="customer",
        secret_key="test-secret",
        expires_minutes=30,
        now=now,
    )
    actor = decode_access_token(
        token,
        secret_key="test-secret",
        now=now + timedelta(minutes=10),
        ip_address="127.0.0.1",
    )
    assert actor.user_id == 42
    assert actor.role == "CUSTOMER"
    assert actor.ip_address == "127.0.0.1"

    with pytest.raises(AuthenticationError, match="expired"):
        decode_access_token(
            token,
            secret_key="test-secret",
            now=now + timedelta(minutes=31),
        )

    with pytest.raises(AuthenticationError, match="signature"):
        decode_access_token(token, secret_key="wrong-secret", now=now)

    assert extract_bearer_token(f"Bearer {token}") == token
    with pytest.raises(AuthenticationError):
        extract_bearer_token("Basic abc123")


def test_paylink_error_serialization() -> None:
    err = PayLinkError(
        "Something failed",
        code="sample_code",
        status_code=400,
        details={"field": "amount"},
    )
    assert err.to_dict() == {
        "error": {
            "code": "sample_code",
            "message": "Something failed",
            "details": {"field": "amount"},
        }
    }
