# Owner: P4 | audit repository PostgreSQL tests
"""PostgreSQL integration tests for the async audit repository and service."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.models  # noqa: F401 - register all tables, including users, in Base.metadata
from app.core.config import get_settings
from app.core.database import create_engine_from_settings, create_session_factory
from app.modules.audit.contracts import AuditRecord
from app.modules.audit.repository import AuditRepository
from app.modules.audit.service import AuditService


def _record(
    *,
    action: str,
    entity_id: str,
    entity_name: str = "test_entity",
    change_details: str | None = "test audit detail",
) -> AuditRecord:
    return AuditRecord(
        actor_id=None,
        actor_role="SYSTEM",
        action=action,
        entity_name=entity_name,
        entity_id=entity_id,
        change_details=change_details,
        ip_address=None,
        created_at=datetime.now(UTC),
    )


async def _cleanup(
    session_factory: async_sessionmaker[AsyncSession],
    entity_id: str,
) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(
            text("DELETE FROM audit_log WHERE entity_id = :entity_id"),
            {"entity_id": entity_id},
        )


def test_repository_when_valid_record_added_then_persists_row() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        entity_id = uuid.uuid4().hex[:12]
        action = f"TEST_PERSIST_{entity_id}"

        try:
            async with session_factory() as session, session.begin():
                repository = AuditRepository(session)
                saved = await repository.add(
                    _record(action=action, entity_id=entity_id)
                )

                assert saved.created_at.tzinfo is not None
                assert saved.created_at.utcoffset() == timedelta(0)

            async with session_factory() as session:
                repository = AuditRepository(session)
                records = await repository.list_by_entity(
                    "test_entity", entity_id
                )

                assert len(records) == 1
                assert records[0].action == action
                assert records[0].actor_role == "SYSTEM"
                assert records[0].created_at.tzinfo is not None
        finally:
            await _cleanup(session_factory, entity_id)
            await engine.dispose()

    asyncio.run(_run())


def test_list_by_entity_when_multiple_records_then_returns_insertion_order() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        entity_id = uuid.uuid4().hex[:12]

        try:
            async with session_factory() as session, session.begin():
                repository = AuditRepository(session)
                for action in ("FIRST", "SECOND", "THIRD"):
                    await repository.add(
                        _record(action=action, entity_id=entity_id)
                    )

            async with session_factory() as session:
                repository = AuditRepository(session)
                records = await repository.list_by_entity(
                    "test_entity", entity_id
                )

                assert [record.action for record in records] == [
                    "FIRST",
                    "SECOND",
                    "THIRD",
                ]
        finally:
            await _cleanup(session_factory, entity_id)
            await engine.dispose()

    asyncio.run(_run())


def test_add_when_session_rolled_back_then_row_is_gone() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        entity_id = uuid.uuid4().hex[:12]

        try:
            async with session_factory() as session:
                repository = AuditRepository(session)
                await repository.add(
                    _record(
                        action=f"TEST_ROLLBACK_{entity_id}",
                        entity_id=entity_id,
                    )
                )
                await session.rollback()

            async with session_factory() as session:
                repository = AuditRepository(session)
                records = await repository.list_by_entity(
                    "test_entity", entity_id
                )

                assert records == []
        finally:
            await _cleanup(session_factory, entity_id)
            await engine.dispose()

    asyncio.run(_run())


def test_list_by_entity_when_two_entities_then_does_not_mix_records() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        entity_a = uuid.uuid4().hex[:12]
        entity_b = uuid.uuid4().hex[:12]

        try:
            async with session_factory() as session, session.begin():
                repository = AuditRepository(session)
                await repository.add(
                    _record(action="ENTITY_A", entity_id=entity_a)
                )
                await repository.add(
                    _record(action="ENTITY_B", entity_id=entity_b)
                )

            async with session_factory() as session:
                repository = AuditRepository(session)
                records_a = await repository.list_by_entity(
                    "test_entity", entity_a
                )
                records_b = await repository.list_by_entity(
                    "test_entity", entity_b
                )

                assert [record.action for record in records_a] == [
                    "ENTITY_A"
                ]
                assert [record.action for record in records_b] == [
                    "ENTITY_B"
                ]
        finally:
            await _cleanup(session_factory, entity_a)
            await _cleanup(session_factory, entity_b)
            await engine.dispose()

    asyncio.run(_run())


def test_count_by_action_when_records_exist_then_returns_count() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        entity_id = uuid.uuid4().hex[:12]
        action = f"TEST_COUNT_{entity_id}"

        try:
            async with session_factory() as session, session.begin():
                repository = AuditRepository(session)
                await repository.add(
                    _record(action=action, entity_id=entity_id)
                )
                await repository.add(
                    _record(action=action, entity_id=entity_id)
                )
                await repository.add(
                    _record(
                        action=f"TEST_OTHER_{entity_id}",
                        entity_id=entity_id,
                    )
                )

            async with session_factory() as session:
                repository = AuditRepository(session)
                count = await repository.count_by_action(action)

                assert count == 2
        finally:
            await _cleanup(session_factory, entity_id)
            await engine.dispose()

    asyncio.run(_run())


def test_service_when_wallet_style_call_then_persists_record() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        entity_id = uuid.uuid4().hex[:12]

        try:
            async with session_factory() as session, session.begin():
                service = AuditService(AuditRepository(session))
                saved = await service.record(
                    actor_id=None,
                    actor_role="SYSTEM",
                    action="WALLET_TOPUP",
                    entity_name="wallet",
                    entity_id=entity_id,
                    change_details=(
                        "source=SIMULATED_CARD amount=10.00 ref=TOP-1"
                    ),
                )

                assert saved.created_at.tzinfo is not None

            async with session_factory() as session:
                repository = AuditRepository(session)
                records = await repository.list_by_entity(
                    "wallet", entity_id
                )

                assert len(records) == 1
                assert records[0].action == "WALLET_TOPUP"
                assert records[0].change_details == (
                    "source=SIMULATED_CARD amount=10.00 ref=TOP-1"
                )
        finally:
            await _cleanup(session_factory, entity_id)
            await engine.dispose()

    asyncio.run(_run())
