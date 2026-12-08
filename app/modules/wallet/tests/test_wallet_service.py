from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import pytest

from app.core.money import InvalidMoneyError, Money
from app.modules.wallet.contracts import (
    DuplicateLedgerOperationError,
    HoldNotFoundError,
    InsufficientFundsError,
    LedgerEntryRecord,
    TopUpSource,
    WalletInactiveError,
    WalletNotFoundError,
    WalletPort,
    WalletStatus,
    WalletSummary,
)
from app.modules.wallet.domain import BalanceType, EntryType, OperationType
from app.modules.wallet.ledger import LedgerPosting, compute_balances_from_entries
from app.modules.wallet.service import WalletService


class FakeWalletRepository:
    """In-memory repository implementing WalletRepositoryProtocol for unit tests."""

    def __init__(self) -> None:
        self._wallets: dict[int, WalletSummary] = {}
        self._by_user: dict[int, int] = {}
        self._entries: list[LedgerEntryRecord] = []
        self._next_wallet_id = 1
        self._next_entry_id = 1

    async def create_wallet(self, user_id: int, currency: str = "EGP") -> WalletSummary:
        if user_id in self._by_user:
            raise DuplicateLedgerOperationError(f"Wallet already exists for user {user_id}.")
        wid = self._next_wallet_id
        self._next_wallet_id += 1
        summary = WalletSummary(
            wallet_id=wid,
            user_id=user_id,
            currency=currency,
            status=WalletStatus.ACTIVE,
        )
        self._wallets[wid] = summary
        self._by_user[user_id] = wid
        return summary

    def set_status(self, wallet_id: int, status: WalletStatus) -> None:
        w = self._wallets[wallet_id]
        self._wallets[wallet_id] = WalletSummary(w.wallet_id, w.user_id, w.currency, status)

    async def get_by_id(self, wallet_id: int, *, for_update: bool = False) -> WalletSummary:
        if wallet_id not in self._wallets:
            raise WalletNotFoundError(f"Wallet {wallet_id} not found.")
        return self._wallets[wallet_id]

    async def get_by_user_id(self, user_id: int) -> WalletSummary:
        if user_id not in self._by_user:
            raise WalletNotFoundError(f"Wallet for user {user_id} not found.")
        return self._wallets[self._by_user[user_id]]

    async def get_balances(self, wallet_id: int) -> tuple[Money, Money]:
        postings = [
            LedgerPosting(
                wallet_id=e.wallet_id,
                entry_type=EntryType(e.entry_type),
                balance_type=BalanceType(e.balance_type),
                operation_type=OperationType(e.operation_type),
                amount=e.amount,
                reference_id=e.reference_id,
                payment_id=e.payment_id,
                description=e.description,
            )
            for e in self._entries
            if e.wallet_id == wallet_id
        ]
        return compute_balances_from_entries(postings)

    async def get_hold_amount(self, wallet_id: int, payment_ref: str) -> Money | None:
        for e in self._entries:
            if (
                e.wallet_id == wallet_id
                and e.reference_id == payment_ref
                and e.operation_type == OperationType.PAYMENT_HOLD.value
                and e.entry_type == EntryType.CREDIT.value
                and e.balance_type == BalanceType.HELD.value
            ):
                return e.amount
        return None

    async def has_operation(
        self,
        wallet_id: int,
        operation_type: OperationType,
        reference_id: str,
    ) -> bool:
        return any(
            e.wallet_id == wallet_id
            and e.operation_type == operation_type.value
            and e.reference_id == reference_id
            for e in self._entries
        )

    async def insert_entries(self, entries: list[LedgerPosting]) -> None:
        for p in entries:
            dup = any(
                e.wallet_id == p.wallet_id
                and e.entry_type == p.entry_type.value
                and e.balance_type == p.balance_type.value
                and e.operation_type == p.operation_type.value
                and e.reference_id == p.reference_id
                for e in self._entries
            )
            if dup:
                raise DuplicateLedgerOperationError(
                    f"Duplicate ledger operation {p.operation_type.value} for {p.reference_id}."
                )
        now = datetime.now(timezone.utc)
        for p in entries:
            self._entries.append(
                LedgerEntryRecord(
                    entry_id=self._next_entry_id,
                    wallet_id=p.wallet_id,
                    entry_type=p.entry_type.value,
                    balance_type=p.balance_type.value,
                    operation_type=p.operation_type.value,
                    amount=p.amount,
                    currency="EGP",
                    reference_id=p.reference_id,
                    payment_id=p.payment_id,
                    description=p.description,
                    created_at=now,
                )
            )
            self._next_entry_id += 1

    async def list_entries(
        self, wallet_id: int, *, limit: int = 50, offset: int = 0
    ) -> list[LedgerEntryRecord]:
        filtered = [e for e in self._entries if e.wallet_id == wallet_id]
        return list(reversed(filtered))[offset : offset + limit]


