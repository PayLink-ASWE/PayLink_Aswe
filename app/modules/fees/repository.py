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
from app.modules.fees.strategies import _ensure_utc, is_promotion_active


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

    @classmethod
    def _build_raw_rule_spec(cls, model: FeeRuleModel) -> FeeRuleSpec:
        return FeeRuleSpec(
            rule_id=f"fee-rule-{model.id}",
            strategy_type=FeeStrategyType(model.fee_type),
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

    @classmethod
    def _to_rule_spec(cls, model: FeeRuleModel, *, quoted_at: datetime) -> FeeRuleSpec:
        spec = cls._build_raw_rule_spec(model)
        if is_promotion_active(spec, quoted_at):
            return FeeRuleSpec(
                rule_id=spec.rule_id,
                strategy_type=FeeStrategyType.PROMOTION,
                biller_id=spec.biller_id,
                service_id=spec.service_id,
                fixed_amount=spec.fixed_amount,
                percentage_rate=spec.percentage_rate,
                min_fee=spec.min_fee,
                tier_threshold=spec.tier_threshold,
                tier_below_fee=spec.tier_below_fee,
                tier_above_fee=spec.tier_above_fee,
                is_promotional=spec.is_promotional,
                promo_start_date=spec.promo_start_date,
                promo_end_date=spec.promo_end_date,
                status=spec.status,
            )
        return spec

    @classmethod
    def _select_rule_for_scope(
        cls,
        candidates: list[FeeRuleModel],
        *,
        quoted_at: datetime,
    ) -> FeeRuleSpec | None:
        """Select the winning active rule within a single scope.

        Active promotional rules inside their [promo_start_date, promo_end_date]
        window take priority over standard rules at the same scope. Expired or
        not-yet-started promotional rules are excluded so they never shadow valid
        standard rules or lower-priority scopes.
        """
        standard_fallback: FeeRuleSpec | None = None
        for candidate in candidates:
            spec = cls._build_raw_rule_spec(candidate)
            if candidate.is_promotional:
                if is_promotion_active(spec, quoted_at):
                    return cls._to_rule_spec(candidate, quoted_at=quoted_at)
                continue
            if standard_fallback is None:
                standard_fallback = spec
        return standard_fallback

    async def get_active_rule(
        self,
        *,
        biller_code: str,
        service_code: str | None = None,
        quoted_at: datetime | None = None,
    ) -> FeeRuleSpec | None:
        """Resolve biller/service IDs within P3 tables and return matching active FeeRule."""
        eval_time = (
            _ensure_utc(quoted_at) if quoted_at is not None else datetime.now(UTC)
        )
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
        rules = list((await self._session.execute(rules_stmt)).scalars().all())

        # Precedence: service-specific -> biller-specific -> global default
        scoped_buckets: tuple[list[FeeRuleModel], ...] = (
            [
                candidate
                for candidate in rules
                if service_id is not None and candidate.service_id == service_id
            ],
            [
                candidate
                for candidate in rules
                if biller_id is not None
                and candidate.biller_id == biller_id
                and candidate.service_id is None
            ],
            [
                candidate
                for candidate in rules
                if candidate.biller_id is None and candidate.service_id is None
            ],
        )
        for bucket in scoped_buckets:
            selected = self._select_rule_for_scope(bucket, quoted_at=eval_time)
            if selected is not None:
                return selected
        return None
