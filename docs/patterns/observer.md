# Observer Pattern

## Pattern and why it is used here

`PaymentService` must trigger side effects (notify the customer) without knowing
anything about SMS/push delivery. The Observer pattern puts a subject between
them: the payment module publishes a domain event after it has committed its
state change, and the notification module subscribes to the events it cares
about. The publisher does not resolve recipients, does not call providers, and
does not own notification rows; the observer does not import payment internals or
change payment/wallet state.

This keeps provider I/O and retry delays out of the payment transaction and
gives one place (`app/core/event_bus.py`) where the wiring can be inspected or
replaced in tests. At the bus boundary delivery is **synchronous** — `publish`
calls handlers inline — but the application-wired notification handler schedules
its work on a background `asyncio.Task`, so provider retries do not delay the
payment HTTP response.

## Subject: `InProcessEventBus`

Defined in `app/core/event_bus.py`:

- `subscribe(event_type, handler)` registers a handler for one **exact** event
  type. Handlers are kept in subscription order. There is no subclass matching:
  subscribing to the `DomainEvent` base does not receive `PaymentCompleted`.
- `unsubscribe(event_type, handler)` removes previously registered handlers.
- `publish(event)` calls every handler registered for `type(event)`, in order.
  Each call is wrapped in `try/except Exception`; a failing handler appends a
  `DeadLetter(event, handler_name, error)` to `bus.dead_letters` and the next
  handler still runs. The exception is **not** re-raised to the publisher.
- `get_shared_event_bus()` lazily creates the process-wide singleton;
  `reset_shared_event_bus()` exists for tests. `InProcessEventBus()` is also
  constructed directly in unit tests.

`DeadLetter` is an in-memory dataclass in `app/core/event_bus.py`; there is no
durable dead-letter store.

## Shared bus and application wiring

`app/main.py` wires the observer in the FastAPI `lifespan`:

1. `bus = get_shared_event_bus()`.
2. `FakeSmsProvider()` and `FakePushProvider()` are passed to
   `NotificationWorker`.
3. `NotificationConsumer(worker, session_factory=get_session_factory(),
   accounts_port_factory=_build_accounts_port)` is constructed and
   `consumer.register(bus)` subscribes it.
4. `fastapi_app.dependency_overrides[get_event_bus] = get_shared_event_bus`
   replaces the default `get_event_bus` from `app/modules/payments/router.py`.
   That default returns a fresh `InProcessEventBus()` per resolution, so without
   this override the payment service would publish to a private bus.
5. The bus, providers, worker and consumer are also stored on `app.state` for
   tests and introspection.
6. On shutdown the `finally` block awaits `consumer.drain()`, calls
   `consumer.unregister(bus)`, removes the dependency override, and disposes the
   engine.

## Events

All events are frozen dataclasses in `app/core/event_bus.py` and carry
references and amounts only — no phone numbers or other personal data.

| Event | Fields (beyond the base) |
|---|---|
| `PaymentCompleted` | `amount: Decimal`, positive and finite |
| `PaymentFailed` | `amount: Decimal` plus non-blank `failure_reason: str` |
| `PaymentPending` | `amount: Decimal`, positive and finite |

The base `DomainEvent` has `event_id`, `payment_ref`, `user_id`,
`occurred_at` (must be timezone-aware; normalised to UTC) and `version` (default
`1`). Its `event_type` property is the concrete class name.

## Who publishes

`PaymentService` in `app/modules/payments/service.py` builds the event in
`_emit_outcome_event` and calls `_publish_event`, which delegates to
`_event_bus.publish` (or returns immediately if no bus was injected):

- `COMPLETED` → `PaymentCompleted`
- `FAILED` and `REFUNDED` → `PaymentFailed` (the reason is passed as
  `failure_reason`)
- `SENT_TO_BILLER` and `UNKNOWN` → `PaymentPending`

Emission happens **after** the payment's `async with self._tx.atomic()` block
has committed, including the callback path (`_apply_provider_result_internal`)
and crash recovery (`release_stuck_funds_held`).

## Who observes

`NotificationConsumer` in `app/modules/notifications/consumer.py` subscribes
only to `PaymentCompleted` and `PaymentFailed`. Its `handle` method ignores any
other event type, so `PaymentPending` is deliberately ignored — no notification
row is created for it.

## Delivery flow

1. `handle(event)` checks the event type. With a session factory configured and
   a running event loop it creates a background task for `handle_async` and
   keeps a strong reference in `_background_tasks` so it cannot be garbage
   collected. Without a running loop it uses `asyncio.run`; without a session
   factory it uses the in-memory path (unit tests).
2. `handle_async` converts `event.user_id` to `int`, opens **its own**
   `AsyncSession` from the injected session factory, builds an `AccountsPort`
   with `accounts_port_factory`, and resolves the recipient through
   `await accounts_port.get_account_by_id(...)`. It never reads the `users`
   table itself. SMS target is `profile.phone_number`; push target is
   `profile.email` or `user:<id>` when the email is blank.
3. For each channel (`sms`, `push`) `_deliver_channel_persistent` opens another
   own session and calls `NotificationRepository.create_pending(...)` inside
   `async with create_session.begin()` (the caller owns that transaction).
   `max_retries` is taken from `NotificationWorker` (default `3`).
