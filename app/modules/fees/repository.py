# Owner: P3 | fees repository
"""Repository port and async SQLAlchemy implementation for fee rules."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Protocol, runtime_checkable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.catalog.models import BillerModel, BillerServiceModel
from app.modules.fees.contracts import FeeRuleSpec, FeeStrategyType
from app.modules.fees.models import FeeRuleModel


@runtime_checkable
class FeeRepositoryProtocol(Protocol):
    """Repository abstraction decoupling FeeService from SQLAlchemy."""

    async def get_active_rule(
        self,
        *,
        biller_code: str,
        service_code: str | None = None,
        quoted_at: datetime | None = None,
    ) -> FeeRuleSpec | None:
        """Return the highest-priority active fee rule matching the request, if any."""
        ...


class SqlAlchemyFeeRepository:
    """Async SQLAlchemy repository backed by P1's FeeRuleModel."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _is_promo_active(model: FeeRuleModel, at: datetime) -> bool:
        if not model.is_promotional:
            return False
        start = model.promo_start_date
        end = model.promo_end_date
        return (start is None or at >= start) and (end is None or at <= end)

    @classmethod
    def _to_rule_spec(cls, model: FeeRuleModel, *, quoted_at: datetime) -> FeeRuleSpec:
        strategy = (
            FeeStrategyType.PROMOTION
            if cls._is_promo_active(model, quoted_at)
            else FeeStrategyType(model.fee_type)
        )
        return FeeRuleSpec(
            rule_id=f"fee-rule-{model.id}",
            strategy_type=strategy,
            biller_id=model.biller_id,
            service_id=model.service_id,
            fixed_amount=(
                Decimal(model.fixed_amount) if model.fixed_amount is not None else None
            ),
            percentage_rate=(
                Decimal(model.percentage_rate)
                if model.percentage_rate is not None
                else None
            ),
            min_fee=Decimal(model.min_fee) if model.min_fee is not None else None,
            tier_threshold=(
                Decimal(model.tier_threshold)
                if model.tier_threshold is not None
                else None
            ),
            tier_below_fee=(
                Decimal(model.tier_below_fee)
                if model.tier_below_fee is not None
                else None
            ),
            tier_above_fee=(
                Decimal(model.tier_above_fee)
                if model.tier_above_fee is not None
                else None
            ),
            is_promotional=model.is_promotional,
            promo_start_date=model.promo_start_date,
            promo_end_date=model.promo_end_date,
            status=model.status,
        )

    async def get_active_rule(
        self,
        *,
        biller_code: str,
        service_code: str | None = None,
        quoted_at: datetime | None = None,
    ) -> FeeRuleSpec | None:
        """Resolve biller/service IDs within P3 tables and return matching active FeeRule."""
        eval_time = quoted_at or datetime.now(UTC)
        normalized_biller = biller_code.strip().upper()
        biller_stmt = select(BillerModel.id).where(
            BillerModel.biller_code == normalized_biller
        )
        biller_id = (await self._session.execute(biller_stmt)).scalar_one_or_none()

        service_id: int | None = None
        if biller_id is not None and service_code and service_code.strip():
            svc_stmt = select(BillerServiceModel.id).where(
                BillerServiceModel.biller_id == biller_id,
                BillerServiceModel.service_code == service_code.strip().upper(),
            )
            service_id = (await self._session.execute(svc_stmt)).scalar_one_or_none()

        rules_stmt = (
            select(FeeRuleModel)
            .where(FeeRuleModel.status == "ACTIVE")
            .order_by(FeeRuleModel.id.desc())
        )
        rules = (await self._session.execute(rules_stmt)).scalars().all()

        # Precedence skeleton: service-specific -> biller-specific -> global default
        for candidate in rules:
            if service_id is not None and candidate.service_id == service_id:
                return self._to_rule_spec(candidate, quoted_at=eval_time)
        for candidate in rules:
            if (
                biller_id is not None
                and candidate.biller_id == biller_id
                and candidate.service_id is None
            ):
                return self._to_rule_spec(candidate, quoted_at=eval_time)
        for candidate in rules:
            if candidate.biller_id is None and candidate.service_id is None:
                return self._to_rule_spec(candidate, quoted_at=eval_time)
        return None
