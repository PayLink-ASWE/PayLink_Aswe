# Owner: P3 | fees service
"""Fee quotation application service implementing FeePort."""

from __future__ import annotations

from app.core.money import Money
from app.modules.fees.contracts import (
    FeePort,
    FeeQuoteRequest,
    FeeQuoteResult,
    FeeRuleNotFoundError,
    FeeStrategyType,
)
from app.modules.fees.repository import FeeRepositoryProtocol
from app.modules.fees.strategies import (
    FeeStrategyRegistry,
    build_default_strategy_registry,
    is_promotion_active,
)


class FeeService(FeePort):
    """Fee quotation service delegating calculation to registered FeeStrategy instances."""

    def __init__(
        self,
        repository: FeeRepositoryProtocol,
        strategies: FeeStrategyRegistry | None = None,
    ) -> None:
        self._repository = repository
        self._strategies = strategies or build_default_strategy_registry()

    async def quote(self, request: FeeQuoteRequest) -> FeeQuoteResult:
        """Calculate service fee and total EGP amount for the requested bill."""
        rule = await self._repository.get_active_rule(
            biller_code=request.biller_code,
            service_code=request.service_code,
            quoted_at=request.quoted_at,
        )
        if rule is None:
            raise FeeRuleNotFoundError(
                f"No active fee rule found for biller '{request.biller_code}' "
                f"(category '{request.category}')."
            )

        promo_active = is_promotion_active(rule, request.quoted_at)
        effective_strategy_type = (
            FeeStrategyType.PROMOTION if promo_active else rule.strategy_type
        )
        strategy = self._strategies.get(effective_strategy_type)
        bill_money = Money.from_value(request.bill_amount)
        fee_money = strategy.calculate(
            bill_money,
            rule,
            quoted_at=request.quoted_at,
        )
        total_money = bill_money + fee_money

        return FeeQuoteResult(
            bill_amount=bill_money.to_decimal(),
            fee_amount=fee_money.to_decimal(),
            total_amount=total_money.to_decimal(),
            currency=request.currency,
            applied_strategy=strategy.strategy_type,
            applied_rule_id=rule.rule_id,
            is_promotional=promo_active,
        )
