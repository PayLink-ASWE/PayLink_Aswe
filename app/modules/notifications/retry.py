# Owner: P4 | notifications retry
"""Retry policy for notification delivery."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from app.modules.notifications.events import NotificationRequest
from app.modules.notifications.providers import NotificationProvider, ProviderError


class NotificationStatus(StrEnum):
    """Delivery status for a notification request."""

    PENDING = "PENDING"
    SENT = "SENT"
    UNDELIVERED = "UNDELIVERED"


@dataclass(frozen=True)
class DeliveryResult:
    """Outcome of one delivery attempt sequence."""

    status: NotificationStatus
    attempts: int
    last_error: str | None


def noop_sleep(_attempt: int) -> None:
    """Do nothing between attempts by default."""


def deliver_with_retry(
    provider: NotificationProvider,
    request: NotificationRequest,
    max_retries: int = 3,
    sleep: Callable[[int], None] = noop_sleep,
) -> DeliveryResult:
    """Deliver a notification with retries.

    The total number of attempts is ``1 + max_retries``: one initial attempt
    plus up to ``max_retries`` retries. Only ``ProviderError`` is treated as a
    delivery failure; any other exception propagates unchanged. ``sleep``
    receives the 1-based number of the attempt that just failed and is called
    only between attempts, never after the final attempt or after a success.
    """
    if max_retries < 0:
        raise ValueError("max_retries must not be negative")

    total_attempts = 1 + max_retries
    last_error: str | None = None

    for attempt in range(1, total_attempts + 1):
        try:
            provider.send(request)
        except ProviderError as exc:
            last_error = str(exc)
            if attempt < total_attempts:
                sleep(attempt)
        else:
            return DeliveryResult(
                status=NotificationStatus.SENT,
                attempts=attempt,
                last_error=None,
            )

    return DeliveryResult(
        status=NotificationStatus.UNDELIVERED,
        attempts=total_attempts,
        last_error=last_error,
    )
