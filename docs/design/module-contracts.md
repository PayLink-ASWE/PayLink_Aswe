
# Module Contracts — PayLink Phase 2

**Document Type:** Inter-Module Port Contracts & Schema Ownership  
**Owner (Core / Accounts / Wallet / Fraud):** P1  
**Status:** P1 Contracts Implemented (`wallet`, `accounts`, `fraud`)  

---

## 1. Boundary & Dependency Rules

1. Every cross-module call must go through a typed `Protocol` port (`contracts.py` / `port.py`), never by importing another module's repository or writing directly to another module's tables.
2. All monetary amounts use `app.core.money.Money` (or `Decimal` for rates such as `0.4000`); `float` is forbidden.
3. All async port methods are `async def` and accept/return immutable dataclasses (`@dataclass(frozen=True, slots=True)`).

---

## 2. P1 Implemented Contracts

### 2.1 `WalletPort` (`app/modules/wallet/contracts.py`)
Consumed by **P2 (Payment Orchestration)** and **P1 (Accounts Registration)**.

| Method | Signature | Purpose & Brief Ref |
|---|---|---|
| `create_wallet` | `(user_id: int, currency: str = "EGP") -> WalletSummary` | Provisions EGP wallet on customer/agent registration (FR-1) |
| `get_wallet_by_user_id` | `(user_id: int) -> WalletSummary` | Resolves `user_id` to `wallet_id` without cross-module DB queries |
| `get_balances` | `(wallet_id: int) -> WalletBalances` | Returns ledger-derived `available` and `held` `Money` (FR-3, FR-5) |
| `get_ledger_entries` | `(wallet_id: int, *, limit: int = 50, offset: int = 0) -> list[LedgerEntryRecord]` | Returns immutable ledger history for `GET /wallet/ledger` (FR-3) |
| `hold` | `(payment_ref: str, wallet_id: int, amount: Money, *, payment_id: int \| None = None) -> HoldResult` | Atomically reserves funds (`AVAILABLE -> HELD`) under `SELECT ... FOR UPDATE` (FR-12, HC-4) |
| `settle` | `(payment_ref: str, wallet_id: int, bill_amount: Money, service_fee: Money, *, payment_id: int \| None = None) -> SettleResult` | Converts held funds to final debit upon biller confirmation (FR-12) |
| `release` | `(payment_ref: str, wallet_id: int, amount: Money, reason: str, *, payment_id: int \| None = None) -> ReleaseResult` | Releases held funds back to `AVAILABLE` on `Failed -> Refunded` (never on `Unknown`) |
| `top_up` | `(wallet_id: int, amount: Money, reference_id: str, source: TopUpSource, *, agent_id: int \| None = None, description: str \| None = None) -> TopUpResult` | Credits `AVAILABLE` balance via `SIMULATED_CARD` or `AGENT_CASH` (FR-4) |
| `credit_commission` | `(payment_ref: str, agent_wallet_id: int, amount: Money, *, payment_id: int \| None = None) -> CommissionResult` | Credits 40% agent commission on `Completed` (FR-17) |

**Domain Exceptions:** `WalletNotFoundError`, `WalletInactiveError`, `InsufficientFundsError`, `HoldNotFoundError`, `DuplicateLedgerOperationError`.

---

### 2.2 `AccountsPort` (`app/modules/accounts/contracts.py`)
Consumed by **P1 (Wallet/Fraud)**, **P2 (Payments)**, and **P3 (Support/Admin)**.

| Method | Signature | Purpose & Brief Ref |
|---|---|---|
| `get_account_by_id` | `(user_id: int) -> AccountProfile` | Retrieves base user identity, role, status, and `blocked_until` |
| `get_account_by_phone` | `(phone_number: str) -> AccountProfile` | Retrieves user profile by normalized Egyptian mobile number |
| `get_account_by_email` | `(email: str) -> AccountProfile` | Retrieves user profile by normalized email address |
| `get_customer_profile` | `(customer_id: int) -> CustomerProfile` | Retrieves KYC `verification_level` and `daily_payment_limit` |
| `get_agent_profile` | `(agent_id: int) -> AgentProfile` | Retrieves POS `terminal_id` and `commission_rate` (0.4000) |
| `register_customer` | `(data: RegisterCustomerInput) -> CustomerProfile` | Registers `BASIC` customer (5,000.00 EGP limit) + EGP wallet (FR-1) |
| `register_agent` | `(data: RegisterAgentInput) -> AgentProfile` | Registers `AGENT` user + terminal + EGP wallet (FR-17) |
| `upgrade_to_verified` | `(customer_id: int, national_id: str) -> CustomerProfile` | Upgrades customer to `VERIFIED` (30,000.00 EGP limit) (FR-2) |
| `block_account` | `(user_id: int, reason: str, *, blocked_until: datetime \| None = None) -> AccountProfile` | Blocks account (manual support or 10-min velocity block) (FR-19, FR-21) |
| `unblock_account` | `(user_id: int, reason: str) -> AccountProfile` | Restores account to `ACTIVE` and clears `blocked_until` (FR-21) |
| `is_account_blocked` | `(user_id: int, *, at: datetime \| None = None) -> bool` | Evaluates current block status using injectable clock |

