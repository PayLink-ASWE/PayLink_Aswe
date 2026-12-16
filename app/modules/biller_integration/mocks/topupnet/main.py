# Owner: P3 | topupnet mock service
"""TopUpNet async REST mock service and BillerPort-compliant mock biller."""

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
    BillerInquiryRequest,
    BillerInquiryResult,
    BillerIntegrationError,
    BillerOutcome,
    BillerPaymentRequest,
    BillerPaymentResult,
    BillerPort,
    NormalizedCallbackEvent,
)

TopUpNetMockMode = Literal["accepted", "completed", "refused", "error"]

app = FastAPI(title="TopUpNet Mock Biller (Async REST)")


@dataclass(slots=True)
class TopUpNetMockConfig:
    """Configurable latency, acceptance, refusal, and error settings."""

    delay_seconds: float = 0.0
    mode: TopUpNetMockMode = "accepted"
    error_status_code: int = 500
    error_code: str = "SUBSCRIBER_BARRED"
    reason: str | None = None

    @classmethod
    def from_env(cls) -> TopUpNetMockConfig:
        raw_delay = os.environ.get("TOPUPNET_MOCK_DELAY_SECONDS", "0").strip()
        delay = max(0.0, float(raw_delay)) if raw_delay else 0.0
        raw_mode = os.environ.get("TOPUPNET_MOCK_MODE", "accepted").strip().lower()
        mode: TopUpNetMockMode = (
            raw_mode
            if raw_mode in ("accepted", "completed", "refused", "error")
            else "accepted"  # type: ignore[assignment]
        )
        raw_status = os.environ.get("TOPUPNET_MOCK_ERROR_STATUS", "500").strip()
        status_code = int(raw_status) if raw_status else 500
        error_code = (
            os.environ.get("TOPUPNET_MOCK_ERROR_CODE", "SUBSCRIBER_BARRED").strip()
            or "SUBSCRIBER_BARRED"
        )
        reason = os.environ.get("TOPUPNET_MOCK_REASON") or None
        return cls(
            delay_seconds=delay,
            mode=mode,
            error_status_code=status_code,
            error_code=error_code,
            reason=reason,
        )


_MOCK_CONFIG = TopUpNetMockConfig.from_env()


def get_mock_config() -> TopUpNetMockConfig:
    """Return the active global TopUpNet mock configuration."""
    return _MOCK_CONFIG


def configure_mock(
    *,
    delay_seconds: float | None = None,
    mode: TopUpNetMockMode | None = None,
    error_status_code: int | None = None,
    error_code: str | None = None,
    reason: str | None = None,
) -> TopUpNetMockConfig:
    """Update the active global TopUpNet mock configuration."""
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


def reset_mock() -> TopUpNetMockConfig:
    """Reset the global TopUpNet mock configuration to default async behavior."""
    _MOCK_CONFIG.delay_seconds = 0.0
    _MOCK_CONFIG.mode = "accepted"
    _MOCK_CONFIG.error_status_code = 500
    _MOCK_CONFIG.error_code = "SUBSCRIBER_BARRED"
    _MOCK_CONFIG.reason = None
    return _MOCK_CONFIG


class _TopUpNetConfigUpdate(BaseModel):
    delay_seconds: float | None = Field(default=None, ge=0.0)
    mode: TopUpNetMockMode | None = None
    error_status_code: int | None = Field(default=None, ge=400, le=599)
    error_code: str | None = None
    reason: str | None = None


class _TopUpNetInquirePayload(BaseModel):
    service_code: str
    customer_account_number: str
    extra_fields: dict[str, str] = Field(default_factory=dict)


class _TopUpNetPayPayload(BaseModel):
    payment_reference: str
    service_code: str
    customer_account_number: str
    amount: str
    callback_url: str | None = None


def _resolve_request_config(request: Request) -> TopUpNetMockConfig:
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
        if normalized in ("accepted", "completed", "refused", "error"):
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

    return TopUpNetMockConfig(
        delay_seconds=delay,
        mode=mode,
        error_status_code=error_status,
        error_code=error_code,
        reason=reason,
    )


