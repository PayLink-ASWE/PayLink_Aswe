# Owner: P3 | fees package marker
"""Fees module public exports."""

from app.modules.fees.contracts import (
    FeeConfigurationError,
    FeePort,
    FeeQuoteRequest,
    FeeQuoteResult,
    FeeRuleNotFoundError,
    FeeRuleSpec,
    FeeStrategyType,
)
from app.modules.fees.repository import FeeRepositoryProtocol, SqlAlchemyFeeRepository
from app.modules.fees.service import FeeService
from app.modules.fees.strategies import (
    FeeStrategy,
    FeeStrategyRegistry,
    FixedFeeStrategy,
    PercentageFeeStrategy,
    PromotionFeeStrategy,
    TieredFeeStrategy,
    build_default_strategy_registry,
    is_promotion_active,
)

__all__ = [
    "FeeConfigurationError",
    "FeePort",
    "FeeQuoteRequest",
    "FeeQuoteResult",
    "FeeRepositoryProtocol",
    "FeeRuleNotFoundError",
    "FeeRuleSpec",
    "FeeService",
    "FeeStrategy",
    "FeeStrategyRegistry",
    "FeeStrategyType",
    "FixedFeeStrategy",
    "PercentageFeeStrategy",
    "PromotionFeeStrategy",
    "SqlAlchemyFeeRepository",
    "TieredFeeStrategy",
    "build_default_strategy_registry",
    "is_promotion_active",
]
