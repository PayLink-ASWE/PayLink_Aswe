"""Recovery and Unknown-payment status checks owned by P2."""
from __future__ import annotations
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from app.core.money import Money
from app.modules.biller_integration.port import BillerOutcome, BillerPaymentResult

if TYPE_CHECKING:
    from app.modules.payments.service import PaymentService

RETRY_DELAYS_MINUTES = (1, 5, 15)
FUNDS_HELD_RECOVERY_SECONDS = 60


def next_retry_at(now: datetime, retry_count: int) -> datetime | None:
    """Return the next 1/5/15-minute status-check time, or None after 3 retries."""
    if retry_count >= len(RETRY_DELAYS_MINUTES):
        return None
    return now + timedelta(minutes=RETRY_DELAYS_MINUTES[retry_count])


class PaymentRetryWorker:
    def __init__(self, service: PaymentService, *, clock=None) -> None:
        self.service = service
        self.clock = clock or (lambda: datetime.now(UTC))

    async def recover_stale_holds(self, limit: int = 100) -> int:
        """Release FundsHeld payments older than 60s that were never dispatched."""
        cutoff = self.clock() - timedelta(seconds=FUNDS_HELD_RECOVERY_SECONDS)
        payments = await self.service.repo.list_stale_held(cutoff, limit=limit)
        if self.service.session.in_transaction():
            await self.service.session.commit()
        recovered = 0
        for payment in payments:
            reason = "Payment was not dispatched to the biller within 60 seconds."
            async with self.service.session.begin():
                locked = await self.service.repo.get_by_reference(
                    payment.payment_reference, for_update=True
                )
                if (
                    locked is None
                    or locked.current_state != "FundsHeld"
                    or locked.dispatch_timestamp is not None
                    or (locked.created_at.replace(tzinfo=UTC) if locked.created_at.tzinfo is None else locked.created_at) > cutoff
                ):
                    continue
                await self.service.wallet.release(
                    locked.payment_reference,
                    locked.wallet_id,
                    Money.from_value(locked.total_amount),
                    reason,
                    payment_id=locked.id,
                )
                await self.service.repo.transition(
                    locked, "Failed", "STALE_HOLD_RECOVERY", reason,
                    failure_reason=reason,
                )
                await self.service.repo.transition(
                    locked, "Refunded", "HOLD_RELEASED", reason,
                )
            owner_id = await self.service.repo.get_wallet_owner(payment.wallet_id)
            if owner_id is not None:
                self.service._publish_failed(payment, reason, owner_id)
            if self.service.session.in_transaction():
                await self.service.session.commit()
            recovered += 1
        return recovered

    async def run_due(self, limit: int = 100) -> int:
        """Recover undispatched holds, then query biller status for due Unknowns."""
        await self.recover_stale_holds(limit=limit)
        if self.service.session.in_transaction():
            await self.service.session.commit()
        now = self.clock()
        payments = await self.service.repo.list_due_unknown(now, limit=limit)
        if self.service.session.in_transaction():
            await self.service.session.commit()
        processed = 0
        for payment in payments:
            biller_code = await self.service.repo.get_biller_code_by_id(payment.biller_id)
            if self.service.session.in_transaction():
                await self.service.session.commit()
            if not biller_code:
                continue
            adapter = self.service.billers.get_adapter(biller_code)
            try:
                result = await adapter.query_status(
                    payment.payment_reference, payment.provider_reference
                )
            except Exception as exc:  # provider outage leaves the payment Unknown
                result = BillerPaymentResult(
                    outcome=BillerOutcome.UNKNOWN,
                    biller_code=biller_code,
                    payment_reference=payment.payment_reference,
                    error_code="STATUS_QUERY_ERROR",
                    reason=str(exc)[:250] or "Biller status query failed.",
                )
            async with self.service.session.begin():
                locked = await self.service.repo.get_by_reference(
                    payment.payment_reference, for_update=True
                )
                if locked is None or locked.current_state != "Unknown":
                    continue
                locked.retry_count += 1
                await self.service.session.flush()
            await self.service.apply_provider_result(result)
            processed += 1
        return processed
