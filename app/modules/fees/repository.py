# Owner: P3 | fees repository
"""Repository port and async SQLAlchemy implementation for fee rules."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Protocol, runtime_checkable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.catalog.models import BillerModel, BillerServiceModel
from app.modules.fees.contracts import FeeRuleSpec, FeeStrategyType
from app.modules.fees.models import FeeRuleModel
from app.modules.fees.strategies import _ensure_utc, is_promotion_active


@dataclass(frozen=True, slots=True)
class FeeRuleRecord:
    """Full fee rule record with optional resolved biller/service codes."""

    id: int
    biller_id: int | None
    service_id: int | None
    biller_code: str | None
    service_code: str | None
    fee_type: str
    fixed_amount: Decimal | None
    percentage_rate: Decimal | None
    min_fee: Decimal | None
    tier_threshold: Decimal | None
    tier_below_fee: Decimal | None
    tier_above_fee: Decimal | None
    is_promotional: bool
    promo_start_date: datetime | None
    promo_end_date: datetime | None
    status: str
    created_at: datetime | None = None


@runtime_checkable
class FeeRuleAdminRepositoryProtocol(Protocol):
    """Repository abstraction for runtime fee-rule CRUD (FR-24)."""

    async def resolve_scope_ids(
        self,
        *,
        biller_code: str | None,
        service_code: str | None,
    ) -> tuple[int | None, int | None, str | None, str | None]: ...

    async def list_rules(
        self,
        *,
        biller_code: str | None = None,
        status: str | None = None,
    ) -> list[FeeRuleRecord]: ...

    async def get_rule_by_id(self, rule_id: int) -> FeeRuleRecord | None: ...

    async def create_rule(
        self,
        *,
        biller_id: int | None,
        service_id: int | None,
        fee_type: str,
        fixed_amount: Decimal | None,
        percentage_rate: Decimal | None,
        min_fee: Decimal | None,
        tier_threshold: Decimal | None,
        tier_below_fee: Decimal | None,
        tier_above_fee: Decimal | None,
        is_promotional: bool,
        promo_start_date: datetime | None,
        promo_end_date: datetime | None,
        status: str,
    ) -> FeeRuleRecord: ...

    async def update_rule(
        self,
        rule_id: int,
        *,
        fee_type: str,
        fixed_amount: Decimal | None,
        percentage_rate: Decimal | None,
        min_fee: Decimal | None,
        tier_threshold: Decimal | None,
        tier_below_fee: Decimal | None,
        tier_above_fee: Decimal | None,
        is_promotional: bool,
        promo_start_date: datetime | None,
        promo_end_date: datetime | None,
        status: str,
    ) -> FeeRuleRecord: ...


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

    async def _to_record(
        self,
        model: FeeRuleModel,
        *,
        biller_codes: dict[int, str] | None = None,
        service_codes: dict[int, str] | None = None,
    ) -> FeeRuleRecord:
        biller_code: str | None = None
        if model.biller_id is not None:
            if biller_codes is not None and model.biller_id in biller_codes:
                biller_code = biller_codes[model.biller_id]
            else:
                biller_code = (
                    await self._session.execute(
                        select(BillerModel.biller_code).where(
                            BillerModel.id == model.biller_id
                        )
                    )
                ).scalar_one_or_none()

        service_code: str | None = None
        if model.service_id is not None:
            if service_codes is not None and model.service_id in service_codes:
                service_code = service_codes[model.service_id]
            else:
                service_code = (
                    await self._session.execute(
                        select(BillerServiceModel.service_code).where(
                            BillerServiceModel.id == model.service_id
                        )
                    )
                ).scalar_one_or_none()

        return FeeRuleRecord(
            id=model.id,
            biller_id=model.biller_id,
            service_id=model.service_id,
            biller_code=biller_code,
            service_code=service_code,
            fee_type=model.fee_type,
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
            created_at=model.created_at,
        )

    async def resolve_scope_ids(
        self,
        *,
        biller_code: str | None,
        service_code: str | None,
    ) -> tuple[int | None, int | None, str | None, str | None]:
        """Resolve optional (biller_code, service_code) into database IDs."""
        if biller_code is None:
            if service_code is not None:
                raise ValueError("biller_code is required when service_code is given.")
            return None, None, None, None

        norm_biller = biller_code.strip().upper()
        biller_row = (
            await self._session.execute(
                select(BillerModel.id, BillerModel.biller_code).where(
                    BillerModel.biller_code == norm_biller
                )
            )
        ).first()
        if biller_row is None:
            raise LookupError(f"Biller {norm_biller!r} was not found.")
        biller_id = int(biller_row[0])
        resolved_biller_code = str(biller_row[1])

        if service_code is None:
            return biller_id, None, resolved_biller_code, None

        norm_service = service_code.strip().upper()
        service_row = (
            await self._session.execute(
                select(BillerServiceModel.id, BillerServiceModel.service_code).where(
                    BillerServiceModel.biller_id == biller_id,
                    BillerServiceModel.service_code == norm_service,
                )
            )
        ).first()
        if service_row is None:
            raise LookupError(
                f"Service {norm_service!r} for biller {resolved_biller_code!r} was not found."
            )
        return biller_id, int(service_row[0]), resolved_biller_code, str(service_row[1])

    async def list_rules(
        self,
        *,
        biller_code: str | None = None,
        status: str | None = None,
    ) -> list[FeeRuleRecord]:
        """Return persisted fee rules ordered by ID descending."""
        stmt = select(FeeRuleModel).order_by(FeeRuleModel.id.desc())
        if status is not None and status.strip():
            stmt = stmt.where(FeeRuleModel.status == status.strip().upper())
        if biller_code is not None and biller_code.strip():
            biller_id, _, _, _ = await self.resolve_scope_ids(
                biller_code=biller_code,
                service_code=None,
            )
            stmt = stmt.where(FeeRuleModel.biller_id == biller_id)

        models = list((await self._session.execute(stmt)).scalars().all())
        biller_rows = (
            await self._session.execute(select(BillerModel.id, BillerModel.biller_code))
        ).all()
        service_rows = (
            await self._session.execute(
                select(BillerServiceModel.id, BillerServiceModel.service_code)
            )
        ).all()
        biller_map = {int(r[0]): str(r[1]) for r in biller_rows}
        service_map = {int(r[0]): str(r[1]) for r in service_rows}
        return [
            await self._to_record(
                model, biller_codes=biller_map, service_codes=service_map
            )
            for model in models
        ]

    async def get_rule_by_id(self, rule_id: int) -> FeeRuleRecord | None:
        """Return a single fee rule by ID, or None if missing."""
        stmt = select(FeeRuleModel).where(FeeRuleModel.id == rule_id)
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            return None
        return await self._to_record(model)

    async def create_rule(
        self,
        *,
        biller_id: int | None,
        service_id: int | None,
        fee_type: str,
        fixed_amount: Decimal | None,
        percentage_rate: Decimal | None,
        min_fee: Decimal | None,
        tier_threshold: Decimal | None,
        tier_below_fee: Decimal | None,
        tier_above_fee: Decimal | None,
        is_promotional: bool,
        promo_start_date: datetime | None,
        promo_end_date: datetime | None,
        status: str,
    ) -> FeeRuleRecord:
        """Insert a new FeeRuleModel row and return its FeeRuleRecord."""
        model = FeeRuleModel(
            biller_id=biller_id,
            service_id=service_id,
            fee_type=fee_type,
            fixed_amount=fixed_amount,
            percentage_rate=percentage_rate,
            min_fee=min_fee,
            tier_threshold=tier_threshold,
            tier_below_fee=tier_below_fee,
            tier_above_fee=tier_above_fee,
            is_promotional=is_promotional,
            promo_start_date=promo_start_date,
            promo_end_date=promo_end_date,
            status=status,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return await self._to_record(model)

    async def update_rule(
        self,
        rule_id: int,
        *,
        fee_type: str,
        fixed_amount: Decimal | None,
        percentage_rate: Decimal | None,
        min_fee: Decimal | None,
        tier_threshold: Decimal | None,
        tier_below_fee: Decimal | None,
        tier_above_fee: Decimal | None,
        is_promotional: bool,
        promo_start_date: datetime | None,
        promo_end_date: datetime | None,
        status: str,
    ) -> FeeRuleRecord:
        """Update an existing FeeRuleModel row and return the updated record."""
        stmt = select(FeeRuleModel).where(FeeRuleModel.id == rule_id)
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise LookupError(f"Fee rule {rule_id} was not found.")
        model.fee_type = fee_type
        model.fixed_amount = fixed_amount
        model.percentage_rate = percentage_rate
        model.min_fee = min_fee
        model.tier_threshold = tier_threshold
        model.tier_below_fee = tier_below_fee
        model.tier_above_fee = tier_above_fee
        model.is_promotional = is_promotional
        model.promo_start_date = promo_start_date
        model.promo_end_date = promo_end_date
        model.status = status
        await self._session.flush()
        await self._session.refresh(model)
        return await self._to_record(model)
