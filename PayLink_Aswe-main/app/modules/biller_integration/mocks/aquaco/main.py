# Owner: P3 | aquaco mock service
"""AquaCo SOAP/XML mock service and BillerPort-compliant mock biller."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from xml.sax.saxutils import escape

from fastapi import FastAPI, Header, Request, Response

from app.modules.biller_integration.port import (
    BillerCallbackUnsupportedError,
    BillerInquiryRequest,
    BillerInquiryResult,
    BillerOutcome,
    BillerPaymentRequest,
    BillerPaymentResult,
    BillerPort,
    NormalizedCallbackEvent,
)

app = FastAPI(title="AquaCo Mock Biller (SOAP/XML)")


def _soap_envelope(body_xml: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
        f"<soap:Body>{body_xml}</soap:Body>"
        "</soap:Envelope>"
    )


@app.get("/health")
def health() -> dict[str, str]:
    """Mock health endpoint."""
    return {"status": "ok", "biller": "AQUACO", "protocol": "SOAP_XML"}


@app.post("/soap")
async def mock_soap_endpoint(
    request: Request,
    soap_action: str | None = Header(default=None, alias="SOAPAction"),
) -> Response:
    """Predictable SOAP/XML endpoint returning canned envelopes per SOAP action."""
    raw_text = (await request.body()).decode("utf-8", errors="replace")
    action = (soap_action or "").strip('"').lower()

    if "inquire" in action or "InquireBill" in raw_text:
        xml_body = (
            "<InquireBillResponse>"
            "<BillerCode>AQUACO</BillerCode>"
            "<BillAmount>120.00</BillAmount>"
            "<Currency>EGP</Currency>"
            "<BillerReference>AQUA-INQ-0001</BillerReference>"
            "<CustomerName>AquaCo Mock Customer</CustomerName>"
            "<IsPayable>true</IsPayable>"
            "</InquireBillResponse>"
        )
    elif "query" in action or "QueryPaymentStatus" in raw_text:
        xml_body = (
            "<QueryPaymentStatusResponse>"
            "<BillerCode>AQUACO</BillerCode>"
            "<Status>completed</Status>"
            "<ProviderReference>AQUA-PAY-MOCK</ProviderReference>"
            "</QueryPaymentStatusResponse>"
        )
    else:
        safe_action = escape(action or "PayBill")
        xml_body = (
            "<PayBillResponse>"
            "<BillerCode>AQUACO</BillerCode>"
            f"<Action>{safe_action}</Action>"
            "<Status>completed</Status>"
            "<ProviderReference>AQUA-PAY-MOCK</ProviderReference>"
            "<Currency>EGP</Currency>"
            "</PayBillResponse>"
        )
    return Response(content=_soap_envelope(xml_body), media_type="application/xml")


class AquaCoMockBiller(BillerPort):
    """Predictable in-process mock implementing BillerPort for AquaCo (SOAP/XML)."""

    _DEFAULT_BILL_AMOUNT = Decimal("120.00")

    @property
    def biller_code(self) -> str:
        return "AQUACO"

    async def inquire(self, request: BillerInquiryRequest) -> BillerInquiryResult:
        """Return a predictable normalized inquiry result."""
        suffix = request.customer_account_number.strip()[-4:] or "0000"
        return BillerInquiryResult(
            biller_code=self.biller_code,
            service_code=request.service_code,
            customer_account_number=request.customer_account_number,
            bill_amount=self._DEFAULT_BILL_AMOUNT,
            currency="EGP",
            biller_reference=f"AQUA-INQ-{suffix}",
            customer_name="AquaCo Mock Customer",
            is_payable=True,
        )

    async def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
        """Return a predictable synchronous COMPLETED normalized payment result."""
        return BillerPaymentResult(
            outcome=BillerOutcome.COMPLETED,
            biller_code=self.biller_code,
            payment_reference=request.payment_reference,
            provider_reference=f"AQUA-PAY-{request.payment_reference}",
            amount=request.bill_amount,
            currency=request.currency,
        )

    async def query_status(
        self,
        payment_reference: str,
        provider_reference: str | None = None,
    ) -> BillerPaymentResult:
        """Return a predictable COMPLETED status check result."""
        return BillerPaymentResult(
            outcome=BillerOutcome.COMPLETED,
            biller_code=self.biller_code,
            payment_reference=payment_reference,
            provider_reference=provider_reference or f"AQUA-PAY-{payment_reference}",
        )

    def parse_callback(
        self,
        raw_body: bytes,
        headers: Mapping[str, str],
    ) -> NormalizedCallbackEvent:
        """AquaCo is synchronous SOAP/XML and does not support async callbacks."""
        _ = (raw_body, headers)
        raise BillerCallbackUnsupportedError(
            "AQUACO is a synchronous SOAP/XML biller and does not support callbacks."
        )
