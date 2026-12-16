# Owner: P2 (per Executive Appendix E & Section K; original stub header was P4) | hard-case test 1
"""HC-1: Duplicate payment requests / double-click with identical Idempotency-Key
must return the original payment result with zero duplicate charges (FR-10, US-12, NFR-1).
"""

from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.errors import (
    DomainValidationError,
    IdempotencyConflictError,
    register_exception_handlers,
)
from app.core.money import Money
from app.core.security import create_access_token
from app.modules.biller_integration.port import BillerOutcome
from app.modules.payments.contracts import CreatePaymentCommand, PaymentRejectedError
from app.modules.payments.repository import DuplicateIdempotencyKeyError
from app.modules.payments.router import (
    get_payment_service,
    get_wallet_lookup_service,
)
from app.modules.payments.router import (
    router as payments_router,
)
from app.modules.payments.states import PaymentStatus
from app.modules.payments.tests.test_payment_service_and_retry import _make_harness


def _build_api_client(*, initial_balance: Decimal = Decimal("500.00")):
    h = _make_harness(initial_balance=initial_balance)
    api = FastAPI()
    register_exception_handlers(api)
    api.include_router(payments_router)
    api.dependency_overrides[get_payment_service] = lambda: h["svc"]
    api.dependency_overrides[get_wallet_lookup_service] = lambda: h["wallet"]
    return TestClient(api), h


def test_hc1_sequential_duplicate_idempotency_key_returns_original_with_zero_double_charge() -> None:
    client, h = _build_api_client(initial_balance=Decimal("500.00"))
    agent_token = create_access_token(user_id=2, role="AGENT")
    headers = {
        "Authorization": f"Bearer {agent_token}",
        "Idempotency-Key": "hc1-double-click-001",
    }
    payload = {
        "biller_code": "ELECTROCO",
        "service_code": "POSTPAID_ELECTRICITY",
        "customer_account_number": "12345678",
        "bill_amount": "100.00",
        "customer_user_id": 1,
    }

    first = client.post("/api/v1/payments", headers=headers, json=payload)
    second = client.post("/api/v1/payments", headers=headers, json=payload)
    third = client.post("/api/v1/payments", headers=headers, json=payload)

    assert first.status_code == 201
    assert second.status_code == 200
    assert third.status_code == 200

    first_body = first.json()
    second_body = second.json()
    third_body = third.json()

    assert first_body["current_state"] == "Completed"
    assert first_body["is_duplicate"] is False
    assert second_body["is_duplicate"] is True
    assert third_body["is_duplicate"] is True
    assert second_body["payment_reference"] == first_body["payment_reference"]
    assert third_body["payment_reference"] == first_body["payment_reference"]

    # Exactly 1 biller charge, 1 customer debit (102.50), and 1 agent commission (1.00).
    assert h["electro"].pay_calls == 1
    assert h["wallet"].available[h["cust_wid"]] == Decimal("397.50")
    assert h["wallet"].held[h["cust_wid"]] == Decimal("0.00")
    assert h["wallet"].available[h["agent_wid"]] == Decimal("1.00")
    assert len(h["completed_events"]) == 1


def test_hc1_concurrent_double_click_same_idempotency_key_never_double_charges() -> None:
    h = _make_harness(initial_balance=Decimal("500.00"))
    repo = h["repo"]
    original_create = repo.create_payment
    first_seen = False

    async def racing_create_payment(aggregate, *, customer_user_id=None):
        nonlocal first_seen
        if not first_seen:
            first_seen = True
            await asyncio.sleep(0.02)
        else:
            # Force the DB unique-constraint race path even if fast-path ran concurrently.
            await asyncio.sleep(0.04)
            if aggregate.idempotency_key in repo._by_idempotency:
                raise DuplicateIdempotencyKeyError(aggregate.idempotency_key)
        return await original_create(aggregate, customer_user_id=customer_user_id)

    repo.create_payment = racing_create_payment  # type: ignore[method-assign]

    async def _run() -> None:
        cmd = CreatePaymentCommand(
            actor_user_id=1,
            actor_role="CUSTOMER",
            customer_user_id=1,
            idempotency_key="hc1-concurrent-race-1",
            biller_code="ELECTROCO",
            service_code="POSTPAID_ELECTRICITY",
            customer_account_number="12345678",
            bill_amount=Money(Decimal("100.00")),
        )
        res_a, res_b = await asyncio.gather(
            h["svc"].pay_bill(cmd),
            h["svc"].pay_bill(cmd),
        )
        assert res_a.payment_reference == res_b.payment_reference
        assert sorted([res_a.is_duplicate, res_b.is_duplicate]) == [False, True]
        assert h["electro"].pay_calls == 1
        assert h["wallet"].available[h["cust_wid"]] == Decimal("397.50")
        assert h["wallet"].held[h["cust_wid"]] == Decimal("0.00")

    asyncio.run(_run())


