# Owner: P3 | aquaco mock service
"""AquaCo SOAP/XML mock service and BillerPort-compliant mock biller."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal
from xml.sax.saxutils import escape

from fastapi import FastAPI, Header, Request, Response
from pydantic import BaseModel, Field

from app.modules.biller_integration.port import (
    BillerCallbackUnsupportedError,
    BillerInquiryRequest,
    BillerInquiryResult,
    BillerIntegrationError,
    BillerOutcome,
    BillerPaymentRequest,
    BillerPaymentResult,
    BillerPort,
    NormalizedCallbackEvent,
)

AquaCoMockMode = Literal["success", "refused", "fault", "error"]

app = FastAPI(title="AquaCo Mock Biller (SOAP/XML)")


@dataclass(slots=True)
class AquaCoMockConfig:
    """Configurable latency, refusal, SOAP Fault, and HTTP error settings."""

    delay_seconds: float = 0.0
    mode: AquaCoMockMode = "success"
    error_status_code: int = 500
    error_code: str = "EXCEEDS_BILL"
    reason: str | None = None

    @classmethod
    def from_env(cls) -> AquaCoMockConfig:
        raw_delay = os.environ.get("AQUACO_MOCK_DELAY_SECONDS", "0").strip()
        delay = max(0.0, float(raw_delay)) if raw_delay else 0.0
        raw_mode = os.environ.get("AQUACO_MOCK_MODE", "success").strip().lower()
        mode: AquaCoMockMode = (
            raw_mode
            if raw_mode in ("success", "refused", "fault", "error")
            else "success"  # type: ignore[assignment]
        )
        raw_status = os.environ.get("AQUACO_MOCK_ERROR_STATUS", "500").strip()
        status_code = int(raw_status) if raw_status else 500
        error_code = (
            os.environ.get("AQUACO_MOCK_ERROR_CODE", "EXCEEDS_BILL").strip()
            or "EXCEEDS_BILL"
        )
        reason = os.environ.get("AQUACO_MOCK_REASON") or None
        return cls(
            delay_seconds=delay,
            mode=mode,
            error_status_code=status_code,
            error_code=error_code,
            reason=reason,
        )


_MOCK_CONFIG = AquaCoMockConfig.from_env()


def get_mock_config() -> AquaCoMockConfig:
    """Return the active global AquaCo mock configuration."""
    return _MOCK_CONFIG


def configure_mock(
    *,
    delay_seconds: float | None = None,
    mode: AquaCoMockMode | None = None,
    error_status_code: int | None = None,
    error_code: str | None = None,
    reason: str | None = None,
) -> AquaCoMockConfig:
    """Update the active global AquaCo mock configuration."""
    if delay_seconds is not None:
        if delay_seconds < 0:
            raise ValueError("delay_seconds must be non-negative.")
        _MOCK_CONFIG.delay_seconds = delay_seconds
    if mode is not None:
        _MOCK_CONFIG.mode = mode
    if error_status_code is not None:
        _MOCK_CONFIG.error_status_code = error_status_code
    if error_code is not None:
        _MOCK_CONFIG.error_code = error_code
    if reason is not None:
        _MOCK_CONFIG.reason = reason
    return _MOCK_CONFIG


def reset_mock() -> AquaCoMockConfig:
    """Reset the global AquaCo mock configuration to default success behavior."""
    _MOCK_CONFIG.delay_seconds = 0.0
    _MOCK_CONFIG.mode = "success"
    _MOCK_CONFIG.error_status_code = 500
    _MOCK_CONFIG.error_code = "EXCEEDS_BILL"
    _MOCK_CONFIG.reason = None
    return _MOCK_CONFIG


class _AquaCoConfigUpdate(BaseModel):
    delay_seconds: float | None = Field(default=None, ge=0.0)
    mode: AquaCoMockMode | None = None
    error_status_code: int | None = Field(default=None, ge=400, le=599)
    error_code: str | None = None
    reason: str | None = None


def _resolve_request_config(request: Request) -> AquaCoMockConfig:
    delay = _MOCK_CONFIG.delay_seconds
    mode = _MOCK_CONFIG.mode
    error_status = _MOCK_CONFIG.error_status_code
    error_code = _MOCK_CONFIG.error_code
    reason = _MOCK_CONFIG.reason

    raw_delay = request.headers.get("X-Mock-Delay-Seconds")
    if raw_delay is not None:
        delay = max(0.0, float(raw_delay))
    raw_mode = request.headers.get("X-Mock-Mode")
    if raw_mode is not None:
        normalized = raw_mode.strip().lower()
        if normalized in ("success", "refused", "fault", "error"):
            mode = normalized  # type: ignore[assignment]
    raw_status = request.headers.get("X-Mock-Status-Code")
    if raw_status is not None:
        error_status = int(raw_status)
    raw_err_code = request.headers.get("X-Mock-Error-Code")
    if raw_err_code is not None:
        error_code = raw_err_code
    raw_reason = request.headers.get("X-Mock-Reason")
    if raw_reason is not None:
        reason = raw_reason

    return AquaCoMockConfig(
        delay_seconds=delay,
        mode=mode,
        error_status_code=error_status,
        error_code=error_code,
        reason=reason,
    )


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


@app.get("/_mock/config")
def read_mock_config() -> dict[str, object]:
    """Inspect active AquaCo mock latency and scenario settings."""
    return {
        "delay_seconds": _MOCK_CONFIG.delay_seconds,
        "mode": _MOCK_CONFIG.mode,
        "error_status_code": _MOCK_CONFIG.error_status_code,
        "error_code": _MOCK_CONFIG.error_code,
        "reason": _MOCK_CONFIG.reason,
    }


@app.post("/_mock/config")
def update_mock_config(payload: _AquaCoConfigUpdate) -> dict[str, object]:
    """Configure AquaCo mock latency, refusal, SOAP Fault, or HTTP error scenarios."""
    configure_mock(
        delay_seconds=payload.delay_seconds,
        mode=payload.mode,
        error_status_code=payload.error_status_code,
        error_code=payload.error_code,
        reason=payload.reason,
    )
    return read_mock_config()


@app.post("/_mock/reset")
def reset_mock_endpoint() -> dict[str, object]:
    """Reset AquaCo mock configuration back to default success behavior."""
    reset_mock()
    return read_mock_config()


@app.post("/soap")
async def mock_soap_endpoint(
    request: Request,
    soap_action: str | None = Header(default=None, alias="SOAPAction"),
) -> Response:
    """Configurable SOAP/XML endpoint returning canned envelopes per SOAP action."""
    cfg = _resolve_request_config(request)
    if cfg.delay_seconds > 0:
        await asyncio.sleep(cfg.delay_seconds)

    raw_text = (await request.body()).decode("utf-8", errors="replace")
    action = (soap_action or "").strip('"').lower()
    is_inquiry = "inquire" in action or "InquireBill" in raw_text
    is_query = "query" in action or "QueryPaymentStatus" in raw_text

    if cfg.mode == "error":
        err_msg = escape(cfg.reason or "AquaCo upstream SOAP server error")
        return Response(
            content=f"<ServerError><Message>{err_msg}</Message></ServerError>",
            status_code=cfg.error_status_code,
            media_type="application/xml",
        )

    if cfg.mode == "fault":
        fault_code = escape(cfg.error_code or "soap:Server")
        fault_string = escape(cfg.reason or "AquaCo SOAP processing fault")
        fault_body = (
            "<soap:Fault>"
            f"<faultcode>{fault_code}</faultcode>"
            f"<faultstring>{fault_string}</faultstring>"
            "</soap:Fault>"
        )
        return Response(
            content=_soap_envelope(fault_body),
            status_code=200,
            media_type="application/xml",
        )

    if cfg.mode == "refused":
        err_code = escape(cfg.error_code or "EXCEEDS_BILL")
        if is_inquiry:
            reason = escape(cfg.reason or "Water account is closed or not payable")
            xml_body = (
                "<InquireBillResponse>"
                "<BillerCode>AQUACO</BillerCode>"
                "<IsPayable>false</IsPayable>"
                f"<Reason>{reason}</Reason>"
                "</InquireBillResponse>"
            )
        elif is_query:
            reason = escape(cfg.reason or "Amount exceeds bill amount")
            xml_body = (
                "<QueryPaymentStatusResponse>"
                "<BillerCode>AQUACO</BillerCode>"
                "<Status>rejected</Status>"
                f"<ErrorCode>{err_code}</ErrorCode>"
                f"<Reason>{reason}</Reason>"
                "</QueryPaymentStatusResponse>"
            )
        else:
            reason = escape(cfg.reason or "Amount exceeds bill amount")
            xml_body = (
                "<PayBillResponse>"
                "<BillerCode>AQUACO</BillerCode>"
                "<Status>rejected</Status>"
                f"<ErrorCode>{err_code}</ErrorCode>"
                f"<Reason>{reason}</Reason>"
                "</PayBillResponse>"
            )
        return Response(content=_soap_envelope(xml_body), media_type="application/xml")

    if is_inquiry:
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
    elif is_query:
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

    def __init__(
        self,
        *,
        delay_seconds: float = 0.0,
        mode: AquaCoMockMode = "success",
        error_code: str = "EXCEEDS_BILL",
        reason: str | None = None,
    ) -> None:
        self.delay_seconds = max(0.0, delay_seconds)
        self.mode = mode
        self.error_code = error_code
        self.reason = reason

    @property
    def biller_code(self) -> str:
        return "AQUACO"

    async def inquire(self, request: BillerInquiryRequest) -> BillerInquiryResult:
        """Return a predictable normalized inquiry result."""
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        if self.mode in ("error", "fault"):
            raise BillerIntegrationError(
                self.reason or "AquaCo SOAP mock upstream error"
            )
        if self.mode == "refused":
            return BillerInquiryResult(
                biller_code=self.biller_code,
                service_code=request.service_code,
                customer_account_number=request.customer_account_number,
                bill_amount=Decimal("0.00"),
                is_payable=False,
                reason=self.reason or "Water account is not payable",
            )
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
        """Return a predictable synchronous normalized payment result."""
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        if self.mode == "error":
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=request.payment_reference,
                error_code=self.error_code or "HTTP_500",
                reason=self.reason or "AquaCo mock upstream error",
            )
        if self.mode in ("refused", "fault"):
            return BillerPaymentResult(
                outcome=BillerOutcome.FAILED,
                biller_code=self.biller_code,
                payment_reference=request.payment_reference,
                error_code=self.error_code or "EXCEEDS_BILL",
                reason=self.reason or "Amount exceeds bill amount",
            )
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
        """Return a predictable status check result."""
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        if self.mode == "error":
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=provider_reference,
                error_code=self.error_code or "HTTP_500",
                reason=self.reason or "AquaCo mock upstream error",
            )
        if self.mode in ("refused", "fault"):
            return BillerPaymentResult(
                outcome=BillerOutcome.FAILED,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=provider_reference,
                error_code=self.error_code or "EXCEEDS_BILL",
                reason=self.reason or "Amount exceeds bill amount",
            )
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
