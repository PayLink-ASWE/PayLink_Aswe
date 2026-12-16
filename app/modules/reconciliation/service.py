# Owner: P4 | reconciliation service
"""Async service tying the settlement parser, matcher, and report together."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal, Protocol, cast

from app.modules.audit.contracts import AuditPort
from app.modules.reconciliation.importer import (
    RowError,
    SettlementRow,
    parse_settlement,
)
from app.modules.reconciliation.matcher import (
    MatchCategory,
    PaymentSnapshot,
    ReconciliationItem,
    match,
)
from app.modules.reconciliation.report import (
    ReconciliationReport,
    build_report,
)
from app.modules.reconciliation.repository import (
    ItemRow,
    ReconciliationRepository,
    RunRow,
    deserialize_row_errors,
)


class ReconciliationInputError(ValueError):
    """Raised when reconciliation input fails validation."""


class PaymentSource(Protocol):
    """Read-only source of payment snapshots for a reconciliation period.

    P2 will provide the real adapter. The period is inclusive and is derived
    from the minimum and maximum ``settled_at`` values of the valid settlement
    rows; this is an assumption to confirm with P2.
    """

    async def list_payments(
        self,
        *,
        period_start: datetime,
        period_end: datetime,
    ) -> list[PaymentSnapshot]: ...


@dataclass(frozen=True)
class RunResult:
    """Result of one reconciliation run."""

    run_id: int
    report: ReconciliationReport
    period: tuple[datetime, datetime] | None = None


@dataclass(frozen=True)
class StoredRunReport:
    """A persisted run with its stored item rows and reconstruction report."""

    run: RunRow
    item_rows: list[ItemRow]
    report: ReconciliationReport


def period_bounds(rows: list[SettlementRow]) -> tuple[datetime, datetime]:
    """Return the inclusive minimum and maximum ``settled_at`` of valid rows."""

    if not rows:
        raise ValueError("period_bounds requires at least one settlement row")

    return (
        min(row.settled_at for row in rows),
        max(row.settled_at for row in rows),
    )


def _change_details(
    *,
    reason: str,
    file_name: str,
    report: ReconciliationReport,
) -> str:
    summary = ", ".join(
        f"{category.value}={report.summary[category]}"
        for category in MatchCategory
    )
    return (
        f"{reason.strip()} | file={file_name.strip()} | {summary}"
    )


class ReconciliationService:
    """Persist reconciliation runs, items, and their audit event atomically.

    TRANSACTION OWNERSHIP REQUIREMENT: the ``audit`` port passed here must be
    built on the SAME ``AsyncSession`` as ``repository`` (for example
    ``AuditService(AuditRepository(session))``). The service cannot enforce
    this, so whoever wires the composition root must guarantee it. Only then do
    the run, its items, and the audit row share the caller's transaction and
    roll back together.

    The service never commits, never rolls back the outer transaction, and
    never changes payment, wallet, or ledger state. Discrepancies and parser
    errors are stored for review and are never silently discarded.
    """

    def __init__(
        self,
        repository: ReconciliationRepository,
        payment_source: PaymentSource,
        audit: AuditPort,
    ) -> None:
        self._repository = repository
        self._payment_source = payment_source
        self._audit = audit

    async def run(
        self,
        *,
        file_name: str,
        csv_text: str,
        uploaded_by: int,
        reason: str,
    ) -> RunResult:
        """Validate, parse, match, build a report, and persist one run."""

        _require_non_blank("file_name", file_name)
        _require_non_blank("reason", reason)

        rows: list[SettlementRow]
        errors: list[RowError]
        try:
            rows, errors = parse_settlement(csv_text)
        except ValueError as exc:
            raise ReconciliationInputError(
                "Invalid settlement file"
            ) from exc

        if not rows:
            report = build_report([], errors)
            async with self._repository.atomic():
                run = await self._repository.create_run(
                    file_name=file_name,
                    uploaded_by=uploaded_by,
                    row_count=len(errors),
                    errors=errors,
                )
                await self._record_audit(
                    run_id=run.id,
                    uploaded_by=uploaded_by,
                    reason=reason,
                    file_name=file_name,
                    report=report,
                )
            return RunResult(run_id=run.id, report=report, period=None)

        period_start, period_end = period_bounds(rows)
        payments = await self._payment_source.list_payments(
            period_start=period_start,
            period_end=period_end,
        )
        items = match(rows, payments)
        report = build_report(items, errors)

        async with self._repository.atomic():
            run = await self._repository.create_run(
                file_name=file_name,
                uploaded_by=uploaded_by,
                row_count=len(rows) + len(errors),
                errors=errors,
            )
            await self._repository.add_items(run.id, items)
            await self._record_audit(
                run_id=run.id,
                uploaded_by=uploaded_by,
                reason=reason,
                file_name=file_name,
                report=report,
            )

        return RunResult(
            run_id=run.id,
            report=report,
            period=(period_start, period_end),
        )

    async def get_report(self, run_id: int) -> StoredRunReport | None:
        """Load one persisted run's report from the reconciliation repository."""

        run = await self._repository.get_run(run_id)
        if run is None:
            return None

        item_rows = await self._repository.list_items(run_id)
        summary = await self._repository.count_by_category(run_id)
        report = ReconciliationReport(
            items=[_stored_item(row, run.created_at) for row in item_rows],
            errors=deserialize_row_errors(run.row_errors),
            summary=summary,
        )
        return StoredRunReport(run=run, item_rows=item_rows, report=report)

    async def _record_audit(
        self,
        *,
        run_id: int,
        uploaded_by: int,
        reason: str,
        file_name: str,
        report: ReconciliationReport,
    ) -> None:
        await self._audit.record(
            actor_id=uploaded_by,
            actor_role="ADMIN",
            action="reconciliation.run",
            entity_name="reconciliation_run",
            entity_id=str(run_id),
            change_details=_change_details(
                reason=reason,
                file_name=file_name,
                report=report,
            ),
        )


def _require_non_blank(name: str, value: str) -> None:
    if not value or not value.strip():
        raise ReconciliationInputError(f"{name} must not be empty or whitespace")


def _stored_item(row: ItemRow, fallback_time: datetime) -> ReconciliationItem:
    """Rebuild a report item from the columns persisted for reconciliation."""

    has_settlement = any(
        value is not None
        for value in (
            row.settlement_amount,
            row.settlement_status,
            row.biller_code,
            row.biller_reference,
        )
    )
    settlement = (
        SettlementRow(
            payment_ref=row.payment_ref or "",
            biller_code=row.biller_code or "",
            biller_reference=row.biller_reference or "",
            amount=(
                row.settlement_amount
                if row.settlement_amount is not None
                else Decimal(0)
            ),
            status=cast(
                Literal["SUCCESS", "FAILED"],
                row.settlement_status or "SUCCESS",
            ),
            settled_at=fallback_time,
        )
        if has_settlement
        else None
    )

    has_payment = (
        row.paylink_amount is not None or row.paylink_state is not None
    )
    payment = (
        PaymentSnapshot(
            payment_ref=row.payment_ref or "",
            amount=(
                row.paylink_amount if row.paylink_amount is not None else Decimal(0)
            ),
            state=row.paylink_state or "",
            provider_reference=row.biller_reference,
        )
        if has_payment
        else None
    )

    return ReconciliationItem(
        category=row.category,
        payment_ref=row.payment_ref or "",
        settlement=settlement,
        payment=payment,
        note=row.note,
    )
