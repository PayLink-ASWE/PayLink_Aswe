# Owner: P2 | payments repository
"""Payment persistence ports, SQLAlchemy repository, and in-memory adapter."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Protocol, runtime_checkable

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.session import SessionTransactionOrigin

from app.core.money import Money
from app.modules.catalog.models import BillerModel, BillerServiceModel
from app.modules.fraud.rules import PaymentActivityPort
from app.modules.payments.contracts import (
    PaymentDetail,
    PaymentNotFoundError,
    StateHistoryItem,
)
from app.modules.payments.domain import (
    MAX_UNKNOWN_RETRIES,
    PaymentAggregate,
    StateTransitionRecord,
)
from app.modules.payments.models import PaymentModel, PaymentStateHistoryModel
from app.modules.payments.states import (
    ACTIVE_QUOTA_STATES,
    PaymentStatus,
    state_for_status,
)
from app.modules.reconciliation.matcher import PaymentSnapshot
from app.modules.reconciliation.service import PaymentSource
from app.modules.wallet.models import WalletModel


class DuplicateIdempotencyKeyError(Exception):
    """Raised internally when concurrent inserts collide on payments.idempotency_key."""


@dataclass(frozen=True, slots=True)
class LoadedPayment:
    """Loaded PaymentAggregate plus its read-only context metadata."""

    aggregate: PaymentAggregate
    customer_user_id: int | None
    history: tuple[StateHistoryItem, ...]

    def to_detail(self, *, is_duplicate: bool = False, in_progress: bool = False) -> PaymentDetail:
        """Convert to immutable PaymentDetail projection."""
        agg = self.aggregate
        return PaymentDetail(
            id=agg.id,
            payment_reference=agg.payment_reference,
            idempotency_key=agg.idempotency_key,
            wallet_id=agg.wallet_id,
            customer_user_id=self.customer_user_id,
            biller_code=agg.biller_code,
            service_code=agg.service_code,
            agent_id=agg.agent_id,
            biller_reference=agg.biller_reference,
            customer_account_number=agg.customer_account_number,
            bill_amount=agg.bill_amount,
            service_fee=agg.service_fee,
            agent_commission=agg.agent_commission,
            total_amount=agg.total_amount,
            currency=agg.currency,
            current_state=agg.current_state,
            retry_count=agg.retry_count,
            created_at=agg.created_at,
            updated_at=agg.updated_at,
            state_history=self.history,
            is_duplicate=is_duplicate,
            in_progress=in_progress,
        )


@runtime_checkable
class TransactionManagerProtocol(Protocol):
    """Unit-of-work transaction boundary decoupling PaymentService from SQLAlchemy."""

    @asynccontextmanager
    def atomic(self) -> AsyncIterator[None]:
        """Execute a block atomically (begin/commit or rollback on exception)."""
        ...


class SqlAlchemyTransactionManager:
    """AsyncSession-backed unit-of-work transaction manager."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @asynccontextmanager
    async def atomic(self) -> AsyncIterator[None]:
        """Run a block inside a COMMIT/ROLLBACK boundary (or SAVEPOINT if nested).

        Warning: writes made on an autobegun session before the first
        ``atomic()`` block are discarded by design (rolled back so each phase
        starts a clean, short transaction). Perform reads only before
        ``atomic()``.
        """
        # Check at the start of every phase: reads performed before a phase can
        # autobegin a transaction on the shared request session.  Leaving that
        # outer transaction open would turn this phase into a SAVEPOINT and keep
        # row locks held until the response finishes (including the biller HTTP
        # await).  Close only an *autobegun* read transaction; never disturb a
        # caller's explicit `session.begin()` (used by integration tests), which
        # we must preserve as a SAVEPOINT boundary instead.
        sync_session = getattr(self._session, "sync_session", None)
        sync_tx = (
            getattr(sync_session, "_transaction", None)
            if sync_session is not None
            else None
        )
        if (
            self._session.in_transaction()
            and sync_tx is not None
            and sync_tx.origin is SessionTransactionOrigin.AUTOBEGIN
        ):
            await self._session.rollback()
        if self._session.in_transaction():
            async with self._session.begin_nested():
                yield
        else:
            async with self._session.begin():
                yield


class InMemoryTransactionManager:
    """No-op transaction manager for unit tests using InMemoryPaymentRepository."""

    @asynccontextmanager
    async def atomic(self) -> AsyncIterator[None]:
        yield


