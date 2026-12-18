# Owner: P2 | payments router
"""FastAPI endpoints for Bill Inquiry (FR-8) and Bill Payment Execution (FR-9..FR-14)."""

from __future__ import annotations

import asyncio
import random
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db_session
from app.core.errors import AuthorizationError, DomainValidationError
from app.core.event_bus import InProcessEventBus, get_shared_event_bus
from app.core.money import Money
from app.core.security import AuthenticatedActor, require_customer_or_agent
from app.modules.accounts.repository import SqlAlchemyAccountsRepository
from app.modules.accounts.service import AccountsService
from app.modules.audit.repository import AuditRepository
from app.modules.audit.service import AuditService
from app.modules.biller_integration.factory import BillerAdapterFactory
from app.modules.biller_integration.registry import build_biller_adapter_factory
from app.modules.catalog.repository import SqlAlchemyCatalogRepository
from app.modules.catalog.service import CatalogService
from app.modules.fees.repository import SqlAlchemyFeeRepository
from app.modules.fees.service import FeeService
from app.modules.fraud.service import FraudService
from app.modules.payments.contracts import (
    BillInquiryCommand,
    CreatePaymentCommand,
    PaymentDetail,
    PaymentNotFoundError,
)
from app.modules.payments.repository import (
    SqlAlchemyPaymentRepository,
    SqlAlchemyTransactionManager,
)
from app.modules.payments.schemas import (
    BillInquiryApiRequest,
    BillInquiryApiResponse,
    CreatePaymentApiRequest,
    PaymentApiResponse,
    PaymentHistoryApiResponse,
    PaymentListApiResponse,
)
from app.modules.payments.service import biller_call_started
from app.modules.payments.states import PaymentStatus
from app.modules.wallet.repository import SqlAlchemyWalletRepository
from app.modules.wallet.service import WalletService

if TYPE_CHECKING:
    from app.modules.payments.service import PaymentService

router = APIRouter(prefix="/api/v1/payments", tags=["Payments"])


def get_biller_adapter_factory() -> BillerAdapterFactory:
    """Build default BillerAdapterFactory; override in app wiring or tests."""
    settings = get_settings()
    return build_biller_adapter_factory(settings)


def get_event_bus() -> InProcessEventBus:
    """Provide the shared domain event bus for payment outcome notifications."""
    return get_shared_event_bus()


def build_payment_service(
    session: AsyncSession,
    *,
    biller_factory: BillerAdapterFactory,
    event_bus: InProcessEventBus,
) -> PaymentService:
    """Construct PaymentService wired with module ports sharing the provided session."""
    settings = get_settings()
    audit_service = AuditService(AuditRepository(session))
    wallet_service = WalletService(
        SqlAlchemyWalletRepository(session),
        audit_recorder=audit_service.record,
    )
    accounts_service = AccountsService(
        SqlAlchemyAccountsRepository(session),
        wallet_port=wallet_service,
        audit_recorder=audit_service.record,
        basic_daily_limit=settings.basic_daily_limit_egp,
        verified_daily_limit=settings.verified_daily_limit_egp,
        agent_commission_rate=settings.agent_commission_rate,
    )
    catalog_service = CatalogService(
        SqlAlchemyCatalogRepository(session),
        audit_port=audit_service,
        min_single_payment_egp=settings.min_single_payment_egp,
        max_single_payment_egp=settings.max_single_payment_egp,
    )
    fee_service = FeeService(SqlAlchemyFeeRepository(session))
    payment_repo = SqlAlchemyPaymentRepository(session)
    fraud_service = FraudService(
        accounts_port=accounts_service,
        payment_activity_port=payment_repo,
        settings=settings,
    )
    from app.modules.payments.service import PaymentService

    return PaymentService(
        repository=payment_repo,
        tx_manager=SqlAlchemyTransactionManager(session),
        catalog_port=catalog_service,
        fee_port=fee_service,
        biller_factory=biller_factory,
        accounts_port=accounts_service,
        wallet_port=wallet_service,
        fraud_port=fraud_service,
        audit_port=audit_service,
        event_bus=event_bus,
        biller_timeout_seconds=float(settings.biller_timeout_seconds),
        default_commission_rate=settings.agent_commission_rate,
    )


async def get_payment_service(
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    biller_factory: BillerAdapterFactory = Depends(get_biller_adapter_factory),  # noqa: B008
    event_bus: InProcessEventBus = Depends(get_event_bus),  # noqa: B008
) -> AsyncIterator[PaymentService]:
    """Construct PaymentService wired with module ports sharing the request session."""
    service = build_payment_service(
        session,
        biller_factory=biller_factory,
        event_bus=event_bus,
    )
    yield service
    if session.in_transaction():
        await session.commit()


