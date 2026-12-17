# Owner: P3 | catalog service and CRUD tests
"""Focused unit and router tests for Day 3 Catalog CRUD and validation."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Self

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.database import get_db_session
from app.core.errors import register_exception_handlers
from app.modules.audit.service import InMemoryAudit
from app.modules.catalog import (
    BillerDisabledError,
    BillerEntity,
    BillerNotFoundError,
    BillerServiceEntity,
    CatalogActor,
    CatalogAuthorizationError,
    CatalogQueryPort,
    CatalogService,
    CatalogValidationError,
    DuplicateBillerError,
    DuplicateServiceError,
    ServiceInputValidationError,
    ServiceNotFoundError,
    admin_router,
    router,
)
from app.modules.catalog.domain import normalize_code
from app.modules.catalog.router import get_catalog_service, require_admin_actor
from app.modules.catalog.schemas import (
    BillerCreateRequest,
    BillerProtocol,
    BillerServiceCreateRequest,
    BillerServiceUpdateRequest,
    BillerStatus,
    BillerUpdateRequest,
    RequiredFieldSpec,
    ServiceStatus,
)


class _InMemoryCatalogRepo:
    """In-memory test double implementing CatalogRepositoryProtocol with CRUD."""

    def __init__(self) -> None:
        self._billers: dict[str, BillerEntity] = {}
        self._next_biller_id = 1
        self._next_service_id = 1

    async def list_billers(
        self,
        *,
        category: str | None = None,
        active_only: bool = False,
    ) -> list[BillerEntity]:
        items = list(self._billers.values())
        if active_only:
            items = [b for b in items if b.is_active]
        if category and category.strip():
            target = normalize_code(category)
            items = [b for b in items if b.category == target]
        return sorted(items, key=lambda b: b.biller_code)

    async def list_active_billers(
        self,
        *,
        category: str | None = None,
    ) -> list[BillerEntity]:
        return await self.list_billers(category=category, active_only=True)

    async def get_biller_by_code(self, biller_code: str) -> BillerEntity | None:
        return self._billers.get(normalize_code(biller_code))

    async def get_service_by_code(
        self,
        biller_code: str,
        service_code: str,
    ) -> tuple[BillerEntity, BillerServiceEntity] | None:
        biller = await self.get_biller_by_code(biller_code)
        if biller is None:
            return None
        target = normalize_code(service_code)
        for svc in biller.services:
            if svc.service_code == target:
                return biller, svc
        return None

    async def create_biller(
        self,
        *,
        biller_code: str,
        name: str,
        category: str,
        protocol: BillerProtocol,
        status: BillerStatus,
    ) -> BillerEntity:
        code = normalize_code(biller_code)
        if code in self._billers:
            raise DuplicateBillerError(f"Biller {code!r} already exists.")
        entity = BillerEntity(
            id=self._next_biller_id,
            biller_code=code,
            name=name,
            category=normalize_code(category),
            protocol=protocol,
            status=status,
            services=(),
        )
        self._next_biller_id += 1
        self._billers[code] = entity
        return entity

    async def update_biller(
        self,
        biller_code: str,
        *,
        name: str | None = None,
        category: str | None = None,
        protocol: BillerProtocol | None = None,
        status: BillerStatus | None = None,
    ) -> BillerEntity:
        code = normalize_code(biller_code)
        existing = self._billers.get(code)
        if existing is None:
            raise BillerNotFoundError(f"Biller {code!r} was not found.")
        updated = BillerEntity(
            id=existing.id,
            biller_code=existing.biller_code,
            name=name if name is not None else existing.name,
            category=normalize_code(category) if category is not None else existing.category,
            protocol=protocol if protocol is not None else existing.protocol,
            status=status if status is not None else existing.status,
            services=existing.services,
        )
        self._billers[code] = updated
        return updated

    async def create_service(
        self,
        biller_code: str,
        *,
        service_code: str,
        service_name: str,
        min_amount: Decimal,
        max_amount: Decimal,
        required_fields_spec: tuple[RequiredFieldSpec, ...],
        status: ServiceStatus,
    ) -> BillerServiceEntity:
        from app.core.money import Money

        code = normalize_code(biller_code)
        biller = self._billers.get(code)
        if biller is None:
            raise BillerNotFoundError(f"Biller {code!r} was not found.")
        svc_code = normalize_code(service_code)
        if any(s.service_code == svc_code for s in biller.services):
            raise DuplicateServiceError(f"Service {svc_code!r} already exists.")
        entity = BillerServiceEntity(
            id=self._next_service_id,
            biller_code=code,
            service_code=svc_code,
            service_name=service_name,
            min_amount=Money(min_amount),
            max_amount=Money(max_amount),
            required_fields_spec=required_fields_spec,
            status=status,
        )
        self._next_service_id += 1
        self._billers[code] = BillerEntity(
            id=biller.id,
            biller_code=biller.biller_code,
            name=biller.name,
            category=biller.category,
            protocol=biller.protocol,
            status=biller.status,
            services=(*biller.services, entity),
        )
        return entity

    async def update_service(
        self,
        biller_code: str,
        service_code: str,
        *,
        service_name: str | None = None,
        min_amount: Decimal | None = None,
        max_amount: Decimal | None = None,
        required_fields_spec: tuple[RequiredFieldSpec, ...] | None = None,
        status: ServiceStatus | None = None,
    ) -> BillerServiceEntity:
        from app.core.money import Money

        code = normalize_code(biller_code)
        biller = self._billers.get(code)
        if biller is None:
            raise BillerNotFoundError(f"Biller {code!r} was not found.")
        svc_code = normalize_code(service_code)
        new_services: list[BillerServiceEntity] = []
        updated_target: BillerServiceEntity | None = None
        for svc in biller.services:
            if svc.service_code == svc_code:
                updated_target = BillerServiceEntity(
                    id=svc.id,
                    biller_code=svc.biller_code,
                    service_code=svc.service_code,
                    service_name=(
                        service_name if service_name is not None else svc.service_name
                    ),
                    min_amount=Money(min_amount) if min_amount is not None else svc.min_amount,
                    max_amount=Money(max_amount) if max_amount is not None else svc.max_amount,
                    required_fields_spec=(
                        required_fields_spec
                        if required_fields_spec is not None
                        else svc.required_fields_spec
                    ),
                    status=status if status is not None else svc.status,
                )
                new_services.append(updated_target)
            else:
                new_services.append(svc)
        if updated_target is None:
            raise ServiceNotFoundError(f"Service {svc_code!r} was not found.")
        self._billers[code] = BillerEntity(
            id=biller.id,
            biller_code=biller.biller_code,
            name=biller.name,
            category=biller.category,
            protocol=biller.protocol,
            status=biller.status,
            services=tuple(new_services),
        )
        return updated_target


def _admin() -> CatalogActor:
    return CatalogActor(user_id=1, role="ADMIN", ip_address="127.0.0.1")


def _field_spec(pattern: str = r"^\d{10}$") -> list[RequiredFieldSpec]:
    return [
        RequiredFieldSpec(
            field_key="meter_number",
            label="Meter Number",
            input_type="NUMERIC",
            regex_pattern=pattern,
        )
    ]


def test_catalog_create_retrieve_update_and_toggle_service_lifecycle() -> None:
    repo = _InMemoryCatalogRepo()
    audit = InMemoryAudit()
    service = CatalogService(repo, audit_port=audit)
    assert isinstance(service, CatalogQueryPort)

    async def _run() -> None:
        biller = await service.create_biller(
            BillerCreateRequest(
                biller_code="electroco",
                name="ElectroCo",
                category="electricity",
                protocol=BillerProtocol.REST_JSON,
                reason="Initial onboarding",
            ),
            actor=_admin(),
        )
        assert biller.biller_code == "ELECTROCO"
        assert biller.status is BillerStatus.ACTIVE

        svc = await service.create_service(
            "ELECTROCO",
            BillerServiceCreateRequest(
                service_code="postpaid_electricity",
                service_name="Electricity Monthly Bill",
                min_amount=Decimal("5.00"),
                max_amount=Decimal("5000.00"),
                required_fields_spec=_field_spec(),
                reason="Add electricity service",
            ),
            actor=_admin(),
        )
        assert svc.service_code == "POSTPAID_ELECTRICITY"

        fetched = await service.get_active_service("ELECTROCO", "POSTPAID_ELECTRICITY")
        assert fetched.service_name == "Electricity Monthly Bill"

        updated = await service.update_service(
            "ELECTROCO",
            "POSTPAID_ELECTRICITY",
            BillerServiceUpdateRequest(
                service_name="Postpaid Electricity v2",
                max_amount=Decimal("8000.00"),
                required_fields_spec=_field_spec(r"^\d{12}$"),
                reason="Raise limit and meter length",
            ),
            actor=_admin(),
        )
        assert updated.service_name == "Postpaid Electricity v2"
        assert updated.max_amount == Decimal("8000.00")

        await service.validate_service_inputs(
            "ELECTROCO", "POSTPAID_ELECTRICITY", "123456789012"
        )
        with pytest.raises(ServiceInputValidationError):
            await service.validate_service_inputs(
                "ELECTROCO", "POSTPAID_ELECTRICITY", "1234567890"
            )

        deactivated = await service.update_service(
            "ELECTROCO",
            "POSTPAID_ELECTRICITY",
            BillerServiceUpdateRequest(
                status=ServiceStatus.DISABLED,
                reason="Upstream maintenance",
            ),
            actor=_admin(),
        )
        assert deactivated.status is ServiceStatus.DISABLED
        active_catalog = await service.list_active_billers()
        assert active_catalog[0].services == []

        with pytest.raises(BillerDisabledError):
            await service.get_active_service("ELECTROCO", "POSTPAID_ELECTRICITY")

        reactivated = await service.update_service(
            "ELECTROCO",
            "POSTPAID_ELECTRICITY",
            BillerServiceUpdateRequest(
                status=ServiceStatus.ACTIVE,
                reason="Maintenance complete",
            ),
            actor=_admin(),
        )
        assert reactivated.status is ServiceStatus.ACTIVE
        assert len((await service.list_active_billers())[0].services) == 1

        await service.update_biller(
            "ELECTROCO",
            BillerUpdateRequest(status=BillerStatus.DISABLED, reason="Biller outage"),
            actor=_admin(),
        )
        assert await service.list_active_billers() == []

    asyncio.run(_run())
    assert len(audit.list_by_entity("biller", "ELECTROCO")) == 2
    assert (
        len(audit.list_by_entity("biller_service", "ELECTROCO:POSTPAID_ELECTRICITY"))
        == 4
    )


def test_catalog_rejects_invalid_bounds_bad_regex_duplicates_unknown_and_non_admin() -> None:
    service = CatalogService(_InMemoryCatalogRepo())

    async def _run() -> None:
        with pytest.raises(CatalogAuthorizationError):
            await service.create_biller(
                BillerCreateRequest(
                    biller_code="ELECTROCO",
                    name="ElectroCo",
                    category="ELECTRICITY",
                    protocol=BillerProtocol.REST_JSON,
                    reason="Unauthorized attempt",
                ),
                actor=CatalogActor(user_id=2, role="CUSTOMER"),
            )

        await service.create_biller(
            BillerCreateRequest(
                biller_code="ELECTROCO",
                name="ElectroCo",
                category="ELECTRICITY",
                protocol=BillerProtocol.REST_JSON,
                reason="Valid admin onboarding",
            ),
            actor=_admin(),
        )

        with pytest.raises(DuplicateBillerError):
            await service.create_biller(
                BillerCreateRequest(
                    biller_code="ELECTROCO",
                    name="Duplicate",
                    category="ELECTRICITY",
                    protocol=BillerProtocol.REST_JSON,
                    reason="Duplicate code",
                ),
                actor=_admin(),
            )

        with pytest.raises(CatalogValidationError):
            await service.create_service(
                "ELECTROCO",
                BillerServiceCreateRequest(
                    service_code="BAD_MIN",
                    service_name="Below Platform Min",
                    min_amount=Decimal("2.00"),
                    max_amount=Decimal("100.00"),
                    required_fields_spec=_field_spec(),
                    reason="Invalid min",
                ),
                actor=_admin(),
            )

        with pytest.raises(CatalogValidationError):
            await service.create_service(
                "ELECTROCO",
                BillerServiceCreateRequest(
                    service_code="BAD_MAX",
                    service_name="Above Platform Max",
                    min_amount=Decimal("10.00"),
                    max_amount=Decimal("15000.00"),
                    required_fields_spec=_field_spec(),
                    reason="Invalid max",
                ),
                actor=_admin(),
            )

        with pytest.raises(CatalogValidationError):
            await service.create_service(
                "ELECTROCO",
                BillerServiceCreateRequest(
                    service_code="BAD_REGEX",
                    service_name="Broken Regex",
                    min_amount=Decimal("10.00"),
                    max_amount=Decimal("100.00"),
                    required_fields_spec=_field_spec("[unclosed"),
                    reason="Invalid regex",
                ),
                actor=_admin(),
            )

        with pytest.raises(CatalogValidationError):
            await service.create_service(
                "ELECTROCO",
                BillerServiceCreateRequest(
                    service_code="DUP_FIELD",
                    service_name="Duplicate Field Keys",
                    min_amount=Decimal("10.00"),
                    max_amount=Decimal("100.00"),
                    required_fields_spec=_field_spec() + _field_spec(),
                    reason="Duplicate field keys",
                ),
                actor=_admin(),
            )

        await service.create_service(
            "ELECTROCO",
            BillerServiceCreateRequest(
                service_code="POSTPAID_ELECTRICITY",
                service_name="Electricity Bill",
                min_amount=Decimal("50.00"),
                max_amount=Decimal("500.00"),
                required_fields_spec=_field_spec(),
                reason="Valid service",
            ),
            actor=_admin(),
        )

        with pytest.raises(CatalogValidationError):
            await service.update_service(
                "ELECTROCO",
                "POSTPAID_ELECTRICITY",
                BillerServiceUpdateRequest(
                    min_amount=Decimal("600.00"),
                    reason="Min exceeds existing max",
                ),
                actor=_admin(),
            )

        with pytest.raises(ServiceNotFoundError):
            await service.get_active_service("ELECTROCO", "UNKNOWN_SERVICE")

        with pytest.raises(BillerNotFoundError):
            await service.get_biller("UNKNOWN_BILLER")

    asyncio.run(_run())


def test_catalog_rejects_unsupported_category_before_persistence() -> None:
    repo = _InMemoryCatalogRepo()
    service = CatalogService(repo)

    async def _run() -> None:
        with pytest.raises(CatalogValidationError) as create_error:
            await service.create_biller(
                BillerCreateRequest(
                    biller_code="TELCO",
                    name="Unsupported Category",
                    category="TELECOM",
                    protocol=BillerProtocol.REST_JSON,
                    reason="Invalid category",
                ),
                actor=_admin(),
            )
        assert "Unsupported biller category" in str(create_error.value)
        assert await repo.list_billers() == []

        await service.create_biller(
            BillerCreateRequest(
                biller_code="ELECTROCO",
                name="ElectroCo",
                category="ELECTRICITY",
                protocol=BillerProtocol.REST_JSON,
                reason="Valid onboarding",
            ),
            actor=_admin(),
        )

        with pytest.raises(CatalogValidationError):
            await service.update_biller(
                "ELECTROCO",
                BillerUpdateRequest(category="GAS", reason="Invalid category update"),
                actor=_admin(),
            )

        stored = await repo.get_biller_by_code("ELECTROCO")
        assert stored is not None
        assert stored.category == "ELECTRICITY"

    asyncio.run(_run())


class _NoopTransaction:
    """Async no-op transaction context for router tests without a database."""

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> bool:
        return False


class _NoopSession:
    """Session double exposing only the transaction boundary used by routers."""

    def begin(self) -> _NoopTransaction:
        return _NoopTransaction()


def test_catalog_admin_and_query_routers() -> None:
    svc = CatalogService(_InMemoryCatalogRepo())
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(router)
    app.include_router(admin_router)
    app.dependency_overrides[get_catalog_service] = lambda: svc
    app.dependency_overrides[get_db_session] = lambda: _NoopSession()

    client = TestClient(app)

    # Without a bearer token, the real admin dependency fails closed with 401
    denied = client.post(
        "/api/v1/admin/billers",
        json={
            "biller_code": "AQUACO",
            "name": "AquaCo",
            "category": "WATER",
            "protocol": "SOAP_XML",
            "reason": "No auth",
        },
    )
    assert denied.status_code == 401

    app.dependency_overrides[require_admin_actor] = _admin

    created_biller = client.post(
        "/api/v1/admin/billers",
        json={
            "biller_code": "AQUACO",
            "name": "AquaCo",
            "category": "WATER",
            "protocol": "SOAP_XML",
            "reason": "Onboard AquaCo",
        },
    )
    assert created_biller.status_code == 201
    assert created_biller.json()["biller_code"] == "AQUACO"

    created_svc = client.post(
        "/api/v1/admin/billers/AQUACO/services",
        json={
            "service_code": "WATER_BILL",
            "service_name": "Municipal Water",
            "min_amount": "5.00",
            "max_amount": "5000.00",
            "required_fields_spec": [
                {
                    "field_key": "account_number",
                    "label": "Water Account",
                    "input_type": "NUMERIC",
                }
            ],
            "reason": "Add water bill",
        },
    )
    assert created_svc.status_code == 201

    get_res = client.get("/api/v1/billers/AQUACO/services/WATER_BILL")
    assert get_res.status_code == 200
    assert get_res.json()["service_name"] == "Municipal Water"

    missing_res = client.get("/api/v1/billers/AQUACO/services/NO_SUCH")
    assert missing_res.status_code == 404

    disabled_res = client.patch(
        "/api/v1/admin/billers/AQUACO/services/WATER_BILL",
        json={"status": "DISABLED", "reason": "Disable water"},
    )
    assert disabled_res.status_code == 200
    assert client.get("/api/v1/billers/AQUACO/services/WATER_BILL").status_code == 503

    # Admin inspection endpoints expose DISABLED billers/services too
    admin_list = client.get("/api/v1/admin/billers")
    assert admin_list.status_code == 200
    assert len(admin_list.json()) == 1
    assert admin_list.json()[0]["services"][0]["status"] == "DISABLED"

    admin_detail = client.get("/api/v1/admin/billers/AQUACO")
    assert admin_detail.status_code == 200
    assert admin_detail.json()["biller"]["biller_code"] == "AQUACO"


def test_optional_required_field_with_regex_allows_omission_and_validates_when_present() -> None:
    svc = CatalogService(_InMemoryCatalogRepo())

    async def _run() -> None:
        await svc.create_biller(
            BillerCreateRequest(
                biller_code="ELECTROCO",
                name="ElectroCo",
                category="ELECTRICITY",
                protocol=BillerProtocol.REST_JSON,
                reason="Setup",
            ),
            actor=_admin(),
        )
        await svc.create_service(
            "ELECTROCO",
            BillerServiceCreateRequest(
                service_code="POSTPAID_ELECTRICITY",
                service_name="Electricity",
                min_amount=Decimal("5.00"),
                max_amount=Decimal("10000.00"),
                required_fields_spec=[
                    RequiredFieldSpec(
                        field_key="meter_number",
                        label="Meter Number",
                        input_type="NUMERIC",
                        required=True,
                        regex_pattern=r"^\d{8,12}$",
                    ),
                    RequiredFieldSpec(
                        field_key="building_code",
                        label="Building Code",
                        input_type="TEXT",
                        required=False,
                        regex_pattern=r"^[A-Z]{2}\d{2}$",
                    ),
                ],
                reason="Service with optional field",
            ),
            actor=_admin(),
        )

        # Omitting optional building_code passes
        await svc.validate_service_inputs(
            "ELECTROCO",
            "POSTPAID_ELECTRICITY",
            "12345678",
            extra_fields={"meter_number": "12345678"},
        )
        # Valid optional building_code passes
        await svc.validate_service_inputs(
            "ELECTROCO",
            "POSTPAID_ELECTRICITY",
            "12345678",
            extra_fields={"meter_number": "12345678", "building_code": "AB12"},
        )
        # Invalid optional building_code fails regex check
        with pytest.raises(ServiceInputValidationError):
            await svc.validate_service_inputs(
                "ELECTROCO",
                "POSTPAID_ELECTRICITY",
                "12345678",
                extra_fields={"meter_number": "12345678", "building_code": "bad"},
            )

    asyncio.run(_run())
