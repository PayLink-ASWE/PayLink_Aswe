# Owner: P4 | Observer wiring PostgreSQL integration tests
"""Real PostgreSQL tests verifying Observer wiring through app.main lifespan."""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import text

import app.models
from app.core.config import get_settings
from app.core.database import (
    create_engine_from_settings,
    create_session_factory,
)
from app.core.event_bus import (
    InProcessEventBus,
    PaymentCompleted,
    PaymentPending,
    get_shared_event_bus,
    reset_shared_event_bus,
)
from app.core.money import Money
from app.core.security import create_access_token
from app.main import app
from app.modules.accounts.contracts import RegisterCustomerInput
from app.modules.accounts.repository import SqlAlchemyAccountsRepository
from app.modules.accounts.service import AccountsService
from app.modules.payments.router import get_event_bus, get_payment_service
from app.modules.wallet.contracts import TopUpSource
from app.modules.wallet.repository import SqlAlchemyWalletRepository
from app.modules.wallet.service import WalletService

_PG_ENV_NAMES = (
    "POSTGRES_HOST",
    "POSTGRES_DB",
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
)
_PG_CONFIGURED = bool(os.environ.get("DATABASE_URL")) or all(
    os.environ.get(name) for name in _PG_ENV_NAMES
)

pytestmark = pytest.mark.skipif(
    not _PG_CONFIGURED,
    reason="PostgreSQL environment (POSTGRES_* or DATABASE_URL) is not configured",
)


def _fake_phone() -> str:
    digits = int(uuid.uuid4().hex[:8], 16) % 100_000_000
    return f"010{digits:08d}"


async def _setup_customer_and_payment(
    *,
    with_payment: bool = False,
) -> dict[str, Any]:
    engine = create_engine_from_settings(get_settings())
    session_factory = create_session_factory(engine)
    suffix = uuid.uuid4().hex[:10]
    phone = _fake_phone()
    email = f"obs-{suffix}@example.invalid"

    biller_id: int | None = None
    service_id: int | None = None
    payment_ref: str | None = None

    try:
        async with session_factory() as session, session.begin():
            wallet_service = WalletService(SqlAlchemyWalletRepository(session))
            accounts_service = AccountsService(
                SqlAlchemyAccountsRepository(session),
                wallet_port=wallet_service,
            )
            profile = await accounts_service.register_customer(
                RegisterCustomerInput(
                    full_name="Observer Test Customer",
                    phone_number=phone,
                    email=email,
                    password=f"Pwd-{suffix}!",
                )
            )
            wallet = await wallet_service.get_wallet_by_user_id(profile.user_id)
            await wallet_service.top_up(
                wallet_id=wallet.wallet_id,
                amount=Money(Decimal("500.00")),
                reference_id=f"OBS-TOPUP-{suffix}",
                source=TopUpSource.SIMULATED_CARD,
            )

            if with_payment:
                biller_code = f"OBSBILLER{suffix}".upper()[:50]
                service_code = f"OBSSVC{suffix}".upper()[:50]
                biller_id = int(
                    (
                        await session.execute(
                            text(
                                "INSERT INTO billers (biller_code, name, category, protocol, status) "
                                "VALUES (:code, :name, 'ELECTRICITY', 'REST_JSON', 'ACTIVE') "
                                "RETURNING id"
                            ),
                            {"code": biller_code, "name": f"Observer Biller {suffix}"},
                        )
                    ).scalar_one()
                )
                service_id = int(
                    (
                        await session.execute(
                            text(
                                "INSERT INTO biller_services "
                                "(biller_id, service_code, service_name, min_amount, max_amount, "
                                "required_fields_spec, status) "
                                "VALUES (:biller_id, :code, :name, 5.00, 10000.00, '[]', 'ACTIVE') "
                                "RETURNING id"
                            ),
                            {
                                "biller_id": biller_id,
                                "code": service_code,
                                "name": f"Observer Service {suffix}",
                            },
                        )
                    ).scalar_one()
                )
                payment_ref = f"PAY-OBS-{suffix}"
                await session.execute(
                    text(
                        "INSERT INTO payments "
                        "(payment_reference, idempotency_key, wallet_id, biller_id, service_id, "
                        "customer_account_number, bill_amount, service_fee, agent_commission, "
                        "total_amount, currency, current_state, retry_count) "
                        "VALUES (:ref, :idem, :wallet_id, :biller_id, :service_id, "
                        "'12345678', 50.00, 2.50, 0.00, 52.50, 'EGP', 'Completed', 0)"
                    ),
                    {
                        "ref": payment_ref,
                        "idem": f"obs-idem-{suffix}",
                        "wallet_id": wallet.wallet_id,
                        "biller_id": biller_id,
                        "service_id": service_id,
                    },
                )

        return {
            "user_id": profile.user_id,
            "wallet_id": wallet.wallet_id,
            "phone": phone,
            "email": email,
            "biller_id": biller_id,
            "service_id": service_id,
            "payment_ref": payment_ref,
        }
    finally:
        await engine.dispose()


