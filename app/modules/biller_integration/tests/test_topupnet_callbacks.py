# Owner: P3 | topupnet callback endpoint and handoff tests
"""Tests for TopUpNet callback verification, validation, deduplication, and P2 handoff."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Mapping
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - register all tables in Base.metadata
from app.core.database import Base
from app.modules.audit.service import InMemoryAudit
from app.modules.biller_integration.adapters.topupnet import (
    CallbackSignatureVerifier,
    TopUpNetAdapter,
)
from app.modules.biller_integration.callback_deduplication import (
    SqlAlchemyCallbackDeduplicator,
)
from app.modules.biller_integration.callbacks_router import (
    InMemoryCallbackDeduplicator,
    get_callback_audit_port,
    get_callback_deduplicator,
    get_payment_result_port,
    get_topupnet_adapter,
    receive_topupnet_callback,
)
from app.modules.biller_integration.callbacks_router import (
    router as callbacks_router,
)
from app.modules.biller_integration.models import CallbackEventModel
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

    def __init__(self, *, delay_seconds: float = 0.0) -> None:
        self.received: list[BillerPaymentResult] = []
        self._delay_seconds = delay_seconds

    async def apply_provider_result(
        self,
        result: BillerPaymentResult,
    ) -> ProviderResultAck:
        if self._delay_seconds > 0:
            await asyncio.sleep(self._delay_seconds)
        self.received.append(result)
        state = "Completed" if result.outcome is BillerOutcome.COMPLETED else "Refunded"
        return ProviderResultAck(
            payment_reference=result.payment_reference,
            accepted=True,
            duplicate=False,
            payment_state=state,
        )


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


def _create_sqlite_session_factory() -> sessionmaker[Session]:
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
    return sessionmaker(bind=engine, expire_on_commit=False)


def _build_test_client(
    *,
    verifier: CallbackSignatureVerifier | None = None,
    audit: InMemoryAudit | None = None,
    receiver: _MockPaymentResultPort | None = None,
) -> tuple[TestClient, _MockPaymentResultPort, InMemoryCallbackDeduplicator, InMemoryAudit]:
    adapter = TopUpNetAdapter(
        base_url="http://topupnet.test",
        signature_verifier=verifier or _TestDoubleSignatureVerifier(),
    )
    dedup = InMemoryCallbackDeduplicator()
    port = receiver or _MockPaymentResultPort()
    audit_sink = audit or InMemoryAudit()
    assert isinstance(port, PaymentResultPort)

    app = FastAPI()
    app.include_router(callbacks_router)
    app.dependency_overrides[get_topupnet_adapter] = lambda: adapter
    app.dependency_overrides[get_callback_deduplicator] = lambda: dedup
    app.dependency_overrides[get_payment_result_port] = lambda: port
    app.dependency_overrides[get_callback_audit_port] = lambda: audit_sink
    return TestClient(app), port, dedup, audit_sink


def test_callback_valid_and_duplicate_events_hand_off_once_and_audit(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    client, receiver, _, audit = _build_test_client()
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

    # Duplicate delivery must return 200 OK with duplicate=True, audit, and not re-invoke P2
    second = client.post(
        "/api/v1/callbacks/topupnet",
        content=payload,
        headers={"x-test-callback-signature": "valid-test-sig"},
    )
    assert second.status_code == 200
    assert second.json()["duplicate"] is True
    assert len(receiver.received) == 1

    records = audit.list_by_entity("biller_callback", "TOPUPNET:evt-1001")
    assert [r.action for r in records] == [
        "CALLBACK_PROCESSED",
        "CALLBACK_DUPLICATE_IGNORED",
    ]
    assert "valid-test-sig" not in caplog.text


def test_callback_rejects_invalid_missing_signature_malformed_and_bad_types() -> None:
    client, receiver, _, _ = _build_test_client()

    valid_body = json.dumps(
        {
            "event_id": "evt-bad-sig",
            "payment_reference": "PAY-1",
            "status": "failed",
            "reason": "Subscriber barred",
        }
    ).encode("utf-8")

    # Missing signature -> 401
    missing_sig = client.post("/api/v1/callbacks/topupnet", content=valid_body)
    assert missing_sig.status_code == 401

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

    # Non-string event_id -> 400 (must not coerce int/bool to string)
    non_str_event = client.post(
        "/api/v1/callbacks/topupnet",
        content=json.dumps(
            {"event_id": 12345, "payment_reference": "PAY-1", "status": "success"}
        ).encode("utf-8"),
        headers={"x-test-callback-signature": "valid-test-sig"},
    )
    assert non_str_event.status_code == 400

    assert len(receiver.received) == 0


def test_callback_fails_closed_when_signature_spec_unconfigured() -> None:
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

    # Default router adapter wiring also fails closed (401) pending signature spec
    raw_app = FastAPI()
    raw_app.include_router(callbacks_router)
    raw_app.dependency_overrides[get_callback_deduplicator] = lambda: dedup
    raw_app.dependency_overrides[get_payment_result_port] = lambda: receiver
    assert (
        TestClient(raw_app).post("/api/v1/callbacks/topupnet", content=b"{}").status_code
        == 401
    )


def test_sqlalchemy_callback_deduplicator_persists_and_enforces_uniqueness() -> None:
    session_factory = _create_sqlite_session_factory()

    async def _run() -> None:
        adapter = TopUpNetAdapter(
            base_url="http://topupnet.test",
            signature_verifier=_TestDoubleSignatureVerifier(),
        )
        receiver = _MockPaymentResultPort()
        audit = InMemoryAudit()
        payload = json.dumps(
            {
                "event_id": "evt-db-1",
                "payment_reference": "PAY-DB-1",
                "provider_reference": "TUN-DB-1",
                "status": "success",
                "amount": "75.00",
            }
        ).encode("utf-8")

        class _FakeRequest:
            def __init__(self, body: bytes) -> None:
                self._body = body
                self.headers = {"x-test-callback-signature": "valid-test-sig"}

            async def body(self) -> bytes:
                return self._body

        # Request 1 in session 1
        with session_factory() as s1:
            dedup1 = SqlAlchemyCallbackDeduplicator(_AsyncSqliteSessionAdapter(s1))  # type: ignore[arg-type]
            ack1 = await receive_topupnet_callback(
                _FakeRequest(payload),  # type: ignore[arg-type]
                adapter=adapter,
                deduplicator=dedup1,
                payment_result_port=receiver,
                audit_port=audit,
            )
            assert ack1.duplicate is False
            assert ack1.payment_state == "Completed"

        # Request 2 in brand-new session 2 -> persisted row prevents reprocessing!
        with session_factory() as s2:
            dedup2 = SqlAlchemyCallbackDeduplicator(_AsyncSqliteSessionAdapter(s2))  # type: ignore[arg-type]
            ack2 = await receive_topupnet_callback(
                _FakeRequest(payload),  # type: ignore[arg-type]
                adapter=adapter,
                deduplicator=dedup2,
                payment_result_port=receiver,
                audit_port=audit,
            )
            assert ack2.duplicate is True
            assert ack2.payment_state == "Completed"

            row = s2.execute(
                select(CallbackEventModel).where(
                    CallbackEventModel.biller_code == "TOPUPNET",
                    CallbackEventModel.event_id == "evt-db-1",
                )
            ).scalar_one()
            assert row.processing_status == "PROCESSED"
            assert row.payment_reference == "PAY-DB-1"

            # Direct duplicate insert violates DB unique constraint
            s2.add(
                CallbackEventModel(
                    biller_code="TOPUPNET",
                    event_id="evt-db-1",
                    payment_reference="PAY-DB-1",
                    outcome="completed",
                )
            )
            with pytest.raises(IntegrityError):
                s2.flush()
            s2.rollback()

        assert len(receiver.received) == 1

    asyncio.run(_run())


def test_concurrent_duplicate_callbacks_process_exactly_once() -> None:
    adapter = TopUpNetAdapter(
        base_url="http://topupnet.test",
        signature_verifier=_TestDoubleSignatureVerifier(),
    )
    dedup = InMemoryCallbackDeduplicator()
    receiver = _MockPaymentResultPort(delay_seconds=0.02)
    audit = InMemoryAudit()
    payload = json.dumps(
        {
            "event_id": "evt-race-1",
            "payment_reference": "PAY-RACE-1",
            "status": "success",
            "amount": "50.00",
        }
    ).encode("utf-8")

    class _FakeRequest:
        def __init__(self, body: bytes) -> None:
            self._body = body
            self.headers = {"x-test-callback-signature": "valid-test-sig"}

        async def body(self) -> bytes:
            return self._body

    async def _run() -> None:
        acks = await asyncio.gather(
            *[
                receive_topupnet_callback(
                    _FakeRequest(payload),  # type: ignore[arg-type]
                    adapter=adapter,
                    deduplicator=dedup,
                    payment_result_port=receiver,
                    audit_port=audit,
                )
                for _ in range(5)
            ]
        )
        assert len(receiver.received) == 1
        assert sum(1 for ack in acks if not ack.duplicate) == 1
        assert sum(1 for ack in acks if ack.duplicate) == 4

    asyncio.run(_run())


def test_p3_modules_have_no_dependency_on_payment_service_internals() -> None:
    """The P3 callback boundary depends on P2 contracts, not PaymentService internals.

    This is a static source check so the result does not depend on which other
    test modules happened to import ``app.modules.payments.service`` first.
    """
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    forbidden = (
        "from app.modules.payments.service import",
        "import app.modules.payments.service",
    )
    for name in (
        "callbacks_router.py",
        "callback_deduplication.py",
        "port.py",
        "factory.py",
    ):
        source = (root / name).read_text(encoding="utf-8")
        for marker in forbidden:
            assert marker not in source, f"{name} must not import PaymentService internals"
