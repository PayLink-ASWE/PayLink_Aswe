# PayLink Architecture & Technical Decisions

**Document Type:** System Architecture Design & Technical Decisions (Phase 1 Deliverable)  
**Author / Role:** Person 2 (P2 – Architecture Lead, Core Domain)  
**Date:** November 2026  
**Status:** **Approved by Team**  

---

## 1. Executive Summary

This document establishes the official architectural baseline, approved technology stack, core design patterns, and module boundaries for the **PayLink Utility Bill-Payment & Digital Wallet Backend**. 

Following technical review and consensus, the team has formally approved:
- **Runtime & Web Framework:** Python 3.12 with FastAPI.
- **Persistence Engine:** PostgreSQL as the agreed relational database engine (the current Docker development environment uses `postgres:16-alpine` as configured in [`../docker-compose.yml`](../docker-compose.yml)).
- **Architectural Style:** Hexagonal Architecture (Ports & Adapters) implemented as a Modular Monolith.
- **Domain Structure:** The six mandatory Core Modules defined in Section 3.1 of the Student Brief, with supporting modules maintained strictly separate.
- **Design Pattern Adoption:** Exactly five design patterns (State, Strategy, Adapter, Observer, Chain of Responsibility) applied for genuine architectural requirements.
- **Visual Design Standard:** Mermaid format for all architectural diagrams, stored inside the [`./`](./) (`design/`) directory.

All specifications, payment lifecycle states, numerical boundaries, and business rules documented herein adhere strictly to the **PayLink Student Brief** ([`../PayLink Year Work Project - Student Brief.pdf`](../PayLink%20Year%20Work%20Project%20-%20Student%20Brief.pdf)) and the Phase 1 team agreement ([`../PayLink_Phase1_Team_Distribution (1).md`](../PayLink_Phase1_Team_Distribution%20(1).md)).

---

## 2. Technical Decisions & Stack Evaluation

> [!NOTE]
> **Status: Approved by Team**  
> The following technical choices have been formally evaluated against alternative stacks and adopted as the locked architectural baseline for Phase 1 and Phase 2.

### 2.1 Programming Language & Web Framework

The assignment brief (Section 3.4) permits four runtime ecosystems: Java Spring Boot, .NET, Node.js NestJS, or Python FastAPI.

| Option | Pros | Cons | Final Decision |
|---|---|---|---|
| **Python 3.12 with FastAPI** *(Adopted)* | - **Working Foundation:** Person 4 already provisioned [`../Dockerfile`](../Dockerfile), [`../docker-compose.yml`](../docker-compose.yml), [`../requirements.txt`](../requirements.txt), and [`../.github/workflows/ci.yml`](../.github/workflows/ci.yml) using Python 3.12 and FastAPI.<br>- **High-Throughput Concurrency:** Asynchronous native event loop (`asyncio`) is well-suited to satisfy **NFR-2** (100 payments/sec sustained against mock billers).<br>- **Exact Monetary Arithmetic:** Full native integration with `decimal.Decimal` and Pydantic v2 prevents floating-point inaccuracies.<br>- **Automated API Documentation:** Built-in Swagger/OpenAPI interactive schema generator directly satisfies the requirement for 20+ documented REST endpoints. | Dynamic typing requires strict enforcement of static type checks via Ruff and MyPy. | **APPROVED BY TEAM** |
| **Java 21 with Spring Boot 3** | Enterprise banking standard, compile-time typing, declarative transaction demarcation (`@Transactional`). | Heavyweight boilerplate; requires completely replacing Person 4's working DevOps configuration; larger memory footprint and slower container cold start. | **REJECTED** |
| **C# with .NET 8 (ASP.NET Core)** | High raw runtime throughput, built-in dependency injection, robust type safety. | Incompatible with current repository setup; requires rewriting Docker and GitHub Actions configurations; varied team experience. | **REJECTED** |
| **Node.js (TypeScript) with NestJS** | Native modular organization resembling the domain modules, popular web ecosystem. | Distributed transaction handling across wallet ledgers requires manual orchestration; requires rewriting DevOps baseline. | **REJECTED** |

**Team Decision:** **Python 3.12 with FastAPI**, utilizing Uvicorn as the ASGI web server, Pydantic v2 for domain validation, and SQLAlchemy 2.0 (asyncio) / Alembic for schema migrations and data access.

---

### 2.2 Relational Database Choice

