# Owner: P3 | hard-case test 6
"""HC-6: duplicate TopUpNet success callbacks must complete and settle once."""

from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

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
from app.modules.biller_integration.port import BillerOutcome
from app.modules.payments.contracts import CreatePaymentCommand
from app.modules.payments.states import PaymentStatus
from tests.api.test_topupnet_callback_e2e import (
    _AsyncSqliteSessionAdapter,
    _sqlite_session_factory,
    _StubCallbackVerifier,
)


def test_hc6_duplicate_topupnet_success_callback_completes_and_settles_once(
    tmp_path: Path,
) -> None:
    from app.modules.payments.tests.test_payment_service_and_retry import _make_harness

    harness = _make_harness(initial_balance=Decimal("500.00"))
    harness["topup"].next_outcome = BillerOutcome.ACCEPTED
    svc = harness["svc"]
    wallet = harness["wallet"]
    customer_wallet_id = harness["cust_wid"]

    payment = asyncio.run(
        svc.pay_bill(
            CreatePaymentCommand(
                actor_user_id=1,
                actor_role="CUSTOMER",
                customer_user_id=1,
                idempotency_key="idem-hc6-1",
                biller_code="TOPUPNET",
                service_code="PREPAID_TOPUP",
                customer_account_number="01012345678",
                bill_amount=Money(Decimal("100.00")),
            )
        )
    )
    assert payment.current_state is PaymentStatus.SENT_TO_BILLER
    assert wallet.held[customer_wallet_id] == Decimal("101.50")
    available_after_hold = wallet.available[customer_wallet_id]

    session_factory = _sqlite_session_factory(tmp_path / "hc6_callbacks.db")
    callback_audit = InMemoryAudit()
    adapter = TopUpNetAdapter(
        base_url="http://topupnet.test",
        signature_verifier=_StubCallbackVerifier(),
    )

    def _dedup_override():
        with session_factory() as session:
            yield SqlAlchemyCallbackDeduplicator(_AsyncSqliteSessionAdapter(session))

    app.dependency_overrides[get_topupnet_adapter] = lambda: adapter
    app.dependency_overrides[get_callback_deduplicator] = _dedup_override
    app.dependency_overrides[get_payment_result_port] = lambda: svc
    app.dependency_overrides[get_callback_audit_port] = lambda: callback_audit

    event_id = "evt-hc6-duplicate-1"
    payload = json.dumps(
        {
            "event_id": event_id,
            "payment_reference": payment.payment_reference,
            "provider_reference": "TUN-HC6-1",
            "status": "success",
            "amount": "100.00",
        }
    ).encode("utf-8")
    headers = {"x-test-callback-signature": "valid-e2e-sig"}

    try:
        client = TestClient(app)

        first = client.post(
            "/api/v1/callbacks/topupnet",
            content=payload,
            headers=headers,
        )
        assert first.status_code == 200
        assert first.json() == {
            "payment_reference": payment.payment_reference,
            "accepted": True,
            "duplicate": False,
            "payment_state": "Completed",
        }
        completion_audit_after_first = harness["audit"].list_by_entity(
            "payment", payment.payment_reference
        )
        assert len(harness["completed_events"]) == 1
        assert wallet.settled_refs == {payment.payment_reference}
        assert wallet.held[customer_wallet_id] == Decimal("0.00")
        assert wallet.available[customer_wallet_id] == available_after_hold

        duplicate = client.post(
            "/api/v1/callbacks/topupnet",
            content=payload,
            headers=headers,
        )
        assert duplicate.status_code == 200
        assert duplicate.json()["duplicate"] is True
        assert duplicate.json()["payment_state"] == "Completed"

        # A duplicate callback must not settle, move money, emit completion,
        # or append another payment audit row.
        assert wallet.settled_refs == {payment.payment_reference}
        assert wallet.held[customer_wallet_id] == Decimal("0.00")
        assert wallet.available[customer_wallet_id] == available_after_hold
        assert len(harness["completed_events"]) == 1
        assert (
            harness["audit"].list_by_entity("payment", payment.payment_reference)
            == completion_audit_after_first
        )

        callback_actions = [
            record.action
            for record in callback_audit.list_by_entity(
                "biller_callback", f"TOPUPNET:{event_id}"
            )
        ]
        assert callback_actions == [
            "CALLBACK_PROCESSED",
            "CALLBACK_DUPLICATE_IGNORED",
        ]

        with session_factory() as check_session:
            events = check_session.execute(select(CallbackEventModel)).scalars().all()
            assert [event.event_id for event in events] == [event_id]
    finally:
        app.dependency_overrides.clear()
