from __future__ import annotations

import asyncio
from decimal import Decimal
import uuid

import pytest
from sqlalchemy import text

import app.models  # noqa: F401
from app.core.config import get_settings
from app.core.database import create_engine_from_settings, create_session_factory
from app.core.money import Money
from app.modules.accounts.contracts import (
    DuplicateAccountError,
    RegisterCustomerInput,
    VerificationLevel,
)
from app.modules.accounts.repository import SqlAlchemyAccountsRepository
from app.modules.accounts.service import AccountsService
from app.modules.wallet.contracts import WalletStatus
from app.modules.wallet.repository import SqlAlchemyWalletRepository
from app.modules.wallet.service import WalletService


def test_accounts_pg_when_customer_registered_then_creates_user_customer_and_wallet_atomically() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        digits = str(uuid.uuid4().int)[:8]
        suffix = uuid.uuid4().hex[:8]
        phone = f"012{digits}"
        email = f"acc_pg_{suffix}@example.com"
        user_id: int | None = None

        try:
            async with session_factory() as session:
                async with session.begin():
                    wallet_svc = WalletService(SqlAlchemyWalletRepository(session))
                    acc_svc = AccountsService(
                        SqlAlchemyAccountsRepository(session),
                        wallet_port=wallet_svc,
                    )
                    cust = await acc_svc.register_customer(
                        RegisterCustomerInput(
                            full_name="PG Test Customer",
                            phone_number=phone,
                            email=email,
                            password="Password123!",
                        )
                    )
                    user_id = cust.user_id
                    assert cust.verification_level == VerificationLevel.BASIC
                    assert cust.daily_payment_limit == Money(Decimal("5000.00"))

                    wallet = await wallet_svc.get_wallet_by_user_id(user_id)
                    assert wallet.currency == "EGP"
                    assert wallet.status == WalletStatus.ACTIVE

            # Duplicate phone must fail cleanly
            with pytest.raises(DuplicateAccountError):
                async with session_factory() as session:
                    async with session.begin():
                        wallet_svc = WalletService(SqlAlchemyWalletRepository(session))
                        acc_svc = AccountsService(
                            SqlAlchemyAccountsRepository(session),
                            wallet_port=wallet_svc,
                        )
                        await acc_svc.register_customer(
                            RegisterCustomerInput(
                                full_name="Dup Customer",
                                phone_number=phone,
                                email=f"other_{suffix}@example.com",
                                password="Password123!",
                            )
                        )
        finally:
            if user_id is not None:
                async with session_factory() as session:
                    async with session.begin():
                        await session.execute(
                            text("DELETE FROM wallets WHERE user_id = :uid"),
                            {"uid": user_id},
                        )
                        await session.execute(
                            text("DELETE FROM users WHERE id = :uid"),
                            {"uid": user_id},
                        )
            await engine.dispose()

    asyncio.run(_run())


def test_accounts_pg_when_wallet_creation_fails_then_rolls_back_user_and_customer() -> None:
    class FailingWalletPort:
        async def create_wallet(self, user_id: int, currency: str = "EGP"):
            raise RuntimeError("Simulated wallet failure")

    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        digits = str(uuid.uuid4().int)[:8]
        suffix = uuid.uuid4().hex[:8]
        phone = f"015{digits}"
        email = f"acc_rb_{suffix}@example.com"

        try:
            with pytest.raises(RuntimeError, match="Simulated wallet failure"):
                async with session_factory() as session:
                    async with session.begin():
                        acc_svc = AccountsService(
                            SqlAlchemyAccountsRepository(session),
                            wallet_port=FailingWalletPort(),  # type: ignore[arg-type]
                        )
                        await acc_svc.register_customer(
                            RegisterCustomerInput(
                                full_name="Rollback User",
                                phone_number=phone,
                                email=email,
                                password="Password123!",
                            )
                        )

            # Verify no orphan user was committed
            async with session_factory() as session:
                row = (
                    await session.execute(
                        text("SELECT id FROM users WHERE email = :email"),
                        {"email": email},
                    )
                ).first()
                assert row is None
        finally:
            await engine.dispose()

    asyncio.run(_run())
