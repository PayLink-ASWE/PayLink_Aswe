# Owner: P1 | accounts service
from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Protocol

from app.core.errors import AuthenticationError
from app.core.security import create_access_token, verify_password
from app.modules.accounts.contracts import (
    AccountError,
    AccountProfile,
    AgentProfile,
    AuthCredentials,
    CustomerProfile,
    RegisterAgentInput,
    RegisterCustomerInput,
    UserStatus,
    VerificationError,
    VerificationLevel,
)
from app.modules.accounts.domain import (
    BASIC_DAILY_LIMIT_EGP,
    DEFAULT_AGENT_COMMISSION_RATE,
    VERIFIED_DAILY_LIMIT_EGP,
    evaluate_is_blocked,
    hash_password,
    validate_email,
    validate_national_id,
    validate_phone_number,
)
from app.modules.accounts.repository import AccountsRepositoryProtocol
from app.modules.wallet.contracts import WalletSummary

AuditRecorder = Callable[..., Awaitable[Any]]


class WalletProvisionerPort(Protocol):
    """Minimal subset of WalletPort needed to provision wallets during registration."""

    async def create_wallet(
        self,
        user_id: int,
        currency: str = "EGP",
    ) -> WalletSummary: ...


class AccountsService:
    """Application service implementing AccountsPort."""

    def __init__(
        self,
        repository: AccountsRepositoryProtocol,
        *,
        wallet_port: WalletProvisionerPort,
        audit_recorder: AuditRecorder | None = None,
        basic_daily_limit: Decimal = BASIC_DAILY_LIMIT_EGP,
        verified_daily_limit: Decimal = VERIFIED_DAILY_LIMIT_EGP,
        agent_commission_rate: Decimal = DEFAULT_AGENT_COMMISSION_RATE,
    ) -> None:
        self._repo = repository
        self._wallet_port = wallet_port
        self._audit = audit_recorder
        self._basic_daily_limit = basic_daily_limit
        self._verified_daily_limit = verified_daily_limit
        self._agent_commission_rate = agent_commission_rate

    async def _record_audit(
        self,
        *,
        action: str,
        entity_id: str,
        details: str,
        actor_id: int | None = None,
        actor_role: str = "SYSTEM",
        ip_address: str | None = None,
    ) -> None:
        if self._audit is not None:
            kwargs: dict[str, Any] = {
                "actor_id": actor_id,
                "actor_role": actor_role,
                "action": action,
                "entity_name": "user",
                "entity_id": entity_id,
                "change_details": details,
            }
            if ip_address is not None:
                kwargs["ip_address"] = ip_address
            await self._audit(**kwargs)

    async def get_account_by_id(self, user_id: int) -> AccountProfile:
        return await self._repo.get_user_by_id(user_id)

    async def get_account_by_phone(self, phone_number: str) -> AccountProfile:
        normalized = validate_phone_number(phone_number)
        return await self._repo.get_user_by_phone(normalized)

    async def get_account_by_email(self, email: str) -> AccountProfile:
        normalized = validate_email(email)
        return await self._repo.get_user_by_email(normalized)

    async def authenticate(
        self,
        identifier: str,
        password: str,
    ) -> tuple[str, AuthCredentials]:
        """Authenticate by email or phone and return (token, credentials).

        Raises AuthenticationError with a generic message on any credential or
        account-status failure to avoid account enumeration.
        """
        normalized = identifier.strip()
        credentials: AuthCredentials | None = None
        if "@" in normalized:
            try:
                normalized = validate_email(normalized)
            except AccountError:
                raise AuthenticationError("Invalid credentials.") from None
            credentials = await self._repo.get_credentials_by_email(normalized)
        else:
            try:
                normalized = validate_phone_number(normalized)
            except AccountError:
                raise AuthenticationError("Invalid credentials.") from None
            credentials = await self._repo.get_credentials_by_phone(normalized)

        if credentials is None or not verify_password(password, credentials.password_hash):
            raise AuthenticationError("Invalid credentials.")

        if credentials.status != UserStatus.ACTIVE or evaluate_is_blocked(
            credentials.status, credentials.blocked_until
        ):
            # Generic message avoids leaking account state.
            raise AuthenticationError("Invalid credentials.")

        token = create_access_token(
            user_id=credentials.user_id,
            role=credentials.role.value,
        )
        return token, credentials

    async def get_customer_profile(self, customer_id: int) -> CustomerProfile:
        return await self._repo.get_customer(customer_id)

    async def get_agent_profile(self, agent_id: int) -> AgentProfile:
        return await self._repo.get_agent(agent_id)

    async def register_customer(
        self,
        data: RegisterCustomerInput,
    ) -> CustomerProfile:
        full_name = data.full_name.strip()
        if not full_name:
            raise AccountError("Full name cannot be empty.")
        phone = validate_phone_number(data.phone_number)
        email = validate_email(data.email)
        pwd_hash = hash_password(data.password)

        customer = await self._repo.create_customer_user(
            full_name=full_name,
            phone_number=phone,
            email=email,
            password_hash=pwd_hash,
            daily_limit=self._basic_daily_limit,
        )
        # Provision EGP wallet within the same DB transaction (FR-1)
        await self._wallet_port.create_wallet(customer.user_id, currency="EGP")

        await self._record_audit(
            action="CUSTOMER_REGISTERED",
            entity_id=str(customer.user_id),
            details=f"Registered BASIC customer phone={phone}",
            actor_id=customer.user_id,
            actor_role="CUSTOMER",
        )
        return customer

    async def register_agent(
        self,
        data: RegisterAgentInput,
    ) -> AgentProfile:
        full_name = data.full_name.strip()
        agency_name = data.agency_name.strip()
        terminal_id = data.terminal_id.strip()
        if not full_name or not agency_name or not terminal_id:
            raise AccountError("Agent full_name, agency_name, and terminal_id are required.")

        phone = validate_phone_number(data.phone_number)
        email = validate_email(data.email)
        pwd_hash = hash_password(data.password)

        agent = await self._repo.create_agent_user(
            full_name=full_name,
            phone_number=phone,
            email=email,
            password_hash=pwd_hash,
            agency_name=agency_name,
            terminal_id=terminal_id,
            commission_rate=self._agent_commission_rate,
            location_address=data.location_address,
        )
        await self._wallet_port.create_wallet(agent.user_id, currency="EGP")

        await self._record_audit(
            action="AGENT_REGISTERED",
            entity_id=str(agent.user_id),
            details=f"Registered agent terminal_id={terminal_id}",
            actor_id=agent.user_id,
            actor_role="AGENT",
        )
        return agent

    async def upgrade_to_verified(
        self,
        customer_id: int,
        national_id: str,
        *,
        actor_id: int | None = None,
        actor_role: str | None = None,
    ) -> CustomerProfile:
        cleaned_nid = validate_national_id(national_id)
        current = await self._repo.get_customer(customer_id)
        if current.verification_level == VerificationLevel.VERIFIED:
            raise VerificationError(
                f"Customer {customer_id} is already VERIFIED."
            )

        verified = await self._repo.upgrade_customer(
            customer_id=customer_id,
            national_id=cleaned_nid,
            daily_limit=self._verified_daily_limit,
            verified_at=datetime.now(UTC),
        )
        await self._record_audit(
            action="CUSTOMER_VERIFIED",
            entity_id=str(customer_id),
            details=f"Upgraded to VERIFIED limit={self._verified_daily_limit}",
            actor_id=actor_id if actor_id is not None else customer_id,
            actor_role=actor_role or "CUSTOMER",
        )
        return verified

    async def block_account(
        self,
        user_id: int,
        reason: str,
        *,
        blocked_until: datetime | None = None,
        actor_id: int | None = None,
        actor_role: str | None = None,
        ip_address: str | None = None,
    ) -> AccountProfile:
        if not reason.strip():
            raise AccountError("Block reason is required.")
        current = await self._repo.get_user_by_id(user_id)
        next_status = current.status if blocked_until is not None else UserStatus.BLOCKED
        updated = await self._repo.update_block_status(
            user_id=user_id,
            status=next_status,
            blocked_until=blocked_until,
        )
        await self._record_audit(
            action="ACCOUNT_BLOCKED",
            entity_id=str(user_id),
            details=f"reason={reason.strip()} blocked_until={blocked_until}",
            actor_id=actor_id,
            actor_role=actor_role.strip().upper() if actor_role else "SYSTEM",
            ip_address=ip_address,
        )
        return updated

    async def unblock_account(
        self,
        user_id: int,
        reason: str,
        *,
        actor_id: int | None = None,
        actor_role: str | None = None,
        ip_address: str | None = None,
    ) -> AccountProfile:
        if not reason.strip():
            raise AccountError("Unblock reason is required.")
        await self._repo.get_user_by_id(user_id)
        updated = await self._repo.update_block_status(
            user_id=user_id,
            status=UserStatus.ACTIVE,
            blocked_until=None,
        )
        await self._record_audit(
            action="ACCOUNT_UNBLOCKED",
            entity_id=str(user_id),
            details=f"reason={reason.strip()}",
            actor_id=actor_id,
            actor_role=actor_role.strip().upper() if actor_role else "SYSTEM",
            ip_address=ip_address,
        )
        return updated

    async def is_account_blocked(
        self,
        user_id: int,
        *,
        at: datetime | None = None,
    ) -> bool:
        profile = await self._repo.get_user_by_id(user_id)
        return evaluate_is_blocked(profile.status, profile.blocked_until, at=at)
