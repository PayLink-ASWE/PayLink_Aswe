# Owner: P1 | wallet repository
from __future__ import annotations

from decimal import Decimal
from typing import Protocol

from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import InvalidMoneyError, Money
from app.modules.wallet.contracts import (
    DuplicateLedgerOperationError,
    LedgerEntryRecord,
    WalletNotFoundError,
    WalletStatus,
    WalletSummary,
)
from app.modules.wallet.domain import BalanceType, EntryType, OperationType
from app.modules.wallet.ledger import LedgerPosting
from app.modules.wallet.models import LedgerEntryModel, WalletModel


class WalletRepositoryProtocol(Protocol):
    """Repository abstraction decoupling WalletService from SQLAlchemy."""

    async def create_wallet(self, user_id: int, currency: str = "EGP") -> WalletSummary: ...

    async def get_by_id(self, wallet_id: int, *, for_update: bool = False) -> WalletSummary: ...

    async def get_by_user_id(self, user_id: int) -> WalletSummary: ...

    async def get_balances(self, wallet_id: int) -> tuple[Money, Money]: ...

    async def get_hold_amount(self, wallet_id: int, payment_ref: str) -> Money | None: ...

    async def has_operation(
        self,
        wallet_id: int,
        operation_type: OperationType,
        reference_id: str,
    ) -> bool: ...

    async def insert_entries(self, entries: list[LedgerPosting]) -> None: ...

    async def list_entries(
        self, wallet_id: int, *, limit: int = 50, offset: int = 0
    ) -> list[LedgerEntryRecord]: ...


class SqlAlchemyWalletRepository:
    """Async SQLAlchemy repository for wallets and immutable ledger_entries."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_summary(row: WalletModel) -> WalletSummary:
        return WalletSummary(
            wallet_id=row.id,
            user_id=row.user_id,
            currency=row.currency,
            status=WalletStatus(row.status),
        )

    async def create_wallet(self, user_id: int, currency: str = "EGP") -> WalletSummary:
        model = WalletModel(
            user_id=user_id,
            currency=currency,
            status=WalletStatus.ACTIVE.value,
        )
        self._session.add(model)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise DuplicateLedgerOperationError(
                f"Wallet already exists for user_id={user_id}."
            ) from exc
        return self._to_summary(model)

    async def get_by_id(
        self, wallet_id: int, *, for_update: bool = False
    ) -> WalletSummary:
        stmt = select(WalletModel).where(WalletModel.id == wallet_id)
        if for_update:
            stmt = stmt.with_for_update()
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        if row is None:
            raise WalletNotFoundError(f"Wallet {wallet_id} not found.")
        return self._to_summary(row)

    async def get_by_user_id(self, user_id: int) -> WalletSummary:
        stmt = select(WalletModel).where(WalletModel.user_id == user_id)
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        if row is None:
            raise WalletNotFoundError(f"Wallet for user {user_id} not found.")
        return self._to_summary(row)

    async def get_balances(self, wallet_id: int) -> tuple[Money, Money]:
        signed_amount = case(
            (LedgerEntryModel.entry_type == EntryType.CREDIT.value, LedgerEntryModel.amount),
            else_=-LedgerEntryModel.amount,
        )
        available_expr = func.coalesce(
            func.sum(
                case(
                    (LedgerEntryModel.balance_type == BalanceType.AVAILABLE.value, signed_amount),
                    else_=Decimal("0.00"),
                )
            ),
            Decimal("0.00"),
        )
        held_expr = func.coalesce(
            func.sum(
                case(
                    (LedgerEntryModel.balance_type == BalanceType.HELD.value, signed_amount),
                    else_=Decimal("0.00"),
                )
            ),
            Decimal("0.00"),
        )
        stmt = select(available_expr, held_expr).where(
            LedgerEntryModel.wallet_id == wallet_id
        )
        available_raw, held_raw = (await self._session.execute(stmt)).one()
        available_dec = Decimal(available_raw)
        held_dec = Decimal(held_raw)
        if available_dec < Decimal("0.00") or held_dec < Decimal("0.00"):
            raise InvalidMoneyError(
                f"Ledger invariant violated for wallet {wallet_id}: "
                f"available={available_dec}, held={held_dec}."
            )
        return Money(available_dec), Money(held_dec)

    async def get_hold_amount(self, wallet_id: int, payment_ref: str) -> Money | None:
        stmt = select(LedgerEntryModel.amount).where(
            LedgerEntryModel.wallet_id == wallet_id,
            LedgerEntryModel.reference_id == payment_ref,
            LedgerEntryModel.operation_type == OperationType.PAYMENT_HOLD.value,
            LedgerEntryModel.entry_type == EntryType.CREDIT.value,
            LedgerEntryModel.balance_type == BalanceType.HELD.value,
        )
        amount = (await self._session.execute(stmt)).scalar_one_or_none()
        return Money(Decimal(amount)) if amount is not None else None

    async def has_operation(
        self,
        wallet_id: int,
        operation_type: OperationType,
        reference_id: str,
    ) -> bool:
        stmt = select(LedgerEntryModel.id).where(
            LedgerEntryModel.wallet_id == wallet_id,
            LedgerEntryModel.operation_type == operation_type.value,
            LedgerEntryModel.reference_id == reference_id,
        )
        return (await self._session.execute(stmt)).first() is not None

    async def insert_entries(self, entries: list[LedgerPosting]) -> None:
        if not entries:
            return
        models = [
            LedgerEntryModel(
                wallet_id=entry.wallet_id,
                entry_type=entry.entry_type.value,
                balance_type=entry.balance_type.value,
                operation_type=entry.operation_type.value,
                amount=entry.amount.to_decimal(),
                currency=entry.amount.currency,
                reference_id=entry.reference_id,
                payment_id=entry.payment_id,
                description=entry.description,
            )
            for entry in entries
        ]
        self._session.add_all(models)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise DuplicateLedgerOperationError(
                "Duplicate or invalid ledger operation rejected by database constraints."
            ) from exc

    async def list_entries(
        self, wallet_id: int, *, limit: int = 50, offset: int = 0
    ) -> list[LedgerEntryRecord]:
        stmt = (
            select(LedgerEntryModel)
            .where(LedgerEntryModel.wallet_id == wallet_id)
            .order_by(LedgerEntryModel.created_at.desc(), LedgerEntryModel.id.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [
            LedgerEntryRecord(
                entry_id=row.id,
                wallet_id=row.wallet_id,
                entry_type=row.entry_type,
                balance_type=row.balance_type,
                operation_type=row.operation_type,
                amount=Money(Decimal(row.amount), currency=row.currency),
                currency=row.currency,
                reference_id=row.reference_id,
                payment_id=row.payment_id,
                description=row.description,
                created_at=row.created_at,
            )
            for row in rows
        ]
