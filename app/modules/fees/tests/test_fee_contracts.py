# Owner: P3 | fees contract tests
"""Focused contract tests for FeePort and exact Decimal fee DTOs."""

from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.modules.fees.contracts import (
    FeePort,
    FeeQuoteRequest,
    FeeQuoteResult,
    FeeStrategyType,
)


class _StubFixedFeeService:
    """In-memory test double implementing FeePort."""

    async def quote(self, request: FeeQuoteRequest) -> FeeQuoteResult:
        fee = Decimal("2.50")
        return FeeQuoteResult(
            bill_amount=request.bill_amount,
            fee_amount=fee,
            total_amount=request.bill_amount + fee,
            applied_strategy=FeeStrategyType.FIXED,
            applied_rule_id="stub-fixed",
        )


def test_fee_quote_dtos_when_valid_decimal_then_preserve_exact_precision() -> None:
    req = FeeQuoteRequest(
        biller_code="ELECTROCO",
        category="ELECTRICITY",
        service_code="POSTPAID_ELECTRICITY",
        bill_amount=Decimal("350.00"),
    )
    assert req.bill_amount == Decimal("350.00")
    assert req.currency == "EGP"

    service = _StubFixedFeeService()
    assert isinstance(service, FeePort)

    result = asyncio.run(service.quote(req))
    assert isinstance(result.fee_amount, Decimal)
    assert isinstance(result.total_amount, Decimal)
    assert result.fee_amount == Decimal("2.50")
    assert result.total_amount == Decimal("352.50")
    assert result.applied_strategy is FeeStrategyType.FIXED


@pytest.mark.parametrize("bad_amount", [350.0, 2.5, True, "0.00", "-10.00", "10.999"])
def test_fee_quote_request_when_float_or_invalid_decimal_then_rejected(
    bad_amount: object,
) -> None:
    with pytest.raises(ValidationError):
        FeeQuoteRequest(
            biller_code="ELECTROCO",
            category="ELECTRICITY",
            bill_amount=bad_amount,  # type: ignore[arg-type]
        )


def test_fee_quote_result_when_total_mismatch_then_rejected() -> None:
    with pytest.raises(ValidationError):
        FeeQuoteResult(
            bill_amount=Decimal("100.00"),
            fee_amount=Decimal("2.50"),
            total_amount=Decimal("105.00"),
            applied_strategy=FeeStrategyType.FIXED,
        )

    with pytest.raises(ValidationError):
        FeeQuoteResult(
            bill_amount=Decimal("100.00"),
            fee_amount=2.5,  # type: ignore[arg-type]
            total_amount=Decimal("102.50"),
            applied_strategy=FeeStrategyType.FIXED,
        )
