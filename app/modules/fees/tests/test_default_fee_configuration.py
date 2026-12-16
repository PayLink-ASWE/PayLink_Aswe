# Owner: P3 | default fee configuration tests
"""Verify the seeded default fee rules through the real FeeService strategies."""

from __future__ import annotations

import asyncio
from datetime import datetime
from decimal import Decimal

from app.modules.catalog.seed import DEFAULT_FEE_RULES, SeedFeeRule
from app.modules.fees.contracts import (
    FeeQuoteRequest,
    FeeRuleSpec,
    FeeStrategyType,
)
from app.modules.fees.service import FeeService


def _rule_spec(rule: SeedFeeRule, rule_id: str) -> FeeRuleSpec:
    return FeeRuleSpec(
        rule_id=rule_id,
        strategy_type=rule.strategy_type,
        fixed_amount=rule.fixed_amount,
        percentage_rate=rule.percentage_rate,
        min_fee=rule.min_fee,
        tier_threshold=rule.tier_threshold,
        tier_below_fee=rule.tier_below_fee,
        tier_above_fee=rule.tier_above_fee,
    )


def _seed_rule(*, biller_code: str | None = None, category: str | None = None) -> SeedFeeRule:
    for rule in DEFAULT_FEE_RULES:
        if biller_code is not None and rule.biller_code == biller_code:
            return rule
        if category is not None and rule.category == category:
            return rule
    raise AssertionError(
        f"No default fee rule for biller={biller_code!r} category={category!r}"
    )


class _SeedFeeRepository:
    """Resolve the rate card exactly as the persisted biller-level rules would."""

    def __init__(self) -> None:
        self._rules = {
            "ELECTROCO": _rule_spec(
                _seed_rule(biller_code="ELECTROCO"), "seed-electroco"
            ),
            "AQUACO": _rule_spec(
                _seed_rule(biller_code="AQUACO"), "seed-aquaco"
            ),
            "TOPUPNET": _rule_spec(
                _seed_rule(biller_code="TOPUPNET"), "seed-topupnet"
            ),
            # A future Internet biller (e.g. NetCo) receives the tiered rule.
            "NETCO": _rule_spec(
                _seed_rule(category="INTERNET"), "seed-internet"
            ),
        }

    async def get_active_rule(
        self,
        *,
        biller_code: str,
        service_code: str | None = None,
        quoted_at: datetime | None = None,
    ) -> FeeRuleSpec | None:
        _ = (service_code, quoted_at)
        return self._rules.get(biller_code.strip().upper())


def _quote(
    biller_code: str,
    category: str,
    bill_amount: str,
):
    return asyncio.run(
        FeeService(_SeedFeeRepository()).quote(
            FeeQuoteRequest(
                biller_code=biller_code,
                category=category,
                bill_amount=Decimal(bill_amount),
            )
        )
    )


def test_electricity_default_fee_is_fixed_2_50() -> None:
    quote = _quote("ELECTROCO", "ELECTRICITY", "350.00")

    assert quote.fee_amount == Decimal("2.50")
    assert quote.bill_amount == Decimal("350.00")
    assert quote.total_amount == Decimal("352.50")
    assert quote.applied_strategy is FeeStrategyType.FIXED
    assert quote.applied_rule_id == "seed-electroco"


def test_water_default_fee_is_fixed_2_50() -> None:
    quote = _quote("AQUACO", "WATER", "120.00")

    assert quote.fee_amount == Decimal("2.50")
    assert quote.total_amount == Decimal("122.50")
    assert quote.applied_strategy is FeeStrategyType.FIXED


def test_mobile_default_fee_is_1_5_percent_with_1_00_minimum() -> None:
    above_floor = _quote("TOPUPNET", "MOBILE", "100.00")
    assert above_floor.fee_amount == Decimal("1.50")
    assert above_floor.total_amount == Decimal("101.50")
    assert above_floor.applied_strategy is FeeStrategyType.PERCENTAGE

    clamped = _quote("TOPUPNET", "MOBILE", "10.00")
    assert clamped.fee_amount == Decimal("1.00")
    assert clamped.total_amount == Decimal("11.00")


def test_internet_default_tier_boundary_at_exactly_200_and_above() -> None:
    at_threshold = _quote("NETCO", "INTERNET", "200.00")
    assert at_threshold.fee_amount == Decimal("2.00")
    assert at_threshold.total_amount == Decimal("202.00")
    assert at_threshold.applied_strategy is FeeStrategyType.TIERED

    just_above = _quote("NETCO", "INTERNET", "200.01")
    assert just_above.fee_amount == Decimal("4.00")
    assert just_above.total_amount == Decimal("204.01")

    well_above = _quote("NETCO", "INTERNET", "500.00")
    assert well_above.fee_amount == Decimal("4.00")
    assert well_above.total_amount == Decimal("504.00")


def test_default_fee_constants_are_decimal_values() -> None:
    electricity = _seed_rule(biller_code="ELECTROCO")
    assert electricity.fixed_amount == Decimal("2.50")

    mobile = _seed_rule(biller_code="TOPUPNET")
    assert mobile.percentage_rate == Decimal("0.0150")
    assert mobile.min_fee == Decimal("1.00")

    internet = _seed_rule(category="INTERNET")
    assert internet.tier_threshold == Decimal("200.00")
    assert internet.tier_below_fee == Decimal("2.00")
    assert internet.tier_above_fee == Decimal("4.00")

    for rule in DEFAULT_FEE_RULES:
        for value in (
            rule.fixed_amount,
            rule.percentage_rate,
            rule.min_fee,
            rule.tier_threshold,
            rule.tier_below_fee,
            rule.tier_above_fee,
        ):
            assert value is None or isinstance(value, Decimal)
