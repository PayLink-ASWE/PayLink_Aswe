# Owner: P3 | catalog contract tests
"""Focused contract tests for CatalogQueryPort and catalog/inquiry schemas."""

from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.modules.catalog.contracts import CatalogQueryPort
from app.modules.catalog.schemas import (
    BillerCatalogSummary,
    BillerCreateRequest,
    BillerProtocol,
    BillerResponse,
    BillerServiceCreateRequest,
    BillerServiceResponse,
    BillerStatus,
    BillInquiryRequest,
    BillInquiryResponse,
    RequiredFieldSpec,
    ServiceStatus,
)


class _StubCatalogQuery:
    """In-memory test double implementing CatalogQueryPort."""

    async def list_active_billers(
        self,
        category: str | None = None,
    ) -> list[BillerCatalogSummary]:
        biller = BillerResponse(
            biller_code="ELECTROCO",
            name="ElectroCo",
            category="ELECTRICITY",
            protocol=BillerProtocol.REST_JSON,
            status=BillerStatus.ACTIVE,
        )
        service = await self.get_active_service("ELECTROCO", "POSTPAID_ELECTRICITY")
        if category and category.upper() != biller.category:
            return []
        return [BillerCatalogSummary(biller=biller, services=[service])]

    async def get_active_service(
        self,
        biller_code: str,
        service_code: str,
    ) -> BillerServiceResponse:
        return BillerServiceResponse(
            service_code=service_code,
            biller_code=biller_code,
            service_name="Electricity Bill",
            min_amount=Decimal("5.00"),
            max_amount=Decimal("10000.00"),
            required_fields_spec=[
                RequiredFieldSpec(
                    field_key="meter_number",
                    label="Electricity Meter Number",
                    input_type="NUMERIC",
                    regex_pattern=r"^\d{10}$",
                )
            ],
            status=ServiceStatus.ACTIVE,
        )

    async def validate_service_inputs(
        self,
        biller_code: str,
        service_code: str,
        customer_account_number: str,
        extra_fields: dict[str, str] | None = None,
    ) -> None:
        return None


def test_catalog_create_and_inquiry_schemas_accept_valid_payloads() -> None:
    biller_req = BillerCreateRequest(
        biller_code="GASCO",
        name="National Gas Co",
        category="GAS",
        protocol=BillerProtocol.REST_JSON,
        reason="Onboard new gas biller",
    )
    assert biller_req.status is BillerStatus.ACTIVE

    service_req = BillerServiceCreateRequest(
        service_code="POSTPAID_GAS",
        service_name="Gas Monthly Bill",
        min_amount=Decimal("5.00"),
        max_amount=Decimal("5000.00"),
        required_fields_spec=[
            RequiredFieldSpec(
                field_key="meter_number",
                label="Gas Meter Number",
                input_type="NUMERIC",
                regex_pattern=r"^\d{8,12}$",
            )
        ],
        reason="Initial gas service",
    )
    assert service_req.min_amount == Decimal("5.00")

    inquiry_req = BillInquiryRequest(
        biller_code="ELECTROCO",
        service_code="POSTPAID_ELECTRICITY",
        customer_account_number="1234567890",
    )
    assert inquiry_req.biller_code == "ELECTROCO"

    inquiry_res = BillInquiryResponse(
        biller_code="ELECTROCO",
        service_code="POSTPAID_ELECTRICITY",
        customer_account_number="1234567890",
        bill_amount=Decimal("350.00"),
        service_fee=Decimal("2.50"),
        total_amount=Decimal("352.50"),
        applied_strategy="FIXED",
    )
    assert inquiry_res.total_amount == Decimal("352.50")


def test_catalog_schemas_reject_invalid_bounds_floats_and_missing_reason() -> None:
    with pytest.raises(ValidationError):
        BillerCreateRequest(
            biller_code="GASCO",
            name="National Gas Co",
            category="GAS",
            protocol=BillerProtocol.REST_JSON,
            reason="   ",
        )

    with pytest.raises(ValidationError):
        BillerServiceCreateRequest(
            service_code="POSTPAID_GAS",
            service_name="Gas Monthly Bill",
            min_amount=Decimal("500.00"),
            max_amount=Decimal("100.00"),
            required_fields_spec=[
                RequiredFieldSpec(
                    field_key="meter_number",
                    label="Meter Number",
                    input_type="NUMERIC",
                )
            ],
            reason="Invalid range",
        )

    with pytest.raises(ValidationError):
        BillInquiryResponse(
            biller_code="ELECTROCO",
            service_code="POSTPAID_ELECTRICITY",
            customer_account_number="1234567890",
            bill_amount=350.0,  # type: ignore[arg-type]
            service_fee=Decimal("2.50"),
            total_amount=Decimal("352.50"),
            applied_strategy="FIXED",
        )

    with pytest.raises(ValidationError):
        BillInquiryResponse(
            biller_code="ELECTROCO",
            service_code="POSTPAID_ELECTRICITY",
            customer_account_number="1234567890",
            bill_amount=Decimal("350.00"),
            service_fee=Decimal("2.50"),
            total_amount=Decimal("350.00"),
            applied_strategy="FIXED",
        )


def test_catalog_query_port_protocol_satisfied_by_stub() -> None:
    catalog = _StubCatalogQuery()
    assert isinstance(catalog, CatalogQueryPort)

    summaries = asyncio.run(catalog.list_active_billers("ELECTRICITY"))
    assert len(summaries) == 1
    assert summaries[0].biller.biller_code == "ELECTROCO"
    assert summaries[0].services[0].required_fields_spec[0].field_key == "meter_number"
