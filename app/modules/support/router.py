# Owner: P2/P4 | support router (FR-20 Support payment search API by P3)
"""FastAPI endpoints for Support employee operations (FR-20 / US-22)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.core.security import AuthenticatedActor, require_support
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


def get_support_service(
    payment_query_port: PaymentQueryPort = Depends(get_payment_query_port),  # noqa: B008
) -> SupportService:
    """Construct SupportService backed by P2's PaymentQueryPort."""
    return SupportService(payment_query_port=payment_query_port)


@router.get("/payments/{payment_reference}", response_model=PaymentApiResponse)
async def search_payment_by_reference(
    payment_reference: str,
    _actor: AuthenticatedActor = Depends(require_support),  # noqa: B008
    service: SupportService = Depends(get_support_service),  # noqa: B008
) -> PaymentApiResponse:
    """Search a payment by unique reference and return full state history (FR-20)."""
    detail = await service.get_payment_by_reference(payment_reference)
    return PaymentApiResponse.from_detail(detail)
