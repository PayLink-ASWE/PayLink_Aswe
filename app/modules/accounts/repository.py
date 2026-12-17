# Owner: P1 | accounts repository
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import Money
from app.modules.accounts.contracts import (
    AccountNotFoundError,
    AccountProfile,
    AgentProfile,
    AuthCredentials,
    CustomerProfile,
    DuplicateAccountError,
    UserRole,
    UserStatus,
    VerificationLevel,
)
from app.modules.accounts.models import AgentModel, CustomerModel, UserModel


class AccountsRepositoryProtocol(Protocol):
    """Repository abstraction decoupling AccountsService from SQLAlchemy."""

    async def create_customer_user(
        self,
        *,
        full_name: str,
        phone_number: str,
        email: str,
        password_hash: str,
        daily_limit: Decimal,
    ) -> CustomerProfile: ...

    async def create_agent_user(
        self,
        *,
        full_name: str,
        phone_number: str,
        email: str,
        password_hash: str,
        agency_name: str,
        terminal_id: str,
        commission_rate: Decimal,
        location_address: str | None,
    ) -> AgentProfile: ...

    async def get_user_by_id(self, user_id: int) -> AccountProfile: ...

    async def get_user_by_phone(self, phone_number: str) -> AccountProfile: ...

    async def get_user_by_email(self, email: str) -> AccountProfile: ...

    async def get_credentials_by_phone(self, phone_number: str) -> AuthCredentials | None: ...

    async def get_credentials_by_email(self, email: str) -> AuthCredentials | None: ...

    async def get_customer(self, customer_id: int) -> CustomerProfile: ...

    async def get_agent(self, agent_id: int) -> AgentProfile: ...

    async def upgrade_customer(
        self,
        *,
        customer_id: int,
        national_id: str,
        daily_limit: Decimal,
        verified_at: datetime,
    ) -> CustomerProfile: ...

    async def update_block_status(
        self,
        *,
        user_id: int,
        status: UserStatus,
        blocked_until: datetime | None,
    ) -> AccountProfile: ...


