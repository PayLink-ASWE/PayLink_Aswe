# ADR-001: Hexagonal Modular Monolith

**Status:** Accepted (Implemented in Phase 2)  
**Date:** 2026-12-15  
**Owner:** P2 (Payment Core, Orchestration & Architecture Lead)  
**Related Requirements:** FR-1 .. FR-28, NFR-1 .. NFR-6, Brief §3.1, §3.4

---

## 1. Context

PayLink is a utility bill-payment and digital wallet backend built with Python 3.12, FastAPI, SQLAlchemy 2.x (async), PostgreSQL 16, and Alembic. The platform must enforce strict financial safety (double-entry ledger, two-phase payment holds, deterministic 8-state payment lifecycle), isolate heterogeneous external biller protocols (ElectroCo REST/JSON, AquaCo SOAP/XML, TopUpNet Async REST + webhook callbacks, optional NetCo batch CSV), and remain straightforward to deploy and test as a single FastAPI application while allowing future extraction of Notifications and Reconciliation.

---

## 2. Decision

1. **Hexagonal Architecture (Ports & Adapters) inside a Modular Monolith:**
   - Each business capability lives in its own package under `app/modules/` with strict ownership boundaries:
     - **P1:** `accounts`, `wallet`, `fraud`, plus core `config.py`, `database.py`, `money.py`.
     - **P2:** `payments`, plus core `errors.py` and `security.py` (JWT + RBAC).
     - **P3:** `catalog`, `fees`, `biller_integration`, `support` (FR-20 search router).
     - **P4:** `notifications`, `reconciliation`, `audit`, plus `core/event_bus.py` and CI/Docker infrastructure.
2. **Ports and Protocols at Module Boundaries:**
   - Cross-module dependencies target `@runtime_checkable` `typing.Protocol` interfaces (`WalletPort`, `AccountsPort`, `FraudPort`, `CatalogQueryPort`, `FeePort`, `BillerPort`, `PaymentCommandPort`, `PaymentQueryPort`, `PaymentResultPort`, `AuditPort`) using immutable frozen dataclasses and `Money` (`Decimal`, never `float`).
   - Driving adapters (FastAPI routers in `*/router.py` and `callbacks_router.py`, plus `UnknownPaymentRetryRunner` in `app/modules/payments/retry.py`) call inbound application services.
   - Driven adapters (`SqlAlchemy*Repository`, `InMemory*Repository`, `ElectroCoAdapter`, `AquaCoAdapter`, `TopUpNetAdapter`, `FakeSmsProvider`, `FakePushProvider`) implement outbound ports without leaking ORM models or HTTP/XML payloads into domain logic.
3. **Five Core Design Patterns Applied:**
   - **State Pattern:** `app/modules/payments/states.py` (`PaymentState` hierarchy enforcing exactly 8 states and 9 transitions; `Unknown` never permits direct `refund()`).
   - **Strategy Pattern:** `app/modules/fees/strategies.py` (`FixedFeeStrategy`, `PercentageFeeStrategy`, `TieredFeeStrategy`, `PromotionFeeStrategy`).
   - **Adapter Pattern:** `app/modules/biller_integration/adapters/` + `BillerAdapterFactory`.
   - **Observer Pattern:** `app/core/event_bus.py` (`InProcessEventBus`) + `app/modules/notifications/consumer.py` (`NotificationConsumer`).
   - **Chain of Responsibility:** `app/modules/fraud/chain.py` + `app/modules/fraud/rules.py`.

---

## 3. Alternatives Considered

| Option | Pros | Cons | Decision |
|---|---|---|---|
| **Hexagonal Modular Monolith (Adopted)** | Pure domain logic testable without DB/network; biller changes isolated to adapters (NFR-4); clean single-process ACID transactions and deployment. | Requires discipline around port contracts and lazy imports at boundaries. | **Accepted** |
| **Traditional Layered 3-Tier Monolith** | Fewer initial interface files. | Couples payment orchestration to SQLAlchemy models and biller-specific protocol branches. | **Rejected** |
| **Immediate Microservices Split** | Independent process scaling per module. | Distributed transactions across wallet holds and payments introduce saga complexity without operational benefit at current scale. | **Rejected** (deferred; see ADR-004) |

---

## 4. Consequences

- Core domain modules (`app/modules/payments/domain.py`, `states.py`, `idempotency.py`, `retry.py`) execute deterministically in unit tests and hard-case tests (`test_hc1.py`, `test_hc2.py`) without requiring live billers or PostgreSQL, while still wiring cleanly to SQLAlchemy repositories and FastAPI in `app/main.py`.
- Adding a new biller requires implementing `BillerPort` and registering the adapter in `BillerAdapterFactory` (`app/modules/payments/router.py`) without altering payment lifecycle orchestration.