Section 3.4 of the Student Brief mandates a relational database with at least 10 tables and version-controlled schema migrations stored in the repository.

| Option | Pros | Cons | Final Decision |
|---|---|---|---|
| **PostgreSQL** *(Adopted)* | - **Agreed Database Engine:** Standard open-source relational database providing full ACID transactions.<br>- **Docker Baseline:** Current container environment uses image `postgres:16-alpine` in [`../docker-compose.yml`](../docker-compose.yml) (note: this image tag is the current local setup, whereas PostgreSQL itself is the agreed database decision).<br>- **ACID & Concurrency Safety:** Native row-level pessimistic locking (`SELECT ... FOR UPDATE`) is essential to guarantee **NFR-1** (0 double charges and 0 negative balances under concurrency).<br>- **Exact Monetary Precision:** Native support for `NUMERIC(12,2)` as mandated by Brief Section 2.6.<br>- **Flexible Schema Capabilities:** Native `JSONB` support allows dynamic `required_fields_spec` schemas for disparate biller services without schema churn. | Requires connection pool tuning under heavy parallel load tests. | **APPROVED BY TEAM** |
| **MySQL 8.0** | Relational ACID standard, widely taught. | Not configured in existing repository; less flexible JSON indexing and constraint versatility compared to PostgreSQL. | **REJECTED** |

**Team Decision:** **PostgreSQL** is the approved database choice, with database migrations managed through Alembic and versioned in the repository. The container image `postgres:16-alpine` reflects the current Docker configuration.

---

### 2.3 Architectural Pattern: Hexagonal (Ports & Adapters) Modular Monolith

Section 3.4 of the brief specifies:
> *"Design a layered or hexagonal modular monolith in Phase 1 and build it first in Phase 2; then evolve at least Notifications and Reconciliation to an event-driven or service-based style, with an architecture decision record explaining the choice and the alternatives."*

| Architectural Style | Evaluation Criteria | Final Decision |
|---|---|---|
| **Hexagonal Modular Monolith (Ports & Adapters)** *(Adopted)* | - **Domain Decoupling:** Core financial logic (`Wallet`, `Payment`, `LedgerEntry`, `FeeStrategy`) has zero dependencies on web frameworks or database drivers.<br>- **Modifiability (NFR-4):** Adding a new biller or applying external contract updates (e.g., ElectroCo v2 change request) touches *only* its specific adapter, leaving core domain logic untouched.<br>- **Testability (NFR-6):** Core domain rules can be thoroughly tested using in-memory port stubs without running database or mock server containers.<br>- **Phase 2 Evolution:** Outbound notification and reconciliation ports can seamlessly transition to message brokers (e.g., RabbitMQ or Redis) without changing domain code. | **APPROVED BY TEAM** |
| **Traditional Layered (3-Tier) Monolith** | Simpler initial scaffolding (Controllers $\rightarrow$ Services $\rightarrow$ Repositories), but domain logic frequently couples to persistence models, and biller protocol branching pollutes core service logic. | **REJECTED** |

**Team Decision:** **Hexagonal Modular Monolith**, organized into distinct module packages with clearly defined public ports.