4. `NotificationWorker.process` (in `app/modules/notifications/worker.py`)
   selects the provider for the channel and calls `deliver_with_retry` from
   `app/modules/notifications/retry.py` via `asyncio.to_thread`. Total attempts
   are `1 + max_retries` — one initial send plus up to three retries (four
   attempts with the default). Only `ProviderError` counts as a delivery
   failure; other exceptions propagate to the consumer's handler. Success
   yields `NotificationStatus.SENT`, exhausted attempts yield
   `NotificationStatus.UNDELIVERED`.
5. `_best_effort_mark_result` opens one more own session and calls
   `NotificationRepository.mark_result(...)` with `SENT` or `UNDELIVERED`,
   `retry_count = max(0, attempts - 1)` and the last error. `mark_result` sets
   `sent_at` only for `SENT` and accepts only `PENDING`, `SENT` and
   `UNDELIVERED`.
6. `consumer.drain()` awaits all outstanding background tasks on shutdown from
   `app/main.py`, using `asyncio.gather(..., return_exceptions=True)`.

## Duplicate protection

Two layers:

- **Database:** `app/modules/notifications/models.py` declares
  `UniqueConstraint("event_id", "channel",
  name="uq_notifications_event_id_channel")`. `create_pending` in
  `app/modules/notifications/repository.py` pre-checks for the pair and wraps
  the insert in a savepoint, raising `NotificationAlreadyExistsError` instead of
  aborting the caller's transaction when a concurrent duplicate is detected.
  The consumer logs and skips that channel.
- **In memory:** `NotificationConsumer._processed_event_ids` is checked before
  delivery in the in-memory path, and the async path records the id after both
  channels have been handled. The async path does not check the set on entry, so
  if the same event is published again (including while its first background
  task is still running) the database unique constraint is the real guard.

The bus itself does **not** deduplicate: publishing the same object twice calls
each handler twice.

## Failure isolation

A notification failure never reaches the publisher and never changes a payment,
wallet or ledger:

- `InProcessEventBus.publish` captures handler exceptions as dead letters and
  does not re-raise.
- `NotificationConsumer` catches recipient-lookup, persistence and worker
  errors, logs them, and appends `ChannelFailure` entries to `consumer.failures`.
  One channel failing does not stop the other channel.
- A failed provider send yields an `UNDELIVERED` row after the retry budget; it
  does not alter the payment's `current_state` or its state history.

## Tests that prove it

- `tests/hard_cases/test_hc5.py` (HC-5): failing SMS still leaves the payment
  `Completed` and wallet identical to a no-notification baseline; an exploding
  handler leaves the payment `Completed` with `ChannelFailure` records and no
  dead letter; a repeated `PaymentCompleted` notifies once; a failed payment
  with both providers down still reaches `Refunded` with the hold released.
- `app/modules/notifications/tests/test_notification_observer_pg.py`: real
  PostgreSQL tests for the shared bus dependency override across two requests,
  two persisted `SENT` rows (`SMS`/`PUSH`), SMS-down/`UNDELIVERED` with the
  payment unchanged, duplicate-event dedupe (and `PaymentPending` producing no
  rows), and missing-recipient failures reaching no publisher.
- `app/modules/notifications/tests/test_event_bus.py`: event validation,
  type-limited ordered dispatch, dead letters, and no bus-level dedupe.
- `app/modules/notifications/tests/test_notification_consumer.py`: completed vs
  failed messages, `PaymentPending` ignored, dedupe, per-channel isolation and
  bus integration.
- `app/modules/notifications/tests/test_notification_retry.py`: `1 + retries`
  attempt counting, `SENT`/`UNDELIVERED` results, sleep rules and fake-provider
  failure behaviour.

## Extending the pattern

**Add a channel.** Update the `NotificationRequest.channel` literal in
`app/modules/notifications/events.py`, implement a provider under
`app/modules/notifications/providers/`, add the lowercase→stored-name mapping in
`normalize_channel` (`app/modules/notifications/repository.py`), extend the
`channel` CHECK constraint in `app/modules/notifications/models.py` (with a
migration), register the provider in `NotificationWorker`, and add the recipient
target in `NotificationConsumer.handle_async`. This is code and schema work,
not configuration only.

**Add a subscriber.** Implement a synchronous callable
`handler(event: DomainEvent) -> None`, call
`shared_bus.subscribe(ExactEventType, handler)` during wiring in `app/main.py`
(or right after startup), and call `unsubscribe` on shutdown. Subscribe to each
concrete event type you need — the bus matches exact types. Add your own
idempotency key: the bus delivers every publish to every subscriber.

## Limitations

- The bus is strictly **in-process and per-process**. Multiple workers or
  containers each have their own bus, consumer, dedupe set and dead-letter list;
  events do not cross process boundaries.
- There is **no outbox**. If the process dies after the database commit and
  before `publish`, the event is lost with no replay.
- There is **no broker** or durable queue: no cross-service fan-out, no
  persisted ordering, and dead letters disappear on restart.
- The application wires **fake** SMS and push providers (`FakeSmsProvider`,
  `FakePushProvider`); no real provider integration is implemented.
- `publish` is synchronous, so a slow handler delays the publisher, and bus
  dead letters are recorded but never retried by the bus.
- Outside the FastAPI lifespan, `get_event_bus` in
  `app/modules/payments/router.py` returns a new private bus, so subscribers on
  the shared bus will not see those events.
