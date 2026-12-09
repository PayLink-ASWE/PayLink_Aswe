# Owner: P4 | notification consumer tests
"""Tests for the notification consumer and its event-bus integration."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from app.core.event_bus import (
    InProcessEventBus,
    PaymentCompleted,
    PaymentFailed,
    PaymentPending,
)
from app.modules.notifications.consumer import (
    ChannelFailure,
    NotificationConsumer,
)
from app.modules.notifications.events import NotificationRequest
from app.modules.notifications.providers.push import FakePushProvider
from app.modules.notifications.providers.sms import FakeSmsProvider
from app.modules.notifications.retry import DeliveryResult
from app.modules.notifications.worker import NotificationWorker

_AWARE_NOW = datetime(2026, 1, 1, tzinfo=UTC)
_AMOUNT = Decimal("50.00")


def _completed(
    event_id: str = "evt-1",
    payment_ref: str = "pay-1",
    amount: Decimal | None = None,
) -> PaymentCompleted:
    return PaymentCompleted(
        event_id=event_id,
        payment_ref=payment_ref,
        user_id="user-1",
        occurred_at=_AWARE_NOW,
        amount=amount if amount is not None else _AMOUNT,
    )


def _failed(
    event_id: str = "evt-1",
    payment_ref: str = "pay-1",
    amount: Decimal | None = None,
    failure_reason: str = "card declined",
) -> PaymentFailed:
    return PaymentFailed(
        event_id=event_id,
        payment_ref=payment_ref,
        user_id="user-1",
        occurred_at=_AWARE_NOW,
        amount=amount if amount is not None else _AMOUNT,
        failure_reason=failure_reason,
    )


def _pending() -> PaymentPending:
    return PaymentPending(
        event_id="evt-1",
        payment_ref="pay-1",
        user_id="user-1",
        occurred_at=_AWARE_NOW,
        amount=_AMOUNT,
    )


def _worker() -> tuple[FakeSmsProvider, FakePushProvider, NotificationWorker]:
    sms = FakeSmsProvider()
    push = FakePushProvider()
    return sms, push, NotificationWorker(
        sms_provider=sms,
        push_provider=push,
    )


class _SmsCrashWorker(NotificationWorker):
    """Worker that raises instead of delivering SMS requests."""

    def __init__(self, push_provider: FakePushProvider) -> None:
        super().__init__(
            sms_provider=FakeSmsProvider(),
            push_provider=push_provider,
        )

    def process(self, request: NotificationRequest) -> DeliveryResult:
        if request.channel == "sms":
            raise RuntimeError("sms worker exploded")
        return super().process(request)


def test_consumer_when_payment_completed_then_sends_one_sms_and_one_push_with_expected_message() -> None:
    sms, push, worker = _worker()
    consumer = NotificationConsumer(worker)
    event = _completed()

    consumer.handle(event)

    expected_message = "Payment pay-1 of 50.00 EGP completed."
    assert sms.calls == [
        NotificationRequest(
            event_id="evt-1",
            payment_ref="pay-1",
            user_id="user-1",
            channel="sms",
            message=expected_message,
        )
    ]
    assert push.calls == [
        NotificationRequest(
            event_id="evt-1",
            payment_ref="pay-1",
            user_id="user-1",
            channel="push",
            message=expected_message,
        )
    ]
    assert consumer.failures == []


def test_consumer_when_payment_failed_then_message_includes_failure_reason() -> None:
    sms, push, worker = _worker()
    consumer = NotificationConsumer(worker)
    event = _failed(failure_reason="card declined")

    consumer.handle(event)

    expected_message = (
        "Payment pay-1 of 50.00 EGP failed: card declined."
    )
    assert sms.calls[0].message == expected_message
    assert push.calls[0].message == expected_message
    assert consumer.failures == []


def test_consumer_when_payment_pending_published_then_sends_nothing() -> None:
    sms, push, worker = _worker()
    bus = InProcessEventBus()
    consumer = NotificationConsumer(worker)
    consumer.register(bus)

    bus.publish(_pending())

    assert sms.calls == []
    assert push.calls == []
    assert consumer.failures == []
    assert bus.dead_letters == []


def test_consumer_when_same_event_id_is_published_twice_then_notifies_only_once() -> None:
    sms, push, worker = _worker()
    bus = InProcessEventBus()
    consumer = NotificationConsumer(worker)
    consumer.register(bus)
    event = _completed()

    bus.publish(event)
    bus.publish(event)

    assert len(sms.calls) == 1
    assert len(push.calls) == 1
    assert consumer.failures == []
    assert bus.dead_letters == []


def test_consumer_when_sms_is_undelivered_then_push_sent_and_no_failure_or_dead_letter() -> None:
    sms = FakeSmsProvider(failures=10)
    push = FakePushProvider()
    worker = NotificationWorker(sms_provider=sms, push_provider=push)
    bus = InProcessEventBus()
    consumer = NotificationConsumer(worker)
    consumer.register(bus)

    bus.publish(_completed())

    assert len(sms.calls) == 4
    assert len(push.calls) == 1
    assert consumer.failures == []
    assert bus.dead_letters == []


def test_consumer_when_sms_worker_raises_then_push_processed_and_one_failure_recorded() -> None:
    push = FakePushProvider()
    worker = _SmsCrashWorker(push)
    consumer = NotificationConsumer(worker)
    event = _completed()

    consumer.handle(event)

    assert len(push.calls) == 1
    assert len(consumer.failures) == 1
    failure = consumer.failures[0]
    assert isinstance(failure, ChannelFailure)
    assert failure.event_id == event.event_id
    assert failure.channel == "sms"
    assert "sms worker exploded" in failure.error
    assert event.event_id in consumer.processed_event_ids


def test_consumer_when_event_republished_after_partial_crash_then_push_is_not_duplicated() -> None:
    push = FakePushProvider()
    worker = _SmsCrashWorker(push)
    bus = InProcessEventBus()
    consumer = NotificationConsumer(worker)
    consumer.register(bus)
    event = _completed()

    bus.publish(event)
    bus.publish(event)

    assert len(push.calls) == 1
    assert len(consumer.failures) == 1
    assert bus.dead_letters == []


def test_consumer_when_bus_publishes_payment_completed_then_providers_receive_expected_requests() -> None:
    sms, push, worker = _worker()
    bus = InProcessEventBus()
    consumer = NotificationConsumer(worker)
    consumer.register(bus)
    event = _completed(
        event_id="evt-e2e",
        payment_ref="pay-e2e",
        amount=Decimal("123.45"),
    )

    bus.publish(event)

    expected_message = "Payment pay-e2e of 123.45 EGP completed."
    assert sms.calls == [
        NotificationRequest(
            event_id="evt-e2e",
            payment_ref="pay-e2e",
            user_id="user-1",
            channel="sms",
            message=expected_message,
        )
    ]
    assert push.calls == [
        NotificationRequest(
            event_id="evt-e2e",
            payment_ref="pay-e2e",
            user_id="user-1",
            channel="push",
            message=expected_message,
        )
    ]
    assert consumer.failures == []
    assert bus.dead_letters == []
