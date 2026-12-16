# ADR-002: Module Communication & FR-27 Scope Decision

**Status:** Accepted (Implemented in Phase 2)  
**Date:** 2026-12-15  
**Owner:** P2 (Payment Core, Orchestration & Architecture Lead)  
**Related Requirements:** FR-8 .. FR-14, FR-20, FR-22, FR-25, FR-27, NFR-1 .. NFR-5

---

## 1. Context

PayLink modules interact across both request-time orchestration (`inquire_bill`, `pay_bill`, callbacks, support queries) and post-commit side effects (customer notifications, progressive retries for `Unknown` payments, nightly reconciliation). The system needs explicit rules for when modules communicate synchronously via typed ports versus asynchronously via domain events or background workers.

---

## 2. Decision

### 2.1 Synchronous Port Calls for Financial & Validation Flows
- `PaymentService` (`app/modules/payments/service.py`) coordinates bill inquiry and payment execution synchronously through typed ports:
  - `CatalogQueryPort` and `FeePort` for catalog validation and exact `Decimal` fee quotation.
  - `FraudPort` for pre-hold velocity, daily limit, and block-status screening.
  - `WalletPort` (`hold`, `settle`, `release`, `credit_commission`) sharing the request `AsyncSession` within short-lived `SqlAlchemyTransactionManager.atomic()` boundaries (never holding DB locks across external biller I/O; see ADR-003).
  - `BillerAdapterFactory` / `BillerPort` for external biller dispatch with a strict `biller_timeout_seconds` (10s default) guard.
  - `AuditPort` for compliance logging on payment transitions.
- Cross-module reads and callbacks likewise use ports:
  - Support payment search (`app/modules/support/router.py`) consumes `PaymentQueryPort`.
  - TopUpNet async callbacks (`app/modules/biller_integration/callbacks_router.py`) hand off verified, deduplicated results to `PaymentResultPort.apply_provider_result()`.
  - Reconciliation (`app/modules/reconciliation/service.py`) consumes `PaymentSource` (`list_payments`).

### 2.2 Asynchronous In-Process Events & Background Workers
- **Domain Event Bus (`app/core/event_bus.py`):**
  - `get_event_bus()` in `app/modules/payments/router.py` returns `get_shared_event_bus()`, matching `app/main.py`'s `lifespan` override (`app.dependency_overrides[get_event_bus] = get_shared_event_bus`).
  - `PaymentService` publishes `PaymentCompleted`, `PaymentFailed`, and `PaymentPending` **after** committing payment state transitions.
  - `NotificationConsumer` subscribes to `PaymentCompleted` and `PaymentFailed` and dispatches SMS/push notifications in background asyncio tasks (see ADR-004).
- **Unknown Payment Retry Runner (`app/modules/payments/retry.py`):**
  - `UnknownPaymentRetryRunner` is started and cleanly stopped in `app/main.py`'s `lifespan`, polling on a periodic interval and invoking `UnknownPaymentRetryWorker.retry_payment()` with fresh per-payment `AsyncSession`s according to `RetrySchedule` (`60s`, `300s`, `900s` — 1, 5, and 15 minutes).

### 2.3 FR-27 (`refund_requests`, MoSCoW: Could) Scope Decision
- **Schema Ready, Endpoints Deferred:** The `refund_requests` table (`RefundRequestModel` in `app/modules/payments/models.py` and `migrations/versions/0001_initial_schema.py`) is implemented and verified in ORM/migration tests.
- **Rationale:** FR-27 (`US-29`, priority `Could`) requires a compensatory `REFUND` ledger credit on an already `Completed` payment (distinct from the mandatory `Failed -> Refunded` automatic hold release via `WalletPort.release()`). Because P1's `WalletPort` (`app/modules/wallet/contracts.py`) intentionally exposes `hold`, `settle`, `release`, `top_up`, and `credit_commission` without a completed-payment `REFUND` ledger operation, FR-27 manual dispute endpoints are kept out of Phase 2 core delivery so P1's `WalletPort` and `ledger_entries` contract remain unmodified.

---

## 3. Consequences

- Every cross-module dependency is explicit, mockable, and verified against protocol conformance tests (`test_payment_contracts_and_ports.py`).
- No per-request isolated event buses exist: both `app/main.py` lifespan and `app/modules/payments/router.py:get_event_bus()` resolve to the shared `InProcessEventBus` singleton.
- `Unknown` payments are never auto-refunded; they are resolved solely through `UnknownPaymentRetryWorker` (1m/5m/15m), async callbacks (`apply_provider_result`), or reconciliation.
