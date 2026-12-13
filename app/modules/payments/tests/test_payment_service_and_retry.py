# Owner: P2 | payment service, idempotency, two-phase hold, callbacks, and retry tests
from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.core.errors import IdempotencyConflictError
from app.core.event_bus import (
    InProcessEventBus,
    PaymentCompleted,
    PaymentFailed,
    PaymentPending,
)
from app.core.money import Money
from app.modules.accounts.contracts import (
    AccountNotFoundError,
    AccountProfile,
    AgentProfile,
    CustomerProfile,
    UserRole,
    UserStatus,
    VerificationLevel,
)
from app.modules.audit.service import InMemoryAudit
from app.modules.biller_integration.factory import BillerAdapterFactory
from app.modules.biller_integration.port import (
    BillerInquiryRequest,
    BillerInquiryResult,
    BillerOutcome,
    BillerPaymentRequest,
    BillerPaymentResult,
    BillerPort,
    NormalizedCallbackEvent,
)
from app.modules.catalog.contracts import (
    BillerDisabledError,
    ServiceInputValidationError,
)
from app.modules.catalog.schemas import (
    BillerCatalogSummary,
    BillerProtocol,
    BillerResponse,
    BillerServiceResponse,
    BillerStatus,
    RequiredFieldSpec,
    ServiceStatus,
)
from app.modules.fees.contracts import FeeQuoteRequest, FeeQuoteResult, FeeStrategyType
from app.modules.fraud.service import FraudService
from app.modules.payments.contracts import (
    BillerUnavailableForPaymentError,
    BillInquiryCommand,
    CreatePaymentCommand,
    PaymentInquiryError,
    PaymentRejectedError,
    PaymentVelocityBlockedError,
)
from app.modules.payments.repository import (
    InMemoryPaymentRepository,
    InMemoryTransactionManager,
)
from app.modules.payments.retry import UnknownPaymentRetryWorker
from app.modules.payments.states import PaymentStatus
from app.modules.wallet.contracts import (
    CommissionResult,
    DuplicateLedgerOperationError,
    HoldResult,
    InsufficientFundsError,
    ReleaseResult,
    SettleResult,
    WalletBalances,
    WalletNotFoundError,
    WalletStatus,
    WalletSummary,
)