async def _cleanup_fixture_data(
    fixture: dict[str, Any] | None,
    *,
    extra_event_ids: tuple[str, ...] = (),
) -> None:
    engine = create_engine_from_settings(get_settings())
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as session, session.begin():
            for event_id in extra_event_ids:
                await session.execute(
                    text("DELETE FROM notifications WHERE event_id = :event_id"),
                    {"event_id": event_id},
                )
            if fixture is None:
                return

            user_id = fixture["user_id"]
            wallet_id = fixture["wallet_id"]
            biller_id = fixture["biller_id"]
            service_id = fixture["service_id"]

            await session.execute(
                text("DELETE FROM notifications WHERE user_id = :user_id"),
                {"user_id": user_id},
            )
            await session.execute(
                text("DELETE FROM audit_log WHERE actor_id = :user_id"),
                {"user_id": user_id},
            )
            await session.execute(
                text(
                    "DELETE FROM payment_state_history WHERE payment_id IN "
                    "(SELECT id FROM payments WHERE wallet_id = :wallet_id)"
                ),
                {"wallet_id": wallet_id},
            )
            await session.execute(
                text("DELETE FROM ledger_entries WHERE wallet_id = :wallet_id"),
                {"wallet_id": wallet_id},
            )
            await session.execute(
                text("DELETE FROM payments WHERE wallet_id = :wallet_id"),
                {"wallet_id": wallet_id},
            )
            await session.execute(
                text("DELETE FROM wallets WHERE id = :wallet_id"),
                {"wallet_id": wallet_id},
            )
            await session.execute(
                text("DELETE FROM customers WHERE id = :user_id"),
                {"user_id": user_id},
            )
            await session.execute(
                text("DELETE FROM users WHERE id = :user_id"),
                {"user_id": user_id},
            )
            if service_id is not None:
                await session.execute(
                    text("DELETE FROM biller_services WHERE id = :service_id"),
                    {"service_id": service_id},
                )
            if biller_id is not None:
                await session.execute(
                    text("DELETE FROM billers WHERE id = :biller_id"),
                    {"biller_id": biller_id},
                )
    finally:
        await engine.dispose()


async def _fetch_notifications_by_event(event_id: str) -> list[dict[str, Any]]:
    engine = create_engine_from_settings(get_settings())
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT event_id, user_id, payment_id, channel, recipient, "
                        "message_body, status, retry_count, last_error, sent_at "
                        "FROM notifications WHERE event_id = :event_id ORDER BY id"
                    ),
                    {"event_id": event_id},
                )
            ).mappings().all()
            return [dict(row) for row in rows]
    finally:
        await engine.dispose()


async def _fetch_payment_state(payment_reference: str) -> str:
    engine = create_engine_from_settings(get_settings())
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as session:
            state = (
                await session.execute(
                    text(
                        "SELECT current_state FROM payments WHERE payment_reference = :ref"
                    ),
                    {"ref": payment_reference},
                )
            ).scalar_one()
            return str(state)
    finally:
        await engine.dispose()


def _auth_headers(user_id: int) -> dict[str, str]:
    token = create_access_token(user_id=user_id, role="CUSTOMER")
    return {"Authorization": f"Bearer {token}"}


