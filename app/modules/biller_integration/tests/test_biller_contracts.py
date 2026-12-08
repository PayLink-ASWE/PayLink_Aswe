# Owner: P3 | biller_integration contract tests
"""Focused contract tests for BillerPort, DTOs, Factory, and callback handoff."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.modules.biller_integration.factory import (
    BillerAdapterFactory,
    UnknownBillerError,
)
from app.modules.biller_integration.port import (
    BillerCallbackUnsupportedError,
    BillerInquiryRequest,
    BillerInquiryResult,
    BillerOutcome,
    BillerPaymentRequest,
    BillerPaymentResult,
    BillerPort,
    CallbackDeduplicationPort,
    CallbackVerificationError,
    NormalizedCallbackEvent,
    PaymentResultPort,
    ProviderResultAck,
)


class _StubSyncBillerAdapter:
    """In-memory test double implementing BillerPort for a synchronous biller."""

    def __init__(self, code: str) -> None:
        self._code = code

    @property
    def biller_code(self) -> str:
        return self._code

    async def inquire(self, request: BillerInquiryRequest) -> BillerInquiryResult:
        return BillerInquiryResult(
            biller_code=self._code,
            service_code=request.service_code,
            customer_account_number=request.customer_account_number,
            bill_amount=Decimal("350.00"),
            biller_reference="INQ-001",
        )

    async def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
        return BillerPaymentResult(
            outcome=BillerOutcome.COMPLETED,
            biller_code=self._code,
            payment_reference=request.payment_reference,
            provider_reference="PRV-100",
            amount=request.bill_amount,
        )

    async def query_status(
        self,
        payment_reference: str,
        provider_reference: str | None = None,
    ) -> BillerPaymentResult:
        return BillerPaymentResult(
            outcome=BillerOutcome.UNKNOWN,
            biller_code=self._code,
            payment_reference=payment_reference,
            provider_reference=provider_reference,
            reason="Upstream timeout",
        )

    def parse_callback(
        self,
        raw_body: bytes,
        headers: Mapping[str, str],
    ) -> NormalizedCallbackEvent:
        raise BillerCallbackUnsupportedError(f"{self._code} does not use callbacks")


class _StubAsyncCallbackBillerAdapter(_StubSyncBillerAdapter):
    """In-memory test double implementing BillerPort for an async callback biller."""

    async def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
        return BillerPaymentResult(
            outcome=BillerOutcome.ACCEPTED,
            biller_code=self._code,
            payment_reference=request.payment_reference,
            provider_reference="ASYNC-001",
            amount=request.bill_amount,
        )

    def parse_callback(
        self,
        raw_body: bytes,
        headers: Mapping[str, str],
    ) -> NormalizedCallbackEvent:
        if headers.get("x-test-signature") != "valid":
            raise CallbackVerificationError("Invalid callback signature")
        payload = json.loads(raw_body.decode("utf-8"))
        outcome = BillerOutcome(payload["status"])
        result = BillerPaymentResult(
            outcome=outcome,
            biller_code=self._code,
            payment_reference=payload["payment_reference"],
            provider_reference=payload.get("provider_reference"),
            reason=payload.get("reason"),
            amount=Decimal(str(payload["amount"])),
        )
        return NormalizedCallbackEvent(
            event_id=payload["event_id"],
            biller_code=self._code,
            payment_reference=payload["payment_reference"],
            result=result,
        )


class _InMemoryDeduplicator:
    """In-memory test double satisfying CallbackDeduplicationPort."""

    def __init__(self) -> None:
        self._seen: set[tuple[str, str]] = set()

    async def is_processed(self, biller_code: str, event_id: str) -> bool:
        return (biller_code, event_id) in self._seen

    async def mark_processed(self, biller_code: str, event_id: str) -> None:
        self._seen.add((biller_code, event_id))


class _StubPaymentResultReceiver:
    """Test double for P2's PaymentResultPort without importing PaymentService."""

    def __init__(self) -> None:
        self.received: list[BillerPaymentResult] = []

    async def apply_provider_result(
        self,
        result: BillerPaymentResult,
    ) -> ProviderResultAck:
        self.received.append(result)
        return ProviderResultAck(
            payment_reference=result.payment_reference,
            accepted=True,
            duplicate=False,
            payment_state="Completed"
            if result.outcome == BillerOutcome.COMPLETED
            else "Failed",
        )


def test_biller_dtos_when_valid_then_accept_and_normalize_egp_decimal() -> None:
    inquiry_req = BillerInquiryRequest(
        biller_code="ELECTROCO",
        service_code="POSTPAID_ELECTRICITY",
        customer_account_number="1234567890",
    )
    assert inquiry_req.extra_fields == {}

    inquiry_res = BillerInquiryResult(
        biller_code="ELECTROCO",
        service_code="POSTPAID_ELECTRICITY",
        customer_account_number="1234567890",
        bill_amount="350",
    )
    assert inquiry_res.bill_amount == Decimal("350.00")
    assert inquiry_res.currency == "EGP"

    pay_req = BillerPaymentRequest(
        payment_reference="PAY-001",
        biller_code="ELECTROCO",
        service_code="POSTPAID_ELECTRICITY",
        customer_account_number="1234567890",
        bill_amount=Decimal("350.00"),
        idempotency_key="idem-123",
    )
    assert pay_req.bill_amount == Decimal("350.00")


