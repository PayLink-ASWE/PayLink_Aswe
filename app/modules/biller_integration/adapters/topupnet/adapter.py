# Owner: P3 | topupnet adapter
"""TopUpNet async REST adapter implementing BillerPort."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from decimal import Decimal
from typing import Protocol, runtime_checkable

import httpx

from app.modules.biller_integration.adapters._common import (
    create_async_http_client,
    parse_egp_amount,
)
from app.modules.biller_integration.port import (
    BillerInquiryRequest,
    BillerInquiryResult,
    BillerIntegrationError,
    BillerOutcome,
    BillerPaymentRequest,
    BillerPaymentResult,
    BillerPort,
    CallbackValidationError,
    CallbackVerificationError,
    NormalizedCallbackEvent,
)

_DEFAULT_TIMEOUT_SECONDS = 10.0


def _parse_is_payable(value: object, *, default: bool = True) -> bool:
    """Safely parse provider is_payable flags without bool('false') pitfalls."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        if value in (0, 1):
            return bool(value)
        raise BillerIntegrationError(f"Invalid TopUpNet is_payable integer: {value!r}")
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes"}:
            return True
        if normalized in {"false", "0", "no"}:
            return False
        raise BillerIntegrationError(f"Invalid TopUpNet is_payable string: {value!r}")
    raise BillerIntegrationError(
        f"Unsupported TopUpNet is_payable type: {type(value).__name__}"
    )


@runtime_checkable
class CallbackSignatureVerifier(Protocol):
    """Port for verifying incoming TopUpNet webhook signatures.

    Because the project documentation has not yet finalized TopUpNet's HTTP
    signature header name, signing algorithm, timestamp header, or secret key
    name, callers must supply a confirmed verifier; when unconfigured, callback
    verification fails closed with CallbackVerificationError.
    """

    def verify(self, raw_body: bytes, headers: Mapping[str, str]) -> None:
        """Verify callback authenticity or raise CallbackVerificationError."""
        ...


class UnconfiguredCallbackVerifier:
    """Fail-closed default verifier used until TopUpNet signature spec is finalized."""

    def verify(self, raw_body: bytes, headers: Mapping[str, str]) -> None:
        _ = (raw_body, headers)
        raise CallbackVerificationError(
            "TopUpNet callback signature verification is not configured: "
            "header name, signing algorithm, and secret specification are pending."
        )


