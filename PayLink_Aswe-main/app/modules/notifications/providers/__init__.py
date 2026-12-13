# Owner: P4 | notification providers package marker
"""Notification provider contract and shared errors."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from app.modules.notifications.events import NotificationRequest


class ProviderError(Exception):
    """Raised when a notification provider cannot deliver a request."""


@runtime_checkable
class NotificationProvider(Protocol):
    """A provider that sends a notification request over one channel."""

    def send(self, request: NotificationRequest) -> None:
        """Send the request, raising ProviderError on failure."""
        ...


from app.modules.notifications.providers.push import FakePushProvider
from app.modules.notifications.providers.sms import FakeSmsProvider

__all__ = [
    "FakePushProvider",
    "FakeSmsProvider",
    "NotificationProvider",
    "ProviderError",
]
