# Owner: P4 | notifications consumer
"""Notification consumer for payment domain events (Observer pattern).

Team assumption: the event field names are a proposal pending approval from P2,
who will publish these events from the payments module. ``PaymentPending`` does
not produce a notification because it is not a final payment outcome.

Deduplication is in memory for now; durable dedupe will come later with the
database. Delivery exceptions are recorded in ``failures`` rather than retried
automatically, and the event is marked processed after both channels have been
attempted. A crashed channel must therefore be reviewed through ``failures``.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.core.event_bus import (
    DomainEvent,
    InProcessEventBus,
    PaymentCompleted,
    PaymentFailed,
)
from app.modules.notifications.events import NotificationRequest
from app.modules.notifications.worker import NotificationWorker


@dataclass(frozen=True)
class ChannelFailure:
    """A channel attempt that raised instead of returning a delivery result."""

    event_id: str
    channel: str
    error: str


class NotificationConsumer:
    """Turn completed or failed payment events into SMS and push requests."""

    def __init__(self, worker: NotificationWorker) -> None:
        self._worker = worker
        self.failures: list[ChannelFailure] = []
        self._processed_event_ids: set[str] = set()

    @property
    def processed_event_ids(self) -> set[str]:
        """Event ids already handled; in-memory until durable dedupe exists."""
        return set(self._processed_event_ids)

    def register(self, bus: InProcessEventBus) -> None:
        """Subscribe only to events that should produce notifications."""
        bus.subscribe(PaymentCompleted, self.handle)
        bus.subscribe(PaymentFailed, self.handle)

    def handle(self, event: DomainEvent) -> None:
        """Send one SMS and one push for a completed or failed payment."""
        if event.event_id in self._processed_event_ids:
            return

        if isinstance(event, PaymentCompleted):
            message = (
                f"Payment {event.payment_ref} of {event.amount} EGP completed."
            )
        elif isinstance(event, PaymentFailed):
            message = (
                f"Payment {event.payment_ref} of {event.amount} EGP failed: "
                f"{event.failure_reason}."
            )
        else:
            return

        requests = (
            NotificationRequest(
                event_id=event.event_id,
                payment_ref=event.payment_ref,
                user_id=event.user_id,
                channel="sms",
                message=message,
            ),
            NotificationRequest(
                event_id=event.event_id,
                payment_ref=event.payment_ref,
                user_id=event.user_id,
                channel="push",
                message=message,
            ),
        )

        try:
            for request in requests:
                try:
                    self._worker.process(request)
                except Exception as exc:  # noqa: BLE001
                    self.failures.append(
                        ChannelFailure(
                            event_id=event.event_id,
                            channel=request.channel,
                            error=str(exc),
                        )
                    )
        finally:
            self._processed_event_ids.add(event.event_id)
