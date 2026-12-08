# Owner: P1 (per Executive Appendix E & Section K; original stub header was P4) | hard-case test 4
from __future__ import annotations

import asyncio
from decimal import Decimal
import uuid

from sqlalchemy import text

import app.models  # noqa: F401 - register all 14 tables in Base.metadata
from app.core.config import get_settings
from app.core.database import create_engine_from_settings, create_session_factory
from app.core.money import Money
from app.modules.accounts.models import UserModel
from app.modules.wallet.contracts import InsufficientFundsError, TopUpSource
from app.modules.wallet.repository import SqlAlchemyWalletRepository
from app.modules.wallet.service import WalletService


def test_hc4_concurrent_wallet_holds_when_balance_covers_only_one_then_one_succeeds_and_never_negative() -> None:
    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        suffix = uuid.uuid4().hex[:8]

        async with session_factory() as session:
            async with session.begin():
                user = UserModel(
                    phone_number=f"011{suffix[:8]}",
                    email=f"hc4_{suffix}@example.com",
                    password_hash="hashed",
                    full_name="HC4 Concurrency User",
                    role="CUSTOMER",
                    status="ACTIVE",
                )
                session.add(user)
                await session.flush()
                svc = WalletService(SqlAlchemyWalletRepository(session))
                wallet = await svc.create_wallet(user.id)
                await svc.top_up(
                    wallet.wallet_id,
                    Money(Decimal("100.00")),
                    f"HC4-TOP-{suffix}",
                    TopUpSource.SIMULATED_CARD,
                )
                user_id = user.id
                wallet_id = wallet.wallet_id

        async def attempt_hold(payment_ref: str) -> str:
            async with session_factory() as session:
                try:
                    async with session.begin():
                        svc = WalletService(SqlAlchemyWalletRepository(session))
                        await svc.hold(
                            payment_ref, wallet_id, Money(Decimal("80.00"))
                        )
                    return "SUCCEEDED"
                except InsufficientFundsError:
                    return "REJECTED"

        try:
            results = await asyncio.gather(
                attempt_hold(f"HC4-PAY-A-{suffix}"),
                attempt_hold(f"HC4-PAY-B-{suffix}"),
            )
            assert sorted(results) == ["REJECTED", "SUCCEEDED"]

            async with session_factory() as session:
                svc = WalletService(SqlAlchemyWalletRepository(session))
                balances = await svc.get_balances(wallet_id)
                assert balances.available == Money(Decimal("20.00"))
                assert balances.held == Money(Decimal("80.00"))

                entries = await svc.get_ledger_entries(wallet_id)
                hold_entries = [e for e in entries if e.operation_type == "PAYMENT_HOLD"]
                assert len(hold_entries) == 2
        finally:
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
            await engine.dispose()

    asyncio.run(_run())
