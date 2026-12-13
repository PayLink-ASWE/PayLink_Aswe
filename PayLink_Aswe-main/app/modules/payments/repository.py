"""SQLAlchemy repository owned by P2; no direct writes to other modules' tables."""
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.modules.wallet.models import WalletModel
from app.modules.payments.models import PaymentModel, PaymentStateHistoryModel
from app.core.money import Money


class SqlAlchemyPaymentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_idempotency_key(self, key: str) -> PaymentModel | None:
        result = await self.session.execute(
            select(PaymentModel).where(PaymentModel.idempotency_key == key)
        )
        return result.scalar_one_or_none()

    async def get_by_reference(self, reference: str, *, for_update: bool = False) -> PaymentModel | None:
        stmt = select(PaymentModel).where(PaymentModel.payment_reference == reference)
        if for_update:
            stmt = stmt.with_for_update()
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def create(self, **values: Any) -> PaymentModel:
        model = PaymentModel(**values)
        self.session.add(model)
        await self.session.flush()
        await self.add_history(model.id, None, "Initiated", "PAYMENT_CREATED", None)
        return model

    async def add_history(
        self, payment_id: int, from_state: str | None, to_state: str,
        event: str, reason: str | None,
    ) -> None:
        self.session.add(PaymentStateHistoryModel(
            payment_id=payment_id, from_state=from_state, to_state=to_state,
            transition_event=event, reason=reason,
        ))
        await self.session.flush()

    async def transition(
        self, payment: PaymentModel, target: str, event: str,
        reason: str | None = None, **updates: Any,
    ) -> PaymentModel:
        from app.modules.payments.states import ensure_transition
        ensure_transition(payment.current_state, target)
        previous = payment.current_state
        payment.current_state = target
        for key, value in updates.items():
            setattr(payment, key, value)
        await self.session.flush()
        await self.add_history(payment.id, previous, target, event, reason)
        return payment

    async def get_history(self, payment_id: int) -> list[PaymentStateHistoryModel]:
        result = await self.session.execute(
            select(PaymentStateHistoryModel)
            .where(PaymentStateHistoryModel.payment_id == payment_id)
            .order_by(PaymentStateHistoryModel.created_at, PaymentStateHistoryModel.id)
        )
        return list(result.scalars().all())

    async def get_daily_payment_total(
        self, customer_id: int, *, day_start: datetime, day_end: datetime
    ) -> Money:
        stmt = (
            select(func.coalesce(func.sum(PaymentModel.bill_amount), 0))
            .join(WalletModel, WalletModel.id == PaymentModel.wallet_id)
            .where(
                WalletModel.user_id == customer_id,
                PaymentModel.created_at >= day_start,
                PaymentModel.created_at < day_end,
                PaymentModel.current_state.in_([
                    "Completed", "FundsHeld", "SentToBiller", "Unknown"
                ]),
            )
        )
        result = await self.session.execute(stmt)
        return Money.from_value(Decimal(result.scalar_one()))

    async def count_recent_payments(self, customer_id: int, *, since: datetime) -> int:
        stmt = (
            select(func.count(PaymentModel.id))
            .join(WalletModel, WalletModel.id == PaymentModel.wallet_id)
            .where(WalletModel.user_id == customer_id, PaymentModel.created_at >= since)
        )
        result = await self.session.execute(stmt)
        return int(result.scalar_one())

    async def get_biller_code_by_id(self, biller_id: int) -> str | None:
        from app.modules.catalog.models import BillerModel
        result = await self.session.execute(select(BillerModel.biller_code).where(BillerModel.id == biller_id))
        return result.scalar_one_or_none()

    async def list_stale_held(self, cutoff: datetime, limit: int = 100) -> list[PaymentModel]:
        result = await self.session.execute(
            select(PaymentModel).where(
                PaymentModel.current_state == "FundsHeld",
                PaymentModel.dispatch_timestamp.is_(None),
                PaymentModel.created_at <= cutoff,
            ).order_by(PaymentModel.created_at).limit(limit)
        )
        return list(result.scalars().all())

    async def list_due_unknown(self, now: datetime, limit: int = 100) -> list[PaymentModel]:
        result = await self.session.execute(
            select(PaymentModel).where(
                PaymentModel.current_state == "Unknown",
                PaymentModel.next_retry_at.is_not(None),
                PaymentModel.next_retry_at <= now,
                PaymentModel.retry_count < 3,
            ).order_by(PaymentModel.next_retry_at).limit(limit)
        )
        return list(result.scalars().all())

    async def get_wallet_owner(self, wallet_id: int) -> int | None:
        result = await self.session.execute(select(WalletModel.user_id).where(WalletModel.id == wallet_id))
        return result.scalar_one_or_none()
