# Owner: P3 | TopUpNet callback end-to-end integration tests
"""App-level E2E tests wiring callbacks_router -> SQLite dedup -> real P2 PaymentService."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.core.money import Money
from app.main import app
from app.modules.audit.service import InMemoryAudit
from app.modules.biller_integration.adapters.topupnet import TopUpNetAdapter
from app.modules.biller_integration.callback_deduplication import (
    SqlAlchemyCallbackDeduplicator,
)
from app.modules.biller_integration.callbacks_router import (
    get_callback_audit_port,
    get_callback_deduplicator,
    get_payment_result_port,
    get_topupnet_adapter,
)
from app.modules.biller_integration.models import CallbackEventModel
from app.modules.biller_integration.port import (
    BillerOutcome,
    CallbackVerificationError,
)
from app.modules.payments.contracts import CreatePaymentCommand
from app.modules.payments.states import PaymentStatus


class _StubCallbackVerifier:
    def verify(self, raw_body: bytes, headers: Mapping[str, str]) -> None:
        _ = raw_body
        if headers.get("x-test-callback-signature") != "valid-e2e-sig":
            raise CallbackVerificationError("Invalid callback signature")


class _AsyncSqliteSessionAdapter:
    """AsyncSession-compatible wrapper delegating SQL execution to sync SQLite."""

    def __init__(self, sync_session: Session) -> None:
        self._sync = sync_session

    def add(self, instance: Any) -> None:
        self._sync.add(instance)

    def in_transaction(self) -> bool:
        return self._sync.in_transaction()

    @asynccontextmanager
    async def begin(self):
        tx = self._sync.begin()
        try:
            yield tx
            tx.commit()
        except Exception:
            tx.rollback()
            raise

    @asynccontextmanager
    async def begin_nested(self):
        nested = self._sync.begin_nested()
        try:
            yield nested
            nested.commit()
        except Exception:
            nested.rollback()
            raise

    async def flush(self) -> None:
        self._sync.flush()

    async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
        return self._sync.execute(statement, *args, **kwargs)


def _sqlite_session_factory(db_path: Path) -> sessionmaker[Session]:
    engine = create_engine(
        f"sqlite:///{db_path.as_posix()}",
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
    return sessionmaker(bind=engine, expire_on_commit=False)


def test_topupnet_callback_route_is_mounted_on_main_app() -> None:
    assert "/api/v1/callbacks/topupnet" in app.openapi()["paths"]


def test_topupnet_callback_e2e_success_duplicate_failure_and_unknown_ref(
    tmp_path: Path,
) -> None:
    from app.modules.payments.tests.test_payment_service_and_retry import _make_harness

    harness = _make_harness(initial_balance=Decimal("500.00"))
    harness["topup"].next_outcome = BillerOutcome.ACCEPTED
    svc = harness["svc"]
    session_factory = _sqlite_session_factory(tmp_path / "callbacks_e2e.db")
    audit = InMemoryAudit()
    adapter = TopUpNetAdapter(
        base_url="http://topupnet.test",
        signature_verifier=_StubCallbackVerifier(),
    )

    # Create two pending SentToBiller TopUpNet payments (100.00 + 1.50 fee each)
    p1 = asyncio.run(
        svc.pay_bill(
            CreatePaymentCommand(
                actor_user_id=1,
                actor_role="CUSTOMER",
                customer_user_id=1,
                idempotency_key="idem-cb-e2e-1",
                biller_code="TOPUPNET",
                service_code="PREPAID_TOPUP",
                customer_account_number="01012345678",
                bill_amount=Money(Decimal("100.00")),
            )
        )
    )
    p2 = asyncio.run(
        svc.pay_bill(
            CreatePaymentCommand(
                actor_user_id=1,
                actor_role="CUSTOMER",
                customer_user_id=1,
                idempotency_key="idem-cb-e2e-2",
                biller_code="TOPUPNET",
                service_code="PREPAID_TOPUP",
                customer_account_number="01012345678",
                bill_amount=Money(Decimal("100.00")),
            )
        )
    )
    assert p1.current_state is PaymentStatus.SENT_TO_BILLER
    assert p2.current_state is PaymentStatus.SENT_TO_BILLER
    assert harness["wallet"].held[harness["cust_wid"]] == Decimal("203.00")
    assert harness["wallet"].available[harness["cust_wid"]] == Decimal("297.00")

    def _dedup_override():
        with session_factory() as session:
            yield SqlAlchemyCallbackDeduplicator(_AsyncSqliteSessionAdapter(session))

    app.dependency_overrides[get_topupnet_adapter] = lambda: adapter
    app.dependency_overrides[get_callback_deduplicator] = _dedup_override
    app.dependency_overrides[get_payment_result_port] = lambda: svc
    app.dependency_overrides[get_callback_audit_port] = lambda: audit

    try:
        client = TestClient(app)

        # 1. Valid success callback -> Completed + wallet settled
        success_body = json.dumps(
            {
                "event_id": "evt-e2e-success-1",
                "payment_reference": p1.payment_reference,
                "provider_reference": "TUN-DONE-1",
                "status": "success",
                "amount": "100.00",
            }
        ).encode("utf-8")
        res1 = client.post(
            "/api/v1/callbacks/topupnet",
            content=success_body,
            headers={"x-test-callback-signature": "valid-e2e-sig"},
        )
        assert res1.status_code == 200
        assert res1.json() == {
            "payment_reference": p1.payment_reference,
            "accepted": True,
            "duplicate": False,
            "payment_state": "Completed",
        }
        assert harness["wallet"].held[harness["cust_wid"]] == Decimal("101.50")
        assert harness["wallet"].available[harness["cust_wid"]] == Decimal("297.00")

        # 2. Duplicate success callback -> 200 duplicate=True, zero extra ledger movement
        res1_dup = client.post(
            "/api/v1/callbacks/topupnet",
            content=success_body,
            headers={"x-test-callback-signature": "valid-e2e-sig"},
        )
        assert res1_dup.status_code == 200
        assert res1_dup.json()["duplicate"] is True
        assert res1_dup.json()["payment_state"] == "Completed"
        assert harness["wallet"].available[harness["cust_wid"]] == Decimal("297.00")

        # 3. Valid failure callback -> Failed -> Refunded + hold released to available
        fail_body = json.dumps(
            {
                "event_id": "evt-e2e-fail-2",
                "payment_reference": p2.payment_reference,
                "provider_reference": "TUN-FAIL-2",
                "status": "failed",
                "error_code": "SUBSCRIBER_BARRED",
                "reason": "Line suspended",
            }
        ).encode("utf-8")
        res2 = client.post(
            "/api/v1/callbacks/topupnet",
            content=fail_body,
            headers={"x-test-callback-signature": "valid-e2e-sig"},
        )
        assert res2.status_code == 200
        assert res2.json()["payment_state"] == "Refunded"
        assert harness["wallet"].held[harness["cust_wid"]] == Decimal("0.00")
        assert harness["wallet"].available[harness["cust_wid"]] == Decimal("398.50")

        # 4. Unknown payment reference -> 404 and DB claim rolls back cleanly
        unknown_body = json.dumps(
            {
                "event_id": "evt-e2e-unknown-3",
                "payment_reference": "PAY-UNKNOWN-9999",
                "status": "success",
            }
        ).encode("utf-8")
        res_unknown = client.post(
            "/api/v1/callbacks/topupnet",
            content=unknown_body,
            headers={"x-test-callback-signature": "valid-e2e-sig"},
        )
        assert res_unknown.status_code == 404
        assert res_unknown.json()["error"]["code"] == "payment_not_found"

        with session_factory() as check_session:
            events = check_session.execute(select(CallbackEventModel)).scalars().all()
            assert {e.event_id for e in events} == {
                "evt-e2e-success-1",
                "evt-e2e-fail-2",
            }
    finally:
        app.dependency_overrides.clear()
