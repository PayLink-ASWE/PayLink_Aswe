"""REST API for payment creation, retrieval and state history."""
from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db_session
from app.modules.accounts.repository import SqlAlchemyAccountsRepository
from app.modules.accounts.service import AccountsService
from app.modules.biller_integration.adapters.aquaco.adapter import AquaCoAdapter
from app.modules.biller_integration.adapters.electroco.adapter import ElectroCoAdapter
from app.modules.biller_integration.adapters.topupnet.adapter import TopUpNetAdapter
from app.modules.biller_integration.factory import BillerAdapterFactory
from app.modules.catalog.repository import SqlAlchemyCatalogRepository
from app.modules.fees.repository import SqlAlchemyFeeRepository
from app.modules.fees.service import FeeService
from app.modules.fraud.service import FraudService
from app.modules.payments.idempotency import IdempotencyConflictError
from app.modules.payments.events import payment_event_bus
from app.modules.payments.repository import SqlAlchemyPaymentRepository
from app.modules.payments.schemas import CreatePaymentRequest, PaymentHistoryItem, PaymentResponse
from app.modules.wallet.repository import SqlAlchemyWalletRepository
from app.modules.wallet.service import WalletService

router = APIRouter(prefix="/payments", tags=["Payments"])


def build_payment_service(session: AsyncSession):
    from app.modules.payments.service import PaymentService
    settings = get_settings()
    wallet = WalletService(SqlAlchemyWalletRepository(session))
    accounts = AccountsService(
        SqlAlchemyAccountsRepository(session), wallet_port=wallet,
        basic_daily_limit=settings.basic_daily_limit_egp,
        verified_daily_limit=settings.verified_daily_limit_egp,
        agent_commission_rate=settings.agent_commission_rate,
    )
    payment_repo = SqlAlchemyPaymentRepository(session)
    fraud = FraudService(
        accounts_port=accounts,
        payment_activity_port=payment_repo,
        settings=settings,
    )
    fee = FeeService(SqlAlchemyFeeRepository(session))
    catalog = SqlAlchemyCatalogRepository(session)
    adapters = []
    if settings.electroco_base_url:
        adapters.append(ElectroCoAdapter(
            base_url=settings.electroco_base_url,
            timeout_seconds=settings.biller_timeout_seconds,
            api_key=settings.biller_api_key,
        ))
    if settings.aquaco_base_url:
        adapters.append(AquaCoAdapter(
            base_url=settings.aquaco_base_url,
            timeout_seconds=settings.biller_timeout_seconds,
        ))
    if settings.topupnet_base_url:
        adapters.append(TopUpNetAdapter(
            base_url=settings.topupnet_base_url,
            timeout_seconds=settings.biller_timeout_seconds,
            api_key=settings.biller_api_key,
        ))
    return PaymentService(
        session, wallet, fraud, fee, catalog, BillerAdapterFactory(adapters),
        settings=settings, event_bus=payment_event_bus,
    )


def _http_error(exc: Exception) -> HTTPException:
    from app.modules.payments.service import PaymentError, PaymentNotFoundError
    if isinstance(exc, (IdempotencyConflictError,)):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, PaymentNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, PaymentError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=422, detail=str(exc))


@router.post("", response_model=PaymentResponse, status_code=status.HTTP_201_CREATED)
async def create_payment(
    payload: CreatePaymentRequest,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=1, max_length=64),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> PaymentResponse:
    service = build_payment_service(session)
    try:
        payment = await service.create_payment(payload, idempotency_key)
    except Exception as exc:
        raise _http_error(exc) from exc
    return PaymentResponse.model_validate(payment)


@router.get("/{payment_reference}", response_model=PaymentResponse)
async def get_payment(
    payment_reference: str,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> PaymentResponse:
    try:
        payment = await build_payment_service(session).get_payment(payment_reference)
    except Exception as exc:
        raise _http_error(exc) from exc
    return PaymentResponse.model_validate(payment)


@router.get("/{payment_reference}/history", response_model=list[PaymentHistoryItem])
async def get_payment_history(
    payment_reference: str,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> list[PaymentHistoryItem]:
    try:
        rows = await build_payment_service(session).get_history(payment_reference)
    except Exception as exc:
        raise _http_error(exc) from exc
    return [PaymentHistoryItem.model_validate(row) for row in rows]


async def get_payment_result_port(
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
):
    """P2 implementation of the result handoff required by P3's callback router."""
    return build_payment_service(session)
