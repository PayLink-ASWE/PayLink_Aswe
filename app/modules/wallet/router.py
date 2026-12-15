# Owner: P1 | wallet router
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.money import InvalidMoneyError, Money
from app.core.security import AuthenticatedActor, require_customer_or_agent
from app.modules.audit.repository import AuditRepository
from app.modules.audit.service import AuditService
from app.modules.wallet.contracts import (
    DuplicateLedgerOperationError,
    WalletError,
    WalletInactiveError,
    WalletNotFoundError,
)
from app.modules.wallet.repository import SqlAlchemyWalletRepository
from app.modules.wallet.schemas import (
    LedgerEntryResponse,
    LedgerHistoryResponse,
    TopUpRequest,
    TopUpResponse,
    WalletBalanceResponse,
)
from app.modules.wallet.service import WalletService

router = APIRouter(prefix="/wallet", tags=["Wallet"])


def _build_wallet_service(session: AsyncSession) -> WalletService:
    audit_service = AuditService(AuditRepository(session))
    return WalletService(
        SqlAlchemyWalletRepository(session),
        audit_recorder=audit_service.record,
    )


def _raise_http_for_wallet_error(exc: WalletError | InvalidMoneyError) -> None:
    if isinstance(exc, WalletNotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, DuplicateLedgerOperationError):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, WalletInactiveError):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.get("", response_model=WalletBalanceResponse)
async def get_wallet(
    actor: AuthenticatedActor = Depends(require_customer_or_agent), # noqa: B008
    session: AsyncSession = Depends(get_db_session), # noqa: B008
) -> WalletBalanceResponse:
    """Return available and held balances derived from the ledger (FR-3, FR-5)."""
    service = _build_wallet_service(session)
    try:
        summary = await service.get_wallet_by_user_id(actor.user_id)
        balances = await service.get_balances(summary.wallet_id)
    except WalletError as exc:
        _raise_http_for_wallet_error(exc)
    return WalletBalanceResponse(
        wallet_id=balances.wallet_id,
        available_balance=balances.available.to_str(),
        held_balance=balances.held.to_str(),
        currency=balances.currency,
        status=balances.status,
    )


@router.get("/ledger", response_model=LedgerHistoryResponse)
async def get_wallet_ledger(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: AuthenticatedActor = Depends(require_customer_or_agent), # noqa: B008
    session: AsyncSession = Depends(get_db_session), # noqa: B008
) -> LedgerHistoryResponse:
    """Return immutable ledger transaction history for the caller's wallet (FR-3)."""
    service = _build_wallet_service(session)
    try:
        summary = await service.get_wallet_by_user_id(actor.user_id)
        entries = await service.get_ledger_entries(
            summary.wallet_id, limit=limit, offset=offset
        )
    except WalletError as exc:
        _raise_http_for_wallet_error(exc)
    return LedgerHistoryResponse(
        wallet_id=summary.wallet_id,
        entries=[
            LedgerEntryResponse(
                entry_id=e.entry_id,
                wallet_id=e.wallet_id,
                entry_type=e.entry_type,
                balance_type=e.balance_type,
                operation_type=e.operation_type,
                amount=e.amount.to_str(),
                currency=e.currency,
                reference_id=e.reference_id,
                payment_id=e.payment_id,
                description=e.description,
                created_at=e.created_at,
            )
            for e in entries
        ],
    )


@router.post(
    "/topups",
    response_model=TopUpResponse,
    status_code=status.HTTP_201_CREATED,
)
async def top_up_wallet(
    payload: TopUpRequest,
    actor: AuthenticatedActor = Depends(require_customer_or_agent), # noqa: B008
    session: AsyncSession = Depends(get_db_session), # noqa: B008
) -> TopUpResponse:
    """Credit the caller's wallet via simulated card or agent cash (FR-4)."""
    service = _build_wallet_service(session)
    try:
        async with session.begin():
            summary = await service.get_wallet_by_user_id(actor.user_id)
            result = await service.top_up(
                wallet_id=summary.wallet_id,
                amount=Money(payload.amount),
                reference_id=payload.reference_id,
                source=payload.source,
                agent_id=payload.agent_id,
                description=payload.description,
            )
    except (WalletError, InvalidMoneyError) as exc:
        _raise_http_for_wallet_error(exc)
    return TopUpResponse(
        wallet_id=result.wallet_id,
        amount=result.amount.to_str(),
        reference_id=result.reference_id,
        source=result.source,
        available_balance=result.available_after.to_str(),
    )
