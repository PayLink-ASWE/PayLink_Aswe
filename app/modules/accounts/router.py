# Owner: P1 | accounts router
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db_session
from app.core.errors import AuthorizationError
from app.core.security import AuthenticatedActor, get_current_actor
from app.modules.accounts.contracts import (
    AccountError,
    AccountNotFoundError,
    DuplicateAccountError,
    RegisterCustomerInput,
    UserRole,
    VerificationError,
)
from app.modules.accounts.repository import SqlAlchemyAccountsRepository
from app.modules.accounts.schemas import (
    CustomerProfileResponse,
    LoginRequest,
    LoginResponse,
    LoginUserResponse,
    RegisterCustomerRequest,
    VerifyCustomerRequest,
)
from app.modules.accounts.service import AccountsService
from app.modules.audit.repository import AuditRepository
from app.modules.audit.service import AuditService
from app.modules.wallet.repository import SqlAlchemyWalletRepository
from app.modules.wallet.service import WalletService

router = APIRouter(prefix="/accounts", tags=["Accounts"])


def _build_accounts_service(session: AsyncSession) -> AccountsService:
    settings = get_settings()
    audit_service = AuditService(AuditRepository(session))
    wallet_service = WalletService(
        SqlAlchemyWalletRepository(session),
        audit_recorder=audit_service.record,
    )
    return AccountsService(
        SqlAlchemyAccountsRepository(session),
        wallet_port=wallet_service,
        audit_recorder=audit_service.record,
        basic_daily_limit=settings.basic_daily_limit_egp,
        verified_daily_limit=settings.verified_daily_limit_egp,
        agent_commission_rate=settings.agent_commission_rate,
    )


def _raise_http_for_account_error(exc: AccountError) -> None:
    if isinstance(exc, AccountNotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, DuplicateAccountError):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, VerificationError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post(
    "/register",
    response_model=CustomerProfileResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register_customer(
    payload: RegisterCustomerRequest,
    session: AsyncSession = Depends(get_db_session), # noqa: B008
) -> CustomerProfileResponse:
    """Register a basic customer account and provision its EGP wallet (FR-1)."""
    service = _build_accounts_service(session)
    try:
        async with session.begin():
            profile = await service.register_customer(
                RegisterCustomerInput(
                    full_name=payload.full_name,
                    phone_number=payload.phone_number,
                    email=payload.email,
                    password=payload.password,
                )
            )
    except AccountError as exc:
        _raise_http_for_account_error(exc)
    return CustomerProfileResponse(
        user_id=profile.user_id,
        verification_level=profile.verification_level,
        national_id=profile.national_id,
        daily_payment_limit=profile.daily_payment_limit.to_str(),
        kyc_verified_at=profile.kyc_verified_at,
        status=profile.status,
        blocked_until=profile.blocked_until,
    )


@router.post(
    "/{account_id}/verify",
    response_model=CustomerProfileResponse,
)
async def verify_customer(
    account_id: int,
    payload: VerifyCustomerRequest,
    actor: AuthenticatedActor = Depends(get_current_actor), # noqa: B008
    session: AsyncSession = Depends(get_db_session), # noqa: B008
) -> CustomerProfileResponse:
    """Upgrade a basic customer to VERIFIED and raise daily limit (FR-2)."""
    if actor.user_id != account_id and actor.role not in {
        UserRole.SUPPORT.value,
        UserRole.ADMIN.value,
    }:
        raise AuthorizationError("You do not have permission to verify this account.")
    service = _build_accounts_service(session)
    try:
        async with session.begin():
            profile = await service.upgrade_to_verified(
                customer_id=account_id,
                national_id=payload.national_id,
                actor_id=actor.user_id,
                actor_role=actor.role,
            )
    except AccountError as exc:
        _raise_http_for_account_error(exc)
    return CustomerProfileResponse(
        user_id=profile.user_id,
        verification_level=profile.verification_level,
        national_id=profile.national_id,
        daily_payment_limit=profile.daily_payment_limit.to_str(),
        kyc_verified_at=profile.kyc_verified_at,
        status=profile.status,
        blocked_until=profile.blocked_until,
    )


@router.post(
    "/login",
    response_model=LoginResponse,
)
async def login(
    payload: LoginRequest,
    session: AsyncSession = Depends(get_db_session), # noqa: B008
) -> LoginResponse:
    """Authenticate a registered account and return a Bearer access token."""
    service = _build_accounts_service(session)
    token, account = await service.authenticate(payload.identifier, payload.password)
    return LoginResponse(
        access_token=token,
        token_type="Bearer",
        user=LoginUserResponse(
            user_id=account.user_id,
            full_name=account.full_name,
            role=account.role,
            status=account.status,
        ),
    )