class FakeAccountsPort:
    def __init__(self) -> None:
        self.users: dict[int, AccountProfile] = {}
        self.customers: dict[int, CustomerProfile] = {}
        self.agents: dict[int, AgentProfile] = {}

    def add_customer(
        self,
        user_id: int,
        *,
        level: VerificationLevel = VerificationLevel.BASIC,
        limit: Decimal = Decimal("5000.00"),
    ) -> None:
        self.users[user_id] = AccountProfile(
            user_id=user_id,
            full_name=f"Customer {user_id}",
            phone_number=f"010000000{user_id:02d}",
            email=f"cust{user_id}@test.com",
            role=UserRole.CUSTOMER,
            status=UserStatus.ACTIVE,
            blocked_until=None,
        )
        self.customers[user_id] = CustomerProfile(
            user_id=user_id,
            verification_level=level,
            national_id=None,
            daily_payment_limit=Money(limit),
            kyc_verified_at=None,
            status=UserStatus.ACTIVE,
            blocked_until=None,
        )

    def add_agent(self, user_id: int) -> None:
        self.users[user_id] = AccountProfile(
            user_id=user_id,
            full_name=f"Agent {user_id}",
            phone_number=f"012000000{user_id:02d}",
            email=f"agent{user_id}@test.com",
            role=UserRole.AGENT,
            status=UserStatus.ACTIVE,
            blocked_until=None,
        )
        self.agents[user_id] = AgentProfile(
            user_id=user_id,
            agency_name="Cairo Kiosk",
            terminal_id=f"TERM-{user_id}",
            commission_rate=Decimal("0.4000"),
            location_address="Cairo",
            status=UserStatus.ACTIVE,
        )

    async def get_account_by_id(self, user_id: int) -> AccountProfile:
        if user_id not in self.users:
            raise AccountNotFoundError(f"User {user_id} not found")
        return self.users[user_id]

    async def get_account_by_phone(self, phone_number: str) -> AccountProfile:
        raise NotImplementedError

    async def get_account_by_email(self, email: str) -> AccountProfile:
        raise NotImplementedError

    async def get_customer_profile(self, customer_id: int) -> CustomerProfile:
        if customer_id not in self.customers:
            raise AccountNotFoundError(f"Customer {customer_id} not found")
        return self.customers[customer_id]

    async def get_agent_profile(self, agent_id: int) -> AgentProfile:
        if agent_id not in self.agents:
            raise AccountNotFoundError(f"Agent {agent_id} not found")
        return self.agents[agent_id]

    async def register_customer(self, data):
        raise NotImplementedError

    async def register_agent(self, data):
        raise NotImplementedError

    async def upgrade_to_verified(self, customer_id: int, national_id: str):
        raise NotImplementedError

    async def block_account(
        self, user_id: int, reason: str, *, blocked_until: datetime | None = None
    ) -> AccountProfile:
        _ = reason
        curr = self.users[user_id]
        next_status = curr.status if blocked_until is not None else UserStatus.BLOCKED
        updated = AccountProfile(
            user_id=curr.user_id,
            full_name=curr.full_name,
            phone_number=curr.phone_number,
            email=curr.email,
            role=curr.role,
            status=next_status,
            blocked_until=blocked_until,
        )
        self.users[user_id] = updated
        return updated

    async def unblock_account(self, user_id: int, reason: str) -> AccountProfile:
        _ = reason
        curr = self.users[user_id]
        updated = AccountProfile(
            user_id=curr.user_id,
            full_name=curr.full_name,
            phone_number=curr.phone_number,
            email=curr.email,
            role=curr.role,
            status=UserStatus.ACTIVE,
            blocked_until=None,
        )
        self.users[user_id] = updated
        return updated

    async def is_account_blocked(
        self, user_id: int, *, at: datetime | None = None
    ) -> bool:
        acc = await self.get_account_by_id(user_id)
        if acc.status == UserStatus.BLOCKED:
            return True
        if acc.blocked_until is None:
            return False
        now = at or datetime.now(UTC)
        return acc.blocked_until > now


