# Owner: P3 | support router (FR-20 payment search & FR-21 account block/unblock)
"""FastAPI endpoints for Support employee operations (FR-20 / FR-21)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import AfterValidator, BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db_session
from app.core.security import AuthenticatedActor, require_support
from app.modules.accounts.contracts import (
    AccountError,
    AccountNotFoundError,
    AccountProfile,
    AccountsPort,
    UserRole,
    UserStatus,
)
from app.modules.accounts.repository import SqlAlchemyAccountsRepository
from app.modules.accounts.service import AccountsService
from app.modules.audit.contracts import AuditPort
from app.modules.audit.repository import AuditRepository
from app.modules.audit.service import AuditService
from app.modules.payments.contracts import PaymentQueryPort
from app.modules.payments.router import get_payment_service
from app.modules.payments.schemas import PaymentApiResponse
from app.modules.support.service import SupportService
from app.modules.wallet.repository import SqlAlchemyWalletRepository
from app.modules.wallet.service import WalletService

router = APIRouter(prefix="/api/v1/support", tags=["Support"])


def _require_non_blank(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Reason must not be empty or whitespace.")
    return cleaned


NonBlankReason = Annotated[str, AfterValidator(_require_non_blank)]


class SupportBlockAccountRequest(BaseModel):
    """Request body for blocking a customer or agent account (FR-21 / US-23)."""

    model_config = ConfigDict(extra="forbid")

    reason: NonBlankReason
    blocked_until: datetime | None = None


class SupportUnblockAccountRequest(BaseModel):
    """Request body for unblocking a blocked account (FR-21 / US-23)."""

    model_config = ConfigDict(extra="forbid")

    reason: NonBlankReason


class SupportAccountStatusResponse(BaseModel):
    """Response reflecting updated account block status (FR-21)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    user_id: int
    full_name: str
    phone_number: str
    email: str
    role: UserRole
    status: UserStatus
    blocked_until: datetime | None = None

    @classmethod
    def from_profile(cls, profile: AccountProfile) -> SupportAccountStatusResponse:
        return cls(
            user_id=profile.user_id,
            full_name=profile.full_name,
            phone_number=profile.phone_number,
            email=profile.email,
            role=profile.role,
            status=profile.status,
            blocked_until=profile.blocked_until,
        )


def get_payment_query_port(
    payment_service: PaymentQueryPort = Depends(get_payment_service),  # noqa: B008
) -> PaymentQueryPort:
    """Provide P2's PaymentQueryPort implementation for read-only support lookups."""
    return payment_service


def get_audit_port(
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> AuditPort:
    """Provide the shared AuditPort backed by the request-scoped DB session."""
    return AuditService(AuditRepository(session))


def get_accounts_port(
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    audit_port: AuditPort = Depends(get_audit_port),  # noqa: B008
) -> AccountsPort:
    """Provide P1's AccountsPort wired with the shared session and AuditPort."""
    settings = get_settings()
    wallet_service = WalletService(
        SqlAlchemyWalletRepository(session),
        audit_recorder=audit_port.record,
    )
    return AccountsService(
        SqlAlchemyAccountsRepository(session),
        wallet_port=wallet_service,
        audit_recorder=audit_port.record,
        basic_daily_limit=settings.basic_daily_limit_egp,
        verified_daily_limit=settings.verified_daily_limit_egp,
        agent_commission_rate=settings.agent_commission_rate,
    )


def get_support_service(
    payment_query_port: PaymentQueryPort = Depends(get_payment_query_port),  # noqa: B008
    accounts_port: AccountsPort = Depends(get_accounts_port),  # noqa: B008
    audit_port: AuditPort = Depends(get_audit_port),  # noqa: B008
) -> SupportService:
    """Construct SupportService backed by PaymentQueryPort, AccountsPort, and AuditPort."""
    return SupportService(
        payment_query_port=payment_query_port,
        accounts_port=accounts_port,
        audit_port=audit_port,
    )


@router.get("/payments/{payment_reference}", response_model=PaymentApiResponse)
async def search_payment_by_reference(
    payment_reference: str,
    actor: AuthenticatedActor = Depends(require_support),  # noqa: B008
    service: SupportService = Depends(get_support_service),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> PaymentApiResponse:
    """Search a payment by unique reference and return full state history (FR-20)."""
    # The audit row is flushed by AuditRepository and committed with the read
    # transaction, so support lookups leave a durable audit trail.
    async with session.begin():
        detail = await service.get_payment_by_reference(
            payment_reference,
            actor_id=actor.user_id,
            actor_role=actor.role,
            ip_address=actor.ip_address,
        )
    return PaymentApiResponse.from_detail(detail)


@router.post(
    "/accounts/{account_id}/block",
    response_model=SupportAccountStatusResponse,
)
async def block_account(
    account_id: int,
    payload: SupportBlockAccountRequest,
    actor: AuthenticatedActor = Depends(require_support),  # noqa: B008
    service: SupportService = Depends(get_support_service),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> SupportAccountStatusResponse:
    """Block a customer/agent account with an audited support reason (FR-21 / US-23)."""
    try:
        async with session.begin():
            profile = await service.block_account(
                account_id,
                payload.reason,
                blocked_until=payload.blocked_until,
                actor_id=actor.user_id,
                actor_role=actor.role,
                ip_address=actor.ip_address,
            )
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AccountError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return SupportAccountStatusResponse.from_profile(profile)


@router.post(
    "/accounts/{account_id}/unblock",
    response_model=SupportAccountStatusResponse,
)
async def unblock_account(
    account_id: int,
    payload: SupportUnblockAccountRequest,
    actor: AuthenticatedActor = Depends(require_support),  # noqa: B008
    service: SupportService = Depends(get_support_service),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> SupportAccountStatusResponse:
    """Unblock a previously blocked account and restore ACTIVE status (FR-21 / US-23)."""
    try:
        async with session.begin():
            profile = await service.unblock_account(
                account_id,
                payload.reason,
                actor_id=actor.user_id,
                actor_role=actor.role,
                ip_address=actor.ip_address,
            )
    except AccountNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AccountError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return SupportAccountStatusResponse.from_profile(profile)