```
+---------------------------------------------------------------------------------------------------------+
|                                      PAYLINK MODULAR MONOLITH                                           |
|                                                                                                         |
|   +------------------------------- DRIVING ADAPTERS (INBOUND) --------------------------------------+   |
|   |  - Customer Mobile REST API (FastAPI)             - Agent POS Terminal REST API                 |   |
|   |  - Admin / Support Backoffice API                 - TopUpNet Webhook Callback Handler           |   |
|   +-------------------------------------------------------------------------------------------------+   |
|                                         | (Inbound Ports / Use Cases)                                   |
|                                         v                                                               |
|   +--------------------------------- SIX CORE MODULES (MANDATORY) ----------------------------------+   |
|   |                                                                                                 |   |
|   |   [accounts_wallet]               [biller_catalog]                [payment_processing]          |   |
|   |   - Customers, Agents & Wallets   - Biller & Service Registry     - Lifecycle State Machine     |   |
|   |   - Double-Entry Ledger           - Required Fields Specification - Idempotency & Two-Phase Hold|   |
|   |                                                                                                 |   |
|   |   [biller_integration]            [fees_commissions]              [notifications]               |   |
|   |   - Pluggable Biller Adapters     - Fee Strategy Models           - Event-Driven Observer       |   |
|   |   - Timeout, Retry & Webhooks     - Agent Commission (40%)        - SMS, Push & Retries (max 3) |   |
|   +-------------------------------------------------------------------------------------------------+   |
|                                         |                      |                                        |
|                                         | (Delegates To)       | (Outbound Ports)                       |
|                                         v                      v                                        |
|   +--------------------------------- SUPPORTING MODULES --------------------------------------------+   |
|   |   [fraud_checks]                                  [reconciliation]                              |   |
|   |   - Velocity Limiting (>5 in 60s -> 10m block)    - Nightly Settlement Batch File Parsing       |   |
|   |   - Single & Daily Tiered Limits (Chain of Resp.) - Discrepancy Reporting & Stuck Holds Audit   |   |
|   +-------------------------------------------------------------------------------------------------+   |
|                                         |                                                               |
|                                         v (Driven Outbound Ports)                                       |
|   +------------------------------- DRIVEN ADAPTERS (OUTBOUND) --------------------------------------+   |
|   |  - PostgreSQL Database Adapter (SQLAlchemy async + Alembic migrations)                          |   |
|   |  - External Biller Gateways: ElectroCo (REST), AquaCo (SOAP), TopUpNet (Async), NetCo (CSV)     |   |
|   |  - External Notification Gateways: SMS Provider (Mock/Twilio), Push Gateway (Mock/FCM)         |   |
|   +-------------------------------------------------------------------------------------------------+   |
+---------------------------------------------------------------------------------------------------------+
```

---

## 3. Module Boundaries & Responsibilities

In strict accordance with **Section 3.1 of the Student Brief**, the platform implements exactly the **six mandatory Core Modules**. Any supplementary functionality from the brief's "extra" module list is clearly categorized as Supporting Modules and maintained separate from the mandatory core.

```
paylink/
└── src/
    ├── accounts_wallet/       # Core Module 1: Customers, Agents, Wallets, Ledger
    ├── biller_catalog/        # Core Module 2: Biller Registry, Services, Fields
    ├── payment_processing/    # Core Module 3: Payment Lifecycle, Two-Phase Holds
    ├── biller_integration/    # Core Module 4: Pluggable Biller Adapters & Protocols
    ├── fees_commissions/      # Core Module 5: Fee Calculation Strategies & Commissions
    ├── notifications/         # Core Module 6: SMS/Push Multi-Channel Dispatch
    │
    ├── fraud_checks/          # Supporting Module A: Velocity Rules, Limits, Account Blocks
    └── reconciliation/        # Supporting Module B: Nightly Settlement File Reconciliation
```

### 3.1 The Six Core Modules (Mandatory, Student Brief Section 3.1)

#### 1. accounts_wallet (`src/accounts_wallet/`)
- **Responsibility:** Customers, agents, verification levels, wallets, ledger entries, holds, top-ups, refunds.
- **Key Invariants:**
  - Balances are strictly derived from immutable `LedgerEntry` records (Brief Section 2.3 & FR-5). Available balance and held balance are never directly overwritten.
  - Zero negative balances permitted under any concurrency scenario (NFR-1).
  - Two verification tiers enforced: Basic (5,000.00 EGP/day) and Verified (30,000.00 EGP/day) (Brief Section 2.6).

#### 2. biller_catalog (`src/biller_catalog/`)
- **Responsibility:** Billers, services, required input fields (meter number, phone number), min and max amounts, active or disabled.
- **Key Invariants:**
  - Supports catalog maintenance (add, edit, disable) without application redeployment (FR-6).
  - Validates service-specific input constraints (regex, data types) prior to dispatch.
  - Enforces platform single payment bounds: minimum 5.00 EGP, maximum 10,000.00 EGP (Brief Section 2.6).

#### 3. payment_processing (`src/payment_processing/`)
- **Responsibility:** Payment life cycle, idempotency, orchestration of the steps in Section 2.2.
- **Key Invariants:**
  - Implements the deterministic **State Pattern** machine permitting strictly the 9 transitions in Brief Section 2.5.
  - Enforces two-phase financial safety: funds held before external biller call, released on biller refusal (FR-12).
  - Provides strict idempotency: duplicate requests with identical `Idempotency-Key` return original results without duplicate charges (FR-10, Hard Case 1).

