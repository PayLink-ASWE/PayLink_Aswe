# Owner: P4 | hard-case test 7
"""HC-7: reconciliation mismatches must be reported, not silently fixed."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.models  # noqa: F401 - register all tables in Base.metadata
from app.core.config import get_settings
from app.core.database import create_engine_from_settings, create_session_factory
from app.modules.audit.repository import AuditRepository
from app.modules.audit.service import AuditService
from app.modules.reconciliation.matcher import MatchCategory
from app.modules.reconciliation.repository import ReconciliationRepository
from app.modules.reconciliation.service import (
    ReconciliationInputError,
    ReconciliationService,
)

_CSV_HEADER = "payment_ref,biller_code,biller_reference,amount,status,settled_at"


def _csv(*rows: str) -> str:
    return "\n".join([_CSV_HEADER, *rows])


def _suffix() -> str:
    return uuid.uuid4().hex[:10]


async def _create_user(session: AsyncSession, *, role: str = "ADMIN") -> int:
    suffix = _suffix()
    result = await session.execute(
        text(
            "INSERT INTO users (phone_number, email, password_hash, full_name, role) "
            "VALUES (:phone, :email, :password_hash, :full_name, :role) RETURNING id"
        ),
        {
            "phone": f"+1999{suffix}",
            "email": f"hc7-{suffix}@example.invalid",
            "password_hash": "fake-password-hash",
            "full_name": "HC7 Test User",
            "role": role,
        },
    )
    return int(result.scalar_one())


async def _create_biller(session: AsyncSession) -> tuple[int, str]:
    suffix = _suffix()
    code = f"HC7BILLER{suffix}".upper()[:50]
    result = await session.execute(
        text(
            "INSERT INTO billers (biller_code, name, category, protocol, status) "
            "VALUES (:code, :name, 'ELECTRICITY', 'REST_JSON', 'ACTIVE') RETURNING id"
        ),
        {"code": code, "name": f"HC7 Biller {suffix}"},
    )
    return int(result.scalar_one()), code


async def _create_service(session: AsyncSession, *, biller_id: int) -> tuple[int, str]:
    suffix = _suffix()
    code = f"SVC{suffix}".upper()[:50]
    result = await session.execute(
        text(
            "INSERT INTO biller_services "
            "(biller_id, service_code, service_name, min_amount, max_amount, "
            "required_fields_spec, status) "
            "VALUES (:biller_id, :code, :name, 5.00, 10000.00, '{}', 'ACTIVE') "
            "RETURNING id"
        ),
        {"biller_id": biller_id, "code": code, "name": f"HC7 Service {suffix}"},
    )
    return int(result.scalar_one()), code


async def _create_wallet(
    session: AsyncSession,
    *,
    user_id: int,
    available: Decimal = Decimal("0.00"),
    held: Decimal = Decimal("0.00"),
) -> int:
    result = await session.execute(
        text(
            "INSERT INTO wallets (user_id, currency, status) "
            "VALUES (:user_id, 'EGP', 'ACTIVE') RETURNING id"
        ),
        {"user_id": user_id},
    )
    wallet_id = int(result.scalar_one())

    # Ledger is append-only; seed balances through entries so "unchanged" checks are meaningful.
    suffix = _suffix()
    if available > 0:
        await session.execute(
            text(
                "INSERT INTO ledger_entries "
                "(wallet_id, entry_type, balance_type, operation_type, amount, currency, reference_id) "
                "VALUES (:wallet_id, 'CREDIT', 'AVAILABLE', 'TOPUP', :amount, 'EGP', :ref)"
            ),
            {"wallet_id": wallet_id, "amount": available, "ref": f"HC7-TOPUP-{suffix}"},
        )
    if held > 0:
        await session.execute(
            text(
                "INSERT INTO ledger_entries "
                "(wallet_id, entry_type, balance_type, operation_type, amount, currency, reference_id) "
                "VALUES (:wallet_id, 'CREDIT', 'HELD', 'PAYMENT_HOLD', :amount, 'EGP', :ref)"
            ),
            {"wallet_id": wallet_id, "amount": held, "ref": f"HC7-HOLD-{suffix}"},
        )
    return wallet_id


async def _create_payment(
    session: AsyncSession,
    *,
    user_id: int,
    wallet_id: int,
    biller_id: int,
    service_id: int,
    payment_reference: str,
    bill_amount: Decimal,
    service_fee: Decimal,
    current_state: str,
    created_at: datetime,
    biller_reference: str | None = None,
) -> int:
    from app.modules.payments.models import PaymentModel

    total = bill_amount + service_fee
    payment = PaymentModel(
        payment_reference=payment_reference,
        idempotency_key=f"idem-{payment_reference}-{_suffix()}",
        wallet_id=wallet_id,
        biller_id=biller_id,
        service_id=service_id,
        agent_id=None,
        biller_reference=biller_reference,
        customer_account_number="12345678",
        bill_amount=bill_amount,
        service_fee=service_fee,
        agent_commission=Decimal("0.00"),
        total_amount=total,
        currency="EGP",
        current_state=current_state,
        retry_count=0,
        created_at=created_at,
        updated_at=created_at,
    )
    session.add(payment)
    await session.flush()
    return int(payment.id)


async def _snapshot_wallet_and_ledger(session: AsyncSession, *, wallet_id: int) -> dict[str, object]:
    available = (
        await session.execute(
            text(
                "SELECT COALESCE(SUM(CASE WHEN entry_type='CREDIT' THEN amount ELSE -amount END), 0) "
                "FROM ledger_entries WHERE wallet_id=:wid AND balance_type='AVAILABLE'"
            ),
            {"wid": wallet_id},
        )
    ).scalar_one()
    held = (
        await session.execute(
            text(
                "SELECT COALESCE(SUM(CASE WHEN entry_type='CREDIT' THEN amount ELSE -amount END), 0) "
                "FROM ledger_entries WHERE wallet_id=:wid AND balance_type='HELD'"
            ),
            {"wid": wallet_id},
        )
    ).scalar_one()
    rows = (
        await session.execute(
            text(
                "SELECT id, entry_type, balance_type, operation_type, amount::text, reference_id "
                "FROM ledger_entries WHERE wallet_id=:wid ORDER BY id"
            ),
            {"wid": wallet_id},
        )
    ).all()
    return {
        "available": Decimal(str(available)),
        "held": Decimal(str(held)),
        "rows": [tuple(r) for r in rows],
    }


async def _count_reconciliation_runs_for_user(session: AsyncSession, user_id: int) -> int:
    result = await session.execute(
        text("SELECT count(*) FROM reconciliation_runs WHERE uploaded_by=:uid"),
        {"uid": user_id},
    )
    return int(result.scalar_one())


async def _count_reconciliation_audit_for_user(session: AsyncSession, user_id: int) -> int:
    result = await session.execute(
        text(
            "SELECT count(*) FROM audit_log "
            "WHERE actor_id=:uid AND action='reconciliation.run'"
        ),
        {"uid": user_id},
    )
    return int(result.scalar_one())


async def _cleanup(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    user_id: int | None,
    wallet_ids: list[int],
    payment_ids: list[int],
    biller_id: int | None,
    service_id: int | None,
) -> None:
    async with session_factory() as session, session.begin():
        if user_id is not None:
            await session.execute(
                text("DELETE FROM audit_log WHERE actor_id=:uid"),
                {"uid": user_id},
            )
            await session.execute(
                text(
                    "DELETE FROM reconciliation_items WHERE run_id IN "
                    "(SELECT id FROM reconciliation_runs WHERE uploaded_by=:uid)"
                ),
                {"uid": user_id},
            )
            await session.execute(
                text("DELETE FROM reconciliation_runs WHERE uploaded_by=:uid"),
                {"uid": user_id},
            )
        for pid in payment_ids:
            await session.execute(text("DELETE FROM ledger_entries WHERE payment_id=:pid"), {"pid": pid})
            await session.execute(text("DELETE FROM payment_state_history WHERE payment_id=:pid"), {"pid": pid})
            await session.execute(text("DELETE FROM payments WHERE id=:pid"), {"pid": pid})
        for wid in wallet_ids:
            await session.execute(text("DELETE FROM ledger_entries WHERE wallet_id=:wid"), {"wid": wid})
            await session.execute(text("DELETE FROM wallets WHERE id=:wid"), {"wid": wid})
        if service_id is not None:
            await session.execute(text("DELETE FROM biller_services WHERE id=:sid"), {"sid": service_id})
        if biller_id is not None:
            await session.execute(text("DELETE FROM billers WHERE id=:bid"), {"bid": biller_id})
        if user_id is not None:
            await session.execute(text("DELETE FROM users WHERE id=:uid"), {"uid": user_id})


def test_reconciliation_run_when_settlement_success_conflicts_with_failed_payment_then_reports_status_mismatch_without_mutation() -> None:
    from app.modules.payments.models import PaymentModel
    from app.modules.payments.repository import SqlAlchemyPaymentRepository

    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None
        wallet_id: int | None = None
        biller_id: int | None = None
        service_id: int | None = None
        payment_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)
                biller_id, biller_code = await _create_biller(session)
                service_id, _service_code = await _create_service(session, biller_id=biller_id)
                wallet_id = await _create_wallet(
                    session, user_id=user_id, available=Decimal("80.00"), held=Decimal("0.00")
                )
                payment_ref = f"HC7-PAY-{_suffix()}"
                created_at = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)
                payment_id = await _create_payment(
                    session,
                    user_id=user_id,
                    wallet_id=wallet_id,
                    biller_id=biller_id,
                    service_id=service_id,
                    payment_reference=payment_ref,
                    bill_amount=Decimal("20.00"),
                    service_fee=Decimal("1.00"),
                    current_state="Failed",
                    created_at=created_at,
                    biller_reference="BR-HC7-1",
                )

            csv_text = _csv(
                f"{payment_ref},{biller_code},BR-HC7-1,20.00,SUCCESS,2026-01-10T12:00:00+00:00"
            )

            before_snapshot: dict[str, object] | None = None
            run_id: int | None = None
            async with session_factory() as session:
                repo = ReconciliationRepository(session)
                payment_source = SqlAlchemyPaymentRepository(session)
                audit = AuditService(AuditRepository(session))
                service = ReconciliationService(repo, payment_source, audit)

                before_snapshot = await _snapshot_wallet_and_ledger(session, wallet_id=wallet_id)

                result = await service.run(
                    file_name="hc7-status.csv",
                    csv_text=csv_text,
                    uploaded_by=user_id,
                    reason="HC-7 status mismatch",
                )
                run_id = result.run_id

                assert len(result.report.items) == 1
                item = result.report.items[0]
                assert item.category is MatchCategory.STATUS_MISMATCH
                assert result.report.summary[MatchCategory.STATUS_MISMATCH] == 1

                stored_items = await repo.list_items(run_id)
                assert len(stored_items) == 1
                assert stored_items[0].category is MatchCategory.STATUS_MISMATCH
                assert stored_items[0].review_status == "OPEN"

                payment = await session.get(PaymentModel, payment_id)
                assert payment is not None
                assert payment.current_state == "Failed"
                assert payment.payment_reference == payment_ref

                after_snapshot = await _snapshot_wallet_and_ledger(session, wallet_id=wallet_id)
                assert after_snapshot == before_snapshot

                audit_rows = await AuditRepository(session).list_by_entity(
                    "reconciliation_run", str(run_id)
                )
                assert len(audit_rows) == 1
                assert audit_rows[0].action == "reconciliation.run"
                assert audit_rows[0].actor_id == user_id

                # Roll back outer session transaction: run must disappear.
                await session.rollback()

            async with session_factory() as session:
                assert run_id is not None
                assert await ReconciliationRepository(session).get_run(run_id) is None
                assert await ReconciliationRepository(session).list_items(run_id) == []
                assert (
                    await AuditRepository(session).list_by_entity("reconciliation_run", str(run_id))
                    == []
                )
                # Original payment/wallet/ledger remain.
                payment = await session.get(PaymentModel, payment_id)
                assert payment is not None
                assert payment.current_state == "Failed"
                restored_snapshot = await _snapshot_wallet_and_ledger(session, wallet_id=wallet_id)
                assert restored_snapshot == before_snapshot
        finally:
            if user_id is not None:
                await _cleanup(
                    session_factory,
                    user_id=user_id,
                    wallet_ids=[wallet_id] if wallet_id is not None else [],
                    payment_ids=[payment_id] if payment_id is not None else [],
                    biller_id=biller_id,
                    service_id=service_id,
                )
            await engine.dispose()

    asyncio.run(_run())


def test_reconciliation_run_when_amount_differs_then_reports_amount_mismatch_without_mutation() -> None:
    from app.modules.payments.models import PaymentModel
    from app.modules.payments.repository import SqlAlchemyPaymentRepository

    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id = wallet_id = biller_id = service_id = payment_id = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)
                biller_id, biller_code = await _create_biller(session)
                service_id, _service_code = await _create_service(session, biller_id=biller_id)
                wallet_id = await _create_wallet(session, user_id=user_id, available=Decimal("50.00"))
                payment_ref = f"HC7-AMT-{_suffix()}"
                created_at = datetime(2026, 2, 1, 9, 0, tzinfo=UTC)
                payment_id = await _create_payment(
                    session,
                    user_id=user_id,
                    wallet_id=wallet_id,
                    biller_id=biller_id,
                    service_id=service_id,
                    payment_reference=payment_ref,
                    bill_amount=Decimal("100.00"),
                    service_fee=Decimal("2.50"),
                    current_state="Completed",
                    created_at=created_at,
                )

            csv_text = _csv(
                f"{payment_ref},{biller_code},BR-AMT,99.00,SUCCESS,2026-02-01T09:00:00+00:00"
            )

            async with session_factory() as session, session.begin():
                before = await _snapshot_wallet_and_ledger(session, wallet_id=wallet_id)
                service = ReconciliationService(
                    ReconciliationRepository(session),
                    SqlAlchemyPaymentRepository(session),
                    AuditService(AuditRepository(session)),
                )

                result = await service.run(
                    file_name="hc7-amount.csv",
                    csv_text=csv_text,
                    uploaded_by=user_id,
                    reason="HC-7 amount mismatch",
                )

                assert [i.category for i in result.report.items] == [MatchCategory.AMOUNT_MISMATCH]
                item = result.report.items[0]
                assert item.settlement is not None
                assert item.payment is not None
                assert item.settlement.amount == Decimal("99.00")
                assert item.payment.amount == Decimal("100.00")

                payment = await session.get(PaymentModel, payment_id)
                assert payment is not None
                assert payment.current_state == "Completed"
                assert payment.bill_amount == Decimal("100.00")
                after = await _snapshot_wallet_and_ledger(session, wallet_id=wallet_id)
                assert after == before
        finally:
            if user_id is not None:
                await _cleanup(
                    session_factory,
                    user_id=user_id,
                    wallet_ids=[wallet_id] if wallet_id is not None else [],
                    payment_ids=[payment_id] if payment_id is not None else [],
                    biller_id=biller_id,
                    service_id=service_id,
                )
            await engine.dispose()

    asyncio.run(_run())


def test_reconciliation_run_when_records_missing_then_reports_missing_without_mutation() -> None:
    from app.modules.payments.models import PaymentModel
    from app.modules.payments.repository import SqlAlchemyPaymentRepository

    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id = wallet_id = biller_id = service_id = payment_id = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)
                biller_id, biller_code = await _create_biller(session)
                service_id, _service_code = await _create_service(session, biller_id=biller_id)
                wallet_id = await _create_wallet(session, user_id=user_id, available=Decimal("10.00"))
                payment_ref = f"HC7-MISS-{_suffix()}"
                payment_id = await _create_payment(
                    session,
                    user_id=user_id,
                    wallet_id=wallet_id,
                    biller_id=biller_id,
                    service_id=service_id,
                    payment_reference=payment_ref,
                    bill_amount=Decimal("30.00"),
                    service_fee=Decimal("1.00"),
                    current_state="Completed",
                    created_at=datetime(2026, 3, 5, 10, 0, tzinfo=UTC),
                )

            # Case A: completed PayLink payment missing at biller (no matching settlement row).
            csv_missing_at_biller = _csv()  # header only; parser will reject empty rows? header only is valid CSV with no data rows
            # parse_settlement returns ([], []) for header-only file; service will create run with 0 items and no payment source call.
            # That would not produce MISSING_AT_BILLER. So use a non-matching row to force source call and include our payment in period.
            csv_missing_at_biller = _csv(
                f"OTHER-PAY,{biller_code},BR-OTHER,5.00,SUCCESS,2026-03-05T10:00:00+00:00"
            )

            async with session_factory() as session, session.begin():
                before = await _snapshot_wallet_and_ledger(session, wallet_id=wallet_id)
                service = ReconciliationService(
                    ReconciliationRepository(session),
                    SqlAlchemyPaymentRepository(session),
                    AuditService(AuditRepository(session)),
                )

                result = await service.run(
                    file_name="hc7-missing-at-biller.csv",
                    csv_text=csv_missing_at_biller,
                    uploaded_by=user_id,
                    reason="HC-7 missing at biller",
                )

                categories = {item.category for item in result.report.items}
                assert MatchCategory.MISSING_AT_PAYLINK in categories  # OTHER-PAY row
                assert MatchCategory.MISSING_AT_BILLER in categories  # existing completed payment
                missing_biller = [
                    i for i in result.report.items if i.category is MatchCategory.MISSING_AT_BILLER
                ]
                assert any(i.payment_ref == payment_ref for i in missing_biller)

                payment = await session.get(PaymentModel, payment_id)
                assert payment is not None
                assert payment.current_state == "Completed"
                after = await _snapshot_wallet_and_ledger(session, wallet_id=wallet_id)
                assert after == before

            # Case B: settlement row has no corresponding PayLink payment.
            csv_missing_at_paylink = _csv(
                f"NO-SUCH-PAY,{biller_code},BR-NONE,12.00,SUCCESS,2026-03-05T11:00:00+00:00"
            )
            async with session_factory() as session, session.begin():
                before = await _snapshot_wallet_and_ledger(session, wallet_id=wallet_id)
                service = ReconciliationService(
                    ReconciliationRepository(session),
                    SqlAlchemyPaymentRepository(session),
                    AuditService(AuditRepository(session)),
                )
                result = await service.run(
                    file_name="hc7-missing-at-paylink.csv",
                    csv_text=csv_missing_at_paylink,
                    uploaded_by=user_id,
                    reason="HC-7 missing at paylink",
                )
                assert [i.category for i in result.report.items] == [MatchCategory.MISSING_AT_PAYLINK]
                assert result.report.items[0].payment_ref == "NO-SUCH-PAY"
                payment = await session.get(PaymentModel, payment_id)
                assert payment is not None
                assert payment.current_state == "Completed"
                after = await _snapshot_wallet_and_ledger(session, wallet_id=wallet_id)
                assert after == before
        finally:
            if user_id is not None:
                await _cleanup(
                    session_factory,
                    user_id=user_id,
                    wallet_ids=[wallet_id] if wallet_id is not None else [],
                    payment_ids=[payment_id] if payment_id is not None else [],
                    biller_id=biller_id,
                    service_id=service_id,
                )
            await engine.dispose()

    asyncio.run(_run())


def test_reconciliation_run_when_csv_header_invalid_then_raises_error_and_creates_no_run_or_audit() -> None:
    from app.modules.payments.repository import SqlAlchemyPaymentRepository

    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        user_id: int | None = None

        try:
            async with session_factory() as session, session.begin():
                user_id = await _create_user(session)

            bad_csv = "wrong_header,biller_code,biller_reference,amount,status,settled_at\nx,B,BR,1.00,SUCCESS,2026-01-01T00:00:00Z"

            async with session_factory() as session, session.begin():
                service = ReconciliationService(
                    ReconciliationRepository(session),
                    SqlAlchemyPaymentRepository(session),
                    AuditService(AuditRepository(session)),
                )

                with pytest.raises(ReconciliationInputError):
                    await service.run(
                        file_name="bad-header.csv",
                        csv_text=bad_csv,
                        uploaded_by=user_id,
                        reason="HC-7 invalid header",
                    )

                assert await _count_reconciliation_runs_for_user(session, user_id) == 0
                assert await _count_reconciliation_audit_for_user(session, user_id) == 0
        finally:
            if user_id is not None:
                await _cleanup(
                    session_factory,
                    user_id=user_id,
                    wallet_ids=[],
                    payment_ids=[],
                    biller_id=None,
                    service_id=None,
                )
            await engine.dispose()

    asyncio.run(_run())
