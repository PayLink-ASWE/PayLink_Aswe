# Owner: P3 | fees package marker
"""Fees module public exports."""

from app.modules.fees.contracts import (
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
    build_default_strategy_registry,
)

__all__ = [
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
    "SqlAlchemyFeeRepository",
    "build_default_strategy_registry",
]
