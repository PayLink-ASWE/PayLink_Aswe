# Owner: P3 | support router (FR-20 Support payment search API)
"""FastAPI endpoints for Support employee operations (FR-20 / US-22)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import AuthenticatedActor, require_support
from app.modules.audit.contracts import AuditPort
from app.modules.audit.repository import AuditRepository
from app.modules.audit.service import AuditService
from app.modules.payments.contracts import PaymentQueryPort
from app.modules.payments.router import get_payment_service
from app.modules.payments.schemas import PaymentApiResponse
from app.modules.support.service import SupportService

router = APIRouter(prefix="/api/v1/support", tags=["Support"])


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


def get_support_service(
    payment_query_port: PaymentQueryPort = Depends(get_payment_query_port),  # noqa: B008
    audit_port: AuditPort = Depends(get_audit_port),  # noqa: B008
) -> SupportService:
    """Construct SupportService backed by P2's PaymentQueryPort and AuditPort."""
    return SupportService(
        payment_query_port=payment_query_port,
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
