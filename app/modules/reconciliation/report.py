# Owner: P4 | reconciliation report
"""Build reconciliation reports from matched items and parse errors."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from decimal import Decimal
from io import StringIO

from app.modules.reconciliation.importer import RowError
from app.modules.reconciliation.matcher import (
    MatchCategory,
    ReconciliationItem,
)

CSV_HEADER = [
    "category",
    "payment_ref",
    "settlement_amount",
    "paylink_amount",
    "settlement_status",
    "paylink_state",
    "note",
]


@dataclass(frozen=True)
class ReconciliationReport:
    """Reconciliation output with items, parse errors and category counts."""

    items: list[ReconciliationItem]
    errors: list[RowError]
    summary: dict[MatchCategory, int]


def build_report(
    items: list[ReconciliationItem],
    errors: list[RowError],
) -> ReconciliationReport:
    """Build a report whose summary includes zero counts for every category."""
    summary: dict[MatchCategory, int] = {
        category: 0 for category in MatchCategory
    }
    for item in items:
        summary[item.category] += 1

    return ReconciliationReport(
        items=list(items),
        errors=list(errors),
        summary=summary,
    )


def report_to_csv(report: ReconciliationReport) -> str:
    """Render the report as CSV with one line per reconciliation item."""
    buffer = StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_HEADER)

    for item in report.items:
        settlement = item.settlement
        payment = item.payment
        writer.writerow(
            [
                item.category.value,
                item.payment_ref,
                _amount_text(settlement.amount if settlement else None),
                _amount_text(payment.amount if payment else None),
                settlement.status if settlement else "",
                payment.state if payment else "",
                item.note,
            ]
        )

    return buffer.getvalue()


def _amount_text(amount: Decimal | None) -> str:
    if amount is None:
        return ""
    return format(amount, "f")
