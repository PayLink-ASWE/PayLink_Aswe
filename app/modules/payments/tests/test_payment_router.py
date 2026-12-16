# Owner: P2 | payment FastAPI router tests
from __future__ import annotations

from decimal import Decimal

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.errors import register_exception_handlers
from app.core.event_bus import get_shared_event_bus, reset_shared_event_bus
from app.core.security import create_access_token
from app.modules.biller_integration.port import BillerOutcome
from app.modules.payments.router import (
    get_event_bus,
    get_payment_service,
    get_wallet_lookup_service,
    router,
)
from app.modules.payments.tests.test_payment_service_and_retry import _make_harness


def _build_test_client():
    h = _make_harness(initial_balance=Decimal("500.00"))
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(router)
    app.dependency_overrides[get_payment_service] = lambda: h["svc"]
    app.dependency_overrides[get_wallet_lookup_service] = lambda: h["wallet"]
    return TestClient(app), h


def test_payment_router_auth_inquiry_payment_idempotency_and_ownership() -> None:
    client, h = _build_test_client()
    customer_token = create_access_token(user_id=1, role="CUSTOMER")
    other_customer_token = create_access_token(user_id=999, role="CUSTOMER")
    support_token = create_access_token(user_id=50, role="SUPPORT")

    # 1. Missing JWT fails closed (401)
    assert (
        client.post(
            "/api/v1/payments/inquiry",
            json={
                "biller_code": "ELECTROCO",
                "service_code": "POSTPAID_ELECTRICITY",
                "customer_account_number": "12345678",
            },
        ).status_code
        == 401
    )

    # 2. Wrong role (SUPPORT) denied on customer payment endpoints (403)
    assert (
        client.post(
            "/api/v1/payments/inquiry",
            headers={"Authorization": f"Bearer {support_token}"},
            json={
                "biller_code": "ELECTROCO",
                "service_code": "POSTPAID_ELECTRICITY",
                "customer_account_number": "12345678",
            },
        ).status_code
        == 403
    )

    # 3. Valid bill inquiry returns exact EGP breakdown
    inq = client.post(
        "/api/v1/payments/inquiry",
        headers={"Authorization": f"Bearer {customer_token}"},
        json={
            "biller_code": "ELECTROCO",
            "service_code": "POSTPAID_ELECTRICITY",
            "customer_account_number": "12345678",
        },
    )
    assert inq.status_code == 200
    assert inq.json()["bill_amount"] == "200.00"
    assert inq.json()["service_fee"] == "2.50"
    assert inq.json()["total_amount"] == "202.50"

    # 4. Float amount rejected (422)
    float_res = client.post(
        "/api/v1/payments",
        headers={
            "Authorization": f"Bearer {customer_token}",
            "Idempotency-Key": "idem-float",
        },
        json={
            "biller_code": "ELECTROCO",
            "service_code": "POSTPAID_ELECTRICITY",
            "customer_account_number": "12345678",
            "bill_amount": 100.5,
        },
    )
    assert float_res.status_code == 422

    # 5. Missing Idempotency-Key rejected (400)
    no_idem = client.post(
        "/api/v1/payments",
        headers={"Authorization": f"Bearer {customer_token}"},
        json={
            "biller_code": "ELECTROCO",
            "service_code": "POSTPAID_ELECTRICITY",
            "customer_account_number": "12345678",
            "bill_amount": "100.00",
        },
    )
    assert no_idem.status_code == 400

    # 6. Successful bill payment (201)
    pay_res = client.post(
        "/api/v1/payments",
        headers={
            "Authorization": f"Bearer {customer_token}",
            "Idempotency-Key": "idem-api-1",
        },
        json={
            "biller_code": "ELECTROCO",
            "service_code": "POSTPAID_ELECTRICITY",
            "customer_account_number": "12345678",
            "bill_amount": "100.00",
        },
    )
    assert pay_res.status_code == 201
    pay_body = pay_res.json()
    assert pay_body["current_state"] == "Completed"
    assert pay_body["total_amount"] == "102.50"
    assert pay_body["is_duplicate"] is False
    ref = pay_body["payment_reference"]

    # 7. Duplicate Idempotency-Key returns 200 with is_duplicate=True
    dup_res = client.post(
        "/api/v1/payments",
        headers={
            "Authorization": f"Bearer {customer_token}",
            "Idempotency-Key": "idem-api-1",
        },
        json={
            "biller_code": "ELECTROCO",
            "service_code": "POSTPAID_ELECTRICITY",
            "customer_account_number": "12345678",
            "bill_amount": "100.00",
        },
    )
    assert dup_res.status_code == 200
    assert dup_res.json()["is_duplicate"] is True
    assert dup_res.json()["payment_reference"] == ref

    # 8. Idempotency payload mismatch returns 409
    conflict_res = client.post(
        "/api/v1/payments",
        headers={
            "Authorization": f"Bearer {customer_token}",
            "Idempotency-Key": "idem-api-1",
        },
        json={
            "biller_code": "ELECTROCO",
            "service_code": "POSTPAID_ELECTRICITY",
            "customer_account_number": "12345678",
            "bill_amount": "150.00",
        },
    )
    assert conflict_res.status_code == 409

    # 9. GET /api/v1/payments/{ref} enforces ownership (403 for other customer)
    assert (
        client.get(
            f"/api/v1/payments/{ref}",
            headers={"Authorization": f"Bearer {other_customer_token}"},
        ).status_code
        == 403
    )
    owned = client.get(
        f"/api/v1/payments/{ref}",
        headers={"Authorization": f"Bearer {customer_token}"},
    )
    assert owned.status_code == 200
    assert len(owned.json()["state_history"]) == 4

    # 10. GET /api/v1/payments lists caller wallet payments
    listing = client.get(
        "/api/v1/payments",
        headers={"Authorization": f"Bearer {customer_token}"},
    )
    assert listing.status_code == 200
    assert len(listing.json()["payments"]) == 1

    # 11. Async TopUpNet returns 202 Accepted in SentToBiller
    h["topup"].next_outcome = BillerOutcome.ACCEPTED
    async_res = client.post(
        "/api/v1/payments",
        headers={
            "Authorization": f"Bearer {customer_token}",
            "Idempotency-Key": "idem-api-tun",
        },
        json={
            "biller_code": "TOPUPNET",
            "service_code": "PREPAID_TOPUP",
            "customer_account_number": "01012345678",
            "bill_amount": "50.00",
        },
    )
    assert async_res.status_code == 202
    assert async_res.json()["current_state"] == "SentToBiller"

    # 12. GET /api/v1/payments/{ref}/history returns lifecycle trail and enforces ownership
    history_res = client.get(
        f"/api/v1/payments/{ref}/history",
        headers={"Authorization": f"Bearer {customer_token}"},
    )
    assert history_res.status_code == 200
    assert history_res.json()["payment_reference"] == ref
    assert history_res.json()["current_state"] == "Completed"
    assert [step["to_state"] for step in history_res.json()["state_history"]] == [
        "Initiated",
        "FundsHeld",
        "SentToBiller",
        "Completed",
    ]
    assert (
        client.get(
            f"/api/v1/payments/{ref}/history",
            headers={"Authorization": f"Bearer {other_customer_token}"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/v1/payments/PAY-DOES-NOT-EXIST/history",
            headers={"Authorization": f"Bearer {customer_token}"},
        ).status_code
        == 404
    )


def test_get_event_bus_returns_shared_singleton() -> None:
    reset_shared_event_bus()
    try:
        bus_a = get_event_bus()
        bus_b = get_event_bus()
        assert bus_a is bus_b
        assert bus_a is get_shared_event_bus()
    finally:
        reset_shared_event_bus()