**Domain Exceptions:** `AccountNotFoundError`, `DuplicateAccountError`, `AccountBlockedError`, `VerificationError`.

---

### 2.3 `FraudPort` (`app/modules/fraud/contracts.py`)
Owned by **P1**, consumed by **P2 (Payment Orchestration)** before `WalletPort.hold()`.

- `async def check(self, context: FraudCheckContext) -> FraudCheckResult`
  - **Input (`FraudCheckContext`):** `customer_id`, `bill_amount: Money`, `service_fee: Money`, `total_amount: Money`, `biller_code`, `service_code`, `checked_at: datetime | None = None`.
  - **Output (`FraudCheckResult`):** `allowed: bool`, `reason: str | None`, `failed_rule: str | None`, `blocked_until: datetime | None`, `evaluations: tuple[RuleEvaluation, ...]`.

---

## 3. Signatures Requiring Team Agreement (P2 / P3 / P4)

1. **`WalletPort.settle` + `credit_commission` atomicity (P1 + P2):** Confirm whether P2 calls `settle(...)` and `credit_commission(...)` inside one shared DB transaction (`AsyncSession`) when `agent_id` is present, or whether `settle(...)` should accept optional `agent_wallet_id` + `commission_amount` directly.
2. **Wallet creation during registration (P1):** Confirm `AccountsPort.register_customer` calls `WalletPort.create_wallet(user_id)` inside the same registration transaction.
3. **`BillerPort` (P3), `FeePort` (P3), `AuditPort` (P4), and Domain Events (P2 + P4):** Pending implementation by their respective owners in `biller_integration/port.py`, `fees/contracts.py`, `audit/`, and `core/event_bus.py`.

---

## 4. 14-Table ORM Ownership Matrix (`docs/design/ER-Diagram.md` Baseline)

| Owner | Tables | ORM Module File |
|---|---|---|
| **P1** | `users`, `customers`, `agents` | `app/modules/accounts/models.py` |
| **P1** | `wallets`, `ledger_entries` | `app/modules/wallet/models.py` |
| **P3** | `billers`, `biller_services` | `app/modules/catalog/models.py` |
| **P3** | `fee_rules` | `app/modules/fees/models.py` |
| **P2** | `payments`, `payment_state_history`, `refund_requests` | `app/modules/payments/models.py` |
| **P4** | `notifications` | `app/modules/notifications/models.py` |
| **P4** | `settlement_records` | `app/modules/reconciliation/models.py` |
| **P4** | `audit_log` | `app/modules/audit/models.py` |

Central Alembic registry: `app/models/__init__.py` imports all 14 models into `app.core.database.Base.metadata`.

# Module Contracts

## AuditPort

Implemented by `app/modules/audit/contracts.py` (`AuditPort`, `AuditRecord`,
`ALLOWED_ACTOR_ROLES`) and `app/modules/audit/service.py` (`AuditService`,
`InMemoryAudit`, `validate_audit_input`). The audit module owns the audit log;
other modules call the port and never write to `audit_log` directly.

### Signature

```python
from typing import Protocol

@runtime_checkable
class AuditPort(Protocol):
    async def record(
        self,
        *,
        actor_id: int | None,
        actor_role: str,
        action: str,
        entity_name: str,
        entity_id: str,
        change_details: str | None = None,
        ip_address: str | None = None,
    ) -> AuditRecord: ...
```

`AuditRecord` is a frozen dataclass with `actor_id`, `actor_role`, `action`,
`entity_name`, `entity_id`, `change_details`, `ip_address` and `created_at`.
`created_at` is UTC and set by the implementation; callers do not pass it.
There is no `reason` or `metadata` argument and no synchronous `record`.

### Rules (from `app/modules/audit/service.py`)

- **Append-only.** `AuditPort` exposes only `record`; `AuditRepository`
  (`app/modules/audit/repository.py`) exposes `add`, `list_by_entity` and
  `count_by_action`. There is no update or delete operation; corrections are
  recorded as new entries.
- **Allowed roles.** `actor_role` must be one of `ALLOWED_ACTOR_ROLES` in
  `app/modules/audit/contracts.py`: `CUSTOMER`, `AGENT`, `ADMIN`, `SUPPORT`,
  `SYSTEM`.
