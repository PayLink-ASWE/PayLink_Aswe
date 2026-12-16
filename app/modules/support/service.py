# Owner: P2/P4 | support service (FR-20 Support payment search boundary by P3)
"""Support application service exposing payment reference search via PaymentQueryPort."""

from __future__ import annotations

from app.core.errors import DomainValidationError
from app.modules.payments.contracts import (
    PaymentDetail,
    PaymentNotFoundError,
    PaymentQueryPort,
)


class SupportService:
    """Application service for Support employee payment lookups (FR-20 / US-22)."""

    def __init__(self, payment_query_port: PaymentQueryPort) -> None:
        self._payment_query = payment_query_port

    async def get_payment_by_reference(
        self,
        payment_reference: str,
    ) -> PaymentDetail:
        """Return full payment details and state history or raise PaymentNotFoundError."""
        cleaned = payment_reference.strip()
        if not cleaned:
            raise DomainValidationError(
                "payment_reference must not be empty or whitespace."
            )
        detail = await self._payment_query.get_payment_by_reference(cleaned)
        if detail is None:
            raise PaymentNotFoundError(f"Payment '{cleaned}' was not found.")
        return detail