class FakeWalletPort:
    def __init__(self) -> None:
        self.wallets_by_user: dict[int, int] = {}
        self.available: dict[int, Decimal] = {}
        self.held: dict[int, Decimal] = {}
        self.holds_by_ref: dict[str, Decimal] = {}
        self.settled_refs: set[str] = set()
        self.released_refs: set[str] = set()
        self.commissioned_refs: set[str] = set()
        self._next_wallet_id = 1

    def provision(self, user_id: int, initial_balance: Decimal = Decimal("0.00")) -> int:
        wid = self._next_wallet_id
        self._next_wallet_id += 1
        self.wallets_by_user[user_id] = wid
        self.available[wid] = initial_balance
        self.held[wid] = Decimal("0.00")
        return wid

    async def create_wallet(self, user_id: int, currency: str = "EGP") -> WalletSummary:
        wid = self.provision(user_id)
        return WalletSummary(wid, user_id, currency, WalletStatus.ACTIVE)

    async def get_wallet_by_user_id(self, user_id: int) -> WalletSummary:
        if user_id not in self.wallets_by_user:
            raise WalletNotFoundError(f"Wallet for user {user_id} not found")
        return WalletSummary(
            self.wallets_by_user[user_id], user_id, "EGP", WalletStatus.ACTIVE
        )

    async def get_balances(self, wallet_id: int) -> WalletBalances:
        return WalletBalances(
            wallet_id=wallet_id,
            available=Money(self.available[wallet_id]),
            held=Money(self.held[wallet_id]),
            currency="EGP",
            status=WalletStatus.ACTIVE,
        )

    async def get_ledger_entries(self, wallet_id: int, *, limit: int = 50, offset: int = 0):
        _ = (wallet_id, limit, offset)
        return []

    async def hold(
        self,
        payment_ref: str,
        wallet_id: int,
        amount: Money,
        *,
        payment_id: int | None = None,
    ) -> HoldResult:
        _ = payment_id
        if payment_ref in self.holds_by_ref:
            raise DuplicateLedgerOperationError("Duplicate hold")
        amt = amount.to_decimal()
        if self.available[wallet_id] < amt:
            raise InsufficientFundsError("Insufficient available wallet balance")
        self.available[wallet_id] -= amt
        self.held[wallet_id] += amt
        self.holds_by_ref[payment_ref] = amt
        return HoldResult(
            payment_ref,
            wallet_id,
            amount,
            Money(self.available[wallet_id]),
            Money(self.held[wallet_id]),
        )

    async def settle(
        self,
        payment_ref: str,
        wallet_id: int,
        bill_amount: Money,
        service_fee: Money,
        *,
        payment_id: int | None = None,
    ) -> SettleResult:
        _ = payment_id
        if payment_ref in self.settled_refs:
            raise DuplicateLedgerOperationError("Already settled")
        total = (bill_amount + service_fee).to_decimal()
        assert self.held[wallet_id] >= total
        self.held[wallet_id] -= total
        self.settled_refs.add(payment_ref)
        return SettleResult(
            payment_ref,
            wallet_id,
            bill_amount,
            service_fee,
            Money(self.available[wallet_id]),
            Money(self.held[wallet_id]),
        )

    async def release(
        self,
        payment_ref: str,
        wallet_id: int,
        amount: Money,
        reason: str,
        *,
        payment_id: int | None = None,
    ) -> ReleaseResult:
        _ = payment_id
        if payment_ref in self.released_refs:
            raise DuplicateLedgerOperationError("Already released")
        amt = amount.to_decimal()
        assert self.held[wallet_id] >= amt
        self.held[wallet_id] -= amt
        self.available[wallet_id] += amt
        self.released_refs.add(payment_ref)
        return ReleaseResult(
            payment_ref,
            wallet_id,
            amount,
            reason,
            Money(self.available[wallet_id]),
            Money(self.held[wallet_id]),
        )

    async def top_up(self, wallet_id, amount, reference_id, source, **kwargs):
        raise NotImplementedError

    async def credit_commission(
        self,
        payment_ref: str,
        agent_wallet_id: int,
        amount: Money,
        *,
        payment_id: int | None = None,
    ) -> CommissionResult:
        _ = payment_id
        if payment_ref in self.commissioned_refs:
            raise DuplicateLedgerOperationError("Already commissioned")
        amt = amount.to_decimal()
        self.available[agent_wallet_id] += amt
        self.commissioned_refs.add(payment_ref)
        return CommissionResult(
            payment_ref,
            agent_wallet_id,
            amount,
            Money(self.available[agent_wallet_id]),
        )


class FakeCatalogPort:
    def __init__(self) -> None:
        self.billers: dict[str, BillerResponse] = {
            "ELECTROCO": BillerResponse(
                biller_code="ELECTROCO",
                name="ElectroCo",
                category="ELECTRICITY",
                protocol=BillerProtocol.REST_JSON,
                status=BillerStatus.ACTIVE,
            ),
            "TOPUPNET": BillerResponse(
                biller_code="TOPUPNET",
                name="TopUpNet",
                category="MOBILE",
                protocol=BillerProtocol.REST_ASYNC,
                status=BillerStatus.ACTIVE,
            ),
        }
        self.services: dict[tuple[str, str], BillerServiceResponse] = {
            ("ELECTROCO", "POSTPAID_ELECTRICITY"): BillerServiceResponse(
                service_code="POSTPAID_ELECTRICITY",
                biller_code="ELECTROCO",
                service_name="Electricity Bill",
                min_amount=Decimal("5.00"),
                max_amount=Decimal("10000.00"),
                required_fields_spec=[
                    RequiredFieldSpec(
                        field_key="meter_number",
                        label="Meter Number",
                        input_type="NUMERIC",
                        regex_pattern=r"^\d{6,12}$",
                    )
                ],
                status=ServiceStatus.ACTIVE,
            ),
            ("TOPUPNET", "PREPAID_TOPUP"): BillerServiceResponse(
                service_code="PREPAID_TOPUP",
                biller_code="TOPUPNET",
                service_name="Mobile Top-Up",
                min_amount=Decimal("5.00"),
                max_amount=Decimal("3000.00"),
                required_fields_spec=[
                    RequiredFieldSpec(
                        field_key="phone_number",
                        label="Phone Number",
                        input_type="NUMERIC",
                        regex_pattern=r"^01[0125]\d{8}$",
                    )
                ],
                status=ServiceStatus.ACTIVE,
            ),
        }

    async def list_active_billers(
        self, category: str | None = None
    ) -> list[BillerCatalogSummary]:
        result: list[BillerCatalogSummary] = []
        for code, biller in self.billers.items():
            if biller.status != BillerStatus.ACTIVE:
                continue
            if category and biller.category != category.upper():
                continue
            svcs = [
                svc
                for (b, _), svc in self.services.items()
                if b == code and svc.status == ServiceStatus.ACTIVE
            ]
            result.append(BillerCatalogSummary(biller=biller, services=svcs))
        return result

    async def get_active_service(
        self, biller_code: str, service_code: str
    ) -> BillerServiceResponse:
        b = self.billers[biller_code.upper()]
        if b.status == BillerStatus.DISABLED:
            raise BillerDisabledError("Biller disabled")
        return self.services[(biller_code.upper(), service_code.upper())]

    async def validate_service_inputs(
        self,
        biller_code: str,
        service_code: str,
        customer_account_number: str,
        extra_fields: dict[str, str] | None = None,
    ) -> None:
        _ = extra_fields
        svc = await self.get_active_service(biller_code, service_code)
        import re

        pattern = svc.required_fields_spec[0].regex_pattern
        if pattern and not re.fullmatch(pattern, customer_account_number.strip()):
            raise ServiceInputValidationError("Invalid account number format")


