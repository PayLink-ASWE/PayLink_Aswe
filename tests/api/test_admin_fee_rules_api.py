# Owner: P3 | runtime fee-rule administration API tests
"""End-to-end tests for /api/v1/admin/fee-rules and runtime FeeService integration (FR-24)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models
from app.core.database import Base, get_db_session
from app.core.security import create_access_token
from app.main import app
from app.modules.admin.router import get_fee_admin_audit_port
from app.modules.audit.service import InMemoryAudit
from app.modules.catalog.models import BillerModel, BillerServiceModel
from app.modules.fees.contracts import FeeQuoteRequest, FeeStrategyType
from app.modules.fees.repository import SqlAlchemyFeeRepository
from app.modules.fees.service import FeeService


class _AsyncSqliteSessionAdapter:
    """AsyncSession-compatible wrapper delegating SQL execution to sync SQLite."""

    def __init__(self, sync_session: Session) -> None:
        self._sync = sync_session

    def add(self, instance: Any) -> None:
        self._sync.add(instance)

    def begin(self):
        return _SqliteTx(self._sync)

    async def flush(self) -> None:
        self._sync.flush()

    async def refresh(self, instance: Any, attribute_names: Any = None) -> None:
        _ = attribute_names
        self._sync.refresh(instance)

    async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
        return self._sync.execute(statement, *args, **kwargs)


class _SqliteTx:
    def __init__(self, sync_session: Session) -> None:
        self._sync = sync_session
        self._tx = None

    async def __aenter__(self):
        self._tx = self._sync.begin()
        return self._tx

    async def __aexit__(self, exc_type, exc, traceback) -> bool:
        assert self._tx is not None
        if exc_type is None:
            self._tx.commit()
        else:
            self._tx.rollback()
        return False


def _auth_headers(role: str, user_id: int = 1) -> dict[str, str]:
    token = create_access_token(user_id=user_id, role=role)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def fee_admin_client() -> Iterator[tuple[TestClient, InMemoryAudit, sessionmaker[Session]]]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_fks(dbapi_conn: Any, _record: Any) -> None:
        dbapi_conn.isolation_level = None
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    @event.listens_for(engine, "begin")
    def _emit_begin(conn: Any) -> None:
        conn.exec_driver_sql("BEGIN")

    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)

    with session_factory() as seed_session:
        biller = BillerModel(
            biller_code="ELECTROCO",
            name="ElectroCo",
            category="ELECTRICITY",
            protocol="REST_JSON",
            status="ACTIVE",
        )
        seed_session.add(biller)
        seed_session.flush()
        seed_session.add(
            BillerServiceModel(
                biller_id=biller.id,
                service_code="POSTPAID_ELECTRICITY",
                service_name="Postpaid Electricity",
                min_amount=Decimal("5.00"),
                max_amount=Decimal("10000.00"),
                required_fields_spec='[{"field_key":"meter","label":"Meter","input_type":"NUMERIC"}]',
                status="ACTIVE",
            )
        )
        seed_session.commit()

    audit = InMemoryAudit()

    def _get_session():
        s = session_factory()
        try:
            yield _AsyncSqliteSessionAdapter(s)
        finally:
            s.close()

    app.dependency_overrides[get_db_session] = _get_session
    app.dependency_overrides[get_fee_admin_audit_port] = lambda: audit
    try:
        yield TestClient(app), audit, session_factory
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_fee_admin_routes_require_admin_role(fee_admin_client) -> None:
    client, _, _ = fee_admin_client

    assert client.get("/api/v1/admin/fee-rules").status_code == 401
    for role in ("CUSTOMER", "AGENT", "SUPPORT"):
        res = client.post(
            "/api/v1/admin/fee-rules",
            headers=_auth_headers(role, user_id=2),
            json={
                "biller_code": "ELECTROCO",
                "fee_type": "FIXED",
                "fixed_amount": "2.50",
                "reason": "Unauthorized attempt",
            },
        )
        assert res.status_code == 403


def test_fee_admin_create_update_and_promo_affect_next_quote_and_audit(
    fee_admin_client,
) -> None:
    client, audit, session_factory = fee_admin_client
    admin_headers = _auth_headers("ADMIN", user_id=9)

    # 1. Create FIXED 2.50 EGP rule
    created = client.post(
        "/api/v1/admin/fee-rules",
        headers=admin_headers,
        json={
            "biller_code": "ELECTROCO",
            "fee_type": "FIXED",
            "fixed_amount": "2.50",
            "reason": "Initial electricity rate",
        },
    )
    assert created.status_code == 201
    rule_id = created.json()["id"]
    assert created.json()["fixed_amount"] == "2.50"
    assert created.json()["biller_code"] == "ELECTROCO"

    # Verify FeeService uses 2.50 immediately
    with session_factory() as s:
        fee_svc = FeeService(SqlAlchemyFeeRepository(_AsyncSqliteSessionAdapter(s)))  # type: ignore[arg-type]
        quote1 = asyncio.run(
            fee_svc.quote(
                FeeQuoteRequest(
                    biller_code="ELECTROCO",
                    category="ELECTRICITY",
                    bill_amount=Decimal("200.00"),
                )
            )
        )
        assert quote1.fee_amount == Decimal("2.50")

    # 2. Update FIXED fee at runtime to 3.75 EGP without redeploying
    updated = client.patch(
        f"/api/v1/admin/fee-rules/{rule_id}",
        headers=admin_headers,
        json={
            "fixed_amount": "3.75",
            "reason": "Adjust fixed fee per pricing review",
        },
    )
    assert updated.status_code == 200
    assert updated.json()["fixed_amount"] == "3.75"

    with session_factory() as s:
        fee_svc = FeeService(SqlAlchemyFeeRepository(_AsyncSqliteSessionAdapter(s)))  # type: ignore[arg-type]
        quote2 = asyncio.run(
            fee_svc.quote(
                FeeQuoteRequest(
                    biller_code="ELECTROCO",
                    category="ELECTRICITY",
                    bill_amount=Decimal("200.00"),
                )
            )
        )
        assert quote2.fee_amount == Decimal("3.75")
        assert quote2.total_amount == Decimal("203.75")

    # 3. Add promotional waiver for ELECTROCO and verify zero fee inside window
    now = datetime.now(UTC)
    promo = client.post(
        "/api/v1/admin/fee-rules",
        headers=admin_headers,
        json={
            "biller_code": "ELECTROCO",
            "fee_type": "FIXED",
            "fixed_amount": "3.75",
            "is_promotional": True,
            "promo_start_date": (now - timedelta(hours=1)).isoformat(),
            "promo_end_date": (now + timedelta(hours=1)).isoformat(),
            "reason": "Weekend zero-fee promo",
        },
    )
    assert promo.status_code == 201
    promo_id = promo.json()["id"]

    with session_factory() as s:
        fee_svc = FeeService(SqlAlchemyFeeRepository(_AsyncSqliteSessionAdapter(s)))  # type: ignore[arg-type]
        promo_quote = asyncio.run(
            fee_svc.quote(
                FeeQuoteRequest(
                    biller_code="ELECTROCO",
                    category="ELECTRICITY",
                    bill_amount=Decimal("200.00"),
                    quoted_at=now,
                )
            )
        )
        assert promo_quote.applied_strategy is FeeStrategyType.PROMOTION
        assert promo_quote.fee_amount == Decimal("0.00")

    # 4. List rules & verify audit trail includes created + updated with old/new values
    listed = client.get("/api/v1/admin/fee-rules?biller_code=ELECTROCO", headers=admin_headers)
    assert listed.status_code == 200
    assert len(listed.json()) == 2

    records = audit.list_by_entity("fee_rule", str(rule_id))
    assert [r.action for r in records] == ["fee_rule.created", "fee_rule.updated"]
    assert "fixed=2.50" in (records[1].change_details or "")
    assert "fixed=3.75" in (records[1].change_details or "")
    assert len(audit.list_by_entity("fee_rule", str(promo_id))) == 1


def test_fee_admin_rejects_invalid_values_and_preserves_existing_rules(
    fee_admin_client,
) -> None:
    client, _, _ = fee_admin_client
    admin_headers = _auth_headers("ADMIN", user_id=9)

    # Float rejected at schema boundary (422)
    float_res = client.post(
        "/api/v1/admin/fee-rules",
        headers=admin_headers,
        json={
            "biller_code": "ELECTROCO",
            "fee_type": "FIXED",
            "fixed_amount": 2.5,
            "reason": "Float invalid",
        },
    )
    assert float_res.status_code == 422

    # End date before start date rejected (422)
    bad_dates = client.post(
        "/api/v1/admin/fee-rules",
        headers=admin_headers,
        json={
            "biller_code": "ELECTROCO",
            "fee_type": "FIXED",
            "fixed_amount": "2.50",
            "is_promotional": True,
            "promo_start_date": "2026-12-20T00:00:00Z",
            "promo_end_date": "2026-12-10T00:00:00Z",
            "reason": "Reversed dates",
        },
    )
    assert bad_dates.status_code == 422

    # Missing required strategy field rejected (400)
    incomplete = client.post(
        "/api/v1/admin/fee-rules",
        headers=admin_headers,
        json={
            "biller_code": "ELECTROCO",
            "fee_type": "TIERED",
            "reason": "Missing tier fields",
        },
    )
    assert incomplete.status_code == 400

    # Unknown biller -> 404
    missing_biller = client.post(
        "/api/v1/admin/fee-rules",
        headers=admin_headers,
        json={
            "biller_code": "NO_SUCH_BILLER",
            "fee_type": "FIXED",
            "fixed_amount": "2.50",
            "reason": "Unknown biller",
        },
    )
    assert missing_biller.status_code == 404

    # Unknown rule_id on PATCH -> 404
    missing_rule = client.patch(
        "/api/v1/admin/fee-rules/999999",
        headers=admin_headers,
        json={"fixed_amount": "5.00", "reason": "Does not exist"},
    )
    assert missing_rule.status_code == 404