@pytest.mark.parametrize(
    "mutated_fields",
    [
        {"bill_amount": Money(Decimal("150.00"))},
        {"customer_account_number": "99998888"},
        {"biller_code": "TOPUPNET", "service_code": "PREPAID_TOPUP"},
    ],
)
def test_hc1_idempotency_key_payload_mismatch_rejected_with_conflict(
    mutated_fields: dict[str, object],
) -> None:
    h = _make_harness(initial_balance=Decimal("500.00"))

    async def _run() -> None:
        base_cmd = CreatePaymentCommand(
            actor_user_id=1,
            actor_role="CUSTOMER",
            customer_user_id=1,
            idempotency_key="hc1-conflict-key",
            biller_code="ELECTROCO",
            service_code="POSTPAID_ELECTRICITY",
            customer_account_number="12345678",
            bill_amount=Money(Decimal("100.00")),
        )
        first = await h["svc"].pay_bill(base_cmd)
        assert first.current_state is PaymentStatus.COMPLETED

        conflicting_cmd = CreatePaymentCommand(
            actor_user_id=1,
            actor_role="CUSTOMER",
            customer_user_id=1,
            idempotency_key="hc1-conflict-key",
            biller_code=str(mutated_fields.get("biller_code", "ELECTROCO")),
            service_code=str(mutated_fields.get("service_code", "POSTPAID_ELECTRICITY")),
            customer_account_number=str(
                mutated_fields.get("customer_account_number", "12345678")
            ),
            bill_amount=mutated_fields.get("bill_amount", Money(Decimal("100.00"))),  # type: ignore[arg-type]
        )
        with pytest.raises(IdempotencyConflictError):
            await h["svc"].pay_bill(conflicting_cmd)

        assert h["electro"].pay_calls == 1
        assert h["topup"].pay_calls == 0
        assert h["wallet"].available[h["cust_wid"]] == Decimal("397.50")

    asyncio.run(_run())


def test_hc1_in_flight_and_rejected_idempotency_replays() -> None:
    client, h = _build_api_client(initial_balance=Decimal("500.00"))
    customer_token = create_access_token(user_id=1, role="CUSTOMER")

    # 1. In-flight SentToBiller replay returns 200 with in_progress=True and no extra hold
    h["topup"].next_outcome = BillerOutcome.ACCEPTED
    tun_headers = {
        "Authorization": f"Bearer {customer_token}",
        "Idempotency-Key": "hc1-inflight-tun",
    }
    tun_payload = {
        "biller_code": "TOPUPNET",
        "service_code": "PREPAID_TOPUP",
        "customer_account_number": "01012345678",
        "bill_amount": "100.00",
    }
    first = client.post("/api/v1/payments", headers=tun_headers, json=tun_payload)
    replay = client.post("/api/v1/payments", headers=tun_headers, json=tun_payload)

    assert first.status_code == 202
    assert first.json()["current_state"] == "SentToBiller"
    assert replay.status_code == 200
    assert replay.json()["is_duplicate"] is True
    assert replay.json()["in_progress"] is True
    assert replay.json()["payment_reference"] == first.json()["payment_reference"]
    assert h["topup"].pay_calls == 1
    assert h["wallet"].held[h["cust_wid"]] == Decimal("101.50")

    # 2. Rejected payment replay returns original Rejected status without extra attempts
    async def _run_rejected_replay() -> None:
        h_low = _make_harness(initial_balance=Decimal("10.00"))
        cmd = CreatePaymentCommand(
            actor_user_id=1,
            actor_role="CUSTOMER",
            customer_user_id=1,
            idempotency_key="hc1-rejected-1",
            biller_code="ELECTROCO",
            service_code="POSTPAID_ELECTRICITY",
            customer_account_number="12345678",
            bill_amount=Money(Decimal("100.00")),
        )
        with pytest.raises(PaymentRejectedError):
            await h_low["svc"].pay_bill(cmd)
        replayed = await h_low["svc"].pay_bill(cmd)
        assert replayed.is_duplicate is True
        assert replayed.in_progress is False
        assert replayed.current_state is PaymentStatus.REJECTED
        assert h_low["electro"].pay_calls == 0
        assert h_low["wallet"].held[h_low["cust_wid"]] == Decimal("0.00")

    asyncio.run(_run_rejected_replay())


def test_hc1_missing_blank_or_overlong_idempotency_key_rejected() -> None:
    client, h = _build_api_client(initial_balance=Decimal("500.00"))
    customer_token = create_access_token(user_id=1, role="CUSTOMER")
    payload = {
        "biller_code": "ELECTROCO",
        "service_code": "POSTPAID_ELECTRICITY",
        "customer_account_number": "12345678",
        "bill_amount": "50.00",
    }

    missing = client.post(
        "/api/v1/payments",
        headers={"Authorization": f"Bearer {customer_token}"},
        json=payload,
    )
    blank = client.post(
        "/api/v1/payments",
        headers={
            "Authorization": f"Bearer {customer_token}",
            "Idempotency-Key": "   ",
        },
        json=payload,
    )
    overlong = client.post(
        "/api/v1/payments",
        headers={
            "Authorization": f"Bearer {customer_token}",
            "Idempotency-Key": "x" * 65,
        },
        json=payload,
    )

    assert missing.status_code == 400
    assert blank.status_code == 400
    assert overlong.status_code == 400
    assert h["electro"].pay_calls == 0
    assert h["wallet"].available[h["cust_wid"]] == Decimal("500.00")

    async def _check_domain_validation() -> None:
        with pytest.raises(DomainValidationError):
            await h["svc"].pay_bill(
                CreatePaymentCommand(
                    actor_user_id=1,
                    actor_role="CUSTOMER",
                    customer_user_id=1,
                    idempotency_key="   ",
                    biller_code="ELECTROCO",
                    service_code="POSTPAID_ELECTRICITY",
                    customer_account_number="12345678",
                    bill_amount=Money(Decimal("50.00")),
                )
            )

    asyncio.run(_check_domain_validation())
