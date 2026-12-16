# Owner: P3 | default catalog and fee seed tests
"""Unit tests for the idempotent default catalog/fee seeder."""

from __future__ import annotations

import asyncio
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.modules.catalog.schemas import (
    BillerProtocol,
    BillerStatus,
    RequiredFieldSpec,
    ServiceStatus,
)
from app.modules.catalog.seed import (
    DEFAULT_BILLERS,
    DEFAULT_FEE_RULES,
    DEFAULT_SERVICES,
    seed_default_catalog,
)
from app.modules.fees.contracts import FeeStrategyType


class _FakeSeedStore:
    """In-memory CatalogSeedStore double used to prove seed behaviour."""

    def __init__(self) -> None:
        self.billers: dict[int, dict[str, Any]] = {}
        self.services: dict[int, dict[str, Any]] = {}
        self.fee_rules: list[dict[str, Any]] = []
        self._next_biller_id = 1
        self._next_service_id = 1
        self._next_fee_id = 1

    async def find_biller_id(self, biller_code: str) -> int | None:
        code = biller_code.strip().upper()
        for biller_id, row in self.billers.items():
            if row["biller_code"] == code:
                return biller_id
        return None

    async def find_biller_id_by_category(self, category: str) -> int | None:
        target = category.strip().upper()
        for biller_id, row in self.billers.items():
            if row["category"] == target:
                return biller_id
        return None

    async def add_biller(
        self,
        *,
        biller_code: str,
        name: str,
        category: str,
        protocol: BillerProtocol,
        status: BillerStatus,
    ) -> int:
        biller_id = self._next_biller_id
        self._next_biller_id += 1
        self.billers[biller_id] = {
            "biller_code": biller_code,
            "name": name,
            "category": category,
            "protocol": protocol,
            "status": status,
        }
        return biller_id

    async def find_service_id(
        self,
        *,
        biller_id: int,
        service_code: str,
    ) -> int | None:
        code = service_code.strip().upper()
        for service_id, row in self.services.items():
            if row["biller_id"] == biller_id and row["service_code"] == code:
                return service_id
        return None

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
        service_id = self._next_service_id
        self._next_service_id += 1
        self.services[service_id] = {
            "biller_id": biller_id,
            "service_code": service_code,
            "service_name": service_name,
            "min_amount": min_amount,
            "max_amount": max_amount,
            "required_fields_spec": required_fields_spec,
            "status": status,
        }
        return service_id

    async def has_fee_rule(
        self,
        *,
        biller_id: int,
        service_id: int | None,
    ) -> bool:
        return any(
            row["biller_id"] == biller_id and row["service_id"] == service_id
            for row in self.fee_rules
        )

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
        status: str = "ACTIVE",
        is_promotional: bool = False,
        promo_start_date: datetime | None = None,
        promo_end_date: datetime | None = None,
    ) -> int:
        fee_id = self._next_fee_id
        self._next_fee_id += 1
        self.fee_rules.append(
            {
                "id": fee_id,
                "biller_id": biller_id,
                "service_id": service_id,
                "strategy_type": strategy_type,
                "fixed_amount": fixed_amount,
                "percentage_rate": percentage_rate,
                "min_fee": min_fee,
                "tier_threshold": tier_threshold,
                "tier_below_fee": tier_below_fee,
                "tier_above_fee": tier_above_fee,
                "status": status,
                "is_promotional": is_promotional,
                "promo_start_date": promo_start_date,
                "promo_end_date": promo_end_date,
            }
        )
        return fee_id


def _biller_by_code(store: _FakeSeedStore, code: str) -> dict[str, Any]:
    for row in store.billers.values():
        if row["biller_code"] == code:
            return row
    raise AssertionError(f"Biller {code!r} not found")


def _fee_for_biller(
    store: _FakeSeedStore,
    biller_code: str,
) -> dict[str, Any]:
    for row in store.fee_rules:
        if row["biller_id"] == biller_id_for(store, biller_code):
            return row
    raise AssertionError(f"Fee rule for {biller_code!r} not found")


