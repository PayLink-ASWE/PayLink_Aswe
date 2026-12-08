from __future__ import annotations

import asyncio
from decimal import Decimal
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

import app.models  # noqa: F401 - register all 14 tables in Base.metadata
from app.core.config import get_settings
from app.core.database import create_engine_from_settings, create_session_factory
from app.core.money import Money
from app.modules.accounts.models import UserModel
from app.modules.wallet.contracts import (
    DuplicateLedgerOperationError,
    InsufficientFundsError,
    TopUpSource,
)
from app.modules.wallet.repository import SqlAlchemyWalletRepository
from app.modules.wallet.service import WalletService


async def _create_test_user_and_wallet(session_factory, suffix: str) -> tuple[int, int]:
    async with session_factory() as session:
        async with session.begin():
            user = UserModel(
                phone_number=f"010{suffix[:8]}",
                email=f"wallet_test_{suffix}@example.com",
                password_hash="hashed",
                full_name="Wallet PG Test",
                role="CUSTOMER",
                status="ACTIVE",
            )
            session.add(user)
            await session.flush()
            service = WalletService(SqlAlchemyWalletRepository(session))
            wallet = await service.create_wallet(user.id)
            return user.id, wallet.wallet_id


async def _cleanup_user_and_wallet(session_factory, user_id: int, wallet_id: int) -> None:
    async with session_factory() as session:
        async with session.begin():
            await session.execute(
                text("DELETE FROM ledger_entries WHERE wallet_id = :wid"),
                {"wid": wallet_id},
            )
            await session.execute(
                text("DELETE FROM wallets WHERE id = :wid"),
                {"wid": wallet_id},
            )
            await session.execute(
                text("DELETE FROM users WHERE id = :uid"),
                {"uid": user_id},
            )


def test_wallet_pg_when_topup_hold_settle_release_then_persists_and_enforces_constraints() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        suffix = uuid.uuid4().hex[:8]
        user_id, wallet_id = await _create_test_user_and_wallet(session_factory, suffix)

        try:
            async with session_factory() as session:
                async with session.begin():
                    svc = WalletService(SqlAlchemyWalletRepository(session))
                    await svc.top_up(
                        wallet_id,
                        Money(Decimal("200.00")),
                        f"TOP-{suffix}",
                        TopUpSource.SIMULATED_CARD,
                    )
                    await svc.hold(f"PAY-{suffix}", wallet_id, Money(Decimal("102.50")))
                    await svc.settle(
                        f"PAY-{suffix}",
                        wallet_id,
                        Money(Decimal("100.00")),
                        Money(Decimal("2.50")),
                    )

            async with session_factory() as session:
                svc = WalletService(SqlAlchemyWalletRepository(session))
                balances = await svc.get_balances(wallet_id)
                assert balances.available == Money(Decimal("97.50"))
                assert balances.held == Money.zero()

            # Duplicate top-up reference must raise DuplicateLedgerOperationError
            with pytest.raises(DuplicateLedgerOperationError):
                async with session_factory() as session:
                    async with session.begin():
                        svc = WalletService(SqlAlchemyWalletRepository(session))
                        await svc.top_up(
                            wallet_id,
                            Money(Decimal("10.00")),
                            f"TOP-{suffix}",
                            TopUpSource.SIMULATED_CARD,
                        )

            # DB CHECK constraint rejects non-positive ledger amount
            with pytest.raises(IntegrityError):
                async with session_factory() as session:
                    async with session.begin():
                        await session.execute(
                            text(
                                "INSERT INTO ledger_entries "
                                "(wallet_id, entry_type, balance_type, operation_type, amount, currency, reference_id) "
                                "VALUES (:wid, 'CREDIT', 'AVAILABLE', 'TOPUP', 0.00, 'EGP', :ref)"
                            ),
                            {"wid": wallet_id, "ref": f"ZERO-{suffix}"},
                        )
        finally:
            await _cleanup_user_and_wallet(session_factory, user_id, wallet_id)
            await engine.dispose()

    asyncio.run(_run())


def test_wallet_pg_when_rollback_after_error_then_no_partial_ledger_entries() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        suffix = uuid.uuid4().hex[:8]
        user_id, wallet_id = await _create_test_user_and_wallet(session_factory, suffix)

        try:
            with pytest.raises(RuntimeError, match="forced failure"):
                async with session_factory() as session:
                    async with session.begin():
                        svc = WalletService(SqlAlchemyWalletRepository(session))
                        await svc.top_up(
                            wallet_id,
                            Money(Decimal("100.00")),
                            f"RB-{suffix}",
                            TopUpSource.SIMULATED_CARD,
                        )
                        raise RuntimeError("forced failure")

            async with session_factory() as session:
                svc = WalletService(SqlAlchemyWalletRepository(session))
                balances = await svc.get_balances(wallet_id)
                assert balances.available == Money.zero()
                assert balances.held == Money.zero()
                assert await svc.get_ledger_entries(wallet_id) == []
        finally:
            await _cleanup_user_and_wallet(session_factory, user_id, wallet_id)
            await engine.dispose()

    asyncio.run(_run())