@pytest.mark.parametrize(
    "bad_amount",
    [10.5, True, "0.00", "-5.00", Decimal("10.123"), "not-a-number"],
)
def test_biller_payment_request_when_invalid_amount_then_raises_validation_error(
    bad_amount: object,
) -> None:
    with pytest.raises(ValidationError):
        BillerPaymentRequest(
            payment_reference="PAY-001",
            biller_code="ELECTROCO",
            service_code="POSTPAID_ELECTRICITY",
            customer_account_number="1234567890",
            bill_amount=bad_amount,  # type: ignore[arg-type]
            idempotency_key="idem-123",
        )


def test_biller_inquiry_request_when_blank_or_missing_fields_then_fails() -> None:
    with pytest.raises(ValidationError):
        BillerInquiryRequest(
            biller_code="   ",
            service_code="POSTPAID_ELECTRICITY",
            customer_account_number="1234567890",
        )

    with pytest.raises(ValidationError):
        BillerInquiryRequest(
            biller_code="ELECTROCO",
            service_code="POSTPAID_ELECTRICITY",
            customer_account_number="1234567890",
            unexpected_provider_field="leak",  # type: ignore[call-arg]
        )


def test_normalized_biller_payment_result_enforces_failure_reason_and_outcomes() -> None:
    with pytest.raises(ValidationError):
        BillerPaymentResult(
            outcome=BillerOutcome.FAILED,
            biller_code="AQUACO",
            payment_reference="PAY-002",
        )

    failed = BillerPaymentResult(
        outcome=BillerOutcome.FAILED,
        biller_code="AQUACO",
        payment_reference="PAY-002",
        error_code="ERR_AMOUNT_EXCEEDED",
        reason="Payment exceeds bill amount",
    )
    assert failed.outcome is BillerOutcome.FAILED
    assert failed.reason == "Payment exceeds bill amount"

    accepted = BillerPaymentResult(
        outcome=BillerOutcome.ACCEPTED,
        biller_code="TOPUPNET",
        payment_reference="PAY-003",
        provider_reference="TUN-1",
    )
    assert accepted.outcome is BillerOutcome.ACCEPTED


def test_factory_selects_registered_adapter_and_rejects_unknown_code() -> None:
    electroco = _StubSyncBillerAdapter("ELECTROCO")
    topupnet = _StubAsyncCallbackBillerAdapter("TOPUPNET")
    assert isinstance(electroco, BillerPort)

    factory = BillerAdapterFactory([electroco, topupnet])
    assert factory.list_billers() == ("ELECTROCO", "TOPUPNET")
    assert factory.get_adapter("electroco") is electroco
    assert factory.get_adapter(" TOPUPNET ") is topupnet
    assert factory.is_registered("ELECTROCO") is True
    assert factory.is_registered("UNKNOWN_CO") is False

    with pytest.raises(UnknownBillerError) as exc_info:
        factory.get_adapter("NONEXISTENT")
    assert exc_info.value.biller_code == "NONEXISTENT"

    with pytest.raises(UnknownBillerError):
        factory.get_adapter("   ")


def test_callback_handoff_verifies_deduplicates_and_hands_off_without_payment_service() -> None:
    adapter = _StubAsyncCallbackBillerAdapter("TOPUPNET")
    dedup = _InMemoryDeduplicator()
    receiver = _StubPaymentResultReceiver()
    assert isinstance(dedup, CallbackDeduplicationPort)
    assert isinstance(receiver, PaymentResultPort)

    raw_body = json.dumps(
        {
            "event_id": "evt-900",
            "payment_reference": "PAY-900",
            "provider_reference": "TUN-900",
            "status": "completed",
            "amount": "100.00",
        }
    ).encode("utf-8")

    with pytest.raises(CallbackVerificationError):
        adapter.parse_callback(raw_body, {"x-test-signature": "bad"})

    event = adapter.parse_callback(raw_body, {"x-test-signature": "valid"})
    assert event.event_id == "evt-900"
    assert event.result.outcome == BillerOutcome.COMPLETED

    async def process_once() -> ProviderResultAck | None:
        if await dedup.is_processed(event.biller_code, event.event_id):
            return None
        ack = await receiver.apply_provider_result(event.result)
        await dedup.mark_processed(event.biller_code, event.event_id)
        return ack

    first_ack = asyncio.run(process_once())
    second_ack = asyncio.run(process_once())

    assert first_ack is not None
    assert first_ack.accepted is True
    assert first_ack.payment_state == "Completed"
    assert second_ack is None
    assert len(receiver.received) == 1
