# Owner: P3 | support service (FR-20 Payment search & FR-21 Account block/unblock)
"""Support application service for payment lookups and account status controls."""

from __future__ import annotations

import inspect
from datetime import datetime

from app.core.errors import DomainValidationError
from app.modules.accounts.contracts import AccountProfile, AccountsPort
from app.modules.audit.contracts import AuditPort
from app.modules.payments.contracts import (
    PaymentDetail,
    PaymentNotFoundError,
    PaymentQueryPort,
)


class SupportService:
    """Application service for Support employee operations (FR-20 / FR-21)."""

    def __init__(
        self,
        payment_query_port: PaymentQueryPort,
        *,
        accounts_port: AccountsPort | None = None,
        audit_port: AuditPort | None = None,
    ) -> None:
        self._payment_query = payment_query_port
        self._accounts = accounts_port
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

    def _require_accounts_port(self) -> AccountsPort:
        if self._accounts is None:
            raise RuntimeError("AccountsPort is not configured on SupportService.")
        return self._accounts

    async def block_account(
        self,
        account_id: int,
        reason: str,
        *,
        blocked_until: datetime | None = None,
        actor_id: int | None,
        actor_role: str,
        ip_address: str | None = None,
    ) -> AccountProfile:
        """Block a customer or agent account via AccountsPort with audit trail (FR-21)."""
        cleaned_reason = reason.strip()
        if not cleaned_reason:
            raise DomainValidationError("Block reason must not be empty or whitespace.")
        accounts = self._require_accounts_port()
        params = inspect.signature(accounts.block_account).parameters
        if "actor_id" in params and "actor_role" in params:
            return await accounts.block_account(  # type: ignore[call-arg]
                account_id,
                cleaned_reason,
                blocked_until=blocked_until,
                actor_id=actor_id,
                actor_role=actor_role.strip().upper(),
                ip_address=ip_address,
            )
        profile = await accounts.block_account(
            account_id,
            cleaned_reason,
            blocked_until=blocked_until,
        )
        if self._audit is not None:
            await self._audit.record(
                actor_id=actor_id,
                actor_role=actor_role.strip().upper(),
                action="ACCOUNT_BLOCKED",
                entity_name="user",
                entity_id=str(account_id),
                change_details=(
                    f"reason={cleaned_reason} blocked_until={blocked_until}"
                ),
                ip_address=ip_address,
            )
        return profile

    async def unblock_account(
        self,
        account_id: int,
        reason: str,
        *,
        actor_id: int | None,
        actor_role: str,
        ip_address: str | None = None,
    ) -> AccountProfile:
        """Restore a blocked account to ACTIVE via AccountsPort with audit trail (FR-21)."""
        cleaned_reason = reason.strip()
        if not cleaned_reason:
            raise DomainValidationError("Unblock reason must not be empty or whitespace.")
        accounts = self._require_accounts_port()
        params = inspect.signature(accounts.unblock_account).parameters
        if "actor_id" in params and "actor_role" in params:
            return await accounts.unblock_account(  # type: ignore[call-arg]
                account_id,
                cleaned_reason,
                actor_id=actor_id,
                actor_role=actor_role.strip().upper(),
                ip_address=ip_address,
            )
        profile = await accounts.unblock_account(account_id, cleaned_reason)
        if self._audit is not None:
            await self._audit.record(
                actor_id=actor_id,
                actor_role=actor_role.strip().upper(),
                action="ACCOUNT_UNBLOCKED",
                entity_name="user",
                entity_id=str(account_id),
                change_details=f"reason={cleaned_reason}",
                ip_address=ip_address,
            )
        return profile
