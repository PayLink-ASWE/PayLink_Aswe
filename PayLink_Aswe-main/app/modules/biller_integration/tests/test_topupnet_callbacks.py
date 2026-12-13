# Owner: P3 | topupnet callback endpoint and handoff tests
"""Tests for TopUpNet callback verification, validation, deduplication, and P2 handoff."""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from decimal import Decimal

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.modules.biller_integration.adapters.topupnet import (
    CallbackSignatureVerifier,
    TopUpNetAdapter,
)
from app.modules.biller_integration.callbacks_router import (
    InMemoryCallbackDeduplicator,
    get_callback_deduplicator,
    get_payment_result_port,
    get_topupnet_adapter,
)
from app.modules.biller_integration.callbacks_router import (
    router as callbacks_router,
)
from app.modules.biller_integration.port import (
    BillerOutcome,
    BillerPaymentResult,
    CallbackVerificationError,
    PaymentResultPort,
    ProviderResultAck,
)


class _TestDoubleSignatureVerifier:
    """Test double verifying a caller-supplied test signature header."""

    def verify(self, raw_body: bytes, headers: Mapping[str, str]) -> None:
        _ = raw_body
        sig = headers.get("x-test-callback-signature")
        if sig != "valid-test-sig":
            raise CallbackVerificationError("Invalid or missing test callback signature.")


class _MockPaymentResultPort:
    """Mocked P2 PaymentResultPort recording handoffs without touching Payment state."""

    def __init__(self) -> None:
        self.received: list[BillerPaymentResult] = []

    async def apply_provider_result(
        self,
        result: BillerPaymentResult,
    ) -> ProviderResultAck:
        self.received.append(result)
        state = "Completed" if result.outcome is BillerOutcome.COMPLETED else "Failed"
        return ProviderResultAck(
            payment_reference=result.payment_reference,
            accepted=True,
            duplicate=False,
            payment_state=state,
        )


def _build_test_client(
    *,
    verifier: CallbackSignatureVerifier | None = None,
) -> tuple[TestClient, _MockPaymentResultPort, InMemoryCallbackDeduplicator]:
    adapter = TopUpNetAdapter(
        base_url="http://topupnet.test",
        signature_verifier=verifier or _TestDoubleSignatureVerifier(),
    )
    dedup = InMemoryCallbackDeduplicator()
    receiver = _MockPaymentResultPort()
    assert isinstance(receiver, PaymentResultPort)

    app = FastAPI()
    app.include_router(callbacks_router)
    app.dependency_overrides[get_topupnet_adapter] = lambda: adapter
    app.dependency_overrides[get_callback_deduplicator] = lambda: dedup
    app.dependency_overrides[get_payment_result_port] = lambda: receiver
    return TestClient(app), receiver, dedup


def test_callback_valid_and_duplicate_events_hand_off_once_to_p2_port() -> None:
    client, receiver, _ = _build_test_client()
    payload = json.dumps(
        {
            "event_id": "evt-1001",
            "payment_reference": "PAY-TUN-1001",
            "provider_reference": "TUN-9001",
            "status": "success",
            "amount": "50.00",
        }
    ).encode("utf-8")

    first = client.post(
        "/api/v1/callbacks/topupnet",
        content=payload,
        headers={"x-test-callback-signature": "valid-test-sig"},
    )
    assert first.status_code == 200
    assert first.json() == {
        "payment_reference": "PAY-TUN-1001",
        "accepted": True,
        "duplicate": False,
        "payment_state": "Completed",
    }
    assert len(receiver.received) == 1
    assert receiver.received[0].outcome is BillerOutcome.COMPLETED
    assert receiver.received[0].amount == Decimal("50.00")

    # Duplicate delivery must return 200 OK with duplicate=True and not re-invoke P2
    second = client.post(
        "/api/v1/callbacks/topupnet",
        content=payload,
        headers={"x-test-callback-signature": "valid-test-sig"},
    )
    assert second.status_code == 200
    assert second.json()["duplicate"] is True
    assert len(receiver.received) == 1


def test_callback_rejects_invalid_signature_malformed_payload_and_missing_event_id() -> None:
    client, receiver, _ = _build_test_client()

    valid_body = json.dumps(
        {
            "event_id": "evt-bad-sig",
            "payment_reference": "PAY-1",
            "status": "failed",
            "reason": "Subscriber barred",
        }
    ).encode("utf-8")

    # Invalid signature -> 401
    bad_sig = client.post(
        "/api/v1/callbacks/topupnet",
        content=valid_body,
        headers={"x-test-callback-signature": "wrong"},
    )
    assert bad_sig.status_code == 401

    # Malformed JSON -> 400
    malformed = client.post(
        "/api/v1/callbacks/topupnet",
        content=b"{not-valid-json",
        headers={"x-test-callback-signature": "valid-test-sig"},
    )
    assert malformed.status_code == 400

    # Missing event_id -> 400
    missing_event = client.post(
        "/api/v1/callbacks/topupnet",
        content=json.dumps({"payment_reference": "PAY-1", "status": "success"}).encode(
            "utf-8"
        ),
        headers={"x-test-callback-signature": "valid-test-sig"},
    )
    assert missing_event.status_code == 400

    assert len(receiver.received) == 0


def test_callback_fails_closed_when_signature_spec_or_ports_unconfigured() -> None:
    # Unconfigured signature verifier fails closed (401)
    unconfigured_adapter = TopUpNetAdapter(base_url="http://topupnet.test")
    dedup = InMemoryCallbackDeduplicator()
    receiver = _MockPaymentResultPort()
    app = FastAPI()
    app.include_router(callbacks_router)
    app.dependency_overrides[get_topupnet_adapter] = lambda: unconfigured_adapter
    app.dependency_overrides[get_callback_deduplicator] = lambda: dedup
    app.dependency_overrides[get_payment_result_port] = lambda: receiver

    client = TestClient(app)
    res = client.post(
        "/api/v1/callbacks/topupnet",
        content=b'{"event_id":"e1","payment_reference":"p1","status":"success"}',
    )
    assert res.status_code == 401
    assert len(receiver.received) == 0

    # Unwired router dependencies fail closed (503)
    raw_app = FastAPI()
    raw_app.include_router(callbacks_router)
    assert TestClient(raw_app).post("/api/v1/callbacks/topupnet", content=b"{}").status_code == 503


def test_p3_modules_have_no_dependency_on_payment_service_internals() -> None:
    assert "app.modules.payments.service" not in sys.modules
