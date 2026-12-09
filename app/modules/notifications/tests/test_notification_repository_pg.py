# Owner: P4 | notifications repository PostgreSQL tests
"""PostgreSQL integration tests for the async notification repository."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.models  # noqa: F401 - register all tables, including users, in Base.metadata
from app.core.config import get_settings
from app.core.database import create_engine_from_settings, create_session_factory
from app.modules.notifications.repository import (
    NotificationAlreadyExistsError,
    NotificationRepository,
    normalize_channel,
)

FAKE_RECIPIENT = "+10000000000"
FAKE_MESSAGE = "Your payment was completed."


@dataclass(frozen=True)
class _PaymentFixture:
    """Minimal committed payment chain used to exercise the payment FK."""

    payment_id: int
    wallet_id: int
    biller_id: int
    service_id: int


def _suffix() -> str:
    return str(uuid.uuid4().int)[:10]


async def _create_user(session: AsyncSession) -> int:
    suffix = _suffix()
    result = await session.execute(
        text(
            "INSERT INTO users "
            "(phone_number, email, password_hash, full_name, role) "
            "VALUES (:phone_number, :email, :password_hash, :full_name, "
            "'CUSTOMER') "
            "RETURNING id"
        ),
        {
            "phone_number": f"+1999{suffix}",
            "email": f"test-{suffix}@example.invalid",
            "password_hash": "fake-password-hash",
            "full_name": "Test Notification User",
        },
    )
    return int(result.scalar_one())


async def _create_payment(
    session: AsyncSession,
    user_id: int,
) -> _PaymentFixture:
    suffix = _suffix()
    biller_id = int(
        (
            await session.execute(
                text(
                    "INSERT INTO billers "
                    "(biller_code, name, category, protocol) "
                    "VALUES (:biller_code, :name, 'ELECTRICITY', 'REST_JSON') "
                    "RETURNING id"
                ),
                {
                    "biller_code": f"TESTBILLER-{suffix}",
                    "name": "Fake Test Biller",
                },
            )
        ).scalar_one()
    )
    service_id = int(
        (
            await session.execute(
                text(
                    "INSERT INTO biller_services "
                    "(biller_id, service_code, service_name, min_amount, "
                    "max_amount, required_fields_spec) "
                    "VALUES (:biller_id, :service_code, :service_name, 5.00, "
                    "10000.00, '{}') "
                    "RETURNING id"
                ),
                {
                    "biller_id": biller_id,
                    "service_code": f"SVC-{suffix}",
                    "service_name": "Fake Test Service",
                },
            )
        ).scalar_one()
    )
    wallet_id = int(
        (
            await session.execute(
                text("INSERT INTO wallets (user_id) VALUES (:user_id) RETURNING id"),
                {"user_id": user_id},
            )
        ).scalar_one()
    )
    payment_id = int(
        (
            await session.execute(
                text(
                    "INSERT INTO payments "
                    "(payment_reference, idempotency_key, wallet_id, biller_id, "
                    "service_id, customer_account_number, bill_amount, "
                    "service_fee, total_amount) "
                    "VALUES (:payment_reference, :idempotency_key, :wallet_id, "
                    ":biller_id, :service_id, :customer_account_number, 10.00, "
                    "0.00, 10.00) "
                    "RETURNING id"
                ),
                {
                    "payment_reference": f"PAY-{suffix}",
                    "idempotency_key": f"IDEM-{suffix}",
                    "wallet_id": wallet_id,
                    "biller_id": biller_id,
                    "service_id": service_id,
                    "customer_account_number": f"ACCT-{suffix}",
                },
            )
        ).scalar_one()
    )
    return _PaymentFixture(
        payment_id=payment_id,
        wallet_id=wallet_id,
        biller_id=biller_id,
        service_id=service_id,
    )


async def _cleanup(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    user_id: int,
    payment: _PaymentFixture | None = None,
) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(
            text("DELETE FROM notifications WHERE user_id = :user_id"),
            {"user_id": user_id},
        )
        if payment is not None:
            await session.execute(
                text("DELETE FROM payments WHERE id = :payment_id"),
                {"payment_id": payment.payment_id},
            )
            await session.execute(
                text("DELETE FROM wallets WHERE id = :wallet_id"),
                {"wallet_id": payment.wallet_id},
            )
            await session.execute(
                text("DELETE FROM biller_services WHERE id = :service_id"),
                {"service_id": payment.service_id},
            )
            await session.execute(
                text("DELETE FROM billers WHERE id = :biller_id"),
                {"biller_id": payment.biller_id},
            )
        await session.execute(
            text("DELETE FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        )


def test_normalize_channel_when_worker_lowercase_then_returns_table_value() -> None:
    assert normalize_channel("sms") == "SMS"
    assert normalize_channel("push") == "PUSH"
    assert normalize_channel(" SMS ") == "SMS"


def test_normalize_channel_when_unknown_then_raises_value_error() -> None:
    with pytest.raises(ValueError):
        normalize_channel("carrier-pigeon")


def test_create_pending_when_new_pair_then_persists_pending_row() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            event_id = f"evt-{uuid.uuid4().hex}"
            async with session_factory() as session, session.begin():
                repository = NotificationRepository(session)
                row = await repository.create_pending(
                    event_id=event_id,
                    user_id=user_id,
                    recipient=FAKE_RECIPIENT,
                    message_body=FAKE_MESSAGE,
                    channel="sms",
                )

                assert row.status == "PENDING"
                assert row.channel == "SMS"
                assert row.event_id == event_id
                assert row.retry_count == 0
                assert row.last_error is None
                assert row.sent_at is None
                assert row.created_at.tzinfo is not None

            async with session_factory() as session:
                repository = NotificationRepository(session)
                fetched = await repository.get_by_event_and_channel(
                    event_id, "sms"
                )

                assert fetched is not None
                assert fetched.id == row.id
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id=user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_create_pending_when_duplicate_pair_then_raises_and_session_usable() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            event_id = f"evt-{uuid.uuid4().hex}"
            async with session_factory() as session, session.begin():
                repository = NotificationRepository(session)
                await repository.create_pending(
                    event_id=event_id,
                    user_id=user_id,
                    recipient=FAKE_RECIPIENT,
                    message_body=FAKE_MESSAGE,
                    channel="sms",
                )

                with pytest.raises(NotificationAlreadyExistsError):
                    await repository.create_pending(
                        event_id=event_id,
                        user_id=user_id,
                        recipient=FAKE_RECIPIENT,
                        message_body=FAKE_MESSAGE,
                        channel="SMS",
                    )

                # The caller transaction is still usable after the duplicate.
                still_there = await repository.get_by_event_and_channel(
                    event_id, "sms"
                )
                assert still_there is not None

                other_channel = await repository.create_pending(
                    event_id=event_id,
                    user_id=user_id,
                    recipient="fake-push-token",
                    message_body=FAKE_MESSAGE,
                    channel="push",
                )
                assert other_channel.channel == "PUSH"
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id=user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_create_pending_when_same_event_on_other_channel_then_allowed() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            event_id = f"evt-{uuid.uuid4().hex}"
            async with session_factory() as session, session.begin():
                repository = NotificationRepository(session)
                sms = await repository.create_pending(
                    event_id=event_id,
                    user_id=user_id,
                    recipient=FAKE_RECIPIENT,
                    message_body=FAKE_MESSAGE,
                    channel="sms",
                )
                push = await repository.create_pending(
                    event_id=event_id,
                    user_id=user_id,
                    recipient="fake-push-token",
                    message_body=FAKE_MESSAGE,
                    channel="push",
                )

                assert sms.id != push.id
                assert sms.channel == "SMS"
                assert push.channel == "PUSH"
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id=user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_mark_result_when_sent_then_sets_sent_at() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            event_id = f"evt-{uuid.uuid4().hex}"
            async with session_factory() as session, session.begin():
                repository = NotificationRepository(session)
                row = await repository.create_pending(
                    event_id=event_id,
                    user_id=user_id,
                    recipient=FAKE_RECIPIENT,
                    message_body=FAKE_MESSAGE,
                    channel="sms",
                )

                await repository.mark_result(row.id, status="SENT")

                updated = await repository.get_by_event_and_channel(
                    event_id, "sms"
                )
                assert updated is not None
                assert updated.status == "SENT"
                assert updated.sent_at is not None
                assert updated.sent_at.tzinfo is not None
                assert updated.last_error is None
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id=user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_mark_result_when_undelivered_then_sets_retry_and_error_without_sent_at() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            event_id = f"evt-{uuid.uuid4().hex}"
            async with session_factory() as session, session.begin():
                repository = NotificationRepository(session)
                row = await repository.create_pending(
                    event_id=event_id,
                    user_id=user_id,
                    recipient=FAKE_RECIPIENT,
                    message_body=FAKE_MESSAGE,
                    channel="sms",
                )

                await repository.mark_result(
                    row.id,
                    status="UNDELIVERED",
                    retry_count=3,
                    last_error="fake provider timeout",
                )

                updated = await repository.get_by_event_and_channel(
                    event_id, "sms"
                )
                assert updated is not None
                assert updated.status == "UNDELIVERED"
                assert updated.retry_count == 3
                assert updated.last_error == "fake provider timeout"
                assert updated.sent_at is None
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id=user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_mark_result_when_failed_status_then_raises_value_error() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            event_id = f"evt-{uuid.uuid4().hex}"
            async with session_factory() as session, session.begin():
                repository = NotificationRepository(session)
                row = await repository.create_pending(
                    event_id=event_id,
                    user_id=user_id,
                    recipient=FAKE_RECIPIENT,
                    message_body=FAKE_MESSAGE,
                    channel="sms",
                )

                with pytest.raises(ValueError):
                    await repository.mark_result(row.id, status="FAILED")

                unchanged = await repository.get_by_event_and_channel(
                    event_id, "sms"
                )
                assert unchanged is not None
                assert unchanged.status == "PENDING"
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id=user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_create_pending_when_session_rolled_back_then_row_is_gone() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            event_id = f"evt-{uuid.uuid4().hex}"
            async with session_factory() as session:
                repository = NotificationRepository(session)
                await repository.create_pending(
                    event_id=event_id,
                    user_id=user_id,
                    recipient=FAKE_RECIPIENT,
                    message_body=FAKE_MESSAGE,
                    channel="sms",
                )
                await session.rollback()

            async with session_factory() as session:
                repository = NotificationRepository(session)
                fetched = await repository.get_by_event_and_channel(
                    event_id, "sms"
                )
                assert fetched is None
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id=user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_create_pending_when_unknown_channel_then_raises_value_error() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            event_id = f"evt-{uuid.uuid4().hex}"
            async with session_factory() as session, session.begin():
                repository = NotificationRepository(session)
                with pytest.raises(ValueError):
                    await repository.create_pending(
                        event_id=event_id,
                        user_id=user_id,
                        recipient=FAKE_RECIPIENT,
                        message_body=FAKE_MESSAGE,
                        channel="carrier-pigeon",
                    )

                assert (
                    await repository.get_by_event_and_channel(
                        event_id, "sms"
                    )
                    is None
                )
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id=user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_list_by_payment_when_rows_exist_then_returns_insertion_order() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None
        payment: _PaymentFixture | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)
                payment = await _create_payment(session, user_id)

            event_id = f"evt-{uuid.uuid4().hex}"
            async with session_factory() as session, session.begin():
                repository = NotificationRepository(session)
                await repository.create_pending(
                    event_id=event_id,
                    user_id=user_id,
                    payment_id=payment.payment_id,
                    recipient=FAKE_RECIPIENT,
                    message_body="first",
                    channel="sms",
                )
                await repository.create_pending(
                    event_id=event_id,
                    user_id=user_id,
                    payment_id=payment.payment_id,
                    recipient="fake-push-token",
                    message_body="second",
                    channel="push",
                )

            async with session_factory() as session:
                repository = NotificationRepository(session)
                rows = await repository.list_by_payment(payment.payment_id)

                assert [row.channel for row in rows] == ["SMS", "PUSH"]
                assert [row.message_body for row in rows] == ["first", "second"]
        finally:
            if user_id is not None:
                await _cleanup(
                    session_factory,
                    user_id=user_id,
                    payment=payment,
                )
            await engine.dispose()

    asyncio.run(_run())


def test_create_pending_when_user_missing_then_raises_integrity_error_and_session_usable() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)
                missing_user_id = int(
                    (
                        await session.execute(
                            text(
                                "SELECT COALESCE(MAX(id), 0) + 1000000 "
                                "FROM users"
                            )
                        )
                    ).scalar_one()
                )

            event_id = f"evt-{uuid.uuid4().hex}"
            async with session_factory() as session, session.begin():
                repository = NotificationRepository(session)

                with pytest.raises(IntegrityError):
                    await repository.create_pending(
                        event_id=event_id,
                        user_id=missing_user_id,
                        recipient=FAKE_RECIPIENT,
                        message_body=FAKE_MESSAGE,
                        channel="sms",
                    )

                # The savepoint rollback keeps the caller transaction usable.
                row = await repository.create_pending(
                    event_id=event_id,
                    user_id=user_id,
                    recipient=FAKE_RECIPIENT,
                    message_body=FAKE_MESSAGE,
                    channel="sms",
                )
                assert row.user_id == user_id
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id=user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_create_pending_when_max_retries_negative_then_raises_integrity_error() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            event_id = f"evt-{uuid.uuid4().hex}"
            async with session_factory() as session, session.begin():
                repository = NotificationRepository(session)

                with pytest.raises(IntegrityError):
                    await repository.create_pending(
                        event_id=event_id,
                        user_id=user_id,
                        recipient=FAKE_RECIPIENT,
                        message_body=FAKE_MESSAGE,
                        channel="sms",
                        max_retries=-1,
                    )
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id=user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_mark_result_when_retry_count_negative_then_raises_value_error_and_row_unchanged() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            event_id = f"evt-{uuid.uuid4().hex}"
            async with session_factory() as session, session.begin():
                repository = NotificationRepository(session)
                row = await repository.create_pending(
                    event_id=event_id,
                    user_id=user_id,
                    recipient=FAKE_RECIPIENT,
                    message_body=FAKE_MESSAGE,
                    channel="sms",
                )

                with pytest.raises(ValueError):
                    await repository.mark_result(
                        row.id,
                        status="UNDELIVERED",
                        retry_count=-1,
                        last_error="should not be stored",
                    )

                unchanged = await repository.get_by_event_and_channel(
                    event_id, "sms"
                )
                assert unchanged is not None
                assert unchanged.status == "PENDING"
                assert unchanged.retry_count == 0
                assert unchanged.last_error is None
                assert unchanged.sent_at is None
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id=user_id)
            await engine.dispose()

    asyncio.run(_run())
