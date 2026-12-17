# Owner: P3 | topupnet adapter tests
"""Deterministic unit and mock-transport tests for TopUpNetAdapter."""

from __future__ import annotations

import asyncio
from decimal import Decimal

import httpx
import pytest

from app.modules.biller_integration import (
    BillerAdapterFactory,
    BillerInquiryRequest,
    BillerIntegrationError,
    BillerOutcome,
    BillerPaymentRequest,
    BillerPort,
    CallbackVerificationError,
)
from app.modules.biller_integration.adapters.topupnet import (
    TopUpNetAdapter,
    UnconfiguredCallbackVerifier,
)
from app.modules.biller_integration.mocks.topupnet import app as topupnet_mock_app
from app.modules.biller_integration.mocks.topupnet.main import (
    configure_mock,
    reset_mock,
)


def test_topupnet_adapter_works_against_async_mock_service_and_factory() -> None:
    adapter = TopUpNetAdapter(
        base_url="http://topupnet.mock",
        transport=httpx.ASGITransport(app=topupnet_mock_app),
    )
    assert isinstance(adapter, BillerPort)
    assert BillerAdapterFactory([adapter]).get_adapter("TOPUPNET") is adapter

    async def _run() -> None:
        try:
            inq = await adapter.inquire(
                BillerInquiryRequest(
                    biller_code="TOPUPNET",
                    service_code="PREPAID_TOPUP",
                    customer_account_number="01012345678",
                )
            )
            assert inq.biller_code == "TOPUPNET"
            assert inq.bill_amount == Decimal("50.00")
            assert inq.is_payable is True

            pay_res = await adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-TUN-100",
                    biller_code="TOPUPNET",
                    service_code="PREPAID_TOPUP",
                    customer_account_number="01012345678",
                    bill_amount=Decimal("50.00"),
                    idempotency_key="idem-tun-100",
                    callback_url="https://paylink.local/api/v1/callbacks/topupnet",
                )
            )
            assert pay_res.outcome is BillerOutcome.ACCEPTED
            assert pay_res.provider_reference == "TUN-PAY-PAY-TUN-100"

            status_res = await adapter.query_status("PAY-TUN-100")
            assert status_res.outcome is BillerOutcome.COMPLETED
        finally:
            await adapter.aclose()

    asyncio.run(_run())

    assert isinstance(adapter._signature_verifier, UnconfiguredCallbackVerifier)
    with pytest.raises(CallbackVerificationError):
        adapter.parse_callback(b"{}", {})


def test_topupnet_inquire_false_is_payable_and_mock_modes() -> None:
    transport = httpx.ASGITransport(app=topupnet_mock_app)

    async def _run() -> None:
        try:
            configure_mock(
                mode="refused",
                error_code="SUBSCRIBER_BARRED",
                reason="Prepaid line suspended",
            )
            adapter = TopUpNetAdapter(
                base_url="http://topupnet.mock",
                transport=transport,
                timeout_seconds=1.0,
            )
            try:
                inq = await adapter.inquire(
                    BillerInquiryRequest(
                        biller_code="TOPUPNET",
                        service_code="PREPAID_TOPUP",
                        customer_account_number="01012345678",
                    )
                )
                assert inq.is_payable is False
                assert inq.bill_amount == Decimal("0.00")
                assert inq.reason == "Prepaid line suspended"

                pay_res = await adapter.pay(
                    BillerPaymentRequest(
                        payment_reference="PAY-TUN-REF",
                        biller_code="TOPUPNET",
                        service_code="PREPAID_TOPUP",
                        customer_account_number="01012345678",
                        bill_amount=Decimal("50.00"),
                        idempotency_key="idem-tun-ref",
                    )
                )
                assert pay_res.outcome is BillerOutcome.FAILED
                assert pay_res.error_code == "SUBSCRIBER_BARRED"
            finally:
                await adapter.aclose()

            configure_mock(mode="error", error_status_code=503, reason="Gateway down")
            adapter = TopUpNetAdapter(
                base_url="http://topupnet.mock",
                transport=transport,
                timeout_seconds=1.0,
            )
            try:
                err_pay = await adapter.pay(
                    BillerPaymentRequest(
                        payment_reference="PAY-TUN-503",
                        biller_code="TOPUPNET",
                        service_code="PREPAID_TOPUP",
                        customer_account_number="01012345678",
                        bill_amount=Decimal("50.00"),
                        idempotency_key="idem-tun-503",
                    )
                )
                assert err_pay.outcome is BillerOutcome.UNKNOWN
                assert err_pay.error_code == "HTTP_503"
            finally:
                await adapter.aclose()

            configure_mock(mode="accepted", delay_seconds=0.30)
            slow_adapter = TopUpNetAdapter(
                base_url="http://topupnet.mock",
                transport=transport,
                timeout_seconds=0.05,
            )
            try:
                timed_out = await slow_adapter.pay(
                    BillerPaymentRequest(
                        payment_reference="PAY-TUN-TO",
                        biller_code="TOPUPNET",
                        service_code="PREPAID_TOPUP",
                        customer_account_number="01012345678",
                        bill_amount=Decimal("50.00"),
                        idempotency_key="idem-tun-to",
                    )
                )
                assert timed_out.outcome is BillerOutcome.UNKNOWN
                assert timed_out.error_code == "TIMEOUT"
            finally:
                await slow_adapter.aclose()
        finally:
            reset_mock()

    asyncio.run(_run())


