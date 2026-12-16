# Owner: P4 | reconciliation admin API
"""Admin endpoints for starting reconciliation runs and reading their reports."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import AuthenticatedActor, require_admin
from app.modules.audit.repository import AuditRepository
from app.modules.audit.service import AuditService
from app.modules.reconciliation.matcher import MatchCategory
from app.modules.reconciliation.report import report_to_csv
from app.modules.reconciliation.repository import ReconciliationRepository
from app.modules.reconciliation.service import (
    ReconciliationInputError,
    ReconciliationService,
    RunResult,
    StoredRunReport,
)

router = APIRouter(tags=["Reconciliation Admin"])


class PeriodResponse(BaseModel):
    """Inclusive period covered by a reconciliation run's valid settlement rows."""

    start: datetime
    end: datetime


class RunAcceptedResponse(BaseModel):
    """Response returned after one reconciliation run is persisted."""

    run_id: int
    period: PeriodResponse | None
    counts: dict[str, int]
    row_error_count: int


class RowErrorResponse(BaseModel):
    """One rejected settlement row."""

    line_number: int
    reason: str


class ReportItemResponse(BaseModel):
    """One persisted reconciliation outcome."""

    category: str
    payment_ref: str | None
    biller_code: str | None
    biller_reference: str | None
    settlement_amount: Decimal | None
    paylink_amount: Decimal | None
    settlement_status: str | None
    paylink_state: str | None
    note: str
    review_status: str


class ReportResponse(BaseModel):
    """Persisted reconciliation report."""

    run_id: int
    file_name: str
    row_count: int
    error_count: int
    counts: dict[str, int]
    row_errors: list[RowErrorResponse]
    items: list[ReportItemResponse]


def get_reconciliation_service(
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> ReconciliationService:
    """Build the request-scoped service, repository, payment source, and audit port."""

    # Imported lazily so mounting the router never imports payment-service
    # internals at application startup.
    from app.modules.payments.repository import SqlAlchemyPaymentRepository

    return ReconciliationService(
        ReconciliationRepository(session),
        SqlAlchemyPaymentRepository(session),
        AuditService(AuditRepository(session)),
    )


def _counts(summary: dict[MatchCategory, int]) -> dict[str, int]:
    return {category.value: count for category, count in summary.items()}


def _accepted_response(result: RunResult) -> RunAcceptedResponse:
    period = (
        None
        if result.period is None
        else PeriodResponse(start=result.period[0], end=result.period[1])
    )
    return RunAcceptedResponse(
        run_id=result.run_id,
        period=period,
        counts=_counts(result.report.summary),
        row_error_count=len(result.report.errors),
    )


def _report_response(stored: StoredRunReport) -> ReportResponse:
    return ReportResponse(
        run_id=stored.run.id,
        file_name=stored.run.file_name,
        row_count=stored.run.row_count,
        error_count=stored.run.error_count,
        counts=_counts(stored.report.summary),
        row_errors=[
            RowErrorResponse(line_number=error.line_number, reason=error.reason)
            for error in stored.report.errors
        ],
        items=[
            ReportItemResponse(
                category=item.category.value,
                payment_ref=item.payment_ref,
                biller_code=item.biller_code,
                biller_reference=item.biller_reference,
                settlement_amount=item.settlement_amount,
                paylink_amount=item.paylink_amount,
                settlement_status=item.settlement_status,
                paylink_state=item.paylink_state,
                note=item.note,
                review_status=item.review_status,
            )
            for item in stored.item_rows
        ],
    )


@router.post(
    "/admin/reconciliation-runs",
    response_model=RunAcceptedResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_reconciliation_run(
    request: Request,
    file_name: str = Query(...),
    reason: str = Query(...),
    actor: AuthenticatedActor = Depends(require_admin),  # noqa: B008
    service: ReconciliationService = Depends(get_reconciliation_service),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> RunAcceptedResponse:
    """Upload a raw settlement CSV and persist one reconciliation run."""

    _ = actor
    content_type = request.headers.get("content-type", "")
    if not content_type.lower().startswith("text/csv"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Content-Type must be text/csv for a raw settlement upload.",
        )

    try:
        csv_text = (await request.body()).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Settlement body must be UTF-8 text.",
        ) from exc

    try:
        # FastAPI caches get_db_session, so the service and this transaction
        # boundary share one session. The run, items, and audit row commit
        # together, and keep a failed parse from leaving any rows behind.
        async with session.begin():
            result = await service.run(
                file_name=file_name,
                csv_text=csv_text,
                uploaded_by=actor.user_id,
                reason=reason,
            )
    except ReconciliationInputError as exc:
        detail = str(exc)
        if isinstance(exc.__cause__, ValueError) and str(exc.__cause__):
            detail = f"{detail}: {exc.__cause__}"
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=detail,
        ) from exc

    return _accepted_response(result)


@router.get(
    "/admin/reconciliation-runs/{run_id}/report",
    response_model=None,
)
async def get_reconciliation_report(
    run_id: int,
    report_format: Literal["json", "csv"] = Query(default="json", alias="format"),
    actor: AuthenticatedActor = Depends(require_admin),  # noqa: B008
    service: ReconciliationService = Depends(get_reconciliation_service),  # noqa: B008
) -> ReportResponse | Response:
    """Return one persisted reconciliation report as JSON or CSV."""

    _ = actor
    stored = await service.get_report(run_id)
    if stored is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Reconciliation run {run_id} was not found.",
        )

    if report_format == "csv":
        return PlainTextResponse(
            report_to_csv(stored.report),
            media_type="text/csv",
        )
    return _report_response(stored)