- **Non-blank fields.** `action`, `entity_name` and `entity_id` must be
  non-blank strings.
- **`change_details` carries the "why".** `ADMIN` and `SUPPORT` records must
  supply non-blank `change_details` so the reason required by FR-25 is kept.
  Other roles may omit it (default `None`).
- **`ip_address` length.** If supplied, it must not exceed
  `MAX_IP_ADDRESS_LENGTH` (45 characters).
- Failures raise `AuditValidationError`, a `ValueError` subclass defined in
  `app/modules/audit/contracts.py`. Validation runs before `InMemoryAudit`
  appends or `AuditService` persists.
- **Repositories only flush.** `AuditRepository.add` inserts and calls
  `await session.flush()`; it never commits or rolls back. The caller owns the
  surrounding transaction (for example `async with session.begin()`).

### Usage

```python
from app.modules.audit.repository import AuditRepository
from app.modules.audit.service import AuditService

audit = AuditService(AuditRepository(session))

record = await audit.record(
    actor_id=42,
    actor_role="ADMIN",
    action="biller.created",
    entity_name="biller",
    entity_id="ELECTROCO",
    change_details="Approved after ticket TICKET-123 review",
    ip_address="127.0.0.1",
)
```

`InMemoryAudit` implements the same async `record` signature for tests.
`list_by_entity(entity_name, entity_id)` is available on `InMemoryAudit` and
`AuditRepository` (insertion order); it is not part of `AuditPort`.

---

## P3 Module Contracts & Boundaries (Catalog, Fees & Biller Integration)

**Owner:** Person 3 (P3)  
**Stage:** Day 1 — Contracts & Interfaces Finalization  
**Status:** Proposed for Team Review (Day 1 Baseline)  
**Related Modules:**
- `app/modules/biller_integration/` (`port.py`, `factory.py`, `callbacks_router.py`, `adapters/`, `mocks/`)
- `app/modules/catalog/` (`contracts.py`, `schemas.py`)
- `app/modules/fees/` (`contracts.py`)

---

### 1. P3 Module Responsibilities & Ownership Boundaries

P3 owns the catalog, fee quotation, external biller integration boundary, and associated inquiry/admin/support HTTP boundaries:

| Area | P3 Owns | Explicitly Outside P3 Ownership |
|---|---|---|
| **Biller Integration** | `BillerPort`, normalized provider DTOs, `BillerAdapterFactory`, ElectroCo / AquaCo / TopUpNet adapters & mock servers, ElectroCo v2 isolation, TopUpNet callback signature verification & event deduplication. | Payment lifecycle state transitions (`Initiated` $\to$ `FundsHeld` $\to$ `SentToBiller` $\to$ `Completed` / `Failed` / `Unknown` / `Rejected` / `Refunded`), idempotency keys, retry scheduling (1, 5, 15 min) — owned by **P2**. |
| **Biller Catalog** | `CatalogQueryPort`, catalog Pydantic schemas, Billers & Services CRUD, `required_fields_spec` input validation, active/disabled filtering, Customer Inquiry API orchestration. | Wallet balance checks, holds, ledger entries, and fraud rules — owned by **P1** (and Fraud chain with **P2**). |
| **Fees & Commissions** | `FeePort` quotation contract and the four fee strategies (Fixed, Percentage, Tiered, Promotion). | Crediting 40% agent commission to the agent's wallet ledger on completion — ledger writes owned by **P1**, orchestrated by **P2**. |
| **Admin / Support APIs** | Catalog & Biller Admin API boundaries (`FR-6`), Support payment search & history API boundary (`FR-20`). | Centralized append-only `AuditPort` service & database persistence — owned by **P4**; Payment read data & state history — owned by **P2**. |

**Cross-Module Isolation Rule:** P3 never accesses another module's SQLAlchemy models, repositories, or `PaymentService` internals directly. All cross-module interactions occur strictly through documented ports/protocols.

---

### 2. BillerPort Interface

**Location:** `app/modules/biller_integration/port.py`

`BillerPort` is a provider-independent `@runtime_checkable` `Protocol` implemented by every biller adapter (`ElectroCo`, `AquaCo`, `TopUpNet`, and optional `NetCo`). It contains zero references to ElectroCo JSON fields, AquaCo SOAP/XML envelopes, or TopUpNet-specific webhook schemas.

```python
@runtime_checkable
class BillerPort(Protocol):
    @property
    def biller_code(self) -> str: ...

    async def inquire(self, request: BillerInquiryRequest) -> BillerInquiryResult: ...

    async def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult: ...

    async def query_status(
        self,
        payment_reference: str,
        provider_reference: str | None = None,
    ) -> BillerPaymentResult: ...

    def parse_callback(
        self,
        raw_body: bytes,
        headers: Mapping[str, str],
    ) -> NormalizedCallbackEvent: ...
```