#### 4. biller_integration (`src/biller_integration/`)
- **Responsibility:** One adapter per biller that hides its protocol; timeout, retry and callback handling.
- **Key Invariants:**
  - Supports four distinct protocols: REST/JSON (ElectroCo), SOAP-style XML (AquaCo), Asynchronous REST with Webhook (TopUpNet), and Daily Batch CSV (NetCo) (Brief Section 2.4).
  - Enforces strict 10-second timeout on live billers, transitioning payments to `Unknown` (Brief Section 2.6).
  - Schedules progressive re-queries for `Unknown` payments at 1, 5, and 15 minutes (Brief Section 2.6).
  - Idempotently handles asynchronous callbacks from TopUpNet, safely ignoring duplicate callbacks (FR-14, Hard Case 6).

#### 5. fees_commissions (`src/fees_commissions/`)
- **Responsibility:** Fee calculation (fixed, percentage, tiered, promotion) and agent commission.
- **Key Invariants:**
  - Implements the **Strategy Pattern** for fee models:
    - Fixed 2.50 EGP for Electricity and Water.
    - 1.5% with minimum 1.00 EGP for Mobile Top-Up.
    - Tiered: 2.00 EGP up to 200.00 EGP; 4.00 EGP above 200.00 EGP for Internet.
    - Promotional fee waiver: 0.00 EGP for designated biller during active promotion window (Brief Section 2.6).
  - Automatically calculates agent commission: exactly 40% of the service fee credited upon payment completion (Brief Section 2.6).

#### 6. notifications (`src/notifications/`)
- **Responsibility:** SMS, email and push messages with retry; message templates.
- **Key Invariants:**
  - Dispatches immediate payment receipts and failure notices via SMS and push (FR-22).
  - Implements 3-retry resilience before permanently flagging notifications as `undelivered` (Brief Section 2.6, Hard Case 5).
  - Decoupled from payment completion: notification gateway outages never abort completed payments.

---

### 3.2 Supporting Modules (Brief Section 3.1 Extra Modules)

These modules represent supporting capabilities designated as "extra" in Section 3.1 of the brief. They are decoupled from the six Core Modules:

#### Supporting Module A: fraud_checks (`src/fraud_checks/`)
- **Responsibility:** Daily limit, velocity, and blocked-account checks as a chain of rules.
- **Key Invariants:**
  - Implements the **Chain of Responsibility Pattern**.
  - Enforces the Velocity Rule: more than 5 payments in 60 seconds triggers an automatic 10-minute account block (Brief Section 2.6).
  - Validates accumulated daily transaction volume against customer verification limits.

#### Supporting Module B: reconciliation (`src/reconciliation/`)
- **Responsibility:** Nightly comparison with settlement files and a difference report.
- **Key Invariants:**
  - Parses daily biller settlement files and compares against internal payment records (Brief Section 2.2 Step 9).
  - Flags discrepancies for manual support review (Hard Case 7).
  - Resolves stubborn `Unknown` payments where live retries yielded no outcome.

---

## 4. Application of Approved Design Patterns

Section 3.4 of the Student Brief requires applying at least 5 design patterns for genuine architectural reasons. The team has approved ** five patterns**:

```
+-----------------------------------+-------------------------------+---------------------------------------------------+
| Approved Pattern                  | Application Area              | Genuine Technical Rationale                        |
+-----------------------------------+-------------------------------+---------------------------------------------------+
| 1. State Pattern                  | Payment Lifecycle             | Enforces the deterministic 8-state machine        |
|                                   | (`src/payment_processing/`)   | from Brief Section 2.5; prevents invalid skips.   |
| 2. Strategy Pattern               | Fee Calculation Engine        | Supports category fee rules (fixed, percentage,   |
|                                   | (`src/fees_commissions/`)     | tiered, promotional) without conditional nesting. |
| 3. Adapter Pattern                | Biller Integrations           | Unifies heterogeneous protocols (REST, SOAP,      |
|                                   | (`src/biller_integration/`)   | Async, CSV) behind a standard domain port.        |
| 4. Observer Pattern               | Event-Driven Notifications    | Decouples payment settlement from asynchronous    |
|                                   | (`src/notifications/`)        | SMS and Push receipt delivery.                    |
| 5. Chain of Responsibility        | Fraud & Pre-Payment Checks    | Executes modular validation pipeline (velocity,   |
|                                   | (`src/fraud_checks/`)         | daily limits, account status) sequentially.       |
+-----------------------------------+-------------------------------+---------------------------------------------------+
```

---

## 5. Payment Lifecycle State Machine Alignment

