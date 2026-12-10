# Owner: P3 | fee strategies unit tests
"""Focused unit tests for all four PayLink fee strategies and FeeService."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.core.money import Money
from app.modules.fees import (
    FeeConfigurationError,
    FeePort,
    FeeQuoteRequest,
    FeeRuleNotFoundError,
    FeeRuleSpec,
    FeeService,
    FeeStrategy,
    FeeStrategyType,
    FixedFeeStrategy,
    PercentageFeeStrategy,
    PromotionFeeStrategy,
    TieredFeeStrategy,
)


class _InMemoryFeeRepo:
    """In-memory FeeRepositoryProtocol returning configured rules by biller_code."""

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


def test_all_four_fee_strategies_satisfy_protocol() -> None:
    for strategy in (
        FixedFeeStrategy(),
        PercentageFeeStrategy(),
        TieredFeeStrategy(),
        PromotionFeeStrategy(),
    ):
        assert isinstance(strategy, FeeStrategy)


def test_fixed_fee_strategy_and_zero_fee_boundary() -> None:
    repo = _InMemoryFeeRepo(
        {
            "ELECTROCO": FeeRuleSpec(
                rule_id="elec-fixed",
                strategy_type=FeeStrategyType.FIXED,
                fixed_amount=Decimal("2.50"),
            ),
            "FREEBILL": FeeRuleSpec(
                rule_id="zero-fixed",
                strategy_type=FeeStrategyType.FIXED,
                fixed_amount=Decimal("0.00"),
            ),
        }
    )
    service = FeeService(repo)
    assert isinstance(service, FeePort)

    res = asyncio.run(
        service.quote(
            FeeQuoteRequest(
                biller_code="ELECTROCO",
                category="ELECTRICITY",
                bill_amount=Decimal("350.00"),
            )
        )
    )
    assert res.fee_amount == Decimal("2.50")
    assert res.total_amount == Decimal("352.50")
    assert res.applied_strategy is FeeStrategyType.FIXED
    assert res.applied_rule_id == "elec-fixed"
    assert res.is_promotional is False

    zero_res = asyncio.run(
        service.quote(
            FeeQuoteRequest(
                biller_code="FREEBILL",
                category="WATER",
                bill_amount=Decimal("5.00"),
            )
        )
    )
    assert zero_res.fee_amount == Decimal("0.00")
    assert zero_res.total_amount == Decimal("5.00")


def test_percentage_fee_strategy_enforces_min_fee_and_exact_decimal_rounding() -> None:
    repo = _InMemoryFeeRepo(
        {
            "TOPUPNET": FeeRuleSpec(
                rule_id="mobile-pct",
                strategy_type=FeeStrategyType.PERCENTAGE,
                percentage_rate=Decimal("0.0150"),
                min_fee=Decimal("1.00"),
            )
        }
    )
    service = FeeService(repo)

    # 10.00 * 0.015 = 0.15 -> clamped up to min_fee 1.00
    low = asyncio.run(
        service.quote(
            FeeQuoteRequest(
                biller_code="TOPUPNET",
                category="MOBILE",
                bill_amount=Decimal("10.00"),
            )
        )
    )
    assert low.fee_amount == Decimal("1.00")
    assert low.total_amount == Decimal("11.00")
    assert low.applied_strategy is FeeStrategyType.PERCENTAGE

    # 100.00 * 0.015 = 1.50 -> above min_fee
    mid = asyncio.run(
        service.quote(
            FeeQuoteRequest(
                biller_code="TOPUPNET",
                category="MOBILE",
                bill_amount=Decimal("100.00"),
            )
        )
    )
    assert mid.fee_amount == Decimal("1.50")
    assert mid.total_amount == Decimal("101.50")

    # 15.00 * 0.015 = 0.225 -> rounded via Money (ROUND_HALF_EVEN -> 0.22), clamped to 1.00
    # 75.00 * 0.015 = 1.125 -> ROUND_HALF_EVEN -> 1.12
    tie = asyncio.run(
        service.quote(
            FeeQuoteRequest(
                biller_code="TOPUPNET",
                category="MOBILE",
                bill_amount=Decimal("75.00"),
            )
        )
    )
    assert tie.fee_amount == Decimal("1.12")
    assert tie.total_amount == Decimal("76.12")


def test_tiered_fee_strategy_handles_exact_threshold_and_above() -> None:
    repo = _InMemoryFeeRepo(
        {
            "NETCO": FeeRuleSpec(
                rule_id="internet-tiered",
                strategy_type=FeeStrategyType.TIERED,
                tier_threshold=Decimal("200.00"),
                tier_below_fee=Decimal("2.00"),
                tier_above_fee=Decimal("4.00"),
            )
        }
    )
    service = FeeService(repo)

    at_threshold = asyncio.run(
        service.quote(
            FeeQuoteRequest(
                biller_code="NETCO",
                category="INTERNET",
                bill_amount=Decimal("200.00"),
            )
        )
    )
    assert at_threshold.fee_amount == Decimal("2.00")
    assert at_threshold.total_amount == Decimal("202.00")
    assert at_threshold.applied_strategy is FeeStrategyType.TIERED

    above_threshold = asyncio.run(
        service.quote(
            FeeQuoteRequest(
                biller_code="NETCO",
                category="INTERNET",
                bill_amount=Decimal("200.01"),
            )
        )
    )
    assert above_threshold.fee_amount == Decimal("4.00")
    assert above_threshold.total_amount == Decimal("204.01")


def test_promotion_fee_strategy_active_window_and_fallback() -> None:
    start = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    end = datetime(2026, 12, 31, 23, 59, tzinfo=UTC)
    repo = _InMemoryFeeRepo(
        {
            "ELECTROCO": FeeRuleSpec(
                rule_id="elec-promo",
                strategy_type=FeeStrategyType.FIXED,
                fixed_amount=Decimal("2.50"),
                is_promotional=True,
                promo_start_date=start,
                promo_end_date=end,
            )
        }
    )
    service = FeeService(repo)

    for active_ts in (start, datetime(2026, 12, 15, 12, 0, tzinfo=UTC), end):
        promo_res = asyncio.run(
            service.quote(
                FeeQuoteRequest(
                    biller_code="ELECTROCO",
                    category="ELECTRICITY",
                    bill_amount=Decimal("150.00"),
                    quoted_at=active_ts,
                )
            )
        )
        assert promo_res.fee_amount == Decimal("0.00")
        assert promo_res.total_amount == Decimal("150.00")
        assert promo_res.applied_strategy is FeeStrategyType.PROMOTION
        assert promo_res.is_promotional is True

    after_res = asyncio.run(
        service.quote(
            FeeQuoteRequest(
                biller_code="ELECTROCO",
                category="ELECTRICITY",
                bill_amount=Decimal("150.00"),
                quoted_at=end + timedelta(minutes=1),
            )
        )
    )
    assert after_res.fee_amount == Decimal("2.50")
    assert after_res.total_amount == Decimal("152.50")
    assert after_res.applied_strategy is FeeStrategyType.FIXED
    assert after_res.is_promotional is False


@pytest.mark.parametrize(
    ("strategy", "rule"),
    [
        (
            FixedFeeStrategy(),
            FeeRuleSpec(rule_id="bad-fixed-none", strategy_type=FeeStrategyType.FIXED),
        ),
        (
            FixedFeeStrategy(),
            FeeRuleSpec(
                rule_id="bad-fixed-neg",
                strategy_type=FeeStrategyType.FIXED,
                fixed_amount=Decimal("-1.00"),
            ),
        ),
        (
            PercentageFeeStrategy(),
            FeeRuleSpec(
                rule_id="bad-pct-none", strategy_type=FeeStrategyType.PERCENTAGE
            ),
        ),
        (
            PercentageFeeStrategy(),
            FeeRuleSpec(
                rule_id="bad-pct-range",
                strategy_type=FeeStrategyType.PERCENTAGE,
                percentage_rate=Decimal("1.5000"),
            ),
        ),
        (
            PercentageFeeStrategy(),
            FeeRuleSpec(
                rule_id="bad-pct-min",
                strategy_type=FeeStrategyType.PERCENTAGE,
                percentage_rate=Decimal("0.0150"),
                min_fee=Decimal("-0.50"),
            ),
        ),
        (
            TieredFeeStrategy(),
            FeeRuleSpec(rule_id="bad-tier-none", strategy_type=FeeStrategyType.TIERED),
        ),
        (
            TieredFeeStrategy(),
            FeeRuleSpec(
                rule_id="bad-tier-zero",
                strategy_type=FeeStrategyType.TIERED,
                tier_threshold=Decimal("0.00"),
                tier_below_fee=Decimal("2.00"),
                tier_above_fee=Decimal("4.00"),
            ),
        ),
        (
            TieredFeeStrategy(),
            FeeRuleSpec(
                rule_id="bad-tier-neg",
                strategy_type=FeeStrategyType.TIERED,
                tier_threshold=Decimal("200.00"),
                tier_below_fee=Decimal("-1.00"),
                tier_above_fee=Decimal("4.00"),
            ),
        ),
        (
            PromotionFeeStrategy(),
            FeeRuleSpec(
                rule_id="bad-promo-dates",
                strategy_type=FeeStrategyType.PROMOTION,
                is_promotional=True,
                promo_start_date=datetime(2026, 12, 10, tzinfo=UTC),
                promo_end_date=datetime(2026, 12, 1, tzinfo=UTC),
            ),
        ),
    ],
)
def test_invalid_fee_configurations_raise_configuration_error(
    strategy: object,
    rule: FeeRuleSpec,
) -> None:
    assert isinstance(strategy, FeeStrategy)
    with pytest.raises(FeeConfigurationError):
        strategy.calculate(Money(Decimal("100.00")), rule)


def test_fee_service_rejects_invalid_inputs_and_missing_rules() -> None:
    with pytest.raises(ValidationError):
        FeeQuoteRequest(
            biller_code="ELECTROCO",
            category="ELECTRICITY",
            bill_amount=100.0,  # type: ignore[arg-type]
        )

    service = FeeService(_InMemoryFeeRepo({}))
    with pytest.raises(FeeRuleNotFoundError):
        asyncio.run(
            service.quote(
                FeeQuoteRequest(
                    biller_code="MISSING",
                    category="ELECTRICITY",
                    bill_amount=Decimal("100.00"),
                )
            )
        )
