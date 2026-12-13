# Owner: P3 | electroco mock service
"""ElectroCo REST/JSON mock service and BillerPort-compliant mock biller."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

from fastapi import FastAPI
from pydantic import BaseModel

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

app = FastAPI(title="ElectroCo Mock Biller (REST/JSON)")


class _ElectroCoInquirePayload(BaseModel):
    service_code: str
    customer_account_number: str


class _ElectroCoPayPayload(BaseModel):
    payment_reference: str
    service_code: str
    customer_account_number: str
    amount: str


@app.get("/health")
def health() -> dict[str, str]:
    """Mock health endpoint."""
    return {"status": "ok", "biller": "ELECTROCO", "protocol": "REST_JSON"}


@app.post("/inquire")
def mock_inquire(payload: _ElectroCoInquirePayload) -> dict[str, object]:
    """Predictable REST/JSON bill inquiry mock response."""
    suffix = payload.customer_account_number.strip()[-4:] or "0000"
    return {
        "biller_code": "ELECTROCO",
        "service_code": payload.service_code,
        "customer_account_number": payload.customer_account_number,
        "bill_amount": "250.00",
        "currency": "EGP",
        "biller_reference": f"ELC-INQ-{suffix}",
        "customer_name": "ElectroCo Mock Customer",
        "is_payable": True,
    }


@app.post("/pay")
def mock_pay(payload: _ElectroCoPayPayload) -> dict[str, object]:
    """Predictable REST/JSON synchronous payment confirmation mock response."""
    return {
        "status": "completed",
        "biller_code": "ELECTROCO",
        "payment_reference": payload.payment_reference,
        "provider_reference": f"ELC-PAY-{payload.payment_reference}",
        "amount": payload.amount,
        "currency": "EGP",
    }


@app.get("/payments/{payment_reference}")
def mock_query_status(payment_reference: str) -> dict[str, object]:
    """Predictable REST/JSON status query mock response."""
    return {
        "status": "completed",
        "biller_code": "ELECTROCO",
        "payment_reference": payment_reference,
        "provider_reference": f"ELC-PAY-{payment_reference}",
    }


class ElectroCoMockBiller(BillerPort):
    """Predictable in-process mock implementing BillerPort for ElectroCo (REST/JSON)."""

    _DEFAULT_BILL_AMOUNT = Decimal("250.00")

    @property
    def biller_code(self) -> str:
        return "ELECTROCO"

    async def inquire(self, request: BillerInquiryRequest) -> BillerInquiryResult:
        """Return a predictable normalized inquiry result."""
        suffix = request.customer_account_number.strip()[-4:] or "0000"
        return BillerInquiryResult(
            biller_code=self.biller_code,
            service_code=request.service_code,
            customer_account_number=request.customer_account_number,
            bill_amount=self._DEFAULT_BILL_AMOUNT,
            currency="EGP",
            biller_reference=f"ELC-INQ-{suffix}",
            customer_name="ElectroCo Mock Customer",
            is_payable=True,
        )

    async def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
        """Return a predictable synchronous COMPLETED normalized payment result."""
        return BillerPaymentResult(
            outcome=BillerOutcome.COMPLETED,
            biller_code=self.biller_code,
            payment_reference=request.payment_reference,
            provider_reference=f"ELC-PAY-{request.payment_reference}",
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
            provider_reference=provider_reference or f"ELC-PAY-{payment_reference}",
        )

    def parse_callback(
        self,
        raw_body: bytes,
        headers: Mapping[str, str],
    ) -> NormalizedCallbackEvent:
        """ElectroCo is synchronous REST/JSON and does not support async callbacks."""
        _ = (raw_body, headers)
        raise BillerCallbackUnsupportedError(
            "ELECTROCO is a synchronous REST/JSON biller and does not support callbacks."
        )