class FakeFeePort:
    def __init__(self, promo_biller: str | None = None) -> None:
        self.promo_biller = promo_biller

    async def quote(self, request: FeeQuoteRequest) -> FeeQuoteResult:
        bill = request.bill_amount
        if self.promo_biller and request.biller_code == self.promo_biller:
            return FeeQuoteResult(
                bill_amount=bill,
                fee_amount=Decimal("0.00"),
                total_amount=bill,
                applied_strategy=FeeStrategyType.PROMOTION,
                applied_rule_id="promo-1",
                is_promotional=True,
            )
        if request.category == "ELECTRICITY":
            fee = Decimal("2.50")
            strategy = FeeStrategyType.FIXED
        else:
            fee = max(Decimal("1.00"), (bill * Decimal("0.015")).quantize(Decimal("0.01")))
            strategy = FeeStrategyType.PERCENTAGE
        return FeeQuoteResult(
            bill_amount=bill,
            fee_amount=fee,
            total_amount=(bill + fee).quantize(Decimal("0.01")),
            applied_strategy=strategy,
            applied_rule_id="rule-1",
            is_promotional=False,
        )


class StubBillerAdapter(BillerPort):
    def __init__(self, code: str) -> None:
        self._code = code
        self.pay_calls = 0
        self.next_outcome = BillerOutcome.COMPLETED
        self.next_query_outcome = BillerOutcome.COMPLETED
        self.sleep_seconds = 0.0
        self.is_payable = True

    @property
    def biller_code(self) -> str:
        return self._code

    async def inquire(self, request: BillerInquiryRequest) -> BillerInquiryResult:
        return BillerInquiryResult(
            biller_code=self._code,
            service_code=request.service_code,
            customer_account_number=request.customer_account_number,
            bill_amount=Decimal("200.00") if self.is_payable else Decimal("0.00"),
            biller_reference="INQ-101",
            customer_name="Sara Ahmed",
            is_payable=self.is_payable,
            reason=None if self.is_payable else "Account not found",
        )

    async def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
        self.pay_calls += 1
        if self.sleep_seconds > 0:
            await asyncio.sleep(self.sleep_seconds)
        if self.next_outcome is BillerOutcome.FAILED:
            return BillerPaymentResult(
                outcome=BillerOutcome.FAILED,
                biller_code=self._code,
                payment_reference=request.payment_reference,
                error_code="BILLER_REFUSED",
                reason="Meter suspended",
            )
        if self.next_outcome is BillerOutcome.ACCEPTED:
            return BillerPaymentResult(
                outcome=BillerOutcome.ACCEPTED,
                biller_code=self._code,
                payment_reference=request.payment_reference,
                provider_reference="TUN-ASYNC-1",
                amount=request.bill_amount,
            )
        return BillerPaymentResult(
            outcome=self.next_outcome,
            biller_code=self._code,
            payment_reference=request.payment_reference,
            provider_reference=f"{self._code}-REF-{self.pay_calls}",
            amount=request.bill_amount,
            reason="Timeout" if self.next_outcome is BillerOutcome.UNKNOWN else None,
        )

    async def query_status(
        self, payment_reference: str, provider_reference: str | None = None
    ) -> BillerPaymentResult:
        if self.next_query_outcome is BillerOutcome.FAILED:
            return BillerPaymentResult(
                outcome=BillerOutcome.FAILED,
                biller_code=self._code,
                payment_reference=payment_reference,
                provider_reference=provider_reference,
                error_code="NOT_FOUND",
                reason="Biller has no record of payment",
            )
        return BillerPaymentResult(
            outcome=self.next_query_outcome,
            biller_code=self._code,
            payment_reference=payment_reference,
            provider_reference=provider_reference or "PROV-RETRY-OK",
            reason="Still unknown" if self.next_query_outcome is BillerOutcome.UNKNOWN else None,
        )

    def parse_callback(
        self, raw_body: bytes, headers: Mapping[str, str]
    ) -> NormalizedCallbackEvent:
        raise NotImplementedError


