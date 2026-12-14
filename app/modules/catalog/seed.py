# Owner: P3 | default catalog and fee seed data
"""Idempotent default biller, service, and fee-rule seeding for PayLink.

Seed data is deliberately kept outside Alembic migrations: migrations own the
schema, while reference/configuration rows are environment data that operators
must be able to re-run safely. The orchestration below only creates rows that
are missing; it never updates an existing biller, service, or fee rule.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Protocol, runtime_checkable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.catalog.domain import serialize_required_fields_spec
from app.modules.catalog.models import BillerModel, BillerServiceModel
from app.modules.catalog.schemas import (
    BillerProtocol,
    BillerStatus,
    RequiredFieldSpec,
    ServiceStatus,
)
from app.modules.fees.contracts import FeeStrategyType
from app.modules.fees.models import FeeRuleModel

ACTIVE = "ACTIVE"


@dataclass(frozen=True, slots=True)
class SeedBiller:
    """Declarative default biller definition."""

    biller_code: str
    name: str
    category: str
    protocol: BillerProtocol


@dataclass(frozen=True, slots=True)
class SeedService:
    """Declarative default biller-service definition."""

    biller_code: str
    service_code: str
    service_name: str
    min_amount: Decimal
    max_amount: Decimal
    required_fields_spec: tuple[RequiredFieldSpec, ...]


@dataclass(frozen=True, slots=True)
class SeedFeeRule:
    """Declarative default fee rule definition.

    ``biller_code`` scopes a rule to one biller. ``category`` is used only when
    no biller code is available (for example the Internet tiered default, which
    is attached to the first existing Internet-category biller if one exists).
    A ``service_code`` narrows the rule to one service under that biller.
    """

    strategy_type: FeeStrategyType
    biller_code: str | None = None
    category: str | None = None
    service_code: str | None = None
    fixed_amount: Decimal | None = None
    percentage_rate: Decimal | None = None
    min_fee: Decimal | None = None
    tier_threshold: Decimal | None = None
    tier_below_fee: Decimal | None = None
    tier_above_fee: Decimal | None = None


@dataclass(slots=True)
class SeedOutcome:
    """Result of one idempotent seed run."""

    created_billers: list[str] = field(default_factory=list)
    existing_billers: list[str] = field(default_factory=list)
    created_services: list[str] = field(default_factory=list)
    existing_services: list[str] = field(default_factory=list)
    created_fee_rules: list[str] = field(default_factory=list)
    existing_fee_rules: list[str] = field(default_factory=list)
    skipped_fee_rules: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def created_count(self) -> int:
        """Return the total number of rows created by this run."""
        return (
            len(self.created_billers)
            + len(self.created_services)
            + len(self.created_fee_rules)
        )


@runtime_checkable
class CatalogSeedStore(Protocol):
    """Minimal persistence port used by the idempotent seeder."""

    async def find_biller_id(self, biller_code: str) -> int | None:
        """Return the biller id for a normalized code, if present."""
        ...

    async def find_biller_id_by_category(self, category: str) -> int | None:
        """Return the first biller id in a category, if present."""
        ...

    async def add_biller(
        self,
        *,
        biller_code: str,
        name: str,
        category: str,
        protocol: BillerProtocol,
        status: BillerStatus,
    ) -> int:
        """Persist a biller and return its generated id."""
        ...

    async def find_service_id(
        self,
        *,
        biller_id: int,
        service_code: str,
    ) -> int | None:
        """Return a service id under a biller, if present."""
        ...

    async def add_service(
        self,
        *,
        biller_id: int,
        service_code: str,
        service_name: str,
        min_amount: Decimal,
        max_amount: Decimal,
        required_fields_spec: tuple[RequiredFieldSpec, ...],
        status: ServiceStatus,
    ) -> int:
        """Persist a biller service and return its generated id."""
        ...

    async def has_fee_rule(
        self,
        *,
        biller_id: int,
        service_id: int | None,
    ) -> bool:
        """Return True when any fee rule already exists for the exact scope."""
        ...

    async def add_fee_rule(
        self,
        *,
        biller_id: int,
        service_id: int | None,
        strategy_type: FeeStrategyType,
        fixed_amount: Decimal | None,
        percentage_rate: Decimal | None,
        min_fee: Decimal | None,
        tier_threshold: Decimal | None,
        tier_below_fee: Decimal | None,
        tier_above_fee: Decimal | None,
        status: str = ACTIVE,
        is_promotional: bool = False,
        promo_start_date: datetime | None = None,
        promo_end_date: datetime | None = None,
    ) -> int:
        """Persist a fee rule and return its generated id."""
        ...


ELECTRICITY_METER_FIELD = RequiredFieldSpec(
    field_key="meter_number",
    label="Electricity Meter Number",
    input_type="NUMERIC",
    regex_pattern=r"^\d{8,12}$",
    helper_text="Enter the meter number printed on your ElectroCo bill.",
)

WATER_METER_FIELD = RequiredFieldSpec(
    field_key="water_account_number",
    label="Water Account Number",
    input_type="NUMERIC",
    regex_pattern=r"^\d{8,12}$",
    helper_text="Enter the account number printed on your AquaCo water bill.",
)

MOBILE_NUMBER_FIELD = RequiredFieldSpec(
    field_key="mobile_number",
    label="Mobile Number",
    input_type="TEXT",
    regex_pattern=r"^01[0125]\d{8}$",
    helper_text="Enter the 11-digit Egyptian mobile number (e.g. 01012345678).",
)

DEFAULT_BILLERS: tuple[SeedBiller, ...] = (
    SeedBiller(
        biller_code="ELECTROCO",
        name="ElectroCo",
        category="ELECTRICITY",
        protocol=BillerProtocol.REST_JSON,
    ),
    SeedBiller(
        biller_code="AQUACO",
        name="AquaCo",
        category="WATER",
        protocol=BillerProtocol.SOAP_XML,
    ),
    SeedBiller(
        biller_code="TOPUPNET",
        name="TopUpNet",
        category="MOBILE",
        protocol=BillerProtocol.REST_ASYNC,
    ),
)

DEFAULT_SERVICES: tuple[SeedService, ...] = (
    SeedService(
        biller_code="ELECTROCO",
        service_code="POSTPAID_ELECTRICITY",
        service_name="Postpaid Electricity",
        min_amount=Decimal("5.00"),
        max_amount=Decimal("10000.00"),
        required_fields_spec=(ELECTRICITY_METER_FIELD,),
    ),
    SeedService(
        biller_code="AQUACO",
        service_code="WATER_BILL",
        service_name="Water Bill",
        min_amount=Decimal("5.00"),
        max_amount=Decimal("10000.00"),
        required_fields_spec=(WATER_METER_FIELD,),
    ),
    SeedService(
        biller_code="TOPUPNET",
        service_code="PREPAID_TOPUP",
        service_name="Prepaid Mobile Top-Up",
        min_amount=Decimal("5.00"),
        max_amount=Decimal("10000.00"),
        required_fields_spec=(MOBILE_NUMBER_FIELD,),
    ),
)

DEFAULT_FEE_RULES: tuple[SeedFeeRule, ...] = (
    SeedFeeRule(
        biller_code="ELECTROCO",
        category="ELECTRICITY",
        strategy_type=FeeStrategyType.FIXED,
        fixed_amount=Decimal("2.50"),
    ),
    SeedFeeRule(
        biller_code="AQUACO",
        category="WATER",
        strategy_type=FeeStrategyType.FIXED,
        fixed_amount=Decimal("2.50"),
    ),
    SeedFeeRule(
        biller_code="TOPUPNET",
        category="MOBILE",
        strategy_type=FeeStrategyType.PERCENTAGE,
        percentage_rate=Decimal("0.0150"),
        min_fee=Decimal("1.00"),
    ),
    # Internet is not represented by a seeded biller today. The rule is applied
    # only when an INTERNET-category biller exists, so it never becomes a global
    # fallback that would charge other categories an Internet fee.
    SeedFeeRule(
        category="INTERNET",
        strategy_type=FeeStrategyType.TIERED,
        tier_threshold=Decimal("200.00"),
        tier_below_fee=Decimal("2.00"),
        tier_above_fee=Decimal("4.00"),
    ),
)


def _normalize(value: str) -> str:
    return value.strip().upper()


def _fee_rule_label(rule: SeedFeeRule) -> str:
    if rule.biller_code is not None and rule.category is not None:
        scope = f"{rule.biller_code}:{rule.category}"
    else:
        scope = rule.biller_code or rule.category or "GLOBAL"
    service = f"/{rule.service_code}" if rule.service_code else ""
    return f"{scope}{service}:{rule.strategy_type.value}"


async def _resolve_fee_biller_id(
    store: CatalogSeedStore,
    rule: SeedFeeRule,
    seeded_billers: dict[str, int],
) -> int | None:
    if rule.biller_code is not None:
        code = _normalize(rule.biller_code)
        if code in seeded_billers:
            return seeded_billers[code]
        return await store.find_biller_id(code)
    if rule.category is not None:
        return await store.find_biller_id_by_category(_normalize(rule.category))
    return None


async def seed_default_catalog(store: CatalogSeedStore) -> SeedOutcome:
    """Create missing default billers, services, and fee rules.

    The operation is idempotent and additive: existing rows are never updated,
    re-activated, or deleted, so admin-managed configuration wins. Callers own
    the surrounding transaction and should commit after a successful run.
    """
    outcome = SeedOutcome()
    biller_ids: dict[str, int] = {}
    service_ids: dict[tuple[str, str], int] = {}

    for biller in DEFAULT_BILLERS:
        code = _normalize(biller.biller_code)
        existing = await store.find_biller_id(code)
        if existing is not None:
            biller_ids[code] = existing
            outcome.existing_billers.append(code)
            continue
        biller_ids[code] = await store.add_biller(
            biller_code=code,
            name=biller.name,
            category=_normalize(biller.category),
            protocol=biller.protocol,
            status=BillerStatus.ACTIVE,
        )
        outcome.created_billers.append(code)

    for service in DEFAULT_SERVICES:
        biller_code = _normalize(service.biller_code)
        service_code = _normalize(service.service_code)
        label = f"{biller_code}/{service_code}"
        biller_id = biller_ids.get(biller_code)
        if biller_id is None:
            outcome.notes.append(f"Skipped service {label}: biller is missing.")
            continue
        existing = await store.find_service_id(
            biller_id=biller_id,
            service_code=service_code,
        )
        if existing is not None:
            service_ids[(biller_code, service_code)] = existing
            outcome.existing_services.append(label)
            continue
        service_ids[(biller_code, service_code)] = await store.add_service(
            biller_id=biller_id,
            service_code=service_code,
            service_name=service.service_name,
            min_amount=service.min_amount,
            max_amount=service.max_amount,
            required_fields_spec=service.required_fields_spec,
            status=ServiceStatus.ACTIVE,
        )
        outcome.created_services.append(label)

    for rule in DEFAULT_FEE_RULES:
        label = _fee_rule_label(rule)
        biller_id = await _resolve_fee_biller_id(store, rule, biller_ids)
        if biller_id is None:
            reason = (
                f"no biller with category {rule.category}"
                if rule.category is not None
                else "no target biller"
            )
            outcome.skipped_fee_rules.append(f"{label} ({reason})")
            outcome.notes.append(
                f"Skipped fee rule {label}: {reason}. Create the biller first, "
                "then re-run the seed command."
            )
            continue

        service_id: int | None = None
        if rule.service_code is not None:
            biller_code = rule.biller_code or ""
            service_code = _normalize(rule.service_code)
            service_id = service_ids.get(
                (_normalize(biller_code), service_code)
            ) or await store.find_service_id(
                biller_id=biller_id,
                service_code=service_code,
            )
            if service_id is None:
                outcome.skipped_fee_rules.append(f"{label} (service is missing)")
                continue

        if await store.has_fee_rule(biller_id=biller_id, service_id=service_id):
            outcome.existing_fee_rules.append(label)
            continue

        await store.add_fee_rule(
            biller_id=biller_id,
            service_id=service_id,
            strategy_type=rule.strategy_type,
            fixed_amount=rule.fixed_amount,
            percentage_rate=rule.percentage_rate,
            min_fee=rule.min_fee,
            tier_threshold=rule.tier_threshold,
            tier_below_fee=rule.tier_below_fee,
            tier_above_fee=rule.tier_above_fee,
        )
        outcome.created_fee_rules.append(label)

    return outcome


class SqlAlchemyCatalogSeedStore:
    """Async SQLAlchemy implementation of :class:`CatalogSeedStore`."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def find_biller_id(self, biller_code: str) -> int | None:
        stmt = select(BillerModel.id).where(
            BillerModel.biller_code == _normalize(biller_code)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def find_biller_id_by_category(self, category: str) -> int | None:
        stmt = (
            select(BillerModel.id)
            .where(BillerModel.category == _normalize(category))
            .order_by(BillerModel.id)
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def add_biller(
        self,
        *,
        biller_code: str,
        name: str,
        category: str,
        protocol: BillerProtocol,
        status: BillerStatus,
    ) -> int:
        model = BillerModel(
            biller_code=_normalize(biller_code),
            name=name.strip(),
            category=_normalize(category),
            protocol=protocol.value,
            status=status.value,
        )
        self._session.add(model)
        await self._session.flush()
        return model.id

    async def find_service_id(
        self,
        *,
        biller_id: int,
        service_code: str,
    ) -> int | None:
        stmt = select(BillerServiceModel.id).where(
            BillerServiceModel.biller_id == biller_id,
            BillerServiceModel.service_code == _normalize(service_code),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def add_service(
        self,
        *,
        biller_id: int,
        service_code: str,
        service_name: str,
        min_amount: Decimal,
        max_amount: Decimal,
        required_fields_spec: tuple[RequiredFieldSpec, ...],
        status: ServiceStatus,
    ) -> int:
        model = BillerServiceModel(
            biller_id=biller_id,
            service_code=_normalize(service_code),
            service_name=service_name.strip(),
            min_amount=min_amount,
            max_amount=max_amount,
            required_fields_spec=serialize_required_fields_spec(
                required_fields_spec
            ),
            status=status.value,
        )
        self._session.add(model)
        await self._session.flush()
        return model.id

    async def has_fee_rule(
        self,
        *,
        biller_id: int,
        service_id: int | None,
    ) -> bool:
        conditions = [FeeRuleModel.biller_id == biller_id]
        if service_id is None:
            conditions.append(FeeRuleModel.service_id.is_(None))
        else:
            conditions.append(FeeRuleModel.service_id == service_id)
        stmt = select(FeeRuleModel.id).where(*conditions).limit(1)
        return (await self._session.execute(stmt)).scalar_one_or_none() is not None

    async def add_fee_rule(
        self,
        *,
        biller_id: int,
        service_id: int | None,
        strategy_type: FeeStrategyType,
        fixed_amount: Decimal | None,
        percentage_rate: Decimal | None,
        min_fee: Decimal | None,
        tier_threshold: Decimal | None,
        tier_below_fee: Decimal | None,
        tier_above_fee: Decimal | None,
        status: str = ACTIVE,
        is_promotional: bool = False,
        promo_start_date: datetime | None = None,
        promo_end_date: datetime | None = None,
    ) -> int:
        model = FeeRuleModel(
            biller_id=biller_id,
            service_id=service_id,
            fee_type=strategy_type.value,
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
        return model.id
