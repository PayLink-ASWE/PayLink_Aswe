# Owner: P1 | accounts contracts
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Protocol, runtime_checkable

from app.core.money import Money


class UserRole(StrEnum):
    """Authorization roles defined in ER-Diagram and Brief."""

    CUSTOMER = "CUSTOMER"
    AGENT = "AGENT"
    ADMIN = "ADMIN"
    SUPPORT = "SUPPORT"
    SYSTEM = "SYSTEM"


class UserStatus(StrEnum):
    """Account operational status."""

    ACTIVE = "ACTIVE"
    BLOCKED = "BLOCKED"
    PENDING = "PENDING"


class VerificationLevel(StrEnum):
    """Customer KYC tier governing daily payment limits."""

    BASIC = "BASIC"
    VERIFIED = "VERIFIED"


class AccountError(Exception):
    """Base domain exception for account operations."""


class AccountNotFoundError(AccountError):
    """Raised when a user, customer, or agent account does not exist."""


class DuplicateAccountError(AccountError):
    """Raised when phone number, email, national ID, or terminal ID already exists."""


class AccountBlockedError(AccountError):
    """Raised when an operation is rejected because the account is blocked."""


class VerificationError(AccountError):
    """Raised when KYC verification fails or is invalid for the current state."""


@dataclass(frozen=True, slots=True)
class AccountProfile:
    """Core user identity and blocking state."""

    user_id: int
    full_name: str
    phone_number: str
    email: str
    role: UserRole
    status: UserStatus
    blocked_until: datetime | None


@dataclass(frozen=True, slots=True)
class AuthCredentials:
    """Internal authentication record including password hash."""

    user_id: int
    full_name: str
    phone_number: str
    email: str
    role: UserRole
    status: UserStatus
    blocked_until: datetime | None
    password_hash: str


@dataclass(frozen=True, slots=True)
class CustomerProfile:
    """Customer KYC tier and daily payment limit profile."""

    user_id: int
    verification_level: VerificationLevel
    national_id: str | None
    daily_payment_limit: Money
    kyc_verified_at: datetime | None
    status: UserStatus
    blocked_until: datetime | None


@dataclass(frozen=True, slots=True)
class AgentProfile:
    """Retail agent terminal and commission rate profile."""

    user_id: int
    agency_name: str
    terminal_id: str
    commission_rate: Decimal
    location_address: str | None
    status: UserStatus


@dataclass(frozen=True, slots=True)
class RegisterCustomerInput:
    """Input payload required to register a new basic customer (FR-1)."""

    full_name: str
    phone_number: str
    email: str
    password: str


@dataclass(frozen=True, slots=True)
class RegisterAgentInput:
    """Input payload required to register a retail agent partner."""

    full_name: str
    phone_number: str
    email: str
    password: str
    agency_name: str
    terminal_id: str
    location_address: str | None = None


@runtime_checkable
class AccountsPort(Protocol):
    """Public interface exposed by the Accounts module."""

    async def get_account_by_id(self, user_id: int) -> AccountProfile: ...

    async def get_account_by_phone(self, phone_number: str) -> AccountProfile: ...

    async def get_account_by_email(self, email: str) -> AccountProfile: ...

    async def get_customer_profile(self, customer_id: int) -> CustomerProfile: ...

    async def get_agent_profile(self, agent_id: int) -> AgentProfile: ...

    async def register_customer(
        self,
        data: RegisterCustomerInput,
    ) -> CustomerProfile: ...

    async def register_agent(
        self,
        data: RegisterAgentInput,
    ) -> AgentProfile: ...

    async def upgrade_to_verified(
        self,
        customer_id: int,
        national_id: str,
    ) -> CustomerProfile: ...

    async def block_account(
        self,
        user_id: int,
        reason: str,
        *,
        blocked_until: datetime | None = None,
    ) -> AccountProfile: ...

    async def unblock_account(
        self,
        user_id: int,
        reason: str,
    ) -> AccountProfile: ...

    async def is_account_blocked(
        self,
        user_id: int,
        *,
        at: datetime | None = None,
    ) -> bool: ...
