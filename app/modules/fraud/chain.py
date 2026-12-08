# Owner: P1/P2 | fraud chain
from __future__ import annotations

from app.core.config import Settings
from app.core.money import Money
from app.modules.accounts.contracts import AccountsPort
from app.modules.fraud.rules import (
    AccountBlockCheckHandler,
    DailyLimitCheckHandler,
    FraudHandler,
    PaymentActivityPort,
    SinglePaymentLimitCheckHandler,
    VelocityCheckHandler,
)


def build_fraud_chain(
    *,
    accounts_port: AccountsPort,
    payment_activity_port: PaymentActivityPort,
    settings: Settings,
) -> FraudHandler:
    """Assemble the pre-payment Fraud Chain of Responsibility in brief order."""
    account_block = AccountBlockCheckHandler(accounts_port)
    single_limit = SinglePaymentLimitCheckHandler(
        min_amount=Money(settings.min_single_payment_egp),
        max_amount=Money(settings.max_single_payment_egp),
    )
    daily_limit = DailyLimitCheckHandler(accounts_port, payment_activity_port)
    velocity = VelocityCheckHandler(
        accounts_port,
        payment_activity_port,
        max_payments=settings.velocity_max_payments,
        window_seconds=settings.velocity_window_seconds,
        block_minutes=settings.velocity_block_minutes,
    )

    account_block.set_next(single_limit).set_next(daily_limit).set_next(velocity)
    return account_block