def biller_id_for(store: _FakeSeedStore, biller_code: str) -> int:
    for biller_id, row in store.billers.items():
        if row["biller_code"] == biller_code:
            return biller_id
    raise AssertionError(f"Biller {biller_code!r} not found")


def test_default_seed_creates_billers_services_and_fee_rules() -> None:
    store = _FakeSeedStore()
    outcome = asyncio.run(seed_default_catalog(store))

    assert outcome.created_billers == ["ELECTROCO", "AQUACO", "TOPUPNET"]
    assert outcome.created_services == [
        "ELECTROCO/POSTPAID_ELECTRICITY",
        "AQUACO/WATER_BILL",
        "TOPUPNET/PREPAID_TOPUP",
    ]
    assert outcome.created_fee_rules == [
        "ELECTROCO:ELECTRICITY:FIXED",
        "AQUACO:WATER:FIXED",
        "TOPUPNET:MOBILE:PERCENTAGE",
    ]
    assert outcome.skipped_fee_rules == [
        "INTERNET:TIERED (no biller with category INTERNET)"
    ]

    assert len(store.billers) == 3
    electro = _biller_by_code(store, "ELECTROCO")
    assert electro["name"] == "ElectroCo"
    assert electro["category"] == "ELECTRICITY"
    assert electro["protocol"] is BillerProtocol.REST_JSON
    assert electro["status"] is BillerStatus.ACTIVE

    aqua = _biller_by_code(store, "AQUACO")
    assert aqua["category"] == "WATER"
    assert aqua["protocol"] is BillerProtocol.SOAP_XML

    topup = _biller_by_code(store, "TOPUPNET")
    assert topup["category"] == "MOBILE"
    assert topup["protocol"] is BillerProtocol.REST_ASYNC

    assert len(store.services) == 3
    for service in store.services.values():
        assert service["min_amount"] == Decimal("5.00")
        assert service["max_amount"] == Decimal("10000.00")
        assert len(service["required_fields_spec"]) == 1
        assert service["status"] is ServiceStatus.ACTIVE

    electricity_fee = _fee_for_biller(store, "ELECTROCO")
    assert electricity_fee["strategy_type"] is FeeStrategyType.FIXED
    assert electricity_fee["fixed_amount"] == Decimal("2.50")

    water_fee = _fee_for_biller(store, "AQUACO")
    assert water_fee["strategy_type"] is FeeStrategyType.FIXED
    assert water_fee["fixed_amount"] == Decimal("2.50")

    mobile_fee = _fee_for_biller(store, "TOPUPNET")
    assert mobile_fee["strategy_type"] is FeeStrategyType.PERCENTAGE
    assert mobile_fee["percentage_rate"] == Decimal("0.0150")
    assert mobile_fee["min_fee"] == Decimal("1.00")


def test_repeated_seed_run_creates_no_duplicates() -> None:
    store = _FakeSeedStore()

    first = asyncio.run(seed_default_catalog(store))
    counts_after_first = (
        len(store.billers),
        len(store.services),
        len(store.fee_rules),
    )
    second = asyncio.run(seed_default_catalog(store))

    assert first.created_count == 9
    assert second.created_billers == []
    assert second.created_services == []
    assert second.created_fee_rules == []
    assert second.existing_billers == ["ELECTROCO", "AQUACO", "TOPUPNET"]
    assert second.existing_services == [
        "ELECTROCO/POSTPAID_ELECTRICITY",
        "AQUACO/WATER_BILL",
        "TOPUPNET/PREPAID_TOPUP",
    ]
    assert second.existing_fee_rules == [
        "ELECTROCO:ELECTRICITY:FIXED",
        "AQUACO:WATER:FIXED",
        "TOPUPNET:MOBILE:PERCENTAGE",
    ]
    assert (
        len(store.billers),
        len(store.services),
        len(store.fee_rules),
    ) == counts_after_first
    assert second.created_count == 0


