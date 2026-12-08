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