def test_wallet_service_when_instantiated_then_conforms_to_wallet_port() -> None:
    service = WalletService(FakeWalletRepository())
    assert isinstance(service, WalletPort)


def test_wallet_service_when_full_payment_lifecycle_then_balances_and_commission_exact() -> None:
    async def _run() -> None:
        repo = FakeWalletRepository()
        service = WalletService(repo)

        cust_wallet = await service.create_wallet(user_id=101)
        agent_wallet = await service.create_wallet(user_id=201)

        topup = await service.top_up(
            cust_wallet.wallet_id,
            Money(Decimal("500.00")),
            "TOP-1",
            TopUpSource.SIMULATED_CARD,
        )
        assert topup.available_after == Money(Decimal("500.00"))

        hold = await service.hold(
            "PAY-1", cust_wallet.wallet_id, Money(Decimal("352.50")), payment_id=1
        )
        assert hold.available_after == Money(Decimal("147.50"))
        assert hold.held_after == Money(Decimal("352.50"))

        settle = await service.settle(
            "PAY-1",
            cust_wallet.wallet_id,
            Money(Decimal("350.00")),
            Money(Decimal("2.50")),
            payment_id=1,
        )
        assert settle.available_after == Money(Decimal("147.50"))
        assert settle.held_after == Money.zero()

        comm = await service.credit_commission(
            "PAY-1", agent_wallet.wallet_id, Money(Decimal("1.00")), payment_id=1
        )
        assert comm.available_after == Money(Decimal("1.00"))

        by_user = await service.get_wallet_by_user_id(101)
        assert by_user.wallet_id == cust_wallet.wallet_id

        history = await service.get_ledger_entries(cust_wallet.wallet_id)
        assert len(history) == 5

    asyncio.run(_run())


def test_wallet_service_when_hold_insufficient_or_duplicate_then_raises() -> None:
    async def _run() -> None:
        repo = FakeWalletRepository()
        service = WalletService(repo)
        w = await service.create_wallet(user_id=1)
        await service.top_up(w.wallet_id, Money(Decimal("100.00")), "T-1", TopUpSource.SIMULATED_CARD)

        with pytest.raises(InsufficientFundsError):
            await service.hold("P-OVER", w.wallet_id, Money(Decimal("100.01")))

        await service.hold("P-OK", w.wallet_id, Money(Decimal("80.00")))
        with pytest.raises(DuplicateLedgerOperationError):
            await service.hold("P-OK", w.wallet_id, Money(Decimal("10.00")))

        repo.set_status(w.wallet_id, WalletStatus.FROZEN)
        with pytest.raises(WalletInactiveError):
            await service.hold("P-FROZEN", w.wallet_id, Money(Decimal("5.00")))

    asyncio.run(_run())


def test_wallet_service_when_release_valid_and_invalid_then_enforces_hold_rules() -> None:
    async def _run() -> None:
        repo = FakeWalletRepository()
        service = WalletService(repo)
        w = await service.create_wallet(user_id=1)
        await service.top_up(w.wallet_id, Money(Decimal("200.00")), "T-1", TopUpSource.AGENT_CASH, agent_id=9)

        with pytest.raises(HoldNotFoundError):
            await service.release("NO-HOLD", w.wallet_id, Money(Decimal("50.00")), "missing")

        await service.hold("P-1", w.wallet_id, Money(Decimal("50.00")))

        # Mismatched release amount must be rejected
        with pytest.raises(HoldNotFoundError):
            await service.release("P-1", w.wallet_id, Money(Decimal("40.00")), "wrong amount")

        rel = await service.release("P-1", w.wallet_id, Money(Decimal("50.00")), "Biller refused")
        assert rel.available_after == Money(Decimal("200.00"))
        assert rel.held_after == Money.zero()

        # Re-releasing or settling an already released hold must fail
        with pytest.raises(DuplicateLedgerOperationError):
            await service.release("P-1", w.wallet_id, Money(Decimal("50.00")), "duplicate")
        with pytest.raises(DuplicateLedgerOperationError):
            await service.settle("P-1", w.wallet_id, Money(Decimal("47.50")), Money(Decimal("2.50")))

    asyncio.run(_run())


def test_wallet_service_when_agent_topup_without_agent_id_or_missing_wallet_then_raises() -> None:
    async def _run() -> None:
        repo = FakeWalletRepository()
        service = WalletService(repo)
        w = await service.create_wallet(user_id=1)

        with pytest.raises(InvalidMoneyError):
            await service.top_up(
                w.wallet_id, Money(Decimal("50.00")), "T-BAD", TopUpSource.AGENT_CASH
            )

        with pytest.raises(WalletNotFoundError):
            await service.get_balances(9999)

    asyncio.run(_run())
