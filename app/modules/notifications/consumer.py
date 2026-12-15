# Owner: P4 | notifications consumer
"""Notification consumer for payment domain events (Observer pattern).

Supports both pure in-memory synchronous delivery (unit tests without a DB)
and isolated-session PostgreSQL persistence with background asyncio task
delivery so retry delays never block the payment HTTP response.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.event_bus import (
    DomainEvent,
    InProcessEventBus,
    PaymentCompleted,
    PaymentFailed,
)
from app.modules.accounts.contracts import AccountsPort
from app.modules.notifications.events import NotificationRequest
from app.modules.notifications.repository import (
    NotificationAlreadyExistsError,
    NotificationRepository,
)
from app.modules.notifications.retry import NotificationStatus
from app.modules.notifications.worker import NotificationWorker

logger = logging.getLogger(__name__)

AccountsPortFactory = Callable[[AsyncSession], AccountsPort]


@dataclass(frozen=True)
class ChannelFailure:
    """A channel attempt that raised instead of returning a delivery result."""

    event_id: str
    channel: str
    error: str


def _format_message(event: PaymentCompleted | PaymentFailed) -> str:
    if isinstance(event, PaymentCompleted):
        return f"Payment {event.payment_ref} of {event.amount} EGP completed."
    return (
        f"Payment {event.payment_ref} of {event.amount} EGP failed: "
        f"{event.failure_reason}."
    )


class NotificationConsumer:
    """Turn completed or failed payment events into SMS and push notifications."""

    def __init__(
        self,
        worker: NotificationWorker,
        *,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        accounts_port_factory: AccountsPortFactory | None = None,
    ) -> None:
        if session_factory is not None and accounts_port_factory is None:
            raise ValueError(
                "accounts_port_factory is required when session_factory is provided."
            )
        self._worker = worker
        self._session_factory = session_factory
        self._accounts_port_factory = accounts_port_factory
        self.failures: list[ChannelFailure] = []
        self._processed_event_ids: set[str] = set()
        self._background_tasks: set[asyncio.Task[None]] = set()

    @property
    def processed_event_ids(self) -> set[str]:
        """Event ids already handled."""
        return set(self._processed_event_ids)

    def register(self, bus: InProcessEventBus) -> None:
        """Subscribe only to events that should produce notifications."""
        bus.subscribe(PaymentCompleted, self.handle)
        bus.subscribe(PaymentFailed, self.handle)

    def unregister(self, bus: InProcessEventBus) -> None:
        """Unsubscribe notification handlers from the given event bus."""
        bus.unsubscribe(PaymentCompleted, self.handle)
        bus.unsubscribe(PaymentFailed, self.handle)

    async def drain(self) -> None:
        """Wait for all scheduled background notification tasks to finish."""
        while self._background_tasks:
            pending = list(self._background_tasks)
            await asyncio.gather(*pending, return_exceptions=True)

    def handle(self, event: DomainEvent) -> None:
        """Handle a payment domain event without raising into the publisher."""
        if not isinstance(event, (PaymentCompleted, PaymentFailed)):
            return

        if self._session_factory is None:
            self._handle_in_memory(event)
            return

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            asyncio.run(self.handle_async(event))
            return

        # Hold strong task references so background delivery is never GC'd.
        task = loop.create_task(self.handle_async(event))
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    def _handle_in_memory(self, event: PaymentCompleted | PaymentFailed) -> None:
        if event.event_id in self._processed_event_ids:
            return

        message = _format_message(event)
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
                except Exception as exc:
                    logger.exception(
                        "In-memory notification delivery failed event_id=%s channel=%s",
                        event.event_id,
                        request.channel,
                    )
                    self.failures.append(
                        ChannelFailure(
                            event_id=event.event_id,
                            channel=request.channel,
                            error=str(exc),
                        )
                    )
        finally:
            self._processed_event_ids.add(event.event_id)

    async def handle_async(self, event: DomainEvent) -> None:
        """Resolve recipients and deliver/persist notifications using isolated sessions."""
        if not isinstance(event, (PaymentCompleted, PaymentFailed)):
            return
        if self._session_factory is None or self._accounts_port_factory is None:
            self._handle_in_memory(event)
            return

        try:
            numeric_user_id = int(event.user_id)
        except (TypeError, ValueError) as exc:
            logger.exception(
                "Invalid user_id %r on notification event %s",
                event.user_id,
                event.event_id,
            )
            self.failures.append(
                ChannelFailure(
                    event_id=event.event_id,
                    channel="recipient",
                    error=str(exc),
                )
            )
            return

        try:
            async with self._session_factory() as lookup_session:
                accounts_port = self._accounts_port_factory(lookup_session)
                profile = await accounts_port.get_account_by_id(numeric_user_id)
        except Exception as exc:
            logger.exception(
                "Notification recipient lookup failed event_id=%s user_id=%s",
                event.event_id,
                numeric_user_id,
            )
            self.failures.append(
                ChannelFailure(
                    event_id=event.event_id,
                    channel="recipient",
                    error=str(exc),
                )
            )
            return

        message = _format_message(event)
        sms_recipient = profile.phone_number.strip()
        push_recipient = profile.email.strip() or f"user:{profile.user_id}"
        channel_targets: tuple[tuple[Literal["sms", "push"], str], ...] = (
            ("sms", sms_recipient),
            ("push", push_recipient),
        )

        for channel, recipient in channel_targets:
            await self._deliver_channel_persistent(
                event=event,
                user_id=profile.user_id,
                channel=channel,
                recipient=recipient,
                message=message,
            )

        self._processed_event_ids.add(event.event_id)

    async def _deliver_channel_persistent(
        self,
        *,
        event: PaymentCompleted | PaymentFailed,
        user_id: int,
        channel: Literal["sms", "push"],
        recipient: str,
        message: str,
    ) -> None:
        assert self._session_factory is not None
        try:
            async with self._session_factory() as create_session:
                repo = NotificationRepository(create_session)
                async with create_session.begin():
                    try:
                        row = await repo.create_pending(
                            event_id=event.event_id,
                            user_id=user_id,
                            recipient=recipient,
                            message_body=message,
                            channel=channel,
                            payment_id=None,
                            max_retries=self._worker.max_retries,
                        )
                    except NotificationAlreadyExistsError:
                        logger.info(
                            "Duplicate notification skipped event_id=%s channel=%s",
                            event.event_id,
                            channel,
                        )
                        return
        except Exception as exc:
            logger.exception(
                "Failed to persist pending notification event_id=%s channel=%s",
                event.event_id,
                channel,
            )
            self.failures.append(
                ChannelFailure(
                    event_id=event.event_id,
                    channel=channel,
                    error=str(exc),
                )
            )
            return

        request = NotificationRequest(
            event_id=event.event_id,
            payment_ref=event.payment_ref,
            user_id=event.user_id,
            channel=channel,
            message=message,
        )

        try:
            delivery = await asyncio.to_thread(self._worker.process, request)
        except Exception as exc:
            logger.exception(
                "Notification worker crashed event_id=%s channel=%s",
                event.event_id,
                channel,
            )
            self.failures.append(
                ChannelFailure(
                    event_id=event.event_id,
                    channel=channel,
                    error=str(exc),
                )
            )
            await self._best_effort_mark_result(
                notification_id=row.id,
                status=NotificationStatus.UNDELIVERED.value,
                retry_count=0,
                last_error=str(exc),
                event_id=event.event_id,
                channel=channel,
            )
            return

        retry_count = max(0, delivery.attempts - 1)
        await self._best_effort_mark_result(
            notification_id=row.id,
            status=delivery.status.value,
            retry_count=retry_count,
            last_error=delivery.last_error,
            event_id=event.event_id,
            channel=channel,
        )

    async def _best_effort_mark_result(
        self,
        *,
        notification_id: int,
        status: str,
        retry_count: int,
        last_error: str | None,
        event_id: str,
        channel: str,
    ) -> None:
        assert self._session_factory is not None
        try:
            async with self._session_factory() as update_session:
                repo = NotificationRepository(update_session)
                async with update_session.begin():
                    await repo.mark_result(
                        notification_id,
                        status=status,
                        retry_count=retry_count,
                        last_error=last_error,
                    )
        except Exception as exc:
            logger.exception(
                "Failed to persist notification result event_id=%s channel=%s",
                event_id,
                channel,
            )
            self.failures.append(
                ChannelFailure(
                    event_id=event_id,
                    channel=channel,
                    error=str(exc),
                )
            )
