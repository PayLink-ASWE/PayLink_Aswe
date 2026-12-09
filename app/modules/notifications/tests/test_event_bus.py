# Owner: P4 | domain event bus tests
"""Tests for payment domain events and the in-process event bus."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.core.event_bus import (
    DomainEvent,
    InProcessEventBus,
    PaymentCompleted,
    PaymentFailed,
    PaymentPending,
)

_AWARE_NOW = datetime(2026, 1, 1, tzinfo=UTC)
_AMOUNT = Decimal("10.00")


def _event_fields(
    event_id: str = "evt-1",
    payment_ref: str = "pay-1",
    user_id: str = "user-1",
    occurred_at: datetime | None = None,
) -> dict[str, object]:
    return {
        "event_id": event_id,
        "payment_ref": payment_ref,
        "user_id": user_id,
        "occurred_at": occurred_at if occurred_at is not None else _AWARE_NOW,
    }


def test_domain_event_when_occurred_at_is_naive_then_raises_value_error() -> None:
    with pytest.raises(ValueError, match="occurred_at"):
        PaymentCompleted(
            amount=_AMOUNT,
            **_event_fields(occurred_at=datetime(2026, 1, 1)),
        )


@pytest.mark.parametrize("amount", [10.0, 10, "10.00"])
def test_payment_completed_when_amount_is_not_decimal_then_raises_type_error(
    amount: object,
) -> None:
    with pytest.raises(TypeError, match="amount"):
        PaymentCompleted(amount=amount, **_event_fields())


def test_payment_completed_when_amount_is_decimal_then_accepts_event() -> None:
    event = PaymentCompleted(amount=_AMOUNT, **_event_fields())

    assert event.amount == _AMOUNT
    assert event.version == 1
    assert event.event_type == "PaymentCompleted"
    assert event.occurred_at.utcoffset() is not None


@pytest.mark.parametrize(
    "amount",
    [
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        Decimal(0),
        Decimal("-1.00"),
    ],
)
def test_payment_completed_when_amount_is_invalid_then_raises_value_error(
    amount: Decimal,
) -> None:
    with pytest.raises(ValueError, match="amount"):
        PaymentCompleted(amount=amount, **_event_fields())


@pytest.mark.parametrize("field", ["event_id", "payment_ref", "user_id"])
def test_domain_event_when_required_id_is_empty_then_raises_value_error(
    field: str,
) -> None:
    fields = _event_fields()
    fields[field] = ""

    with pytest.raises(ValueError, match=field):
        PaymentCompleted(amount=_AMOUNT, **fields)


@pytest.mark.parametrize("reason", ["", "   "])
def test_payment_failed_when_failure_reason_is_blank_then_raises_value_error(
    reason: str,
) -> None:
    with pytest.raises(ValueError, match="failure_reason"):
        PaymentFailed(
            amount=_AMOUNT,
            failure_reason=reason,
            **_event_fields(),
        )


def test_publish_when_handlers_subscribe_to_different_types_then_calls_only_matching_in_order() -> None:
    bus = InProcessEventBus()
    calls: list[str] = []

    def first(event: DomainEvent) -> None:
        calls.append(f"first:{event.event_type}")

    def second(event: DomainEvent) -> None:
        calls.append(f"second:{event.event_type}")

    def other(event: DomainEvent) -> None:
        calls.append(f"other:{event.event_type}")

    bus.subscribe(PaymentCompleted, first)
    bus.subscribe(PaymentCompleted, second)
    bus.subscribe(PaymentFailed, other)

    bus.publish(PaymentCompleted(amount=_AMOUNT, **_event_fields()))

    assert calls == ["first:PaymentCompleted", "second:PaymentCompleted"]
    assert bus.dead_letters == []


def test_publish_when_handler_raises_then_later_handlers_run_and_one_dead_letter_is_recorded() -> None:
    bus = InProcessEventBus()
    calls: list[str] = []

    def raising_handler(event: DomainEvent) -> None:
        calls.append("raising")
        raise RuntimeError("handler boom")

    def later_handler(event: DomainEvent) -> None:
        calls.append("later")

    bus.subscribe(PaymentCompleted, raising_handler)
    bus.subscribe(PaymentCompleted, later_handler)
    event = PaymentCompleted(amount=_AMOUNT, **_event_fields())

    bus.publish(event)

    assert calls == ["raising", "later"]
    assert len(bus.dead_letters) == 1
    dead_letter = bus.dead_letters[0]
    assert dead_letter.event is event
    assert dead_letter.handler_name == "raising_handler"
    assert dead_letter.error == "handler boom"


def test_publish_when_same_event_is_published_twice_then_handler_runs_twice() -> None:
    bus = InProcessEventBus()
    calls: list[str] = []

    def handler(event: DomainEvent) -> None:
        calls.append(event.event_id)

    bus.subscribe(PaymentPending, handler)
    event = PaymentPending(amount=_AMOUNT, **_event_fields())

    bus.publish(event)
    bus.publish(event)

    assert calls == ["evt-1", "evt-1"]
    assert bus.dead_letters == []
