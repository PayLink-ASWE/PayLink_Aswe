# Owner: P4 | reconciliation storage helper tests
"""Non-database tests for deterministic JSON and period helpers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.modules.reconciliation.importer import RowError, SettlementRow
from app.modules.reconciliation.repository import serialize_row_errors
from app.modules.reconciliation.service import period_bounds


def _row(*, settled_at: datetime) -> SettlementRow:
    return SettlementRow(
        payment_ref="pay-1",
        biller_code="BILLER-1",
        biller_reference="BR-1",
        amount=Decimal("10.00"),
        status="SUCCESS",
        settled_at=settled_at,
    )


def test_serialize_row_errors_when_multiple_then_exact_deterministic_json() -> None:
    text = serialize_row_errors(
        [
            RowError(2, "invalid amount: abc"),
            RowError(5, "unknown status: PENDING"),
        ]
    )

    assert text == (
        '[{"line_number":2,"reason":"invalid amount: abc"},'
        '{"line_number":5,"reason":"unknown status: PENDING"}]'
    )


def test_serialize_row_errors_when_empty_then_empty_json_list() -> None:
    assert serialize_row_errors([]) == "[]"


def test_serialize_row_errors_when_unicode_then_preserved_and_order_kept() -> None:
    text = serialize_row_errors(
        [
            RowError(3, "raison invalide: é"),
            RowError(4, "naïve amount"),
        ]
    )

    assert '"raison invalide: é"' in text
    assert '"naïve amount"' in text
    assert text.index('"line_number":3') < text.index('"line_number":4')


def test_period_bounds_when_rows_then_returns_inclusive_min_and_max() -> None:
    first = datetime(2026, 1, 10, 10, tzinfo=UTC)
    second = datetime(
        2026,
        1,
        10,
        15,
        tzinfo=timezone(timedelta(hours=2)),
    )

    start, end = period_bounds([_row(settled_at=first), _row(settled_at=second)])

    assert start == first
    assert end == second
    assert start.tzinfo is not None
    assert end.tzinfo is not None


def test_period_bounds_when_no_rows_then_raises_value_error() -> None:
    with pytest.raises(ValueError):
        period_bounds([])
