# Owner: P4 | reconciliation repository
"""Async SQLAlchemy repository for reconciliation runs and items.

Every method flushes but never commits, and the repository never rolls back the
caller's transaction. The only rollback it performs is the SAVEPOINT handled by
``atomic()``.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.reconciliation.importer import RowError
from app.modules.reconciliation.matcher import (
    MatchCategory,
    ReconciliationItem,
)
from app.modules.reconciliation.models import (
    ReconciliationItemModel,
    ReconciliationRunModel,
)

_REVIEW_STATUSES: Final[frozenset[str]] = frozenset(
    {"OPEN", "UNDER_REVIEW", "RESOLVED"}
)


def serialize_row_errors(errors: list[RowError]) -> str:
    """Serialize parser errors as deterministic, order-preserving JSON."""

    return json.dumps(
        [
            {"line_number": error.line_number, "reason": error.reason}
            for error in errors
        ],
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )


def deserialize_row_errors(payload: str | None) -> list[RowError]:
    """Deserialize parser errors previously stored by ``serialize_row_errors``."""

    if not payload:
        return []
    raw = json.loads(payload)
    return [
        RowError(
            line_number=int(item["line_number"]),
            reason=str(item["reason"]),
        )
        for item in raw
    ]


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


@dataclass(frozen=True)
class RunRow:
    """Immutable snapshot of a reconciliation run."""

    id: int
    file_name: str
    uploaded_by: int | None
    row_count: int
    error_count: int
    row_errors: str | None
    created_at: datetime


@dataclass(frozen=True)
class ItemRow:
    """Immutable snapshot of a reconciliation item."""

    id: int
    run_id: int
    category: MatchCategory
    payment_ref: str | None
    biller_code: str | None
    biller_reference: str | None
    settlement_amount: Decimal | None
    paylink_amount: Decimal | None
    settlement_status: str | None
    paylink_state: str | None
    note: str
    review_status: str
    created_at: datetime


class ReconciliationRepository:
    """Async repository for reconciliation runs and their items."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @asynccontextmanager
    async def atomic(self) -> AsyncIterator[None]:
        """Run a block inside a SAVEPOINT.

        If the block raises, only the savepoint is rolled back and the original
        exception propagates unchanged. The caller's outer transaction remains
        open and untouched. This is the only rollback this repository performs.
        """

        async with self._session.begin_nested():
            yield

    async def create_run(
        self,
        *,
        file_name: str,
        uploaded_by: int | None,
        row_count: int,
        errors: list[RowError],
    ) -> RunRow:
        """Insert and flush one reconciliation run."""

        model = ReconciliationRunModel(
            file_name=file_name,
            uploaded_by=uploaded_by,
            row_count=row_count,
            error_count=len(errors),
            row_errors=serialize_row_errors(errors),
        )
        self._session.add(model)
        await self._session.flush()

        if model.created_at is None:
            await self._session.refresh(model, attribute_names=["created_at"])

        return self._to_run_row(model)

    async def add_items(
        self,
        run_id: int,
        items: list[ReconciliationItem],
    ) -> int:
        """Insert and flush every reconciliation item, returning the count."""

        if not items:
            return 0

        self._session.add_all(
            [self._to_item_model(run_id, item) for item in items]
        )
        await self._session.flush()
        return len(items)

    async def get_run(self, run_id: int) -> RunRow | None:
        """Return a reconciliation run by ID, if it exists."""

        model = await self._session.get(ReconciliationRunModel, run_id)
        return None if model is None else self._to_run_row(model)

    async def list_items(
        self,
        run_id: int,
        category: MatchCategory | None = None,
    ) -> list[ItemRow]:
        """Return a run's items ordered by insertion ID, optionally filtered."""

        stmt = select(ReconciliationItemModel).where(
            ReconciliationItemModel.run_id == run_id
        )
        if category is not None:
            stmt = stmt.where(
                ReconciliationItemModel.category == category.value
            )
        stmt = stmt.order_by(ReconciliationItemModel.id)

        rows = (await self._session.execute(stmt)).scalars().all()
        return [self._to_item_row(row) for row in rows]

    async def count_by_category(
        self,
        run_id: int,
    ) -> dict[MatchCategory, int]:
        """Return item counts for every category, including zero counts."""

        stmt = (
            select(
                ReconciliationItemModel.category,
                func.count(),
            )
            .where(ReconciliationItemModel.run_id == run_id)
            .group_by(ReconciliationItemModel.category)
        )
        rows = (await self._session.execute(stmt)).all()

        counts = {category: 0 for category in MatchCategory}
        for category_value, count in rows:
            counts[MatchCategory(category_value)] = int(count)
        return counts

    async def set_review_status(self, item_id: int, status: str) -> None:
        """Update only the review status of an item."""

        if status not in _REVIEW_STATUSES:
            raise ValueError(f"Unsupported review status: {status!r}")

        model = await self._session.get(ReconciliationItemModel, item_id)
        if model is None:
            raise LookupError(
                f"Reconciliation item {item_id} does not exist"
            )

        model.review_status = status
        await self._session.flush()

    @staticmethod
    def _to_item_model(
        run_id: int,
        item: ReconciliationItem,
    ) -> ReconciliationItemModel:
        settlement = item.settlement
        payment = item.payment

        return ReconciliationItemModel(
            run_id=run_id,
            category=item.category.value,
            payment_ref=item.payment_ref,
            biller_code=settlement.biller_code if settlement else None,
            biller_reference=(
                settlement.biller_reference if settlement else None
            ),
            settlement_amount=settlement.amount if settlement else None,
            paylink_amount=payment.amount if payment else None,
            settlement_status=settlement.status if settlement else None,
            paylink_state=payment.state if payment else None,
            note=item.note,
        )

    @staticmethod
    def _to_run_row(model: ReconciliationRunModel) -> RunRow:
        return RunRow(
            id=model.id,
            file_name=model.file_name,
            uploaded_by=model.uploaded_by,
            row_count=model.row_count,
            error_count=model.error_count,
            row_errors=model.row_errors,
            created_at=_as_utc(model.created_at),
        )

    @staticmethod
    def _to_item_row(model: ReconciliationItemModel) -> ItemRow:
        return ItemRow(
            id=model.id,
            run_id=model.run_id,
            category=MatchCategory(model.category),
            payment_ref=model.payment_ref,
            biller_code=model.biller_code,
            biller_reference=model.biller_reference,
            settlement_amount=model.settlement_amount,
            paylink_amount=model.paylink_amount,
            settlement_status=model.settlement_status,
            paylink_state=model.paylink_state,
            note=model.note,
            review_status=model.review_status,
            created_at=_as_utc(model.created_at),
        )