def get_wallet_lookup_service(
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> WalletService:
    """Provide WalletService for ownership lookups on GET payment endpoints."""
    return WalletService(SqlAlchemyWalletRepository(session))


@router.post("/inquiry", response_model=BillInquiryApiResponse)
async def inquire_bill(
    payload: BillInquiryApiRequest,
    _actor: AuthenticatedActor = Depends(require_customer_or_agent),  # noqa: B008
    service: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> BillInquiryApiResponse:
    """Inquire about a bill amount, fee, and total without creating a payment (FR-8)."""
    breakdown = await service.inquire_bill(
        BillInquiryCommand(
            biller_code=payload.biller_code,
            service_code=payload.service_code,
            customer_account_number=payload.customer_account_number,
            extra_fields=payload.extra_fields,
        )
    )
    return BillInquiryApiResponse.from_breakdown(breakdown)


@router.post(
    "",
    response_model=PaymentApiResponse,
    status_code=status.HTTP_201_CREATED,
)
async def pay_bill(
    payload: CreatePaymentApiRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    actor: AuthenticatedActor = Depends(require_customer_or_agent),  # noqa: B008
    service: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> PaymentApiResponse:
    """Execute an idempotent two-phase wallet bill payment (FR-9 .. FR-14)."""
    if idempotency_key is None or not idempotency_key.strip():
        raise DomainValidationError("Idempotency-Key header is required.")

    if actor.role == "AGENT":
        if payload.customer_user_id is None:
            raise DomainValidationError(
                "customer_user_id is required when an agent submits a bill payment."
            )
        target_customer_id = payload.customer_user_id
        agent_id: int | None = actor.user_id
    else:
        target_customer_id = payload.customer_user_id or actor.user_id
        agent_id = None

    command = CreatePaymentCommand(
        actor_user_id=actor.user_id,
        actor_role=actor.role,
        customer_user_id=target_customer_id,
        idempotency_key=idempotency_key,
        biller_code=payload.biller_code,
        service_code=payload.service_code,
        customer_account_number=payload.customer_account_number,
        bill_amount=Money.from_value(payload.bill_amount),
        extra_fields=payload.extra_fields,
        agent_id=agent_id,
        callback_url=payload.callback_url,
    )

    # STEP 2: a deadlock/serialization failure before the biller call is safe to
    # retry -- the rolled-back attempt never charged the customer, and pay_bill's
    # idempotency recheck returns an existing payment if a racer won.  Never
    # retry after dispatch: that could charge the same biller twice.
    for attempt in range(3):
        try:
            detail = await service.pay_bill(command)
            break
        except DBAPIError as exc:
            sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
            if (
                sqlstate not in {"40P01", "40001"}
                or attempt == 2
                or biller_call_started()
            ):
                raise
            await asyncio.sleep(random.uniform(0.01, 0.05) * (attempt + 1))

    if detail.is_duplicate:
        response.status_code = status.HTTP_200_OK
    elif detail.current_state in (
        PaymentStatus.SENT_TO_BILLER,
        PaymentStatus.UNKNOWN,
    ):
        response.status_code = status.HTTP_202_ACCEPTED
    else:
        response.status_code = status.HTTP_201_CREATED

    return PaymentApiResponse.from_detail(detail)


@router.get("", response_model=PaymentListApiResponse)
async def list_my_payments(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: AuthenticatedActor = Depends(require_customer_or_agent),  # noqa: B008
    service: PaymentService = Depends(get_payment_service),  # noqa: B008
    wallet_service: WalletService = Depends(get_wallet_lookup_service),  # noqa: B008
) -> PaymentListApiResponse:
    """List paginated payments belonging to the authenticated user's wallet."""
    wallet = await wallet_service.get_wallet_by_user_id(actor.user_id)
    payments = await service.list_payments_for_wallet(
        wallet.wallet_id, limit=limit, offset=offset
    )
    return PaymentListApiResponse(
        wallet_id=wallet.wallet_id,
        payments=[PaymentApiResponse.from_detail(p) for p in payments],
    )


async def _get_authorized_payment_detail(
    payment_reference: str,
    actor: AuthenticatedActor,
    service: PaymentService,
) -> PaymentDetail:
    detail = await service.get_payment_by_reference(payment_reference)
    if detail is None:
        raise PaymentNotFoundError(
            f"Payment '{payment_reference}' was not found."
        )
    if (
        actor.role == "CUSTOMER"
        and detail.customer_user_id is not None
        and detail.customer_user_id != actor.user_id
    ):
        raise AuthorizationError("You do not have access to this payment.")
    if actor.role == "AGENT" and detail.agent_id != actor.user_id:
        raise AuthorizationError("You do not have access to this payment.")
    return detail


@router.get("/{payment_reference}", response_model=PaymentApiResponse)
async def get_payment(
    payment_reference: str,
    actor: AuthenticatedActor = Depends(require_customer_or_agent),  # noqa: B008
    service: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> PaymentApiResponse:
    """Retrieve a single payment and its state history owned by the caller."""
    detail = await _get_authorized_payment_detail(payment_reference, actor, service)
    return PaymentApiResponse.from_detail(detail)


@router.get("/{payment_reference}/history", response_model=PaymentHistoryApiResponse)
async def get_payment_history(
    payment_reference: str,
    actor: AuthenticatedActor = Depends(require_customer_or_agent),  # noqa: B008
    service: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> PaymentHistoryApiResponse:
    """Retrieve the lifecycle state-transition history for a payment owned by the caller."""
    detail = await _get_authorized_payment_detail(payment_reference, actor, service)
    return PaymentHistoryApiResponse.from_detail(detail)
