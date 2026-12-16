# Owner: P3 | real PostgreSQL end-to-end integration tests
"""Real PostgreSQL E2E tests covering Catalog, Fees, Adapters, Callbacks, and Support.

Skipped automatically when POSTGRES_* / DATABASE_URL is not configured.
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import ClassVar

import httpx
import pytest
from sqlalchemy import delete, select

from app.core.config import get_settings
from app.core.database import create_engine_from_settings, create_session_factory
from app.core.event_bus import InProcessEventBus
from app.core.money import Money
from app.modules.accounts.contracts import RegisterCustomerInput, UserStatus
from app.modules.accounts.models import CustomerModel, UserModel
from app.modules.accounts.repository import SqlAlchemyAccountsRepository
from app.modules.accounts.service import AccountsService
from app.modules.audit.models import AuditLogModel
from app.modules.audit.repository import AuditRepository
from app.modules.audit.service import AuditService
from app.modules.biller_integration.adapters.aquaco import AquaCoAdapter
from app.modules.biller_integration.adapters.electroco import ElectroCoAdapter
from app.modules.biller_integration.adapters.topupnet import TopUpNetAdapter
from app.modules.biller_integration.callback_deduplication import (
    SqlAlchemyCallbackDeduplicator,
)
from app.modules.biller_integration.callbacks_router import receive_topupnet_callback
from app.modules.biller_integration.factory import BillerAdapterFactory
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
from app.modules.biller_integration.mocks.topupnet.main import (
    app as topupnet_mock_app,
)
from app.modules.biller_integration.models import CallbackEventModel
from app.modules.biller_integration.port import CallbackVerificationError
from app.modules.catalog.contracts import DuplicateBillerError
from app.modules.catalog.models import BillerModel, BillerServiceModel
from app.modules.catalog.repository import SqlAlchemyCatalogRepository
from app.modules.catalog.schemas import (
    BillerCreateRequest,
    BillerProtocol,
    BillerServiceCreateRequest,
    RequiredFieldSpec,
)
from app.modules.catalog.seed import SqlAlchemyCatalogSeedStore, seed_default_catalog
from app.modules.catalog.service import CatalogActor, CatalogService
from app.modules.fees.contracts import FeeQuoteRequest, FeeStrategyType
from app.modules.fees.models import FeeRuleModel
from app.modules.fees.repository import SqlAlchemyFeeRepository
from app.modules.fees.schemas import FeeRuleCreateRequest, FeeRuleUpdateRequest
from app.modules.fees.service import FeeAdminActor, FeeAdminService, FeeService
from app.modules.fraud.service import FraudService
from app.modules.payments.contracts import (
    BillInquiryCommand,
    CreatePaymentCommand,
    PaymentRejectedError,
)
from app.modules.payments.models import PaymentModel, PaymentStateHistoryModel
from app.modules.payments.repository import (
    SqlAlchemyPaymentRepository,
    SqlAlchemyTransactionManager,
)
from app.modules.payments.service import PaymentService
from app.modules.payments.states import PaymentStatus
from app.modules.support.service import SupportService
from app.modules.wallet.contracts import TopUpSource
from app.modules.wallet.models import LedgerEntryModel, WalletModel
from app.modules.wallet.repository import SqlAlchemyWalletRepository
from app.modules.wallet.service import WalletService

_PG_ENV_NAMES = (
    "POSTGRES_HOST",
    "POSTGRES_DB",
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
)
_PG_CONFIGURED = bool(os.environ.get("DATABASE_URL")) or all(
    os.environ.get(name) for name in _PG_ENV_NAMES
)

pytestmark = pytest.mark.skipif(
    not _PG_CONFIGURED,
    reason="PostgreSQL environment (POSTGRES_* or DATABASE_URL) is not configured",
)


class _TestSigVerifier:
    def verify(self, raw_body: bytes, headers: Mapping[str, str]) -> None:
        _ = raw_body
        if headers.get("x-test-callback-signature") != "pg-e2e-sig":
            raise CallbackVerificationError("Invalid signature")


def test_p3_end_to_end_lifecycle_on_postgresql() -> None:
    suffix = uuid.uuid4().hex[:8].upper()

    async def _run() -> None:
        engine = create_engine_from_settings(get_settings())
        session_factory = create_session_factory(engine)
        created_user_ids: list[int] = []
        created_event_ids: list[str] = []
        created_biller_code = f"PGCO_{suffix}"
        created_fee_rule_id: int | None = None
        support_user_id: int | None = None
        tun_pay_ref: str | None = None

        try:
            # 0. Create dedicated ADMIN & SUPPORT users so audit_log FK succeeds cleanly
            async with session_factory() as session, session.begin():
                admin_user = UserModel(
                    phone_number=f"019{str(uuid.uuid4().int)[:8]}",
                    email=f"pg_admin_{suffix.lower()}@example.com",
                    password_hash="not-used-hash",
                    full_name="PG E2E Admin",
                    role="ADMIN",
                    status="ACTIVE",
                )
                support_user = UserModel(
                    phone_number=f"018{str(uuid.uuid4().int)[:8]}",
                    email=f"pg_support_{suffix.lower()}@example.com",
                    password_hash="not-used-hash",
                    full_name="PG E2E Support",
                    role="SUPPORT",
                    status="ACTIVE",
                )
                session.add(admin_user)
                session.add(support_user)
                await session.flush()
                created_user_ids.extend([admin_user.id, support_user.id])
                admin_actor = CatalogActor(
                    user_id=admin_user.id, role="ADMIN", ip_address="127.0.0.1"
                )
                fee_admin_actor = FeeAdminActor(
                    user_id=admin_user.id, role="ADMIN", ip_address="127.0.0.1"
                )
                support_user_id = support_user.id

            # 1. Seed default billers/services/fee rules persistently (idempotent)
            async with session_factory() as session, session.begin():
                await seed_default_catalog(SqlAlchemyCatalogSeedStore(session))

            # 2. Catalog Admin CRUD + savepoint duplicate protection inside session.begin()
            async with session_factory() as session, session.begin():
                catalog_svc = CatalogService(
                    SqlAlchemyCatalogRepository(session),
                    audit_port=AuditService(AuditRepository(session)),
                )
                await catalog_svc.create_biller(
                    BillerCreateRequest(
                        biller_code=created_biller_code,
                        name="PG Test Biller",
                        category="INTERNET",
                        protocol=BillerProtocol.REST_JSON,
                        reason="PG E2E test biller",
                    ),
                    actor=admin_actor,
                )
                await catalog_svc.create_service(
                    created_biller_code,
                    BillerServiceCreateRequest(
                        service_code="FIBER_100",
                        service_name="Fiber 100",
                        min_amount=Decimal("5.00"),
                        max_amount=Decimal("5000.00"),
                        required_fields_spec=[
                            RequiredFieldSpec(
                                field_key="fiber_id",
                                label="Fiber ID",
                                input_type="TEXT",
                                regex_pattern=r"^[A-Z0-9]{4,16}$",
                            )
                        ],
                        reason="PG E2E service",
                    ),
                    actor=admin_actor,
                )
                # Duplicate biller raises DuplicateBillerError without aborting outer tx
                with pytest.raises(DuplicateBillerError):
                    await catalog_svc.create_biller(
                        BillerCreateRequest(
                            biller_code=created_biller_code,
                            name="Duplicate",
                            category="INTERNET",
                            protocol=BillerProtocol.REST_JSON,
                            reason="Should fail",
                        ),
                        actor=admin_actor,
                    )

            # 3. Runtime FeeAdminService creates + updates a rule on PostgreSQL
            async with session_factory() as session, session.begin():
                fee_admin = FeeAdminService(
                    SqlAlchemyFeeRepository(session),
                    audit_port=AuditService(AuditRepository(session)),
                )
                rule = await fee_admin.create_fee_rule(
                    FeeRuleCreateRequest(
                        biller_code=created_biller_code,
                        fee_type="TIERED",
                        tier_threshold=Decimal("200.00"),
                        tier_below_fee=Decimal("2.00"),
                        tier_above_fee=Decimal("4.00"),
                        reason="PG tiered rule",
                    ),
                    actor=fee_admin_actor,
                )
                created_fee_rule_id = rule.id
                await fee_admin.update_fee_rule(
                    rule.id,
                    FeeRuleUpdateRequest(
                        tier_above_fee=Decimal("5.00"),
                        reason="PG tiered update",
                    ),
                    actor=fee_admin_actor,
                )

            async with session_factory() as session:
                fee_svc = FeeService(SqlAlchemyFeeRepository(session))
                q_above = await fee_svc.quote(
                    FeeQuoteRequest(
                        biller_code=created_biller_code,
                        category="INTERNET",
                        bill_amount=Decimal("250.00"),
                    )
                )
                assert q_above.fee_amount == Decimal("5.00")
                assert q_above.applied_strategy is FeeStrategyType.TIERED

            # 4. Register & fund a real customer on PostgreSQL
            async with session_factory() as session, session.begin():
                audit = AuditService(AuditRepository(session))
                wallet_svc = WalletService(
                    SqlAlchemyWalletRepository(session),
                    audit_recorder=audit.record,
                )
                accounts_svc = AccountsService(
                    SqlAlchemyAccountsRepository(session),
                    wallet_port=wallet_svc,
                    audit_recorder=audit.record,
                )
                phone = f"010{str(uuid.uuid4().int)[:8]}"
                cust = await accounts_svc.register_customer(
                    RegisterCustomerInput(
                        full_name="PG E2E Customer",
                        phone_number=phone,
                        email=f"pg_{suffix.lower()}@example.com",
                        password="Password123!",
                    )
                )
                created_user_ids.append(cust.user_id)
                wallet_summary = await wallet_svc.get_wallet_by_user_id(cust.user_id)
                await wallet_svc.top_up(
                    wallet_summary.wallet_id,
                    Money(Decimal("2000.00")),
                    f"TOP-{suffix}",
                    TopUpSource.SIMULATED_CARD,
                )

            # Helper to construct wired PaymentService on a given session
            def _wire_payment_service(
                session,
                *,
                electro_adapter: ElectroCoAdapter,
                aqua_adapter: AquaCoAdapter,
                topup_adapter: TopUpNetAdapter,
            ) -> tuple[PaymentService, AccountsService, AuditService]:
                settings = get_settings()
                audit = AuditService(AuditRepository(session))
                wallet = WalletService(
                    SqlAlchemyWalletRepository(session),
                    audit_recorder=audit.record,
                )
                accounts = AccountsService(
                    SqlAlchemyAccountsRepository(session),
                    wallet_port=wallet,
                    audit_recorder=audit.record,
                )
                catalog = CatalogService(
                    SqlAlchemyCatalogRepository(session),
                    audit_port=audit,
                )
                fees = FeeService(SqlAlchemyFeeRepository(session))
                pay_repo = SqlAlchemyPaymentRepository(session)
                fraud = FraudService(
                    accounts_port=accounts,
                    payment_activity_port=pay_repo,
                    settings=settings,
                )
                factory = BillerAdapterFactory(
                    [electro_adapter, aqua_adapter, topup_adapter]
                )
                svc = PaymentService(
                    repository=pay_repo,
                    tx_manager=SqlAlchemyTransactionManager(session),
                    catalog_port=catalog,
                    fee_port=fees,
                    biller_factory=factory,
                    accounts_port=accounts,
                    wallet_port=wallet,
                    fraud_port=fraud,
                    audit_port=audit,
                    event_bus=InProcessEventBus(),
                )
                return svc, accounts, audit

            electro_adapter = ElectroCoAdapter(
                base_url="http://electroco.mock",
                transport=httpx.ASGITransport(app=electroco_mock_app),
            )
            aqua_adapter = AquaCoAdapter(
                base_url="http://aquaco.mock",
                transport=httpx.ASGITransport(app=aquaco_mock_app),
            )
            topup_adapter = TopUpNetAdapter(
                base_url="http://topupnet.mock",
                signature_verifier=_TestSigVerifier(),
                transport=httpx.ASGITransport(app=topupnet_mock_app),
            )

            try:
                # 5. ElectroCo Inquiry + Completed Payment on PostgreSQL
                async with session_factory() as session, session.begin():
                    pay_svc, _, _ = _wire_payment_service(
                        session,
                        electro_adapter=electro_adapter,
                        aqua_adapter=aqua_adapter,
                        topup_adapter=topup_adapter,
                    )
                    inq = await pay_svc.inquire_bill(
                        BillInquiryCommand(
                            biller_code="ELECTROCO",
                            service_code="POSTPAID_ELECTRICITY",
                            customer_account_number="1234567890",
                        )
                    )
                    assert inq.total_amount == Money(Decimal("252.50"))

                    elc_pay = await pay_svc.pay_bill(
                        CreatePaymentCommand(
                            actor_user_id=cust.user_id,
                            actor_role="CUSTOMER",
                            customer_user_id=cust.user_id,
                            idempotency_key=f"idem-pg-elc-{suffix}",
                            biller_code="ELECTROCO",
                            service_code="POSTPAID_ELECTRICITY",
                            customer_account_number="1234567890",
                            bill_amount=Money(Decimal("250.00")),
                        )
                    )
                    assert elc_pay.current_state is PaymentStatus.COMPLETED
                    assert elc_pay.id is not None

                # 6. AquaCo Refusal -> Failed -> Refunded (HC-3) on PostgreSQL
                configure_aquaco(
                    mode="refused",
                    error_code="EXCEEDS_BILL",
                    reason="Amount exceeds bill",
                )
                try:
                    async with session_factory() as session, session.begin():
                        pay_svc, _, _ = _wire_payment_service(
                            session,
                            electro_adapter=electro_adapter,
                            aqua_adapter=aqua_adapter,
                            topup_adapter=topup_adapter,
                        )
                        aqua_pay = await pay_svc.pay_bill(
                            CreatePaymentCommand(
                                actor_user_id=cust.user_id,
                                actor_role="CUSTOMER",
                                customer_user_id=cust.user_id,
                                idempotency_key=f"idem-pg-aqua-{suffix}",
                                biller_code="AQUACO",
                                service_code="WATER_BILL",
                                customer_account_number="99887766",
                                bill_amount=Money(Decimal("120.00")),
                            )
                        )
                        assert aqua_pay.current_state is PaymentStatus.REFUNDED
                        assert aqua_pay.id is not None
                finally:
                    reset_aquaco()

                # 7. TopUpNet Async Payment -> Callback -> Duplicate Ignored (HC-6) on PostgreSQL
                async with session_factory() as session, session.begin():
                    pay_svc, _, _ = _wire_payment_service(
                        session,
                        electro_adapter=electro_adapter,
                        aqua_adapter=aqua_adapter,
                        topup_adapter=topup_adapter,
                    )
                    tun_pay = await pay_svc.pay_bill(
                        CreatePaymentCommand(
                            actor_user_id=cust.user_id,
                            actor_role="CUSTOMER",
                            customer_user_id=cust.user_id,
                            idempotency_key=f"idem-pg-tun-{suffix}",
                            biller_code="TOPUPNET",
                            service_code="PREPAID_TOPUP",
                            customer_account_number="01012345678",
                            bill_amount=Money(Decimal("50.00")),
                        )
                    )
                    assert tun_pay.current_state is PaymentStatus.SENT_TO_BILLER
                    assert tun_pay.id is not None

                event_id = f"evt-pg-tun-{suffix}"
                created_event_ids.append(event_id)
                cb_payload = json.dumps(
                    {
                        "event_id": event_id,
                        "payment_reference": tun_pay.payment_reference,
                        "provider_reference": f"TUN-PG-{suffix}",
                        "status": "success",
                        "amount": "50.00",
                    }
                ).encode("utf-8")

                class _FakeCbRequest:
                    headers: ClassVar[dict[str, str]] = {
                        "x-test-callback-signature": "pg-e2e-sig"
                    }

                    async def body(self) -> bytes:
                        return cb_payload

                async with session_factory() as session:
                    pay_svc, _, audit = _wire_payment_service(
                        session,
                        electro_adapter=electro_adapter,
                        aqua_adapter=aqua_adapter,
                        topup_adapter=topup_adapter,
                    )
                    dedup = SqlAlchemyCallbackDeduplicator(session)
                    ack1 = await receive_topupnet_callback(
                        _FakeCbRequest(),  # type: ignore[arg-type]
                        adapter=topup_adapter,
                        deduplicator=dedup,
                        payment_result_port=pay_svc,
                        audit_port=audit,
                    )
                    assert ack1.duplicate is False
                    assert ack1.payment_state == "Completed"

                async with session_factory() as session:
                    pay_svc, _, audit = _wire_payment_service(
                        session,
                        electro_adapter=electro_adapter,
                        aqua_adapter=aqua_adapter,
                        topup_adapter=topup_adapter,
                    )
                    dedup = SqlAlchemyCallbackDeduplicator(session)
                    ack2 = await receive_topupnet_callback(
                        _FakeCbRequest(),  # type: ignore[arg-type]
                        adapter=topup_adapter,
                        deduplicator=dedup,
                        payment_result_port=pay_svc,
                        audit_port=audit,
                    )
                    assert ack2.duplicate is True
                    assert ack2.payment_state == "Completed"

                # 8. Support payment search (FR-20) + block/unblock (FR-21) on PostgreSQL
                async with session_factory() as session, session.begin():
                    pay_svc, accounts_svc, audit = _wire_payment_service(
                        session,
                        electro_adapter=electro_adapter,
                        aqua_adapter=aqua_adapter,
                        topup_adapter=topup_adapter,
                    )
                    support_svc = SupportService(
                        pay_svc,
                        accounts_port=accounts_svc,
                        audit_port=audit,
                    )
                    assert support_user_id is not None
                    tun_pay_ref = tun_pay.payment_reference
                    looked_up = await support_svc.get_payment_by_reference(
                        tun_pay.payment_reference,
                        actor_id=support_user_id,
                        actor_role="SUPPORT",
                        ip_address="127.0.0.1",
                    )
                    assert looked_up.current_state is PaymentStatus.COMPLETED
                    assert len(looked_up.state_history) == 4

                    blocked_prof = await support_svc.block_account(
                        cust.user_id,
                        "PG E2E security block",
                        actor_id=support_user_id,
                        actor_role="SUPPORT",
                    )
                    assert blocked_prof.status == UserStatus.BLOCKED

                async with session_factory() as session:
                    pay_svc, _, _ = _wire_payment_service(
                        session,
                        electro_adapter=electro_adapter,
                        aqua_adapter=aqua_adapter,
                        topup_adapter=topup_adapter,
                    )
                    with pytest.raises(PaymentRejectedError, match="blocked"):
                        await pay_svc.pay_bill(
                            CreatePaymentCommand(
                                actor_user_id=cust.user_id,
                                actor_role="CUSTOMER",
                                customer_user_id=cust.user_id,
                                idempotency_key=f"idem-pg-blk-{suffix}",
                                biller_code="ELECTROCO",
                                service_code="POSTPAID_ELECTRICITY",
                                customer_account_number="1234567890",
                                bill_amount=Money(Decimal("50.00")),
                            )
                        )

                async with session_factory() as session, session.begin():
                    pay_svc, accounts_svc, audit = _wire_payment_service(
                        session,
                        electro_adapter=electro_adapter,
                        aqua_adapter=aqua_adapter,
                        topup_adapter=topup_adapter,
                    )
                    support_svc = SupportService(
                        pay_svc,
                        accounts_port=accounts_svc,
                        audit_port=audit,
                    )
                    unblocked = await support_svc.unblock_account(
                        cust.user_id,
                        "PG E2E verified clear",
                        actor_id=support_user_id,
                        actor_role="SUPPORT",
                    )
                    assert unblocked.status == UserStatus.ACTIVE

                # 9. Verify wallet balance: 2000 - 252.50 (ElectroCo) - 51.00 (TopUpNet) = 1696.50, held 0.00
                async with session_factory() as session:
                    wallet = WalletService(SqlAlchemyWalletRepository(session))
                    balances = await wallet.get_balances(wallet_summary.wallet_id)
                    assert balances.available.to_decimal() == Decimal("1696.50")
                    assert balances.held.to_decimal() == Decimal("0.00")

                    # Check audit rows exist for support view, block, unblock, callback
                    audit_rows = (
                        await session.execute(
                            select(AuditLogModel).where(
                                AuditLogModel.entity_id.in_(
                                    [
                                        tun_pay.payment_reference,
                                        str(cust.user_id),
                                        f"TOPUPNET:{event_id}",
                                    ]
                                )
                            )
                        )
                    ).scalars().all()
                    actions = {row.action for row in audit_rows}
                    assert "support.payment_viewed" in actions
                    assert "ACCOUNT_BLOCKED" in actions
                    assert "ACCOUNT_UNBLOCKED" in actions
                    assert "CALLBACK_PROCESSED" in actions
                    assert "CALLBACK_DUPLICATE_IGNORED" in actions
            finally:
                await electro_adapter.aclose()
                await aqua_adapter.aclose()
                await topup_adapter.aclose()
        finally:
            # Clean up all test rows created in committed PostgreSQL transactions
            async with session_factory() as cleanup, cleanup.begin():
                entity_ids_to_clean = [
                    created_biller_code,
                    f"{created_biller_code}:FIBER_100",
                    *(str(uid) for uid in created_user_ids),
                    *(f"TOPUPNET:{eid}" for eid in created_event_ids),
                ]
                if created_fee_rule_id is not None:
                    entity_ids_to_clean.append(str(created_fee_rule_id))
                if tun_pay_ref is not None:
                    entity_ids_to_clean.append(tun_pay_ref)

                await cleanup.execute(
                    delete(AuditLogModel).where(
                        (AuditLogModel.actor_id.in_(created_user_ids))
                        | (
                            AuditLogModel.entity_id.in_(entity_ids_to_clean)
                            & (
                                AuditLogModel.created_at
                                >= datetime.now(UTC) - timedelta(minutes=5)
                            )
                        )
                    )
                )
                if created_event_ids:
                    await cleanup.execute(
                        delete(CallbackEventModel).where(
                            CallbackEventModel.event_id.in_(created_event_ids)
                        )
                    )
                if created_user_ids:
                    wallet_ids_sub = select(WalletModel.id).where(
                        WalletModel.user_id.in_(created_user_ids)
                    )
                    pay_ids_sub = select(PaymentModel.id).where(
                        PaymentModel.wallet_id.in_(wallet_ids_sub)
                    )
                    await cleanup.execute(
                        delete(LedgerEntryModel).where(
                            LedgerEntryModel.wallet_id.in_(wallet_ids_sub)
                        )
                    )
                    await cleanup.execute(
                        delete(PaymentStateHistoryModel).where(
                            PaymentStateHistoryModel.payment_id.in_(pay_ids_sub)
                        )
                    )
                    await cleanup.execute(
                        delete(PaymentModel).where(
                            PaymentModel.wallet_id.in_(wallet_ids_sub)
                        )
                    )
                    await cleanup.execute(
                        delete(WalletModel).where(
                            WalletModel.user_id.in_(created_user_ids)
                        )
                    )
                    await cleanup.execute(
                        delete(CustomerModel).where(
                            CustomerModel.id.in_(created_user_ids)
                        )
                    )
                    await cleanup.execute(
                        delete(UserModel).where(UserModel.id.in_(created_user_ids))
                    )
                if created_fee_rule_id is not None:
                    await cleanup.execute(
                        delete(FeeRuleModel).where(FeeRuleModel.id == created_fee_rule_id)
                    )
                biller_ids_sub = select(BillerModel.id).where(
                    BillerModel.biller_code == created_biller_code
                )
                await cleanup.execute(
                    delete(BillerServiceModel).where(
                        BillerServiceModel.biller_id.in_(biller_ids_sub)
                    )
                )
                await cleanup.execute(
                    delete(BillerModel).where(
                        BillerModel.biller_code == created_biller_code
                    )
                )
            await engine.dispose()

    asyncio.run(_run())