The state machine design is documented visually in Mermaid format in [`state-payment.md`](state-payment.md) (source: [`state-payment.puml`](state-payment.puml)) and adheres strictly to Section 2.5 of the Student Brief.

### The 9 Allowed Transitions:
1. `Initiated` $\rightarrow$ `FundsHeld` : Fraud checks pass and wallet has enough funds.
2. `Initiated` $\rightarrow$ `Rejected` : Fraud check fails or funds are insufficient.
3. `FundsHeld` $\rightarrow$ `SentToBiller` : Request sent to biller.
4. `SentToBiller` $\rightarrow$ `Completed` : Biller confirms.
5. `SentToBiller` $\rightarrow$ `Failed` : Biller refuses.
6. `SentToBiller` $\rightarrow$ `Unknown` : No answer within the timeout (>10s).
7. `Unknown` $\rightarrow$ `Completed` : Biller later confirms (callback, retry or settlement file).
8. `Unknown` $\rightarrow$ `Failed` : Biller later refuses, or reconciliation finds no payment.
9. `Failed` $\rightarrow$ `Refunded` : Hold released to the wallet.

### Terminal State Invariants:
- `Completed`, `Rejected`, and `Refunded` are **terminal states** (`--> [*]`).
- **Critical Financial Safety Invariant:** A payment in `Unknown` is **never refunded automatically**: money is only returned once the system is sure the biller did not receive it.

---

## 6. Consistency Across Design Artifacts

All architectural diagrams are stored in Mermaid format inside the existing [`./`](./) (`design/`) directory, ensuring visual rendering directly on GitHub:

| Requirement / Concept | Domain Class Diagram ([`class-diagram.md`](class-diagram.md)) | Payment State Diagram ([`state-payment.md`](state-payment.md)) | Database ER Diagram ([`ER-Diagram.md`](ER-Diagram.md), [`er-diagram.mmd`](er-diagram.mmd)) |
|---|---|---|---|
| **Derived Balances** | `Wallet.getAvailableBalance()`, `Wallet.getHeldBalance()` | Visualized in `FundsHeld` hold and `Refunded` release | `wallets` table has 0 mutable balance columns; computed from `ledger_entries` |
| **Double-Entry Ledger** | `LedgerEntry` with `BalanceType` (AVAILABLE, HELD) and `OperationType` | Triggered on hold reservation, settlement, and refund | `ledger_entries` table with matching columns |
| **Lifecycle States** | `PaymentState` interface with 8 concrete state classes | 8 discrete states with 9 valid transitions | `payments.current_state` and `payment_state_history` |
| **Biller Abstraction** | `BillerAdapter` interface and 4 concrete adapter classes | Decoupled behind adapter dispatch | `billers.protocol` and `biller_services` tables |
| **Fee Strategy** | `FeeStrategy` interface with 4 concrete implementations | Pre-calculated before hold reservation | `fee_rules` table with fixed, percentage, and tiered rates |
| **Agent Commissions** | `Agent` class with 40% commission calculation | Credited on transition to `Completed` | `agents.commission_rate` and `payments.agent_commission` |
| **Resilience & Retries** | `Notification` with `maxRetries = 3`; `Payment.retryCount` | `Unknown` state with 1, 5, 15 min retry notes | `notifications.retry_count` and `payments.retry_count` |

---

## 7. Action Items for Team Members

1. **Person 1 (Product & Requirements Lead):** Review the finalized user stories US-10 through US-16 in [`user-stories-p2.md`](user-stories-p2.md) and assemble them into [`../docs/requirements.md`](../docs/requirements.md) under Section 3.3 for final Phase 1 compilation. Verify alignment with the Mermaid ER diagram ([`ER-Diagram.md`](ER-Diagram.md)).
2. **Person 3 (Payment Flows & Interaction Lead):** Utilize the approved Mermaid diagrams ([`class-diagram.md`](class-diagram.md) and [`state-payment.md`](state-payment.md)) as the definitive structural and state reference when completing sequence diagrams (`seq-pay-bill` and `seq-refund-failed`).
3. **Person 4 (Quality & DevOps Lead):** Maintain the approved technology baseline (Python 3.12, FastAPI, PostgreSQL) in the CI pipeline ([`../.github/workflows/ci.yml`](../.github/workflows/ci.yml)) and container configuration ([`../Dockerfile`](../Dockerfile), [`../docker-compose.yml`](../docker-compose.yml)), ensuring clean execution of `docker compose up` and automated tests.