@app.get("/health")
def health() -> dict[str, str]:
    """Mock health endpoint."""
    return {"status": "ok", "biller": "TOPUPNET", "protocol": "REST_ASYNC"}


@app.get("/_mock/config")
def read_mock_config() -> dict[str, object]:
    """Inspect active TopUpNet mock latency and scenario settings."""
    return {
        "delay_seconds": _MOCK_CONFIG.delay_seconds,
        "mode": _MOCK_CONFIG.mode,
        "error_status_code": _MOCK_CONFIG.error_status_code,
        "error_code": _MOCK_CONFIG.error_code,
        "reason": _MOCK_CONFIG.reason,
    }


@app.post("/_mock/config")
def update_mock_config(payload: _TopUpNetConfigUpdate) -> dict[str, object]:
    """Configure TopUpNet mock latency, refusal, or HTTP error scenarios."""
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
    """Reset TopUpNet mock configuration back to default accepted behavior."""
    reset_mock()
    return read_mock_config()


@app.post("/inquire")
async def mock_inquire(
    payload: _TopUpNetInquirePayload,
    request: Request,
) -> JSONResponse:
    """Configurable async REST bill inquiry mock response."""
    cfg = _resolve_request_config(request)
    if cfg.delay_seconds > 0:
        await asyncio.sleep(cfg.delay_seconds)

    if cfg.mode == "error":
        return JSONResponse(
            status_code=cfg.error_status_code,
            content={
                "error": "TopUpNet mock upstream error",
                "error_code": cfg.error_code or f"HTTP_{cfg.error_status_code}",
                "reason": cfg.reason or "TopUpNet service temporarily unavailable",
            },
        )

    if cfg.mode == "refused":
        return JSONResponse(
            status_code=200,
            content={
                "biller_code": "TOPUPNET",
                "service_code": payload.service_code,
                "customer_account_number": payload.customer_account_number,
                "is_payable": False,
                "reason": cfg.reason or "Mobile subscriber is not eligible",
            },
        )

    suffix = payload.customer_account_number.strip()[-4:] or "0000"
    return JSONResponse(
        status_code=200,
        content={
            "biller_code": "TOPUPNET",
            "service_code": payload.service_code,
            "customer_account_number": payload.customer_account_number,
            "bill_amount": "50.00",
            "currency": "EGP",
            "biller_reference": f"TUN-INQ-{suffix}",
            "customer_name": "TopUpNet Mock Subscriber",
            "is_payable": True,
        },
    )


@app.post("/pay")
async def mock_pay(
    payload: _TopUpNetPayPayload,
    request: Request,
) -> JSONResponse:
    """Configurable async REST payment mock response (defaults to 202 Accepted)."""
    cfg = _resolve_request_config(request)
    if cfg.delay_seconds > 0:
        await asyncio.sleep(cfg.delay_seconds)

    if cfg.mode == "error":
        return JSONResponse(
            status_code=cfg.error_status_code,
            content={
                "error": "TopUpNet mock upstream error",
                "error_code": cfg.error_code or f"HTTP_{cfg.error_status_code}",
                "reason": cfg.reason or "TopUpNet upstream server error",
            },
        )

    if cfg.mode == "refused":
        return JSONResponse(
            status_code=422,
            content={
                "status": "failed",
                "biller_code": "TOPUPNET",
                "payment_reference": payload.payment_reference,
                "provider_reference": f"TUN-REJ-{payload.payment_reference}",
                "error_code": cfg.error_code or "SUBSCRIBER_BARRED",
                "reason": cfg.reason or "TopUpNet refused the mobile top-up",
            },
        )

    if cfg.mode == "completed":
        return JSONResponse(
            status_code=200,
            content={
                "status": "completed",
                "biller_code": "TOPUPNET",
                "payment_reference": payload.payment_reference,
                "provider_reference": f"TUN-PAY-{payload.payment_reference}",
                "amount": payload.amount,
                "currency": "EGP",
            },
        )

    return JSONResponse(
        status_code=202,
        content={
            "status": "accepted",
            "biller_code": "TOPUPNET",
            "payment_reference": payload.payment_reference,
            "provider_reference": f"TUN-PAY-{payload.payment_reference}",
            "amount": payload.amount,
            "currency": "EGP",
            "message": "Accepted for asynchronous processing",
        },
    )


