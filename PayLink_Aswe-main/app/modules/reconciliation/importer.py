# Owner: P4 | reconciliation importer
"""Parse biller settlement CSV files.

Team assumption, pending confirmation with P1/P2: the settlement file is CSV
with the exact case-sensitive header
``payment_ref,biller_code,biller_reference,amount,status,settled_at`` in that
order. ``status`` is ``SUCCESS`` or ``FAILED``, ``amount`` is a positive decimal
string with at most two decimal places, and ``settled_at`` is an ISO 8601
datetime that includes a timezone offset. Naive datetimes are rejected.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Literal, cast

EXPECTED_HEADER = [
    "payment_ref",
    "biller_code",
    "biller_reference",
    "amount",
    "status",
    "settled_at",
]
_STATUSES = frozenset({"SUCCESS", "FAILED"})


@dataclass(frozen=True)
class SettlementRow:
    """One valid row from a settlement file."""

    payment_ref: str
    biller_code: str
    biller_reference: str
    amount: Decimal
    status: Literal["SUCCESS", "FAILED"]
    settled_at: datetime


@dataclass(frozen=True)
class RowError:
    """One rejected settlement row."""

    line_number: int
    reason: str


def parse_settlement(text: str) -> tuple[list[SettlementRow], list[RowError]]:
    """Parse settlement CSV text into valid rows and per-row errors.

    A bad header rejects the whole file with ``ValueError``. A bad data row is
    returned as a ``RowError`` and parsing continues with the next line.
    """
    text = text.removeprefix("\ufeff")

    lines = text.splitlines()
    if not lines:
        raise ValueError("Settlement file is empty")

    try:
        header = next(csv.reader([lines[0]]))
    except csv.Error as exc:
        raise ValueError("Invalid settlement header") from exc

    if header != EXPECTED_HEADER:
        raise ValueError(
            f"Invalid settlement header: expected {','.join(EXPECTED_HEADER)}"
        )

    rows: list[SettlementRow] = []
    errors: list[RowError] = []

    for line_number, line in enumerate(lines[1:], start=2):
        try:
            fields = next(csv.reader([line]))
        except csv.Error as exc:
            errors.append(RowError(line_number, f"invalid CSV row: {exc}"))
            continue

        if len(fields) != len(EXPECTED_HEADER):
            errors.append(
                RowError(
                    line_number,
                    f"expected {len(EXPECTED_HEADER)} columns, got {len(fields)}",
                )
            )
            continue

        values = [field.strip() for field in fields]
        (
            payment_ref,
            biller_code,
            biller_reference,
            amount_text,
            status_text,
            settled_at_text,
        ) = values

        required_fields = (
            ("biller_code", biller_code),
            ("amount", amount_text),
            ("status", status_text),
            ("settled_at", settled_at_text),
        )
        missing_field = next(
            (name for name, value in required_fields if not value),
            None,
        )
        if missing_field is not None:
            errors.append(RowError(line_number, f"{missing_field} is required"))
            continue

        if not payment_ref and not biller_reference:
            errors.append(
                RowError(
                    line_number,
                    "payment_ref or biller_reference is required",
                )
            )
            continue

        if status_text not in _STATUSES:
            errors.append(
                RowError(line_number, f"unknown status: {status_text}")
            )
            continue

        try:
            amount = Decimal(amount_text)
        except InvalidOperation:
            errors.append(
                RowError(line_number, f"invalid amount: {amount_text}")
            )
            continue

        if not amount.is_finite():
            errors.append(RowError(line_number, "amount must be finite"))
            continue

        if amount <= 0:
            errors.append(
                RowError(line_number, "amount must be greater than zero")
            )
            continue

        if amount.as_tuple().exponent < -2:
            errors.append(
                RowError(
                    line_number,
                    "amount must have at most 2 decimal places",
                )
            )
            continue

        try:
            settled_at = datetime.fromisoformat(settled_at_text)
        except ValueError:
            errors.append(
                RowError(
                    line_number,
                    f"invalid settled_at: {settled_at_text}",
                )
            )
            continue

        if settled_at.tzinfo is None or settled_at.utcoffset() is None:
            errors.append(
                RowError(
                    line_number,
                    "settled_at must include a timezone offset",
                )
            )
            continue

        rows.append(
            SettlementRow(
                payment_ref=payment_ref,
                biller_code=biller_code,
                biller_reference=biller_reference,
                amount=amount,
                status=cast(Literal["SUCCESS", "FAILED"], status_text),
                settled_at=settled_at,
            )
        )

    return rows, errors