def test_topupnet_adapter_handles_outcomes_timeouts_and_network_failures() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/inquire":
            return httpx.Response(404, json={"reason": "Subscriber not found"})
        if request.url.path == "/pay":
            idem = request.headers.get("Idempotency-Key")
            if idem == "idem-timeout":
                raise httpx.ReadTimeout("Timeout", request=request)
            if idem == "idem-neterr":
                raise httpx.ConnectError("Network down", request=request)
            if idem == "idem-fail":
                return httpx.Response(
                    400,
                    json={"status": "failed", "error_code": "INVALID_MSISDN", "reason": "Bad number"},
                )
            if idem == "idem-pending":
                return httpx.Response(
                    202,
                    json={"status": "pending", "provider_reference": "TUN-P1"},
                )
            if idem == "idem-unknown":
                return httpx.Response(503, json={"error": "Busy"})
            return httpx.Response(
                200,
                json={"status": "completed", "provider_reference": "TUN-C1", "amount": "50.00"},
            )
        return httpx.Response(200, text="{bad-json")

    adapter = TopUpNetAdapter(
        base_url="http://topupnet.test",
        api_key="test-token",
        transport=httpx.MockTransport(_handler),
    )

    async def _run() -> None:
        try:
            inq = await adapter.inquire(
                BillerInquiryRequest(
                    biller_code="TOPUPNET",
                    service_code="PREPAID_TOPUP",
                    customer_account_number="01000000000",
                )
            )
            assert inq.is_payable is False
            assert inq.reason == "Subscriber not found"

            rejected = await adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-1",
                    biller_code="TOPUPNET",
                    service_code="PREPAID_TOPUP",
                    customer_account_number="01012345678",
                    bill_amount=Decimal("50.00"),
                    idempotency_key="idem-fail",
                )
            )
            assert rejected.outcome is BillerOutcome.FAILED
            assert rejected.error_code == "INVALID_MSISDN"

            pending = await adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-2",
                    biller_code="TOPUPNET",
                    service_code="PREPAID_TOPUP",
                    customer_account_number="01012345678",
                    bill_amount=Decimal("50.00"),
                    idempotency_key="idem-pending",
                )
            )
            assert pending.outcome is BillerOutcome.ACCEPTED

            timed_out = await adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-3",
                    biller_code="TOPUPNET",
                    service_code="PREPAID_TOPUP",
                    customer_account_number="01012345678",
                    bill_amount=Decimal("50.00"),
                    idempotency_key="idem-timeout",
                )
            )
            assert timed_out.outcome is BillerOutcome.UNKNOWN
            assert timed_out.error_code == "TIMEOUT"

            net_err = await adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-4",
                    biller_code="TOPUPNET",
                    service_code="PREPAID_TOPUP",
                    customer_account_number="01012345678",
                    bill_amount=Decimal("50.00"),
                    idempotency_key="idem-neterr",
                )
            )
            assert net_err.outcome is BillerOutcome.UNKNOWN
            assert net_err.error_code == "NETWORK_ERROR"

            server_err = await adapter.pay(
                BillerPaymentRequest(
                    payment_reference="PAY-5",
                    biller_code="TOPUPNET",
                    service_code="PREPAID_TOPUP",
                    customer_account_number="01012345678",
                    bill_amount=Decimal("50.00"),
                    idempotency_key="idem-unknown",
                )
            )
            assert server_err.outcome is BillerOutcome.UNKNOWN
            assert server_err.error_code == "HTTP_503"

            bad_json_status = await adapter.query_status("PAY-6")
            assert bad_json_status.outcome is BillerOutcome.UNKNOWN
            assert bad_json_status.error_code == "INVALID_RESPONSE"
        finally:
            await adapter.aclose()

    asyncio.run(_run())


def test_topupnet_adapter_raises_on_inquiry_network_failure() -> None:
    def _fail(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("unreachable")

    adapter = TopUpNetAdapter(
        base_url="http://topupnet.test",
        transport=httpx.MockTransport(_fail),
    )

    async def _run() -> None:
        try:
            with pytest.raises(BillerIntegrationError):
                await adapter.inquire(
                    BillerInquiryRequest(
                        biller_code="TOPUPNET",
                        service_code="PREPAID_TOPUP",
                        customer_account_number="01012345678",
                    )
                )
        finally:
            await adapter.aclose()

    asyncio.run(_run())
