# Owner: P3 | testbiller adapter (HC-8 extension reference)
"""Reference adapter proving that a new biller needs only integration + config.

This adapter is the executable form of Hard Case #8 / NFR-4: it implements the
same provider-independent ``BillerPort`` as ElectroCo, AquaCo and TopUpNet, and
it is selected through the configured ``BillerAdapterFactory``. Nothing in the
payment, wallet, fee or catalog modules imports this package or branches on
``TESTBILLER``.

The wire format below is intentionally minimal JSON. It is a *test biller*, not
a real provider, so no external provider contract is being invented here.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from decimal import Decimal

import httpx

from app.modules.biller_integration.adapters._common import (
    create_async_http_client,
    parse_egp_amount,
)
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

_DEFAULT_TIMEOUT_SECONDS = 10.0
_STATUS_TO_OUTCOME = {
    "accepted": BillerOutcome.ACCEPTED,
    "completed": BillerOutcome.COMPLETED,
    "failed": BillerOutcome.FAILED,
    "rejected": BillerOutcome.FAILED,
    "refused": BillerOutcome.FAILED,
    "unknown": BillerOutcome.UNKNOWN,
}


def _decode_json(response: httpx.Response) -> dict[str, object]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise BillerIntegrationError(
            f"TestBiller returned non-JSON payload: {exc}"
        ) from exc
    if not isinstance(payload, dict):
        raise BillerIntegrationError("TestBiller JSON payload must be an object.")
    return payload


def _as_bool(value: object, *, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().lower()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no"}:
        return False
    raise BillerIntegrationError(f"Invalid TestBiller boolean value: {value!r}")


class TestBillerAdapter(BillerPort):
    """REST/JSON test biller used as the HC-8 extension reference."""

    # Prevent pytest from trying to collect this adapter as a test class.
    __test__ = False

    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
        client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not base_url or not base_url.strip():
            raise ValueError("TestBiller base_url must not be empty.")
        self._owns_client = client is None
        self._timeout_seconds = timeout_seconds
        self._client = client or create_async_http_client(
            base_url=base_url,
            timeout_seconds=timeout_seconds,
            headers={"Accept": "application/json"},
            transport=transport,
        )

    @property
    def biller_code(self) -> str:
        return "TESTBILLER"

    async def aclose(self) -> None:
        """Close the internally managed AsyncClient if owned by this adapter."""
        if self._owns_client:
            await self._client.aclose()

    async def _post_json(
        self,
        path: str,
        payload: dict[str, object],
    ) -> httpx.Response:
        return await asyncio.wait_for(
            self._client.post(path, json=payload),
            timeout=self._timeout_seconds,
        )

    async def inquire(self, request: BillerInquiryRequest) -> BillerInquiryResult:
        """Query the test biller for the amount due on an account."""
        payload = {
            "biller_code": self.biller_code,
            "service_code": request.service_code,
            "customer_account_number": request.customer_account_number,
            "extra_fields": dict(request.extra_fields),
        }
        try:
            response = await self._post_json("/inquire", payload)
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise BillerIntegrationError("TestBiller inquiry timed out.") from exc
        except httpx.RequestError as exc:
            raise BillerIntegrationError(
                f"TestBiller inquiry network error: {exc}"
            ) from exc

        if response.status_code >= 500:
            raise BillerIntegrationError(
                f"TestBiller inquiry failed with HTTP {response.status_code}."
            )
        body = _decode_json(response)
        is_payable = _as_bool(body.get("is_payable"))
        if 400 <= response.status_code < 500 or not is_payable:
            return BillerInquiryResult(
                biller_code=self.biller_code,
                service_code=request.service_code,
                customer_account_number=request.customer_account_number,
                bill_amount=Decimal("0.00"),
                is_payable=False,
                reason=str(body.get("reason") or "Inquiry rejected by TestBiller"),
            )

        try:
            amount = parse_egp_amount(body.get("bill_amount"))
        except (TypeError, ValueError) as exc:
            raise BillerIntegrationError(
                f"TestBiller bill_amount is invalid: {exc}"
            ) from exc
        return BillerInquiryResult(
            biller_code=self.biller_code,
            service_code=request.service_code,
            customer_account_number=request.customer_account_number,
            bill_amount=amount,
            biller_reference=_optional_text(body.get("biller_reference")),
            customer_name=_optional_text(body.get("customer_name")),
            is_payable=True,
            reason=_optional_text(body.get("reason")),
        )

    async def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
        """Send a payment to the test biller and normalize its JSON status."""
        payload = {
            "payment_reference": request.payment_reference,
            "service_code": request.service_code,
            "customer_account_number": request.customer_account_number,
            "bill_amount": f"{request.bill_amount:.2f}",
            "currency": request.currency,
            "idempotency_key": request.idempotency_key,
        }
        try:
            response = await self._post_json("/pay", payload)
        except (httpx.TimeoutException, TimeoutError):
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=request.payment_reference,
                error_code="TIMEOUT",
                reason="TestBiller payment timed out.",
            )
        except httpx.RequestError as exc:
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=request.payment_reference,
                error_code="NETWORK_ERROR",
                reason=f"TestBiller network error: {exc}",
            )
        return self._map_payment_response(response, request.payment_reference)

    async def query_status(
        self,
        payment_reference: str,
        provider_reference: str | None = None,
    ) -> BillerPaymentResult:
        """Re-query the test biller for an ambiguous payment."""
        try:
            response = await self._post_json(
                "/status",
                {
                    "payment_reference": payment_reference,
                    "provider_reference": provider_reference,
                },
            )
        except (httpx.TimeoutException, TimeoutError):
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=provider_reference,
                error_code="TIMEOUT",
                reason="TestBiller status query timed out.",
            )
        except httpx.RequestError as exc:
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=provider_reference,
                error_code="NETWORK_ERROR",
                reason=f"TestBiller status query network error: {exc}",
            )
        return self._map_payment_response(
            response,
            payment_reference,
            fallback_provider_ref=provider_reference,
        )

    def _map_payment_response(
        self,
        response: httpx.Response,
        payment_reference: str,
        *,
        fallback_provider_ref: str | None = None,
    ) -> BillerPaymentResult:
        if response.status_code >= 500:
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=fallback_provider_ref,
                error_code=f"HTTP_{response.status_code}",
                reason="TestBiller upstream server error.",
            )

        body = _decode_json(response)
        provider_ref = (
            _optional_text(body.get("provider_reference")) or fallback_provider_ref
        )
        raw_status = str(body.get("status") or "").strip().lower()
        error_code = _optional_text(body.get("error_code"))
        reason = _optional_text(body.get("reason"))

        if 400 <= response.status_code < 500:
            return BillerPaymentResult(
                outcome=BillerOutcome.FAILED,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=provider_ref,
                error_code=error_code or f"HTTP_{response.status_code}",
                reason=reason or "TestBiller refused the payment.",
            )

        outcome = _STATUS_TO_OUTCOME.get(raw_status)
        if outcome is None:
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=provider_ref,
                error_code=error_code or "UNSUPPORTED_STATUS",
                reason=reason or f"Unsupported TestBiller status: {raw_status!r}",
            )

        result: dict[str, object] = {
            "outcome": outcome,
            "biller_code": self.biller_code,
            "payment_reference": payment_reference,
            "provider_reference": provider_ref,
            "error_code": error_code,
            "reason": reason,
        }
        raw_amount = body.get("amount")
        if raw_amount is not None:
            result["amount"] = parse_egp_amount(raw_amount)
        return BillerPaymentResult(**result)  # type: ignore[arg-type]

    def parse_callback(
        self,
        raw_body: bytes,
        headers: Mapping[str, str],
    ) -> NormalizedCallbackEvent:
        """TestBiller is synchronous JSON and does not support callbacks."""
        _ = (raw_body, headers)
        raise BillerCallbackUnsupportedError(
            "TESTBILLER is a synchronous REST/JSON biller and does not support callbacks."
        )


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None
