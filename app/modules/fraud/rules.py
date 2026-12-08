# Owner: P1/P2 | fraud rules
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone
from typing import Protocol, runtime_checkable

from app.core.money import Money
from app.modules.accounts.contracts import AccountsPort
from app.modules.fraud.contracts import (
    FraudCheckContext,
    FraudCheckResult,
    RuleEvaluation,
)

EGYPT_TZ = timezone(timedelta(hours=2))


@runtime_checkable
class PaymentActivityPort(Protocol):
    """
    Read-only port required from P2 (Payments) for daily-limit and velocity checks.

    Fraud must not query P2's `payments` table directly across module boundaries.
    """

    async def get_daily_payment_total(
        self,
        customer_id: int,
        *,
        day_start: datetime,
        day_end: datetime,
    ) -> Money: ...

    async def count_recent_payments(
        self,
        customer_id: int,
        *,
        since: datetime,
    ) -> int: ...


class FraudHandler(ABC):
    """Base Chain of Responsibility handler for pre-payment fraud screening."""

    rule_name: str

    def __init__(self) -> None:
        self._next: FraudHandler | None = None

    def set_next(self, handler: FraudHandler) -> FraudHandler:
        """Link the next handler in the chain and return it for fluent chaining."""
        self._next = handler
        return handler

    async def handle(
        self,
        context: FraudCheckContext,
        evaluations: list[RuleEvaluation] | None = None,
    ) -> FraudCheckResult:
        """Evaluate this handler; short-circuit on failure or forward to next."""
        evals = evaluations if evaluations is not None else []
        outcome = await self._evaluate(context)
        evals.append(
            RuleEvaluation(
                rule_name=self.rule_name,
                passed=outcome.allowed,
                reason=outcome.reason,
            )
        )
        if not outcome.allowed:
            return FraudCheckResult(
                allowed=False,
                reason=outcome.reason,
                failed_rule=self.rule_name,
                blocked_until=outcome.blocked_until,
                evaluations=tuple(evals),
            )
        if self._next is not None:
            return await self._next.handle(context, evals)
        return FraudCheckResult(allowed=True, evaluations=tuple(evals))

    @abstractmethod
    async def _evaluate(self, context: FraudCheckContext) -> FraudCheckResult:
        """Execute this rule's validation against the payment context."""


class AccountBlockCheckHandler(FraudHandler):
    """Handler 1: Rejects payments from manually or velocity-blocked accounts."""

    rule_name = "account_block_check"

    def __init__(self, accounts_port: AccountsPort) -> None:
        super().__init__()
        self._accounts = accounts_port

    async def _evaluate(self, context: FraudCheckContext) -> FraudCheckResult:
        now = context.checked_at or datetime.now(timezone.utc)
        if await self._accounts.is_account_blocked(context.customer_id, at=now):
            profile = await self._accounts.get_account_by_id(context.customer_id)
            return FraudCheckResult(
                allowed=False,
                reason="Account is currently blocked.",
                failed_rule=self.rule_name,
                blocked_until=profile.blocked_until,
            )
        return FraudCheckResult(allowed=True)


class SinglePaymentLimitCheckHandler(FraudHandler):
    """Handler 2: Enforces single-payment bounds (5.00 EGP to 10,000.00 EGP)."""

    rule_name = "single_payment_limit_check"

    def __init__(self, *, min_amount: Money, max_amount: Money) -> None:
        super().__init__()
        self._min_amount = min_amount
        self._max_amount = max_amount

    async def _evaluate(self, context: FraudCheckContext) -> FraudCheckResult:
        amount = context.bill_amount
        if amount < self._min_amount or amount > self._max_amount:
            return FraudCheckResult(
                allowed=False,
                reason=(
                    f"Single payment amount {amount.to_str()} EGP must be between "
                    f"{self._min_amount.to_str()} and {self._max_amount.to_str()} EGP."
                ),
                failed_rule=self.rule_name,
            )
        return FraudCheckResult(allowed=True)


class DailyLimitCheckHandler(FraudHandler):
    """Handler 3: Enforces KYC daily limits (5,000 Basic / 30,000 Verified)."""

    rule_name = "daily_limit_check"

    def __init__(
        self,
        accounts_port: AccountsPort,
        payment_activity_port: PaymentActivityPort,
    ) -> None:
        super().__init__()
        self._accounts = accounts_port
        self._activity = payment_activity_port

    async def _evaluate(self, context: FraudCheckContext) -> FraudCheckResult:
        now = context.checked_at or datetime.now(timezone.utc)
        local_now = now.astimezone(EGYPT_TZ)
        day_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=1)

        customer = await self._accounts.get_customer_profile(context.customer_id)
        today_spent = await self._activity.get_daily_payment_total(
            context.customer_id,
            day_start=day_start,
            day_end=day_end,
        )
        projected = today_spent + context.bill_amount
        if projected > customer.daily_payment_limit:
            return FraudCheckResult(
                allowed=False,
                reason=(
                    f"Daily payment limit of {customer.daily_payment_limit.to_str()} EGP "
                    f"exceeded (today spent: {today_spent.to_str()} EGP)."
                ),
                failed_rule=self.rule_name,
            )
        return FraudCheckResult(allowed=True)


class VelocityCheckHandler(FraudHandler):
    """Handler 4: Blocks account for 10 minutes on >5 payments in 60 seconds."""

    rule_name = "velocity_check"

    def __init__(
        self,
        accounts_port: AccountsPort,
        payment_activity_port: PaymentActivityPort,
        *,
        max_payments: int = 5,
        window_seconds: int = 60,
        block_minutes: int = 10,
    ) -> None:
        super().__init__()
        self._accounts = accounts_port
        self._activity = payment_activity_port
        self._max_payments = max_payments
        self._window_seconds = window_seconds
        self._block_minutes = block_minutes

    async def _evaluate(self, context: FraudCheckContext) -> FraudCheckResult:
        now = context.checked_at or datetime.now(timezone.utc)
        since = now - timedelta(seconds=self._window_seconds)
        recent_count = await self._activity.count_recent_payments(
            context.customer_id,
            since=since,
        )
        if recent_count >= self._max_payments:
            blocked_until = now + timedelta(minutes=self._block_minutes)
            await self._accounts.block_account(
                context.customer_id,
                reason=(
                    f"Velocity limit exceeded: more than {self._max_payments} "
                    f"payments within {self._window_seconds} seconds."
                ),
                blocked_until=blocked_until,
            )
            return FraudCheckResult(
                allowed=False,
                reason=(
                    f"Account temporarily blocked for {self._block_minutes} minutes "
                    "due to excessive payment velocity."
                ),
                failed_rule=self.rule_name,
                blocked_until=blocked_until,
            )
        return FraudCheckResult(allowed=True)