@app.get("/payments/{payment_reference}")
async def mock_query_status(
    payment_reference: str,
    request: Request,
) -> JSONResponse:
    """Configurable async REST status query mock response."""
    cfg = _resolve_request_config(request)
    if cfg.delay_seconds > 0:
        await asyncio.sleep(cfg.delay_seconds)

    if cfg.mode == "error":
        return JSONResponse(
            status_code=cfg.error_status_code,
            content={
                "error": "TopUpNet mock upstream error",
                "error_code": cfg.error_code or f"HTTP_{cfg.error_status_code}",
                "reason": cfg.reason or "TopUpNet status query upstream error",
            },
        )

    if cfg.mode == "refused":
        return JSONResponse(
            status_code=422,
            content={
                "status": "failed",
                "biller_code": "TOPUPNET",
                "payment_reference": payment_reference,
                "provider_reference": f"TUN-REJ-{payment_reference}",
                "error_code": cfg.error_code or "SUBSCRIBER_BARRED",
                "reason": cfg.reason or "TopUpNet payment failed",
            },
        )

    return JSONResponse(
        status_code=200,
        content={
            "status": "completed",
            "biller_code": "TOPUPNET",
            "payment_reference": payment_reference,
            "provider_reference": f"TUN-PAY-{payment_reference}",
        },
    )


class TopUpNetMockBiller(BillerPort):
    """Predictable in-process mock implementing BillerPort for TopUpNet (Async REST)."""

    _DEFAULT_BILL_AMOUNT = Decimal("50.00")

    def __init__(
        self,
        *,
        delay_seconds: float = 0.0,
        mode: TopUpNetMockMode = "accepted",
        error_code: str = "SUBSCRIBER_BARRED",
        reason: str | None = None,
    ) -> None:
        self.delay_seconds = max(0.0, delay_seconds)
        self.mode = mode
        self.error_code = error_code
        self.reason = reason

    @property
    def biller_code(self) -> str:
        return "TOPUPNET"

    async def inquire(self, request: BillerInquiryRequest) -> BillerInquiryResult:
        """Return a predictable normalized inquiry result."""
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        if self.mode == "error":
            raise BillerIntegrationError(
                self.reason or "TopUpNet mock upstream error"
            )
        if self.mode == "refused":
            return BillerInquiryResult(
                biller_code=self.biller_code,
                service_code=request.service_code,
                customer_account_number=request.customer_account_number,
                bill_amount=Decimal("0.00"),
                is_payable=False,
                reason=self.reason or "Mobile subscriber is not eligible",
            )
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
        """Return an ACCEPTED normalized result reflecting async dispatch by default."""
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        if self.mode == "error":
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=request.payment_reference,
                error_code=self.error_code or "HTTP_500",
                reason=self.reason or "TopUpNet mock upstream error",
            )
        if self.mode == "refused":
            return BillerPaymentResult(
                outcome=BillerOutcome.FAILED,
                biller_code=self.biller_code,
                payment_reference=request.payment_reference,
                error_code=self.error_code or "SUBSCRIBER_BARRED",
                reason=self.reason or "TopUpNet refused the mobile top-up",
            )
        if self.mode == "completed":
            return BillerPaymentResult(
                outcome=BillerOutcome.COMPLETED,
                biller_code=self.biller_code,
                payment_reference=request.payment_reference,
                provider_reference=f"TUN-PAY-{request.payment_reference}",
                amount=request.bill_amount,
                currency=request.currency,
            )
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
                reason=self.reason or "TopUpNet mock upstream error",
            )
        if self.mode == "refused":
            return BillerPaymentResult(
                outcome=BillerOutcome.FAILED,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=provider_reference,
                error_code=self.error_code or "SUBSCRIBER_BARRED",
                reason=self.reason or "TopUpNet payment failed",
            )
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