**Behavioral Rules:**
- **Async Network Boundary:** `inquire`, `pay`, and `query_status` are asynchronous (`async def`) to support non-blocking `httpx` I/O and the 10-second live biller timeout (`Brief §2.6`).
- **Normalized Outcomes (`BillerOutcome`):** Adapters map all provider-specific statuses and transport timeouts into exactly four normalized outcomes:
  - `accepted` — Async biller (e.g., TopUpNet) accepted the request for later callback; **not** final success (`US-16`, `US-17`).
  - `completed` — Provider confirmed bill settlement.
  - `failed` — Provider explicitly refused payment (must carry `reason` or `error_code`).
  - `unknown` — Timeout (>10s) or ambiguous transport response (`SentToBiller` $\to$ `Unknown`).
- **Callback Support:** Synchronous-only adapters (e.g., ElectroCo, AquaCo) raise `BillerCallbackUnsupportedError` if `parse_callback` is invoked.

---

### 3. DTO Definitions & Validation Rules

All P3 integration and catalog DTOs are defined with Pydantic v2 (`extra="forbid"`) and enforce strict monetary typing:
- **Exact EGP Decimal Enforcement:** Monetary fields (`bill_amount`, `service_fee`, `fee_amount`, `total_amount`, `min_amount`, `max_amount`, `amount`) accept `Decimal`, `int`, or numeric strings quantized to 2 decimal places (`DECIMAL(12,2)` in EGP), and **explicitly reject `float` and `bool`** with a `ValidationError`.
- **Non-Blank Identifiers:** `biller_code`, `service_code`, `payment_reference`, `customer_account_number`, `idempotency_key`, `event_id`, and administrative `reason` reject empty or whitespace-only strings.

#### Key Biller Integration DTOs (`app/modules/biller_integration/port.py`)
- `BillerInquiryRequest`: `biller_code`, `service_code`, `customer_account_number`, `extra_fields: dict[str, str]`
- `BillerInquiryResult` *(frozen)*: `biller_code`, `service_code`, `customer_account_number`, `bill_amount` (`>= 0.00`), `currency="EGP"`, `biller_reference`, `customer_name`, `is_payable`, `reason`
- `BillerPaymentRequest`: `payment_reference`, `biller_code`, `service_code`, `customer_account_number`, `bill_amount` (`> 0.00`), `currency="EGP"`, `idempotency_key`, `callback_url`
- `BillerPaymentResult` *(frozen)*: `outcome: BillerOutcome`, `biller_code`, `payment_reference`, `provider_reference`, `error_code`, `reason`, `amount`, `currency="EGP"`, `occurred_at` (UTC). Enforces that `FAILED` results provide `reason` or `error_code`.
- `NormalizedCallbackEvent` *(frozen)*: `event_id`, `biller_code`, `payment_reference`, `result: BillerPaymentResult` (validates `biller_code` and `payment_reference` match `result`).
- `ProviderResultAck` *(frozen)*: `payment_reference`, `accepted`, `duplicate`, `payment_state`.

#### Key Catalog & Inquiry DTOs (`app/modules/catalog/schemas.py`, `app/modules/catalog/contracts.py`)
- `RequiredFieldSpec`: `field_key`, `label`, `input_type`, `required`, `regex_pattern`, `helper_text`
- `BillerCreateRequest` / `BillerUpdateRequest` / `BillerResponse`: `biller_code`, `name`, `category`, `protocol` (`REST_JSON` | `SOAP_XML` | `REST_ASYNC` | `BATCH_CSV`), `status` (`ACTIVE` | `DISABLED`), `reason` (on mutations for `AuditPort`)
- `BillerServiceCreateRequest` / `BillerServiceUpdateRequest` / `BillerServiceResponse`: `service_code`, `service_name`, `min_amount`, `max_amount` (validates `min_amount <= max_amount`), `required_fields_spec`, `status`, `reason`
- `BillInquiryRequest` / `BillInquiryResponse`: combines inquiry amount, `service_fee`, `total_amount` (`== bill_amount + service_fee`), `currency="EGP"`, `applied_strategy`
- `CatalogQueryPort` *(Protocol)*: `list_active_billers(category)`, `get_active_service(biller_code, service_code)`, `validate_service_inputs(...)`

---

### 4. Factory Behavior (`BillerAdapterFactory`)

**Location:** `app/modules/biller_integration/factory.py`

`BillerAdapterFactory` uses a **registry pattern** mapping normalized uppercase `biller_code` strings to `BillerPort` instances:

