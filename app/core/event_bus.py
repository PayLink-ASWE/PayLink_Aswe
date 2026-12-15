# Owner: P4 | domain event bus
"""Domain events and a synchronous in-process event bus.

Team assumption: the event field names below are a proposal pending approval
from P2, who will publish these events from the payments module. Events carry
only references and amounts, never phone numbers or other sensitive data.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal


def _require_non_blank(name: str, value: object) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a str")
    if not value.strip():
        raise ValueError(f"{name} must not be empty")


def _require_positive_decimal(amount: object) -> None:
    if not isinstance(amount, Decimal):
        raise TypeError("amount must be a Decimal")
    if not amount.is_finite():
        raise ValueError("amount must be finite")
    if amount <= 0:
        raise ValueError("amount must be greater than zero")


@dataclass(frozen=True, kw_only=True)
class DomainEvent:
    """Base domain event shared by all payment events."""

    event_id: str
    payment_ref: str
    user_id: str
    occurred_at: datetime
    version: int = 1

    def __post_init__(self) -> None:
        _require_non_blank("event_id", self.event_id)
        _require_non_blank("payment_ref", self.payment_ref)
        _require_non_blank("user_id", self.user_id)

        if self.occurred_at.tzinfo is None or self.occurred_at.utcoffset() is None:
            raise ValueError("occurred_at must be timezone-aware")
        object.__setattr__(
            self,
            "occurred_at",
            self.occurred_at.astimezone(UTC),
        )

    @property
    def event_type(self) -> str:
        """The event type name, which is the concrete class name."""
        return type(self).__name__


@dataclass(frozen=True)
class PaymentCompleted(DomainEvent):
    """A payment completed successfully."""

    amount: Decimal

    def __post_init__(self) -> None:
        super().__post_init__()
        _require_positive_decimal(self.amount)


@dataclass(frozen=True)
class PaymentFailed(DomainEvent):
    """A payment failed for a human-readable reason."""

    amount: Decimal
    failure_reason: str

    def __post_init__(self) -> None:
        super().__post_init__()
        _require_positive_decimal(self.amount)
        _require_non_blank("failure_reason", self.failure_reason)


@dataclass(frozen=True)
class PaymentPending(DomainEvent):
    """A payment is still pending."""

    amount: Decimal

    def __post_init__(self) -> None:
        super().__post_init__()
        _require_positive_decimal(self.amount)


@dataclass(frozen=True)
class DeadLetter:
    """A handler failure captured instead of being raised to the publisher."""

    event: DomainEvent
    handler_name: str
    error: str


def _handler_name(handler: Callable[[DomainEvent], None]) -> str:
    name = getattr(handler, "__name__", None)
    if isinstance(name, str):
        return name
    return type(handler).__name__


class InProcessEventBus:
    """Synchronous event bus for exact event types, with dead letters."""

    def __init__(self) -> None:
        self._handlers: dict[
            type[DomainEvent],
            list[Callable[[DomainEvent], None]],
        ] = {}
        self.dead_letters: list[DeadLetter] = []

    def subscribe(
        self,
        event_type: type[DomainEvent],
        handler: Callable[[DomainEvent], None],
    ) -> None:
        """Register a handler for one exact event type."""
        self._handlers.setdefault(event_type, []).append(handler)

    def unsubscribe(
        self,
        event_type: type[DomainEvent],
        handler: Callable[[DomainEvent], None],
    ) -> None:
        """Remove a previously registered handler for one exact event type."""
        handlers = self._handlers.get(event_type)
        if not handlers:
            return
        self._handlers[event_type] = [h for h in handlers if h != handler]

    def publish(self, event: DomainEvent) -> None:
        """Publish synchronously to subscribed handlers in subscription order."""
        for handler in list(self._handlers.get(type(event), [])):
            try:
                handler(event)
            except Exception as exc:  # noqa: BLE001
                self.dead_letters.append(
                    DeadLetter(
                        event=event,
                        handler_name=_handler_name(handler),
                        error=str(exc),
                    )
                )


_shared_event_bus: InProcessEventBus | None = None


def get_shared_event_bus() -> InProcessEventBus:
    """Return the process-wide shared InProcessEventBus instance."""
    global _shared_event_bus
    if _shared_event_bus is None:
        _shared_event_bus = InProcessEventBus()
    return _shared_event_bus


def reset_shared_event_bus() -> None:
    """Reset the process-wide shared InProcessEventBus instance (for tests)."""
    global _shared_event_bus
    _shared_event_bus = None
