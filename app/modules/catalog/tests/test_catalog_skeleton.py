# Owner: P3 | catalog skeleton tests
"""Focused unit tests for the Day 2 Catalog module skeleton."""

from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.money import Money
from app.modules.catalog import (
    BillerDisabledError,
    BillerEntity,
    BillerNotFoundError,
    BillerServiceEntity,
    CatalogQueryPort,
    CatalogRepositoryProtocol,
    CatalogService,
    ServiceInputValidationError,
    router,
)
from app.modules.catalog.router import get_catalog_service
from app.modules.catalog.schemas import (
    BillerProtocol,
    BillerStatus,
    RequiredFieldSpec,
    ServiceStatus,
)


class _InMemoryCatalogRepository:
    """In-memory test double implementing CatalogRepositoryProtocol."""

    def __init__(self, billers: list[BillerEntity]) -> None:
        self._billers = {biller.biller_code: biller for biller in billers}

    async def list_active_billers(
        self,
        *,
        category: str | None = None,
    ) -> list[BillerEntity]:
        results = [b for b in self._billers.values() if b.is_active]
        if category:
            results = [b for b in results if b.category.upper() == category.upper()]
        return results

    async def get_biller_by_code(self, biller_code: str) -> BillerEntity | None:
        return self._billers.get(biller_code.strip().upper())

    async def get_service_by_code(
        self,
        biller_code: str,
        service_code: str,
    ) -> tuple[BillerEntity, BillerServiceEntity] | None:
        biller = await self.get_biller_by_code(biller_code)
        if biller is None:
            return None
        target = service_code.strip().upper()
        for svc in biller.services:
            if svc.service_code.upper() == target:
                return biller, svc
        return None


def _sample_billers() -> list[BillerEntity]:
    meter_spec = (
        RequiredFieldSpec(
            field_key="meter_number",
            label="Meter Number",
            input_type="NUMERIC",
            regex_pattern=r"^\d{10}$",
        ),
    )
    active_elec = BillerEntity(
        id=1,
        biller_code="ELECTROCO",
        name="ElectroCo",
        category="ELECTRICITY",
        protocol=BillerProtocol.REST_JSON,
        status=BillerStatus.ACTIVE,
        services=(
            BillerServiceEntity(
                id=10,
                biller_code="ELECTROCO",
                service_code="POSTPAID_ELECTRICITY",
                service_name="Electricity Bill",
                min_amount=Money(Decimal("5.00")),
                max_amount=Money(Decimal("10000.00")),
                required_fields_spec=meter_spec,
                status=ServiceStatus.ACTIVE,
            ),
            BillerServiceEntity(
                id=11,
                biller_code="ELECTROCO",
                service_code="LEGACY_METER",
                service_name="Legacy Electricity",
                min_amount=Money(Decimal("5.00")),
                max_amount=Money(Decimal("1000.00")),
                required_fields_spec=meter_spec,
                status=ServiceStatus.DISABLED,
            ),
        ),
    )
    disabled_water = BillerEntity(
        id=2,
        biller_code="AQUACO",
        name="AquaCo",
        category="WATER",
        protocol=BillerProtocol.SOAP_XML,
        status=BillerStatus.DISABLED,
        services=(
            BillerServiceEntity(
                id=12,
                biller_code="AQUACO",
                service_code="WATER_BILL",
                service_name="Water Bill",
                min_amount=Money(Decimal("5.00")),
                max_amount=Money(Decimal("5000.00")),
                required_fields_spec=meter_spec,
                status=ServiceStatus.ACTIVE,
            ),
        ),
    )
    return [active_elec, disabled_water]


def test_catalog_service_satisfies_contract_and_filters_disabled() -> None:
    repo = _InMemoryCatalogRepository(_sample_billers())
    service = CatalogService(repo)
    assert isinstance(repo, CatalogRepositoryProtocol)
    assert isinstance(service, CatalogQueryPort)

    summaries = asyncio.run(service.list_active_billers())
    assert len(summaries) == 1
    assert summaries[0].biller.biller_code == "ELECTROCO"
    assert [svc.service_code for svc in summaries[0].services] == [
        "POSTPAID_ELECTRICITY"
    ]

    assert asyncio.run(service.list_active_billers(category="WATER")) == []


def test_catalog_service_get_active_service_and_input_validation() -> None:
    service = CatalogService(_InMemoryCatalogRepository(_sample_billers()))

    svc = asyncio.run(
        service.get_active_service("electroco", "postpaid_electricity")
    )
    assert svc.service_code == "POSTPAID_ELECTRICITY"
    assert svc.min_amount == Decimal("5.00")

    with pytest.raises(BillerNotFoundError):
        asyncio.run(service.get_active_service("UNKNOWN", "POSTPAID_ELECTRICITY"))

    with pytest.raises(BillerDisabledError):
        asyncio.run(service.get_active_service("AQUACO", "WATER_BILL"))

    with pytest.raises(BillerDisabledError):
        asyncio.run(service.get_active_service("ELECTROCO", "LEGACY_METER"))

    asyncio.run(
        service.validate_service_inputs(
            "ELECTROCO", "POSTPAID_ELECTRICITY", "1234567890"
        )
    )
    with pytest.raises(ServiceInputValidationError):
        asyncio.run(
            service.validate_service_inputs("ELECTROCO", "POSTPAID_ELECTRICITY", "abc")
        )


def test_catalog_router_skeleton_lists_active_billers() -> None:
    fake_service = CatalogService(_InMemoryCatalogRepository(_sample_billers()))

    test_app = FastAPI()
    test_app.include_router(router)
    test_app.dependency_overrides[get_catalog_service] = lambda: fake_service

    client = TestClient(test_app)
    response = client.get("/api/v1/billers")
    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["biller"]["biller_code"] == "ELECTROCO"
