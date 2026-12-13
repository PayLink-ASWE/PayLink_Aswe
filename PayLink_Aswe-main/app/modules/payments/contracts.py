"""Public contracts exposed by the Payments module to sibling modules."""
from datetime import datetime
from typing import Protocol, runtime_checkable

from app.core.money import Money
from app.modules.biller_integration.port import BillerPaymentResult, ProviderResultAck


@runtime_checkable
class PaymentActivityPort(Protocol):
    """Read-only payment activity required by P1 Fraud rules."""
    async def get_daily_payment_total(
        self, customer_id: int, *, day_start: datetime, day_end: datetime
    ) -> Money: ...

    async def count_recent_payments(self, customer_id: int, *, since: datetime) -> int: ...


@runtime_checkable
class PaymentResultApplicationPort(Protocol):
    """Provider-result handoff implemented by PaymentService for P3 callbacks."""
    async def apply_provider_result(self, result: BillerPaymentResult) -> ProviderResultAck: ...
