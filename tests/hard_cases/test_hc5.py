# Owner: P4 | hard-case test 5
"""HC-5: provider failure must not affect payment."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from app.core.event_bus import InProcessEventBus, PaymentCompleted
from app.core.money import Money
from app.modules.accounts.contracts import (
    AccountProfile,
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
)
from app.modules.catalog.schemas import (
    BillerProtocol,
    BillerResponse,
    BillerServiceResponse,
    BillerStatus,
    ServiceStatus,
)
from app.modules.fees.contracts import FeeQuoteRequest, FeeQuoteResult, FeeStrategyType
from app.modules.fraud.service import FraudService
from app.modules.notifications.consumer import NotificationConsumer
from app.modules.notifications.providers.push import FakePushProvider
from app.modules.notifications.providers.sms import FakeSmsProvider
from app.modules.notifications.retry import DeliveryResult, NotificationStatus
from app.modules.notifications.worker import NotificationWorker
from app.modules.wallet.contracts import (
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
        self.accounts: dict[int, AccountProfile] = {}
        self.blocked: set[int] = set()

    def add_customer(self, user_id: int) -> None:
        self.accounts[user_id] = AccountProfile(
            user_id=user_id,
            full_name="HC5 Customer",
            phone_number=f"+2010{user_id:07d}",
            email=f"hc5-customer-{user_id}@example.invalid",
            role=UserRole.CUSTOMER,
            status=UserStatus.ACTIVE,
            blocked_until=None,
        )

    def add_agent(self, user_id: int) -> None:
        self.accounts[user_id] = AccountProfile(
            user_id=user_id,
            full_name="HC5 Agent",
            phone_number=f"+2011{user_id:07d}",
            email=f"hc5-agent-{user_id}@example.invalid",
            role=UserRole.AGENT,
            status=UserStatus.ACTIVE,
            blocked_until=None,
        )

    async def get_account(self, user_id: int) -> AccountProfile:
        if user_id not in self.accounts:
            from app.modules.accounts.contracts import AccountNotFoundError

            raise AccountNotFoundError(f"Account {user_id} not found")
        return self.accounts[user_id]

    async def is_blocked(self, user_id: int) -> bool:
        return user_id in self.blocked

    async def is_account_blocked(self, user_id: int, *, at=None) -> bool:
        _ = at
        return user_id in self.blocked

    async def get_account_by_id(self, user_id: int) -> AccountProfile:
        return await self.get_account(user_id)

    async def block_account(self, user_id: int, reason: str) -> None:
        _ = reason
        if user_id not in self.accounts:
            from app.modules.accounts.contracts import AccountNotFoundError

            raise AccountNotFoundError(f"Account {user_id} not found")
        self.blocked.add(user_id)

    async def unblock_account(self, user_id: int, reason: str) -> None:
        _ = reason
        self.blocked.discard(user_id)

    # Unused by these scenarios, but present to satisfy the port shape if called.
    async def get_customer_profile(self, user_id: int) -> CustomerProfile:
        if user_id not in self.accounts:
            from app.modules.accounts.contracts import AccountNotFoundError

            raise AccountNotFoundError(f"Account {user_id} not found")
        # Sufficient for fraud daily-limit checks in these HC-5 scenarios.
        return CustomerProfile(
            user_id=user_id,
            verification_level=VerificationLevel.BASIC,
            national_id=None,
            daily_payment_limit=Money(Decimal("2000.00")),
            kyc_verified_at=None,
            status=UserStatus.ACTIVE,
            blocked_until=None,
        )

    async def get_agent_profile(self, user_id: int):
        raise NotImplementedError

    async def register_customer(self, data):
        _ = data
        raise NotImplementedError

    async def register_agent(self, data):
        _ = data
        raise NotImplementedError

    async def verify_customer(self, user_id: int, national_id: str):
        _ = (user_id, national_id)
        raise NotImplementedError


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
        _ = (payment_id, reason)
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
    ):
        _ = (agent_wallet_id, amount, payment_id)
        if payment_ref in self.commissioned_refs:
            raise DuplicateLedgerOperationError("Already commissioned")
        self.commissioned_refs.add(payment_ref)
        self.available[agent_wallet_id] += amount.to_decimal()


class FakeCatalogPort:
    def __init__(self) -> None:
        self.billers = {
            "ELECTROCO": BillerResponse(
                biller_code="ELECTROCO",
                name="ElectroCo",
                category="ELECTRICITY",
                protocol=BillerProtocol.REST_JSON,
                status=BillerStatus.ACTIVE,
            )
        }
        self.services = {
            ("ELECTROCO", "POSTPAID_ELECTRICITY"): BillerServiceResponse(
                biller_code="ELECTROCO",
                service_code="POSTPAID_ELECTRICITY",
                service_name="Postpaid Electricity",
                min_amount=Decimal("10.00"),
                max_amount=Decimal("5000.00"),
                required_fields_spec=[],
                status=ServiceStatus.ACTIVE,
            )
        }

    async def list_active_billers(self):
        return [
            type("Summary", (), {"biller": b})()
            for b in self.billers.values()
            if b.status == BillerStatus.ACTIVE
        ]

    async def get_active_service(self, biller_code: str, service_code: str):
        norm = (biller_code.upper(), service_code.upper())
        if norm not in self.services:
            from app.modules.catalog.contracts import ServiceNotFoundError

            raise ServiceNotFoundError("Service not found")
        svc = self.services[norm]
        if svc.status != ServiceStatus.ACTIVE:
            from app.modules.catalog.contracts import ServiceDisabledError

            raise ServiceDisabledError("Service disabled")
        return svc

    async def validate_service_inputs(
        self, biller_code: str, service_code: str, account_number: str, extra_fields: dict
    ) -> None:
        _ = (biller_code, service_code, extra_fields)
        if account_number.strip().upper() == "BAD-FMT":
            from app.modules.catalog.contracts import ServiceInputValidationError

            raise ServiceInputValidationError("Invalid account number format")


class FakeFeePort:
    def __init__(self) -> None:
        self.requests: list[FeeQuoteRequest] = []

    async def quote(self, request: FeeQuoteRequest) -> FeeQuoteResult:
        self.requests.append(request)
        bill_amount = request.bill_amount
        fee = Decimal("2.50")
        return FeeQuoteResult(
            bill_amount=bill_amount,
            fee_amount=fee,
            total_amount=(bill_amount + fee).quantize(Decimal("0.01")),
            currency="EGP",
            applied_strategy=FeeStrategyType.FIXED,
            applied_rule_id="test-rule",
            is_promotional=False,
        )


@dataclass
class StubBillerAdapter:
    biller_code: str
    next_outcome: BillerOutcome = BillerOutcome.COMPLETED
    next_provider_reference: str = "PROV-1"
    next_error_code: str | None = None
    next_reason: str | None = None
    inquiry_amount: Decimal = Decimal("200.00")
    pay_calls: int = 0

    def __post_init__(self) -> None:
        self._code = self.biller_code.upper()

    @property
    def code(self) -> str:
        return self._code

    async def inquire(self, request: BillerInquiryRequest) -> BillerInquiryResult:
        _ = request
        return BillerInquiryResult(
            biller_code=self._code,
            bill_amount=Money(self.inquiry_amount),
            customer_name="Test Customer",
            is_payable=True,
        )

    async def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
        self.pay_calls += 1
        if getattr(self, "raise_timeout", False):
            raise TimeoutError("Timed out")
        if self.next_outcome is BillerOutcome.COMPLETED:
            return BillerPaymentResult(
                outcome=BillerOutcome.COMPLETED,
                biller_code=self._code,
                payment_reference=request.payment_reference,
                provider_reference=self.next_provider_reference,
            )
        if self.next_outcome is BillerOutcome.FAILED:
            return BillerPaymentResult(
                outcome=BillerOutcome.FAILED,
                biller_code=self._code,
                payment_reference=request.payment_reference,
                provider_reference=self.next_provider_reference,
                error_code=self.next_error_code or "BILLER_REFUSED",
                reason=self.next_reason or "Biller refused payment",
            )
        return BillerPaymentResult(
            outcome=BillerOutcome.ACCEPTED,
            biller_code=self._code,
            payment_reference=request.payment_reference,
            provider_reference=self.next_provider_reference,
            reason=self.next_reason or "Awaiting callback",
        )

    async def query_payment_status(self, payment_reference: str, *, provider_reference=None):
        _ = (payment_reference, provider_reference)
        raise NotImplementedError

    def parse_callback(self, raw_body: bytes, headers):
        _ = (raw_body, headers)
        raise NotImplementedError


class RecordingNotificationWorker(NotificationWorker):
    def __init__(self, sms_provider, push_provider, *, max_retries=3):
        super().__init__(
            sms_provider=sms_provider,
            push_provider=push_provider,
            max_retries=max_retries,
            sleep=lambda _attempt: None,
        )
        self.results: list[DeliveryResult] = []

    def process(self, request):
        result = super().process(request)
        self.results.append(result)
        return result


class ExplodingWorker(NotificationWorker):
    def __init__(self):
        super().__init__(sms_provider=FakeSmsProvider(), push_provider=FakePushProvider())

    def process(self, request):
        raise RuntimeError("notification handler exploded")


def _make_harness(
    *,
    with_notification: bool,
    sms_failures: int = 0,
    push_failures: int = 0,
    exploding: bool = False,
):
    from app.modules.payments.domain import DEFAULT_COMMISSION_RATE
    from app.modules.payments.repository import (
        InMemoryPaymentRepository,
        InMemoryTransactionManager,
    )
    from app.modules.payments.service import PaymentService

    repo = InMemoryPaymentRepository()
    accounts = FakeAccountsPort()
    accounts.add_customer(1)
    accounts.add_agent(2)
    wallet = FakeWalletPort()
    cust_wid = wallet.provision(1, Decimal("500.00"))
    agent_wid = wallet.provision(2, Decimal("0.00"))
    repo.register_wallet_user(cust_wid, 1)
    repo.register_wallet_user(agent_wid, 2)

    catalog = FakeCatalogPort()
    fees = FakeFeePort()
    electro = StubBillerAdapter("ELECTROCO")
    factory = BillerAdapterFactory([electro])
    fraud = FraudService(accounts_port=accounts, payment_activity_port=repo)
    audit = InMemoryAudit()
    bus = InProcessEventBus()

    consumer = None
    worker = None
    sms = None
    push = None
    if with_notification:
        sms = FakeSmsProvider(failures=sms_failures)
        push = FakePushProvider(failures=push_failures)
        worker = (
            ExplodingWorker()
            if exploding
            else RecordingNotificationWorker(sms, push)
        )
        consumer = NotificationConsumer(worker)
        consumer.register(bus)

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
        biller_timeout_seconds=10.0,
        default_commission_rate=DEFAULT_COMMISSION_RATE,
    )
    return {
        "svc": svc,
        "wallet": wallet,
        "cust_wid": cust_wid,
        "electro": electro,
        "bus": bus,
        "sms": sms,
        "push": push,
        "worker": worker,
        "consumer": consumer,
    }


def _snapshot(h):
    wallet = h["wallet"]
    wid = h["cust_wid"]
    return {
        "available": wallet.available[wid],
        "held": wallet.held[wid],
        "hold_count": len(wallet.holds_by_ref),
        "settled_count": len(wallet.settled_refs),
        "released_count": len(wallet.released_refs),
        "commissioned_count": len(wallet.commissioned_refs),
        "total_held_amount": sum(wallet.held.values(), Decimal("0.00")),
        "total_available_amount": sum(wallet.available.values(), Decimal("0.00")),
    }


def _customer_payment_cmd(*, idempotency_key: str = "idem-hc5-1", amount: str = "100.00"):
    from app.modules.payments.contracts import CreatePaymentCommand

    return CreatePaymentCommand(
        actor_user_id=1,
        actor_role="CUSTOMER",
        customer_user_id=1,
        idempotency_key=idempotency_key,
        biller_code="ELECTROCO",
        service_code="POSTPAID_ELECTRICITY",
        customer_account_number="12345678",
        bill_amount=Money(Decimal(amount)),
    )


def test_pay_bill_when_sms_provider_fails_then_payment_completes_and_push_sent() -> None:
    from app.modules.payments.states import PaymentStatus

    async def _run() -> None:
        baseline = _make_harness(with_notification=False)
        with_handler = _make_harness(with_notification=True, sms_failures=10)

        baseline_detail = await baseline["svc"].pay_bill(_customer_payment_cmd())
        detail = await with_handler["svc"].pay_bill(_customer_payment_cmd())

        assert detail.current_state is PaymentStatus.COMPLETED
        assert baseline_detail.current_state is PaymentStatus.COMPLETED

        # Wallet effects identical to a run with no notification handler.
        assert _snapshot(with_handler) == _snapshot(baseline)

        # Payment outcome identical (ignore generated reference ids/timestamps).
        assert detail.bill_amount == baseline_detail.bill_amount
        assert detail.service_fee == baseline_detail.service_fee
        assert detail.total_amount == baseline_detail.total_amount
        assert [s.to_state for s in detail.state_history] == [
            s.to_state for s in baseline_detail.state_history
        ]

        assert with_handler["sms"] is not None
        assert with_handler["push"] is not None
        assert len(with_handler["sms"].calls) == 4
        assert len(with_handler["push"].calls) == 1

        worker = with_handler["worker"]
        assert isinstance(worker, RecordingNotificationWorker)
        assert any(
            r.status == NotificationStatus.UNDELIVERED and r.attempts == 4
            for r in worker.results
        )
        assert any(r.status == NotificationStatus.SENT for r in worker.results)

        assert with_handler["consumer"] is not None
        assert with_handler["consumer"].failures == []
        assert with_handler["bus"].dead_letters == []

    asyncio.run(_run())


def test_pay_bill_when_notification_handler_raises_unexpected_exception_then_payment_remains_completed() -> None:
    from app.modules.payments.states import PaymentStatus

    async def _run() -> None:
        h = _make_harness(with_notification=True, exploding=True)

        detail = await h["svc"].pay_bill(
            _customer_payment_cmd(idempotency_key="idem-hc5-explode")
        )

        assert detail.current_state is PaymentStatus.COMPLETED
        assert h["wallet"].available[h["cust_wid"]] == Decimal("397.50")
        assert h["wallet"].held[h["cust_wid"]] == Decimal("0.00")

        # Actual architecture: consumer catches worker exceptions per channel and records
        # ChannelFailure; it does not re-raise, so Event Bus sees no dead letter.
        # ExplodingWorker raises for every channel, so both SMS and push are recorded.
        assert h["consumer"] is not None
        assert len(h["consumer"].failures) == 2
        assert {f.channel for f in h["consumer"].failures} == {"sms", "push"}
        assert all("notification handler exploded" in f.error for f in h["consumer"].failures)
        assert h["bus"].dead_letters == []

    asyncio.run(_run())


def test_notification_consumer_when_same_completed_event_published_twice_then_sends_once() -> None:
    sms = FakeSmsProvider(failures=0)
    push = FakePushProvider(failures=0)
    worker = RecordingNotificationWorker(sms, push)
    consumer = NotificationConsumer(worker)
    bus = InProcessEventBus()
    consumer.register(bus)

    event = PaymentCompleted(
        event_id="evt-hc5-dup",
        payment_ref="pay-hc5-dup",
        user_id="1",
        occurred_at=datetime(2026, 1, 1, tzinfo=UTC),
        amount=Decimal("100.00"),
    )

    bus.publish(event)
    bus.publish(event)

    assert len(sms.calls) == 1
    assert len(push.calls) == 1
    assert consumer.failures == []
    assert bus.dead_letters == []


def test_pay_bill_when_payment_fails_and_notification_delivery_fails_then_refund_state_and_wallet_are_unchanged() -> None:
    from app.modules.payments.states import PaymentStatus

    async def _run() -> None:
        baseline = _make_harness(with_notification=False)
        with_handler = _make_harness(
            with_notification=True, sms_failures=10, push_failures=10
        )
        baseline["electro"].next_outcome = BillerOutcome.FAILED
        baseline["electro"].next_reason = "Biller refused: account blocked"
        with_handler["electro"].next_outcome = BillerOutcome.FAILED
        with_handler["electro"].next_reason = "Biller refused: account blocked"

        baseline_detail = await baseline["svc"].pay_bill(
            _customer_payment_cmd(idempotency_key="idem-hc5-fail")
        )
        detail = await with_handler["svc"].pay_bill(
            _customer_payment_cmd(idempotency_key="idem-hc5-fail")
        )

        # Actual PaymentService behavior for biller refusal (BillerOutcome.FAILED):
        # SentToBiller -> Failed -> Refunded, with hold release. This is the
        # correct terminal business state in current implementation.
        assert detail.current_state is PaymentStatus.REFUNDED
        assert baseline_detail.current_state is PaymentStatus.REFUNDED
        assert [s.to_state for s in detail.state_history] == [
            "Initiated",
            "FundsHeld",
            "SentToBiller",
            "Failed",
            "Refunded",
        ]

        # Refund / held-funds release unaffected by notification failure.
        assert _snapshot(with_handler) == _snapshot(baseline)
        assert with_handler["wallet"].available[with_handler["cust_wid"]] == Decimal("500.00")
        assert with_handler["wallet"].held[with_handler["cust_wid"]] == Decimal("0.00")

        assert with_handler["sms"] is not None
        assert with_handler["push"] is not None
        assert len(with_handler["sms"].calls) == 4
        assert len(with_handler["push"].calls) == 4
        assert with_handler["sms"].calls[0].message == (
            f"Payment {detail.payment_reference} of 102.50 EGP failed: Biller refused: account blocked."
        )
        assert with_handler["push"].calls[0].message == with_handler["sms"].calls[0].message

        worker = with_handler["worker"]
        assert isinstance(worker, RecordingNotificationWorker)
        assert [r.status for r in worker.results] == [
            NotificationStatus.UNDELIVERED,
            NotificationStatus.UNDELIVERED,
        ]
        assert with_handler["consumer"] is not None
        assert with_handler["consumer"].failures == []
        assert with_handler["bus"].dead_letters == []

    asyncio.run(_run())
