# Owner: P3 | fees service
"""Fee quotation application service implementing FeePort."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from app.core.money import Money
from app.modules.audit.contracts import AuditPort
from app.modules.fees.contracts import (
    FeeConfigurationError,
    FeePort,
    FeeQuoteRequest,
    FeeQuoteResult,
    FeeRuleNotFoundError,
    FeeRuleSpec,
    FeeStrategyType,
)
from app.modules.fees.repository import (
    FeeRepositoryProtocol,
    FeeRuleAdminRepositoryProtocol,
    FeeRuleRecord,
)
from app.modules.fees.schemas import (
    FeeRuleCreateRequest,
    FeeRuleResponse,
    FeeRuleUpdateRequest,
    PersistedFeeType,
)
from app.modules.fees.strategies import (
    FeeStrategyRegistry,
    _ensure_utc,
    build_default_strategy_registry,
    is_promotion_active,
)


class FeeService(FeePort):
    """Fee quotation service delegating calculation to registered FeeStrategy instances."""

    def __init__(
        self,
        repository: FeeRepositoryProtocol,
        strategies: FeeStrategyRegistry | None = None,
    ) -> None:
        self._repository = repository
        self._strategies = strategies or build_default_strategy_registry()

    async def quote(self, request: FeeQuoteRequest) -> FeeQuoteResult:
        """Calculate service fee and total EGP amount for the requested bill."""
        rule = await self._repository.get_active_rule(
            biller_code=request.biller_code,
            service_code=request.service_code,
            quoted_at=request.quoted_at,
        )
        if rule is None:
            raise FeeRuleNotFoundError(
                f"No active fee rule found for biller '{request.biller_code}' "
                f"(category '{request.category}')."
            )

        promo_active = is_promotion_active(rule, request.quoted_at)
        effective_strategy_type = (
            FeeStrategyType.PROMOTION if promo_active else rule.strategy_type
        )
        strategy = self._strategies.get(effective_strategy_type)
        bill_money = Money.from_value(request.bill_amount)
        fee_money = strategy.calculate(
            bill_money,
            rule,
            quoted_at=request.quoted_at,
        )
        total_money = bill_money + fee_money

        return FeeQuoteResult(
            bill_amount=bill_money.to_decimal(),
            fee_amount=fee_money.to_decimal(),
            total_amount=total_money.to_decimal(),
            currency=request.currency,
            applied_strategy=strategy.strategy_type,
            applied_rule_id=rule.rule_id,
            is_promotional=promo_active,
        )


@dataclass(frozen=True, slots=True)
class FeeAdminActor:
    """Authenticated ADMIN actor context passed to FeeAdminService."""

    user_id: int | None
    role: str
    ip_address: str | None = None


def _to_fee_rule_response(record: FeeRuleRecord) -> FeeRuleResponse:
    return FeeRuleResponse(
        id=record.id,
        biller_id=record.biller_id,
        service_id=record.service_id,
        biller_code=record.biller_code,
        service_code=record.service_code,
        fee_type=record.fee_type,  # type: ignore[arg-type]
        fixed_amount=record.fixed_amount,
        percentage_rate=record.percentage_rate,
        min_fee=record.min_fee,
        tier_threshold=record.tier_threshold,
        tier_below_fee=record.tier_below_fee,
        tier_above_fee=record.tier_above_fee,
        is_promotional=record.is_promotional,
        promo_start_date=record.promo_start_date,
        promo_end_date=record.promo_end_date,
        status=record.status,  # type: ignore[arg-type]
        created_at=record.created_at,
    )


def _summarize_rule(record: FeeRuleRecord) -> str:
    return (
        f"fee_type={record.fee_type} fixed={record.fixed_amount} "
        f"rate={record.percentage_rate} min_fee={record.min_fee} "
        f"tier_threshold={record.tier_threshold} below={record.tier_below_fee} "
        f"above={record.tier_above_fee} promo={record.is_promotional} "
        f"promo_start={record.promo_start_date} promo_end={record.promo_end_date} "
        f"status={record.status}"
    )


class FeeAdminService:
    """Runtime fee-rule administration service (FR-24 / US-26)."""

    def __init__(
        self,
        repository: FeeRuleAdminRepositoryProtocol,
        *,
        audit_port: AuditPort | None = None,
        strategies: FeeStrategyRegistry | None = None,
    ) -> None:
        self._repo = repository
        self._audit = audit_port
        self._strategies = strategies or build_default_strategy_registry()

    @staticmethod
    def _require_admin(actor: FeeAdminActor) -> None:
        if actor.role.strip().upper() != "ADMIN":
            raise PermissionError(
                f"Role {actor.role!r} is not authorized for fee rule administration."
            )

    def _validate_rule_fields(
        self,
        *,
        rule_id: str,
        fee_type: PersistedFeeType,
        fixed_amount: Decimal | None,
        percentage_rate: Decimal | None,
        min_fee: Decimal | None,
        tier_threshold: Decimal | None,
        tier_below_fee: Decimal | None,
        tier_above_fee: Decimal | None,
        is_promotional: bool,
        promo_start_date: datetime | None,
        promo_end_date: datetime | None,
    ) -> tuple[datetime | None, datetime | None]:
        start_utc = _ensure_utc(promo_start_date) if promo_start_date is not None else None
        end_utc = _ensure_utc(promo_end_date) if promo_end_date is not None else None
        if start_utc is not None and end_utc is not None and start_utc > end_utc:
            raise FeeConfigurationError(
                "promo_start_date must not be after promo_end_date."
            )
        if not is_promotional and (start_utc is not None or end_utc is not None):
            # Allow dates only when promotional or keep validation explicit; still check ordering above.
            pass
        spec = FeeRuleSpec(
            rule_id=rule_id,
            strategy_type=FeeStrategyType(fee_type),
            fixed_amount=fixed_amount,
            percentage_rate=percentage_rate,
            min_fee=min_fee,
            tier_threshold=tier_threshold,
            tier_below_fee=tier_below_fee,
            tier_above_fee=tier_above_fee,
            is_promotional=is_promotional,
            promo_start_date=start_utc,
            promo_end_date=end_utc,
        )
        strategy = self._strategies.get(FeeStrategyType(fee_type))
        strategy.calculate(
            Money.from_value(Decimal("100.00")),
            spec,
            quoted_at=datetime.now(UTC),
        )
        return start_utc, end_utc

    async def _record_audit(
        self,
        *,
        actor: FeeAdminActor,
        action: str,
        entity_id: str,
        details: str,
    ) -> None:
        if self._audit is None:
            return
        await self._audit.record(
            actor_id=actor.user_id,
            actor_role=actor.role.strip().upper(),
            action=action,
            entity_name="fee_rule",
            entity_id=entity_id,
            change_details=details,
            ip_address=actor.ip_address,
        )

    async def list_fee_rules(
        self,
        *,
        actor: FeeAdminActor,
        biller_code: str | None = None,
        status: str | None = None,
    ) -> list[FeeRuleResponse]:
        """List configured fee rules, optionally filtered by biller_code or status."""
        self._require_admin(actor)
        records = await self._repo.list_rules(biller_code=biller_code, status=status)
        return [_to_fee_rule_response(r) for r in records]

    async def create_fee_rule(
        self,
        request: FeeRuleCreateRequest,
        *,
        actor: FeeAdminActor,
    ) -> FeeRuleResponse:
        """Create a new fee rule or promotion and write an audit log entry."""
        self._require_admin(actor)
        biller_id, service_id, _, _ = await self._repo.resolve_scope_ids(
            biller_code=request.biller_code,
            service_code=request.service_code,
        )
        start_utc, end_utc = self._validate_rule_fields(
            rule_id="new-fee-rule",
            fee_type=request.fee_type,
            fixed_amount=request.fixed_amount,
            percentage_rate=request.percentage_rate,
            min_fee=request.min_fee,
            tier_threshold=request.tier_threshold,
            tier_below_fee=request.tier_below_fee,
            tier_above_fee=request.tier_above_fee,
            is_promotional=request.is_promotional,
            promo_start_date=request.promo_start_date,
            promo_end_date=request.promo_end_date,
        )
        created = await self._repo.create_rule(
            biller_id=biller_id,
            service_id=service_id,
            fee_type=request.fee_type,
            fixed_amount=request.fixed_amount,
            percentage_rate=request.percentage_rate,
            min_fee=request.min_fee,
            tier_threshold=request.tier_threshold,
            tier_below_fee=request.tier_below_fee,
            tier_above_fee=request.tier_above_fee,
            is_promotional=request.is_promotional,
            promo_start_date=start_utc,
            promo_end_date=end_utc,
            status=request.status,
        )
        await self._record_audit(
            actor=actor,
            action="fee_rule.created",
            entity_id=str(created.id),
            details=f"reason={request.reason.strip()} new=({_summarize_rule(created)})",
        )
        return _to_fee_rule_response(created)

    async def update_fee_rule(
        self,
        rule_id: int,
        request: FeeRuleUpdateRequest,
        *,
        actor: FeeAdminActor,
    ) -> FeeRuleResponse:
        """Update an existing fee rule or promotion without redeploying (FR-24)."""
        self._require_admin(actor)
        fields_set = request.model_fields_set - {"reason"}
        if not fields_set:
            raise FeeConfigurationError(
                "At least one fee rule field must be provided when updating."
            )
        existing = await self._repo.get_rule_by_id(rule_id)
        if existing is None:
            raise FeeRuleNotFoundError(f"Fee rule {rule_id} was not found.")

        next_fee_type: PersistedFeeType = (
            request.fee_type if "fee_type" in fields_set and request.fee_type is not None else existing.fee_type  # type: ignore[assignment]
        )
        next_fixed = (
            request.fixed_amount if "fixed_amount" in fields_set else existing.fixed_amount
        )
        next_rate = (
            request.percentage_rate
            if "percentage_rate" in fields_set
            else existing.percentage_rate
        )
        next_min = request.min_fee if "min_fee" in fields_set else existing.min_fee
        next_threshold = (
            request.tier_threshold
            if "tier_threshold" in fields_set
            else existing.tier_threshold
        )
        next_below = (
            request.tier_below_fee
            if "tier_below_fee" in fields_set
            else existing.tier_below_fee
        )
        next_above = (
            request.tier_above_fee
            if "tier_above_fee" in fields_set
            else existing.tier_above_fee
        )
        next_promo = (
            bool(request.is_promotional)
            if "is_promotional" in fields_set and request.is_promotional is not None
            else existing.is_promotional
        )
        next_start = (
            request.promo_start_date
            if "promo_start_date" in fields_set
            else existing.promo_start_date
        )
        next_end = (
            request.promo_end_date
            if "promo_end_date" in fields_set
            else existing.promo_end_date
        )
        next_status = (
            request.status
            if "status" in fields_set and request.status is not None
            else existing.status
        )

        start_utc, end_utc = self._validate_rule_fields(
            rule_id=f"fee-rule-{rule_id}",
            fee_type=next_fee_type,
            fixed_amount=next_fixed,
            percentage_rate=next_rate,
            min_fee=next_min,
            tier_threshold=next_threshold,
            tier_below_fee=next_below,
            tier_above_fee=next_above,
            is_promotional=next_promo,
            promo_start_date=next_start,
            promo_end_date=next_end,
        )
        updated = await self._repo.update_rule(
            rule_id,
            fee_type=next_fee_type,
            fixed_amount=next_fixed,
            percentage_rate=next_rate,
            min_fee=next_min,
            tier_threshold=next_threshold,
            tier_below_fee=next_below,
            tier_above_fee=next_above,
            is_promotional=next_promo,
            promo_start_date=start_utc,
            promo_end_date=end_utc,
            status=next_status,
        )
        await self._record_audit(
            actor=actor,
            action="fee_rule.updated",
            entity_id=str(updated.id),
            details=(
                f"reason={request.reason.strip()} "
                f"old=({_summarize_rule(existing)}) "
                f"new=({_summarize_rule(updated)})"
            ),
        )
        return _to_fee_rule_response(updated)
