# Owner: P3 | hard-case test 8
"""HC-8: a new biller needs only the integration package + configuration.

The test adds ``TestBillerAdapter`` - a brand new ``BillerPort`` implementation
that no core module knows about - then proves:

* it can be registered on the existing ``BillerAdapterFactory`` and completes a
  real ``PaymentService`` payment end to end (hold -> settle);
* ``build_biller_adapter_factory`` (the integration-side configuration seam)
  discovers it from settings / injected extras without touching payment code;
* the payment, wallet and fee service sources contain no provider branch for the
  new biller, which is the executable form of the NFR-4 diff requirement.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from app.core.config import Settings
from app.core.money import Money
from app.modules.biller_integration.adapters.testbiller import TestBillerAdapter
from app.modules.biller_integration.registry import (
    BUILTIN_ADAPTER_SPECS,
    build_biller_adapter_factory,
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

_TESTBILLER_SERVICE = "FIBER_BILL"
_TESTBILLER_ACCOUNT = "TB-42-0001"
_TESTBILLER_BILL = Decimal("100.00")

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _register_testbiller(catalog) -> None:
    catalog.billers["TESTBILLER"] = BillerResponse(
        biller_code="TESTBILLER",
        name="TestBiller",
        category="INTERNET",
        protocol=BillerProtocol.REST_JSON,
        status=BillerStatus.ACTIVE,
    )
    catalog.services[("TESTBILLER", _TESTBILLER_SERVICE)] = BillerServiceResponse(
        biller_code="TESTBILLER",
        service_code=_TESTBILLER_SERVICE,
        service_name="Fiber Bill",
        min_amount=Decimal("5.00"),
        max_amount=Decimal("10000.00"),
        required_fields_spec=[
            RequiredFieldSpec(
                field_key="fiber_account",
                label="Fiber Account",
                input_type="TEXT",
                regex_pattern=r"^[A-Z0-9\-]{4,32}$",
            )
        ],
        status=ServiceStatus.ACTIVE,
    )


def _testbiller_transport(seen_paths: list[str]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if request.url.path.endswith("/pay"):
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "provider_reference": "TB-PROV-0001",
                    "amount": f"{_TESTBILLER_BILL:.2f}",
                },
            )
        if request.url.path.endswith("/inquire"):
            return httpx.Response(
                200,
                json={
                    "bill_amount": f"{_TESTBILLER_BILL:.2f}",
                    "customer_name": "TestBiller Customer",
                    "biller_reference": "TB-INQ-0001",
                    "is_payable": True,
                },
            )
        return httpx.Response(404, json={"reason": "Unknown path"})

    return httpx.MockTransport(handler)


def test_hc8_new_testbiller_completes_payment_through_existing_factory() -> None:
    from app.modules.payments.tests.test_payment_service_and_retry import (
        _make_harness,
    )

    h = _make_harness(initial_balance=Decimal("500.00"))
    _register_testbiller(h["catalog"])

    seen_paths: list[str] = []
    adapter = TestBillerAdapter(
        base_url="http://testbiller.local",
        transport=_testbiller_transport(seen_paths),
    )

    async def _run() -> None:
        # The only registration step: the pre-existing integration factory.
        h["factory"].register(adapter)
        try:
            detail = await h["svc"].pay_bill(
                CreatePaymentCommand(
                    actor_user_id=1,
                    actor_role="CUSTOMER",
                    customer_user_id=1,
                    idempotency_key="idem-hc8-testbiller",
                    biller_code="TESTBILLER",
                    service_code=_TESTBILLER_SERVICE,
                    customer_account_number=_TESTBILLER_ACCOUNT,
                    bill_amount=Money(_TESTBILLER_BILL),
                )
            )
        finally:
            await adapter.aclose()

        assert detail.current_state is PaymentStatus.COMPLETED
        assert [transition.to_state for transition in detail.state_history] == [
            "Initiated",
            "FundsHeld",
            "SentToBiller",
            "Completed",
        ]
        assert detail.biller_reference == "TB-PROV-0001"

        wallet = h["wallet"]
        assert wallet.held[h["cust_wid"]] == Decimal("0.00")
        assert wallet.available[h["cust_wid"]] == Decimal("398.50")
        assert detail.payment_reference in wallet.settled_refs
        assert seen_paths == ["/pay"]

        assert len(h["completed_events"]) == 1

    asyncio.run(_run())


def test_hc8_registry_discovers_new_biller_from_configuration_only() -> None:
    # Defaults: the three mandatory billers; the reference adapter is opt-in.
    default_factory = build_biller_adapter_factory(Settings(_env_file=None))
    assert default_factory.list_billers() == ("AQUACO", "ELECTROCO", "TOPUPNET")

    # Configuration flag turns the new biller on with no code change elsewhere.
    configured = Settings(
        _env_file=None,
        TESTBILLER_BASE_URL="http://testbiller.local",
    )
    configured_factory = build_biller_adapter_factory(configured)
    assert "TESTBILLER" in configured_factory.list_billers()
    assert configured_factory.get_adapter("testbiller").biller_code == "TESTBILLER"

    # Plugin seam: a just-written adapter can be injected without editing specs.
    injected = TestBillerAdapter(base_url="http://testbiller.local")
    injected_factory = build_biller_adapter_factory(
        Settings(_env_file=None), extra_adapters=[injected]
    )
    assert "TESTBILLER" in injected_factory.list_billers()

    # The extension table itself is data; no if/elif provider branches exist.
    assert {spec.biller_code for spec in BUILTIN_ADAPTER_SPECS} == {
        "ELECTROCO",
        "AQUACO",
        "TOPUPNET",
        "TESTBILLER",
    }

    # NFR-4 executable evidence: core modules never reference the new biller.
    for relative in (
        "app/modules/payments/service.py",
        "app/modules/wallet/service.py",
        "app/modules/fees/service.py",
    ):
        source = (_REPO_ROOT / relative).read_text(encoding="utf-8")
        assert "TESTBILLER" not in source.upper(), relative

    asyncio.run(injected.aclose())


@pytest.mark.parametrize("biller_code", ["TESTBILLER", "testbiller", " TestBiller "])
def test_hc8_factory_normalizes_new_biller_code(biller_code: str) -> None:
    adapter = TestBillerAdapter(base_url="http://testbiller.local")
    factory = build_biller_adapter_factory(
        Settings(_env_file=None), extra_adapters=[adapter]
    )
    assert factory.get_adapter(biller_code) is adapter
    asyncio.run(adapter.aclose())
