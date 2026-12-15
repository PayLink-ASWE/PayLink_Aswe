# ADR-004: Event Evolution

## Status

Accepted for the current delivery: the in-process Observer described in
`docs/patterns/observer.md` is what `app/main.py`, `app/core/event_bus.py` and
`app/modules/notifications/` implement. The evolution steps below are a plan,
not existing code.

## Context

`PaymentService` (`app/modules/payments/service.py`) commits a payment state
change and then needs to trigger customer notifications. Calling notification
providers inside the payment transaction would couple payment success to
provider availability and retry delays. The application currently runs as one
process and has no message-broker dependency.

The implemented design is a synchronous in-process subject (`InProcessEventBus`
in `app/core/event_bus.py`) with a process-wide singleton installed through the
FastAPI `lifespan` in `app/main.py`. `PaymentService` publishes
`PaymentCompleted`, `PaymentFailed` or `PaymentPending` after the commit;
`NotificationConsumer` subscribes to the first two, resolves recipients through
`AccountsPort.get_account_by_id`, persists rows with `NotificationRepository`,
and delivers through `NotificationWorker` using `FakeSmsProvider` and
`FakePushProvider`. Delivery runs in background tasks drained on shutdown.
Duplicate protection is a `UNIQUE(event_id, channel)` constraint plus an
in-memory set; handler errors become in-memory dead letters or `ChannelFailure`
records. HC-5 (`tests/hard_cases/test_hc5.py`) verifies that notification
failures do not change payment or wallet outcomes.

This design has known limits: events published after a commit are lost if the
process dies before `publish` runs, there is no durable queue, no cross-process
fan-out, no persisted dead letters, and no real SMS/push provider.

## Decision

**Keep the in-process observer for this delivery.** Do not add an outbox table,
a relay worker, a broker, or real providers now. The current code in
`app/core/event_bus.py`, `app/main.py`, `app/modules/payments/service.py` and
`app/modules/notifications/` stays as the single delivery path; tests continue
to exercise it through the real ASGI app (`test_notification_observer_pg.py`)
and through HC-5.

This is a scope decision, not a claim that the design is final. The evolution
path below is deliberately deferred.

## Consequences

Positive:

- No new infrastructure, dependency or schema is required for notification
  delivery; the payment transaction contains no provider I/O.
- Recipient lookup and notification writes use sessions owned by the consumer,
  separate from the payment session.
- Notification failures are isolated from the payment outcome and are directly
  testable (dead letters, `ChannelFailure`, `UNDELIVERED` rows).
- The bus and consumer are easy to replace in unit tests, and the real-Postgres
  test proves the lifespan/dependency-override wiring.

Negative:

- A crash between the payment commit and `publish` loses the event; there is no
  replay or reconciliation of missed events.
- Each worker process has its own bus, dedupe set and dead letters, so running
  more than one process breaks fan-out and per-process dedupe assumptions.
- Dead letters and failures are in-memory only and vanish on restart.
- SMS and push are fakes; production delivery would need real providers.

## Evolution path (not implemented)

1. **Outbox + relay (first step).** Write an outbox row **in the same database
   transaction** as the payment state change, then have a worker/relay read
   unpublished rows and publish them to the existing observer with retry and
   dedupe. This would fix events lost between commit and publish and give a
   durable queue that survives restarts. Consumers must remain idempotent
   because delivery becomes at-least-once; the existing
   `UNIQUE(event_id, channel)` constraint and consumer dedupe are the starting
   point. **No outbox table, relay or worker exists in this repository today.**
2. **Optional broker (later step).** After the outbox, the relay can publish to
   a real broker and independent services can subscribe. This would fix
   multi-worker fan-out and cross-service delivery. **There is no broker client,
   broker configuration or broker dependency in the current code.**
3. **Real providers (independent step).** Replace `FakeSmsProvider` and
   `FakePushProvider` in the `app/main.py` wiring with real channel providers;
   `NotificationWorker` and `NotificationRepository` already separate channel
   dispatch from persistence.

## Alternatives considered

- **Direct call from `PaymentService` to notification providers.** Rejected:
  it couples payment success to provider availability and retry timing, and
  would put notification concerns inside the payment module.
- **Poll the payments table for state changes.** Rejected: it infers events from
  state, couples notification code to P2's tables, and can miss intermediate
  transitions such as `SENT_TO_BILLER`/`UNKNOWN`.
- **Add a broker now.** Deferred: it adds operational and dependency cost that
  the current single-process delivery does not need, while still leaving the
  commit-to-publish gap unless an outbox is added first.
- **Add an outbox now.** Deferred: it needs a schema migration plus a reliable
  relay and idempotent consumers; the in-process observer is sufficient for
  this delivery and is fully covered by the current tests.
