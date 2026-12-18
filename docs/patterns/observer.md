# Observer Pattern — Domain Events & Customer Notifications

**Owner:** P4 (Audit, Notifications, Reconciliation & DevOps)
**Implementation:** [`app/core/event_bus.py`](../../app/core/event_bus.py), [`app/modules/notifications/`](../../app/modules/notifications/), [`app/main.py`](../../app/main.py), [`app/modules/payments/service.py`](../../app/modules/payments/service.py)
**Related Requirements:** FR-22, FR-23, US-24, US-25, HC-5, Brief §2.5–§2.6

---

## 1. Problem

`PaymentService` must trigger customer notifications on completed and failed payments without depending on SMS/push transport details, recipient profile lookups, or provider retry timing. Calling notification providers inside the payment transaction would couple payment commit latency and payment outcome guarantees to external messaging availability, violating HC-5 ("provider failure must not affect payment") and Student Brief §2.6 isolation rules.

The **Observer pattern** places an explicit subject (`InProcessEventBus` in `app/core/event_bus.py`) between the payment domain and notification delivery:

- `PaymentService` (Publisher) constructs an immutable domain event (`PaymentCompleted`, `PaymentFailed`, or `PaymentPending`) containing only references and amounts (no phone numbers or PII) and publishes it **after** its `atomic()` database transaction has committed.
- `NotificationConsumer` (Observer) subscribes only to `PaymentCompleted` and `PaymentFailed` (ignoring `PaymentPending`), resolves customer contact details via `AccountsPort.get_account_by_id`, persists per-channel notification attempts using its own isolated `AsyncSession`, retries transient provider failures up to 3 times before marking `UNDELIVERED`, and isolates every failure so SMS failure never blocks Push and never affects the payment or wallet.

---

## 2. Code before

### Stage A — Initial empty stubs (commit `fc50e45`, 2026-12-04, `Folders and files structure`)

Before any event bus or consumer existed, `app/core/event_bus.py`, `app/modules/notifications/consumer.py`, and `app/main.py` contained only owner placeholders and a bare `/health` route:

```python
# app/core/event_bus.py @ fc50e45
# Owner: P4 | domain event bus
```

```python
# app/modules/notifications/consumer.py @ fc50e45
# Owner: P4 | notifications consumer
```

```python
# app/main.py @ fc50e45
from fastapi import FastAPI

app = FastAPI()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
```

### Stage B — In-memory consumer with no database persistence or recipient lookup (commit `8c2d71c`, 2026-12-09, `feat(P4): implement audit notifications and reconciliation`)

In commit `8c2d71c`, `InProcessEventBus` had no `unsubscribe()` and no `get_shared_event_bus()`, and `NotificationConsumer` only tracked `_processed_event_ids` in memory and called the synchronous worker directly without `AccountsPort` or `NotificationRepository`:

```python
# app/modules/notifications/consumer.py @ 8c2d71c (before DB & shared-bus wiring)
class NotificationConsumer:
    """Turn completed or failed payment events into SMS and push requests."""

    def __init__(self, worker: NotificationWorker) -> None:
        self._worker = worker
        self.failures: list[ChannelFailure] = []
        self._processed_event_ids: set[str] = set()
```

### Stage C — Isolated per-request bus & unwired `app/main.py` (commits `8129c0c`, 2026-12-13 & `7b5e768`, 2026-12-15)

When P2 implemented `app/modules/payments/router.py` (`8129c0c`), `get_event_bus()` instantiated a fresh, unsubscribed `InProcessEventBus()` on every HTTP request, and `app/main.py` (`7b5e768`) had no `lifespan` registering `NotificationConsumer`:

```python
# app/modules/payments/router.py @ 8129c0c
def get_event_bus() -> InProcessEventBus:
    """Provide domain event bus for payment outcome notifications."""
    return InProcessEventBus()
```

```python
# app/main.py @ 7b5e768 (before FastAPI lifespan & dependency override)
app = FastAPI(title="PayLink API")
register_exception_handlers(app)
# ... routers included, no lifespan, no NotificationConsumer subscription
```

---

## 3. The AI prompt

