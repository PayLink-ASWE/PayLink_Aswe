"""P2 payment orchestration, lifecycle, provider-result handling and retries."""
from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Protocol

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.event_bus import InProcessEventBus, PaymentCompleted, PaymentFailed, PaymentPending
from app.core.money import Money
from app.modules.biller_integration.factory import BillerAdapterFactory
from app.modules.biller_integration.port import (
    BillerInquiryRequest, BillerOutcome, BillerPaymentRequest, BillerPaymentResult, PaymentResultPort,
    ProviderResultAck,
)
from app.modules.fees.contracts import FeePort, FeeQuoteRequest
from app.modules.fraud.contracts import FraudCheckContext, FraudPort
from app.modules.payments.idempotency import request_fingerprint, ensure_same_request
from app.modules.payments.models import PaymentModel
from app.modules.payments.repository import SqlAlchemyPaymentRepository
from app.modules.payments.schemas import CreatePaymentRequest
from app.modules.payments.states import PaymentState
from app.modules.wallet.contracts import WalletPort, InsufficientFundsError


class PaymentError(Exception):
    pass


class PaymentNotFoundError(PaymentError):
    pass


class PaymentRejectedError(PaymentError):
    pass


class PaymentCatalogPort(Protocol):
    async def get_service_by_code(self, biller_code: str, service_code: str): ...


