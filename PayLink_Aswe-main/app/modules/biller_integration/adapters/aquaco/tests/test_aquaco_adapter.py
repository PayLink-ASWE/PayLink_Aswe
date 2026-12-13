# Owner: P3 | aquaco adapter tests
"""Deterministic unit and SOAP mock-transport tests for AquaCoAdapter."""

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
from app.modules.biller_integration.adapters.aquaco import AquaCoAdapter
from app.modules.biller_integration.mocks.aquaco import app as aquaco_mock_app


def test_aquaco_adapter_works_against_soap_mock_service() -> None:
    adapter = AquaCoAdapter(
        base_url="http://aquaco.mock",
        transport=httpx.ASGITransport(app=aquaco_mock_app),
    )
    assert isinstance(adapter, BillerPort)
    assert BillerAdapterFactory([adapter]).get_adapter("AQUACO") is adapter

    async def _run() -> None:
        try:
            inq = await adapter.inquire(
                BillerInquiryRequest(
                    biller_code="AQUACO",
                    service_code="WATER_BILL",
                    customer_account_number="99887766",
                )
            )
            assert inq.biller_code == "AQUACO"
            assert inq.bill_amount == Decimal("120.00")
            assert inq.biller_reference == "AQUA-INQ-0001"
            assert inq.is_payable is True

            pay_res = await adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-AQUA-100",
                    biller_code="AQUACO",
                    service_code="WATER_BILL",
                    customer_account_number="99887766",
                    bill_amount=Decimal("120.00"),
                    idempotency_key="idem-aqua-100",
                )
            )
            assert pay_res.outcome is BillerOutcome.COMPLETED
            assert pay_res.provider_reference == "AQUA-PAY-MOCK"

            status_res = await adapter.query_status("PAY-AQUA-100")
            assert status_res.outcome is BillerOutcome.COMPLETED
        finally:
            await adapter.aclose()

    asyncio.run(_run())


def test_aquaco_adapter_handles_rejections_malformed_xml_unknown_codes_and_timeouts() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        action = request.headers.get("SOAPAction", "")
        body = request.content.decode("utf-8")
        if "TIMEOUT" in body:
            raise httpx.ReadTimeout("SOAP timeout", request=request)
        if "NETERR" in body:
            raise httpx.ConnectError("SOAP network down", request=request)
        if "MALFORMED" in body:
            return httpx.Response(200, content=b"<soap:Envelope><broken")
        if "DTD_XXE" in body:
            return httpx.Response(
                200,
                content=b'<!DOCTYPE foo [<!ENTITY xxe "bad">]><soap:Envelope/>',
            )
        if "REJECT" in body:
            return httpx.Response(
                200,
                content=(
                    b'<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
                    b"<soap:Body><PayBillResponse>"
                    b"<Status>rejected</Status>"
                    b"<ErrorCode>EXCEEDS_BILL</ErrorCode>"
                    b"<Reason>Amount exceeds bill amount</Reason>"
                    b"</PayBillResponse></soap:Body></soap:Envelope>"
                ),
            )
        if "UNSUPPORTED" in body:
            return httpx.Response(
                200,
                content=(
                    b'<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
                    b"<soap:Body><PayBillResponse>"
                    b"<Status>MYSTERY_CODE</Status>"
                    b"</PayBillResponse></soap:Body></soap:Envelope>"
                ),
            )
        if action == "InquireBill":
            return httpx.Response(
                200,
                content=(
                    b'<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
                    b"<soap:Body><InquireBillResponse>"
                    b"<IsPayable>false</IsPayable>"
                    b"<Reason>Water account closed</Reason>"
                    b"</InquireBillResponse></soap:Body></soap:Envelope>"
                ),
            )
        return httpx.Response(502, content=b"Bad Gateway")

    adapter = AquaCoAdapter(
        base_url="http://aquaco.test",
        transport=httpx.MockTransport(_handler),
    )

    async def _run() -> None:
        try:
            inq = await adapter.inquire(
                BillerInquiryRequest(
                    biller_code="AQUACO",
                    service_code="WATER_BILL",
                    customer_account_number="11111111",
                )
            )
            assert inq.is_payable is False
            assert inq.reason == "Water account closed"

            with pytest.raises(BillerIntegrationError):
                await adapter.inquire(
                    BillerInquiryRequest(
                        biller_code="AQUACO",
                        service_code="WATER_BILL",
                        customer_account_number="MALFORMED",
                    )
                )

            rejected = await adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-REJECT",
                    biller_code="AQUACO",
                    service_code="WATER_BILL",
                    customer_account_number="1234",
                    bill_amount=Decimal("200.00"),
                    idempotency_key="idem-rej",
                )
            )
            assert rejected.outcome is BillerOutcome.FAILED
            assert rejected.error_code == "EXCEEDS_BILL"

            malformed_pay = await adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-MALFORMED",
                    biller_code="AQUACO",
                    service_code="WATER_BILL",
                    customer_account_number="1234",
                    bill_amount=Decimal("200.00"),
                    idempotency_key="idem-mal",
                )
            )
            assert malformed_pay.outcome is BillerOutcome.UNKNOWN
            assert malformed_pay.error_code == "MALFORMED_XML"

            xxe_pay = await adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-DTD_XXE",
                    biller_code="AQUACO",
                    service_code="WATER_BILL",
                    customer_account_number="1234",
                    bill_amount=Decimal("200.00"),
                    idempotency_key="idem-xxe",
                )
            )
            assert xxe_pay.outcome is BillerOutcome.UNKNOWN
            assert xxe_pay.error_code == "MALFORMED_XML"

            unsupported = await adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-UNSUPPORTED",
                    biller_code="AQUACO",
                    service_code="WATER_BILL",
                    customer_account_number="1234",
                    bill_amount=Decimal("200.00"),
                    idempotency_key="idem-unsup",
                )
            )
            assert unsupported.outcome is BillerOutcome.UNKNOWN
            assert unsupported.error_code == "UNSUPPORTED_STATUS"

            timed_out = await adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-TIMEOUT",
                    biller_code="AQUACO",
                    service_code="WATER_BILL",
                    customer_account_number="1234",
                    bill_amount=Decimal("200.00"),
                    idempotency_key="idem-to",
                )
            )
            assert timed_out.outcome is BillerOutcome.UNKNOWN
            assert timed_out.error_code == "TIMEOUT"

            net_err = await adapter.query_status("NETERR")
            assert net_err.outcome is BillerOutcome.UNKNOWN
            assert net_err.error_code == "NETWORK_ERROR"
        finally:
            await adapter.aclose()

    asyncio.run(_run())

    with pytest.raises(BillerCallbackUnsupportedError):
        adapter.parse_callback(b"<xml/>", {})
