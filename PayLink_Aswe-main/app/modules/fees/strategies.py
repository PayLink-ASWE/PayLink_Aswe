# Owner: P3 | fees strategies
"""Fee strategy interface, registry, and all four fee calculation strategies."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Protocol, runtime_checkable

from app.core.money import Money
from app.modules.fees.contracts import (
    FeeConfigurationError,
    FeeRuleSpec,
    FeeStrategyType,
)


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def is_promotion_active(rule: FeeRuleSpec, quoted_at: datetime) -> bool:
    """Return True if rule is promotional and quoted_at falls inside its window."""
    if not rule.is_promotional:
        return False
    start = _ensure_utc(rule.promo_start_date) if rule.promo_start_date else None
    end = _ensure_utc(rule.promo_end_date) if rule.promo_end_date else None
    if start is not None and end is not None and start > end:
        raise FeeConfigurationError(
            f"Fee rule {rule.rule_id!r} has promo_start_date after promo_end_date."
        )
    at = _ensure_utc(quoted_at)
    if start is not None and at < start:
        return False
    return not (end is not None and at > end)


@runtime_checkable
class FeeStrategy(Protocol):
    """Strategy interface for calculating service fees in exact EGP Money."""

    @property
    def strategy_type(self) -> FeeStrategyType:
        """Identifier of the fee strategy implemented by this class."""
        ...

    def calculate(
        self,
        bill_amount: Money,
        rule: FeeRuleSpec,
        *,
        quoted_at: datetime | None = None,
    ) -> Money:
        """Calculate the service fee for bill_amount using rule."""
        ...


class FixedFeeStrategy:
    """Fixed fee strategy (e.g., 2.50 EGP for Electricity/Water configured via rule)."""

    @property
    def strategy_type(self) -> FeeStrategyType:
        return FeeStrategyType.FIXED

    def calculate(
        self,
        bill_amount: Money,
        rule: FeeRuleSpec,
        *,
        quoted_at: datetime | None = None,
    ) -> Money:
        """Return the configured fixed fee amount from the rule."""
        _ = (bill_amount, quoted_at)
        if rule.fixed_amount is None:
            raise FeeConfigurationError(
                f"Fee rule {rule.rule_id!r} requires fixed_amount for FIXED strategy."
            )
        if rule.fixed_amount < Decimal("0.00"):
            raise FeeConfigurationError(
                f"Fee rule {rule.rule_id!r} fixed_amount cannot be negative."
            )
        return Money.from_value(rule.fixed_amount)


class PercentageFeeStrategy:
    """Percentage fee strategy with optional minimum floor (e.g., Mobile Top-Up)."""

    @property
    def strategy_type(self) -> FeeStrategyType:
        return FeeStrategyType.PERCENTAGE

    def calculate(
        self,
        bill_amount: Money,
        rule: FeeRuleSpec,
        *,
        quoted_at: datetime | None = None,
    ) -> Money:
        """Compute bill_amount * percentage_rate rounded to EGP, clamped by min_fee."""
        _ = quoted_at
        if rule.percentage_rate is None:
            raise FeeConfigurationError(
                f"Fee rule {rule.rule_id!r} requires percentage_rate for PERCENTAGE strategy."
            )
        if not (Decimal("0.0000") <= rule.percentage_rate <= Decimal("1.0000")):
            raise FeeConfigurationError(
                f"Fee rule {rule.rule_id!r} percentage_rate must be between 0 and 1."
            )
        calculated = bill_amount.multiply(rule.percentage_rate)
        if rule.min_fee is not None:
            if rule.min_fee < Decimal("0.00"):
                raise FeeConfigurationError(
                    f"Fee rule {rule.rule_id!r} min_fee cannot be negative."
                )
            floor = Money.from_value(rule.min_fee)
            if calculated < floor:
                return floor
        return calculated


class TieredFeeStrategy:
    """Tiered fee strategy comparing bill_amount against rule.tier_threshold."""

    @property
    def strategy_type(self) -> FeeStrategyType:
        return FeeStrategyType.TIERED

    def calculate(
        self,
        bill_amount: Money,
        rule: FeeRuleSpec,
        *,
        quoted_at: datetime | None = None,
    ) -> Money:
        """Return tier_below_fee when bill_amount <= tier_threshold, else tier_above_fee."""
        _ = quoted_at
        if (
            rule.tier_threshold is None
            or rule.tier_below_fee is None
            or rule.tier_above_fee is None
        ):
            raise FeeConfigurationError(
                f"Fee rule {rule.rule_id!r} requires tier_threshold, tier_below_fee, "
                "and tier_above_fee for TIERED strategy."
            )
        if rule.tier_threshold <= Decimal("0.00"):
            raise FeeConfigurationError(
                f"Fee rule {rule.rule_id!r} tier_threshold must be strictly positive."
            )
        if (
            rule.tier_below_fee < Decimal("0.00")
            or rule.tier_above_fee < Decimal("0.00")
        ):
            raise FeeConfigurationError(
                f"Fee rule {rule.rule_id!r} tier fees cannot be negative."
            )
        threshold = Money.from_value(rule.tier_threshold)
        if bill_amount <= threshold:
            return Money.from_value(rule.tier_below_fee)
        return Money.from_value(rule.tier_above_fee)


class PromotionFeeStrategy:
    """Promotional fee waiver strategy returning 0.00 EGP during active promo window."""

    @property
    def strategy_type(self) -> FeeStrategyType:
        return FeeStrategyType.PROMOTION

    def calculate(
        self,
        bill_amount: Money,
        rule: FeeRuleSpec,
        *,
        quoted_at: datetime | None = None,
    ) -> Money:
        """Return 0.00 EGP when the promotion window is active at quoted_at."""
        _ = bill_amount
        eval_time = quoted_at or datetime.now(UTC)
        if not is_promotion_active(rule, eval_time):
            raise FeeConfigurationError(
                f"Fee rule {rule.rule_id!r} promotion is not active at {eval_time.isoformat()}."
            )
        return Money.zero()


class FeeStrategyRegistry:
    """Registry mapping FeeStrategyType to FeeStrategy implementations."""

    def __init__(self, strategies: Iterable[FeeStrategy] = ()) -> None:
        self._strategies: dict[FeeStrategyType, FeeStrategy] = {}
        for strategy in strategies:
            self.register(strategy)

    def register(self, strategy: FeeStrategy) -> None:
        """Register or replace a strategy implementation by its strategy_type."""
        self._strategies[strategy.strategy_type] = strategy

    def get(self, strategy_type: FeeStrategyType) -> FeeStrategy:
        """Return registered strategy or raise NotImplementedError if unregistered."""
        strategy = self._strategies.get(strategy_type)
        if strategy is None:
            raise NotImplementedError(
                f"Fee strategy {strategy_type.value!r} is not registered."
            )
        return strategy

    def registered_types(self) -> tuple[FeeStrategyType, ...]:
        """Return all currently registered strategy types."""
        return tuple(self._strategies.keys())


def build_default_strategy_registry() -> FeeStrategyRegistry:
    """Build the full strategy registry containing all four PayLink fee strategies."""
    return FeeStrategyRegistry(
        [
            FixedFeeStrategy(),
            PercentageFeeStrategy(),
            TieredFeeStrategy(),
            PromotionFeeStrategy(),
        ]
    )
