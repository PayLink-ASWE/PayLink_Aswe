# Owner: P3 | application-level catalog and catalog admin API tests
"""End-to-end router wiring tests for the Catalog and Catalog Admin routers."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Self

import pytest
from fastapi.testclient import TestClient

from app.core.database import get_db_session
from app.core.security import create_access_token
from app.main import app
from app.modules.audit.contracts import AuditPort
from app.modules.audit.service import InMemoryAudit
from app.modules.catalog.router import get_audit_port, get_catalog_service
from app.modules.catalog.service import CatalogService
from app.modules.catalog.tests.test_catalog_service import _InMemoryCatalogRepo

_CREATE_BILLER_PAYLOAD = {
    "biller_code": "TESTCO",
    "name": "Test Utility Co",
    "category": "ELECTRICITY",
    "protocol": "REST_JSON",
    "reason": "Onboard test biller",
}


class _RecordingTransaction:
    """Minimal async transaction context manager recording commit/rollback."""

    def __init__(self, session: _RecordingSession) -> None:
        self._session = session

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> bool:
        if exc_type is None:
            self._session.committed = True
        else:
            self._session.rolled_back = True
        return False


class _RecordingSession:
    """Session double exposing only the transaction boundary used by routers."""

    def __init__(self) -> None:
        self.committed = False
        self.rolled_back = False

    def begin(self) -> _RecordingTransaction:
        return _RecordingTransaction(self)


def _auth_headers(role: str, user_id: int = 1) -> dict[str, str]:
    token = create_access_token(user_id=user_id, role=role)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def catalog_client() -> Iterator[tuple[TestClient, InMemoryAudit, _RecordingSession]]:
    """Mount the real app with an in-memory catalog repository and audit sink."""
    audit = InMemoryAudit()
    service = CatalogService(_InMemoryCatalogRepo(), audit_port=audit)
    session = _RecordingSession()
    app.dependency_overrides[get_catalog_service] = lambda: service
    app.dependency_overrides[get_db_session] = lambda: session
    try:
        yield TestClient(app), audit, session
    finally:
        app.dependency_overrides.clear()


def test_catalog_read_endpoint_is_reachable(catalog_client) -> None:
    client, _, _ = catalog_client

    response = client.get("/api/v1/billers")

    assert response.status_code == 200
    assert response.json() == []


def test_audit_port_dependency_is_wired_to_the_real_audit_service() -> None:
    port = get_audit_port(session=object())

    assert isinstance(port, AuditPort)


def test_admin_endpoint_rejects_unauthenticated_request(catalog_client) -> None:
    client, audit, session = catalog_client

    response = client.post("/api/v1/admin/billers", json=_CREATE_BILLER_PAYLOAD)

    assert response.status_code == 401
    assert audit.list_by_entity("biller", "TESTCO") == []
    assert session.committed is False


def test_admin_endpoint_rejects_non_admin_actor(catalog_client) -> None:
    client, audit, _ = catalog_client

    response = client.post(
        "/api/v1/admin/billers",
        json=_CREATE_BILLER_PAYLOAD,
        headers=_auth_headers("CUSTOMER", user_id=5),
    )

    assert response.status_code == 403
    assert audit.list_by_entity("biller", "TESTCO") == []


def test_admin_create_commits_and_records_audit_event(catalog_client) -> None:
    client, audit, session = catalog_client

    response = client.post(
        "/api/v1/admin/billers",
        json=_CREATE_BILLER_PAYLOAD,
        headers=_auth_headers("ADMIN", user_id=7),
    )

    assert response.status_code == 201
    assert response.json()["biller_code"] == "TESTCO"

    records = audit.list_by_entity("biller", "TESTCO")
    assert len(records) == 1
    record = records[0]
    assert record.actor_id == 7
    assert record.actor_role == "ADMIN"
    assert record.action == "biller.created"
    assert record.entity_name == "biller"
    assert record.entity_id == "TESTCO"
    assert record.change_details == "Onboard test biller"

    assert session.committed is True
    assert session.rolled_back is False


def test_admin_create_rejects_unsupported_category_with_400(catalog_client) -> None:
    client, audit, session = catalog_client
    payload = {**_CREATE_BILLER_PAYLOAD, "category": "TELECOM"}

    response = client.post(
        "/api/v1/admin/billers",
        json=payload,
        headers=_auth_headers("ADMIN", user_id=7),
    )

    assert response.status_code == 400
    assert "Unsupported biller category" in response.text
    assert audit.list_by_entity("biller", "TESTCO") == []
    assert session.committed is False
    assert session.rolled_back is True


def test_admin_create_duplicate_biller_returns_409(catalog_client) -> None:
    client, audit, _ = catalog_client
    headers = _auth_headers("ADMIN", user_id=7)

    first = client.post("/api/v1/admin/billers", json=_CREATE_BILLER_PAYLOAD, headers=headers)
    assert first.status_code == 201

    duplicate = client.post(
        "/api/v1/admin/billers", json=_CREATE_BILLER_PAYLOAD, headers=headers
    )

    assert duplicate.status_code == 409
    assert "already exists" in duplicate.text
    assert len(audit.list_by_entity("biller", "TESTCO")) == 1


def test_existing_accounts_wallet_and_payment_routes_remain_registered(
    catalog_client,
) -> None:
    client, _, _ = catalog_client

    assert client.get("/health").status_code == 200

    # Missing required header/body/credentials proves each router is still mounted
    # without touching a database.
    assert client.get("/wallet").status_code == 401
    assert client.post("/accounts/register", json={}).status_code == 422
    inquiry = client.post(
        "/api/v1/payments/inquiry",
        json={
            "biller_code": "ELECTROCO",
            "service_code": "POSTPAID_ELECTRICITY",
            "customer_account_number": "12345678",
        },
    )
    assert inquiry.status_code == 401

    paths = app.openapi()["paths"]
    assert "/api/v1/billers" in paths
    assert "/api/v1/admin/billers" in paths
    assert "/wallet" in paths
    assert "/accounts/register" in paths
    assert "/api/v1/payments/inquiry" in paths
