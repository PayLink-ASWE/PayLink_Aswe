# Owner: P4 | reconciliation repository PostgreSQL tests
"""PostgreSQL integration tests for the async reconciliation repository."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.models  # noqa: F401 - register all tables, including users, in Base.metadata
from app.core.config import get_settings
from app.core.database import create_engine_from_settings, create_session_factory
from app.modules.reconciliation.importer import RowError, SettlementRow
from app.modules.reconciliation.matcher import (
    MatchCategory,
    PaymentSnapshot,
    ReconciliationItem,
)
from app.modules.reconciliation.repository import ReconciliationRepository

DEFAULT_SETTLED_AT = datetime(2026, 1, 10, 10, tzinfo=UTC)


def _suffix() -> str:
    return str(uuid.uuid4().int)[:10]


async def _create_user(session: AsyncSession) -> int:
    suffix = _suffix()
    result = await session.execute(
        text(
            "INSERT INTO users "
            "(phone_number, email, password_hash, full_name, role) "
            "VALUES (:phone_number, :email, :password_hash, :full_name, "
            "'ADMIN') "
            "RETURNING id"
        ),
        {
            "phone_number": f"+1999{suffix}",
            "email": f"recon-{suffix}@example.invalid",
            "password_hash": "fake-password-hash",
            "full_name": "Test Reconciliation User",
        },
    )
    return int(result.scalar_one())


async def _cleanup(
    session_factory: async_sessionmaker[AsyncSession],
    user_id: int,
) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(
            text(
                "DELETE FROM reconciliation_items WHERE run_id IN "
                "(SELECT id FROM reconciliation_runs WHERE uploaded_by = :user_id)"
            ),
            {"user_id": user_id},
        )
        await session.execute(
            text(
                "DELETE FROM reconciliation_runs WHERE uploaded_by = :user_id"
            ),
            {"user_id": user_id},
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        )


def _settlement(
    *,
    payment_ref: str = "pay-1",
    biller_code: str = "BILLER-1",
    biller_reference: str = "BR-1",
    amount: Decimal = Decimal("10.10"),
    status: Literal["SUCCESS", "FAILED"] = "SUCCESS",
    settled_at: datetime = DEFAULT_SETTLED_AT,
) -> SettlementRow:
    return SettlementRow(
        payment_ref=payment_ref,
        biller_code=biller_code,
        biller_reference=biller_reference,
        amount=amount,
        status=status,
        settled_at=settled_at,
    )


def _payment(
    *,
    payment_ref: str = "pay-1",
    amount: Decimal = Decimal("10.10"),
    state: str = "Completed",
    provider_reference: str | None = None,
) -> PaymentSnapshot:
    return PaymentSnapshot(
        payment_ref=payment_ref,
        amount=amount,
        state=state,
        provider_reference=provider_reference,
    )


def test_create_run_and_add_items_when_valid_then_persists_decimals_and_utc_datetimes() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            errors = [
                RowError(2, "invalid amount: abc"),
                RowError(4, "unknown status: PENDING"),
            ]
            async with session_factory() as session, session.begin():
                repository = ReconciliationRepository(session)
                run = await repository.create_run(
                    file_name="settlement.csv",
                    uploaded_by=user_id,
                    row_count=4,
                    errors=errors,
                )

                assert run.file_name == "settlement.csv"
                assert run.uploaded_by == user_id
                assert run.row_count == 4
                assert run.error_count == 2
                assert run.row_errors == (
                    '[{"line_number":2,"reason":"invalid amount: abc"},'
                    '{"line_number":4,"reason":"unknown status: PENDING"}]'
                )
                assert run.created_at.tzinfo is not None
                assert run.created_at.utcoffset() == timedelta(0)

                count = await repository.add_items(
                    run.id,
                    [
                        ReconciliationItem(
                            category=MatchCategory.MATCHED,
                            payment_ref="pay-1",
                            settlement=_settlement(),
                            payment=_payment(),
                            note="",
                        ),
                        ReconciliationItem(
                            category=MatchCategory.MISSING_AT_BILLER,
                            payment_ref="pay-2",
                            settlement=None,
                            payment=_payment(
                                payment_ref="pay-2",
                                amount=Decimal("20.00"),
                            ),
                            note="no settlement row from biller",
                        ),
                    ],
                )

                assert count == 2
                items = await repository.list_items(run.id)
                assert len(items) == 2
                assert isinstance(items[0].settlement_amount, Decimal)
                assert items[0].settlement_amount == Decimal("10.10")
                assert items[0].paylink_amount == Decimal("10.10")
                assert items[1].settlement_amount is None
                assert items[1].paylink_amount == Decimal("20.00")
                assert items[0].created_at.tzinfo is not None
                assert items[0].created_at.utcoffset() == timedelta(0)
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_get_run_when_exists_then_returns_row_and_when_missing_returns_none() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            async with session_factory() as session, session.begin():
                repository = ReconciliationRepository(session)
                run = await repository.create_run(
                    file_name="settlement.csv",
                    uploaded_by=user_id,
                    row_count=0,
                    errors=[],
                )

                fetched = await repository.get_run(run.id)
                assert fetched == run
                assert await repository.get_run(run.id + 1_000_000) is None
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_count_by_category_when_items_exist_then_includes_zero_counts() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            async with session_factory() as session, session.begin():
                repository = ReconciliationRepository(session)
                run = await repository.create_run(
                    file_name="settlement.csv",
                    uploaded_by=user_id,
                    row_count=2,
                    errors=[],
                )
                await repository.add_items(
                    run.id,
                    [
                        ReconciliationItem(
                            category=MatchCategory.MATCHED,
                            payment_ref="pay-1",
                            settlement=_settlement(),
                            payment=_payment(),
                            note="",
                        ),
                        ReconciliationItem(
                            category=MatchCategory.AMOUNT_MISMATCH,
                            payment_ref="pay-2",
                            settlement=_settlement(
                                payment_ref="pay-2",
                                amount=Decimal("11.00"),
                            ),
                            payment=_payment(
                                payment_ref="pay-2",
                                amount=Decimal("12.00"),
                            ),
                            note="amounts differ",
                        ),
                    ],
                )

                counts = await repository.count_by_category(run.id)

                assert set(counts) == set(MatchCategory)
                assert counts[MatchCategory.MATCHED] == 1
                assert counts[MatchCategory.AMOUNT_MISMATCH] == 1
                assert counts[MatchCategory.MISSING_AT_BILLER] == 0
                assert counts[MatchCategory.MISSING_AT_PAYLINK] == 0
                assert counts[MatchCategory.STATUS_MISMATCH] == 0
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_list_items_when_filtered_then_keeps_insertion_order() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            async with session_factory() as session, session.begin():
                repository = ReconciliationRepository(session)
                run = await repository.create_run(
                    file_name="settlement.csv",
                    uploaded_by=user_id,
                    row_count=4,
                    errors=[],
                )
                await repository.add_items(
                    run.id,
                    [
                        ReconciliationItem(
                            category=MatchCategory.AMOUNT_MISMATCH,
                            payment_ref="pay-a",
                            settlement=_settlement(payment_ref="pay-a"),
                            payment=_payment(payment_ref="pay-a"),
                            note="first",
                        ),
                        ReconciliationItem(
                            category=MatchCategory.MATCHED,
                            payment_ref="pay-b",
                            settlement=_settlement(payment_ref="pay-b"),
                            payment=_payment(payment_ref="pay-b"),
                            note="second",
                        ),
                        ReconciliationItem(
                            category=MatchCategory.AMOUNT_MISMATCH,
                            payment_ref="pay-c",
                            settlement=_settlement(payment_ref="pay-c"),
                            payment=_payment(payment_ref="pay-c"),
                            note="third",
                        ),
                        ReconciliationItem(
                            category=MatchCategory.STATUS_MISMATCH,
                            payment_ref="pay-d",
                            settlement=_settlement(payment_ref="pay-d"),
                            payment=_payment(payment_ref="pay-d"),
                            note="fourth",
                        ),
                    ],
                )

                all_items = await repository.list_items(run.id)
                filtered = await repository.list_items(
                    run.id, MatchCategory.AMOUNT_MISMATCH
                )

                assert [item.note for item in all_items] == [
                    "first",
                    "second",
                    "third",
                    "fourth",
                ]
                assert [item.payment_ref for item in filtered] == [
                    "pay-a",
                    "pay-c",
                ]
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_set_review_status_when_valid_and_invalid_then_only_status_changes() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            async with session_factory() as session, session.begin():
                repository = ReconciliationRepository(session)
                run = await repository.create_run(
                    file_name="settlement.csv",
                    uploaded_by=user_id,
                    row_count=1,
                    errors=[],
                )
                await repository.add_items(
                    run.id,
                    [
                        ReconciliationItem(
                            category=MatchCategory.STATUS_MISMATCH,
                            payment_ref="pay-1",
                            settlement=_settlement(),
                            payment=_payment(state="Failed"),
                            note="settlement status differs",
                        )
                    ],
                )
                item = (await repository.list_items(run.id))[0]
                assert item.review_status == "OPEN"

                await repository.set_review_status(
                    item.id, "UNDER_REVIEW"
                )
                updated = (await repository.list_items(run.id))[0]
                assert updated.review_status == "UNDER_REVIEW"
                assert updated.category is MatchCategory.STATUS_MISMATCH
                assert updated.note == "settlement status differs"

                await repository.set_review_status(item.id, "RESOLVED")
                updated = (await repository.list_items(run.id))[0]
                assert updated.review_status == "RESOLVED"

                with pytest.raises(ValueError):
                    await repository.set_review_status(item.id, "CLOSED")

                unchanged = (await repository.list_items(run.id))[0]
                assert unchanged.review_status == "RESOLVED"
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_repository_when_outer_session_rolled_back_then_run_and_items_are_gone() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            async with session_factory() as session:
                repository = ReconciliationRepository(session)
                run = await repository.create_run(
                    file_name="settlement.csv",
                    uploaded_by=user_id,
                    row_count=1,
                    errors=[],
                )
                await repository.add_items(
                    run.id,
                    [
                        ReconciliationItem(
                            category=MatchCategory.MATCHED,
                            payment_ref="pay-1",
                            settlement=_settlement(),
                            payment=_payment(),
                            note="",
                        )
                    ],
                )
                await session.rollback()

            async with session_factory() as session:
                repository = ReconciliationRepository(session)
                assert await repository.get_run(run.id) is None
                assert await repository.list_items(run.id) == []
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_check_constraints_when_bad_values_inserted_directly_then_rejected() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            async with session_factory() as session, session.begin():
                repository = ReconciliationRepository(session)
                run = await repository.create_run(
                    file_name="settlement.csv",
                    uploaded_by=user_id,
                    row_count=0,
                    errors=[],
                )

            async with session_factory() as session:
                with pytest.raises(IntegrityError):
                    await session.execute(
                        text(
                            "INSERT INTO reconciliation_items "
                            "(run_id, category) VALUES (:run_id, 'BAD')"
                        ),
                        {"run_id": run.id},
                    )
                await session.rollback()

            async with session_factory() as session:
                with pytest.raises(IntegrityError):
                    await session.execute(
                        text(
                            "INSERT INTO reconciliation_items "
                            "(run_id, category, review_status) "
                            "VALUES (:run_id, 'MATCHED', 'CLOSED')"
                        ),
                        {"run_id": run.id},
                    )
                await session.rollback()
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_atomic_when_block_raises_then_rolls_back_only_savepoint_and_session_usable() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            async with session_factory() as session, session.begin():
                repository = ReconciliationRepository(session)
                outer = await repository.create_run(
                    file_name="outer.csv",
                    uploaded_by=user_id,
                    row_count=0,
                    errors=[],
                )

                with pytest.raises(RuntimeError):
                    async with repository.atomic():
                        inner = await repository.create_run(
                            file_name="inner.csv",
                            uploaded_by=user_id,
                            row_count=1,
                            errors=[],
                        )
                        await repository.add_items(
                            inner.id,
                            [
                                ReconciliationItem(
                                    category=MatchCategory.MATCHED,
                                    payment_ref="pay-1",
                                    settlement=_settlement(),
                                    payment=_payment(),
                                    note="",
                                )
                            ],
                        )
                        raise RuntimeError("rollback this savepoint")

                assert await repository.get_run(inner.id) is None
                assert await repository.list_items(inner.id) == []
                assert await repository.get_run(outer.id) is not None

                after = await repository.create_run(
                    file_name="after.csv",
                    uploaded_by=user_id,
                    row_count=0,
                    errors=[],
                )
                assert await repository.get_run(after.id) is not None
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id)
            await engine.dispose()

    asyncio.run(_run())
