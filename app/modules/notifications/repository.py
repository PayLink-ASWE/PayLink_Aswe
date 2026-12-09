# Owner: P4 | notifications repository
"""Async SQLAlchemy repository for durable notification persistence.

The repository only inserts, updates, and flushes. It never commits or rolls
back, so the caller keeps ownership of the surrounding transaction.

The caller resolves ``recipient`` through the accounts module before calling
this repository. This module never reads the ``users`` table and never imports
``accounts``, ``payments``, or ``wallet`` code.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notifications.models import NotificationModel

PENDING: Final[str] = "PENDING"
SENT: Final[str] = "SENT"
UNDELIVERED: Final[str] = "UNDELIVERED"
FAILED: Final[str] = "FAILED"

_WORKER_CHANNEL_TO_TABLE: Final[dict[str, str]] = {
    "sms": "SMS",
    "push": "PUSH",
    "email": "EMAIL",
}

_MARKABLE_STATUSES: Final[frozenset[str]] = frozenset(
    {PENDING, SENT, UNDELIVERED}
)


class NotificationAlreadyExistsError(Exception):
    """Raised when an ``(event_id, channel)`` notification already exists."""


def normalize_channel(channel: str) -> str:
    """Map a worker channel name to the uppercase value stored in the table.

    The notification worker uses lowercase channel names (``"sms"`` and
    ``"push"``) while the notifications table stores uppercase values
    (``"SMS"`` and ``"PUSH"``). An unsupported channel raises ``ValueError``.
    """

    normalized = _WORKER_CHANNEL_TO_TABLE.get(channel.strip().lower())
    if normalized is None:
        raise ValueError(f"Unsupported notification channel: {channel!r}")
    return normalized


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


@dataclass(frozen=True)
class NotificationRow:
    """Immutable snapshot of a notifications row with UTC-aware timestamps."""

    id: int
    user_id: int
    payment_id: int | None
    event_id: str | None
    channel: str
    recipient: str
    message_body: str
    status: str
    retry_count: int
    max_retries: int
    last_error: str | None
    sent_at: datetime | None
    created_at: datetime


class NotificationRepository:
    """Repository for durable notification rows.

    Every method flushes but never commits or rolls back. Duplicate
    ``(event_id, channel)`` inserts are rejected inside a savepoint so a
    failed create never aborts the caller's transaction.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_pending(
        self,
        *,
        event_id: str,
        user_id: int,
        recipient: str,
        message_body: str,
        channel: str,
        payment_id: int | None = None,
        max_retries: int = 3,
    ) -> NotificationRow:
        """Insert a ``PENDING`` notification for one event and channel.

        Raises ``NotificationAlreadyExistsError`` when the ``(event_id,
        channel)`` pair is already present. The existence pre-check is backed
        by a savepoint around the insert so a concurrent duplicate cannot
        invalidate the caller's transaction.
        """

        normalized_channel = normalize_channel(channel)

        existing_id = (
            await self._session.execute(
                select(NotificationModel.id)
                .where(
                    NotificationModel.event_id == event_id,
                    NotificationModel.channel == normalized_channel,
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing_id is not None:
            raise NotificationAlreadyExistsError(
                f"Notification already exists for event {event_id!r} "
                f"and channel {normalized_channel}"
            )

        model = NotificationModel(
            user_id=user_id,
            payment_id=payment_id,
            event_id=event_id,
            channel=normalized_channel,
            recipient=recipient,
            message_body=message_body,
            status=PENDING,
            retry_count=0,
            max_retries=max_retries,
        )

        try:
            async with self._session.begin_nested():
                self._session.add(model)
                await self._session.flush()
        except IntegrityError as exc:
            duplicate_id = (
                await self._session.execute(
                    select(NotificationModel.id)
                    .where(
                        NotificationModel.event_id == event_id,
                        NotificationModel.channel == normalized_channel,
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if duplicate_id is not None:
                raise NotificationAlreadyExistsError(
                    f"Notification already exists for event {event_id!r} "
                    f"and channel {normalized_channel}"
                ) from exc
            raise

        if model.created_at is None:
            await self._session.refresh(model, attribute_names=["created_at"])

        return self._to_row(model)

    async def mark_result(
        self,
        notification_id: int,
        *,
        status: str,
        retry_count: int | None = None,
        last_error: str | None = None,
    ) -> None:
        """Record a delivery result for an existing notification.

        Only ``PENDING``, ``SENT``, and ``UNDELIVERED`` are accepted as result
        statuses; ``FAILED`` raises ``ValueError``. ``sent_at`` is set to the
        current UTC time for ``SENT`` and cleared for any other status.
        """

        normalized_status = status.strip().upper()
        if normalized_status not in _MARKABLE_STATUSES:
            raise ValueError(
                f"mark_result does not accept status {status!r}; expected one "
                f"of {sorted(_MARKABLE_STATUSES)}"
            )
        if retry_count is not None and retry_count < 0:
            raise ValueError("retry_count cannot be negative")

        model = await self._session.get(NotificationModel, notification_id)
        if model is None:
            raise LookupError(f"Notification {notification_id} does not exist")

        model.status = normalized_status
        if retry_count is not None:
            model.retry_count = retry_count
        model.last_error = last_error
        model.sent_at = datetime.now(UTC) if normalized_status == SENT else None

        await self._session.flush()

    async def get_by_event_and_channel(
        self,
        event_id: str,
        channel: str,
    ) -> NotificationRow | None:
        """Return the notification for an event and channel, if it exists."""

        normalized_channel = normalize_channel(channel)
        model = (
            await self._session.execute(
                select(NotificationModel).where(
                    NotificationModel.event_id == event_id,
                    NotificationModel.channel == normalized_channel,
                )
            )
        ).scalar_one_or_none()

        return None if model is None else self._to_row(model)

    async def list_by_payment(self, payment_id: int) -> list[NotificationRow]:
        """Return notifications for a payment ordered by insertion ID."""

        rows = (
            await self._session.execute(
                select(NotificationModel)
                .where(NotificationModel.payment_id == payment_id)
                .order_by(NotificationModel.id)
            )
        ).scalars().all()

        return [self._to_row(row) for row in rows]

    @staticmethod
    def _to_row(model: NotificationModel) -> NotificationRow:
        created_at = _as_utc(model.created_at)
        if created_at is None:
            raise ValueError("Persisted notification is missing created_at")

        return NotificationRow(
            id=model.id,
            user_id=model.user_id,
            payment_id=model.payment_id,
            event_id=model.event_id,
            channel=model.channel,
            recipient=model.recipient,
            message_body=model.message_body,
            status=model.status,
            retry_count=model.retry_count,
            max_retries=model.max_retries,
            last_error=model.last_error,
            sent_at=_as_utc(model.sent_at),
            created_at=created_at,
        )
