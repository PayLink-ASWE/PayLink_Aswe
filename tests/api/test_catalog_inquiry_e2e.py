# Owner: P3 | end-to-end catalog inquiry tests
"""App-level tests proving the seeded catalog and fee data drive bill inquiry.

These tests use the real catalog service, the real fee service/strategies, and
the in-process mock biller adapters. The catalog repository and fee repository
are deterministic in-memory doubles, so no PostgreSQL connection is required.
The PostgreSQL integration test lives in tests/integration/test_catalog_seed_pg.py.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.errors import register_exception_handlers
from app.core.security import create_access_token
from app.modules.audit.service import InMemoryAudit
from app.modules.biller_integration.factory import BillerAdapterFactory
from app.modules.biller_integration.mocks.aquaco.main import AquaCoMockBiller
from app.modules.biller_integration.mocks.electroco.main import ElectroCoMockBiller
from app.modules.biller_integration.mocks.topupnet.main import TopUpNetMockBiller
from app.modules.catalog.inquiry_router import router as catalog_inquiry_router
from app.modules.catalog.schemas import (
    BillerCreateRequest,
    BillerServiceCreateRequest,
    BillerStatus,
    BillerUpdateRequest,
)
from app.modules.catalog.seed import (
    DEFAULT_BILLERS,
    DEFAULT_FEE_RULES,
    DEFAULT_SERVICES,
    SeedFeeRule,
)
from app.modules.catalog.service import CatalogActor, CatalogService
from app.modules.catalog.tests.test_catalog_service import _InMemoryCatalogRepo
from app.modules.fees.contracts import FeeRuleSpec, FeeStrategyType
from app.modules.fees.service import FeeService
from app.modules.payments.repository import (
    InMemoryPaymentRepository,
    InMemoryTransactionManager,
)
from app.modules.payments.router import get_payment_service
from app.modules.payments.router import router as payments_router

_ADMIN = CatalogActor(user_id=1, role="ADMIN", ip_address="127.0.0.1")


class _UnusedPaymentPort:
    """Placeholder for ports not exercised by inquiry."""


def _fee_spec(rule: SeedFeeRule, rule_id: str) -> FeeRuleSpec:
    return FeeRuleSpec(
        rule_id=rule_id,
        strategy_type=rule.strategy_type,
        fixed_amount=rule.fixed_amount,
        percentage_rate=rule.percentage_rate,
        min_fee=rule.min_fee,
        tier_threshold=rule.tier_threshold,
        tier_below_fee=rule.tier_below_fee,
        tier_above_fee=rule.tier_above_fee,
    )


class _SeedFeeRepository:
    """Deterministic FeeRepositoryProtocol backed by the seed rate card."""

    def __init__(self) -> None:
        self._rules: dict[str, FeeRuleSpec] = {}
        for rule in DEFAULT_FEE_RULES:
            if rule.biller_code is not None:
                self._rules[rule.biller_code] = _fee_spec(
                    rule, f"seed-{rule.biller_code.lower()}"
                )
            elif rule.category is not None:
                self._rules[f"category:{rule.category}"] = _fee_spec(
                    rule, f"seed-{rule.category.lower()}"
                )

    async def get_active_rule(
        self,
        *,
        biller_code: str,
        service_code: str | None = None,
        quoted_at: datetime | None = None,
    ) -> FeeRuleSpec | None:
        _ = (service_code, quoted_at)
        return self._rules.get(biller_code.strip().upper())


def _build_seeded_catalog_service() -> CatalogService:
    service = CatalogService(_InMemoryCatalogRepo(), audit_port=InMemoryAudit())

    async def _seed() -> None:
        for biller in DEFAULT_BILLERS:
            await service.create_biller(
                BillerCreateRequest(
                    biller_code=biller.biller_code,
                    name=biller.name,
                    category=biller.category,
                    protocol=biller.protocol,
                    reason="Test seed data",
                ),
                actor=_ADMIN,
            )
        for definition in DEFAULT_SERVICES:
            await service.create_service(
                definition.biller_code,
                BillerServiceCreateRequest(
                    service_code=definition.service_code,
                    service_name=definition.service_name,
                    min_amount=definition.min_amount,
                    max_amount=definition.max_amount,
                    required_fields_spec=list(
                        definition.required_fields_spec
                    ),
                    reason="Test seed data",
                ),
                actor=_ADMIN,
            )

    asyncio.run(_seed())
    return service


def _build_payment_service(catalog: CatalogService):
    # Imported lazily so P3 module-import isolation tests are not affected by
    # pytest collecting this application-level test module.
    from app.modules.payments.service import PaymentService

    return PaymentService(
        repository=InMemoryPaymentRepository(),
        tx_manager=InMemoryTransactionManager(),
        catalog_port=catalog,
        fee_port=FeeService(_SeedFeeRepository()),
        biller_factory=BillerAdapterFactory(
            [
                ElectroCoMockBiller(),
                AquaCoMockBiller(),
                TopUpNetMockBiller(),
            ]
        ),
        accounts_port=_UnusedPaymentPort(),
        wallet_port=_UnusedPaymentPort(),
        fraud_port=_UnusedPaymentPort(),
    )


@pytest.fixture()
def inquiry_client() -> Iterator[tuple[TestClient, CatalogService]]:
    catalog = _build_seeded_catalog_service()
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(payments_router)
    app.dependency_overrides[get_payment_service] = lambda: _build_payment_service(
        catalog
    )
    try:
        yield TestClient(app), catalog
    finally:
        app.dependency_overrides.clear()


def _auth_headers(role: str = "CUSTOMER") -> dict[str, str]:
    token = create_access_token(user_id=1, role=role)
    return {"Authorization": f"Bearer {token}"}


def _inquiry(
    client: TestClient,
    *,
    biller_code: str,
    service_code: str,
    customer_account_number: str,
    role: str = "CUSTOMER",
    extra_fields: dict[str, str] | None = None,
):
    return client.post(
        "/api/v1/payments/inquiry",
        headers=_auth_headers(role),
        json={
            "biller_code": biller_code,
            "service_code": service_code,
            "customer_account_number": customer_account_number,
            "extra_fields": extra_fields or {},
        },
    )


def test_electricity_inquiry_returns_bill_fee_and_total(inquiry_client) -> None:
    client, _ = inquiry_client

    response = _inquiry(
        client,
        biller_code="ELECTROCO",
        service_code="POSTPAID_ELECTRICITY",
        customer_account_number="1234567890",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["bill_amount"] == "250.00"
    assert body["service_fee"] == "2.50"
    assert body["total_amount"] == "252.50"
    assert body["currency"] == "EGP"
    assert body["applied_strategy"] == "FIXED"
    assert body["biller_reference"] == "ELC-INQ-7890"
    assert body["customer_name"] == "ElectroCo Mock Customer"


def test_water_inquiry_returns_fixed_2_50_fee(inquiry_client) -> None:
    client, _ = inquiry_client

    response = _inquiry(
        client,
        biller_code="AQUACO",
        service_code="WATER_BILL",
        customer_account_number="1234567890",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["bill_amount"] == "120.00"
    assert body["service_fee"] == "2.50"
    assert body["total_amount"] == "122.50"
    assert body["applied_strategy"] == "FIXED"
    assert body["biller_reference"] == "AQUA-INQ-7890"


def test_mobile_inquiry_applies_percentage_fee_with_minimum(inquiry_client) -> None:
    client, _ = inquiry_client

    response = _inquiry(
        client,
        biller_code="TOPUPNET",
        service_code="PREPAID_TOPUP",
        customer_account_number="01012345678",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["bill_amount"] == "50.00"
    assert body["service_fee"] == "1.00"
    assert body["total_amount"] == "51.00"
    assert body["applied_strategy"] == "PERCENTAGE"
    assert body["biller_reference"] == "TUN-INQ-5678"
    assert body["customer_name"] == "TopUpNet Mock Subscriber"


def test_inquiry_rejects_invalid_customer_identifier(inquiry_client) -> None:
    client, _ = inquiry_client

    response = _inquiry(
        client,
        biller_code="TOPUPNET",
        service_code="PREPAID_TOPUP",
        customer_account_number="NOT-A-PHONE",
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "bill_inquiry_failed"


def test_inquiry_returns_404_for_unknown_service(inquiry_client) -> None:
    client, _ = inquiry_client

    response = _inquiry(
        client,
        biller_code="ELECTROCO",
        service_code="UNKNOWN_SERVICE",
        customer_account_number="1234567890",
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "payment_not_found"


def test_inquiry_returns_503_for_disabled_biller(inquiry_client) -> None:
    client, catalog = inquiry_client

    async def _disable() -> None:
        await catalog.update_biller(
            "AQUACO",
            BillerUpdateRequest(
                status=BillerStatus.DISABLED,
                reason="Disable for test",
            ),
            actor=_ADMIN,
        )

    asyncio.run(_disable())

    response = _inquiry(
        client,
        biller_code="AQUACO",
        service_code="WATER_BILL",
        customer_account_number="1234567890",
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "biller_unavailable"


def test_inquiry_requires_authentication(inquiry_client) -> None:
    client, _ = inquiry_client

    response = client.post(
        "/api/v1/payments/inquiry",
        json={
            "biller_code": "ELECTROCO",
            "service_code": "POSTPAID_ELECTRICITY",
            "customer_account_number": "1234567890",
        },
    )

    assert response.status_code == 401


def test_seed_fee_rule_constants_match_expected_strategies() -> None:
    strategies = {
        rule.biller_code or f"category:{rule.category}": rule.strategy_type
        for rule in DEFAULT_FEE_RULES
    }
    assert strategies == {
        "ELECTROCO": FeeStrategyType.FIXED,
        "AQUACO": FeeStrategyType.FIXED,
        "TOPUPNET": FeeStrategyType.PERCENTAGE,
        "category:INTERNET": FeeStrategyType.TIERED,
    }
    assert Decimal("2.50") == next(
        rule.fixed_amount
        for rule in DEFAULT_FEE_RULES
        if rule.biller_code == "ELECTROCO"
    )


# ---------------------------------------------------------------------------
# FR-8 catalog-scoped alias: /api/v1/billers/{biller}/services/{service}/inquiry
# ---------------------------------------------------------------------------
# ``docs/design/module-contracts.md`` documents this path while P2 shipped
# ``POST /api/v1/payments/inquiry``. Both must keep working and return the same
# breakdown; the alias contains no inquiry logic of its own.


@pytest.fixture()
def catalog_path_inquiry_client() -> Iterator[tuple[TestClient, CatalogService]]:
    catalog = _build_seeded_catalog_service()
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(catalog_inquiry_router)
    app.dependency_overrides[get_payment_service] = lambda: _build_payment_service(
        catalog
    )
    try:
        yield TestClient(app), catalog
    finally:
        app.dependency_overrides.clear()


def _catalog_path_inquiry(
    client: TestClient,
    *,
    biller_code: str,
    service_code: str,
    customer_account_number: str,
    role: str = "CUSTOMER",
    extra_fields: dict[str, str] | None = None,
    body_codes: bool = False,
):
    body: dict[str, object] = {
        "customer_account_number": customer_account_number,
        "extra_fields": extra_fields or {},
    }
    if body_codes:
        body["biller_code"] = biller_code
        body["service_code"] = service_code
    return client.post(
        f"/api/v1/billers/{biller_code}/services/{service_code}/inquiry",
        headers=_auth_headers(role),
        json=body,
    )


def test_catalog_path_inquiry_matches_canonical_payments_inquiry(
    inquiry_client, catalog_path_inquiry_client
) -> None:
    canonical_client, _ = inquiry_client
    alias_client, _ = catalog_path_inquiry_client

    canonical = _inquiry(
        canonical_client,
        biller_code="ELECTROCO",
        service_code="POSTPAID_ELECTRICITY",
        customer_account_number="1234567890",
    )
    alias = _catalog_path_inquiry(
        alias_client,
        biller_code="ELECTROCO",
        service_code="POSTPAID_ELECTRICITY",
        customer_account_number="1234567890",
    )

    assert canonical.status_code == 200
    assert alias.status_code == 200
    assert alias.json() == canonical.json()
    assert alias.json()["total_amount"] == "252.50"


def test_catalog_path_inquiry_accepts_matching_duplicate_body_codes(
    catalog_path_inquiry_client,
) -> None:
    client, _ = catalog_path_inquiry_client

    response = _catalog_path_inquiry(
        client,
        biller_code="AQUACO",
        service_code="WATER_BILL",
        customer_account_number="1234567890",
        body_codes=True,
    )

    assert response.status_code == 200
    assert response.json()["service_fee"] == "2.50"


def test_catalog_path_inquiry_rejects_mismatched_body_codes(
    catalog_path_inquiry_client,
) -> None:
    client, _ = catalog_path_inquiry_client

    response = client.post(
        "/api/v1/billers/ELECTROCO/services/POSTPAID_ELECTRICITY/inquiry",
        headers=_auth_headers(),
        json={
            "biller_code": "AQUACO",
            "service_code": "WATER_BILL",
            "customer_account_number": "1234567890",
        },
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "validation_error"


def test_catalog_path_inquiry_returns_404_for_unknown_service(
    catalog_path_inquiry_client,
) -> None:
    client, _ = catalog_path_inquiry_client

    response = _catalog_path_inquiry(
        client,
        biller_code="ELECTROCO",
        service_code="NO_SUCH_SERVICE",
        customer_account_number="1234567890",
    )

    assert response.status_code == 404


def test_catalog_path_inquiry_requires_authentication(
    catalog_path_inquiry_client,
) -> None:
    client, _ = catalog_path_inquiry_client

    response = client.post(
        "/api/v1/billers/ELECTROCO/services/POSTPAID_ELECTRICITY/inquiry",
        json={"customer_account_number": "1234567890"},
    )

    assert response.status_code == 401

