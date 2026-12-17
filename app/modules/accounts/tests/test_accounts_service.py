from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.core.money import Money
from app.modules.accounts.contracts import (
    AccountNotFoundError,
    AccountProfile,
    AccountsPort,
    AgentProfile,
    AuthCredentials,
    CustomerProfile,
    DuplicateAccountError,
    RegisterAgentInput,
    RegisterCustomerInput,
    UserRole,
    UserStatus,
    VerificationError,
    VerificationLevel,
)
from app.modules.accounts.service import AccountsService
from app.modules.wallet.contracts import WalletStatus, WalletSummary


class FakeAccountsRepository:
    def __init__(self) -> None:
        self._users: dict[int, AccountProfile] = {}
        self._customers: dict[int, CustomerProfile] = {}
        self._agents: dict[int, AgentProfile] = {}
        self._password_hashes: dict[int, str] = {}
        self._next_id = 1

    async def create_customer_user(
        self,
        *,
        full_name: str,
        phone_number: str,
        email: str,
        password_hash: str,
        daily_limit: Decimal,
    ) -> CustomerProfile:
        for u in self._users.values():
            if u.phone_number == phone_number or u.email == email:
                raise DuplicateAccountError("Phone number or email already registered.")
        uid = self._next_id
        self._next_id += 1
        self._users[uid] = AccountProfile(
            user_id=uid,
            full_name=full_name,
            phone_number=phone_number,
            email=email,
            role=UserRole.CUSTOMER,
            status=UserStatus.ACTIVE,
            blocked_until=None,
        )
        self._password_hashes[uid] = password_hash
        cust = CustomerProfile(
            user_id=uid,
            verification_level=VerificationLevel.BASIC,
            national_id=None,
            daily_payment_limit=Money(daily_limit),
            kyc_verified_at=None,
            status=UserStatus.ACTIVE,
            blocked_until=None,
        )
        self._customers[uid] = cust
        return cust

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
        for u in self._users.values():
            if u.phone_number == phone_number or u.email == email:
                raise DuplicateAccountError("Phone number or email already registered.")
        for a in self._agents.values():
            if a.terminal_id == terminal_id:
                raise DuplicateAccountError("Terminal ID already registered.")
        uid = self._next_id
        self._next_id += 1
        self._users[uid] = AccountProfile(
            user_id=uid,
            full_name=full_name,
            phone_number=phone_number,
            email=email,
            role=UserRole.AGENT,
            status=UserStatus.ACTIVE,
            blocked_until=None,
        )
        self._password_hashes[uid] = password_hash
        agent = AgentProfile(
            user_id=uid,
            agency_name=agency_name,
            terminal_id=terminal_id,
            commission_rate=commission_rate,
            location_address=location_address,
            status=UserStatus.ACTIVE,
        )
        self._agents[uid] = agent
        return agent

    async def get_user_by_id(self, user_id: int) -> AccountProfile:
        if user_id not in self._users:
            raise AccountNotFoundError(f"User {user_id} not found.")
        return self._users[user_id]

    async def get_user_by_phone(self, phone_number: str) -> AccountProfile:
        for u in self._users.values():
            if u.phone_number == phone_number:
                return u
        raise AccountNotFoundError(f"User with phone {phone_number} not found.")

    async def get_user_by_email(self, email: str) -> AccountProfile:
        for u in self._users.values():
            if u.email == email:
                return u
        raise AccountNotFoundError(f"User with email {email} not found.")

    async def get_credentials_by_phone(self, phone_number: str):
        for u in self._users.values():
            if u.phone_number == phone_number:
                return AuthCredentials(
                    user_id=u.user_id,
                    full_name=u.full_name,
                    phone_number=u.phone_number,
                    email=u.email,
                    role=u.role,
                    status=u.status,
                    blocked_until=u.blocked_until,
                    password_hash=self._password_hashes[u.user_id],
                )
        return None

    async def get_credentials_by_email(self, email: str):
        for u in self._users.values():
            if u.email == email:
                return AuthCredentials(
                    user_id=u.user_id,
                    full_name=u.full_name,
                    phone_number=u.phone_number,
                    email=u.email,
                    role=u.role,
                    status=u.status,
                    blocked_until=u.blocked_until,
                    password_hash=self._password_hashes[u.user_id],
                )
        return None

    async def get_customer(self, customer_id: int) -> CustomerProfile:
        if customer_id not in self._customers:
            raise AccountNotFoundError(f"Customer {customer_id} not found.")
        return self._customers[customer_id]

    async def get_agent(self, agent_id: int) -> AgentProfile:
        if agent_id not in self._agents:
            raise AccountNotFoundError(f"Agent {agent_id} not found.")
        return self._agents[agent_id]

    async def upgrade_customer(
        self,
        *,
        customer_id: int,
        national_id: str,
        daily_limit: Decimal,
        verified_at: datetime,
    ) -> CustomerProfile:
        cust = await self.get_customer(customer_id)
        for cid, c in self._customers.items():
            if cid != customer_id and c.national_id == national_id:
                raise DuplicateAccountError("National ID already registered.")
        updated = CustomerProfile(
            user_id=cust.user_id,
            verification_level=VerificationLevel.VERIFIED,
            national_id=national_id,
            daily_payment_limit=Money(daily_limit),
            kyc_verified_at=verified_at,
            status=cust.status,
            blocked_until=cust.blocked_until,
        )
        self._customers[customer_id] = updated
        return updated

    async def update_block_status(
        self,
        *,
        user_id: int,
        status: UserStatus,
        blocked_until: datetime | None,
    ) -> AccountProfile:
        u = await self.get_user_by_id(user_id)
        updated = AccountProfile(
            user_id=u.user_id,
            full_name=u.full_name,
            phone_number=u.phone_number,
            email=u.email,
            role=u.role,
            status=status,
            blocked_until=blocked_until,
        )
        self._users[user_id] = updated
        if user_id in self._customers:
            c = self._customers[user_id]
            self._customers[user_id] = CustomerProfile(
                c.user_id,
                c.verification_level,
                c.national_id,
                c.daily_payment_limit,
                c.kyc_verified_at,
                status,
                blocked_until,
            )
        return updated


