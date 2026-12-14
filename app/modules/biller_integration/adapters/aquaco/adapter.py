# Owner: P3 | aquaco adapter
"""AquaCo SOAP/XML integration adapter implementing BillerPort."""

from __future__ import annotations

import asyncio
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from decimal import Decimal
from xml.sax.saxutils import escape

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
_SOAP_ENV_NS = "http://schemas.xmlsoap.org/soap/envelope/"


def _build_soap_envelope(body_xml: str) -> bytes:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<soap:Envelope xmlns:soap="{_SOAP_ENV_NS}">'
        f"<soap:Body>{body_xml}</soap:Body>"
        "</soap:Envelope>"
    )
    return xml.encode("utf-8")


def _parse_xml_safely(raw_bytes: bytes) -> ET.Element:
    try:
        text = raw_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise BillerIntegrationError(
            f"AquaCo returned non-UTF-8 XML payload: {exc}"
        ) from exc
    upper = text.upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise BillerIntegrationError(
            "AquaCo XML response contains disallowed DTD/ENTITY declaration."
        )
    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:
        raise BillerIntegrationError(f"AquaCo returned malformed XML: {exc}") from exc


def _local_name(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _find_child_text(root: ET.Element, tag_name: str) -> str | None:
    target = tag_name.lower()
    for elem in root.iter():
        if _local_name(elem.tag).lower() == target and elem.text is not None:
            cleaned = elem.text.strip()
            if cleaned:
                return cleaned
    return None


def _has_soap_fault(root: ET.Element) -> tuple[str | None, str | None] | None:
    for elem in root.iter():
        if _local_name(elem.tag).lower() == "fault":
            code = _find_child_text(elem, "faultcode")
            reason = _find_child_text(elem, "faultstring")
            return (code, reason)
    return None


class AquaCoAdapter(BillerPort):
    """SOAP/XML integration adapter for AquaCo."""

    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
        client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not base_url or not base_url.strip():
            raise ValueError("AquaCo base_url must not be empty.")
        self._owns_client = client is None
        self._timeout_seconds = timeout_seconds
        self._client = client or create_async_http_client(
            base_url=base_url,
            timeout_seconds=timeout_seconds,
            headers={"Content-Type": "text/xml; charset=utf-8"},
            transport=transport,
        )

    @property
    def biller_code(self) -> str:
        return "AQUACO"

    async def aclose(self) -> None:
        """Close the internally managed AsyncClient if owned by this adapter."""
        if self._owns_client:
            await self._client.aclose()

    async def _post_soap(self, action: str, body_xml: str) -> httpx.Response:
        return await asyncio.wait_for(
            self._client.post(
                "/soap",
                content=_build_soap_envelope(body_xml),
                headers={"SOAPAction": action},
            ),
            timeout=self._timeout_seconds,
        )

    async def inquire(self, request: BillerInquiryRequest) -> BillerInquiryResult:
        """Send SOAP InquireBill envelope and normalize the XML response."""
        body_xml = (
            "<InquireBill>"
            f"<ServiceCode>{escape(request.service_code)}</ServiceCode>"
            f"<CustomerAccountNumber>{escape(request.customer_account_number)}</CustomerAccountNumber>"
            "</InquireBill>"
        )
        try:
            response = await self._post_soap("InquireBill", body_xml)
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise BillerIntegrationError("AquaCo SOAP inquiry timed out.") from exc
        except httpx.RequestError as exc:
            raise BillerIntegrationError(
                f"AquaCo SOAP inquiry network error: {exc}"
            ) from exc

        if response.status_code >= 500:
            raise BillerIntegrationError(
                f"AquaCo SOAP inquiry failed with HTTP {response.status_code}."
            )

        root = _parse_xml_safely(response.content)
        fault = _has_soap_fault(root)
        if fault is not None:
            fault_code, fault_reason = fault
            raise BillerIntegrationError(
                f"AquaCo SOAP fault ({fault_code or 'FAULT'}): {fault_reason or 'Unknown fault'}"
            )

        is_payable_raw = (_find_child_text(root, "IsPayable") or "true").lower()
        is_payable = is_payable_raw in {"true", "1", "yes"}
        reason = _find_child_text(root, "Reason") or _find_child_text(root, "Message")

        if 400 <= response.status_code < 500 or not is_payable:
            return BillerInquiryResult(
                biller_code=self.biller_code,
                service_code=request.service_code,
                customer_account_number=request.customer_account_number,
                bill_amount=Decimal("0.00"),
                is_payable=False,
                reason=reason or "Inquiry rejected by AquaCo",
            )

        raw_amount = _find_child_text(root, "BillAmount")
        if raw_amount is None:
            raise BillerIntegrationError(
                "AquaCo SOAP InquireBillResponse missing BillAmount element."
            )
        try:
            amount = parse_egp_amount(raw_amount)
        except (TypeError, ValueError) as exc:
            raise BillerIntegrationError(
                f"AquaCo BillAmount is invalid: {exc}"
            ) from exc

        return BillerInquiryResult(
            biller_code=self.biller_code,
            service_code=request.service_code,
            customer_account_number=request.customer_account_number,
            bill_amount=amount,
            currency=(_find_child_text(root, "Currency") or "EGP"),  # type: ignore[arg-type]
            biller_reference=_find_child_text(root, "BillerReference"),
            customer_name=_find_child_text(root, "CustomerName"),
            is_payable=True,
            reason=reason,
        )

    async def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
        """Send SOAP PayBill envelope and normalize the XML response."""
        body_xml = (
            "<PayBill>"
            f"<PaymentReference>{escape(request.payment_reference)}</PaymentReference>"
            f"<ServiceCode>{escape(request.service_code)}</ServiceCode>"
            f"<CustomerAccountNumber>{escape(request.customer_account_number)}</CustomerAccountNumber>"
            f"<Amount>{request.bill_amount:.2f}</Amount>"
            f"<Currency>{escape(request.currency)}</Currency>"
            "</PayBill>"
        )
        try:
            response = await self._post_soap("PayBill", body_xml)
        except (httpx.TimeoutException, TimeoutError):
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=request.payment_reference,
                error_code="TIMEOUT",
                reason="AquaCo SOAP payment timed out.",
            )
        except httpx.RequestError as exc:
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=request.payment_reference,
                error_code="NETWORK_ERROR",
                reason=f"AquaCo SOAP network error: {exc}",
            )

        return self._map_soap_payment_response(
            response,
            payment_reference=request.payment_reference,
            expected_amount=request.bill_amount,
        )

    async def query_status(
        self,
        payment_reference: str,
        provider_reference: str | None = None,
    ) -> BillerPaymentResult:
        """Send SOAP QueryPaymentStatus envelope for Unknown payments."""
        body_xml = (
            "<QueryPaymentStatus>"
            f"<PaymentReference>{escape(payment_reference)}</PaymentReference>"
            "</QueryPaymentStatus>"
        )
        try:
            response = await self._post_soap("QueryPaymentStatus", body_xml)
        except (httpx.TimeoutException, TimeoutError):
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=provider_reference,
                error_code="TIMEOUT",
                reason="AquaCo SOAP status query timed out.",
            )
        except httpx.RequestError as exc:
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=provider_reference,
                error_code="NETWORK_ERROR",
                reason=f"AquaCo SOAP status query network error: {exc}",
            )

        return self._map_soap_payment_response(
            response,
            payment_reference=payment_reference,
            fallback_provider_ref=provider_reference,
        )

    def _map_soap_payment_response(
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
                reason="AquaCo upstream SOAP server error.",
            )

        try:
            root = _parse_xml_safely(response.content)
        except BillerIntegrationError as exc:
            return BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=fallback_provider_ref,
                error_code="MALFORMED_XML",
                reason=str(exc),
            )

        fault = _has_soap_fault(root)
        if fault is not None:
            fault_code, fault_reason = fault
            return BillerPaymentResult(
                outcome=BillerOutcome.FAILED,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=fallback_provider_ref,
                error_code=fault_code or "SOAP_FAULT",
                reason=fault_reason or "AquaCo SOAP fault returned.",
            )

        provider_ref = (
            _find_child_text(root, "ProviderReference") or fallback_provider_ref
        )
        raw_status = (_find_child_text(root, "Status") or "").strip().lower()
        error_code = _find_child_text(root, "ErrorCode")
        reason = (
            _find_child_text(root, "Reason")
            or _find_child_text(root, "ErrorMessage")
            or _find_child_text(root, "Message")
        )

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
                reason=reason or "AquaCo refused the payment.",
            )

        if raw_status == "completed":
            return BillerPaymentResult(
                outcome=BillerOutcome.COMPLETED,
                biller_code=self.biller_code,
                payment_reference=payment_reference,
                provider_reference=provider_ref,
                amount=expected_amount,
            )

        return BillerPaymentResult(
            outcome=BillerOutcome.UNKNOWN,
            biller_code=self.biller_code,
            payment_reference=payment_reference,
            provider_reference=provider_ref,
            error_code=error_code or "UNSUPPORTED_STATUS",
            reason=reason or f"Unsupported AquaCo SOAP status: {raw_status!r}",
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