> **Note on completeness:** The initial `2026-12-09` implementation prompt (commit `8c2d71c` introducing `InProcessEventBus`, `NotificationConsumer`, `NotificationWorker`, `deliver_with_retry`, and `FakeSmsProvider`/`FakePushProvider`), as well as the initial prompts that created `tests/hard_cases/test_hc5.py` (`30106c9`) and the initial `docs/patterns/observer.md` + `docs/adr/adr-004-event-evolution.md` (`fb6875f`), are **not recorded in the prompt log**. The recorded Phase 2 Observer prompts in [`docs/prompt-log.md`](../prompt-log.md) are quoted verbatim below.

### Review & Gap Discovery — `2026-12-13` (Author: `Yasmeen`, Stage: `Phase 2 — P4 Observer Pattern Review (Steps 1–5a)`)

> I want you to perform a complete review of **P4 (Observer Pattern)** in our PayLink project and give me a detailed report of everything that has been implemented so far. ... Review the entire project, especially all files related to P4, and inspect the Git history if necessary. ... **Step 2 – Notifications** ... **Step 4 – Event Bus** - Event bus implementation. - How events are published and subscribed to. - How the Observer Pattern is applied. - Which components communicate through events.

### Architectural Decisions Before Wiring — `2026-12-14` (Author: `Yasmeen`, Stage: `Phase 2 — Notifications Observer Decisions (Interrupted Run)`)

> Additional implementation decisions:
>
> 1. Prefer app-scoped shared Event Bus wiring through app.dependency_overrides[get_event_bus] in app/main.py, avoiding modifications to P2-owned payments/router.py.
>
> 2. Preserve the existing synchronous InProcessEventBus.publish() behavior for backward compatibility.
>
> 3. Implement an async-safe notification handoff. Never share the payment request's AsyncSession with background notification processing.
>
> 4. Use an independent AsyncSession created through the application's existing async_sessionmaker for notification persistence and AccountsPort recipient resolution.
>
> 5. Ensure consumer registration happens exactly once during application startup and that the consumer is properly cleaned up during application shutdown if necessary.
>
> 6. Handle database idempotency using the existing unique constraint uq_notifications_event_id_channel, not only an in-memory set.

### End-to-End Observer & Persistence Wiring — `2026-12-15` (Author: `Yasmeen`, Stage: `Phase 2 — Observer Pattern & Notification Persistence Wiring`)

