# Owner: P3 | NFR-3 biller fault isolation & resilience test
"""NFR-3: An outage or timeout in one biller must not impair healthy billers."""

from __future__ import annotations

import asyncio
from decimal import Decimal

import httpx

from app.core.money import Money
from app.modules.accounts.contracts import VerificationLevel
from app.modules.biller_integration.adapters.aquaco import AquaCoAdapter
from app.modules.biller_integration.adapters.electroco import ElectroCoAdapter
from app.modules.biller_integration.mocks.aquaco.main import (
    app as aquaco_mock_app,
)
from app.modules.biller_integration.mocks.aquaco.main import (
    configure_mock as configure_aquaco,
)
from app.modules.biller_integration.mocks.aquaco.main import (
    reset_mock as reset_aquaco,
)
from app.modules.biller_integration.mocks.electroco.main import (
    app as electroco_mock_app,
)
from app.modules.catalog.schemas import (
    BillerProtocol,
    BillerResponse,
    BillerServiceResponse,
    BillerStatus,
    RequiredFieldSpec,
    ServiceStatus,
)
from app.modules.payments.contracts import CreatePaymentCommand
from app.modules.payments.states import PaymentStatus


def test_nfr3_aquaco_outage_and_timeout_do_not_impair_electroco_payments() -> None:
    from app.modules.payments.tests.test_payment_service_and_retry import (
        _make_harness,
    )

    h = _make_harness(initial_balance=Decimal("20000.00"))
    h["catalog"].billers["AQUACO"] = BillerResponse(
        biller_code="AQUACO",
        name="AquaCo",
        category="WATER",
        protocol=BillerProtocol.SOAP_XML,
        status=BillerStatus.ACTIVE,
    )
    h["catalog"].services[("AQUACO", "WATER_BILL")] = BillerServiceResponse(
        biller_code="AQUACO",
        service_code="WATER_BILL",
        service_name="Water Bill",
        min_amount=Decimal("5.00"),
        max_amount=Decimal("10000.00"),
        required_fields_spec=[
            RequiredFieldSpec(
                field_key="water_account",
                label="Water Account",
                input_type="NUMERIC",
            )
        ],
        status=ServiceStatus.ACTIVE,
    )
    h["accounts"].add_customer(
        101, level=VerificationLevel.VERIFIED, limit=Decimal("10000.00")
    )
    w1 = h["wallet"].provision(101, Decimal("5000.00"))
    h["repo"].register_wallet_user(w1, 101)

    h["accounts"].add_customer(
        102, level=VerificationLevel.VERIFIED, limit=Decimal("10000.00")
    )
    w2 = h["wallet"].provision(102, Decimal("5000.00"))
    h["repo"].register_wallet_user(w2, 102)

    configure_aquaco(mode="error", error_status_code=500, delay_seconds=0.20)

    async def _run() -> None:
        elec_adapter = ElectroCoAdapter(
            base_url="http://electroco.mock",
            transport=httpx.ASGITransport(app=electroco_mock_app),
            timeout_seconds=1.0,
        )
        aqua_adapter = AquaCoAdapter(
            base_url="http://aquaco.mock",
            transport=httpx.ASGITransport(app=aquaco_mock_app),
            timeout_seconds=0.05,
        )
        h["factory"].register(elec_adapter)
        h["factory"].register(aqua_adapter)
        try:
            elec_tasks = [
                h["svc"].pay_bill(
                    CreatePaymentCommand(
                        actor_user_id=101,
                        actor_role="CUSTOMER",
                        customer_user_id=101,
                        idempotency_key=f"idem-res-elc-{i}",
                        biller_code="ELECTROCO",
                        service_code="POSTPAID_ELECTRICITY",
                        customer_account_number="12345678",
                        bill_amount=Money(Decimal("100.00")),
                    )
                )
                for i in range(3)
            ]
            aqua_tasks = [
                h["svc"].pay_bill(
                    CreatePaymentCommand(
                        actor_user_id=102,
                        actor_role="CUSTOMER",
                        customer_user_id=102,
                        idempotency_key=f"idem-res-aqua-{i}",
                        biller_code="AQUACO",
                        service_code="WATER_BILL",
                        customer_account_number="87654321",
                        bill_amount=Money(Decimal("100.00")),
                    )
                )
                for i in range(3)
            ]
            results = await asyncio.gather(*elec_tasks, *aqua_tasks)
        finally:
            await elec_adapter.aclose()
            await aqua_adapter.aclose()

        elec_results = results[:3]
        aqua_results = results[3:]
        assert all(r.current_state is PaymentStatus.COMPLETED for r in elec_results)
        assert all(r.current_state is PaymentStatus.UNKNOWN for r in aqua_results)

    try:
        asyncio.run(_run())
    finally:
        reset_aquaco()
