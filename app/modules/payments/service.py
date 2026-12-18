# Owner: P2 | payments service
"""Payment orchestration application service implementing FR-8 through FR-14."""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextvars import ContextVar
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import database
from app.core.errors import AuthorizationError, DomainValidationError
from app.core.event_bus import (
    DomainEvent,
    InProcessEventBus,
    PaymentCompleted,
    PaymentFailed,
    PaymentPending,
)
from app.core.money import Money
from app.modules.accounts.contracts import (
    AccountNotFoundError,
    AccountsPort,
    UserStatus,
)
from app.modules.audit.contracts import AuditPort
from app.modules.audit.repository import AuditRepository
from app.modules.audit.service import AuditService
from app.modules.biller_integration.factory import (
    BillerAdapterFactory,
    UnknownBillerError,
)
from app.modules.biller_integration.port import (
    BillerInquiryRequest,
    BillerIntegrationError,
    BillerOutcome,
    BillerPaymentRequest,
    BillerPaymentResult,
    PaymentResultPort,
    ProviderResultAck,
)
from app.modules.catalog.contracts import (
    BillerDisabledError,
    BillerNotFoundError,
    CatalogQueryPort,
    ServiceInputValidationError,
    ServiceNotFoundError,
)
from app.modules.fees.contracts import (
    FeeConfigurationError,
    FeePort,
    FeeQuoteRequest,
    FeeRuleNotFoundError,
)
from app.modules.fraud.contracts import FraudCheckContext, FraudPort
from app.modules.payments.contracts import (
    BillerUnavailableForPaymentError,
    BillInquiryBreakdown,
    BillInquiryCommand,
    CreatePaymentCommand,
    PaymentCommandPort,
    PaymentDetail,
    PaymentInquiryError,
    PaymentNotFoundError,
    PaymentQueryPort,
    PaymentRejectedError,
    PaymentVelocityBlockedError,
)
from app.modules.payments.domain import (
    DEFAULT_COMMISSION_RATE,
    PaymentAggregate,
    generate_payment_reference,
)
from app.modules.payments.idempotency import (
    IdempotencyPayload,
    evaluate_existing_idempotent_payment,
    validate_idempotency_key,
)
from app.modules.payments.repository import (
    DuplicateIdempotencyKeyError,
    InMemoryTransactionManager,
    LoadedPayment,
    PaymentRepositoryProtocol,
    SqlAlchemyPaymentRepository,
    TransactionManagerProtocol,
)
from app.modules.payments.states import TERMINAL_STATES, PaymentStatus
from app.modules.wallet.contracts import (
    DuplicateLedgerOperationError,
    InsufficientFundsError,
    WalletInactiveError,
    WalletNotFoundError,
    WalletPort,
)

logger = logging.getLogger(__name__)

# Tracks whether the current request has already dispatched to the biller.
# Deadlock/serialization retries are only safe before that point: retrying after
# an external charge could bill the customer twice.
_BILLER_CALLED: ContextVar[bool] = ContextVar("paylink_biller_called", default=False)


def biller_call_started() -> bool:
    """Return True once the current request has dispatched to an external biller."""
    return _BILLER_CALLED.get()


