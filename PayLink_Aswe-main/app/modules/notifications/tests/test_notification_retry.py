# Owner: P4 | notification retry tests
"""Tests for notification delivery, retries and fake providers."""

from __future__ import annotations

import pytest

from app.modules.notifications.events import NotificationRequest
from app.modules.notifications.providers.push import FakePushProvider
from app.modules.notifications.providers.sms import FakeSmsProvider
from app.modules.notifications.retry import (
    NotificationStatus,
    deliver_with_retry,
)
from app.modules.notifications.worker import NotificationWorker


def _request(channel: str = "sms", event_id: str = "evt-1") -> NotificationRequest:
    return NotificationRequest(
        event_id=event_id,
        payment_ref="pay-1",
        user_id="user-1",
        channel=channel,  # type: ignore[arg-type]
        message="Payment completed",
    )


class _TypeErrorProvider:
    """Provider that raises a programming error instead of ProviderError."""

    def __init__(self) -> None:
        self.calls: list[NotificationRequest] = []

    def send(self, request: NotificationRequest) -> None:
        self.calls.append(request)
        raise TypeError("programming error")


def test_deliver_when_first_attempt_succeeds_then_returns_sent_without_sleep() -> None:
    provider = FakeSmsProvider()
    request = _request()
    sleeps: list[int] = []

    result = deliver_with_retry(provider, request, sleep=sleeps.append)

    assert result.status is NotificationStatus.SENT
    assert result.attempts == 1
    assert result.last_error is None
    assert sleeps == []
    assert provider.calls == [request]


def test_deliver_when_two_initial_attempts_fail_then_returns_sent_after_three_attempts() -> None:
    provider = FakeSmsProvider(failures=2)
    request = _request()
    sleeps: list[int] = []

    result = deliver_with_retry(provider, request, sleep=sleeps.append)

    assert result.status is NotificationStatus.SENT
    assert result.attempts == 3
    assert result.last_error is None
    assert sleeps == [1, 2]
    assert len(provider.calls) == 3


def test_deliver_when_all_attempts_fail_then_returns_undelivered_without_sleep_after_last_attempt() -> None:
    provider = FakeSmsProvider(failures=10)
    request = _request()
    sleeps: list[int] = []

    result = deliver_with_retry(provider, request, max_retries=3, sleep=sleeps.append)

    assert result.status is NotificationStatus.UNDELIVERED
    assert result.attempts == 4
    assert result.last_error is not None
    assert sleeps == [1, 2, 3]
    assert len(provider.calls) == 4


def test_deliver_when_provider_always_fails_then_returns_normally_without_raising() -> None:
    provider = FakeSmsProvider(failures=10)
    request = _request()

    result = deliver_with_retry(provider, request)

    assert result.status is NotificationStatus.UNDELIVERED
    assert result.attempts == 4


def test_deliver_when_max_retries_zero_then_makes_one_attempt_without_sleep() -> None:
    provider = FakeSmsProvider(failures=10)
    request = _request()
    sleeps: list[int] = []

    result = deliver_with_retry(provider, request, max_retries=0, sleep=sleeps.append)

    assert result.status is NotificationStatus.UNDELIVERED
    assert result.attempts == 1
    assert sleeps == []
    assert len(provider.calls) == 1


def test_deliver_when_max_retries_negative_then_raises_value_error_without_calling_provider() -> None:
    provider = FakeSmsProvider(failures=10)
    request = _request()
    sleeps: list[int] = []

    with pytest.raises(ValueError, match="max_retries"):
        deliver_with_retry(provider, request, max_retries=-1, sleep=sleeps.append)

    assert provider.calls == []
    assert sleeps == []


def test_deliver_when_provider_raises_type_error_then_propagates_type_error() -> None:
    provider = _TypeErrorProvider()
    request = _request()
    sleeps: list[int] = []

    with pytest.raises(TypeError, match="programming error"):
        deliver_with_retry(provider, request, sleep=sleeps.append)

    assert provider.calls == [request]
    assert sleeps == []


def test_fake_provider_when_sends_fail_and_succeed_then_records_every_request() -> None:
    provider = FakeSmsProvider(failures=1)
    failed_request = _request(event_id="evt-failed")
    successful_request = _request(event_id="evt-successful")

    failed_result = deliver_with_retry(provider, failed_request, max_retries=0)
    successful_result = deliver_with_retry(provider, successful_request, max_retries=0)

    assert failed_result.status is NotificationStatus.UNDELIVERED
    assert successful_result.status is NotificationStatus.SENT
    assert provider.calls == [failed_request, successful_request]


def test_worker_when_sms_always_fails_then_push_still_returns_sent() -> None:
    sms_provider = FakeSmsProvider(failures=10)
    push_provider = FakePushProvider()
    worker = NotificationWorker(
        sms_provider=sms_provider,
        push_provider=push_provider,
    )

    sms_result = worker.process(_request(channel="sms"))
    push_result = worker.process(_request(channel="push", event_id="evt-push"))

    assert sms_result.status is NotificationStatus.UNDELIVERED
    assert sms_result.attempts == 4
    assert push_result.status is NotificationStatus.SENT
    assert push_result.attempts == 1
    assert len(sms_provider.calls) == 4
    assert len(push_provider.calls) == 1


def test_worker_when_channel_unknown_then_raises_value_error() -> None:
    worker = NotificationWorker(
        sms_provider=FakeSmsProvider(),
        push_provider=FakePushProvider(),
    )

    with pytest.raises(ValueError, match="Unknown notification channel"):
        worker.process(_request(channel="email"))
