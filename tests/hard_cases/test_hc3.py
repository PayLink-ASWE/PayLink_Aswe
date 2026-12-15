# Owner: P3 | hard-case test 3
"""HC-3: AquaCo error-code refusal must land in Failed -> Refunded with a clear SMS.

The scenario drives the *real* ``AquaCoAdapter`` (SOAP/XML mapping) over an
in-process ASGI transport against the AquaCo mock biller configured in
``refused`` mode. The adapter's normalized ``BillerOutcome.FAILED`` result is
then applied by the real ``PaymentService`` so the wallet hold, lifecycle
history, audit trail and SMS text are all exercised end to end.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal

import httpx

from app.core.money import Money
from app.modules.biller_integration.adapters.aquaco import AquaCoAdapter
from app.modules.biller_integration.mocks.aquaco.main import (
    app as aquaco_mock_app,
)
from app.modules.biller_integration.mocks.aquaco.main import (
    configure_mock,
    reset_mock,
)
from app.modules.catalog.schemas import (
    BillerProtocol,
    BillerResponse,
    BillerServiceResponse,
    BillerStatus,
    RequiredFieldSpec,
    ServiceStatus,
)
from app.modules.notifications.consumer import NotificationConsumer
from app.modules.notifications.providers.push import FakePushProvider
from app.modules.notifications.providers.sms import FakeSmsProvider
from app.modules.notifications.worker import NotificationWorker
from app.modules.payments.contracts import CreatePaymentCommand
from app.modules.payments.states import PaymentStatus

_AQUACO_SERVICE_CODE = "WATER_BILL"
_AQUACO_ACCOUNT = "AQUA-10001"
_AQUACO_BILL_AMOUNT = Decimal("120.00")
_AQUACO_REFUSAL_REASON = "Amount exceeds remaining bill balance"
_AQUACO_REFUSAL_CODE = "EXCEEDS_BILL"


def _register_aquaco_in_catalog(catalog) -> None:
    """Add an active AquaCo biller+service to the shared fake catalog."""
    catalog.billers["AQUACO"] = BillerResponse(
        biller_code="AQUACO",
        name="AquaCo",
        category="WATER",
        protocol=BillerProtocol.SOAP_XML,
        status=BillerStatus.ACTIVE,
    )
    catalog.services[("AQUACO", _AQUACO_SERVICE_CODE)] = BillerServiceResponse(
        biller_code="AQUACO",
        service_code=_AQUACO_SERVICE_CODE,
        service_name="Water Bill",
        min_amount=Decimal("5.00"),
        max_amount=Decimal("10000.00"),
        required_fields_spec=[
            RequiredFieldSpec(
                field_key="water_account",
                label="Water Account Number",
                input_type="TEXT",
                regex_pattern=r"^[A-Z0-9\-]{4,32}$",
            )
        ],
        status=ServiceStatus.ACTIVE,
    )


def test_hc3_aquaco_error_code_refusal_fails_refunds_and_sends_clear_sms() -> None:
    from app.modules.payments.tests.test_payment_service_and_retry import (
        _make_harness,
    )

    h = _make_harness(initial_balance=Decimal("500.00"))
    _register_aquaco_in_catalog(h["catalog"])

    sms = FakeSmsProvider()
    push = FakePushProvider()
    consumer = NotificationConsumer(
        NotificationWorker(
            sms_provider=sms,
            push_provider=push,
            sleep=lambda _attempt: None,
        )
    )
    # The harness keeps its bus private; reuse it so notifications observe the
    # real PaymentFailed event published by PaymentService.
    consumer.register(h["svc"]._event_bus)

    configure_mock(
        mode="refused",
        error_code=_AQUACO_REFUSAL_CODE,
        reason=_AQUACO_REFUSAL_REASON,
    )

    async def _run() -> None:
        transport = httpx.ASGITransport(app=aquaco_mock_app)
        adapter = AquaCoAdapter(base_url="http://aquaco.test", transport=transport)
        h["factory"].register(adapter)
        try:
            detail = await h["svc"].pay_bill(
                CreatePaymentCommand(
                    actor_user_id=1,
                    actor_role="CUSTOMER",
                    customer_user_id=1,
                    idempotency_key="idem-hc3-aquaco-refusal",
                    biller_code="AQUACO",
                    service_code=_AQUACO_SERVICE_CODE,
                    customer_account_number=_AQUACO_ACCOUNT,
                    bill_amount=Money(_AQUACO_BILL_AMOUNT),
                )
            )
        finally:
            await adapter.aclose()

        # Biller refusal maps to Failed then Refunded (hold released once).
        assert detail.current_state is PaymentStatus.REFUNDED
        assert [transition.to_state for transition in detail.state_history] == [
            "Initiated",
            "FundsHeld",
            "SentToBiller",
            "Failed",
            "Refunded",
        ]

        # Funds are fully restored: nothing left held, wallet back to start.
        wallet = h["wallet"]
        assert wallet.held[h["cust_wid"]] == Decimal("0.00")
        assert wallet.available[h["cust_wid"]] == Decimal("500.00")
        assert len(wallet.released_refs) == 1
        assert wallet.settled_refs == set()

        # The mapped refusal reason is carried on the domain failure event.
        assert len(h["failed_events"]) == 1
        failed_reason = h["failed_events"][0].failure_reason or ""
        assert _AQUACO_REFUSAL_REASON in failed_reason
        assert _AQUACO_REFUSAL_CODE not in failed_reason

        # SMS carries a clear, human-readable reason (no raw SOAP/HTTP noise).
        assert len(sms.calls) == 1
        message = sms.calls[0].message
        assert "failed:" in message
        assert _AQUACO_REFUSAL_REASON in message
        assert _AQUACO_REFUSAL_CODE not in message
        assert "SOAP" not in message

        # Audit trail records the refund with the mapped reason.
        audit_entries = h["audit"].list_by_entity(
            "payment", detail.payment_reference
        )
        actions = [entry.action for entry in audit_entries]
        assert "PAYMENT_FUNDS_HELD" in actions
        assert "PAYMENT_REFUNDED" in actions
        refund_entry = next(
            entry for entry in audit_entries if entry.action == "PAYMENT_REFUNDED"
        )
        assert _AQUACO_REFUSAL_REASON in refund_entry.change_details

        assert consumer.failures == []
        assert h["svc"]._event_bus.dead_letters == []

    try:
        asyncio.run(_run())
    finally:
        reset_mock()
