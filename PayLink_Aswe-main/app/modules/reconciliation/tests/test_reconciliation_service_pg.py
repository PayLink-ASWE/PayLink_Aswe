# Owner: P4 | reconciliation service PostgreSQL tests
"""PostgreSQL integration tests for the reconciliation service."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.models  # noqa: F401 - register all tables, including users, in Base.metadata
from app.core.config import get_settings
from app.core.database import create_engine_from_settings, create_session_factory
from app.modules.audit.contracts import AuditRecord
from app.modules.audit.repository import AuditRepository
from app.modules.audit.service import AuditService
from app.modules.reconciliation.importer import parse_settlement
from app.modules.reconciliation.matcher import (
    MatchCategory,
    PaymentSnapshot,
    ReconciliationItem,
)
from app.modules.reconciliation.repository import (
    ReconciliationRepository,
    serialize_row_errors,
)
from app.modules.reconciliation.service import (
    ReconciliationInputError,
    ReconciliationService,
)

_CSV_HEADER = (
    "payment_ref,biller_code,biller_reference,amount,status,settled_at"
)
_FIXTURE_PATH = (
    Path(__file__).resolve().parents[4]
    / "scripts"
    / "fixtures"
    / "settlement"
    / "sample_settlement.csv"
)


class FakePaymentSource:
    """Deterministic payment source that records the requested period."""

    def __init__(self, payments: list[PaymentSnapshot] | None = None) -> None:
        self.payments = list(payments or [])
        self.calls: list[tuple[datetime, datetime]] = []

    async def list_payments(
        self,
        *,
        period_start: datetime,
        period_end: datetime,
    ) -> list[PaymentSnapshot]:
        self.calls.append((period_start, period_end))
        return list(self.payments)


class RecordingAudit:
    """Audit port that records calls without touching the database."""

    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[dict[str, object]] = []
        self._fail = fail

    async def record(
        self,
        *,
        actor_id: int | None,
        actor_role: str,
        action: str,
        entity_name: str,
        entity_id: str,
        change_details: str | None = None,
        ip_address: str | None = None,
    ) -> AuditRecord:
        self.calls.append(
            {
                "actor_id": actor_id,
                "actor_role": actor_role,
                "action": action,
                "entity_name": entity_name,
                "entity_id": entity_id,
                "change_details": change_details,
            }
        )
        if self._fail:
            raise RuntimeError("audit backend is down")
        return AuditRecord(
            actor_id=actor_id,
            actor_role=actor_role,
            action=action,
            entity_name=entity_name,
            entity_id=entity_id,
            change_details=change_details,
            ip_address=ip_address,
            created_at=datetime.now(UTC),
        )


class AddItemsBoomRepository(ReconciliationRepository):
    """Repository whose add_items flushes and then fails."""

    async def add_items(
        self,
        run_id: int,
        items: list[ReconciliationItem],
    ) -> int:
        await super().add_items(run_id, items)
        raise RuntimeError("item persistence failed")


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
            "phone_number": f"+1888{suffix}",
            "email": f"recon-svc-{suffix}@example.invalid",
            "password_hash": "fake-password-hash",
            "full_name": "Test Reconciliation Service User",
        },
    )
    return int(result.scalar_one())


async def _cleanup(
    session_factory: async_sessionmaker[AsyncSession],
    user_id: int,
) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(
            text("DELETE FROM audit_log WHERE actor_id = :user_id"),
            {"user_id": user_id},
        )
        await session.execute(
            text(
                "DELETE FROM reconciliation_items WHERE run_id IN "
                "(SELECT id FROM reconciliation_runs WHERE uploaded_by = :user_id)"
            ),
            {"user_id": user_id},
        )
        await session.execute(
            text("DELETE FROM reconciliation_runs WHERE uploaded_by = :user_id"),
            {"user_id": user_id},
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        )


async def _count_runs(session: AsyncSession, user_id: int) -> int:
    result = await session.execute(
        text(
            "SELECT count(*) FROM reconciliation_runs "
            "WHERE uploaded_by = :user_id"
        ),
        {"user_id": user_id},
    )
    return int(result.scalar_one())


async def _count_items(session: AsyncSession, user_id: int) -> int:
    result = await session.execute(
        text(
            "SELECT count(*) FROM reconciliation_items WHERE run_id IN "
            "(SELECT id FROM reconciliation_runs WHERE uploaded_by = :user_id)"
        ),
        {"user_id": user_id},
    )
    return int(result.scalar_one())


async def _count_audit(session: AsyncSession, user_id: int) -> int:
    result = await session.execute(
        text("SELECT count(*) FROM audit_log WHERE actor_id = :user_id"),
        {"user_id": user_id},
    )
    return int(result.scalar_one())


def _csv_text(*rows: str) -> str:
    return "\n".join([_CSV_HEADER, *rows])


def _paid(
    payment_ref: str,
    amount: str,
    state: str,
    provider_reference: str | None = None,
) -> PaymentSnapshot:
    return PaymentSnapshot(
        payment_ref=payment_ref,
        amount=Decimal(amount),
        state=state,
        provider_reference=provider_reference,
    )


def _fixture_payments() -> list[PaymentSnapshot]:
    return [
        _paid("pay-matched", "100.00", "Completed"),
        _paid("pay-hc7", "50.00", "FundsHeld"),
        _paid("pay-refunded", "75.50", "Refunded"),
        _paid("pay-amount", "250.00", "Completed"),
        _paid("pay-provider", "30.00", "Completed", "PROV-123"),
        _paid("pay-extra", "40.00", "Completed"),
    ]


def test_run_when_fixture_then_persists_every_item_and_error() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            fixture_text = _FIXTURE_PATH.read_text(encoding="utf-8")
            _, expected_errors = parse_settlement(fixture_text)
            source = FakePaymentSource(_fixture_payments())
            run_id: int | None = None

            async with session_factory() as session, session.begin():
                repository = ReconciliationRepository(session)
                audit = AuditService(AuditRepository(session))
                service = ReconciliationService(repository, source, audit)

                result = await service.run(
                    file_name="sample_settlement.csv",
                    csv_text=fixture_text,
                    uploaded_by=user_id,
                    reason="monthly close",
                )
                run_id = result.run_id

                assert len(result.report.items) == 8
                assert len(result.report.errors) == len(expected_errors) == 4
                assert result.report.summary == {
                    MatchCategory.MATCHED: 3,
                    MatchCategory.MISSING_AT_BILLER: 1,
                    MatchCategory.MISSING_AT_PAYLINK: 1,
                    MatchCategory.AMOUNT_MISMATCH: 1,
                    MatchCategory.STATUS_MISMATCH: 2,
                }

                assert source.calls == [
                    (
                        datetime(2026, 1, 10, 10, tzinfo=UTC),
                        datetime(2026, 1, 10, 16, tzinfo=UTC),
                    )
                ]

                run = await repository.get_run(result.run_id)
                assert run is not None
                assert run.row_count == 11
                assert run.error_count == 4
                assert run.row_errors == serialize_row_errors(expected_errors)

                items = await repository.list_items(result.run_id)
                assert len(items) == 8
                assert sum(
                    1
                    for item in items
                    if item.category is MatchCategory.MATCHED
                ) == 3
                refunded = next(
                    item
                    for item in items
                    if item.payment_ref == "pay-refunded"
                )
                assert refunded.settlement_amount == Decimal("75.50")
                assert refunded.paylink_amount == Decimal("75.50")
                assert all(item.review_status == "OPEN" for item in items)

                audit_rows = await AuditRepository(session).list_by_entity(
                    "reconciliation_run", str(result.run_id)
                )
                assert len(audit_rows) == 1
                row = audit_rows[0]
                assert row.actor_id == user_id
                assert row.actor_role == "ADMIN"
                assert row.action == "reconciliation.run"
                assert row.change_details is not None
                assert "monthly close" in row.change_details
                assert "file=sample_settlement.csv" in row.change_details
                assert "MATCHED=3" in row.change_details
                assert "STATUS_MISMATCH=2" in row.change_details

            async with session_factory() as session:
                repository = ReconciliationRepository(session)
                assert run_id is not None
                assert await repository.get_run(run_id) is not None
                assert len(await repository.list_items(run_id)) == 8
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_run_when_outer_transaction_rolled_back_then_run_items_and_audit_are_gone() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            source = FakePaymentSource([_paid("pay-1", "10.00", "Completed")])
            csv_text = _csv_text(
                "pay-1,BILLER-1,BR-1,10.00,SUCCESS,2026-01-10T10:00:00+00:00"
            )
            run_id: int | None = None

            async with session_factory() as session:
                repository = ReconciliationRepository(session)
                audit = AuditService(AuditRepository(session))
                service = ReconciliationService(repository, source, audit)

                result = await service.run(
                    file_name="settlement.csv",
                    csv_text=csv_text,
                    uploaded_by=user_id,
                    reason="rollback test",
                )
                run_id = result.run_id
                await session.rollback()

            async with session_factory() as session:
                repository = ReconciliationRepository(session)
                assert run_id is not None
                assert await repository.get_run(run_id) is None
                assert await repository.list_items(run_id) == []
                assert (
                    await AuditRepository(session).list_by_entity(
                        "reconciliation_run", str(run_id)
                    )
                    == []
                )
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_run_when_audit_raises_after_items_flushed_then_only_savepoint_rolls_back() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            source = FakePaymentSource([_paid("pay-1", "10.00", "Completed")])
            csv_text = _csv_text(
                "pay-1,BILLER-1,BR-1,10.00,SUCCESS,2026-01-10T10:00:00+00:00"
            )
            failing_audit = RecordingAudit(fail=True)

            async with session_factory() as session, session.begin():
                repository = ReconciliationRepository(session)
                service = ReconciliationService(
                    repository, source, failing_audit
                )

                with pytest.raises(RuntimeError):
                    await service.run(
                        file_name="settlement.csv",
                        csv_text=csv_text,
                        uploaded_by=user_id,
                        reason="audit failure",
                    )

                assert len(failing_audit.calls) == 1
                assert await _count_runs(session, user_id) == 0
                assert await _count_items(session, user_id) == 0
                assert await _count_audit(session, user_id) == 0

                working = ReconciliationService(
                    repository,
                    source,
                    AuditService(AuditRepository(session)),
                )
                result = await working.run(
                    file_name="settlement.csv",
                    csv_text=csv_text,
                    uploaded_by=user_id,
                    reason="retry after audit failure",
                )

                assert await _count_runs(session, user_id) == 1
                assert await _count_items(session, user_id) == 1
                assert await _count_audit(session, user_id) == 1
                assert await repository.get_run(result.run_id) is not None

            async with session_factory() as session:
                assert await _count_runs(session, user_id) == 1
                assert await _count_items(session, user_id) == 1
                assert await _count_audit(session, user_id) == 1
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_run_when_add_items_raises_then_run_and_audit_are_rolled_back() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            source = FakePaymentSource([_paid("pay-1", "10.00", "Completed")])
            csv_text = _csv_text(
                "pay-1,BILLER-1,BR-1,10.00,SUCCESS,2026-01-10T10:00:00+00:00"
            )

            async with session_factory() as session, session.begin():
                repository = AddItemsBoomRepository(session)
                service = ReconciliationService(
                    repository,
                    source,
                    AuditService(AuditRepository(session)),
                )

                with pytest.raises(RuntimeError):
                    await service.run(
                        file_name="settlement.csv",
                        csv_text=csv_text,
                        uploaded_by=user_id,
                        reason="item failure",
                    )

                assert await _count_runs(session, user_id) == 0
                assert await _count_items(session, user_id) == 0
                assert await _count_audit(session, user_id) == 0
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_run_when_blank_file_name_or_reason_then_nothing_is_persisted_or_called() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            source = FakePaymentSource([_paid("pay-1", "10.00", "Completed")])
            audit = RecordingAudit()
            csv_text = _csv_text(
                "pay-1,BILLER-1,BR-1,10.00,SUCCESS,2026-01-10T10:00:00+00:00"
            )

            async with session_factory() as session, session.begin():
                service = ReconciliationService(
                    ReconciliationRepository(session), source, audit
                )

                for file_name, reason in [
                    ("", "valid reason"),
                    ("   ", "valid reason"),
                    ("settlement.csv", ""),
                    ("settlement.csv", "   "),
                ]:
                    with pytest.raises(ReconciliationInputError):
                        await service.run(
                            file_name=file_name,
                            csv_text=csv_text,
                            uploaded_by=user_id,
                            reason=reason,
                        )

                assert source.calls == []
                assert audit.calls == []
                assert await _count_runs(session, user_id) == 0
                assert await _count_items(session, user_id) == 0
                assert await _count_audit(session, user_id) == 0
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_run_when_header_invalid_then_raises_chained_input_error_without_side_effects() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            source = FakePaymentSource()
            audit = RecordingAudit()

            async with session_factory() as session, session.begin():
                service = ReconciliationService(
                    ReconciliationRepository(session), source, audit
                )

                with pytest.raises(ReconciliationInputError) as raised:
                    await service.run(
                        file_name="settlement.csv",
                        csv_text="wrong,header\n1,2",
                        uploaded_by=user_id,
                        reason="header test",
                    )

                assert isinstance(raised.value.__cause__, ValueError)
                assert source.calls == []
                assert audit.calls == []
                assert await _count_runs(session, user_id) == 0
                assert await _count_items(session, user_id) == 0
                assert await _count_audit(session, user_id) == 0
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_run_when_only_bad_rows_then_persists_run_with_errors_and_no_source_call() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            source = FakePaymentSource([_paid("pay-1", "10.00", "Completed")])
            csv_text = _csv_text(
                "pay-1,BILLER-1,BR-1,10.00,PENDING,2026-01-10T10:00:00+00:00",
                "pay-2,BILLER-1,BR-2,10.005,SUCCESS,2026-01-10T10:00:00+00:00",
            )

            async with session_factory() as session, session.begin():
                repository = ReconciliationRepository(session)
                audit = AuditService(AuditRepository(session))
                service = ReconciliationService(repository, source, audit)

                result = await service.run(
                    file_name="settlement.csv",
                    csv_text=csv_text,
                    uploaded_by=user_id,
                    reason="all rows invalid",
                )

                assert source.calls == []
                assert result.report.items == []
                assert len(result.report.errors) == 2
                assert result.report.summary == {
                    category: 0 for category in MatchCategory
                }

                run = await repository.get_run(result.run_id)
                assert run is not None
                assert run.row_count == 2
                assert run.error_count == 2
                assert await repository.list_items(result.run_id) == []
                counts = await repository.count_by_category(result.run_id)
                assert counts == {category: 0 for category in MatchCategory}

                audit_rows = await AuditRepository(session).list_by_entity(
                    "reconciliation_run", str(result.run_id)
                )
                assert len(audit_rows) == 1
                assert audit_rows[0].change_details is not None
                assert "MATCHED=0" in audit_rows[0].change_details
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_run_when_rows_have_offsets_then_period_is_exact_inclusive_bounds() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            source = FakePaymentSource([])
            csv_text = _csv_text(
                "pay-1,BILLER-1,BR-1,10.00,SUCCESS,2026-01-10T12:00:00+02:00",
                "pay-2,BILLER-1,BR-2,20.00,SUCCESS,2026-01-10T11:00:00+00:00",
            )

            async with session_factory() as session, session.begin():
                service = ReconciliationService(
                    ReconciliationRepository(session),
                    source,
                    AuditService(AuditRepository(session)),
                )
                await service.run(
                    file_name="settlement.csv",
                    csv_text=csv_text,
                    uploaded_by=user_id,
                    reason="period test",
                )

                assert len(source.calls) == 1
                period_start, period_end = source.calls[0]
                assert period_start == datetime(2026, 1, 10, 10, tzinfo=UTC)
                assert period_end == datetime(2026, 1, 10, 11, tzinfo=UTC)
                assert period_start.tzinfo is not None
                assert period_end.tzinfo is not None
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id)
            await engine.dispose()

    asyncio.run(_run())


def test_run_when_hc7_status_mismatch_then_stored_open_and_fake_inputs_unchanged() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            payment = _paid("pay-hc7", "50.00", "FundsHeld")
            payment_before = PaymentSnapshot(
                payment_ref=payment.payment_ref,
                amount=payment.amount,
                state=payment.state,
                provider_reference=payment.provider_reference,
            )
            source = FakePaymentSource([payment])
            csv_text = _csv_text(
                "pay-hc7,BILLER-1,BR-7,50.00,SUCCESS,2026-01-10T11:00:00+00:00"
            )

            async with session_factory() as session, session.begin():
                repository = ReconciliationRepository(session)
                service = ReconciliationService(
                    repository,
                    source,
                    AuditService(AuditRepository(session)),
                )
                result = await service.run(
                    file_name="hc7.csv",
                    csv_text=csv_text,
                    uploaded_by=user_id,
                    reason="HC-7 regression",
                )

                items = await repository.list_items(result.run_id)
                assert len(items) == 1
                item = items[0]
                assert item.category is MatchCategory.STATUS_MISMATCH
                assert item.review_status == "OPEN"
                assert item.payment_ref == "pay-hc7"
                assert item.settlement_status == "SUCCESS"
                assert item.paylink_state == "FundsHeld"
                assert item.settlement_amount == Decimal("50.00")
                assert item.paylink_amount == Decimal("50.00")
                assert item.note == (
                    "settlement status SUCCESS does not match "
                    "payment state FundsHeld"
                )

                assert payment == payment_before
                assert source.payments == [payment_before]
                assert source.payments[0] is payment
        finally:
            if user_id is not None:
                await _cleanup(session_factory, user_id)
            await engine.dispose()

    asyncio.run(_run())
