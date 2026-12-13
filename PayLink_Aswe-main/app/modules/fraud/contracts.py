# Owner: P1/P2 | fraud contracts
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable

from app.core.money import Money


@dataclass(frozen=True, slots=True)
class RuleEvaluation:
    """Result of evaluating an individual rule in the fraud chain."""

    rule_name: str
    passed: bool
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class FraudCheckContext:
    """Input context passed by Payment orchestration to FraudPort.check()."""

    customer_id: int
    bill_amount: Money
    service_fee: Money
    total_amount: Money
    biller_code: str
    service_code: str
    checked_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class FraudCheckResult:
    """Outcome of running the pre-payment fraud Chain of Responsibility."""

    allowed: bool
    reason: str | None = None
    failed_rule: str | None = None
    blocked_until: datetime | None = None
    evaluations: tuple[RuleEvaluation, ...] = ()


@runtime_checkable
class FraudPort(Protocol):
    """Public interface exposed by the Fraud module to Payment orchestration."""

    async def check(self, context: FraudCheckContext) -> FraudCheckResult: ...
