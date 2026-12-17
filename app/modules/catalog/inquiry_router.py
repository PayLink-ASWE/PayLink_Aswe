# Owner: P3 | catalog-path bill inquiry alias
"""FR-8 bill inquiry at the catalog-scoped path, delegating to P2's service.

`docs/design/module-contracts.md` documents
``POST /api/v1/billers/{biller_code}/services/{service_code}/inquiry`` as the
Inquiry API, while P2 implemented ``POST /api/v1/payments/inquiry`` with the
biller/service codes in the JSON body. Both are valid clients of the same use
case (US-10/FR-8), so this module exposes the documented catalog-scoped path as
a thin alias.

It contains **no** inquiry logic: it maps path + body into the existing
``BillInquiryCommand`` and calls ``PaymentService.inquire_bill``. The original
``/payments/inquiry`` route is untouched, so existing clients keep working.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends

from app.core.errors import DomainValidationError
from app.core.security import AuthenticatedActor, require_customer_or_agent
from app.modules.catalog.schemas import BillInquiryPathRequest
from app.modules.payments.contracts import BillInquiryCommand
from app.modules.payments.router import get_payment_service
from app.modules.payments.schemas import BillInquiryApiResponse

if TYPE_CHECKING:
    from app.modules.payments.service import PaymentService

router = APIRouter(prefix="/api/v1/billers", tags=["Bill Inquiry"])


@router.post(
    "/{biller_code}/services/{service_code}/inquiry",
    response_model=BillInquiryApiResponse,
)
async def inquire_bill_at_catalog_path(
    biller_code: str,
    service_code: str,
    payload: BillInquiryPathRequest,
    _actor: AuthenticatedActor = Depends(require_customer_or_agent),  # noqa: B008
    service: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> BillInquiryApiResponse:
    """Inquire about a bill at the documented catalog-scoped path (FR-8 / US-10)."""
    if (
        payload.biller_code is not None
        and payload.biller_code.strip().upper() != biller_code.strip().upper()
    ):
        raise DomainValidationError(
            "Body biller_code must match the biller_code path segment."
        )
    if (
        payload.service_code is not None
        and payload.service_code.strip().upper() != service_code.strip().upper()
    ):
        raise DomainValidationError(
            "Body service_code must match the service_code path segment."
        )

    breakdown = await service.inquire_bill(
        BillInquiryCommand(
            biller_code=biller_code,
            service_code=service_code,
            customer_account_number=payload.customer_account_number,
            extra_fields=payload.extra_fields,
        )
    )
    return BillInquiryApiResponse.from_breakdown(breakdown)