class PaymentService(PaymentCommandPort, PaymentQueryPort, PaymentResultPort):
    """Hexagonal application service orchestrating bill inquiry, two-phase bill payment,
    idempotency, lifecycle transitions, callbacks, and crash recovery.
    """

    def __init__(
        self,
        *,
        repository: PaymentRepositoryProtocol,
        tx_manager: TransactionManagerProtocol | None = None,
        catalog_port: CatalogQueryPort,
        fee_port: FeePort,
        biller_factory: BillerAdapterFactory,
        accounts_port: AccountsPort,
        wallet_port: WalletPort,
        fraud_port: FraudPort,
        audit_port: AuditPort | None = None,
        event_bus: InProcessEventBus | None = None,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        biller_timeout_seconds: float = 10.0,
        default_commission_rate: Decimal = DEFAULT_COMMISSION_RATE,
    ) -> None:
        self._repo = repository
        self._tx = tx_manager or InMemoryTransactionManager()
        self._catalog = catalog_port
        self._fees = fee_port
        self._biller_factory = biller_factory
        self._accounts = accounts_port
        self._wallet = wallet_port
        self._fraud = fraud_port
        self._audit = audit_port
        self._event_bus = event_bus
        self._session_factory = session_factory
        self._biller_timeout = biller_timeout_seconds
        self._default_commission_rate = default_commission_rate

    @staticmethod
    def _ordered_wallet_ids(
        customer_wallet_id: int,
        agent_wallet_id: int | None = None,
    ) -> list[int]:
        """Return distinct wallet IDs sorted ascending for deadlock-free locking."""
        if agent_wallet_id is None:
            return [customer_wallet_id]
        return sorted({customer_wallet_id, agent_wallet_id})

    async def _resolve_wallet_ids_for_payment(
        self,
        agg: PaymentAggregate,
        *,
        require_agent_wallet: bool = True,
    ) -> list[int]:
        agent_wallet_id: int | None = None
        if agg.agent_id is not None:
            try:
                agent_wallet_id = (
                    await self._wallet.get_wallet_by_user_id(agg.agent_id)
                ).wallet_id
            except WalletNotFoundError:
                if require_agent_wallet:
                    raise
        return self._ordered_wallet_ids(agg.wallet_id, agent_wallet_id)

    async def _recover_post_dispatch_to_unknown(
        self,
        payment_reference: str,
        *,
        reason: str,
    ) -> None:
        """Best-effort move an interrupted post-dispatch payment to Unknown without refunding."""
        try:
            if (
                isinstance(self._repo, SqlAlchemyPaymentRepository)
                or self._session_factory is not None
            ):
                factory = self._session_factory or database.get_session_factory()
                async with factory() as recovery_session:
                    recovery_repo = SqlAlchemyPaymentRepository(recovery_session)
                    recovery_audit = AuditService(AuditRepository(recovery_session))
                    async with recovery_session.begin():
                        loaded = await recovery_repo.get_by_reference(
                            payment_reference,
                            for_update=True,
                        )
                        if loaded is None:
                            return
                        agg = loaded.aggregate
                        if agg.current_state is not PaymentStatus.SENT_TO_BILLER:
                            return
                        agg.mark_unknown(reason, now=datetime.now(UTC))
                        loaded = await recovery_repo.save_updates(agg)
                        await recovery_audit.record(
                            actor_id=loaded.customer_user_id,
                            actor_role="SYSTEM",
                            action="PAYMENT_UNKNOWN",
                            entity_name="payment",
                            entity_id=agg.payment_reference,
                            change_details=reason,
                        )
                return

            async with self._tx.atomic():
                loaded = await self._repo.get_by_reference(
                    payment_reference,
                    for_update=True,
                )
                if loaded is None:
                    return
                agg = loaded.aggregate
                if agg.current_state is not PaymentStatus.SENT_TO_BILLER:
                    return
                agg.mark_unknown(reason, now=datetime.now(UTC))
                await self._repo.save_updates(agg)
                await self._record_audit(
                    actor_id=loaded.customer_user_id,
                    actor_role="SYSTEM",
                    action="PAYMENT_UNKNOWN",
                    payment_reference=agg.payment_reference,
                    details=reason,
                )
        except Exception:
            logger.exception(
                "Failed to transition post-dispatch interrupted payment payment_reference=%s to Unknown",
                payment_reference,
            )

    async def _resolve_biller_category(self, biller_code: str) -> str:
        norm_code = biller_code.strip().upper()
        summaries = await self._catalog.list_active_billers()
        for summary in summaries:
            if summary.biller.biller_code.strip().upper() == norm_code:
                return summary.biller.category
        raise BillerUnavailableForPaymentError(
            f"Biller '{norm_code}' is not active in the catalog."
        )

    async def _record_audit(
        self,
        *,
        actor_id: int | None,
        actor_role: str,
        action: str,
        payment_reference: str,
        details: str,
    ) -> None:
        if self._audit is None:
            return
        await self._audit.record(
            actor_id=actor_id,
            actor_role=actor_role,
            action=action,
            entity_name="payment",
            entity_id=payment_reference,
            change_details=details,
        )

    def _publish_event(self, event: DomainEvent) -> None:
        if self._event_bus is None:
            return
        self._event_bus.publish(event)

    def _emit_outcome_event(
        self,
        agg: PaymentAggregate,
        *,
        customer_user_id: int | None,
        reason: str | None = None,
        occurred_at: datetime | None = None,
    ) -> None:
        uid = str(customer_user_id if customer_user_id is not None else agg.wallet_id)
        ts = (occurred_at or datetime.now(UTC)).astimezone(UTC)
        event_id = f"evt-{agg.payment_reference}-{uuid.uuid4().hex[:8]}"
        amount = agg.total_amount.to_decimal()

        if agg.current_state is PaymentStatus.COMPLETED:
            self._publish_event(
                PaymentCompleted(
                    event_id=event_id,
                    payment_ref=agg.payment_reference,
                    user_id=uid,
                    occurred_at=ts,
                    amount=amount,
                )
            )
        elif agg.current_state in (PaymentStatus.FAILED, PaymentStatus.REFUNDED):
            self._publish_event(
                PaymentFailed(
                    event_id=event_id,
                    payment_ref=agg.payment_reference,
                    user_id=uid,
                    occurred_at=ts,
                    amount=amount,
                    failure_reason=(reason or "Payment failed").strip() or "Payment failed",
                )
            )
        elif agg.current_state in (
            PaymentStatus.SENT_TO_BILLER,
            PaymentStatus.UNKNOWN,
        ):
            self._publish_event(
                PaymentPending(
                    event_id=event_id,
                    payment_ref=agg.payment_reference,
                    user_id=uid,
                    occurred_at=ts,
                    amount=amount,
                )
            )

    async def inquire_bill(self, command: BillInquiryCommand) -> BillInquiryBreakdown:
        """Query biller & calculate fee/total without creating a payment (FR-8 / US-10)."""
        biller_code = command.biller_code.strip().upper()
        service_code = command.service_code.strip().upper()
        account_number = command.customer_account_number.strip()

        try:
            await self._catalog.get_active_service(biller_code, service_code)
            await self._catalog.validate_service_inputs(
                biller_code,
                service_code,
                account_number,
                command.extra_fields,
            )
            category = await self._resolve_biller_category(biller_code)
        except BillerDisabledError as exc:
            raise BillerUnavailableForPaymentError(
                "Biller service temporarily unavailable"
            ) from exc
        except (BillerNotFoundError, ServiceNotFoundError) as exc:
            raise PaymentNotFoundError(str(exc)) from exc
        except ServiceInputValidationError as exc:
            raise PaymentInquiryError(str(exc)) from exc

        try:
            adapter = self._biller_factory.get_adapter(biller_code)
            inquiry_result = await asyncio.wait_for(
                adapter.inquire(
                    BillerInquiryRequest(
                        biller_code=biller_code,
                        service_code=service_code,
                        customer_account_number=account_number,
                        extra_fields=command.extra_fields,
                    )
                ),
                timeout=self._biller_timeout,
            )
        except UnknownBillerError as exc:
            raise BillerUnavailableForPaymentError(str(exc)) from exc
        except TimeoutError as exc:
            raise BillerUnavailableForPaymentError(
                f"Biller '{biller_code}' inquiry timed out."
            ) from exc
        except BillerIntegrationError as exc:
            raise PaymentInquiryError(str(exc)) from exc

        if not inquiry_result.is_payable:
            raise PaymentInquiryError(
                inquiry_result.reason or "Billing account is invalid or not payable."
            )

        bill_money = Money.from_value(inquiry_result.bill_amount)
        if bill_money.to_decimal() == Decimal("0.00"):
            return BillInquiryBreakdown(
                biller_code=biller_code,
                service_code=service_code,
                customer_account_number=inquiry_result.customer_account_number,
                bill_amount=bill_money,
                service_fee=Money.zero(),
                total_amount=bill_money,
                currency="EGP",
                applied_strategy="NONE",
                biller_reference=inquiry_result.biller_reference,
                customer_name=inquiry_result.customer_name,
                is_payable=inquiry_result.is_payable,
                reason=inquiry_result.reason,
            )

        try:
            quote = await self._fees.quote(
                FeeQuoteRequest(
                    biller_code=biller_code,
                    category=category,
                    service_code=service_code,
                    bill_amount=bill_money.to_decimal(),
                    quoted_at=command.quoted_at or datetime.now(UTC),
                )
            )
        except (FeeRuleNotFoundError, FeeConfigurationError) as exc:
            raise PaymentInquiryError(str(exc)) from exc

        return BillInquiryBreakdown(
            biller_code=biller_code,
            service_code=service_code,
            customer_account_number=inquiry_result.customer_account_number,
            bill_amount=Money.from_value(quote.bill_amount),
            service_fee=Money.from_value(quote.fee_amount),
            total_amount=Money.from_value(quote.total_amount),
            currency=quote.currency,
            applied_strategy=quote.applied_strategy.value,
            applied_rule_id=quote.applied_rule_id,
            is_promotional=quote.is_promotional,
            biller_reference=inquiry_result.biller_reference,
            customer_name=inquiry_result.customer_name,
            is_payable=inquiry_result.is_payable,
            reason=inquiry_result.reason,
        )

    async def pay_bill(self, command: CreatePaymentCommand) -> PaymentDetail:
        """Execute end-to-end two-phase bill payment with idempotency (FR-9..FR-14)."""
        _BILLER_CALLED.set(False)
        idem_key = validate_idempotency_key(command.idempotency_key)
        biller_code = command.biller_code.strip().upper()
        service_code = command.service_code.strip().upper()
        account_number = command.customer_account_number.strip()
        actor_role = command.actor_role.strip().upper()
        now = (command.now or datetime.now(UTC)).astimezone(UTC)

        # Authorization & Agent validation
        agent_id = command.agent_id
        agent_wallet_id: int | None = None
        commission_rate = self._default_commission_rate
        if actor_role == "CUSTOMER":
            if command.customer_user_id != command.actor_user_id:
                raise AuthorizationError(
                    "Customers may only initiate payments from their own wallet."
                )
            if agent_id is not None:
                raise AuthorizationError(
                    "Customers cannot assign an agent_id to a self-service payment."
                )
        elif actor_role == "AGENT":
            resolved_agent_id = agent_id or command.actor_user_id
            if resolved_agent_id != command.actor_user_id:
                raise AuthorizationError(
                    "Agents cannot submit payments under a different agent_id."
                )
            agent_id = resolved_agent_id
            try:
                agent_profile = await self._accounts.get_agent_profile(agent_id)
                agent_wallet_id = (
                    await self._wallet.get_wallet_by_user_id(agent_id)
                ).wallet_id
            except (AccountNotFoundError, WalletNotFoundError) as exc:
                raise PaymentNotFoundError(str(exc)) from exc
            if agent_profile.status != UserStatus.ACTIVE:
                raise AuthorizationError("Agent account is not active.")
            commission_rate = agent_profile.commission_rate
        else:
            raise AuthorizationError(
                f"Role {actor_role!r} is not permitted to pay bills."
            )

        # Resolve customer wallet
        try:
            customer_wallet = await self._wallet.get_wallet_by_user_id(
                command.customer_user_id
            )
        except WalletNotFoundError as exc:
            raise PaymentNotFoundError(str(exc)) from exc

        expected_idem_payload = IdempotencyPayload(
            wallet_id=customer_wallet.wallet_id,
            biller_code=biller_code,
            service_code=service_code,
            customer_account_number=account_number,
            bill_amount=command.bill_amount.to_decimal(),
            agent_id=agent_id,
        )

        # Fast-path idempotency check before catalog/fee/biller calls (FR-10)
        existing_loaded = await self._repo.get_by_idempotency_key(idem_key)
        if existing_loaded is not None:
            return evaluate_existing_idempotent_payment(
                existing_loaded.to_detail(),
                expected_idem_payload,
            )

        # Validate active catalog, inputs, and quote fee
        try:
            service_meta = await self._catalog.get_active_service(
                biller_code, service_code
            )
            await self._catalog.validate_service_inputs(
                biller_code,
                service_code,
                account_number,
                command.extra_fields,
            )
            category = await self._resolve_biller_category(biller_code)
            biller_id, service_id = await self._repo.resolve_catalog_ids(
                biller_code, service_code
            )
        except BillerDisabledError as exc:
            raise BillerUnavailableForPaymentError(
                "Biller service temporarily unavailable"
            ) from exc
        except (BillerNotFoundError, ServiceNotFoundError) as exc:
            raise PaymentNotFoundError(str(exc)) from exc
        except ServiceInputValidationError as exc:
            raise DomainValidationError(str(exc)) from exc

        try:
            fee_quote = await self._fees.quote(
                FeeQuoteRequest(
                    biller_code=biller_code,
                    category=category,
                    service_code=service_code,
                    bill_amount=command.bill_amount.to_decimal(),
                    quoted_at=now,
                )
            )
        except (FeeRuleNotFoundError, FeeConfigurationError) as exc:
            raise DomainValidationError(str(exc)) from exc

        service_fee = Money.from_value(fee_quote.fee_amount)
        total_amount = Money.from_value(fee_quote.total_amount)
        payment_ref = generate_payment_reference(now=now)

        # Phase 1 + 2: Single atomic DB transaction for Initiated -> FundsHeld -> SentToBiller (or Rejected)
        rejection_to_raise: Exception | None = None
        dispatched: LoadedPayment | None = None

        try:
            async with self._tx.atomic():
                # Acquire wallet row locks in ascending ID order before any payment/ledger insert.
                wallet_ids = self._ordered_wallet_ids(
                    customer_wallet.wallet_id,
                    agent_wallet_id,
                )
                await self._repo.lock_wallets(wallet_ids)

                # Re-check inside transaction in case of concurrent submission
                raced_loaded = await self._repo.get_by_idempotency_key(idem_key)
                if raced_loaded is not None:
                    return evaluate_existing_idempotent_payment(
                        raced_loaded.to_detail(),
                        expected_idem_payload,
                    )

                # Run fraud & limit screening BEFORE persisting Initiated row so the
                # current attempt does not count against its own velocity window.
                fraud_result = await self._fraud.check(
                    FraudCheckContext(
                        customer_id=command.customer_user_id,
                        bill_amount=command.bill_amount,
                        service_fee=service_fee,
                        total_amount=total_amount,
                        biller_code=biller_code,
                        service_code=service_code,
                        checked_at=now,
                    )
                )

                agg = PaymentAggregate.create_new(
                    payment_reference=payment_ref,
                    idempotency_key=idem_key,
                    wallet_id=customer_wallet.wallet_id,
                    biller_id=biller_id,
                    service_id=service_id,
                    biller_code=biller_code,
                    service_code=service_code,
                    customer_account_number=account_number,
                    bill_amount=command.bill_amount,
                    service_fee=service_fee,
                    agent_id=agent_id,
                    commission_rate=commission_rate,
                    now=now,
                )
                created = await self._repo.create_payment(
                    agg, customer_user_id=command.customer_user_id
                )
                agg = created.aggregate

                if not fraud_result.allowed:
                    reason = fraud_result.reason or "Payment rejected by fraud checks."
                    agg.reject(reason, now=now)
                    await self._repo.save_updates(agg)
                    await self._record_audit(
                        actor_id=command.actor_user_id,
                        actor_role=actor_role,
                        action="PAYMENT_REJECTED",
                        payment_reference=agg.payment_reference,
                        details=f"rule={fraud_result.failed_rule} reason={reason}",
                    )
                    if (
                        fraud_result.failed_rule == "velocity_check"
                        or fraud_result.blocked_until is not None
                    ):
                        rejection_to_raise = PaymentVelocityBlockedError(
                            reason,
                            payment_reference=agg.payment_reference,
                            blocked_until=fraud_result.blocked_until,
                        )
                    else:
                        rejection_to_raise = PaymentRejectedError(
                            reason,
                            payment_reference=agg.payment_reference,
                            failed_rule=fraud_result.failed_rule,
                        )
                elif (
                    agg.bill_amount.to_decimal() < service_meta.min_amount
                    or agg.bill_amount.to_decimal() > service_meta.max_amount
                ):
                    reason = (
                        f"Bill amount {agg.bill_amount.to_str()} EGP is outside "
                        f"service bounds ({service_meta.min_amount:.2f} to "
                        f"{service_meta.max_amount:.2f} EGP)."
                    )
                    agg.reject(reason, now=now)
                    await self._repo.save_updates(agg)
                    await self._record_audit(
                        actor_id=command.actor_user_id,
                        actor_role=actor_role,
                        action="PAYMENT_REJECTED",
                        payment_reference=agg.payment_reference,
                        details=reason,
                    )
                    rejection_to_raise = PaymentRejectedError(
                        reason,
                        payment_reference=agg.payment_reference,
                        failed_rule="service_amount_bounds",
                    )
                else:
                    # Two-phase wallet hold before calling external biller (FR-12)
                    try:
                        await self._wallet.hold(
                            agg.payment_reference,
                            agg.wallet_id,
                            total_amount,
                            payment_id=agg.id,
                        )
                    except InsufficientFundsError:
                        reason = "Insufficient available wallet balance"
                        agg.reject(reason, now=now)
                        await self._repo.save_updates(agg)
                        await self._record_audit(
                            actor_id=command.actor_user_id,
                            actor_role=actor_role,
                            action="PAYMENT_REJECTED",
                            payment_reference=agg.payment_reference,
                            details=reason,
                        )
                        rejection_to_raise = PaymentRejectedError(
                            reason,
                            payment_reference=agg.payment_reference,
                            failed_rule="insufficient_balance",
                        )
                    except (WalletInactiveError, WalletNotFoundError) as exc:
                        reason = str(exc)
                        agg.reject(reason, now=now)
                        await self._repo.save_updates(agg)
                        rejection_to_raise = PaymentRejectedError(
                            reason,
                            payment_reference=agg.payment_reference,
                            failed_rule="wallet_inactive",
                        )
                    else:
                        agg.hold_funds(now=now)
                        agg.dispatch_to_biller(now=now)
                        dispatched = await self._repo.save_updates(agg)
                        await self._record_audit(
                            actor_id=command.actor_user_id,
                            actor_role=actor_role,
                            action="PAYMENT_FUNDS_HELD",
                            payment_reference=agg.payment_reference,
                            details=f"held_amount={agg.total_amount.to_str()}",
                        )
                        await self._record_audit(
                            actor_id=command.actor_user_id,
                            actor_role=actor_role,
                            action="PAYMENT_SENT_TO_BILLER",
                            payment_reference=agg.payment_reference,
                            details=f"biller={biller_code} service={service_code}",
                        )
        except DuplicateIdempotencyKeyError:
            raced_loaded = await self._repo.get_by_idempotency_key(idem_key)
            if raced_loaded is not None:
                return evaluate_existing_idempotent_payment(
                    raced_loaded.to_detail(),
                    expected_idem_payload,
                )
            raise

        if rejection_to_raise is not None:
            raise rejection_to_raise
        assert dispatched is not None

        # Call external biller outside any DB transaction/lock (ADR-003).
        # If any unexpected error or cancellation happens after dispatch commit
        # and before a result is committed, best-effort move to Unknown while
        # preserving the hold and never auto-refunding.
        result_applied = False
        try:
            biller_result = await self._call_biller_adapter(
                dispatched.aggregate,
                idempotency_key=idem_key,
                callback_url=command.callback_url,
                now=now,
            )

            # Phase 3: Apply provider outcome atomically
            if biller_result.outcome is BillerOutcome.ACCEPTED:
                async with self._tx.atomic():
                    locked_accepted = await self._repo.get_by_reference(
                        dispatched.aggregate.payment_reference,
                        for_update=True,
                    )
                    assert locked_accepted is not None
                    if (
                        biller_result.provider_reference
                        and not locked_accepted.aggregate.biller_reference
                    ):
                        locked_accepted.aggregate.biller_reference = (
                            biller_result.provider_reference.strip()
                        )
                        locked_accepted.aggregate.updated_at = now
                        locked_accepted = await self._repo.save_updates(
                            locked_accepted.aggregate
                        )
                result_applied = True
                self._emit_outcome_event(
                    locked_accepted.aggregate,
                    customer_user_id=locked_accepted.customer_user_id,
                    occurred_at=now,
                )
                return locked_accepted.to_detail()

            _, updated_loaded = await self._apply_provider_result_internal(
                biller_result,
                now=now,
            )
            result_applied = True
            return updated_loaded.to_detail()
        except BaseException as exc:
            if not result_applied:
                recovery_reason = (
                    "Payment cancelled after biller dispatch"
                    if isinstance(exc, asyncio.CancelledError)
                    else f"Unexpected post-dispatch failure: {type(exc).__name__}: {exc}"
                )
                recovery_task = asyncio.create_task(
                    self._recover_post_dispatch_to_unknown(
                        dispatched.aggregate.payment_reference,
                        reason=recovery_reason,
                    )
                )
                try:
                    await asyncio.shield(recovery_task)
                except BaseException:  # noqa: BLE001
                    recovery_task.add_done_callback(
                        lambda t: t.exception() if not t.cancelled() else None
                    )
            raise

    async def _call_biller_adapter(
        self,
        agg: PaymentAggregate,
        *,
        idempotency_key: str,
        callback_url: str | None,
        now: datetime,
    ) -> BillerPaymentResult:
        _BILLER_CALLED.set(True)
        try:
            adapter = self._biller_factory.get_adapter(agg.biller_code)
        except UnknownBillerError as exc:
            return BillerPaymentResult(
                outcome=BillerOutcome.FAILED,
                biller_code=agg.biller_code,
                payment_reference=agg.payment_reference,
                error_code="UNKNOWN_BILLER",
                reason=str(exc),
                occurred_at=now,
            )

        request = BillerPaymentRequest(
            payment_reference=agg.payment_reference,
            biller_code=agg.biller_code,
            service_code=agg.service_code,
            customer_account_number=agg.customer_account_number,
            bill_amount=agg.bill_amount.to_decimal(),
            currency="EGP",
            idempotency_key=idempotency_key,
            callback_url=callback_url,
        )
        try:
            return await asyncio.wait_for(
                adapter.pay(request),
                timeout=self._biller_timeout,
            )
        except TimeoutError:
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=agg.biller_code,
                payment_reference=agg.payment_reference,
                error_code="TIMEOUT",
                reason=f"Biller timed out after {self._biller_timeout:g}s.",
                occurred_at=now,
            )
        except Exception as exc:  # noqa: BLE001
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=agg.biller_code,
                payment_reference=agg.payment_reference,
                error_code="TRANSPORT_ERROR",
                reason=f"Ambiguous biller transport error: {exc}",
                occurred_at=now,
            )

    async def apply_provider_result(
        self,
        result: BillerPaymentResult,
    ) -> ProviderResultAck:
        """Apply a verified callback or retry query outcome to the payment (FR-13/14)."""
        ack, _ = await self._apply_provider_result_internal(result)
        return ack

    async def _apply_provider_result_internal(
        self,
        result: BillerPaymentResult,
        *,
        now: datetime | None = None,
    ) -> tuple[ProviderResultAck, LoadedPayment]:
        timestamp = (now or result.occurred_at or datetime.now(UTC)).astimezone(UTC)
        event_to_emit: tuple[PaymentAggregate, int | None, str | None] | None = None

        preloaded = await self._repo.get_by_reference(result.payment_reference)
        if preloaded is None:
            raise PaymentNotFoundError(
                f"Payment '{result.payment_reference}' was not found."
            )
        lock_wallet_ids = await self._resolve_wallet_ids_for_payment(
            preloaded.aggregate,
            require_agent_wallet=(result.outcome is BillerOutcome.COMPLETED),
        )

        async with self._tx.atomic():
            await self._repo.lock_wallets(lock_wallet_ids)
            loaded = await self._repo.get_by_reference(
                result.payment_reference,
                for_update=True,
            )
            if loaded is None:
                raise PaymentNotFoundError(
                    f"Payment '{result.payment_reference}' was not found."
                )

            agg = loaded.aggregate
            if result.biller_code.strip().upper() != agg.biller_code.strip().upper():
                raise DomainValidationError(
                    f"Provider biller_code '{result.biller_code}' does not match "
                    f"payment biller '{agg.biller_code}'."
                )

            # Ignore duplicate callbacks/events once payment reached a terminal state (AC-16.3)
            if agg.current_state in TERMINAL_STATES:
                return (
                    ProviderResultAck(
                        payment_reference=agg.payment_reference,
                        accepted=True,
                        duplicate=True,
                        payment_state=agg.current_state.value,
                    ),
                    loaded,
                )

            if result.outcome is BillerOutcome.ACCEPTED:
                if (
                    result.provider_reference
                    and not agg.biller_reference
                ):
                    agg.biller_reference = result.provider_reference.strip()
                    agg.updated_at = timestamp
                    loaded = await self._repo.save_updates(agg)
                return (
                    ProviderResultAck(
                        payment_reference=agg.payment_reference,
                        accepted=True,
                        duplicate=(agg.current_state is PaymentStatus.SENT_TO_BILLER),
                        payment_state=agg.current_state.value,
                    ),
                    loaded,
                )

            if result.outcome is BillerOutcome.COMPLETED:
                agg.confirm(
                    biller_reference=result.provider_reference,
                    reason="Biller confirmed payment",
                    now=timestamp,
                )
                try:
                    await self._wallet.settle(
                        agg.payment_reference,
                        agg.wallet_id,
                        agg.bill_amount,
                        agg.service_fee,
                        payment_id=agg.id,
                    )
                except DuplicateLedgerOperationError:
                    pass

                if (
                    agg.agent_id is not None
                    and agg.agent_commission.to_decimal() > Decimal("0.00")
                ):
                    agent_wallet = await self._wallet.get_wallet_by_user_id(
                        agg.agent_id
                    )
                    try:
                        await self._wallet.credit_commission(
                            agg.payment_reference,
                            agent_wallet.wallet_id,
                            agg.agent_commission,
                            payment_id=agg.id,
                        )
                    except DuplicateLedgerOperationError:
                        pass

                loaded = await self._repo.save_updates(agg)
                await self._record_audit(
                    actor_id=loaded.customer_user_id,
                    actor_role="SYSTEM",
                    action="PAYMENT_COMPLETED",
                    payment_reference=agg.payment_reference,
                    details=(
                        f"total={agg.total_amount.to_str()} "
                        f"commission={agg.agent_commission.to_str()}"
                    ),
                )
                event_to_emit = (agg, loaded.customer_user_id, None)
                ack = ProviderResultAck(
                    payment_reference=agg.payment_reference,
                    accepted=True,
                    duplicate=False,
                    payment_state=agg.current_state.value,
                )

            elif result.outcome is BillerOutcome.FAILED:
                failure_reason = (
                    result.reason
                    or result.error_code
                    or "Biller refused the payment"
                )
                agg.fail(
                    failure_reason,
                    biller_reference=result.provider_reference,
                    now=timestamp,
                )
                try:
                    await self._wallet.release(
                        agg.payment_reference,
                        agg.wallet_id,
                        agg.total_amount,
                        failure_reason,
                        payment_id=agg.id,
                    )
                except DuplicateLedgerOperationError:
                    pass
                agg.refund(
                    f"Hold released to wallet: {failure_reason}",
                    now=timestamp,
                )
                loaded = await self._repo.save_updates(agg)
                await self._record_audit(
                    actor_id=loaded.customer_user_id,
                    actor_role="SYSTEM",
                    action="PAYMENT_REFUNDED",
                    payment_reference=agg.payment_reference,
                    details=f"released={agg.total_amount.to_str()} reason={failure_reason}",
                )
                event_to_emit = (agg, loaded.customer_user_id, failure_reason)
                ack = ProviderResultAck(
                    payment_reference=agg.payment_reference,
                    accepted=True,
                    duplicate=False,
                    payment_state=agg.current_state.value,
                )

            else:
                # BillerOutcome.UNKNOWN -> remain/transition to Unknown, keep funds held!
                unknown_reason = (
                    result.reason
                    or result.error_code
                    or "Biller timed out (>10s)"
                )
                if agg.current_state is PaymentStatus.SENT_TO_BILLER:
                    agg.mark_unknown(
                        unknown_reason,
                        biller_reference=result.provider_reference,
                        now=timestamp,
                    )
                    loaded = await self._repo.save_updates(agg)
                    await self._record_audit(
                        actor_id=loaded.customer_user_id,
                        actor_role="SYSTEM",
                        action="PAYMENT_UNKNOWN",
                        payment_reference=agg.payment_reference,
                        details=unknown_reason,
                    )
                    event_to_emit = (agg, loaded.customer_user_id, unknown_reason)
                ack = ProviderResultAck(
                    payment_reference=agg.payment_reference,
                    accepted=True,
                    duplicate=False,
                    payment_state=agg.current_state.value,
                )

        if event_to_emit is not None:
            emitted_agg, emitted_uid, emitted_reason = event_to_emit
            self._emit_outcome_event(
                emitted_agg,
                customer_user_id=emitted_uid,
                reason=emitted_reason,
                occurred_at=timestamp,
            )
        return ack, loaded

    async def release_stuck_funds_held(
        self,
        payment_reference: str,
        *,
        reason: str = "Crash recovery: payment stuck in FundsHeld without biller dispatch",
        now: datetime | None = None,
    ) -> PaymentStatus:
        """Recover a payment stranded in FundsHeld after a crash before dispatch (Q-03)."""
        timestamp = (now or datetime.now(UTC)).astimezone(UTC)
        event_to_emit: tuple[PaymentAggregate, int | None, str] | None = None

        preloaded = await self._repo.get_by_reference(payment_reference)
        if preloaded is None:
            raise PaymentNotFoundError(
                f"Payment '{payment_reference}' was not found."
            )
        lock_wallet_ids = await self._resolve_wallet_ids_for_payment(
            preloaded.aggregate,
            require_agent_wallet=False,
        )

        async with self._tx.atomic():
            await self._repo.lock_wallets(lock_wallet_ids)
            loaded = await self._repo.get_by_reference(payment_reference, for_update=True)
            if loaded is None:
                raise PaymentNotFoundError(
                    f"Payment '{payment_reference}' was not found."
                )
            agg = loaded.aggregate
            if agg.current_state is not PaymentStatus.FUNDS_HELD:
                return agg.current_state

            # Follow Brief §2.5 transitions strictly: FundsHeld -> SentToBiller -> Failed -> Refunded
            agg.dispatch_to_biller(now=timestamp)
            agg.fail(reason, now=timestamp)
            try:
                await self._wallet.release(
                    agg.payment_reference,
                    agg.wallet_id,
                    agg.total_amount,
                    reason,
                    payment_id=agg.id,
                )
            except DuplicateLedgerOperationError:
                pass
            agg.refund(f"Recovery hold release: {reason}", now=timestamp)
            loaded = await self._repo.save_updates(agg)
            await self._record_audit(
                actor_id=loaded.customer_user_id,
                actor_role="SYSTEM",
                action="PAYMENT_RECOVERY_REFUNDED",
                payment_reference=agg.payment_reference,
                details=reason,
            )
            event_to_emit = (agg, loaded.customer_user_id, reason)
            final_state = agg.current_state

        if event_to_emit is not None:
            emitted_agg, emitted_uid, emitted_reason = event_to_emit
            self._emit_outcome_event(
                emitted_agg,
                customer_user_id=emitted_uid,
                reason=emitted_reason,
                occurred_at=timestamp,
            )
        return final_state

    async def get_payment_by_reference(
        self, payment_reference: str
    ) -> PaymentDetail | None:
        """Return full payment details and transition history by reference (FR-20)."""
        loaded = await self._repo.get_by_reference(payment_reference)
        return loaded.to_detail() if loaded is not None else None

    async def list_payments_for_wallet(
        self,
        wallet_id: int,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[PaymentDetail]:
        """Return paginated payment history for a wallet."""
        return await self._repo.list_payments_for_wallet(
            wallet_id, limit=limit, offset=offset
        )