class TopUpNetAdapter(BillerPort):
    """Async REST integration adapter for TopUpNet."""

    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
        api_key: str | None = None,
        signature_verifier: CallbackSignatureVerifier | None = None,
        client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not base_url or not base_url.strip():
            raise ValueError("TopUpNet base_url must not be empty.")
        self._owns_client = client is None
        self._timeout_seconds = timeout_seconds
        headers: dict[str, str] = {"Accept": "application/json"}
        if api_key and api_key.strip():
            headers["Authorization"] = f"Bearer {api_key.strip()}"
        self._client = client or create_async_http_client(
            base_url=base_url,
            timeout_seconds=timeout_seconds,
            headers=headers,
            transport=transport,
        )
        self._signature_verifier: CallbackSignatureVerifier = (
            signature_verifier or UnconfiguredCallbackVerifier()
        )

    @property
    def biller_code(self) -> str:
        return "TOPUPNET"

    async def aclose(self) -> None:
        """Close the internally managed AsyncClient if owned by this adapter."""
        if self._owns_client:
            await self._client.aclose()

    @staticmethod
    def _decode_json(response: httpx.Response) -> dict[str, object]:
        try:
            payload = response.json()
        except ValueError as exc:
            raise BillerIntegrationError(
                f"TopUpNet returned invalid JSON (HTTP {response.status_code})."
            ) from exc
        if not isinstance(payload, dict):
            raise BillerIntegrationError("TopUpNet JSON payload must be an object.")
        return payload

    async def inquire(self, request: BillerInquiryRequest) -> BillerInquiryResult:
        """Query TopUpNet /inquire asynchronously and normalize result."""
        body: dict[str, object] = {
            "service_code": request.service_code,
            "customer_account_number": request.customer_account_number,
        }
        if request.extra_fields:
            body["extra_fields"] = request.extra_fields
        try:
            response = await asyncio.wait_for(
                self._client.post("/inquire", json=body),
                timeout=self._timeout_seconds,
            )
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise BillerIntegrationError("TopUpNet inquiry timed out.") from exc
        except httpx.RequestError as exc:
            raise BillerIntegrationError(
                f"TopUpNet inquiry network error: {exc}"
            ) from exc

        if response.status_code >= 500:
            raise BillerIntegrationError(
                f"TopUpNet inquiry failed with upstream HTTP {response.status_code}."
            )

        data = self._decode_json(response)
        if 400 <= response.status_code < 500:
            reason = str(data.get("reason") or data.get("detail") or "Inquiry rejected")
            return BillerInquiryResult(
                biller_code=self.biller_code,
                service_code=request.service_code,
                customer_account_number=request.customer_account_number,
                bill_amount=Decimal("0.00"),
                is_payable=False,
                reason=reason,
            )

        is_payable = _parse_is_payable(data.get("is_payable"), default=True)
        reason = str(data["reason"]) if data.get("reason") is not None else None
        if not is_payable:
            parsed_amount = Decimal("0.00")
            if data.get("bill_amount") is not None:
                try:
                    parsed_amount = parse_egp_amount(data["bill_amount"])
                except (TypeError, ValueError) as exc:
                    raise BillerIntegrationError(
                        f"TopUpNet inquiry response has invalid bill_amount: {exc}"
                    ) from exc
            return BillerInquiryResult(
                biller_code=self.biller_code,
                service_code=str(data.get("service_code") or request.service_code),
                customer_account_number=str(
                    data.get("customer_account_number") or request.customer_account_number
                ),
                bill_amount=parsed_amount,
                currency=str(data.get("currency") or "EGP"),  # type: ignore[arg-type]
                biller_reference=(
                    str(data["biller_reference"])
                    if data.get("biller_reference") is not None
                    else None
                ),
                customer_name=(
                    str(data["customer_name"])
                    if data.get("customer_name") is not None
                    else None
                ),
                is_payable=False,
                reason=reason or "Inquiry rejected",
            )

        try:
            amount = parse_egp_amount(data["bill_amount"])
        except (KeyError, TypeError, ValueError) as exc:
            raise BillerIntegrationError(
                f"TopUpNet inquiry response missing valid bill_amount: {exc}"
            ) from exc

        return BillerInquiryResult(
            biller_code=self.biller_code,
            service_code=str(data.get("service_code") or request.service_code),
            customer_account_number=str(
                data.get("customer_account_number") or request.customer_account_number
            ),
            bill_amount=amount,
            currency=str(data.get("currency") or "EGP"),  # type: ignore[arg-type]
            biller_reference=(
                str(data["biller_reference"])
                if data.get("biller_reference") is not None
                else None
            ),
            customer_name=(
                str(data["customer_name"])
                if data.get("customer_name") is not None
                else None
            ),
            is_payable=True,
            reason=reason,
        )

    async def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
        """Dispatch async payment request to TopUpNet POST /pay."""
        payload: dict[str, object] = {
            "payment_reference": request.payment_reference,
            "service_code": request.service_code,
            "customer_account_number": request.customer_account_number,
            "amount": f"{request.bill_amount:.2f}",
            "currency": request.currency,
        }
        if request.callback_url is not None:
            payload["callback_url"] = request.callback_url

        try:
            response = await asyncio.wait_for(
                self._client.post(
                    "/pay",
                    json=payload,
                    headers={"Idempotency-Key": request.idempotency_key},
                ),
                timeout=self._timeout_seconds,
            )
        except (httpx.TimeoutException, TimeoutError):
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=request.payment_reference,
                error_code="TIMEOUT",
                reason="TopUpNet payment request timed out.",
            )
        except httpx.RequestError as exc:
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=request.payment_reference,
                error_code="NETWORK_ERROR",
                reason=f"TopUpNet network error: {exc}",
            )

        return self._map_payment_response(
            response,
            payment_reference=request.payment_reference,
            expected_amount=request.bill_amount,
        )

    async def query_status(
        self,
        payment_reference: str,
        provider_reference: str | None = None,
    ) -> BillerPaymentResult:
        """Query TopUpNet GET /payments/{payment_reference} for pending/Unknown payments."""
        try:
            response = await asyncio.wait_for(
                self._client.get(f"/payments/{payment_reference}"),
                timeout=self._timeout_seconds,
            )
        except (httpx.TimeoutException, TimeoutError):
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=provider_reference,
                error_code="TIMEOUT",
                reason="TopUpNet status query timed out.",
            )
        except httpx.RequestError as exc:
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=provider_reference,
                error_code="NETWORK_ERROR",
                reason=f"TopUpNet status query network error: {exc}",
            )

        return self._map_payment_response(
            response,
            payment_reference=payment_reference,
            fallback_provider_ref=provider_reference,
        )

    def _map_payment_response(
        self,
        response: httpx.Response,
        *,
        payment_reference: str,
        expected_amount: Decimal | None = None,
        fallback_provider_ref: str | None = None,
    ) -> BillerPaymentResult:
        if response.status_code >= 500:
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=fallback_provider_ref,
                error_code=f"HTTP_{response.status_code}",
                reason="TopUpNet upstream server error.",
            )

        try:
            data = self._decode_json(response)
        except BillerIntegrationError as exc:
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=fallback_provider_ref,
                error_code="INVALID_RESPONSE",
                reason=str(exc),
            )

        provider_ref = (
            str(data["provider_reference"])
            if data.get("provider_reference") is not None
            else fallback_provider_ref
        )
        raw_status = str(data.get("status") or "").strip().lower()
        error_code = (
            str(data["error_code"]) if data.get("error_code") is not None else None
        )
        raw_reason = data.get("reason") or data.get("detail") or data.get("message")
        reason = str(raw_reason) if raw_reason else None

        if 400 <= response.status_code < 500 or raw_status in {
            "failed",
            "rejected",
            "refused",
        }:
            return BillerPaymentResult(
                outcome=BillerOutcome.FAILED,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=provider_ref,
                error_code=error_code or f"HTTP_{response.status_code}",
                reason=reason or "TopUpNet rejected the payment.",
            )

        amount_val = expected_amount
        if data.get("amount") is not None:
            try:
                amount_val = parse_egp_amount(data["amount"])
            except (TypeError, ValueError) as exc:
                return BillerPaymentResult(
                    outcome=BillerOutcome.UNKNOWN,
                    biller_code=self.biller_code,
                    payment_reference=payment_reference,
                    provider_reference=provider_ref,
                    error_code="INVALID_AMOUNT",
                    reason=str(exc),
                )

        if response.status_code == 202 or raw_status in {
            "accepted",
            "pending",
            "processing",
        }:
            return BillerPaymentResult(
                outcome=BillerOutcome.ACCEPTED,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=provider_ref,
                amount=amount_val,
                reason=reason,
            )

        if raw_status in {"completed", "success"}:
            return BillerPaymentResult(
                outcome=BillerOutcome.COMPLETED,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=provider_ref,
                amount=amount_val,
            )

        return BillerPaymentResult(
            outcome=BillerOutcome.UNKNOWN,
            biller_code=self.biller_code,
            payment_reference=payment_reference,
            provider_reference=provider_ref,
            error_code=error_code or "UNRECOGNIZED_STATUS",
            reason=reason or f"Unrecognized TopUpNet status: {raw_status!r}",
        )

    def parse_callback(
        self,
        raw_body: bytes,
        headers: Mapping[str, str],
    ) -> NormalizedCallbackEvent:
        """Verify signature via configured verifier, validate payload, and normalize."""
        self._signature_verifier.verify(raw_body, headers)

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CallbackValidationError(
                f"Malformed TopUpNet callback JSON payload: {exc}"
            ) from exc

        if not isinstance(payload, dict):
            raise CallbackValidationError(
                "TopUpNet callback payload must be a JSON object."
            )

        raw_event_id = payload.get("event_id")
        if not isinstance(raw_event_id, str) or not raw_event_id.strip():
            raise CallbackValidationError(
                "TopUpNet callback payload missing non-empty event_id string."
            )
        event_id = raw_event_id.strip()

        raw_payment_ref = payload.get("payment_reference")
        if not isinstance(raw_payment_ref, str) or not raw_payment_ref.strip():
            raise CallbackValidationError(
                "TopUpNet callback payload missing non-empty payment_reference string."
            )
        payment_reference = raw_payment_ref.strip()

        raw_status_obj = payload.get("status")
        if not isinstance(raw_status_obj, str) or not raw_status_obj.strip():
            raise CallbackValidationError(
                "TopUpNet callback payload missing valid status string."
            )
        raw_status = raw_status_obj.strip().lower()
        if raw_status in {"success", "completed"}:
            outcome = BillerOutcome.COMPLETED
        elif raw_status in {"failed", "rejected", "refused"}:
            outcome = BillerOutcome.FAILED
        else:
            raise CallbackValidationError(
                f"Unsupported TopUpNet callback status: {raw_status!r}"
            )

        amount_val: Decimal | None = None
        if payload.get("amount") is not None:
            try:
                amount_val = parse_egp_amount(payload["amount"])
            except (TypeError, ValueError) as exc:
                raise CallbackValidationError(
                    f"Invalid TopUpNet callback amount: {exc}"
                ) from exc

        raw_error_code = payload.get("error_code")
        if raw_error_code is not None and not isinstance(raw_error_code, str):
            raise CallbackValidationError(
                "TopUpNet callback error_code must be a string if provided."
            )
        error_code = raw_error_code.strip() if raw_error_code else None

        raw_reason = payload.get("reason")
        if raw_reason is not None and not isinstance(raw_reason, str):
            raise CallbackValidationError(
                "TopUpNet callback reason must be a string if provided."
            )
        reason = raw_reason.strip() if raw_reason else None
        if outcome is BillerOutcome.FAILED and not (reason or error_code):
            error_code = "BILLER_FAILED"
            reason = "TopUpNet reported failed status."

        raw_provider_ref = payload.get("provider_reference")
        if raw_provider_ref is not None and not isinstance(raw_provider_ref, str):
            raise CallbackValidationError(
                "TopUpNet callback provider_reference must be a string if provided."
            )
        provider_reference = raw_provider_ref.strip() if raw_provider_ref else None

        result = BillerPaymentResult(
            outcome=outcome,
            biller_code=self.biller_code,
            payment_reference=payment_reference,
            provider_reference=provider_reference,
            error_code=error_code,
            reason=reason,
            amount=amount_val,
        )
        return NormalizedCallbackEvent(
            event_id=event_id,
            biller_code=self.biller_code,
            payment_reference=payment_reference,
            result=result,
        )
