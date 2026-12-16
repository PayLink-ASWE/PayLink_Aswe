# Owner: P4 | notifications worker
"""Notification worker that routes requests to channel providers."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from app.modules.notifications.events import NotificationRequest
from app.modules.notifications.providers import NotificationProvider
from app.modules.notifications.retry import (
    DeliveryResult,
    deliver_with_retry,
    noop_sleep,
)


class NotificationWorker:
    """Dispatch notification requests to the provider for their channel."""

    def __init__(
        self,
        sms_provider: NotificationProvider | Mapping[str, NotificationProvider] | None = None,
        push_provider: NotificationProvider | None = None,
        *,
        providers: Mapping[str, NotificationProvider] | None = None,
        max_retries: int = 3,
        sleep: Callable[[int], None] = noop_sleep,
    ) -> None:
        configured: dict[str, NotificationProvider] = dict(providers or {})
        if isinstance(sms_provider, Mapping):
            configured.update(sms_provider)
        elif sms_provider is not None:
            configured["sms"] = sms_provider
        if push_provider is not None:
            configured["push"] = push_provider
        self._providers = configured
        self._max_retries = max_retries
        self._sleep = sleep

    @property
    def max_retries(self) -> int:
        """Return configured maximum retry attempts after the initial send."""
        return self._max_retries

    def process(self, request: NotificationRequest) -> DeliveryResult:
        """Deliver the request with the provider registered for its channel."""
        provider = self._providers.get(request.channel)
        if provider is None:
            raise ValueError(f"Unknown notification channel: {request.channel!r}")
        return deliver_with_retry(
            provider,
            request,
            max_retries=self._max_retries,
            sleep=self._sleep,
        )