@runtime_checkable
class PaymentRepositoryProtocol(
    PaymentActivityPort,
    PaymentSource,
    Protocol,
):
    """Repository abstraction decoupling PaymentService from SQLAlchemy."""

    async def resolve_catalog_ids(
        self,
        biller_code: str,
        service_code: str,
    ) -> tuple[int, int]: ...

    async def lock_wallets(self, wallet_ids: list[int]) -> None: ...

    async def create_payment(
        self,
        aggregate: PaymentAggregate,
        *,
        customer_user_id: int | None = None,
    ) -> LoadedPayment: ...

    async def get_by_reference(
        self,
        payment_reference: str,
        *,
        for_update: bool = False,
    ) -> LoadedPayment | None: ...

    async def get_by_idempotency_key(
        self,
        idempotency_key: str,
    ) -> LoadedPayment | None: ...

    async def save_updates(
        self,
        aggregate: PaymentAggregate,
    ) -> LoadedPayment: ...

    async def list_payments_for_wallet(
        self,
        wallet_id: int,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[PaymentDetail]: ...

    async def list_unknown_for_retry(
        self,
        *,
        max_retries: int = MAX_UNKNOWN_RETRIES,
        limit: int = 100,
    ) -> list[LoadedPayment]: ...

    async def list_stuck_funds_held(
        self,
        *,
        older_than: datetime,
        limit: int = 100,
    ) -> list[LoadedPayment]: ...


class SqlAlchemyPaymentRepository:
    """Async SQLAlchemy repository for payments and payment_state_history."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def lock_wallets(self, wallet_ids: list[int]) -> None:
        """Lock wallet rows in ascending id order before any payment/ledger insert.

        A payment INSERT takes a FOR KEY SHARE lock on the wallet (FK check);
        taking FOR UPDATE afterwards can deadlock against a concurrent payment
        doing the same.  Acquiring FOR UPDATE first, in a globally consistent
        order, removes that lock-upgrade cycle.
        """
        ordered = sorted(set(wallet_ids))
        if not ordered:
            return
        stmt = (
            select(WalletModel.id)
            .where(WalletModel.id.in_(ordered))
            .order_by(WalletModel.id)
            .with_for_update()
        )
        await self._session.execute(stmt)

    async def resolve_catalog_ids(
        self,
        biller_code: str,
        service_code: str,
    ) -> tuple[int, int]:
        """Resolve (biller_id, service_id) from catalog tables via read-only SELECT."""
        norm_biller = biller_code.strip().upper()
        norm_service = service_code.strip().upper()
        stmt = (
            select(BillerModel.id, BillerServiceModel.id)
            .join(BillerServiceModel, BillerServiceModel.biller_id == BillerModel.id)
            .where(
                BillerModel.biller_code == norm_biller,
                BillerServiceModel.service_code == norm_service,
            )
        )
        row = (await self._session.execute(stmt)).first()
        if row is None:
            raise PaymentNotFoundError(
                f"Catalog IDs not found for {norm_biller}:{norm_service}."
            )
        return int(row[0]), int(row[1])

    async def _resolve_codes_for_model(
        self,
        model: PaymentModel,
    ) -> tuple[str, str, int | None]:
        biller_stmt = select(BillerModel.biller_code).where(
            BillerModel.id == model.biller_id
        )
        service_stmt = select(BillerServiceModel.service_code).where(
            BillerServiceModel.id == model.service_id
        )
        wallet_stmt = select(WalletModel.user_id).where(WalletModel.id == model.wallet_id)

        biller_code = (await self._session.execute(biller_stmt)).scalar_one_or_none() or ""
        service_code = (await self._session.execute(service_stmt)).scalar_one_or_none() or ""
        user_id = (await self._session.execute(wallet_stmt)).scalar_one_or_none()
        return biller_code, service_code, (int(user_id) if user_id is not None else None)

    @staticmethod
    def _ensure_tz(dt: datetime) -> datetime:
        if dt.tzinfo is None:
            return dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)

    async def _to_loaded_payment(self, model: PaymentModel) -> LoadedPayment:
        biller_code, service_code, customer_user_id = await self._resolve_codes_for_model(
            model
        )
        agg = PaymentAggregate(
            id=model.id,
            payment_reference=model.payment_reference,
            idempotency_key=model.idempotency_key,
            wallet_id=model.wallet_id,
            biller_id=model.biller_id,
            service_id=model.service_id,
            biller_code=biller_code,
            service_code=service_code,
            agent_id=model.agent_id,
            biller_reference=model.biller_reference,
            customer_account_number=model.customer_account_number,
            bill_amount=Money(Decimal(model.bill_amount)),
            service_fee=Money(Decimal(model.service_fee)),
            agent_commission=Money(Decimal(model.agent_commission)),
            total_amount=Money(Decimal(model.total_amount)),
            currency=model.currency,
            retry_count=model.retry_count,
            _state=state_for_status(model.current_state),
            created_at=self._ensure_tz(model.created_at),
            updated_at=self._ensure_tz(model.updated_at),
        )
        ordered_history = sorted(model.state_history, key=lambda item: item.id)
        history = tuple(
            StateHistoryItem(
                from_state=item.from_state,
                to_state=item.to_state,
                transition_event=item.transition_event,
                reason=item.reason,
                created_at=self._ensure_tz(item.created_at),
            )
            for item in ordered_history
        )
        return LoadedPayment(
            aggregate=agg,
            customer_user_id=customer_user_id,
            history=history,
        )

    async def create_payment(
        self,
        aggregate: PaymentAggregate,
        *,
        customer_user_id: int | None = None,
    ) -> LoadedPayment:
        _ = customer_user_id
        model = PaymentModel(
            payment_reference=aggregate.payment_reference,
            idempotency_key=aggregate.idempotency_key,
            wallet_id=aggregate.wallet_id,
            biller_id=aggregate.biller_id,
            service_id=aggregate.service_id,
            agent_id=aggregate.agent_id,
            biller_reference=aggregate.biller_reference,
            customer_account_number=aggregate.customer_account_number,
            bill_amount=aggregate.bill_amount.to_decimal(),
            service_fee=aggregate.service_fee.to_decimal(),
            agent_commission=aggregate.agent_commission.to_decimal(),
            total_amount=aggregate.total_amount.to_decimal(),
            currency=aggregate.currency,
            current_state=aggregate.current_state.value,
            retry_count=aggregate.retry_count,
            created_at=aggregate.created_at,
            updated_at=aggregate.updated_at,
        )
        for transition in aggregate.pending_transitions:
            model.state_history.append(
                PaymentStateHistoryModel(
                    from_state=(
                        transition.from_state.value
                        if transition.from_state is not None
                        else None
                    ),
                    to_state=transition.to_state.value,
                    transition_event=transition.transition_event,
                    reason=transition.reason,
                    created_at=transition.created_at,
                )
            )

        self._session.add(model)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            err_msg = str(exc).lower()
            if "idempotency_key" in err_msg or "unique" in err_msg:
                raise DuplicateIdempotencyKeyError(
                    f"Duplicate idempotency_key {aggregate.idempotency_key!r}"
                ) from exc
            raise

        aggregate.id = model.id
        aggregate.pending_transitions.clear()
        await self._session.refresh(
            model, attribute_names=["created_at", "updated_at", "state_history"]
        )
        return await self._to_loaded_payment(model)

    async def get_by_reference(
        self,
        payment_reference: str,
        *,
        for_update: bool = False,
    ) -> LoadedPayment | None:
        stmt = (
            select(PaymentModel)
            .options(selectinload(PaymentModel.state_history))
            .where(PaymentModel.payment_reference == payment_reference.strip())
        )
        if for_update:
            stmt = stmt.with_for_update()
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            return None
        return await self._to_loaded_payment(model)

    async def get_by_idempotency_key(
        self,
        idempotency_key: str,
    ) -> LoadedPayment | None:
        stmt = (
            select(PaymentModel)
            .options(selectinload(PaymentModel.state_history))
            .where(PaymentModel.idempotency_key == idempotency_key.strip())
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            return None
        return await self._to_loaded_payment(model)

    async def save_updates(
        self,
        aggregate: PaymentAggregate,
    ) -> LoadedPayment:
        if aggregate.id is None:
            raise PaymentNotFoundError(
                f"Cannot update unpersisted payment {aggregate.payment_reference!r}."
            )
        stmt = (
            select(PaymentModel)
            .options(selectinload(PaymentModel.state_history))
            .where(PaymentModel.id == aggregate.id)
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise PaymentNotFoundError(
                f"Payment {aggregate.payment_reference!r} was not found."
            )

        model.current_state = aggregate.current_state.value
        model.biller_reference = aggregate.biller_reference
        model.retry_count = aggregate.retry_count
        model.updated_at = aggregate.updated_at

        for transition in aggregate.pending_transitions:
            self._session.add(
                PaymentStateHistoryModel(
                    payment_id=model.id,
                    from_state=(
                        transition.from_state.value
                        if transition.from_state is not None
                        else None
                    ),
                    to_state=transition.to_state.value,
                    transition_event=transition.transition_event,
                    reason=transition.reason,
                    created_at=transition.created_at,
                )
            )
        await self._session.flush()
        aggregate.pending_transitions.clear()
        await self._session.refresh(
            model, attribute_names=["created_at", "updated_at", "state_history"]
        )
        return await self._to_loaded_payment(model)

    async def list_payments_for_wallet(
        self,
        wallet_id: int,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[PaymentDetail]:
        stmt = (
            select(PaymentModel)
            .options(selectinload(PaymentModel.state_history))
            .where(PaymentModel.wallet_id == wallet_id)
            .order_by(PaymentModel.id.desc())
            .limit(limit)
            .offset(offset)
        )
        models = (await self._session.execute(stmt)).scalars().all()
        return [(await self._to_loaded_payment(m)).to_detail() for m in models]

    async def list_unknown_for_retry(
        self,
        *,
        max_retries: int = MAX_UNKNOWN_RETRIES,
        limit: int = 100,
    ) -> list[LoadedPayment]:
        stmt = (
            select(PaymentModel)
            .options(selectinload(PaymentModel.state_history))
            .where(
                PaymentModel.current_state == PaymentStatus.UNKNOWN.value,
                PaymentModel.retry_count < max_retries,
            )
            .order_by(PaymentModel.updated_at.asc(), PaymentModel.id.asc())
            .limit(limit)
        )
        models = (await self._session.execute(stmt)).scalars().all()
        return [await self._to_loaded_payment(m) for m in models]

    async def list_stuck_funds_held(
        self,
        *,
        older_than: datetime,
        limit: int = 100,
    ) -> list[LoadedPayment]:
        stmt = (
            select(PaymentModel)
            .options(selectinload(PaymentModel.state_history))
            .where(
                PaymentModel.current_state == PaymentStatus.FUNDS_HELD.value,
                PaymentModel.updated_at <= older_than,
            )
            .order_by(PaymentModel.updated_at.asc(), PaymentModel.id.asc())
            .limit(limit)
        )
        models = (await self._session.execute(stmt)).scalars().all()
        return [await self._to_loaded_payment(m) for m in models]

    async def get_daily_payment_total(
        self,
        customer_id: int,
        *,
        day_start: datetime,
        day_end: datetime,
    ) -> Money:
        """Sum daily bill amounts across active quota states (Q-02)."""
        quota_values = [s.value for s in ACTIVE_QUOTA_STATES]
        stmt = (
            select(func.coalesce(func.sum(PaymentModel.bill_amount), Decimal("0.00")))
            .join(WalletModel, WalletModel.id == PaymentModel.wallet_id)
            .where(
                WalletModel.user_id == customer_id,
                PaymentModel.created_at >= day_start,
                PaymentModel.created_at < day_end,
                PaymentModel.current_state.in_(quota_values),
            )
        )
        total = (await self._session.execute(stmt)).scalar_one()
        return Money.from_value(Decimal(total or Decimal("0.00")))

    async def count_recent_payments(
        self,
        customer_id: int,
        *,
        since: datetime,
    ) -> int:
        """Count recent payments initiated by customer_id since the given timestamp."""
        stmt = (
            select(func.count(PaymentModel.id))
            .join(WalletModel, WalletModel.id == PaymentModel.wallet_id)
            .where(
                WalletModel.user_id == customer_id,
                PaymentModel.created_at >= since,
            )
        )
        count = (await self._session.execute(stmt)).scalar_one()
        return int(count or 0)

    async def list_payments(
        self,
        *,
        period_start: datetime,
        period_end: datetime,
    ) -> list[PaymentSnapshot]:
        """Return PaymentSnapshot views for nightly reconciliation (PaymentSource)."""
        stmt = (
            select(PaymentModel)
            .where(
                PaymentModel.created_at >= period_start,
                PaymentModel.created_at <= period_end,
            )
            .order_by(PaymentModel.id.asc())
        )
        models = (await self._session.execute(stmt)).scalars().all()
        return [
            PaymentSnapshot(
                payment_ref=m.payment_reference,
                amount=Decimal(m.bill_amount),
                state=m.current_state,
                provider_reference=m.biller_reference,
            )
            for m in models
        ]


class InMemoryPaymentRepository:
    """In-memory PaymentRepositoryProtocol for fast, isolated unit & API tests."""

    def __init__(
        self,
        catalog_ids: dict[tuple[str, str], tuple[int, int]] | None = None,
    ) -> None:
        self._by_ref: dict[str, PaymentAggregate] = {}
        self._by_idempotency: dict[str, str] = {}
        self._history_by_ref: dict[str, list[StateHistoryItem]] = {}
        self._user_by_ref: dict[str, int | None] = {}
        self._wallet_users: dict[int, int] = {}
        self._catalog_ids: dict[tuple[str, str], tuple[int, int]] = dict(
            catalog_ids or {}
        )
        self._next_payment_id = 1
        self._next_catalog_id = 100

    def register_wallet_user(self, wallet_id: int, user_id: int) -> None:
        """Associate a wallet_id with a customer user_id for Fraud/query lookups."""
        self._wallet_users[wallet_id] = user_id

    def register_catalog_ids(
        self,
        biller_code: str,
        service_code: str,
        biller_id: int,
        service_id: int,
    ) -> None:
        """Register explicit DB-like integer IDs for a (biller_code, service_code) pair."""
        self._catalog_ids[(biller_code.strip().upper(), service_code.strip().upper())] = (
            biller_id,
            service_id,
        )

    async def lock_wallets(self, wallet_ids: list[int]) -> None:
        return None

    async def resolve_catalog_ids(
        self,
        biller_code: str,
        service_code: str,
    ) -> tuple[int, int]:
        key = (biller_code.strip().upper(), service_code.strip().upper())
        if key not in self._catalog_ids:
            self._next_catalog_id += 1
            self._catalog_ids[key] = (self._next_catalog_id, self._next_catalog_id + 1000)
        return self._catalog_ids[key]

    @staticmethod
    def _clone_aggregate(agg: PaymentAggregate) -> PaymentAggregate:
        return PaymentAggregate(
            id=agg.id,
            payment_reference=agg.payment_reference,
            idempotency_key=agg.idempotency_key,
            wallet_id=agg.wallet_id,
            biller_id=agg.biller_id,
            service_id=agg.service_id,
            biller_code=agg.biller_code,
            service_code=agg.service_code,
            customer_account_number=agg.customer_account_number,
            bill_amount=agg.bill_amount,
            service_fee=agg.service_fee,
            agent_commission=agg.agent_commission,
            total_amount=agg.total_amount,
            agent_id=agg.agent_id,
            biller_reference=agg.biller_reference,
            currency=agg.currency,
            retry_count=agg.retry_count,
            _state=state_for_status(agg.current_state),
            created_at=agg.created_at,
            updated_at=agg.updated_at,
        )

    def _append_history(
        self,
        payment_reference: str,
        transitions: list[StateTransitionRecord],
    ) -> None:
        items = self._history_by_ref.setdefault(payment_reference, [])
        for t in transitions:
            items.append(
                StateHistoryItem(
                    from_state=t.from_state.value if t.from_state is not None else None,
                    to_state=t.to_state.value,
                    transition_event=t.transition_event,
                    reason=t.reason,
                    created_at=t.created_at,
                )
            )

    def _loaded(self, agg: PaymentAggregate) -> LoadedPayment:
        return LoadedPayment(
            aggregate=self._clone_aggregate(agg),
            customer_user_id=self._user_by_ref.get(agg.payment_reference),
            history=tuple(self._history_by_ref.get(agg.payment_reference, ())),
        )

    async def create_payment(
        self,
        aggregate: PaymentAggregate,
        *,
        customer_user_id: int | None = None,
    ) -> LoadedPayment:
        if aggregate.idempotency_key in self._by_idempotency:
            raise DuplicateIdempotencyKeyError(
                f"Duplicate idempotency_key {aggregate.idempotency_key!r}"
            )
        aggregate.id = self._next_payment_id
        self._next_payment_id += 1
        stored = self._clone_aggregate(aggregate)
        self._by_ref[stored.payment_reference] = stored
        self._by_idempotency[stored.idempotency_key] = stored.payment_reference
        if customer_user_id is not None:
            self._wallet_users[stored.wallet_id] = customer_user_id
        self._user_by_ref[stored.payment_reference] = (
            customer_user_id
            if customer_user_id is not None
            else self._wallet_users.get(stored.wallet_id)
        )
        self._append_history(stored.payment_reference, aggregate.pending_transitions)
        aggregate.pending_transitions.clear()
        return self._loaded(stored)

    async def get_by_reference(
        self,
        payment_reference: str,
        *,
        for_update: bool = False,
    ) -> LoadedPayment | None:
        _ = for_update
        agg = self._by_ref.get(payment_reference.strip())
        if agg is None:
            return None
        return self._loaded(agg)

    async def get_by_idempotency_key(
        self,
        idempotency_key: str,
    ) -> LoadedPayment | None:
        ref = self._by_idempotency.get(idempotency_key.strip())
        if ref is None:
            return None
        agg = self._by_ref.get(ref)
        return self._loaded(agg) if agg is not None else None

    async def save_updates(
        self,
        aggregate: PaymentAggregate,
    ) -> LoadedPayment:
        if aggregate.payment_reference not in self._by_ref:
            raise PaymentNotFoundError(
                f"Payment {aggregate.payment_reference!r} was not found."
            )
        stored = self._clone_aggregate(aggregate)
        self._by_ref[stored.payment_reference] = stored
        self._append_history(stored.payment_reference, aggregate.pending_transitions)
        aggregate.pending_transitions.clear()
        return self._loaded(stored)

    async def list_payments_for_wallet(
        self,
        wallet_id: int,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[PaymentDetail]:
        matching = [
            self._loaded(agg).to_detail()
            for agg in sorted(
                self._by_ref.values(),
                key=lambda item: item.id or 0,
                reverse=True,
            )
            if agg.wallet_id == wallet_id
        ]
        return matching[offset : offset + limit]

    async def list_unknown_for_retry(
        self,
        *,
        max_retries: int = MAX_UNKNOWN_RETRIES,
        limit: int = 100,
    ) -> list[LoadedPayment]:
        candidates = [
            self._loaded(agg)
            for agg in sorted(
                self._by_ref.values(),
                key=lambda item: (item.updated_at, item.id or 0),
            )
            if agg.current_state is PaymentStatus.UNKNOWN
            and agg.retry_count < max_retries
        ]
        return candidates[:limit]

    async def list_stuck_funds_held(
        self,
        *,
        older_than: datetime,
        limit: int = 100,
    ) -> list[LoadedPayment]:
        candidates = [
            self._loaded(agg)
            for agg in sorted(
                self._by_ref.values(),
                key=lambda item: (item.updated_at, item.id or 0),
            )
            if agg.current_state is PaymentStatus.FUNDS_HELD
            and agg.updated_at <= older_than
        ]
        return candidates[:limit]

    async def get_daily_payment_total(
        self,
        customer_id: int,
        *,
        day_start: datetime,
        day_end: datetime,
    ) -> Money:
        total = Decimal("0.00")
        for agg in self._by_ref.values():
            owner_id = self._user_by_ref.get(agg.payment_reference)
            if owner_id != customer_id:
                continue
            if not (day_start <= agg.created_at < day_end):
                continue
            if agg.current_state in ACTIVE_QUOTA_STATES:
                total += agg.bill_amount.to_decimal()
        return Money.from_value(total)

    async def count_recent_payments(
        self,
        customer_id: int,
        *,
        since: datetime,
    ) -> int:
        count = 0
        for agg in self._by_ref.values():
            owner_id = self._user_by_ref.get(agg.payment_reference)
            if owner_id == customer_id and agg.created_at >= since:
                count += 1
        return count

    async def list_payments(
        self,
        *,
        period_start: datetime,
        period_end: datetime,
    ) -> list[PaymentSnapshot]:
        items = [
            PaymentSnapshot(
                payment_ref=agg.payment_reference,
                amount=agg.bill_amount.to_decimal(),
                state=agg.current_state.value,
                provider_reference=agg.biller_reference,
            )
            for agg in sorted(self._by_ref.values(), key=lambda item: item.id or 0)
            if period_start <= agg.created_at <= period_end
        ]
        return items
