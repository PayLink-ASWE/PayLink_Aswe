# Owner: P3 | support payment search API tests
"""End-to-end API tests for GET /api/v1/support/payments/{payment_reference} (FR-20)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Self

import pytest
from fastapi.testclient import TestClient

from app.core.database import get_db_session
from app.core.money import Money
from app.core.security import create_access_token
from app.main import app
from app.modules.audit.service import InMemoryAudit
from app.modules.payments.contracts import (
    PaymentDetail,
    PaymentQueryPort,
    StateHistoryItem,
)
from app.modules.payments.states import PaymentStatus
from app.modules.support.router import get_audit_port, get_payment_query_port


class _InMemoryPaymentQueryStub:
    """In-memory PaymentQueryPort double serving a realistic PaymentDetail."""

    def __init__(self, records: dict[str, PaymentDetail]) -> None:
        self._records = records

    async def get_payment_by_reference(
        self, payment_reference: str
    ) -> PaymentDetail | None:
        return self._records.get(payment_reference)

    async def list_payments_for_wallet(
        self,
        wallet_id: int,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[PaymentDetail]:
        _ = (limit, offset)
        return [item for item in self._records.values() if item.wallet_id == wallet_id]


def _sample_payment_detail(payment_reference: str = "PAY-20261214-0001") -> PaymentDetail:
    t0 = datetime(2026, 12, 14, 10, 0, 0, tzinfo=UTC)
    t1 = datetime(2026, 12, 14, 10, 0, 1, tzinfo=UTC)
    t2 = datetime(2026, 12, 14, 10, 0, 2, tzinfo=UTC)
    t3 = datetime(2026, 12, 14, 10, 0, 3, tzinfo=UTC)
    return PaymentDetail(
        id=42,
        payment_reference=payment_reference,
        idempotency_key="idem-support-001",
        wallet_id=7,
        customer_user_id=101,
        biller_code="ELECTROCO",
        service_code="POSTPAID_ELECTRICITY",
        agent_id=None,
        biller_reference="ELC-PAY-0001",
        customer_account_number="1234567890",
        bill_amount=Money(Decimal("250.00")),
        service_fee=Money(Decimal("2.50")),
        agent_commission=Money(Decimal("0.00")),
        total_amount=Money(Decimal("252.50")),
        currency="EGP",
        current_state=PaymentStatus.COMPLETED,
        retry_count=0,
        created_at=t0,
        updated_at=t3,
        state_history=(
            StateHistoryItem(
                from_state=None,
                to_state="Initiated",
                transition_event="payment.initiated",
                reason="Payment request created",
                created_at=t0,
            ),
            StateHistoryItem(
                from_state="Initiated",
                to_state="FundsHeld",
                transition_event="wallet.held",
                reason="Funds reserved in wallet",
                created_at=t1,
            ),
            StateHistoryItem(
                from_state="FundsHeld",
                to_state="SentToBiller",
                transition_event="biller.dispatched",
                reason="Sent to ELECTROCO",
                created_at=t2,
            ),
            StateHistoryItem(
                from_state="SentToBiller",
                to_state="Completed",
                transition_event="biller.confirmed",
                reason="Biller confirmed payment",
                created_at=t3,
            ),
        ),
    )


def _auth_headers(role: str, user_id: int = 50) -> dict[str, str]:
    token = create_access_token(user_id=user_id, role=role)
    return {"Authorization": f"Bearer {token}"}


class _NoopTransaction:
    """Async no-op transaction context for API tests without a database."""

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> bool:
        return False


class _NoopSession:
    """Session double exposing only the transaction boundary used by the router."""

    def begin(self) -> _NoopTransaction:
        return _NoopTransaction()


@pytest.fixture()
def support_client() -> Iterator[tuple[TestClient, InMemoryAudit]]:
    detail = _sample_payment_detail()
    query_stub = _InMemoryPaymentQueryStub({detail.payment_reference: detail})
    assert isinstance(query_stub, PaymentQueryPort)
    audit = InMemoryAudit()
    app.dependency_overrides[get_payment_query_port] = lambda: query_stub
    app.dependency_overrides[get_audit_port] = lambda: audit
    app.dependency_overrides[get_db_session] = lambda: _NoopSession()
    try:
        yield TestClient(app), audit
    finally:
        app.dependency_overrides.clear()


def test_support_route_is_mounted_on_main_app() -> None:
    paths = app.openapi()["paths"]
    assert "/api/v1/support/payments/{payment_reference}" in paths


def test_support_user_receives_payment_details_and_full_state_history(
    support_client: tuple[TestClient, InMemoryAudit],
) -> None:
    client, _ = support_client
    response = client.get(
        "/api/v1/support/payments/PAY-20261214-0001",
        headers=_auth_headers("SUPPORT", user_id=50),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["payment_reference"] == "PAY-20261214-0001"
    assert body["biller_code"] == "ELECTROCO"
    assert body["bill_amount"] == "250.00"
    assert body["service_fee"] == "2.50"
    assert body["total_amount"] == "252.50"
    assert body["currency"] == "EGP"
    assert body["current_state"] == "Completed"
    assert [item["to_state"] for item in body["state_history"]] == [
        "Initiated",
        "FundsHeld",
        "SentToBiller",
        "Completed",
    ]


def test_support_payment_lookup_is_audited(
    support_client: tuple[TestClient, InMemoryAudit],
) -> None:
    client, audit = support_client

    response = client.get(
        "/api/v1/support/payments/PAY-20261214-0001",
        headers=_auth_headers("SUPPORT", user_id=50),
    )

    assert response.status_code == 200
    records = audit.list_by_entity("payment", "PAY-20261214-0001")
    assert len(records) == 1
    record = records[0]
    assert record.actor_id == 50
    assert record.actor_role == "SUPPORT"
    assert record.action == "support.payment_viewed"
    assert record.entity_name == "payment"
    assert record.entity_id == "PAY-20261214-0001"
    assert record.change_details


def test_support_unknown_reference_returns_404(
    support_client: tuple[TestClient, InMemoryAudit],
) -> None:
    client, audit = support_client
    response = client.get(
        "/api/v1/support/payments/PAY-DOES-NOT-EXIST",
        headers=_auth_headers("SUPPORT", user_id=50),
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "payment_not_found"
    assert audit.list_by_entity("payment", "PAY-DOES-NOT-EXIST") == []


def test_support_endpoint_rejects_unauthenticated_and_non_support_roles(
    support_client: tuple[TestClient, InMemoryAudit],
) -> None:
    client, _ = support_client
    unauth = client.get("/api/v1/support/payments/PAY-20261214-0001")
    assert unauth.status_code == 401

    for role in ("CUSTOMER", "AGENT", "ADMIN"):
        res = client.get(
            "/api/v1/support/payments/PAY-20261214-0001",
            headers=_auth_headers(role, user_id=10),
        )
        assert res.status_code == 403, f"Expected 403 for role {role}, got {res.status_code}"


def test_support_endpoint_integrates_with_real_payment_service_query_port() -> None:
    from app.modules.payments.contracts import CreatePaymentCommand
    from app.modules.payments.tests.test_payment_service_and_retry import _make_harness

    harness = _make_harness(initial_balance=Decimal("500.00"))
    svc = harness["svc"]
    assert isinstance(svc, PaymentQueryPort)

    created = asyncio.run(
        svc.pay_bill(
            CreatePaymentCommand(
                actor_user_id=1,
                actor_role="CUSTOMER",
                customer_user_id=1,
                idempotency_key="idem-support-e2e-1",
                biller_code="ELECTROCO",
                service_code="POSTPAID_ELECTRICITY",
                customer_account_number="12345678",
                bill_amount=Money(Decimal("100.00")),
            )
        )
    )

    app.dependency_overrides[get_payment_query_port] = lambda: svc
    app.dependency_overrides[get_audit_port] = lambda: InMemoryAudit()
    app.dependency_overrides[get_db_session] = lambda: _NoopSession()
    try:
        client = TestClient(app)
        res = client.get(
            f"/api/v1/support/payments/{created.payment_reference}",
            headers=_auth_headers("SUPPORT", user_id=55),
        )
        assert res.status_code == 200
        data = res.json()
        assert data["payment_reference"] == created.payment_reference
        assert data["current_state"] == "Completed"
        assert len(data["state_history"]) == 4
    finally:
        app.dependency_overrides.clear()