- `register(adapter: BillerPort) -> None`: registers an adapter under `adapter.biller_code.strip().upper()`.
- `get_adapter(biller_code: str) -> BillerPort`: returns the matching `BillerPort` instance; raises `UnknownBillerError(biller_code)` (subclass of `BillerIntegrationError` and `LookupError`) for blank or unregistered codes.
- `is_registered(biller_code: str) -> bool` and `list_billers() -> tuple[str, ...]`: helper inspection methods.

**Extensibility Guarantee (`NFR-4` / Hard Case #8):** There are zero hardcoded `if/elif` provider branches in the factory or calling services. Adding a new biller requires only implementing `BillerPort` in a new adapter package and appending one `BillerAdapterSpec` to `app/modules/biller_integration/registry.py`, plus its base-URL setting in `app/core/config.py`. `build_biller_adapter_factory(settings, extra_adapters=...)` is the single wiring seam; `app/modules/payments/router.py::get_biller_adapter_factory` delegates to it. The `TestBillerAdapter` (`adapters/testbiller/`) is the worked reference and is opt-in via `TESTBILLER_BASE_URL`. `tests/hard_cases/test_hc8.py` proves the extension completes a payment and asserts that `payments`, `wallet` and `fees` service sources contain no `TESTBILLER` reference.

---

### 5. FeePort Interface

**Location:** `app/modules/fees/contracts.py`

`FeePort` exposes fee quotation using exact `Decimal` arithmetic (`EGP`, never `float`), without hardcoding fee constants inside the contract itself:

```python
class FeeStrategyType(StrEnum):
    FIXED = "FIXED"
    PERCENTAGE = "PERCENTAGE"
    TIERED = "TIERED"
    PROMOTION = "PROMOTION"

@runtime_checkable
class FeePort(Protocol):
    async def quote(self, request: FeeQuoteRequest) -> FeeQuoteResult: ...
```

- **`FeeQuoteRequest`:** `biller_code`, `category`, `service_code` (optional), `bill_amount` (`> 0.00` `Decimal`), `currency="EGP"`, `quoted_at` (UTC timestamp for promotion window evaluation).
- **`FeeQuoteResult` *(frozen)*:** `bill_amount`, `fee_amount` (`>= 0.00`), `total_amount` (validated `== bill_amount + fee_amount`), `currency="EGP"`, `applied_strategy: FeeStrategyType`, `applied_rule_id`, `is_promotional`.
- **Day 2 Implementation Note:** The four concrete Strategy implementations (`FIXED`, `PERCENTAGE`, `TIERED`, `PROMOTION`) and runtime-editable DB fee rules (`FR-24`) will be implemented on Day 2 using Brief §2.6 values.

---

### 6. TopUpNet Callback Handoff Contract (P3 $\leftrightarrow$ P2)

**Location:** `app/modules/biller_integration/port.py` (`CallbackDeduplicationPort`, `PaymentResultPort`)

Asynchronous callbacks (e.g., TopUpNet `FR-14` / `US-16` / Hard Case #6) follow a strict separation of responsibilities:

```text
TopUpNet Webhook ──▶ [P3: callbacks_router + TopUpNetAdapter]
                        1. Verify signature / auth (invalid -> HTTP 401/403, no state change)
                        2. Validate payload & normalize to NormalizedCallbackEvent
                        3. Check CallbackDeduplicationPort.is_processed(biller_code, event_id)
                           └─ If duplicate -> acknowledge HTTP 200 OK, ignore & log
                        4. Call P2 PaymentResultPort.apply_provider_result(event.result)
                        5. Mark event processed via CallbackDeduplicationPort.mark_processed(...)
                     ──▶ [P2: PaymentService.apply_provider_result(BillerPaymentResult)]
                        6. Perform Payment state transition (SentToBiller/Unknown -> Completed or Failed->Refunded)
                        7. Trigger ledger capture / hold release & return ProviderResultAck
```

- **P3 never imports or calls `PaymentService` internals or mutates `Payment` states directly.**
- **Durable Deduplication (`0004_biller_callback_events`):** Implemented via `CallbackEventModel` (`biller_callback_events`, `UNIQUE(biller_code, event_id)`) and `SqlAlchemyCallbackDeduplicator` (`TransactionalCallbackDeduplicationPort`), mounted on `app.main` and wired to `PaymentResultPort` (`PaymentService.apply_provider_result`) and `AuditPort`.
- **Missing Specification Notice:** The Student Brief, SRS, and design docs do not define TopUpNet's exact HTTP signature header name, signing algorithm (e.g., HMAC-SHA256 vs static secret header), shared key config name, or raw JSON callback schema. Therefore `UnconfiguredCallbackVerifier` remains fail-closed (`HTTP 401`) until the official specification is supplied (recorded in Section 9).
- **ElectroCo v2 Blocked Notice (`T-27`):** `app/modules/biller_integration/adapters/electroco/v2.py` provides contract-independent piasters conversion (`egp_to_piasters` / `piasters_to_egp` via `Money`), `ElectroCoRequestSigner` (`UnconfiguredElectroCoSigner`), and `build_electroco_adapter`. `app/modules/biller_integration/registry.py` selects v1 (`ELECTROCO_API_VERSION=v1`, the default) or v2 (`ELECTROCO_API_VERSION=v2`) per configuration; the live v2 adapter remains fail-closed pending the official ElectroCo v2 API contract.

---

### 7. Inquiry, Admin & Support API Scope

The following REST endpoints define P3's API scope. Admin/catalog/fee/support routes are implemented in `catalog/router.py`, `admin/router.py`, and `support/router.py`. Bill inquiry (`FR-8`) is owned by P2 and exposed at `POST /api/v1/payments/inquiry`; P3 supplies the underlying adapter and fee ports.

| Endpoint | Purpose | Request / Response Shape | Authorization Boundary | AuditPort Requirement |
|---|---|---|---|---|
| `GET /api/v1/billers` | Customer/Agent browses active billers and required input fields (`FR-7`, `US-09`). Excludes `DISABLED` billers/services. | Query: `?category=` (optional) <br>Response: `list[BillerCatalogSummary]` | Public / authenticated `CUSTOMER` or `AGENT` read-only active catalog lookup. | Not required (read-only catalog lookup). |
| `GET /api/v1/admin/billers` <br>`GET /api/v1/admin/billers/{biller_code}` | Admin lists all billers or views full biller + services summary, including `DISABLED` entries (`FR-6`, `US-08`). | Path: `biller_code` (detail route) <br>Response: `list[BillerCatalogSummary]` \| `BillerCatalogSummary` | **Strictly `ADMIN` only** (`403 Forbidden` otherwise). | Not required (read-only admin lookup). |
| `POST /api/v1/payments/inquiry` | **Canonical FR-8 (`US-10`) implementation**, owned by P2. Validates inputs, queries `BillerPort.inquire()`, quotes the fee, and returns amount + fee + total without creating a Payment. | Body: `BillInquiryApiRequest` (biller, service, account, `extra_fields`) <br>Response: `BillInquiryApiResponse` | Authenticated `CUSTOMER` or `AGENT`. | Not required. |
| `POST /api/v1/admin/billers` | Add a new biller to the catalog (`FR-6`, `US-08`). | Body: `BillerCreateRequest` <br>Response: `BillerResponse` (`201 Created`) | **Strictly `ADMIN` only.** `CUSTOMER`, `SUPPORT`, `AGENT` $\to$ `403 Forbidden` (`AC-08.4`). | **Mandatory:** `AuditPort.record(actor, "biller.created", "biller", biller_code, reason, metadata)`. |
| `PATCH /api/v1/admin/billers/{biller_code}` | Edit biller details or enable/disable biller (`FR-6`, `US-08`). | Body: `BillerUpdateRequest` <br>Response: `BillerResponse` | **Strictly `ADMIN` only** (`403 Forbidden` otherwise, `AC-08.4`). | **Mandatory:** `AuditPort.record(actor, "biller.updated" \| "biller.disabled", "biller", biller_code, reason, metadata)`. |
| `POST /api/v1/admin/billers/{biller_code}/services` | Add a service with `min_amount`, `max_amount`, and `required_fields_spec` (`FR-6`, `US-08`). | Body: `BillerServiceCreateRequest` <br>Response: `BillerServiceResponse` (`201 Created`) | **Strictly `ADMIN` only** (`403 Forbidden` otherwise). | **Mandatory:** `AuditPort.record(actor, "biller_service.created", "biller_service", f"{biller_code}:{service_code}", reason, metadata)`. |
| `PATCH /api/v1/admin/billers/{biller_code}/services/{service_code}` | Edit service limits, `required_fields_spec`, or status (`FR-6`, `US-08`). | Body: `BillerServiceUpdateRequest` <br>Response: `BillerServiceResponse` | **Strictly `ADMIN` only** (`403 Forbidden` otherwise). | **Mandatory:** `AuditPort.record(actor, "biller_service.updated", "biller_service", f"{biller_code}:{service_code}", reason, metadata)`. |
| `GET /api/v1/admin/fee-rules` <br>`POST /api/v1/admin/fee-rules` <br>`PATCH /api/v1/admin/fee-rules/{rule_id}` | List, create, or update fee rules and promotional waivers at runtime without redeploy (`FR-24`, `US-26`). | Body: `FeeRuleCreateRequest` \| `FeeRuleUpdateRequest` <br>Response: `list[FeeRuleResponse]` \| `FeeRuleResponse` | **Strictly `ADMIN` only** (`403 Forbidden` otherwise). | **Mandatory on mutations:** `AuditPort.record(actor, "fee_rule.created" \| "fee_rule.updated", "fee_rule", rule_id, reason)`. |
| `GET /api/v1/support/payments/{payment_reference}` | Support employee searches a payment by reference and views full state-transition history (`FR-20`, `US-22`). | Path: `payment_reference` <br>Response: `PaymentApiResponse` with full `state_history` (`404` if not found, `AC-22.3`). | **Strictly `SUPPORT` role** (`AC-22.4` denies non-support users with `403 Forbidden`). | **Mandatory:** `AuditPort.record(actor, "support.payment_viewed", "payment", payment_reference, ...)`. |
| `POST /api/v1/support/accounts/{account_id}/block` <br>`POST /api/v1/support/accounts/{account_id}/unblock` | Support employee blocks or unblocks a suspicious customer/agent account (`FR-21`, `US-23`). | Body: `SupportBlockAccountRequest` \| `SupportUnblockAccountRequest` <br>Response: `SupportAccountStatusResponse` | **Strictly `SUPPORT` role** (`AC-23.4` denies non-support users with `403 Forbidden`). | **Mandatory:** `AccountsService` records `ACCOUNT_BLOCKED` \| `ACCOUNT_UNBLOCKED` with actor + reason via `AuditPort`. |
| `POST /api/v1/callbacks/topupnet` | Receives TopUpNet async webhook callbacks (`FR-14`, `US-16`). | Headers + raw body (provider-specific) <br>Response: `ProviderResultAck` (`200 OK`, or `401` on invalid signature). | Provider webhook signature verification (no user JWT). | Records `CALLBACK_PROCESSED` / `CALLBACK_DUPLICATE_IGNORED`; P2/P1 audit resulting payment/ledger changes. |

---

### 8. Dependencies on P1, P2, and P4

| Dependency Owner | Interface / Artifact Needed by P3 | Purpose in P3 |
|---|---|---|
| **P1** | `app/core/database.py` (async SQLAlchemy session & `Base`) & Alembic setup | Persistence for `billers`, `biller_services`, `fee_rules`, and callback deduplication records. |
| **P1** | `app/core/config.py` (settings) & `app/core/money.py` (shared EGP Decimal helper) | Biller base URLs, 10s timeout config, TopUpNet callback secret config, shared EGP rounding. |
| **P2** | `app/modules/payments/contracts.py` (`PaymentResultPort.apply_provider_result`, and a read contract e.g. `PaymentQueryPort` for `FR-20` reference search) | Receiving normalized biller/callback results from P3 and serving payment + history details for the Support search API. |
| **P2** | `app/core/security.py` & `app/core/errors.py` | FastAPI role-check dependencies (`ADMIN`, `SUPPORT`, `CUSTOMER`, `AGENT`) and shared HTTP exception mapping. |
| **P4** | `app/modules/audit/contracts.py` (`AuditPort`) | Mandatory audit recording for every catalog/biller admin mutation (`FR-6`, `FR-25`, `US-08`, `US-27`). |

---

### 9. Open Questions Requiring Team Agreement

1. **TopUpNet Callback Signature & Payload Schema (with P2 & Mock Design):** What exact HTTP signature header name (e.g., `X-TopUpNet-Signature`), algorithm (HMAC-SHA256 vs shared token), timestamp replay tolerance, secret env var, and JSON payload field names (`event_id`, `payment_reference`, `provider_reference`, `status`) will the TopUpNet mock and adapter use?
2. **Router File Ownership Alignment (`admin/router.py` & `support/router.py`):** Existing placeholder comments mark `app/modules/admin/router.py` as `# Owner: P4` and `app/modules/support/router.py` as `# Owner: P2/P4`, while `app/modules/catalog/router.py` is `# Owner: P3`. Should P3 define catalog admin routes inside `catalog/router.py` (under `/api/v1/admin/billers`) and register a P3 support router (or collaborate on `support/router.py` for `FR-20` `GET /api/v1/support/payments/{payment_reference}`)?
3. **Inquiry API Ownership (`FR-8` / `US-10`) — resolved:** The assignment traceability assigns `FR-8`/`US-10` to P2, and `user-stories.md` lists `US-10` in the P2 section. The canonical endpoint is therefore P2's `POST /api/v1/payments/inquiry` (biller/service in the body) delegating to `PaymentService.inquire_bill`. The earlier catalog-scoped alias (`POST /api/v1/billers/{biller_code}/services/{service_code}/inquiry`) was not requirement-justified and has been removed so no duplicate inquiry logic or route exists. P2 performs inquiry through the P3 adapter and fee ports during payment execution, which is the intended integration.
4. **Support Read Auditing & Admin Support Access (`FR-20`) — resolved:** `GET /api/v1/support/payments/{payment_reference}` remains **strictly `SUPPORT` only** per `US-22` `AC-22.4` (which denies any user not authorized as a support employee); `ADMIN`, `CUSTOMER`, and `AGENT` receive `403`. Read access continues to emit `AuditPort.record` for PII/compliance.
5. **Callback Deduplication Persistence:** Should callback deduplication (`CallbackDeduplicationPort`) be backed by a dedicated PostgreSQL table (`callback_events` with `UNIQUE(biller_code, event_id)`) or derived from P2's `payments`/`payment_state_history` state?
6. **Agent Commission Contract Placement (`FR-17`):** Should `FeePort` include an `async def calculate_commission(fee_amount: Decimal) -> Decimal` method (or a separate `CommissionPort` in `app/modules/fees/contracts.py`) for P2 to invoke when a payment transitions to `Completed`?
7. **Support of `"GAS"` Category (`US-08` `AC-08.1`):** `US-08` `AC-08.1` uses `"GAS"` (`GASCO`) as an example category when an admin adds a biller, whereas `class-diagram.md` enumerates only `ELECTRICITY`, `WATER`, `MOBILE`, `INTERNET`. Day 1 DTOs keep `category: NonBlankStr` flexible; the team should confirm how a custom category maps to a `FeeRule` on Day 2.

---

### 10. Short Request & Response Examples

#### Example A: `BillerPort.inquire` (`BillerInquiryRequest` $\to$ `BillerInquiryResult`)
```json
// BillerInquiryRequest
{
  "biller_code": "ELECTROCO",
  "service_code": "POSTPAID_ELECTRICITY",
  "customer_account_number": "1234567890",
  "extra_fields": {}
}

// BillerInquiryResult
{
  "biller_code": "ELECTROCO",
  "service_code": "POSTPAID_ELECTRICITY",
  "customer_account_number": "1234567890",
  "bill_amount": "350.00",
  "currency": "EGP",
  "biller_reference": "ELC-INQ-9001",
  "customer_name": "Sara Ahmed",
  "is_payable": true,
  "reason": null
}
```

#### Example B: `FeePort.quote` (`FeeQuoteRequest` $\to$ `FeeQuoteResult`)
```json
// FeeQuoteRequest
{
  "biller_code": "ELECTROCO",
  "category": "ELECTRICITY",
  "service_code": "POSTPAID_ELECTRICITY",
  "bill_amount": "350.00",
  "currency": "EGP"
}

// FeeQuoteResult
{
  "bill_amount": "350.00",
  "fee_amount": "2.50",
  "total_amount": "352.50",
  "currency": "EGP",
  "applied_strategy": "FIXED",
  "applied_rule_id": "rule-elec-fixed",
  "is_promotional": false
}
```

#### Example C: `BillerPort.pay` (`BillerPaymentRequest` $\to$ `BillerPaymentResult`)
```json
// BillerPaymentRequest
{
  "payment_reference": "PAY-20261208-0001",
  "biller_code": "TOPUPNET",
  "service_code": "PREPAID_TOPUP",
  "customer_account_number": "01012345678",
  "bill_amount": "100.00",
  "currency": "EGP",
  "idempotency_key": "idem-9f2c1a",
  "callback_url": "https://paylink.local/api/v1/callbacks/topupnet"
}

// BillerPaymentResult (initial async acceptance — NOT final success)
{
  "outcome": "accepted",
  "biller_code": "TOPUPNET",
  "payment_reference": "PAY-20261208-0001",
  "provider_reference": "TUN-77412",
  "error_code": null,
  "reason": null,
  "amount": "100.00",
  "currency": "EGP",
  "occurred_at": "2026-12-08T10:00:00Z"
}
```

#### Example D: Normalized Callback Handoff (`NormalizedCallbackEvent` $\to$ `ProviderResultAck`)
```json
// NormalizedCallbackEvent handed from P3 adapter -> deduplication -> P2 PaymentResultPort
{
  "event_id": "evt-tun-8812",
  "biller_code": "TOPUPNET",
  "payment_reference": "PAY-20261208-0001",
  "result": {
    "outcome": "completed",
    "biller_code": "TOPUPNET",
    "payment_reference": "PAY-20261208-0001",
    "provider_reference": "TUN-77412",
    "error_code": null,
    "reason": null,
    "amount": "100.00",
    "currency": "EGP",
    "occurred_at": "2026-12-08T10:02:15Z"
  }
}

// ProviderResultAck returned by P2 apply_provider_result()
{
  "payment_reference": "PAY-20261208-0001",
  "accepted": true,
  "duplicate": false,
  "payment_state": "Completed"
}
```