class SqlAlchemyAccountsRepository:
    """Async SQLAlchemy repository for users, customers, and agents."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_account_profile(user: UserModel) -> AccountProfile:
        return AccountProfile(
            user_id=user.id,
            full_name=user.full_name,
            phone_number=user.phone_number,
            email=user.email,
            role=UserRole(user.role),
            status=UserStatus(user.status),
            blocked_until=user.blocked_until,
        )

    @staticmethod
    def _to_customer_profile(
        user: UserModel, customer: CustomerModel
    ) -> CustomerProfile:
        return CustomerProfile(
            user_id=user.id,
            verification_level=VerificationLevel(customer.verification_level),
            national_id=customer.national_id,
            daily_payment_limit=Money(Decimal(customer.daily_payment_limit)),
            kyc_verified_at=customer.kyc_verified_at,
            status=UserStatus(user.status),
            blocked_until=user.blocked_until,
        )

    @staticmethod
    def _to_agent_profile(user: UserModel, agent: AgentModel) -> AgentProfile:
        return AgentProfile(
            user_id=user.id,
            agency_name=agent.agency_name,
            terminal_id=agent.terminal_id,
            commission_rate=Decimal(agent.commission_rate),
            location_address=agent.location_address,
            status=UserStatus(user.status),
        )

    @staticmethod
    def _to_auth_credentials(user: UserModel) -> AuthCredentials:
        return AuthCredentials(
            user_id=user.id,
            full_name=user.full_name,
            phone_number=user.phone_number,
            email=user.email,
            role=UserRole(user.role),
            status=UserStatus(user.status),
            blocked_until=user.blocked_until,
            password_hash=user.password_hash,
        )

    async def create_customer_user(
        self,
        *,
        full_name: str,
        phone_number: str,
        email: str,
        password_hash: str,
        daily_limit: Decimal,
    ) -> CustomerProfile:
        user = UserModel(
            full_name=full_name,
            phone_number=phone_number,
            email=email,
            password_hash=password_hash,
            role=UserRole.CUSTOMER.value,
            status=UserStatus.ACTIVE.value,
        )
        self._session.add(user)
        try:
            await self._session.flush()
            customer = CustomerModel(
                id=user.id,
                verification_level=VerificationLevel.BASIC.value,
                daily_payment_limit=daily_limit,
            )
            self._session.add(customer)
            await self._session.flush()
        except IntegrityError as exc:
            raise DuplicateAccountError(
                "Phone number or email is already registered."
            ) from exc
        return self._to_customer_profile(user, customer)

    async def create_agent_user(
        self,
        *,
        full_name: str,
        phone_number: str,
        email: str,
        password_hash: str,
        agency_name: str,
        terminal_id: str,
        commission_rate: Decimal,
        location_address: str | None,
    ) -> AgentProfile:
        user = UserModel(
            full_name=full_name,
            phone_number=phone_number,
            email=email,
            password_hash=password_hash,
            role=UserRole.AGENT.value,
            status=UserStatus.ACTIVE.value,
        )
        self._session.add(user)
        try:
            await self._session.flush()
            agent = AgentModel(
                id=user.id,
                agency_name=agency_name,
                terminal_id=terminal_id,
                commission_rate=commission_rate,
                location_address=location_address,
            )
            self._session.add(agent)
            await self._session.flush()
        except IntegrityError as exc:
            raise DuplicateAccountError(
                "Phone number, email, or terminal ID is already registered."
            ) from exc
        return self._to_agent_profile(user, agent)

    async def get_user_by_id(self, user_id: int) -> AccountProfile:
        stmt = select(UserModel).where(UserModel.id == user_id)
        user = (await self._session.execute(stmt)).scalar_one_or_none()
        if user is None:
            raise AccountNotFoundError(f"User {user_id} not found.")
        return self._to_account_profile(user)

    async def get_user_by_phone(self, phone_number: str) -> AccountProfile:
        stmt = select(UserModel).where(UserModel.phone_number == phone_number)
        user = (await self._session.execute(stmt)).scalar_one_or_none()
        if user is None:
            raise AccountNotFoundError(f"User with phone {phone_number!r} not found.")
        return self._to_account_profile(user)

    async def get_user_by_email(self, email: str) -> AccountProfile:
        stmt = select(UserModel).where(UserModel.email == email)
        user = (await self._session.execute(stmt)).scalar_one_or_none()
        if user is None:
            raise AccountNotFoundError(f"User with email {email!r} not found.")
        return self._to_account_profile(user)

    async def get_credentials_by_phone(self, phone_number: str) -> AuthCredentials | None:
        stmt = select(UserModel).where(UserModel.phone_number == phone_number)
        user = (await self._session.execute(stmt)).scalar_one_or_none()
        if user is None:
            return None
        return self._to_auth_credentials(user)

    async def get_credentials_by_email(self, email: str) -> AuthCredentials | None:
        stmt = select(UserModel).where(UserModel.email == email)
        user = (await self._session.execute(stmt)).scalar_one_or_none()
        if user is None:
            return None
        return self._to_auth_credentials(user)

    async def get_customer(self, customer_id: int) -> CustomerProfile:
        stmt = (
            select(UserModel, CustomerModel)
            .join(CustomerModel, CustomerModel.id == UserModel.id)
            .where(CustomerModel.id == customer_id)
        )
        row = (await self._session.execute(stmt)).first()
        if row is None:
            raise AccountNotFoundError(f"Customer {customer_id} not found.")
        return self._to_customer_profile(row[0], row[1])

    async def get_agent(self, agent_id: int) -> AgentProfile:
        stmt = (
            select(UserModel, AgentModel)
            .join(AgentModel, AgentModel.id == UserModel.id)
            .where(AgentModel.id == agent_id)
        )
        row = (await self._session.execute(stmt)).first()
        if row is None:
            raise AccountNotFoundError(f"Agent {agent_id} not found.")
        return self._to_agent_profile(row[0], row[1])

    async def upgrade_customer(
        self,
        *,
        customer_id: int,
        national_id: str,
        daily_limit: Decimal,
        verified_at: datetime,
    ) -> CustomerProfile:
        stmt = (
            select(UserModel, CustomerModel)
            .join(CustomerModel, CustomerModel.id == UserModel.id)
            .where(CustomerModel.id == customer_id)
        )
        row = (await self._session.execute(stmt)).first()
        if row is None:
            raise AccountNotFoundError(f"Customer {customer_id} not found.")
        user, customer = row[0], row[1]
        customer.verification_level = VerificationLevel.VERIFIED.value
        customer.national_id = national_id
        customer.daily_payment_limit = daily_limit
        customer.kyc_verified_at = verified_at
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise DuplicateAccountError(
                "National ID is already registered to another customer."
            ) from exc
        return self._to_customer_profile(user, customer)

    async def update_block_status(
        self,
        *,
        user_id: int,
        status: UserStatus,
        blocked_until: datetime | None,
    ) -> AccountProfile:
        stmt = select(UserModel).where(UserModel.id == user_id)
        user = (await self._session.execute(stmt)).scalar_one_or_none()
        if user is None:
            raise AccountNotFoundError(f"User {user_id} not found.")
        user.status = status.value
        user.blocked_until = blocked_until
        await self._session.flush()
        return self._to_account_profile(user)
