# Owner: P3 | topupnet mock service
"""TopUpNet async REST mock service and BillerPort-compliant mock biller."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

from fastapi import FastAPI, status
from pydantic import BaseModel

from app.modules.biller_integration.port import (
    BillerInquiryRequest,
    BillerInquiryResult,
    BillerOutcome,
    BillerPaymentRequest,
    BillerPaymentResult,
    BillerPort,
    NormalizedCallbackEvent,
)

app = FastAPI(title="TopUpNet Mock Biller (Async REST)")


class _TopUpNetInquirePayload(BaseModel):
    service_code: str
    customer_account_number: str


class _TopUpNetPayPayload(BaseModel):
    payment_reference: str
    service_code: str
    customer_account_number: str
    amount: str
    callback_url: str | None = None


@app.get("/health")
def health() -> dict[str, str]:
    """Mock health endpoint."""
    return {"status": "ok", "biller": "TOPUPNET", "protocol": "REST_ASYNC"}


@app.post("/inquire")
def mock_inquire(payload: _TopUpNetInquirePayload) -> dict[str, object]:
    """Predictable async REST bill inquiry mock response."""
    suffix = payload.customer_account_number.strip()[-4:] or "0000"
    return {
        "biller_code": "TOPUPNET",
        "service_code": payload.service_code,
        "customer_account_number": payload.customer_account_number,
        "bill_amount": "50.00",
        "currency": "EGP",
        "biller_reference": f"TUN-INQ-{suffix}",
        "customer_name": "TopUpNet Mock Subscriber",
        "is_payable": True,
    }


@app.post("/pay", status_code=status.HTTP_202_ACCEPTED)
def mock_pay(payload: _TopUpNetPayPayload) -> dict[str, object]:
    """Predictable async REST 202 Accepted mock response."""
    return {
        "status": "accepted",
        "biller_code": "TOPUPNET",
        "payment_reference": payload.payment_reference,
        "provider_reference": f"TUN-PAY-{payload.payment_reference}",
        "amount": payload.amount,
        "currency": "EGP",
        "message": "Accepted for asynchronous processing",
    }


@app.get("/payments/{payment_reference}")
def mock_query_status(payment_reference: str) -> dict[str, object]:
    """Predictable async REST status query mock response."""
    return {
        "status": "completed",
        "biller_code": "TOPUPNET",
        "payment_reference": payment_reference,
        "provider_reference": f"TUN-PAY-{payment_reference}",
    }


class TopUpNetMockBiller(BillerPort):
    """Predictable in-process mock implementing BillerPort for TopUpNet (Async REST)."""

    _DEFAULT_BILL_AMOUNT = Decimal("50.00")

    @property
    def biller_code(self) -> str:
        return "TOPUPNET"

    async def inquire(self, request: BillerInquiryRequest) -> BillerInquiryResult:
        """Return a predictable normalized inquiry result."""
        suffix = request.customer_account_number.strip()[-4:] or "0000"
        return BillerInquiryResult(
            biller_code=self.biller_code,
            service_code=request.service_code,
            customer_account_number=request.customer_account_number,
            bill_amount=self._DEFAULT_BILL_AMOUNT,
            currency="EGP",
            biller_reference=f"TUN-INQ-{suffix}",
            customer_name="TopUpNet Mock Subscriber",
            is_payable=True,
        )

    async def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
        """Return an ACCEPTED normalized result reflecting async dispatch."""
        return BillerPaymentResult(
            outcome=BillerOutcome.ACCEPTED,
            biller_code=self.biller_code,
            payment_reference=request.payment_reference,
            provider_reference=f"TUN-PAY-{request.payment_reference}",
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
            provider_reference=provider_reference or f"TUN-PAY-{payment_reference}",
        )

    def parse_callback(
        self,
        raw_body: bytes,
        headers: Mapping[str, str],
    ) -> NormalizedCallbackEvent:
        """Callback signature verification and deduplication belong to a later task."""
        _ = (raw_body, headers)
        raise NotImplementedError(
            "TopUpNet callback signature verification is not implemented in the Day 2 skeleton."
        )