def _make_harness(
    *,
    initial_balance: Decimal = Decimal("1000.00"),
    promo_biller: str | None = None,
    biller_timeout_seconds: float = 10.0,
):
    repo = InMemoryPaymentRepository()
    accounts = FakeAccountsPort()
    accounts.add_customer(1)
    accounts.add_agent(2)
    wallet = FakeWalletPort()
    cust_wid = wallet.provision(1, initial_balance)
    agent_wid = wallet.provision(2, Decimal("0.00"))
    repo.register_wallet_user(cust_wid, 1)
    repo.register_wallet_user(agent_wid, 2)

    catalog = FakeCatalogPort()
    fees = FakeFeePort(promo_biller=promo_biller)
    electro = StubBillerAdapter("ELECTROCO")
    topup = StubBillerAdapter("TOPUPNET")
    factory = BillerAdapterFactory([electro, topup])
    fraud = FraudService(accounts_port=accounts, payment_activity_port=repo)
    audit = InMemoryAudit()
    bus = InProcessEventBus()
    completed_events: list[PaymentCompleted] = []
    failed_events: list[PaymentFailed] = []
    pending_events: list[PaymentPending] = []
    bus.subscribe(PaymentCompleted, completed_events.append)
    bus.subscribe(PaymentFailed, failed_events.append)
    bus.subscribe(PaymentPending, pending_events.append)

    from app.modules.payments.service import PaymentService

    svc = PaymentService(
        repository=repo,
        tx_manager=InMemoryTransactionManager(),
        catalog_port=catalog,
        fee_port=fees,
        biller_factory=factory,
        accounts_port=accounts,
        wallet_port=wallet,
        fraud_port=fraud,
        audit_port=audit,
        event_bus=bus,
        biller_timeout_seconds=biller_timeout_seconds,
    )
    return {
        "svc": svc,
        "repo": repo,
        "accounts": accounts,
        "wallet": wallet,
        "cust_wid": cust_wid,
        "agent_wid": agent_wid,
        "catalog": catalog,
        "electro": electro,
        "topup": topup,
        "factory": factory,
        "audit": audit,
        "completed_events": completed_events,
        "failed_events": failed_events,
        "pending_events": pending_events,
    }


