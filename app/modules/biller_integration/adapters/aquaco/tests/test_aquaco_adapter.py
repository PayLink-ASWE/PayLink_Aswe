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
from app.modules.biller_integration.mocks.aquaco.main import (
    configure_mock,
    reset_mock,
)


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
        if "NON_UTF8" in body:
            return httpx.Response(200, content=b"\xff\xfe\x00\x80")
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

            with pytest.raises(BillerIntegrationError, match="non-UTF-8"):
                await adapter.inquire(
                    BillerInquiryRequest(
                        biller_code="AQUACO",
                        service_code="WATER_BILL",
                        customer_account_number="NON_UTF8",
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

            non_utf8_pay = await adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-NON_UTF8",
                    biller_code="AQUACO",
                    service_code="WATER_BILL",
                    customer_account_number="1234",
                    bill_amount=Decimal("200.00"),
                    idempotency_key="idem-utf8",
                )
            )
            assert non_utf8_pay.outcome is BillerOutcome.UNKNOWN
            assert non_utf8_pay.error_code == "MALFORMED_XML"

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


def test_aquaco_mock_supports_refusal_soap_fault_http_500_delay_and_timeout() -> None:
    transport = httpx.ASGITransport(app=aquaco_mock_app)

    async def _run() -> None:
        try:
            # 1. Refusal scenario (EXCEEDS_BILL)
            configure_mock(
                mode="refused",
                error_code="EXCEEDS_BILL",
                reason="Amount exceeds bill amount",
            )
            adapter = AquaCoAdapter(
                base_url="http://aquaco.mock",
                transport=transport,
                timeout_seconds=1.0,
            )
            try:
                inq = await adapter.inquire(
                    BillerInquiryRequest(
                        biller_code="AQUACO",
                        service_code="WATER_BILL",
                        customer_account_number="99887766",
                    )
                )
                assert inq.is_payable is False

                refused = await adapter.pay(
                    BillerPaymentRequest(
                        payment_reference="PAY-AQUA-REF",
                        biller_code="AQUACO",
                        service_code="WATER_BILL",
                        customer_account_number="99887766",
                        bill_amount=Decimal("500.00"),
                        idempotency_key="idem-aqua-ref",
                    )
                )
                assert refused.outcome is BillerOutcome.FAILED
                assert refused.error_code == "EXCEEDS_BILL"
                assert refused.reason == "Amount exceeds bill amount"
            finally:
                await adapter.aclose()

            # 2. SOAP <Fault> scenario during inquiry and payment
            configure_mock(
                mode="fault",
                error_code="soap:Client",
                reason="Invalid subscriber water meter",
            )
            adapter = AquaCoAdapter(
                base_url="http://aquaco.mock",
                transport=transport,
                timeout_seconds=1.0,
            )
            try:
                with pytest.raises(BillerIntegrationError, match="SOAP fault"):
                    await adapter.inquire(
                        BillerInquiryRequest(
                            biller_code="AQUACO",
                            service_code="WATER_BILL",
                            customer_account_number="99887766",
                        )
                    )

                fault_pay = await adapter.pay(
                    BillerPaymentRequest(
                        payment_reference="PAY-AQUA-FAULT",
                        biller_code="AQUACO",
                        service_code="WATER_BILL",
                        customer_account_number="99887766",
                        bill_amount=Decimal("120.00"),
                        idempotency_key="idem-aqua-fault",
                    )
                )
                assert fault_pay.outcome is BillerOutcome.FAILED
                assert fault_pay.error_code == "soap:Client"
                assert fault_pay.reason == "Invalid subscriber water meter"
            finally:
                await adapter.aclose()

            # 3. HTTP 500 error scenario
            configure_mock(
                mode="error",
                error_status_code=500,
                reason="AquaCo SOAP gateway crashed",
            )
            adapter = AquaCoAdapter(
                base_url="http://aquaco.mock",
                transport=transport,
                timeout_seconds=1.0,
            )
            try:
                with pytest.raises(BillerIntegrationError):
                    await adapter.inquire(
                        BillerInquiryRequest(
                            biller_code="AQUACO",
                            service_code="WATER_BILL",
                            customer_account_number="99887766",
                        )
                    )

                err_pay = await adapter.pay(
                    BillerPaymentRequest(
                        payment_reference="PAY-AQUA-500",
                        biller_code="AQUACO",
                        service_code="WATER_BILL",
                        customer_account_number="99887766",
                        bill_amount=Decimal("120.00"),
                        idempotency_key="idem-aqua-500",
                    )
                )
                assert err_pay.outcome is BillerOutcome.UNKNOWN
                assert err_pay.error_code == "HTTP_500"
            finally:
                await adapter.aclose()

            # 4. Configurable delay shorter than timeout -> succeeds
            configure_mock(mode="success", delay_seconds=0.05)
            fast_adapter = AquaCoAdapter(
                base_url="http://aquaco.mock",
                transport=transport,
                timeout_seconds=1.0,
            )
            try:
                ok_pay = await fast_adapter.pay(
                    BillerPaymentRequest(
                        payment_reference="PAY-AQUA-DELAY-OK",
                        biller_code="AQUACO",
                        service_code="WATER_BILL",
                        customer_account_number="99887766",
                        bill_amount=Decimal("120.00"),
                        idempotency_key="idem-aqua-delay-ok",
                    )
                )
                assert ok_pay.outcome is BillerOutcome.COMPLETED
            finally:
                await fast_adapter.aclose()

            # 5. Delay longer than timeout_seconds -> timeout handling
            configure_mock(mode="success", delay_seconds=0.30)
            slow_adapter = AquaCoAdapter(
                base_url="http://aquaco.mock",
                transport=transport,
                timeout_seconds=0.05,
            )
            try:
                timed_out = await slow_adapter.pay(
                    BillerPaymentRequest(
                        payment_reference="PAY-AQUA-TIMEOUT",
                        biller_code="AQUACO",
                        service_code="WATER_BILL",
                        customer_account_number="99887766",
                        bill_amount=Decimal("120.00"),
                        idempotency_key="idem-aqua-to",
                    )
                )
                assert timed_out.outcome is BillerOutcome.UNKNOWN
                assert timed_out.error_code == "TIMEOUT"

                with pytest.raises(BillerIntegrationError):
                    await slow_adapter.inquire(
                        BillerInquiryRequest(
                            biller_code="AQUACO",
                            service_code="WATER_BILL",
                            customer_account_number="99887766",
                        )
                    )
            finally:
                await slow_adapter.aclose()
        finally:
            reset_mock()

    asyncio.run(_run())
