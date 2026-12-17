# Owner: P4/P3 | admin router (FR-24 runtime fee configuration)
"""FastAPI endpoints for runtime fee-rule and promotion administration (FR-24)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import AuthenticatedActor, require_admin
from app.modules.audit.contracts import AuditPort
from app.modules.audit.repository import AuditRepository
from app.modules.audit.service import AuditService
from app.modules.fees.contracts import FeeConfigurationError, FeeRuleNotFoundError
from app.modules.fees.repository import SqlAlchemyFeeRepository
from app.modules.fees.schemas import (
    FeeRuleCreateRequest,
    FeeRuleResponse,
    FeeRuleUpdateRequest,
)
from app.modules.fees.service import FeeAdminActor, FeeAdminService

router = APIRouter(prefix="/api/v1/admin", tags=["Fee & Config Admin"])


def get_fee_admin_audit_port(
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> AuditPort:
    """Provide the shared AuditPort backed by the request-scoped DB session."""
    return AuditService(AuditRepository(session))


def get_fee_admin_service(
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    audit_port: AuditPort = Depends(get_fee_admin_audit_port),  # noqa: B008
) -> FeeAdminService:
    """Construct FeeAdminService backed by SqlAlchemyFeeRepository and AuditPort."""
    return FeeAdminService(
        SqlAlchemyFeeRepository(session),
        audit_port=audit_port,
    )


def require_fee_admin_actor(
    actor: AuthenticatedActor = Depends(require_admin),  # noqa: B008
) -> FeeAdminActor:
    """Adapt AuthenticatedActor into FeeAdminActor."""
    return FeeAdminActor(
        user_id=actor.user_id,
        role=actor.role,
        ip_address=actor.ip_address,
    )


@router.get("/fee-rules", response_model=list[FeeRuleResponse])
async def list_fee_rules(
    biller_code: str | None = Query(default=None),
    rule_status: str | None = Query(default=None, alias="status"),
    actor: FeeAdminActor = Depends(require_fee_admin_actor),  # noqa: B008
    service: FeeAdminService = Depends(get_fee_admin_service),  # noqa: B008
) -> list[FeeRuleResponse]:
    """List configured fee rules (FR-24)."""
    try:
        return await service.list_fee_rules(
            actor=actor,
            biller_code=biller_code,
            status=rule_status,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.post(
    "/fee-rules",
    response_model=FeeRuleResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_fee_rule(
    payload: FeeRuleCreateRequest,
    actor: FeeAdminActor = Depends(require_fee_admin_actor),  # noqa: B008
    service: FeeAdminService = Depends(get_fee_admin_service),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> FeeRuleResponse:
    """Create a fee rule or promotional waiver without redeploying (FR-24)."""
    try:
        async with session.begin():
            return await service.create_fee_rule(payload, actor=actor)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except (FeeConfigurationError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.patch("/fee-rules/{rule_id}", response_model=FeeRuleResponse)
async def update_fee_rule(
    rule_id: int,
    payload: FeeRuleUpdateRequest,
    actor: FeeAdminActor = Depends(require_fee_admin_actor),  # noqa: B008
    service: FeeAdminService = Depends(get_fee_admin_service),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> FeeRuleResponse:
    """Edit fee rule amounts, promotion dates, or ACTIVE/INACTIVE status (FR-24)."""
    try:
        async with session.begin():
            return await service.update_fee_rule(rule_id, payload, actor=actor)
    except FeeRuleNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except (FeeConfigurationError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