def test_shared_event_bus_when_two_requests_run_then_same_bus_is_injected() -> None:
    fixture = asyncio.run(_setup_customer_and_payment())
    reset_shared_event_bus()
    seen_buses: list[InProcessEventBus] = []

    try:
        with TestClient(app) as client:
            assert app.dependency_overrides.get(get_event_bus) is get_shared_event_bus

            # Lifespan installs the shared event bus override for every payment
            # dependency. Capture it through a lightweight DI spy instead of
            # constructing the real PaymentService, which would import
            # payments.service into the pytest process and break the P3 import
            # boundary guard test.

            class _BusSpy:
                def __init__(self, event_bus: InProcessEventBus) -> None:
                    seen_buses.append(event_bus)

                async def list_payments_for_wallet(self, *_args, **_kwargs):
                    return []

            def _bus_spy(
                event_bus: InProcessEventBus = Depends(get_event_bus),  # noqa: B008
            ) -> _BusSpy:
                return _BusSpy(event_bus)

            app.dependency_overrides[get_payment_service] = _bus_spy

            r1 = client.get(
                "/api/v1/payments",
                headers=_auth_headers(fixture["user_id"]),
            )
            r2 = client.get(
                "/api/v1/payments",
                headers=_auth_headers(fixture["user_id"]),
            )
            assert r1.status_code == 200
            assert r2.status_code == 200
            assert len(seen_buses) == 2
            assert seen_buses[0] is seen_buses[1]
            assert seen_buses[0] is app.state.event_bus
    finally:
        app.dependency_overrides.clear()
        reset_shared_event_bus()
        asyncio.run(_cleanup_fixture_data(fixture))


def test_payment_completed_when_published_through_app_then_persists_two_sent_notifications() -> None:
    fixture = asyncio.run(_setup_customer_and_payment(with_payment=True))
    reset_shared_event_bus()
    event_id = f"evt-sent-{uuid.uuid4().hex}"
    payment_ref = fixture["payment_ref"]
    try:
        with TestClient(app) as client:
            event = PaymentCompleted(
                event_id=event_id,
                payment_ref=payment_ref,
                user_id=str(fixture["user_id"]),
                occurred_at=datetime.now(UTC),
                amount=Decimal("52.50"),
            )
            client.portal.call(app.state.event_bus.publish, event)
            client.portal.call(app.state.notification_consumer.drain)

        rows = asyncio.run(_fetch_notifications_by_event(event_id))
        assert len(rows) == 2
        by_channel = {row["channel"]: row for row in rows}
        assert set(by_channel) == {"SMS", "PUSH"}

        sms_row = by_channel["SMS"]
        push_row = by_channel["PUSH"]
        assert sms_row["status"] == "SENT"
        assert sms_row["retry_count"] == 0
        assert sms_row["last_error"] is None
        assert sms_row["sent_at"] is not None
        assert sms_row["recipient"] == fixture["phone"]
        assert payment_ref in sms_row["message_body"]

        assert push_row["status"] == "SENT"
        assert push_row["retry_count"] == 0
        assert push_row["last_error"] is None
        assert push_row["sent_at"] is not None
        assert push_row["recipient"] == fixture["email"]
        assert payment_ref in push_row["message_body"]
    finally:
        app.dependency_overrides.clear()
        reset_shared_event_bus()
        asyncio.run(_cleanup_fixture_data(fixture, extra_event_ids=(event_id,)))


