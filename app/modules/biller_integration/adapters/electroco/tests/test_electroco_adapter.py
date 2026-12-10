# Owner: P3 | electroco adapter tests
"""Deterministic unit and mock-transport tests for ElectroCoAdapter."""

from __future__ import annotations

import asyncio
from decimal import Decimal

import httpx
import pytest

from app.modules.biller_integration import (
    BillerAdapterFactory,
    BillerCallbackUnsupportedError,
    BillerInquiryRequest,
    BillerIntegrationError,
    BillerOutcome,
    BillerPaymentRequest,
    BillerPort,
)
from app.modules.biller_integration.adapters.electroco import ElectroCoAdapter
from app.modules.biller_integration.mocks.electroco import app as electroco_mock_app


def test_electroco_adapter_works_against_mock_service_and_factory() -> None:
    transport = httpx.ASGITransport(app=electroco_mock_app)
    adapter = ElectroCoAdapter(
        base_url="http://electroco.mock",
        transport=transport,
    )
    assert isinstance(adapter, BillerPort)

    factory = BillerAdapterFactory([adapter])
    assert factory.get_adapter("ELECTROCO") is adapter

    async def _run() -> None:
        try:
            inq = await adapter.inquire(
                BillerInquiryRequest(
                    biller_code="ELECTROCO",
                    service_code="POSTPAID_ELECTRICITY",
                    customer_account_number="1234567890",
                )
            )
            assert inq.biller_code == "ELECTROCO"
            assert inq.bill_amount == Decimal("250.00")
            assert inq.biller_reference == "ELC-INQ-7890"
            assert inq.is_payable is True

            pay_res = await adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-ELC-100",
                    biller_code="ELECTROCO",
                    service_code="POSTPAID_ELECTRICITY",
                    customer_account_number="1234567890",
                    bill_amount=Decimal("250.00"),
                    idempotency_key="idem-elc-100",
                )
            )
            assert pay_res.outcome is BillerOutcome.COMPLETED
            assert pay_res.provider_reference == "ELC-PAY-PAY-ELC-100"
            assert pay_res.amount == Decimal("250.00")

            status_res = await adapter.query_status("PAY-ELC-100")
            assert status_res.outcome is BillerOutcome.COMPLETED
        finally:
            await adapter.aclose()

    asyncio.run(_run())


def test_electroco_adapter_handles_errors_timeouts_and_network_failures() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/inquire":
            return httpx.Response(
                404, json={"reason": "Meter number not registered"}
            )
        if request.url.path == "/pay":
            if request.headers.get("Idempotency-Key") == "idem-timeout":
                raise httpx.ReadTimeout("Timed out", request=request)
            if request.headers.get("Idempotency-Key") == "idem-neterr":
                raise httpx.ConnectError("Connection refused", request=request)
            if request.headers.get("Idempotency-Key") == "idem-500":
                return httpx.Response(503, json={"error": "Service busy"})
            return httpx.Response(
                422,
                json={"status": "failed", "error_code": "OVERPAY", "reason": "Exceeds bill"},
            )
        return httpx.Response(200, text="not-json")

    adapter = ElectroCoAdapter(
        base_url="http://electroco.test",
        api_key="test-key",
        transport=httpx.MockTransport(_handler),
    )

    async def _run() -> None:
        try:
            inq = await adapter.inquire(
                BillerInquiryRequest(
                    biller_code="ELECTROCO",
                    service_code="POSTPAID_ELECTRICITY",
                    customer_account_number="0000000000",
                )
            )
            assert inq.is_payable is False
            assert inq.reason == "Meter number not registered"

            failed = await adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-1",
                    biller_code="ELECTROCO",
                    service_code="POSTPAID_ELECTRICITY",
                    customer_account_number="1234567890",
                    bill_amount=Decimal("100.00"),
                    idempotency_key="idem-fail",
                )
            )
            assert failed.outcome is BillerOutcome.FAILED
            assert failed.error_code == "OVERPAY"

            timed_out = await adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-2",
                    biller_code="ELECTROCO",
                    service_code="POSTPAID_ELECTRICITY",
                    customer_account_number="1234567890",
                    bill_amount=Decimal("100.00"),
                    idempotency_key="idem-timeout",
                )
            )
            assert timed_out.outcome is BillerOutcome.UNKNOWN
            assert timed_out.error_code == "TIMEOUT"

            net_err = await adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-3",
                    biller_code="ELECTROCO",
                    service_code="POSTPAID_ELECTRICITY",
                    customer_account_number="1234567890",
                    bill_amount=Decimal("100.00"),
                    idempotency_key="idem-neterr",
                )
            )
            assert net_err.outcome is BillerOutcome.UNKNOWN
            assert net_err.error_code == "NETWORK_ERROR"

            upstream_503 = await adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-4",
                    biller_code="ELECTROCO",
                    service_code="POSTPAID_ELECTRICITY",
                    customer_account_number="1234567890",
                    bill_amount=Decimal("100.00"),
                    idempotency_key="idem-500",
                )
            )
            assert upstream_503.outcome is BillerOutcome.UNKNOWN
            assert upstream_503.error_code == "HTTP_503"

            bad_json_status = await adapter.query_status("PAY-5")
            assert bad_json_status.outcome is BillerOutcome.UNKNOWN
            assert bad_json_status.error_code == "INVALID_RESPONSE"
        finally:
            await adapter.aclose()

    asyncio.run(_run())

    with pytest.raises(BillerCallbackUnsupportedError):
        adapter.parse_callback(b"{}", {})


def test_electroco_adapter_raises_on_inquiry_timeout() -> None:
    def _timeout(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout")

    adapter = ElectroCoAdapter(
        base_url="http://electroco.test",
        transport=httpx.MockTransport(_timeout),
    )

    async def _run() -> None:
        try:
            with pytest.raises(BillerIntegrationError):
                await adapter.inquire(
                    BillerInquiryRequest(
                        biller_code="ELECTROCO",
                        service_code="POSTPAID_ELECTRICITY",
                        customer_account_number="1234567890",
                    )
                )
        finally:
            await adapter.aclose()

    asyncio.run(_run())
