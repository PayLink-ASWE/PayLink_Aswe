# Owner: P3 | electroco v2 scaffolding & conversion tests
"""Tests for isolated ElectroCo v2 contract-independent scaffolding (T-27)."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from decimal import Decimal

import httpx
import pytest

from app.core.config import Settings
from app.core.money import FloatNotAllowedError, InvalidMoneyError, Money
from app.modules.biller_integration import (
    BillerCallbackUnsupportedError,
    BillerInquiryRequest,
    BillerIntegrationError,
    BillerOutcome,
    BillerPaymentRequest,
    BillerPort,
)
from app.modules.biller_integration.adapters.electroco import (
    ElectroCoAdapter,
    ElectroCoAdapterConfig,
    ElectroCoRequestSigner,
    ElectroCoV2Adapter,
    UnconfiguredElectroCoSigner,
    build_electroco_adapter,
    egp_to_piasters,
    piasters_to_egp,
)
from app.modules.biller_integration.mocks.electroco import app as electroco_mock_app
from app.modules.biller_integration.registry import build_biller_adapter_factory


class _StubSigner:
    def sign(self, *, method: str, path: str, body: bytes) -> Mapping[str, str]:
        _ = (method, path, body)
        return {"X-Test-Stub": "ok"}


@pytest.mark.parametrize(
    ("egp", "expected_piasters"),
    [
        (Decimal("352.50"), 35250),
        (Decimal("0.00"), 0),
        (Decimal("0.01"), 1),
        (Decimal("2.50"), 250),
        (Decimal("10000.00"), 1_000_000),
        ("352.50", 35250),
        (Money(Decimal("352.50")), 35250),
    ],
)
def test_egp_piasters_roundtrip_conversions(
    egp: Decimal | str | Money,
    expected_piasters: int,
) -> None:
    piasters = egp_to_piasters(egp)
    assert isinstance(piasters, int)
    assert piasters == expected_piasters

    converted_back = piasters_to_egp(piasters)
    assert isinstance(converted_back, Decimal)
    assert converted_back == (
        egp.to_decimal() if isinstance(egp, Money) else Decimal(str(egp)).quantize(Decimal("0.01"))
    )


@pytest.mark.parametrize("bad_egp", [352.5, True, False, Decimal("-1.00"), Decimal("10.123")])
def test_egp_to_piasters_rejects_floats_bools_negatives_and_sub_piasters(
    bad_egp: object,
) -> None:
    with pytest.raises((FloatNotAllowedError, InvalidMoneyError)):
        egp_to_piasters(bad_egp)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad_piasters", [True, False, 352.5, "35250", -1])
def test_piasters_to_egp_rejects_invalid_types_and_negatives(
    bad_piasters: object,
) -> None:
    with pytest.raises((FloatNotAllowedError, InvalidMoneyError, TypeError)):
        piasters_to_egp(bad_piasters)  # type: ignore[arg-type]


def test_electroco_v2_adapter_fails_closed_pending_official_contract() -> None:
    signer = UnconfiguredElectroCoSigner()
    assert isinstance(signer, ElectroCoRequestSigner)

    adapter = build_electroco_adapter(
        ElectroCoAdapterConfig(base_url="http://electroco.v2.test", version="v2")
    )
    assert isinstance(adapter, ElectroCoV2Adapter)
    assert isinstance(adapter, BillerPort)
    assert adapter.biller_code == "ELECTROCO"

    with pytest.raises(BillerCallbackUnsupportedError):
        adapter.parse_callback(b"{}", {})

    async def _run() -> None:
        with pytest.raises(BillerIntegrationError, match="blocked"):
            await adapter.inquire(
                BillerInquiryRequest(
                    biller_code="ELECTROCO",
                    service_code="POSTPAID_ELECTRICITY",
                    customer_account_number="1234567890",
                )
            )
        with pytest.raises(BillerIntegrationError, match="blocked"):
            await adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-V2-1",
                    biller_code="ELECTROCO",
                    service_code="POSTPAID_ELECTRICITY",
                    customer_account_number="1234567890",
                    bill_amount=Decimal("352.50"),
                    idempotency_key="idem-v2-1",
                )
            )
        with pytest.raises(BillerIntegrationError, match="blocked"):
            await adapter.query_status("PAY-V2-1")

    asyncio.run(_run())

    # Even with a stub signer, v2 endpoints remain blocked until official contract exists
    stubbed = build_electroco_adapter(
        ElectroCoAdapterConfig(base_url="http://electroco.v2.test", version="v2"),
        signer=_StubSigner(),
    )
    with pytest.raises(BillerIntegrationError, match="not yet supplied"):
        asyncio.run(stubbed.query_status("PAY-V2-1"))


def test_electroco_v1_regression_via_versioned_factory_remains_functional() -> None:
    adapter = build_electroco_adapter(
        ElectroCoAdapterConfig(base_url="http://electroco.mock", version="v1"),
        transport=httpx.ASGITransport(app=electroco_mock_app),
    )
    assert isinstance(adapter, ElectroCoAdapter)

    async def _run() -> None:
        try:
            inq = await adapter.inquire(
                BillerInquiryRequest(
                    biller_code="ELECTROCO",
                    service_code="POSTPAID_ELECTRICITY",
                    customer_account_number="1234567890",
                )
            )
            assert inq.bill_amount == Decimal("250.00")

            pay = await adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-V1-REG",
                    biller_code="ELECTROCO",
                    service_code="POSTPAID_ELECTRICITY",
                    customer_account_number="1234567890",
                    bill_amount=Decimal("250.00"),
                    idempotency_key="idem-v1-reg",
                )
            )
            assert pay.outcome is BillerOutcome.COMPLETED
        finally:
            await adapter.aclose()

    asyncio.run(_run())


def test_registry_selects_configured_electroco_version_and_v2_stays_fail_closed() -> None:
    v1_factory = build_biller_adapter_factory(
        Settings(_env_file=None, ELECTROCO_API_VERSION="v1")
    )
    assert isinstance(v1_factory.get_adapter("ELECTROCO"), ElectroCoAdapter)

    v2_factory = build_biller_adapter_factory(
        Settings(_env_file=None, ELECTROCO_API_VERSION="v2")
    )
    v2_adapter = v2_factory.get_adapter("ELECTROCO")
    assert isinstance(v2_adapter, ElectroCoV2Adapter)

    async def _run() -> None:
        with pytest.raises(BillerIntegrationError, match="blocked"):
            await v2_adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-V2-REG",
                    biller_code="ELECTROCO",
                    service_code="POSTPAID_ELECTRICITY",
                    customer_account_number="1234567890",
                    bill_amount=Decimal("250.00"),
                    idempotency_key="idem-v2-reg",
                )
            )

    asyncio.run(_run())


def test_registry_rejects_unknown_electroco_version() -> None:
    with pytest.raises(ValueError, match="ELECTROCO_API_VERSION"):
        build_biller_adapter_factory(
            Settings(_env_file=None, ELECTROCO_API_VERSION="v3")
        )
