# Owner: P4 | push provider
"""Fake push provider with per-instance failure configuration."""

from __future__ import annotations

from app.modules.notifications.events import NotificationRequest
from app.modules.notifications.providers import NotificationProvider, ProviderError


class FakePushProvider(NotificationProvider):
    """In-memory push provider that can fail the next N sends."""

    def __init__(
        self,
        failures: int = 0,
        *,
        fail_count: int | None = None,
        fail_next: int | None = None,
        fail_times: int | None = None,
    ) -> None:
        for alias in (fail_next, fail_count, fail_times):
            if alias is not None:
                failures = alias
        self.failures = failures
        self.calls: list[NotificationRequest] = []

    @property
    def remaining_failures(self) -> int:
        """Number of sends that will still fail."""
        return self.failures

    @remaining_failures.setter
    def remaining_failures(self, value: int) -> None:
        self.failures = value

    def fail_next(self, count: int) -> None:
        """Configure the next ``count`` sends to fail."""
        self.failures = count

    def send(self, request: NotificationRequest) -> None:
        """Record the request, then fail while failures remain."""
        self.calls.append(request)
        if self.failures > 0:
            self.failures -= 1
            raise ProviderError("Push provider failed")