class StubWalletCreator:
    def __init__(self, *, should_fail: bool = False) -> None:
        self.created_for: list[int] = []
        self._should_fail = should_fail

    async def create_wallet(self, user_id: int, currency: str = "EGP") -> WalletSummary:
        if self._should_fail:
            raise RuntimeError("Wallet creation failed")
        self.created_for.append(user_id)
        return WalletSummary(
            wallet_id=len(self.created_for),
            user_id=user_id,
            currency=currency,
            status=WalletStatus.ACTIVE,
        )


def test_accounts_service_when_instantiated_then_conforms_to_accounts_port() -> None:
    svc = AccountsService(FakeAccountsRepository(), wallet_port=StubWalletCreator())
    assert isinstance(svc, AccountsPort)


def test_accounts_service_when_register_and_verify_then_creates_wallet_and_raises_limit() -> None:
    async def _run() -> None:
        wallet_creator = StubWalletCreator()
        svc = AccountsService(FakeAccountsRepository(), wallet_port=wallet_creator)

        cust = await svc.register_customer(
            RegisterCustomerInput(
                full_name="Sara Ahmed",
                phone_number="01012345678",
                email="sara@example.com",
                password="Password123!",
            )
        )
        assert cust.verification_level == VerificationLevel.BASIC
        assert cust.daily_payment_limit == Money(Decimal("5000.00"))
        assert wallet_creator.created_for == [cust.user_id]

        with pytest.raises(DuplicateAccountError):
            await svc.register_customer(
                RegisterCustomerInput(
                    full_name="Other",
                    phone_number="01012345678",
                    email="other@example.com",
                    password="Password123!",
                )
            )

        verified = await svc.upgrade_to_verified(cust.user_id, "29901011234567")
        assert verified.verification_level == VerificationLevel.VERIFIED
        assert verified.daily_payment_limit == Money(Decimal("30000.00"))

        with pytest.raises(VerificationError):
            await svc.upgrade_to_verified(cust.user_id, "29901011234567")

    asyncio.run(_run())


def test_accounts_service_when_block_and_unblock_then_updates_blocking_state() -> None:
    async def _run() -> None:
        svc = AccountsService(FakeAccountsRepository(), wallet_port=StubWalletCreator())
        cust = await svc.register_customer(
            RegisterCustomerInput("Sara", "01012345678", "sara@example.com", "Pass123!")
        )
        now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)

        assert await svc.is_account_blocked(cust.user_id, at=now) is False

        await svc.block_account(
            cust.user_id,
            "Velocity rule",
            blocked_until=now + timedelta(minutes=10),
        )
        assert await svc.is_account_blocked(cust.user_id, at=now) is True
        assert await svc.is_account_blocked(
            cust.user_id, at=now + timedelta(minutes=11)
        ) is False

        await svc.unblock_account(cust.user_id, "Support review")
        assert await svc.is_account_blocked(cust.user_id, at=now) is False

    asyncio.run(_run())


def test_accounts_service_when_register_agent_then_creates_wallet_and_sets_commission() -> None:
    async def _run() -> None:
        wallet_creator = StubWalletCreator()
        svc = AccountsService(FakeAccountsRepository(), wallet_port=wallet_creator)

        agent = await svc.register_agent(
            RegisterAgentInput(
                full_name="Ali Hassan",
                phone_number="01122334455",
                email="ali@example.com",
                password="Password123!",
                agency_name="Al-Nour Shop",
                terminal_id="TERM-100",
                location_address="Giza",
            )
        )
        assert agent.commission_rate == Decimal("0.4000")
        assert wallet_creator.created_for == [agent.user_id]
        found = await svc.get_account_by_phone("01122334455")
        assert found.role == UserRole.AGENT

    asyncio.run(_run())