def test_seed_does_not_overwrite_admin_managed_configuration() -> None:
    store = _FakeSeedStore()
    electro_id = asyncio.run(
        store.add_biller(
            biller_code="ELECTROCO",
            name="Admin Renamed ElectroCo",
            category="ELECTRICITY",
            protocol=BillerProtocol.REST_JSON,
            status=BillerStatus.DISABLED,
        )
    )
    service_id = asyncio.run(
        store.add_service(
            biller_id=electro_id,
            service_code="POSTPAID_ELECTRICITY",
            service_name="Admin Electricity Service",
            min_amount=Decimal("10.00"),
            max_amount=Decimal("500.00"),
            required_fields_spec=(DEFAULT_SERVICES[0].required_fields_spec[0],),
            status=ServiceStatus.DISABLED,
        )
    )
    asyncio.run(
        store.add_fee_rule(
            biller_id=electro_id,
            service_id=None,
            strategy_type=FeeStrategyType.FIXED,
            fixed_amount=Decimal("9.99"),
            percentage_rate=None,
            min_fee=None,
            tier_threshold=None,
            tier_below_fee=None,
            tier_above_fee=None,
        )
    )

    asyncio.run(seed_default_catalog(store))

    electro = _biller_by_code(store, "ELECTROCO")
    assert electro["name"] == "Admin Renamed ElectroCo"
    assert electro["status"] is BillerStatus.DISABLED
    assert store.services[service_id]["service_name"] == "Admin Electricity Service"
    assert store.services[service_id]["status"] is ServiceStatus.DISABLED
    electro_fees = [
        row for row in store.fee_rules if row["biller_id"] == electro_id
    ]
    assert len(electro_fees) == 1
    assert electro_fees[0]["fixed_amount"] == Decimal("9.99")


def test_internet_tiered_rule_is_seeded_only_when_an_internet_biller_exists() -> None:
    store = _FakeSeedStore()
    asyncio.run(
        store.add_biller(
            biller_code="NETCO",
            name="NetCo",
            category="INTERNET",
            protocol=BillerProtocol.BATCH_CSV,
            status=BillerStatus.ACTIVE,
        )
    )

    outcome = asyncio.run(seed_default_catalog(store))

    assert "INTERNET:TIERED" in outcome.created_fee_rules
    assert all("INTERNET" not in item for item in outcome.skipped_fee_rules)
    netco_id = biller_id_for(store, "NETCO")
    internet_fees = [
        row
        for row in store.fee_rules
        if row["biller_id"] == netco_id and row["service_id"] is None
    ]
    assert len(internet_fees) == 1
    rule = internet_fees[0]
    assert rule["strategy_type"] is FeeStrategyType.TIERED
    assert rule["tier_threshold"] == Decimal("200.00")
    assert rule["tier_below_fee"] == Decimal("2.00")
    assert rule["tier_above_fee"] == Decimal("4.00")

    second = asyncio.run(seed_default_catalog(store))
    assert second.created_fee_rules == []
    assert len(
        [
            row
            for row in store.fee_rules
            if row["biller_id"] == netco_id and row["service_id"] is None
        ]
    ) == 1


def test_seed_constants_use_decimal_not_float() -> None:
    for service in DEFAULT_SERVICES:
        assert isinstance(service.min_amount, Decimal)
        assert isinstance(service.max_amount, Decimal)
    for rule in DEFAULT_FEE_RULES:
        for value in (
            rule.fixed_amount,
            rule.percentage_rate,
            rule.min_fee,
            rule.tier_threshold,
            rule.tier_below_fee,
            rule.tier_above_fee,
        ):
            assert value is None or isinstance(value, Decimal)
    assert all(
        isinstance(service.min_amount, Decimal) for service in DEFAULT_SERVICES
    )
    assert {biller.biller_code for biller in DEFAULT_BILLERS} == {
        "ELECTROCO",
        "AQUACO",
        "TOPUPNET",
    }
