# Owner: P3 | biller integration mock tests
"""Focused unit tests for ElectroCo, AquaCo, and TopUpNet Day 2 mocks."""

from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.modules.biller_integration import (
    BillerCallbackUnsupportedError,
    BillerInquiryRequest,
    BillerOutcome,
    BillerPaymentRequest,
    BillerPort,
)
from app.modules.biller_integration.mocks import (
    AquaCoMockBiller,
    ElectroCoMockBiller,
    TopUpNetMockBiller,
    build_mock_biller_factory,
)
from app.modules.biller_integration.mocks.aquaco import app as aquaco_app
from app.modules.biller_integration.mocks.electroco import app as electroco_app
from app.modules.biller_integration.mocks.topupnet import app as topupnet_app


def test_mock_billers_implement_biller_port_and_register_in_factory() -> None:
    factory = build_mock_biller_factory()
    assert factory.list_billers() == ("AQUACO", "ELECTROCO", "TOPUPNET")

    for code in ("ELECTROCO", "AQUACO", "TOPUPNET"):
        biller = factory.get_adapter(code)
        assert isinstance(biller, BillerPort)
        assert biller.biller_code == code


def test_mock_billers_return_normalized_inquiry_and_payment_results() -> None:
    electroco = ElectroCoMockBiller()
    aquaco = AquaCoMockBiller()
    topupnet = TopUpNetMockBiller()

    elec_inq = asyncio.run(
        electroco.inquire(
            BillerInquiryRequest(
                biller_code="ELECTROCO",
                service_code="POSTPAID_ELECTRICITY",
                customer_account_number="1234567890",
            )
        )
    )
    assert elec_inq.biller_code == "ELECTROCO"
    assert elec_inq.bill_amount == Decimal("250.00")
    assert elec_inq.is_payable is True

    elec_pay = asyncio.run(
        electroco.pay(
            BillerPaymentRequest(
                payment_reference="PAY-ELC-1",
                biller_code="ELECTROCO",
                service_code="POSTPAID_ELECTRICITY",
                customer_account_number="1234567890",
                bill_amount=Decimal("250.00"),
                idempotency_key="idem-elc-1",
            )
        )
    )
    assert elec_pay.outcome is BillerOutcome.COMPLETED
    assert elec_pay.provider_reference == "ELC-PAY-PAY-ELC-1"

    aqua_pay = asyncio.run(
        aquaco.pay(
            BillerPaymentRequest(
                payment_reference="PAY-AQUA-1",
                biller_code="AQUACO",
                service_code="WATER_BILL",
                customer_account_number="99887766",
                bill_amount=Decimal("120.00"),
                idempotency_key="idem-aqua-1",
            )
        )
    )
    assert aqua_pay.outcome is BillerOutcome.COMPLETED
    assert aqua_pay.provider_reference == "AQUA-PAY-PAY-AQUA-1"

    tun_pay = asyncio.run(
        topupnet.pay(
            BillerPaymentRequest(
                payment_reference="PAY-TUN-1",
                biller_code="TOPUPNET",
                service_code="PREPAID_TOPUP",
                customer_account_number="01012345678",
                bill_amount=Decimal("50.00"),
                idempotency_key="idem-tun-1",
            )
        )
    )
    assert tun_pay.outcome is BillerOutcome.ACCEPTED
    assert tun_pay.provider_reference == "TUN-PAY-PAY-TUN-1"

    tun_status = asyncio.run(topupnet.query_status("PAY-TUN-1"))
    assert tun_status.outcome is BillerOutcome.COMPLETED

    with pytest.raises(BillerCallbackUnsupportedError):
        electroco.parse_callback(b"{}", {})
    with pytest.raises(BillerCallbackUnsupportedError):
        aquaco.parse_callback(b"<xml/>", {})
    with pytest.raises(NotImplementedError):
        topupnet.parse_callback(b"{}", {})


def test_mock_fastapi_services_respond_with_expected_protocols() -> None:
    electroco_client = TestClient(electroco_app)
    assert electroco_client.get("/health").json()["protocol"] == "REST_JSON"
    elec_res = electroco_client.post(
        "/pay",
        json={
            "payment_reference": "PAY-1",
            "service_code": "POSTPAID_ELECTRICITY",
            "customer_account_number": "1234567890",
            "amount": "250.00",
        },
    )
    assert elec_res.status_code == 200
    assert elec_res.json()["status"] == "completed"

    aquaco_client = TestClient(aquaco_app)
    assert aquaco_client.get("/health").json()["protocol"] == "SOAP_XML"
    aqua_res = aquaco_client.post(
        "/soap",
        content=b"<soap:Envelope><soap:Body><InquireBill/></soap:Body></soap:Envelope>",
        headers={"SOAPAction": "InquireBill"},
    )
    assert aqua_res.status_code == 200
    assert "application/xml" in aqua_res.headers["content-type"]
    assert "<InquireBillResponse>" in aqua_res.text

    topupnet_client = TestClient(topupnet_app)
    assert topupnet_client.get("/health").json()["protocol"] == "REST_ASYNC"
    tun_res = topupnet_client.post(
        "/pay",
        json={
            "payment_reference": "PAY-2",
            "service_code": "PREPAID_TOPUP",
            "customer_account_number": "01012345678",
            "amount": "50.00",
        },
    )
    assert tun_res.status_code == 202
    assert tun_res.json()["status"] == "accepted"
