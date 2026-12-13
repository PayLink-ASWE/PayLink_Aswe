# ADR-003: Data Ownership, Immutable Ledger, and Transaction Boundaries

**Status:** Accepted (Implemented in Phase 2 by P1)  
**Date:** 2026-12-08  
**Owner:** P1 (Core, Database, Accounts, Wallet)  
**Related Requirements:** FR-1, FR-3, FR-4, FR-5, FR-12, FR-17, NFR-1, HC-4  

---

## 1. Context

PayLink holds customer and agent funds in digital wallets (`EGP`) and coordinates multi-step utility bill payments across external billers. Because concurrent payment requests, crashes, or duplicate requests could otherwise cause double charges or negative balances, the system requires strict rules for:
1. Which module owns and writes to each database table.
2. How wallet balances are stored and derived.
3. Where ACID transaction boundaries and row-level locks are placed.

---

## 2. Decision

1. **Strict Module-Owned Tables & Port Access:**
   - `accounts` owns `users`, `customers`, and `agents`.
   - `wallet` owns `wallets` and `ledger_entries`.
   - Other modules (`payments`, `catalog`, `fees`, `notifications`, `reconciliation`, `audit`) own their respective tables and **never** read or write `wallets` or `ledger_entries` directly; they must call `WalletPort` or `AccountsPort`.
2. **Immutable Double-Entry Ledger as Single Source of Truth:**
   - `wallets` stores **zero mutable balance columns**.
   - `available` and `held` balances are computed dynamically by summing `CREDIT - DEBIT` rows in `ledger_entries` grouped by `balance_type` (`AVAILABLE` vs `HELD`).
   - `uq_ledger_entries_idempotent_op` on `(wallet_id, entry_type, balance_type, operation_type, reference_id)` prevents duplicate financial postings while allowing legitimate double-entry pairs (such as `DEBIT AVAILABLE` + `CREDIT HELD` for `PAYMENT_HOLD`).
3. **Request-Scoped `AsyncSession` & Pessimistic Row Locking:**
   - Each concurrent task/request receives its own `AsyncSession` from `get_db_session()`.
   - `AccountsService.register_customer` / `register_agent` and `WalletService.create_wallet` share the same `AsyncSession` transaction so no user/customer is committed without an EGP wallet.
   - `WalletService` acquires `SELECT ... FROM wallets WHERE id = :id FOR UPDATE` (`with_for_update()`) before computing available balance and inserting hold/settle/release/top-up entries.
   - **Two-Phase Payment Boundary:** `WalletPort.hold()` commits before P2 calls any external biller API so DB row locks are never held across external HTTP/SOAP network I/O.

---

## 3. Alternatives Considered

| Option | Pros | Cons | Decision |
|---|---|---|---|
| **Option A: Mutable `balance` column on `wallets` updated with `UPDATE wallets SET balance = balance - x`** | Fast single-row read; simple queries | Susceptible to lost updates without locking; loses mathematical auditability if ledger and balance drift | **Rejected** (violates FR-5 & Brief §2.3) |
| **Option B: Optimistic locking (`version` column) on `wallets` + Immutable Ledger** | No DB lock wait | High contention requires retry loops on hot wallets; extra `version` column state | **Rejected** for Phase 2 baseline |
| **Option C: Immutable Double-Entry `ledger_entries` + `SELECT ... FOR UPDATE` on `wallets` (Adopted)** | Zero balance drift; full auditability; deterministic serialization under HC-4 concurrency without retry boilerplate | Requires short-lived transaction around `hold`/`settle`/`release` | **Accepted** |

---

## 4. Consequences & Verified Evidence

- **Concurrency Safety (NFR-1, HC-4):** Verified via `tests/hard_cases/test_hc4.py` on PostgreSQL 16.16: two simultaneous `80.00 EGP` holds on a `100.00 EGP` wallet result in one `SUCCEEDED`, one `REJECTED` (`InsufficientFundsError`), `available = 20.00`, and `held = 80.00`.
- **Atomic Registration (FR-1):** Verified via `tests/integration/test_accounts_pg.py`: failure in wallet creation rolls back `users` and `customers` cleanly.
- **Cross-Module Coordination:** P2's `PaymentService` must pass a shared `AsyncSession` into `WalletService(session)` when `settle()` and `credit_commission()` (or payment state transitions) must commit atomically.