def test_inquiry_returns_breakdown_without_creating_payment_and_handles_disabled() -> None:
    h = _make_harness()

    async def _run() -> None:
        breakdown = await h["svc"].inquire_bill(
            BillInquiryCommand(
                biller_code="ELECTROCO",
                service_code="POSTPAID_ELECTRICITY",
                customer_account_number="12345678",
            )
        )
        assert breakdown.bill_amount == Money(Decimal("200.00"))
        assert breakdown.service_fee == Money(Decimal("2.50"))
        assert breakdown.total_amount == Money(Decimal("202.50"))
        assert await h["repo"].list_payments_for_wallet(h["cust_wid"]) == []

        with pytest.raises(PaymentInquiryError):
            await h["svc"].inquire_bill(
                BillInquiryCommand(
                    biller_code="ELECTROCO",
                    service_code="POSTPAID_ELECTRICITY",
                    customer_account_number="BAD-FMT",
                )
            )

        h["electro"].is_payable = False
        with pytest.raises(PaymentInquiryError, match="not found"):
            await h["svc"].inquire_bill(
                BillInquiryCommand(
                    biller_code="ELECTROCO",
                    service_code="POSTPAID_ELECTRICITY",
                    customer_account_number="12345678",
                )
            )

        h["catalog"].billers["ELECTROCO"] = BillerResponse(
            biller_code="ELECTROCO",
            name="ElectroCo",
            category="ELECTRICITY",
            protocol=BillerProtocol.REST_JSON,
            status=BillerStatus.DISABLED,
        )
        with pytest.raises(BillerUnavailableForPaymentError):
            await h["svc"].inquire_bill(
                BillInquiryCommand(
                    biller_code="ELECTROCO",
                    service_code="POSTPAID_ELECTRICITY",
                    customer_account_number="12345678",
                )
            )

    asyncio.run(_run())


def test_successful_customer_and_agent_payment_settles_and_credits_commission() -> None:
    h = _make_harness(initial_balance=Decimal("500.00"))

    async def _run() -> None:
        detail = await h["svc"].pay_bill(
            CreatePaymentCommand(
                actor_user_id=2,
                actor_role="AGENT",
                customer_user_id=1,
                idempotency_key="idem-agent-1",
                biller_code="ELECTROCO",
                service_code="POSTPAID_ELECTRICITY",
                customer_account_number="12345678",
                bill_amount=Money(Decimal("100.00")),
                agent_id=2,
            )
        )
        assert detail.current_state is PaymentStatus.COMPLETED
        assert detail.service_fee == Money(Decimal("2.50"))
        assert detail.agent_commission == Money(Decimal("1.00"))
        assert detail.total_amount == Money(Decimal("102.50"))
        assert h["wallet"].available[h["cust_wid"]] == Decimal("397.50")
        assert h["wallet"].held[h["cust_wid"]] == Decimal("0.00")
        assert h["wallet"].available[h["agent_wid"]] == Decimal("1.00")
        assert len(h["completed_events"]) == 1
        assert [s.to_state for s in detail.state_history] == [
            "Initiated",
            "FundsHeld",
            "SentToBiller",
            "Completed",
        ]

    asyncio.run(_run())


def test_idempotency_replay_and_payload_conflict() -> None:
    h = _make_harness(initial_balance=Decimal("500.00"))

    async def _run() -> None:
        cmd = CreatePaymentCommand(
            actor_user_id=1,
            actor_role="CUSTOMER",
            customer_user_id=1,
            idempotency_key="idem-hc1",
            biller_code="ELECTROCO",
            service_code="POSTPAID_ELECTRICITY",
            customer_account_number="12345678",
            bill_amount=Money(Decimal("100.00")),
        )
        first = await h["svc"].pay_bill(cmd)
        second = await h["svc"].pay_bill(cmd)

        assert second.is_duplicate is True
        assert second.payment_reference == first.payment_reference
        assert h["electro"].pay_calls == 1
        assert h["wallet"].available[h["cust_wid"]] == Decimal("397.50")

        with pytest.raises(IdempotencyConflictError):
            await h["svc"].pay_bill(
                CreatePaymentCommand(
                    actor_user_id=1,
                    actor_role="CUSTOMER",
                    customer_user_id=1,
                    idempotency_key="idem-hc1",
                    biller_code="ELECTROCO",
                    service_code="POSTPAID_ELECTRICITY",
                    customer_account_number="12345678",
                    bill_amount=Money(Decimal("200.00")),
                )
            )

    asyncio.run(_run())


