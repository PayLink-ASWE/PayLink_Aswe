"""Payment domain rules independent from FastAPI and SQLAlchemy."""
from dataclasses import dataclass
from datetime import datetime

from app.core.money import Money
from app.modules.payments.states import PaymentState, ensure_transition


@dataclass(frozen=True, slots=True)
class PaymentAmounts:
    bill_amount: Money
    service_fee: Money
    total_amount: Money

    def __post_init__(self) -> None:
        if self.bill_amount.amount <= 0:
            raise ValueError("Bill amount must be greater than zero.")
        if self.total_amount != self.bill_amount + self.service_fee:
            raise ValueError("Total amount must equal bill amount plus service fee.")


@dataclass(frozen=True, slots=True)
class PaymentSnapshot:
    id: int
    payment_reference: str
    idempotency_key: str
    wallet_id: int
    biller_code: str
    service_code: str
    customer_account_number: str
    amounts: PaymentAmounts
    state: PaymentState
    retry_count: int
    provider_reference: str | None = None
    failure_reason: str | None = None
    next_retry_at: datetime | None = None


def validate_transition(current: str, target: str) -> None:
    ensure_transition(current, target)