def test_payment_completed_when_sms_provider_down_then_sms_undelivered_push_sent_payment_unchanged() -> None:
    fixture = asyncio.run(_setup_customer_and_payment(with_payment=True))
    reset_shared_event_bus()
    event_id = f"evt-down-{uuid.uuid4().hex}"
    payment_ref = fixture["payment_ref"]
    try:
        with TestClient(app) as client:
            app.state.sms_provider.fail_next(10)
            event = PaymentCompleted(
                event_id=event_id,
                payment_ref=payment_ref,
                user_id=str(fixture["user_id"]),
                occurred_at=datetime.now(UTC),
                amount=Decimal("52.50"),
            )
            client.portal.call(app.state.event_bus.publish, event)
            client.portal.call(app.state.notification_consumer.drain)

        assert asyncio.run(_fetch_payment_state(payment_ref)) == "Completed"

        rows = asyncio.run(_fetch_notifications_by_event(event_id))
        assert len(rows) == 2
        by_channel = {row["channel"]: row for row in rows}

        sms_row = by_channel["SMS"]
        push_row = by_channel["PUSH"]
        assert sms_row["status"] == "UNDELIVERED"
        assert sms_row["retry_count"] == 3
        assert sms_row["last_error"] == "SMS provider failed"
        assert sms_row["sent_at"] is None
        assert sms_row["recipient"] == fixture["phone"]

        assert push_row["status"] == "SENT"
        assert push_row["retry_count"] == 0
        assert push_row["last_error"] is None
        assert push_row["sent_at"] is not None
        assert push_row["recipient"] == fixture["email"]
    finally:
        app.dependency_overrides.clear()
        reset_shared_event_bus()
        asyncio.run(_cleanup_fixture_data(fixture, extra_event_ids=(event_id,)))


def test_duplicate_event_id_when_published_twice_then_no_extra_rows_persisted() -> None:
    fixture = asyncio.run(_setup_customer_and_payment())
    reset_shared_event_bus()
    event_id = f"evt-dup-{uuid.uuid4().hex}"
    pending_event_id = f"evt-pend-{uuid.uuid4().hex}"
    try:
        with TestClient(app) as client:
            event = PaymentCompleted(
                event_id=event_id,
                payment_ref=f"PAY-DUP-{uuid.uuid4().hex[:8]}",
                user_id=str(fixture["user_id"]),
                occurred_at=datetime.now(UTC),
                amount=Decimal("52.50"),
            )
            pending_event = PaymentPending(
                event_id=pending_event_id,
                payment_ref=f"PAY-PEND-{uuid.uuid4().hex[:8]}",
                user_id=str(fixture["user_id"]),
                occurred_at=datetime.now(UTC),
                amount=Decimal("52.50"),
            )
            client.portal.call(app.state.event_bus.publish, pending_event)
            client.portal.call(app.state.event_bus.publish, event)
            client.portal.call(app.state.notification_consumer.drain)
            client.portal.call(app.state.event_bus.publish, event)
            client.portal.call(app.state.notification_consumer.drain)

            assert app.state.notification_consumer.failures == []
            assert app.state.event_bus.dead_letters == []
            assert len(app.state.sms_provider.calls) == 1
            assert len(app.state.push_provider.calls) == 1

        rows = asyncio.run(_fetch_notifications_by_event(event_id))
        assert len(rows) == 2
        assert {row["channel"] for row in rows} == {"SMS", "PUSH"}
        assert asyncio.run(_fetch_notifications_by_event(pending_event_id)) == []
    finally:
        app.dependency_overrides.clear()
        reset_shared_event_bus()
        asyncio.run(
            _cleanup_fixture_data(
                fixture, extra_event_ids=(event_id, pending_event_id)
            )
        )


def test_recipient_lookup_failure_when_user_missing_then_no_exception_to_publisher_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    reset_shared_event_bus()
    event_id = f"evt-missing-user-{uuid.uuid4().hex}"
    try:
        with caplog.at_level(logging.ERROR), TestClient(app) as client:
            event = PaymentCompleted(
                event_id=event_id,
                payment_ref=f"PAY-MISS-{uuid.uuid4().hex[:8]}",
                user_id="999999999",
                occurred_at=datetime.now(UTC),
                amount=Decimal("52.50"),
            )
            client.portal.call(app.state.event_bus.publish, event)
            client.portal.call(app.state.notification_consumer.drain)

            assert app.state.event_bus.dead_letters == []
            failures = app.state.notification_consumer.failures
            assert len(failures) == 1
            assert failures[0].event_id == event_id
            assert failures[0].channel == "recipient"
            assert any(
                "recipient lookup failed" in record.getMessage().lower()
                for record in caplog.records
            )

        rows = asyncio.run(_fetch_notifications_by_event(event_id))
        assert rows == []
    finally:
        app.dependency_overrides.clear()
        reset_shared_event_bus()
        asyncio.run(_cleanup_fixture_data(None, extra_event_ids=(event_id,)))