> TASK (Step: wire the Observer pattern into the running app)
>
> Goal: events published by PaymentService must reach NotificationConsumer in the real app, and the notification results must be persisted. Today get_event_bus() in app/modules/payments/router.py returns a NEW empty InProcessEventBus per request, nothing subscribes at startup, and NotificationConsumer only dedupes in memory (it never calls NotificationRepository or resolves the recipient). ...
>
> IMPLEMENT
> 1. app/core/event_bus.py: add a process-wide shared bus provider (get_shared_event_bus) plus a way to reset it for tests. Do not change existing class behaviour.
> 2. app/main.py: use a FastAPI lifespan that (a) creates/uses the shared bus, (b) registers the NotificationConsumer handlers for PaymentCompleted and PaymentFailed (PaymentPending stays ignored), and (c) sets app.dependency_overrides[<payments router's get_event_bus>] = get_shared_event_bus. Do NOT edit app/modules/payments/*. Keep existing routers/mounts unchanged.
> 3. Persistence: the notification handler must use its OWN AsyncSession from the session factory (isolated from the request's transaction). For each channel (SMS, push): resolve the recipient via the accounts port, NotificationRepository.create_pending (treat NotificationAlreadyExistsError as "duplicate event, skip that channel"), deliver with the existing retry logic, then mark_result (SENT or UNDELIVERED with retry_count and last_error). The handler/consumer layer owns commit for its own session; repositories still only flush.
> 4. A notification failure must NEVER raise into the publisher or change the payment. Log failures and keep recording ChannelFailure entries.
> 5. If handlers run inside the request and retries sleep, the response would be delayed. In that case run delivery as a background task (keep a reference to the task so it is not garbage collected) and explain the choice.
> 6. Providers stay the fake SMS/push providers for now. No new dependencies. Do not edit app/core/config.py, requirements*.txt, Dockerfile, compose or CI.

### HC-5 / HC-7 Lazy-Import Isolation Fix — `2026-12-15` (Author: `Yasmeen`, Stage: `Phase 2 — Lazy Imports in HC-5 & HC-7 Tests`)

> Context: tests/hard_cases/test_hc5.py and tests/hard_cases/test_hc7.py import payment-module internals (e.g. app.modules.payments.service.PaymentService) at module level. Pytest imports every test module during collection, so these modules end up in sys.modules before app/modules/biller_integration/tests/test_topupnet_callbacks.py::test_p3_modules_have_no_dependency_on_payment_service_internals runs, and that P3 test then fails. ... Task: make the two files NOT import app.modules.payments.service (or any payments internals that pull it in) at import time. Move those imports inside the test functions / fixtures / helper functions that need them (lazy imports).

---

## 4. The AI answer

- **Initial implementation (`2026-12-09`, commit `8c2d71c`) & initial HC-5 creation (`2026-12-15`, commit `30106c9`):** *Not recorded in the prompt log.*
- **2026-12-13 (`Yasmeen`, Observer review):** Executed a read-only inspection verifying `InProcessEventBus`, `DomainEvent` subclasses, `FakeSmsProvider`/`FakePushProvider`, `deliver_with_retry`/`UNDELIVERED`, and `NotificationRepository`, while surfacing the core integration gaps: `NotificationConsumer`/`NotificationWorker` were in-memory only and disconnected from `NotificationRepository` and `AccountsPort`, and P2's payments router had per-request bus isolation (88 unit tests and ruff passed; 35 PG tests failed without local `POSTGRES_*` env vars).
- **2026-12-14 (`Yasmeen`, Observer decisions run):** Began inspecting notification events, consumer, worker, repository, and accounts contracts; interrupted during initial inspection before any edits.
- **2026-12-15 (`Yasmeen`, Observer & Persistence wiring):**
  - Added `InProcessEventBus.unsubscribe()`, `get_shared_event_bus()`, and `reset_shared_event_bus()` to `app/core/event_bus.py`.
  - Added the FastAPI `lifespan` in `app/main.py` subscribing `NotificationConsumer` to `PaymentCompleted` and `PaymentFailed` on the shared bus, overriding `app.dependency_overrides[get_event_bus] = get_shared_event_bus`, and draining background tasks + unregistering on shutdown.
  - Updated `NotificationConsumer` and `NotificationWorker` to schedule background `asyncio.Task` execution (stored in `_background_tasks`), execute sync retry sleeps inside `asyncio.to_thread`, resolve recipients via `AccountsPort.get_account_by_id`, and persist SMS/Push outcomes in independent `AsyncSession` transactions using `create_pending`/`mark_result` and `uq_notifications_event_id_channel`.
  - Added 5 PostgreSQL integration tests in `app/modules/notifications/tests/test_notification_observer_pg.py` (353 passed, 9 hard cases passed, single Alembic head `0004`, `alembic check` clean, `ruff check .` clean).
- **2026-12-15 (`Yasmeen`, Lazy imports in HC-5 & HC-7):** Moved all `app.modules.payments.*` imports inside test/helper functions using `if TYPE_CHECKING:` in `tests/hard_cases/test_hc5.py` and `tests/hard_cases/test_hc7.py` (348 passed including P3's import-isolation test, 9 hard cases passed, `ruff check .` clean).

---

## 5. Critique

| Date | Stage | Verdict in `docs/prompt-log.md` | Accepted, Fixed, or Rejected & Why |
|---|---|---|---|
| **2026-12-09** (`8c2d71c`) | Initial bus, worker, retry & providers | *Not recorded in the prompt log* | Initial unit components worked in isolation, as observed during the 2026-12-13 inspection (`Consumer` was in-memory only, lacking DB persistence, `AccountsPort` resolution, and app startup wiring). |
| **2026-12-13** | P4 Observer Pattern Review | **Accepted** | Read-only review accurately identified all disconnected seams (`get_event_bus()` creating per-request buses, missing DB persistence in `NotificationConsumer`, and missing recipient lookup) before writing integration code. |
| **2026-12-14** | Notifications Observer Decisions | **Incomplete** | Turn aborted during initial inspection with zero edits; carried forward cleanly into the 2026-12-15 run without duplicated code or conflicting wiring. |
| **2026-12-15** | Observer Pattern & Persistence Wiring | **Accepted** | **Accepted:** `app.dependency_overrides[get_event_bus]` in `app/main.py` avoided editing P2's `payments/*`; synchronous `InProcessEventBus.publish()` was kept while `NotificationConsumer.handle()` offloaded async DB/provider work to tracked background tasks so HTTP responses do not block on retries; isolated `AsyncSession` blocks prevented request transaction contamination. **Reported bug without cross-team edit:** flagged P2 `MissingGreenlet` separately instead of patching P2 code. **Subsequent P2 fix (`2026-12-16`, `24f8d05` / `docs/prompt-log.md` row 36):** P2 also updated `payments/router.py::get_event_bus` to return `get_shared_event_bus()` directly while `app/main.py` keeps the override as defense in depth. |
| **2026-12-15** | Lazy Imports in HC-5 & HC-7 | **Accepted** | **Fixed:** top-level `PaymentService` imports in `test_hc5.py` polluted `sys.modules` during pytest collection and broke P3's module-isolation test; moving them inside functions preserved all HC-5 assertions while restoring full suite pass. |

---

## 6. Final code

### 6.1 Subject (`InProcessEventBus`) and process-wide singleton (`app/core/event_bus.py`)

```python
class InProcessEventBus:
    """Synchronous event bus for exact event types, with dead letters."""

    def __init__(self) -> None:
        self._handlers: dict[
            type[DomainEvent],
            list[Callable[[DomainEvent], None]],
        ] = {}
        self.dead_letters: list[DeadLetter] = []

    def subscribe(
        self,
        event_type: type[DomainEvent],
        handler: Callable[[DomainEvent], None],
    ) -> None:
        """Register a handler for one exact event type."""
        self._handlers.setdefault(event_type, []).append(handler)

    def unsubscribe(
        self,
        event_type: type[DomainEvent],
        handler: Callable[[DomainEvent], None],
    ) -> None:
        """Remove a previously registered handler for one exact event type."""
        handlers = self._handlers.get(event_type)
        if not handlers:
            return
        self._handlers[event_type] = [h for h in handlers if h != handler]

    def publish(self, event: DomainEvent) -> None:
        """Publish synchronously to subscribed handlers in subscription order."""
        for handler in list(self._handlers.get(type(event), [])):
            try:
                handler(event)
            except Exception as exc:  # noqa: BLE001
                self.dead_letters.append(
                    DeadLetter(
                        event=event,
                        handler_name=_handler_name(handler),
                        error=str(exc),
                    )
                )


_shared_event_bus: InProcessEventBus | None = None


def get_shared_event_bus() -> InProcessEventBus:
    """Return the process-wide shared InProcessEventBus instance."""
    global _shared_event_bus
    if _shared_event_bus is None:
        _shared_event_bus = InProcessEventBus()
    return _shared_event_bus
```

### 6.2 Application lifespan & shared-bus wiring (`app/main.py`)

```python
@asynccontextmanager
async def lifespan(fastapi_app: FastAPI) -> AsyncIterator[None]:
    """Wire shared Observer event bus and drain background notification tasks."""
    bus = get_shared_event_bus()
    sms_provider = FakeSmsProvider()
    push_provider = FakePushProvider()
    worker = NotificationWorker(
        sms_provider=sms_provider,
        push_provider=push_provider,
    )
    session_factory = get_session_factory()
    consumer = NotificationConsumer(
        worker,
        session_factory=session_factory,
        accounts_port_factory=_build_accounts_port,
    )
    consumer.register(bus)
    fastapi_app.dependency_overrides[get_event_bus] = get_shared_event_bus
    # ...
    try:
        yield
    finally:
        await retry_runner.stop()
        await consumer.drain()
        consumer.unregister(bus)
        if fastapi_app.dependency_overrides.get(get_event_bus) is get_shared_event_bus:
            fastapi_app.dependency_overrides.pop(get_event_bus, None)
        await dispose_engine()
```

### 6.3 Publishing only after DB commit (`app/modules/payments/service.py`)

In `pay_bill` (L733), `_apply_provider_result_internal` (L1020-1027), and `release_stuck_funds_held` (L1087-1094), events are built and published **outside and after** the `async with self._tx.atomic():` transaction block commits:

```python
# app/modules/payments/service.py (after async with self._tx.atomic(): exits/commits)
        if event_to_emit is not None:
            emitted_agg, emitted_uid, emitted_reason = event_to_emit
            self._emit_outcome_event(
                emitted_agg,
                customer_user_id=emitted_uid,
                reason=emitted_reason,
                occurred_at=timestamp,
            )
```

### 6.4 Isolated-session `NotificationConsumer` & per-channel independence (`app/modules/notifications/consumer.py`)

`NotificationConsumer` subscribes only to `PaymentCompleted` and `PaymentFailed` (`register`), opens separate `AsyncSession` instances for recipient resolution (`lookup_session`), pending row insert (`create_session`), and result persistence (`update_session`), and loops independently across `"sms"` and `"push"` so SMS provider failure still dispatches Push:

```python
    def register(self, bus: InProcessEventBus) -> None:
        """Subscribe only to events that should produce notifications."""
        bus.subscribe(PaymentCompleted, self.handle)
        bus.subscribe(PaymentFailed, self.handle)

    async def handle_async(self, event: DomainEvent) -> None:
        # ...
        async with self._session_factory() as lookup_session:
            accounts_port = self._accounts_port_factory(lookup_session)
            profile = await accounts_port.get_account_by_id(numeric_user_id)

        message = _format_message(event)
        sms_recipient = profile.phone_number.strip()
        push_recipient = profile.email.strip() or f"user:{profile.user_id}"
        channel_targets: tuple[tuple[Literal["sms", "push"], str], ...] = (
            ("sms", sms_recipient),
            ("push", push_recipient),
        )

        for channel, recipient in channel_targets:
            await self._deliver_channel_persistent(
                event=event,
                user_id=profile.user_id,
                channel=channel,
                recipient=recipient,
                message=message,
            )

        self._processed_event_ids.add(event.event_id)
```

Inside `_deliver_channel_persistent`, `NotificationAlreadyExistsError` skips duplicate `(event_id, channel)` deliveries, `asyncio.to_thread(self._worker.process, request)` runs retries without blocking the event loop, and `_best_effort_mark_result` persists `SENT` or `UNDELIVERED` with `retry_count` and `last_error`.

### 6.5 Durable idempotency constraint & 3-retry exhaustion policy (`app/modules/notifications/models.py` & `retry.py`)

```python
# app/modules/notifications/models.py
class NotificationModel(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint(
            "event_id",
            "channel",
            name="uq_notifications_event_id_channel",
        ),
        CheckConstraint(
            "channel IN ('SMS', 'PUSH', 'EMAIL')",
            name="valid_notification_channel",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'SENT', 'FAILED', 'UNDELIVERED')",
            name="valid_notification_status",
        ),
        # ...
    )
```

```python
# app/modules/notifications/retry.py
def deliver_with_retry(
    provider: NotificationProvider,
    request: NotificationRequest,
    max_retries: int = 3,
    sleep: Callable[[int], None] = noop_sleep,
) -> DeliveryResult:
    """Deliver a notification with retries (1 initial + up to max_retries)."""
    total_attempts = 1 + max_retries
    last_error: str | None = None

    for attempt in range(1, total_attempts + 1):
        try:
            provider.send(request)
        except ProviderError as exc:
            last_error = str(exc)
            if attempt < total_attempts:
                sleep(attempt)
        else:
            return DeliveryResult(
                status=NotificationStatus.SENT,
                attempts=attempt,
                last_error=None,
            )

    return DeliveryResult(
        status=NotificationStatus.UNDELIVERED,
        attempts=total_attempts,
        last_error=last_error,
    )
```

---

## 7. Pattern to folder table

| Observer Pattern Role | File Path | Key Symbols |
|---|---|---|
| **Subject & Domain Events** | `app/core/event_bus.py` | `DomainEvent`, `PaymentCompleted`, `PaymentFailed`, `PaymentPending`, `DeadLetter`, `InProcessEventBus`, `get_shared_event_bus`, `reset_shared_event_bus` |
| **Application Wiring & DI Override** | `app/main.py` | `lifespan`, `_build_accounts_port`, `dependency_overrides[get_event_bus]` |
| **Publisher (Payment Lifecycle)** | `app/modules/payments/service.py` | `PaymentService._publish_event`, `PaymentService._emit_outcome_event` |
| **Router Shared-Bus Dependency** | `app/modules/payments/router.py` | `get_event_bus` |
| **Observer / Consumer** | `app/modules/notifications/consumer.py` | `NotificationConsumer`, `ChannelFailure`, `NotificationConsumer.handle`, `handle_async`, `drain` |
| **Delivery Worker & Policy** | `app/modules/notifications/worker.py` | `NotificationWorker`, `NotificationWorker.process` |
| **Retry Policy & Statuses** | `app/modules/notifications/retry.py` | `deliver_with_retry`, `DeliveryResult`, `NotificationStatus` (`PENDING`, `SENT`, `UNDELIVERED`) |
| **Channel Request DTO** | `app/modules/notifications/events.py` | `NotificationRequest` |
| **Provider Abstraction & Fakes** | `app/modules/notifications/providers/__init__.py`, `providers/sms.py`, `providers/push.py` | `NotificationProvider`, `ProviderError`, `FakeSmsProvider`, `FakePushProvider` |
| **ORM Model & Unique Constraint** | `app/modules/notifications/models.py` | `NotificationModel`, `uq_notifications_event_id_channel` |
| **Persistence & Savepoint Dedupe** | `app/modules/notifications/repository.py` | `NotificationRepository`, `NotificationRow`, `NotificationAlreadyExistsError`, `create_pending`, `mark_result` |
| **Recipient Contract** | `app/modules/accounts/contracts.py` | `AccountsPort.get_account_by_id` |

---

## 8. Tests that prove it

| File | Verified Test Functions | What They Verify |
|---|---|---|
| `tests/hard_cases/test_hc5.py` | `test_pay_bill_when_sms_provider_fails_then_payment_completes_and_push_sent`, `test_pay_bill_when_notification_handler_raises_unexpected_exception_then_payment_remains_completed`, `test_notification_consumer_when_same_completed_event_published_twice_then_sends_once`, `test_pay_bill_when_payment_fails_and_notification_delivery_fails_then_refund_state_and_wallet_are_unchanged` | **HC-5:** SMS failure leaves payment `Completed` and Push `SENT`; handler exception yields `ChannelFailure` without changing wallet/payment; duplicate event notifies once; failed payment with both providers down reaches `Refunded` and releases hold (`4` SMS + `4` Push attempts -> `UNDELIVERED`). |
| `app/modules/notifications/tests/test_notification_observer_pg.py` | `test_shared_event_bus_when_two_requests_run_then_same_bus_is_injected`, `test_payment_completed_when_published_through_app_then_persists_two_sent_notifications`, `test_payment_completed_when_sms_provider_down_then_sms_undelivered_push_sent_payment_unchanged`, `test_duplicate_event_id_when_published_twice_then_no_extra_rows_persisted`, `test_recipient_lookup_failure_when_user_missing_then_no_exception_to_publisher_and_logged` | Real PostgreSQL end-to-end Observer wiring: shared bus override across requests, two `SENT` rows (`SMS`/`PUSH`), SMS-down -> `UNDELIVERED` while Push `SENT` & payment unchanged, DB deduplication on `uq_notifications_event_id_channel` (and `PaymentPending` ignored), and missing-recipient isolation. |
| `app/modules/notifications/tests/test_event_bus.py` | `test_publish_when_handlers_subscribe_to_different_types_then_calls_only_matching_in_order`, `test_publish_when_handler_raises_then_later_handlers_run_and_one_dead_letter_is_recorded`, `test_publish_when_same_event_is_published_twice_then_handler_runs_twice` (plus event validation tests) | Exact-type ordered dispatch, `DeadLetter` capture without raising, UTC normalization, positive `Decimal` checks, and bus non-deduplication. |
| `app/modules/notifications/tests/test_notification_consumer.py` | `test_consumer_when_payment_completed_then_sends_one_sms_and_one_push_with_expected_message`, `test_consumer_when_payment_failed_then_message_includes_failure_reason`, `test_consumer_when_payment_pending_published_then_sends_nothing`, `test_consumer_when_same_event_id_is_published_twice_then_notifies_only_once`, `test_consumer_when_sms_is_undelivered_then_push_sent_and_no_failure_or_dead_letter`, `test_consumer_when_sms_worker_raises_then_push_processed_and_one_failure_recorded`, `test_consumer_when_event_republished_after_partial_crash_then_push_is_not_duplicated`, `test_consumer_when_bus_publishes_payment_completed_then_providers_receive_expected_requests` | Message formatting (`Completed` vs `Failed`), ignoring `PaymentPending`, duplicate protection, channel isolation, partial-crash replay, and bus integration. |
| `app/modules/notifications/tests/test_notification_retry.py` | `test_deliver_when_first_attempt_succeeds_then_returns_sent_without_sleep`, `test_deliver_when_two_initial_attempts_fail_then_returns_sent_after_three_attempts`, `test_deliver_when_all_attempts_fail_then_returns_undelivered_without_sleep_after_last_attempt`, `test_deliver_when_provider_always_fails_then_returns_normally_without_raising`, `test_deliver_when_max_retries_negative_then_raises_value_error_without_calling_provider`, `test_deliver_when_provider_raises_type_error_then_propagates_type_error`, `test_worker_when_sms_always_fails_then_push_still_returns_sent`, `test_worker_when_channel_unknown_then_raises_value_error` | `1 + max_retries` attempt cap, sleep timing, `ProviderError` vs programming exception handling, `SENT` vs `UNDELIVERED`, and worker channel routing. |
| `app/modules/notifications/tests/test_notification_repository_pg.py` | `test_create_pending_when_new_pair_then_persists_pending_row`, `test_create_pending_when_duplicate_pair_then_raises_and_session_usable`, `test_create_pending_when_same_event_on_other_channel_then_allowed`, `test_mark_result_when_sent_then_sets_sent_at`, `test_mark_result_when_undelivered_then_sets_retry_and_error_without_sent_at`, `test_mark_result_when_failed_status_then_raises_value_error`, `test_list_by_payment_when_rows_exist_then_returns_insertion_order` (plus validation & rollback tests) | Savepoint-safe `uq_notifications_event_id_channel` enforcement, allowed status transitions, `sent_at` handling, and flush-only transaction semantics. |

---

## 9. Extending the pattern

- **Add a channel:** Update the `NotificationRequest.channel` literal in `app/modules/notifications/events.py`, implement a `NotificationProvider` under `app/modules/notifications/providers/`, extend `normalize_channel` (`app/modules/notifications/repository.py`) and the `valid_notification_channel` constraint in `app/modules/notifications/models.py` (with an Alembic migration), register the provider in `NotificationWorker`, and add the recipient resolution branch in `NotificationConsumer.handle_async`.
- **Add a subscriber:** Implement a callable `handler(event: DomainEvent) -> None`, subscribe it to each concrete event class via `get_shared_event_bus().subscribe(ExactEventType, handler)` in `app/main.py` (`lifespan`), unsubscribe on shutdown, and add idempotency protection because the bus delivers every `publish()` to all subscribers.

---

## 10. Limitations

Consistent with [`docs/adr/adr-004-event-evolution.md`](../adr/adr-004-event-evolution.md):

- **In-process bus only:** `InProcessEventBus` operates strictly inside one Python worker process; multi-worker deployments (e.g., 4 Uvicorn workers in `docker-compose.yml`) do not share in-memory subscribers, `_processed_event_ids`, or `dead_letters` across worker processes.
- **No transactional outbox or external broker:** No `outbox_events` table, relay worker, or message broker exists in this repository. Events published after `atomic()` commits are lost with no replay if the process terminates between database commit and `publish()`.
- **Ephemeral error tracking & no dead-letter replay:** `bus.dead_letters` and `consumer.failures` live only in memory and are lost on restart; failed bus dispatches are never automatically retried.
- **Fake providers only:** `app/main.py` wires `FakeSmsProvider` and `FakePushProvider`; no production SMS or push gateway client is implemented.
- **Reconciliation is on demand only:** Settlement reconciliation runs only when triggered manually by an admin via `POST /admin/reconciliation-runs` (`ReconciliationService.run`), not as a continuous event-driven or scheduled missed-notification recovery loop.
