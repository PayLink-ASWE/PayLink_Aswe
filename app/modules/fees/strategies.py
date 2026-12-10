# Owner: P3 | fees strategies
"""Fee strategy interface, registry, and initial strategy skeleton."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Protocol, runtime_checkable

from app.core.money import Money
from app.modules.fees.contracts import FeeRuleSpec, FeeStrategyType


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
    """Initial fixed-fee strategy skeleton reading rule.fixed_amount."""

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
            raise ValueError(
                f"Fee rule {rule.rule_id!r} requires fixed_amount for FIXED strategy."
            )
        return Money.from_value(rule.fixed_amount)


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
        """Return registered strategy or raise NotImplementedError if not yet built."""
        strategy = self._strategies.get(strategy_type)
        if strategy is None:
            raise NotImplementedError(
                f"Fee strategy {strategy_type.value!r} is not implemented in the Day 2 skeleton."
            )
        return strategy

    def registered_types(self) -> tuple[FeeStrategyType, ...]:
        """Return all currently registered strategy types."""
        return tuple(self._strategies.keys())


def build_default_strategy_registry() -> FeeStrategyRegistry:
    """Build the initial Day 2 strategy registry (additional strategies added on Day 3)."""
    return FeeStrategyRegistry([FixedFeeStrategy()])