def test_insufficient_balance_and_fraud_velocity_rejection() -> None:
    h = _make_harness(initial_balance=Decimal("50.00"))
    base_time = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)

    async def _run() -> None:
        with pytest.raises(PaymentRejectedError, match="Insufficient") as exc_info:
            await h["svc"].pay_bill(
                CreatePaymentCommand(
                    actor_user_id=1,
                    actor_role="CUSTOMER",
                    customer_user_id=1,
                    idempotency_key="idem-insuff",
                    biller_code="ELECTROCO",
                    service_code="POSTPAID_ELECTRICITY",
                    customer_account_number="12345678",
                    bill_amount=Money(Decimal("100.00")),
                    now=base_time - timedelta(hours=1),
                )
            )
        rejected = await h["svc"].get_payment_by_reference(exc_info.value.payment_reference)
        assert rejected is not None
        assert rejected.current_state is PaymentStatus.REJECTED
        assert h["wallet"].held[h["cust_wid"]] == Decimal("0.00")

        # Velocity check: >5 payments in 60s blocks account for 10m
        h["wallet"].available[h["cust_wid"]] = Decimal("1000.00")
        for i in range(5):
            await h["svc"].pay_bill(
                CreatePaymentCommand(
                    actor_user_id=1,
                    actor_role="CUSTOMER",
                    customer_user_id=1,
                    idempotency_key=f"idem-vel-{i}",
                    biller_code="ELECTROCO",
                    service_code="POSTPAID_ELECTRICITY",
                    customer_account_number="12345678",
                    bill_amount=Money(Decimal("10.00")),
                    now=base_time + timedelta(seconds=i * 5),
                )
            )

        with pytest.raises(PaymentVelocityBlockedError):
            await h["svc"].pay_bill(
                CreatePaymentCommand(
                    actor_user_id=1,
                    actor_role="CUSTOMER",
                    customer_user_id=1,
                    idempotency_key="idem-vel-6",
                    biller_code="ELECTROCO",
                    service_code="POSTPAID_ELECTRICITY",
                    customer_account_number="12345678",
                    bill_amount=Money(Decimal("10.00")),
                    now=base_time + timedelta(seconds=30),
                )
            )

    asyncio.run(_run())


def test_biller_refusal_releases_hold_to_refunded() -> None:
    h = _make_harness(initial_balance=Decimal("300.00"))
    h["electro"].next_outcome = BillerOutcome.FAILED

    async def _run() -> None:
        detail = await h["svc"].pay_bill(
            CreatePaymentCommand(
                actor_user_id=1,
                actor_role="CUSTOMER",
                customer_user_id=1,
                idempotency_key="idem-fail-1",
                biller_code="ELECTROCO",
                service_code="POSTPAID_ELECTRICITY",
                customer_account_number="12345678",
                bill_amount=Money(Decimal("100.00")),
            )
        )
        assert detail.current_state is PaymentStatus.REFUNDED
        assert h["wallet"].available[h["cust_wid"]] == Decimal("300.00")
        assert h["wallet"].held[h["cust_wid"]] == Decimal("0.00")
        assert len(h["failed_events"]) == 1
        assert [s.to_state for s in detail.state_history] == [
            "Initiated",
            "FundsHeld",
            "SentToBiller",
            "Failed",
            "Refunded",
        ]

    asyncio.run(_run())


def test_biller_timeout_becomes_unknown_and_retry_worker_follows_1_5_15_schedule() -> None:
    h = _make_harness(
        initial_balance=Decimal("300.00"),
        biller_timeout_seconds=0.05,
    )
    h["electro"].sleep_seconds = 0.2

    async def _run() -> None:
        t0 = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
        detail = await h["svc"].pay_bill(
            CreatePaymentCommand(
                actor_user_id=1,
                actor_role="CUSTOMER",
                customer_user_id=1,
                idempotency_key="idem-timeout-1",
                biller_code="ELECTROCO",
                service_code="POSTPAID_ELECTRICITY",
                customer_account_number="12345678",
                bill_amount=Money(Decimal("100.00")),
                now=t0,
            )
        )
        assert detail.current_state is PaymentStatus.UNKNOWN
        # Funds must remain held while Unknown!
        assert h["wallet"].available[h["cust_wid"]] == Decimal("197.50")
        assert h["wallet"].held[h["cust_wid"]] == Decimal("102.50")
        assert len(h["pending_events"]) == 1

        worker = UnknownPaymentRetryWorker(
            repository=h["repo"],
            biller_factory=h["factory"],
            payment_handler=h["svc"],
        )
        h["electro"].next_query_outcome = BillerOutcome.UNKNOWN

        # Too early (30s < 1m)
        assert await worker.process_due_retries(now=t0 + timedelta(seconds=30)) == []

        # Retry 1 at 1 min -> still Unknown
        r1 = await worker.process_due_retries(now=t0 + timedelta(minutes=1))
        assert len(r1) == 1
        assert r1[0].attempt_number == 1
        assert r1[0].final_state is PaymentStatus.UNKNOWN
        assert h["wallet"].held[h["cust_wid"]] == Decimal("102.50")

        # Too early for Retry 2 (only 2m after retry 1, needs 5m)
        assert await worker.process_due_retries(now=t0 + timedelta(minutes=3)) == []

        # Retry 2 at +5m -> still Unknown
        r2 = await worker.process_due_retries(now=t0 + timedelta(minutes=6))
        assert len(r2) == 1
        assert r2[0].attempt_number == 2
        assert r2[0].final_state is PaymentStatus.UNKNOWN

        # Retry 3 at +15m -> biller confirms -> Completed & settled!
        h["electro"].next_query_outcome = BillerOutcome.COMPLETED
        r3 = await worker.process_due_retries(now=t0 + timedelta(minutes=21))
        assert len(r3) == 1
        assert r3[0].attempt_number == 3
        assert r3[0].final_state is PaymentStatus.COMPLETED
        assert h["wallet"].held[h["cust_wid"]] == Decimal("0.00")
        assert h["wallet"].available[h["cust_wid"]] == Decimal("197.50")

    asyncio.run(_run())


