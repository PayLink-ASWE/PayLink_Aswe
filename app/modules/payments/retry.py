# Owner: P2 | payments retry
"""Progressive Unknown payment retry policy (1, 5, 15 min) and recovery worker."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.event_bus import InProcessEventBus
from app.modules.biller_integration.factory import BillerAdapterFactory
from app.modules.biller_integration.port import (
    BillerOutcome,
    BillerPaymentResult,
    PaymentResultPort,
)
from app.modules.payments.domain import MAX_UNKNOWN_RETRIES
from app.modules.payments.repository import (
    InMemoryTransactionManager,
    PaymentRepositoryProtocol,
    SqlAlchemyPaymentRepository,
    SqlAlchemyTransactionManager,
    TransactionManagerProtocol,
)
from app.modules.payments.states import PaymentStatus

logger = logging.getLogger(__name__)

# Student Brief §2.6: progressive re-query intervals for Unknown payments.
DEFAULT_RETRY_DELAYS_SECONDS: tuple[int, ...] = (60, 300, 900)


class RetryPaymentHandlerProtocol(PaymentResultPort, Protocol):
    """Port used by retry and crash-recovery workers to resolve stuck payments."""

    async def release_stuck_funds_held(
        self,
        payment_reference: str,
        *,
        reason: str,
        now: datetime | None = None,
    ) -> PaymentStatus: ...


@dataclass(frozen=True, slots=True)
class UnknownRetryOutcome:
    """Outcome of a single Unknown payment retry attempt."""

    payment_reference: str
    attempt_number: int
    provider_outcome: BillerOutcome
    final_state: PaymentStatus
    exhausted: bool


@dataclass(frozen=True, slots=True)
class RetrySchedule:
    """Pure progressive retry schedule (1m, 5m, 15m -> max 3 retries)."""

    delays_seconds: tuple[int, ...] = DEFAULT_RETRY_DELAYS_SECONDS

    @property
    def max_retries(self) -> int:
        return len(self.delays_seconds)

    def delay_for_attempt(self, current_retry_count: int) -> timedelta | None:
        """Return wait duration before the next retry, or None when exhausted."""
        if current_retry_count < 0 or current_retry_count >= self.max_retries:
            return None
        return timedelta(seconds=self.delays_seconds[current_retry_count])

    def next_retry_at(
        self,
        last_attempt_at: datetime,
        current_retry_count: int,
    ) -> datetime | None:
        """Compute UTC timestamp when the next retry becomes due."""
        delay = self.delay_for_attempt(current_retry_count)
        if delay is None:
            return None
        base = (
            last_attempt_at.replace(tzinfo=UTC)
            if last_attempt_at.tzinfo is None
            else last_attempt_at.astimezone(UTC)
        )
        return base + delay

    def is_due(
        self,
        last_attempt_at: datetime,
        current_retry_count: int,
        *,
        now: datetime | None = None,
    ) -> bool:
        """Return True if the payment is eligible for its next scheduled retry."""
        due_at = self.next_retry_at(last_attempt_at, current_retry_count)
        if due_at is None:
            return False
        current = (now or datetime.now(UTC)).astimezone(UTC)
        return current >= due_at


class UnknownPaymentRetryWorker:
    """Re-queries billers for Unknown payments at 1m, 5m, and 15m intervals (FR-13)."""

    def __init__(
        self,
        *,
        repository: PaymentRepositoryProtocol,
        biller_factory: BillerAdapterFactory,
        payment_handler: PaymentResultPort,
        tx_manager: TransactionManagerProtocol | None = None,
        schedule: RetrySchedule | None = None,
    ) -> None:
        self._repo = repository
        self._factory = biller_factory
        self._handler = payment_handler
        self._tx = tx_manager or InMemoryTransactionManager()
        self._schedule = schedule or RetrySchedule()

    async def process_due_retries(
        self,
        *,
        now: datetime | None = None,
        limit: int = 100,
    ) -> list[UnknownRetryOutcome]:
        """Find Unknown payments whose next retry window has elapsed and re-query."""
        current = (now or datetime.now(UTC)).astimezone(UTC)
        candidates = await self._repo.list_unknown_for_retry(
            max_retries=self._schedule.max_retries,
            limit=limit,
        )
        outcomes: list[UnknownRetryOutcome] = []
        for loaded in candidates:
            agg = loaded.aggregate
            if not self._schedule.is_due(agg.updated_at, agg.retry_count, now=current):
                continue
            outcome = await self.retry_payment(agg.payment_reference, now=current)
            if outcome is not None:
                outcomes.append(outcome)
        return outcomes

    async def retry_payment(
        self,
        payment_reference: str,
        *,
        now: datetime | None = None,
    ) -> UnknownRetryOutcome | None:
        """Execute one re-query attempt against the biller adapter for an Unknown payment."""
        current = (now or datetime.now(UTC)).astimezone(UTC)
        loaded = await self._repo.get_by_reference(payment_reference)
        if loaded is None:
            return None
        agg = loaded.aggregate
        if agg.current_state is not PaymentStatus.UNKNOWN:
            return None
        if agg.retry_count >= min(self._schedule.max_retries, MAX_UNKNOWN_RETRIES):
            return None

        adapter = self._factory.get_adapter(agg.biller_code)
        try:
            result = await adapter.query_status(
                agg.payment_reference,
                agg.biller_reference,
            )
        except Exception as exc:  # noqa: BLE001
            result = BillerPaymentResult(
                outcome=BillerOutcome.UNKNOWN,
                biller_code=agg.biller_code,
                payment_reference=agg.payment_reference,
                provider_reference=agg.biller_reference,
                error_code="RETRY_QUERY_ERROR",
                reason=f"Biller status query failed: {exc}",
                occurred_at=current,
            )

        # Record attempt count before applying result (retry_count <= 3).
        async with self._tx.atomic():
            loaded_for_update = await self._repo.get_by_reference(
                payment_reference, for_update=True
            )
            if loaded_for_update is None:
                return None
            current_agg = loaded_for_update.aggregate
            if current_agg.current_state is not PaymentStatus.UNKNOWN:
                return UnknownRetryOutcome(
                    payment_reference=payment_reference,
                    attempt_number=current_agg.retry_count,
                    provider_outcome=result.outcome,
                    final_state=current_agg.current_state,
                    exhausted=False,
                )

            attempt_num = current_agg.increment_retry(now=current)
            await self._repo.save_updates(current_agg)

        if result.outcome in (BillerOutcome.COMPLETED, BillerOutcome.FAILED):
            ack = await self._handler.apply_provider_result(result)
            final_state = (
                PaymentStatus(ack.payment_state)
                if ack.payment_state is not None
                else current_agg.current_state
            )
            return UnknownRetryOutcome(
                payment_reference=payment_reference,
                attempt_number=attempt_num,
                provider_outcome=result.outcome,
                final_state=final_state,
                exhausted=False,
            )

        # Still Unknown or Accepted: keep funds held! Never auto-refund Unknown.
        return UnknownRetryOutcome(
            payment_reference=payment_reference,
            attempt_number=attempt_num,
            provider_outcome=result.outcome,
            final_state=PaymentStatus.UNKNOWN,
            exhausted=attempt_num >= self._schedule.max_retries,
        )


PaymentHandlerFactory = Callable[..., PaymentResultPort]


class UnknownPaymentRetryRunner:
    """Background asyncio runner scheduling UnknownPaymentRetryWorker during app lifespan."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        biller_factory: BillerAdapterFactory,
        event_bus: InProcessEventBus,
        payment_service_factory: PaymentHandlerFactory | None = None,
        poll_interval_seconds: float = 30.0,
        schedule: RetrySchedule | None = None,
        batch_limit: int = 100,
    ) -> None:
        if poll_interval_seconds <= 0:
            raise ValueError("poll_interval_seconds must be positive.")
        self._session_factory = session_factory
        self._biller_factory = biller_factory
        self._event_bus = event_bus
        self._payment_service_factory = payment_service_factory
        self._poll_interval_seconds = poll_interval_seconds
        self._schedule = schedule or RetrySchedule()
        self._batch_limit = batch_limit
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    @property
    def is_running(self) -> bool:
        """Return True while the background retry polling task is active."""
        return self._task is not None and not self._task.done()

    def _build_handler(self, session: AsyncSession) -> PaymentResultPort:
        if self._payment_service_factory is not None:
            return self._payment_service_factory(
                session,
                biller_factory=self._biller_factory,
                event_bus=self._event_bus,
            )
        from app.modules.payments.router import build_payment_service

        return build_payment_service(
            session,
            biller_factory=self._biller_factory,
            event_bus=self._event_bus,
        )

    async def run_once(
        self,
        *,
        now: datetime | None = None,
    ) -> list[UnknownRetryOutcome]:
        """Poll for due Unknown payments and execute one retry pass using fresh DB sessions."""
        current = (now or datetime.now(UTC)).astimezone(UTC)
        async with self._session_factory() as read_session:
            read_repo = SqlAlchemyPaymentRepository(read_session)
            candidates = await read_repo.list_unknown_for_retry(
                max_retries=self._schedule.max_retries,
                limit=self._batch_limit,
            )
            due_references = [
                loaded.aggregate.payment_reference
                for loaded in candidates
                if self._schedule.is_due(
                    loaded.aggregate.updated_at,
                    loaded.aggregate.retry_count,
                    now=current,
                )
            ]

        outcomes: list[UnknownRetryOutcome] = []
        for payment_reference in due_references:
            async with self._session_factory() as session:
                repo = SqlAlchemyPaymentRepository(session)
                tx_manager = SqlAlchemyTransactionManager(session)
                handler = self._build_handler(session)
                worker = UnknownPaymentRetryWorker(
                    repository=repo,
                    biller_factory=self._biller_factory,
                    payment_handler=handler,
                    tx_manager=tx_manager,
                    schedule=self._schedule,
                )
                outcome = await worker.retry_payment(payment_reference, now=current)
                if session.in_transaction():
                    await session.commit()
                if outcome is not None:
                    outcomes.append(outcome)
        return outcomes

    async def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self._poll_interval_seconds,
                )
                break
            except TimeoutError:
                pass
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("UnknownPaymentRetryRunner tick failed.")

    def start(self) -> None:
        """Start the periodic retry polling task on the running asyncio loop."""
        if self.is_running:
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(
            self._poll_loop(),
            name="unknown-payment-retry-runner",
        )

    async def stop(self) -> None:
        """Signal the background retry polling task to stop and await clean shutdown."""
        self._stop_event.set()
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None
