# Owner: P4 | reconciliation tests
"""Tests for settlement parsing, matching and reporting."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal

import pytest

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
    build_report,
    report_to_csv,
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
_DEFAULT_SETTLED_AT = datetime(2026, 1, 1, tzinfo=UTC)


def _csv_text(*rows: str, header: str = _CSV_HEADER) -> str:
    return "\n".join([header, *rows]) + "\n"


def _parse_fixture() -> tuple[list[SettlementRow], list[RowError]]:
    return parse_settlement(_FIXTURE_PATH.read_text(encoding="utf-8"))


def _settlement_row(
    payment_ref: str = "pay-1",
    biller_code: str = "BILLER-1",
    biller_reference: str = "BR-1",
    amount: Decimal | None = None,
    status: Literal["SUCCESS", "FAILED"] = "SUCCESS",
    settled_at: datetime | None = None,
) -> SettlementRow:
    return SettlementRow(
        payment_ref=payment_ref,
        biller_code=biller_code,
        biller_reference=biller_reference,
        amount=amount if amount is not None else Decimal("10.00"),
        status=status,
        settled_at=settled_at if settled_at is not None else _DEFAULT_SETTLED_AT,
    )


def _payment(
    payment_ref: str = "pay-1",
    amount: Decimal | None = None,
    state: str = "Completed",
    provider_reference: str | None = None,
) -> PaymentSnapshot:
    return PaymentSnapshot(
        payment_ref=payment_ref,
        amount=amount if amount is not None else Decimal("10.00"),
        state=state,
        provider_reference=provider_reference,
    )


def _fixture_payments() -> list[PaymentSnapshot]:
    return [
        _payment("pay-matched", Decimal("100.00"), "Completed"),
        _payment("pay-hc7", Decimal("50.00"), "Failed"),
        _payment("pay-refunded", Decimal("75.50"), "Refunded"),
        _payment("pay-amount", Decimal("199.99"), "Completed"),
        _payment(
            "pay-fallback",
            Decimal("30.00"),
            "Completed",
            "PROV-123",
        ),
        _payment("pay-no-settlement", Decimal("40.00"), "Completed"),
    ]


def test_parse_when_fixture_then_returns_valid_rows_and_expected_row_errors() -> None:
    rows, errors = _parse_fixture()

    assert [row.payment_ref for row in rows] == [
        "pay-matched",
        "pay-hc7",
        "pay-refunded",
        "pay-amount",
        "pay-missing",
        "",
        "pay-matched",
    ]
    assert [error.line_number for error in errors] == [9, 10, 11, 12]
    assert len(errors) == 4
    assert "unknown status" in errors[0].reason
    assert "decimal places" in errors[1].reason
    assert "timezone offset" in errors[2].reason
    assert "payment_ref or biller_reference" in errors[3].reason


@pytest.mark.parametrize(
    "header",
    [
        "pay_ref,biller_code,biller_reference,amount,status,settled_at",
        "biller_code,payment_ref,biller_reference,amount,status,settled_at",
        "Payment_ref,biller_code,biller_reference,amount,status,settled_at",
    ],
    ids=["wrong-name", "wrong-order", "wrong-case"],
)
def test_parse_when_header_is_wrong_then_raises_value_error(header: str) -> None:
    text = _csv_text(
        "pay-1,BILLER-1,BR-1,10.00,SUCCESS,2026-01-01T00:00:00+00:00",
        header=header,
    )

    with pytest.raises(ValueError):
        parse_settlement(text)


def test_parse_when_text_starts_with_bom_then_parses_row() -> None:
    text = "\ufeff" + _csv_text(
        "pay-1,BILLER-1,BR-1,10.00,SUCCESS,2026-01-01T00:00:00+00:00"
    )

    rows, errors = parse_settlement(text)

    assert len(rows) == 1
    assert errors == []


def test_parse_when_text_uses_crlf_then_parses_row() -> None:
    text = _csv_text(
        "pay-1,BILLER-1,BR-1,10.00,SUCCESS,2026-01-01T00:00:00+00:00"
    ).replace("\n", "\r\n")

    rows, errors = parse_settlement(text)

    assert len(rows) == 1
    assert errors == []


@pytest.mark.parametrize(
    "amount",
    ["10.005", "-5", "abc", "NaN", "Infinity"],
)
def test_parse_when_amount_is_invalid_then_returns_row_error(amount: str) -> None:
    text = _csv_text(
        f"pay-1,BILLER-1,BR-1,{amount},SUCCESS,2026-01-01T00:00:00+00:00"
    )

    rows, errors = parse_settlement(text)

    assert rows == []
    assert len(errors) == 1
    assert errors[0].line_number == 2
    assert "amount" in errors[0].reason


def test_parse_when_row_has_wrong_column_count_then_returns_row_error() -> None:
    text = _csv_text("pay-1,BILLER-1,BR-1,10.00,SUCCESS")

    rows, errors = parse_settlement(text)

    assert rows == []
    assert len(errors) == 1
    assert errors[0].line_number == 2
    assert "columns" in errors[0].reason


def test_parse_when_settled_at_is_naive_then_returns_row_error() -> None:
    text = _csv_text(
        "pay-1,BILLER-1,BR-1,10.00,SUCCESS,2026-01-01T00:00:00"
    )

    rows, errors = parse_settlement(text)

    assert rows == []
    assert len(errors) == 1
    assert "timezone offset" in errors[0].reason


def test_parse_when_settled_at_has_offset_then_parses_row() -> None:
    text = _csv_text(
        "pay-1,BILLER-1,BR-1,10.00,SUCCESS,2026-01-01T00:00:00+02:00"
    )

    rows, errors = parse_settlement(text)

    assert errors == []
    assert len(rows) == 1
    assert rows[0].settled_at.utcoffset() == timedelta(hours=2)


def test_parse_when_amount_is_valid_then_returns_decimal_not_float() -> None:
    text = _csv_text(
        "pay-1,BILLER-1,BR-1,10.25,SUCCESS,2026-01-01T00:00:00+00:00"
    )

    rows, errors = parse_settlement(text)

    assert errors == []
    assert len(rows) == 1
    assert isinstance(rows[0].amount, Decimal)
    assert not isinstance(rows[0].amount, float)
    assert rows[0].amount == Decimal("10.25")


def test_match_when_fixture_and_payments_then_produces_every_category() -> None:
    rows, _ = _parse_fixture()

    items = match(rows, _fixture_payments())

    assert {item.category for item in items} == set(MatchCategory)


def test_match_when_settlement_success_and_payment_failed_then_status_mismatch_and_payment_unchanged() -> None:
    rows, _ = _parse_fixture()
    row = next(row for row in rows if row.payment_ref == "pay-hc7")
    payment = _payment("pay-hc7", Decimal("50.00"), "Failed")
    before = (
        payment.payment_ref,
        payment.amount,
        payment.state,
        payment.provider_reference,
    )

    items = match([row], [payment])

    assert len(items) == 1
    assert items[0].category is MatchCategory.STATUS_MISMATCH
    assert items[0].settlement == row
    assert items[0].payment == payment
    assert (
        payment.payment_ref,
        payment.amount,
        payment.state,
        payment.provider_reference,
    ) == before


def test_match_when_settlement_failed_and_payment_refunded_then_matched() -> None:
    row = _settlement_row(
        payment_ref="pay-1",
        amount=Decimal("10.00"),
        status="FAILED",
    )
    payment = _payment("pay-1", Decimal("10.00"), "Refunded")

    items = match([row], [payment])

    assert [item.category for item in items] == [MatchCategory.MATCHED]


def test_match_when_settlement_row_and_payment_unknown_then_status_mismatch() -> None:
    row = _settlement_row(payment_ref="pay-1", status="SUCCESS")
    payment = _payment("pay-1", state="Unknown")

    items = match([row], [payment])

    assert len(items) == 1
    assert items[0].category is MatchCategory.STATUS_MISMATCH


def test_match_when_settlement_row_and_payment_rejected_then_status_mismatch() -> None:
    row = _settlement_row(payment_ref="pay-1", status="SUCCESS")
    payment = _payment("pay-1", state="Rejected")

    items = match([row], [payment])

    assert len(items) == 1
    assert items[0].category is MatchCategory.STATUS_MISMATCH


@pytest.mark.parametrize(
    "state",
    ["Completed", "Failed", "Unknown", "Refunded"],
)
def test_match_when_payment_without_settlement_is_reconcilable_then_missing_at_biller(
    state: str,
) -> None:
    payment = _payment("pay-1", state=state)

    items = match([], [payment])

    assert len(items) == 1
    assert items[0].category is MatchCategory.MISSING_AT_BILLER
    assert items[0].settlement is None
    assert items[0].payment is payment


@pytest.mark.parametrize(
    "state",
    ["Initiated", "FundsHeld", "SentToBiller", "Rejected"],
)
def test_match_when_payment_without_settlement_is_in_flight_or_rejected_then_not_reported(
    state: str,
) -> None:
    payment = _payment("pay-1", state=state)

    items = match([], [payment])

    assert items == []


def test_match_when_payment_ref_empty_and_provider_reference_matches_one_then_matched() -> None:
    row = _settlement_row(
        payment_ref="",
        biller_reference="PROV-1",
        amount=Decimal("10.00"),
        status="SUCCESS",
    )
    payment = _payment(
        "pay-1",
        Decimal("10.00"),
        "Completed",
        "PROV-1",
    )

    items = match([row], [payment])

    assert len(items) == 1
    assert items[0].category is MatchCategory.MATCHED
    assert items[0].payment is payment
    assert items[0].payment_ref == "pay-1"


def test_match_when_payment_ref_empty_and_provider_reference_matches_none_then_missing_at_paylink() -> None:
    row = _settlement_row(
        payment_ref="",
        biller_reference="PROV-1",
    )

    items = match([row], [])

    assert len(items) == 1
    assert items[0].category is MatchCategory.MISSING_AT_PAYLINK
    assert items[0].payment is None


def test_match_when_provider_reference_is_ambiguous_then_status_mismatch_and_no_missing_at_biller() -> None:
    row = _settlement_row(
        payment_ref="",
        biller_reference="PROV-1",
        amount=Decimal("10.00"),
        status="SUCCESS",
    )
    first = _payment(
        "pay-1",
        Decimal("10.00"),
        "Completed",
        "PROV-1",
    )
    second = _payment(
        "pay-2",
        Decimal("10.00"),
        "Completed",
        "PROV-1",
    )

    items = match([row], [first, second])

    assert len(items) == 1
    assert items[0].category is MatchCategory.STATUS_MISMATCH
    assert items[0].note == "ambiguous provider_reference"
    assert items[0].payment is None
    assert all(
        item.category is not MatchCategory.MISSING_AT_BILLER
        for item in items
    )


def test_match_when_settlement_rows_are_duplicates_then_first_matched_and_later_duplicates_status_mismatch() -> None:
    first_row = _settlement_row(
        payment_ref="pay-1",
        amount=Decimal("10.00"),
    )
    second_row = _settlement_row(
        payment_ref="pay-1",
        amount=Decimal("10.00"),
    )
    third_row = _settlement_row(
        payment_ref="pay-1",
        amount=Decimal("10.00"),
    )
    payment = _payment("pay-1", Decimal("10.00"), "Completed")

    items = match([first_row, second_row, third_row], [payment])

    assert [item.category for item in items] == [
        MatchCategory.MATCHED,
        MatchCategory.STATUS_MISMATCH,
        MatchCategory.STATUS_MISMATCH,
    ]
    assert items[0].settlement is first_row
    assert items[1].settlement is second_row
    assert items[2].settlement is third_row
    assert items[1].note == "duplicate settlement row"
    assert items[2].note == "duplicate settlement row"


def test_build_report_when_no_items_then_summary_has_zero_for_every_category() -> None:
    report = build_report([], [])

    assert report.items == []
    assert report.errors == []
    assert set(report.summary) == set(MatchCategory)
    assert len(report.summary) == len(MatchCategory)
    assert all(count == 0 for count in report.summary.values())


def test_report_to_csv_when_report_has_items_then_writes_exact_header_and_one_line_per_item() -> None:
    settlement = _settlement_row(
        payment_ref="pay-1",
        amount=Decimal("10.50"),
        status="SUCCESS",
    )
    payment = _payment("pay-1", Decimal("10.50"), "Completed")
    matched = ReconciliationItem(
        category=MatchCategory.MATCHED,
        payment_ref="pay-1",
        settlement=settlement,
        payment=payment,
        note="",
    )
    missing_payment = _payment("pay-2", Decimal("20.00"), "Completed")
    missing = ReconciliationItem(
        category=MatchCategory.MISSING_AT_BILLER,
        payment_ref="pay-2",
        settlement=None,
        payment=missing_payment,
        note="no settlement row",
    )
    report = build_report([matched, missing], [])

    text = report_to_csv(report)
    lines = text.splitlines()

    assert lines[0] == (
        "category,payment_ref,settlement_amount,paylink_amount,"
        "settlement_status,paylink_state,note"
    )
    assert len(lines) == 3
    assert lines[1] == "MATCHED,pay-1,10.50,10.50,SUCCESS,Completed,"
    assert lines[2] == (
        "MISSING_AT_BILLER,pay-2,,20.00,,Completed,no settlement row"
    )