def test_topupnet_async_callback_and_duplicate_callback_ignored() -> None:
    h = _make_harness(initial_balance=Decimal("200.00"))
    h["topup"].next_outcome = BillerOutcome.ACCEPTED

    async def _run() -> None:
        detail = await h["svc"].pay_bill(
            CreatePaymentCommand(
                actor_user_id=1,
                actor_role="CUSTOMER",
                customer_user_id=1,
                idempotency_key="idem-tun-1",
                biller_code="TOPUPNET",
                service_code="PREPAID_TOPUP",
                customer_account_number="01012345678",
                bill_amount=Money(Decimal("100.00")),
            )
        )
        assert detail.current_state is PaymentStatus.SENT_TO_BILLER
        assert h["wallet"].held[h["cust_wid"]] == Decimal("101.50")

        cb_result = BillerPaymentResult(
            outcome=BillerOutcome.COMPLETED,
            biller_code="TOPUPNET",
            payment_reference=detail.payment_reference,
            provider_reference="TUN-DONE-1",
            amount=Decimal("100.00"),
        )
        ack1 = await h["svc"].apply_provider_result(cb_result)
        assert ack1.duplicate is False
        assert ack1.payment_state == "Completed"
        assert h["wallet"].held[h["cust_wid"]] == Decimal("0.00")
        assert h["wallet"].available[h["cust_wid"]] == Decimal("98.50")

        # Duplicate callback returns duplicate=True and performs 0 ledger changes
        ack2 = await h["svc"].apply_provider_result(cb_result)
        assert ack2.duplicate is True
        assert ack2.payment_state == "Completed"
        assert h["wallet"].available[h["cust_wid"]] == Decimal("98.50")

    asyncio.run(_run())


def test_crash_recovery_releases_stuck_funds_held() -> None:
    h = _make_harness(initial_balance=Decimal("200.00"))

    async def _run() -> None:
        # Simulate payment stranded in FundsHeld by creating & holding via repo
        from app.modules.payments.domain import PaymentAggregate

        agg = PaymentAggregate.create_new(
            payment_reference="PAY-CRASH-1",
            idempotency_key="idem-crash-1",
            wallet_id=h["cust_wid"],
            biller_id=1,
            service_id=1,
            biller_code="ELECTROCO",
            service_code="POSTPAID_ELECTRICITY",
            customer_account_number="12345678",
            bill_amount=Money(Decimal("50.00")),
            service_fee=Money(Decimal("2.50")),
        )
        agg.hold_funds()
        await h["repo"].create_payment(agg, customer_user_id=1)
        await h["wallet"].hold("PAY-CRASH-1", h["cust_wid"], Money(Decimal("52.50")))

        final_state = await h["svc"].release_stuck_funds_held("PAY-CRASH-1")
        assert final_state is PaymentStatus.REFUNDED
        assert h["wallet"].available[h["cust_wid"]] == Decimal("200.00")
        assert h["wallet"].held[h["cust_wid"]] == Decimal("0.00")

    asyncio.run(_run())
