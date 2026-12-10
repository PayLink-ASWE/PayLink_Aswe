# Owner: P3 | fees skeleton tests
"""Focused unit tests for the Day 2 Fees module skeleton."""

from __future__ import annotations

import asyncio
from datetime import datetime
from decimal import Decimal

import pytest

from app.modules.fees import (
    FeePort,
    FeeQuoteRequest,
    FeeRepositoryProtocol,
    FeeRuleNotFoundError,
    FeeRuleSpec,
    FeeService,
    FeeStrategy,
    FeeStrategyRegistry,
    FeeStrategyType,
    FixedFeeStrategy,
)


class _InMemoryFeeRepository:
    """In-memory test double implementing FeeRepositoryProtocol."""

    def __init__(self, rules: dict[str, FeeRuleSpec]) -> None:
        self._rules = rules

    async def get_active_rule(
        self,
        *,
        biller_code: str,
        service_code: str | None = None,
        quoted_at: datetime | None = None,
    ) -> FeeRuleSpec | None:
        _ = (service_code, quoted_at)
        return self._rules.get(biller_code.strip().upper())


def test_fee_service_skeleton_quotes_with_fixed_strategy() -> None:
    rule = FeeRuleSpec(
        rule_id="rule-elec-1",
        strategy_type=FeeStrategyType.FIXED,
        fixed_amount=Decimal("2.50"),
    )
    repo = _InMemoryFeeRepository({"ELECTROCO": rule})
    strategy = FixedFeeStrategy()
    service = FeeService(repo)

    assert isinstance(repo, FeeRepositoryProtocol)
    assert isinstance(strategy, FeeStrategy)
    assert isinstance(service, FeePort)

    result = asyncio.run(
        service.quote(
            FeeQuoteRequest(
                biller_code="ELECTROCO",
                category="ELECTRICITY",
                bill_amount=Decimal("200.00"),
            )
        )
    )
    assert result.fee_amount == Decimal("2.50")
    assert result.total_amount == Decimal("202.50")
    assert result.applied_strategy is FeeStrategyType.FIXED
    assert result.applied_rule_id == "rule-elec-1"


def test_fee_service_skeleton_raises_when_rule_missing_or_strategy_deferred() -> None:
    repo = _InMemoryFeeRepository(
        {
            "TOPUPNET": FeeRuleSpec(
                rule_id="rule-tun-pct",
                strategy_type=FeeStrategyType.PERCENTAGE,
                percentage_rate=Decimal("0.0150"),
            )
        }
    )
    service = FeeService(repo, strategies=FeeStrategyRegistry([FixedFeeStrategy()]))

    with pytest.raises(FeeRuleNotFoundError):
        asyncio.run(
            service.quote(
                FeeQuoteRequest(
                    biller_code="UNKNOWN",
                    category="ELECTRICITY",
                    bill_amount=Decimal("100.00"),
                )
            )
        )

    with pytest.raises(NotImplementedError):
        asyncio.run(
            service.quote(
                FeeQuoteRequest(
                    biller_code="TOPUPNET",
                    category="MOBILE",
                    bill_amount=Decimal("100.00"),
                )
            )
        )