class PaymentService(PaymentResultPort):
    """Coordinates P1/P3 ports while keeping all payment persistence in P2."""

    def __init__(
        self,
        session: AsyncSession,
        wallet_port: WalletPort,
        fraud_port: FraudPort,
        fee_port: FeePort,
        catalog_port: PaymentCatalogPort,
        biller_factory: BillerAdapterFactory,
        *,
        settings: Settings | None = None,
        event_bus: InProcessEventBus | None = None,
        clock=None,
    ) -> None:
        self.session = session
        self.repo = SqlAlchemyPaymentRepository(session)
        self.wallet = wallet_port
        self.fraud = fraud_port
        self.fees = fee_port
        self.catalog = catalog_port
        self.billers = biller_factory
        self.settings = settings or get_settings()
        self.events = event_bus or InProcessEventBus()
        self.clock = clock or (lambda: datetime.now(UTC))

    async def create_payment(self, payload: CreatePaymentRequest, idempotency_key: str) -> PaymentModel:
        if not idempotency_key or not idempotency_key.strip():
            raise PaymentError("Idempotency-Key header is required.")
        if len(idempotency_key) > 64:
            raise PaymentError("Idempotency-Key must be at most 64 characters.")
        request_data = payload.model_dump(mode="json")
        fingerprint = request_fingerprint(request_data)
        existing = await self.repo.get_by_idempotency_key(idempotency_key)
        if existing is not None:
            ensure_same_request(existing.request_hash, fingerprint)
            return existing
        if self.session.in_transaction():
            await self.session.rollback()

        adapter = self.billers.get_adapter(payload.biller_code)
        inquiry = await adapter.inquire(BillerInquiryRequest(
            biller_code=payload.biller_code,
            service_code=payload.service_code,
            customer_account_number=payload.customer_account_number,
            extra_fields=payload.extra_fields,
        ))
        if not inquiry.is_payable:
            raise PaymentError(inquiry.reason or "Biller reports that this account is not payable.")
        if inquiry.bill_amount != payload.bill_amount:
            raise PaymentError(
                "Bill amount changed or does not match the latest biller inquiry. "
                "Refresh the inquiry before confirming payment."
            )

        try:
            async with self.session.begin():
                match = await self.catalog.get_service_by_code(
                    payload.biller_code, payload.service_code
                )
                if match is None:
                    raise PaymentError("Biller service was not found or is disabled.")
                biller_entity, service_entity = match
                if not biller_entity.is_active or not service_entity.is_active:
                    raise PaymentError("Biller service is disabled.")
                service_entity.validate_inputs(
                    payload.customer_account_number, extra_fields=payload.extra_fields
                )
                if payload.bill_amount < service_entity.min_amount.amount or payload.bill_amount > service_entity.max_amount.amount:
                    raise PaymentError("Bill amount is outside the service's allowed range.")

                owner_id = await self.repo.get_wallet_owner(payload.wallet_id)
                if owner_id is None:
                    raise PaymentError("Wallet was not found.")
                fee_quote = await self.fees.quote(FeeQuoteRequest(
                    biller_code=payload.biller_code,
                    category=biller_entity.category,
                    service_code=payload.service_code,
                    bill_amount=payload.bill_amount,
                    quoted_at=self.clock(),
                ))
                bill = Money.from_value(payload.bill_amount)
                fee = Money.from_value(fee_quote.fee_amount)
                total = bill + fee
                fraud_result = await self.fraud.check(FraudCheckContext(
                    customer_id=owner_id,
                    bill_amount=bill,
                    service_fee=fee,
                    total_amount=total,
                    biller_code=payload.biller_code,
                    service_code=payload.service_code,
                    checked_at=self.clock(),
                ))

                payment_ref = f"PL-{uuid.uuid4().hex[:20].upper()}"
                payment = await self.repo.create(
                    payment_reference=payment_ref,
                    idempotency_key=idempotency_key.strip(),
                    request_hash=fingerprint,
                    wallet_id=payload.wallet_id,
                    biller_id=biller_entity.id,
                    service_id=service_entity.id,
                    agent_id=payload.agent_id,
                    biller_reference=inquiry.biller_reference,
                    customer_account_number=payload.customer_account_number,
                    bill_amount=bill.amount,
                    service_fee=fee.amount,
                    agent_commission=Decimal("0.00"),
                    total_amount=total.amount,
                    currency="EGP",
                    current_state=PaymentState.INITIATED.value,
                )
                if not fraud_result.allowed:
                    await self.repo.transition(
                        payment, PaymentState.REJECTED.value, "FRAUD_REJECTED",
                        fraud_result.reason or "Payment rejected by fraud checks.",
                        failure_reason=fraud_result.reason,
                    )
                    return payment
                try:
                    await self.wallet.hold(payment_ref, payload.wallet_id, total, payment_id=payment.id)
                except InsufficientFundsError as exc:
                    await self.repo.transition(
                        payment, PaymentState.REJECTED.value, "INSUFFICIENT_FUNDS",
                        str(exc), failure_reason=str(exc),
                    )
                    return payment
                await self.repo.transition(
                    payment, PaymentState.FUNDS_HELD.value, "FUNDS_HELD"
                )
        except IntegrityError:
            # A concurrent request may have inserted the same globally unique key.
            existing = await self.repo.get_by_idempotency_key(idempotency_key)
            if existing is None:
                raise
            ensure_same_request(existing.request_hash, fingerprint)
            return existing

        if payment.current_state == PaymentState.REJECTED.value:
            self._publish_failed(payment, payment.failure_reason or "Payment rejected.", owner_id)
            return payment

        # The hold is committed before any network call to a biller.
        async with self.session.begin():
            await self.repo.transition(
                payment, PaymentState.SENT_TO_BILLER.value, "BILLER_DISPATCHED",
                dispatch_timestamp=self.clock(),
            )
        try:
            result = await asyncio.wait_for(
                adapter.pay(BillerPaymentRequest(
                    payment_reference=payment.payment_reference,
                    biller_code=payload.biller_code,
                    service_code=payload.service_code,
                    customer_account_number=payload.customer_account_number,
                    bill_amount=bill.amount,
                    idempotency_key=idempotency_key,
                )),
                timeout=self.settings.biller_timeout_seconds,
            )
        except Exception as exc:
            result = BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=payload.biller_code,
                payment_reference=payment.payment_reference,
                error_code="TIMEOUT_OR_PROVIDER_ERROR",
                reason=str(exc)[:250] or "Biller response could not be confirmed.",
            )
        await self.apply_provider_result(result)
        return await self.repo.get_by_reference(payment.payment_reference)  # type: ignore[return-value]

    async def apply_provider_result(self, result: BillerPaymentResult) -> ProviderResultAck:
        async with self.session.begin():
            payment = await self.repo.get_by_reference(result.payment_reference, for_update=True)
            if payment is None:
                raise PaymentNotFoundError("Payment reference was not found.")
            if payment.current_state in {
                PaymentState.COMPLETED.value, PaymentState.REFUNDED.value,
                PaymentState.REJECTED.value, PaymentState.FAILED.value,
            }:
                return ProviderResultAck(
                    payment_reference=payment.payment_reference,
                    accepted=True, duplicate=True, payment_state=payment.current_state,
                )
            expected_biller = await self.repo.get_biller_code_by_id(payment.biller_id)
            if result.biller_code.strip().upper() != (expected_biller or ""):
                raise PaymentError("Provider result biller does not match payment biller.")
            amount_mismatch = (
                result.amount is not None
                and result.amount != Decimal(payment.bill_amount)
            )
            if result.outcome == BillerOutcome.COMPLETED and not amount_mismatch:
                await self._complete(payment, result)
            elif result.outcome == BillerOutcome.FAILED and not amount_mismatch:
                await self._fail_and_release(payment, result.reason or result.error_code or "Biller refused payment.")
            else:
                now = self.clock()
                unknown_reason = (
                    "Biller reported an amount different from the confirmed bill."
                    if amount_mismatch
                    else result.reason or "Biller result is pending/unknown."
                )
                retry_number = payment.retry_count
                next_retry = now + timedelta(minutes=(1, 5, 15)[min(retry_number, 2)]) if retry_number < 3 else None
                if payment.current_state == PaymentState.SENT_TO_BILLER.value:
                    await self.repo.transition(
                        payment, PaymentState.UNKNOWN.value, "BILLER_UNKNOWN",
                        unknown_reason,
                        provider_reference=result.provider_reference,
                        retry_count=retry_number,
                        next_retry_at=next_retry,
                    )
                else:
                    payment.provider_reference = result.provider_reference or payment.provider_reference
                    payment.failure_reason = unknown_reason
                    payment.next_retry_at = next_retry
                    await self.session.flush()
            state = payment.current_state
        owner_id = await self.repo.get_wallet_owner(payment.wallet_id)
        if state == PaymentState.COMPLETED.value and owner_id is not None:
            self.events.publish(PaymentCompleted(
                event_id=uuid.uuid4().hex, payment_ref=payment.payment_reference,
                user_id=str(owner_id), occurred_at=self.clock(),
                amount=Decimal(payment.total_amount),
            ))
        elif state == PaymentState.REFUNDED.value and owner_id is not None:
            self.events.publish(PaymentFailed(
                event_id=uuid.uuid4().hex, payment_ref=payment.payment_reference,
                user_id=str(owner_id), occurred_at=self.clock(),
                amount=Decimal(payment.total_amount),
                failure_reason=payment.failure_reason or "Biller refused payment.",
            ))
        elif state == PaymentState.UNKNOWN.value:
            self._publish_pending(payment, owner_id)
        return ProviderResultAck(payment_reference=result.payment_reference, payment_state=state)

    async def _complete(self, payment: PaymentModel, result: BillerPaymentResult) -> None:
        bill = Money.from_value(payment.bill_amount)
        fee = Money.from_value(payment.service_fee)
        await self.wallet.settle(
            payment.payment_reference, payment.wallet_id, bill, fee, payment_id=payment.id
        )
        commission = Decimal("0.00")
        if payment.agent_id is not None:
            agent_wallet = await self.wallet.get_wallet_by_user_id(payment.agent_id)
            commission = Money.from_calculated(fee.amount * self.settings.agent_commission_rate).amount
            await self.wallet.credit_commission(
                payment.payment_reference, agent_wallet.wallet_id,
                Money.from_value(commission), payment_id=payment.id,
            )
        await self.repo.transition(
            payment, PaymentState.COMPLETED.value, "BILLER_CONFIRMED",
            provider_reference=result.provider_reference,
            agent_commission=commission,
            next_retry_at=None,
        )

    async def _fail_and_release(self, payment: PaymentModel, reason: str) -> None:
        if payment.current_state in {PaymentState.SENT_TO_BILLER.value, PaymentState.UNKNOWN.value}:
            await self.wallet.release(
                payment.payment_reference, payment.wallet_id,
                Money.from_value(payment.total_amount), reason, payment_id=payment.id,
            )
            await self.repo.transition(
                payment, PaymentState.FAILED.value, "BILLER_FAILED", reason,
                failure_reason=reason, next_retry_at=None,
            )
            await self.repo.transition(
                payment, PaymentState.REFUNDED.value, "HOLD_RELEASED", reason,
            )

    def _publish_failed(self, payment: PaymentModel, reason: str, user_id: int) -> None:
        self.events.publish(PaymentFailed(
            event_id=uuid.uuid4().hex, payment_ref=payment.payment_reference,
            user_id=str(user_id), occurred_at=self.clock(),
            amount=Decimal(payment.total_amount), failure_reason=reason,
        ))

    def _publish_pending(self, payment: PaymentModel, user_id: int | None) -> None:
        if user_id is None:
            return
        self.events.publish(PaymentPending(
            event_id=uuid.uuid4().hex, payment_ref=payment.payment_reference,
            user_id=str(user_id), occurred_at=self.clock(),
            amount=Decimal(payment.total_amount),
        ))

    async def get_payment(self, reference: str) -> PaymentModel:
        payment = await self.repo.get_by_reference(reference)
        if payment is None:
            raise PaymentNotFoundError("Payment reference was not found.")
        return payment

    async def get_history(self, reference: str):
        payment = await self.get_payment(reference)
        return await self.repo.get_history(payment.id)
