# Owner: P1/P2 | fraud service
from __future__ import annotations

from datetime import datetime, timezone

from app.core.config import Settings, get_settings
from app.modules.accounts.contracts import AccountsPort
from app.modules.fraud.chain import build_fraud_chain
from app.modules.fraud.contracts import FraudCheckContext, FraudCheckResult
from app.modules.fraud.rules import FraudHandler, PaymentActivityPort


class FraudService:
    """Application service implementing FraudPort via Chain of Responsibility."""

    def __init__(
        self,
        *,
        accounts_port: AccountsPort,
        payment_activity_port: PaymentActivityPort,
        settings: Settings | None = None,
        chain_head: FraudHandler | None = None,
    ) -> None:
        resolved_settings = settings or get_settings()
        self._head = chain_head or build_fraud_chain(
            accounts_port=accounts_port,
            payment_activity_port=payment_activity_port,
            settings=resolved_settings,
        )

    async def check(self, context: FraudCheckContext) -> FraudCheckResult:
        """Run all fraud checks sequentially and return FraudCheckResult."""
        normalized_context = (
            context
            if context.checked_at is not None
            else FraudCheckContext(
                customer_id=context.customer_id,
                bill_amount=context.bill_amount,
                service_fee=context.service_fee,
                total_amount=context.total_amount,
                biller_code=context.biller_code,
                service_code=context.service_code,
                checked_at=datetime.now(timezone.utc),
            )
        )
        return await self._head.handle(normalized_context)
