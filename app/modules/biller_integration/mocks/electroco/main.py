# Owner: P3 | electroco mock service
"""ElectroCo REST/JSON mock service and BillerPort-compliant mock biller."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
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

MockScenarioMode = Literal["success", "refused", "error"]

app = FastAPI(title="ElectroCo Mock Biller (REST/JSON)")


@dataclass(slots=True)
class ElectroCoMockConfig:
    """Configurable fault-injection and latency settings for ElectroCo mock."""

    delay_seconds: float = 0.0
    mode: MockScenarioMode = "success"
    error_status_code: int = 500
    error_code: str = "BILLER_REFUSED"
    reason: str | None = None

    @classmethod
    def from_env(cls) -> ElectroCoMockConfig:
        raw_delay = os.environ.get("ELECTROCO_MOCK_DELAY_SECONDS", "0").strip()
        delay = max(0.0, float(raw_delay)) if raw_delay else 0.0
        raw_mode = os.environ.get("ELECTROCO_MOCK_MODE", "success").strip().lower()
        mode: MockScenarioMode = (
            raw_mode if raw_mode in ("success", "refused", "error") else "success"  # type: ignore[assignment]
        )
        raw_status = os.environ.get("ELECTROCO_MOCK_ERROR_STATUS", "500").strip()
        status_code = int(raw_status) if raw_status else 500
        error_code = (
            os.environ.get("ELECTROCO_MOCK_ERROR_CODE", "BILLER_REFUSED").strip()
            or "BILLER_REFUSED"
        )
        reason = os.environ.get("ELECTROCO_MOCK_REASON") or None
        return cls(
            delay_seconds=delay,
            mode=mode,
            error_status_code=status_code,
            error_code=error_code,
            reason=reason,
        )


_MOCK_CONFIG = ElectroCoMockConfig.from_env()


def get_mock_config() -> ElectroCoMockConfig:
    """Return the active global ElectroCo mock configuration."""
    return _MOCK_CONFIG


def configure_mock(
    *,
    delay_seconds: float | None = None,
    mode: MockScenarioMode | None = None,
    error_status_code: int | None = None,
    error_code: str | None = None,
    reason: str | None = None,
) -> ElectroCoMockConfig:
    """Update the active global ElectroCo mock configuration."""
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


def reset_mock() -> ElectroCoMockConfig:
    """Reset the global ElectroCo mock configuration to predictable defaults."""
    _MOCK_CONFIG.delay_seconds = 0.0
    _MOCK_CONFIG.mode = "success"
    _MOCK_CONFIG.error_status_code = 500
    _MOCK_CONFIG.error_code = "BILLER_REFUSED"
    _MOCK_CONFIG.reason = None
    return _MOCK_CONFIG


class _ElectroCoConfigUpdate(BaseModel):
    delay_seconds: float | None = Field(default=None, ge=0.0)
    mode: MockScenarioMode | None = None
    error_status_code: int | None = Field(default=None, ge=400, le=599)
    error_code: str | None = None
    reason: str | None = None


class _ElectroCoInquirePayload(BaseModel):
    service_code: str
    customer_account_number: str
    extra_fields: dict[str, str] = Field(default_factory=dict)


class _ElectroCoPayPayload(BaseModel):
    payment_reference: str
    service_code: str
    customer_account_number: str
    amount: str


def _resolve_request_config(request: Request) -> ElectroCoMockConfig:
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
        if normalized in ("success", "refused", "error"):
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

    return ElectroCoMockConfig(
        delay_seconds=delay,
        mode=mode,
        error_status_code=error_status,
        error_code=error_code,
        reason=reason,
    )


@app.get("/health")
def health() -> dict[str, str]:
    """Mock health endpoint."""
    return {"status": "ok", "biller": "ELECTROCO", "protocol": "REST_JSON"}


@app.get("/_mock/config")
def read_mock_config() -> dict[str, object]:
    """Inspect active ElectroCo mock latency and scenario settings."""
    return {
        "delay_seconds": _MOCK_CONFIG.delay_seconds,
        "mode": _MOCK_CONFIG.mode,
        "error_status_code": _MOCK_CONFIG.error_status_code,
        "error_code": _MOCK_CONFIG.error_code,
        "reason": _MOCK_CONFIG.reason,
    }


@app.post("/_mock/config")
def update_mock_config(payload: _ElectroCoConfigUpdate) -> dict[str, object]:
    """Configure ElectroCo mock latency, refusal, or HTTP error scenarios."""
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
    """Reset ElectroCo mock configuration back to default success behavior."""
    reset_mock()
    return read_mock_config()


@app.post("/inquire")
async def mock_inquire(
    payload: _ElectroCoInquirePayload,
    request: Request,
) -> JSONResponse:
    """Configurable REST/JSON bill inquiry mock response."""
    cfg = _resolve_request_config(request)
    if cfg.delay_seconds > 0:
        await asyncio.sleep(cfg.delay_seconds)

    if cfg.mode == "error":
        return JSONResponse(
            status_code=cfg.error_status_code,
            content={
                "error": "ElectroCo mock upstream error",
                "error_code": cfg.error_code or f"HTTP_{cfg.error_status_code}",
                "reason": cfg.reason or "ElectroCo service temporarily unavailable",
            },
        )

    if cfg.mode == "refused":
        return JSONResponse(
            status_code=200,
            content={
                "biller_code": "ELECTROCO",
                "service_code": payload.service_code,
                "customer_account_number": payload.customer_account_number,
                "is_payable": False,
                "reason": cfg.reason or "Meter account is not payable",
            },
        )

    suffix = payload.customer_account_number.strip()[-4:] or "0000"
    return JSONResponse(
        status_code=200,
        content={
            "biller_code": "ELECTROCO",
            "service_code": payload.service_code,
            "customer_account_number": payload.customer_account_number,
            "bill_amount": "250.00",
            "currency": "EGP",
            "biller_reference": f"ELC-INQ-{suffix}",
            "customer_name": "ElectroCo Mock Customer",
            "is_payable": True,
        },
    )


@app.post("/pay")
async def mock_pay(
    payload: _ElectroCoPayPayload,
    request: Request,
) -> JSONResponse:
    """Configurable REST/JSON synchronous payment mock response."""
    cfg = _resolve_request_config(request)
    if cfg.delay_seconds > 0:
        await asyncio.sleep(cfg.delay_seconds)

    if cfg.mode == "error":
        return JSONResponse(
            status_code=cfg.error_status_code,
            content={
                "error": "ElectroCo mock upstream error",
                "error_code": cfg.error_code or f"HTTP_{cfg.error_status_code}",
                "reason": cfg.reason or "ElectroCo upstream server error",
            },
        )

    if cfg.mode == "refused":
        return JSONResponse(
            status_code=422,
            content={
                "status": "failed",
                "biller_code": "ELECTROCO",
                "payment_reference": payload.payment_reference,
                "provider_reference": f"ELC-REJ-{payload.payment_reference}",
                "error_code": cfg.error_code or "BILLER_REFUSED",
                "reason": cfg.reason or "ElectroCo refused the payment",
            },
        )

    return JSONResponse(
        status_code=200,
        content={
            "status": "completed",
            "biller_code": "ELECTROCO",
            "payment_reference": payload.payment_reference,
            "provider_reference": f"ELC-PAY-{payload.payment_reference}",
            "amount": payload.amount,
            "currency": "EGP",
        },
    )


@app.get("/payments/{payment_reference}")
async def mock_query_status(
    payment_reference: str,
    request: Request,
) -> JSONResponse:
    """Configurable REST/JSON status query mock response."""
    cfg = _resolve_request_config(request)
    if cfg.delay_seconds > 0:
        await asyncio.sleep(cfg.delay_seconds)

    if cfg.mode == "error":
        return JSONResponse(
            status_code=cfg.error_status_code,
            content={
                "error": "ElectroCo mock upstream error",
                "error_code": cfg.error_code or f"HTTP_{cfg.error_status_code}",
                "reason": cfg.reason or "ElectroCo status query upstream error",
            },
        )

    if cfg.mode == "refused":
        return JSONResponse(
            status_code=422,
            content={
                "status": "failed",
                "biller_code": "ELECTROCO",
                "payment_reference": payment_reference,
                "provider_reference": f"ELC-REJ-{payment_reference}",
                "error_code": cfg.error_code or "BILLER_REFUSED",
                "reason": cfg.reason or "ElectroCo payment was refused",
            },
        )

    return JSONResponse(
        status_code=200,
        content={
            "status": "completed",
            "biller_code": "ELECTROCO",
            "payment_reference": payment_reference,
            "provider_reference": f"ELC-PAY-{payment_reference}",
        },
    )


class ElectroCoMockBiller(BillerPort):
    """Predictable in-process mock implementing BillerPort for ElectroCo (REST/JSON)."""

    _DEFAULT_BILL_AMOUNT = Decimal("250.00")

    def __init__(
        self,
        *,
        delay_seconds: float = 0.0,
        mode: MockScenarioMode = "success",
        error_code: str = "BILLER_REFUSED",
        reason: str | None = None,
    ) -> None:
        self.delay_seconds = max(0.0, delay_seconds)
        self.mode = mode
        self.error_code = error_code
        self.reason = reason

    @property
    def biller_code(self) -> str:
        return "ELECTROCO"

    async def inquire(self, request: BillerInquiryRequest) -> BillerInquiryResult:
        """Return a predictable normalized inquiry result."""
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        if self.mode == "error":
            raise BillerIntegrationError(
                self.reason or "ElectroCo mock upstream error"
            )
        if self.mode == "refused":
            return BillerInquiryResult(
                biller_code=self.biller_code,
                service_code=request.service_code,
                customer_account_number=request.customer_account_number,
                bill_amount=Decimal("0.00"),
                is_payable=False,
                reason=self.reason or "Meter account is not payable",
            )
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
        """Return a predictable synchronous normalized payment result."""
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        if self.mode == "error":
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=request.payment_reference,
                error_code=self.error_code or "HTTP_500",
                reason=self.reason or "ElectroCo mock upstream error",
            )
        if self.mode == "refused":
            return BillerPaymentResult(
                outcome=BillerOutcome.FAILED,
                biller_code=self.biller_code,
                payment_reference=request.payment_reference,
                error_code=self.error_code or "BILLER_REFUSED",
                reason=self.reason or "ElectroCo refused the payment",
            )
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
                reason=self.reason or "ElectroCo mock upstream error",
            )
        if self.mode == "refused":
            return BillerPaymentResult(
                outcome=BillerOutcome.FAILED,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=provider_reference,
                error_code=self.error_code or "BILLER_REFUSED",
                reason=self.reason or "ElectroCo refused the payment",
            )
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
