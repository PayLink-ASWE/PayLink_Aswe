# Owner: P3 | support service (FR-20 Support payment search boundary)
"""Support application service exposing payment reference search via PaymentQueryPort."""

from __future__ import annotations

from app.core.errors import DomainValidationError
from app.modules.audit.contracts import AuditPort
from app.modules.payments.contracts import (
    PaymentDetail,
    PaymentNotFoundError,
    PaymentQueryPort,
)


class SupportService:
    """Application service for Support employee payment lookups (FR-20 / US-22)."""

    def __init__(
        self,
        payment_query_port: PaymentQueryPort,
        *,
        audit_port: AuditPort | None = None,
    ) -> None:
        self._payment_query = payment_query_port
        self._audit = audit_port

    async def get_payment_by_reference(
        self,
        payment_reference: str,
        *,
        actor_id: int | None,
        actor_role: str,
        ip_address: str | None = None,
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
        if self._audit is not None:
            await self._audit.record(
                actor_id=actor_id,
                actor_role=actor_role.strip().upper(),
                action="support.payment_viewed",
                entity_name="payment",
                entity_id=detail.payment_reference,
                change_details=f"Support payment search for {detail.payment_reference}",
                ip_address=ip_address,
            )
        return detail
