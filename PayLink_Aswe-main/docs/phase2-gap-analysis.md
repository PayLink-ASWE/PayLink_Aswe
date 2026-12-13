# Phase 2 Gap Analysis & Schema Decisions

**Updated by:** P1 (Core, Database, Accounts, Wallet, Fraud)  
**Baseline Reviewed:** `docs/design/ER-Diagram.md`, `docs/design/class-diagram.md`, `docs/requirements/requirements.md`, `docs/requirements/user-stories.md`

---

## 1. Resolved Checks from Phase 1 Repository

1. **User Stories Completeness:** Both `docs/requirements/requirements.md` and `docs/requirements/user-stories.md` already contain **US-01 through US-30** (earlier roadmap notes flagging `US-17..US-23` as missing were based on an older archive).
2. **Initial 14-Table Schema Implemented:** All 14 tables from `docs/design/ER-Diagram.md` are now mapped in SQLAlchemy 2.x ORM models across owning modules, registered in `app/models/__init__.py`, and captured in `migrations/versions/0001_initial_schema.py`.
3. **Immutable Ledger Idempotency Constraint:** Added `UniqueConstraint("wallet_id", "entry_type", "balance_type", "operation_type", "reference_id", name="uq_ledger_entries_idempotent_op")` on `ledger_entries` so that a single `PAYMENT_HOLD` can legitimately insert both `(DEBIT, AVAILABLE)` and `(CREDIT, HELD)` rows while preventing duplicate execution of the same financial operation.

4. **Resolved Contract Gaps (2026-12-08):** Added `get_wallet_by_user_id` and `get_ledger_entries` to `WalletPort`, and `get_account_by_phone`, `get_account_by_email`, and `register_agent` to `AccountsPort`.
5. **PostgreSQL 16.16 Execution Verified (2026-12-08):** `alembic upgrade head`, Wallet & Accounts PostgreSQL integration tests, API end-to-end tests, and HC-4 concurrency test (`SELECT ... FOR UPDATE`) all passed against live PostgreSQL 16.16.

---

## 2. Unresolved Team Integration & Schema Decisions

| # | Topic | Current Baseline | Unresolved Question / Coordination Needed |
|---|---|---|---|
| **G-01** | `payments.idempotency_key` scope (P2) | Globally unique (`UK`) in `ER-Diagram.md` and `0001_initial_schema.py` | Confirm with P2 whether `idempotency_key` stays globally unique or should be scoped to `(wallet_id, idempotency_key)` + payload hash in a follow-up migration. |
| **G-02** | Phase 2 extra tables (P2 / P3 / P4) | Excluded from `0001_initial_schema.py` (strictly 14 core tables) | Confirm whether `idempotency_records`, `biller_callback_events`, `outbox_events`, or `reconciliation_reports` will be added in `0002_...` once P2/P3/P4 finalize their designs. |
| **G-03** | `settle` + `credit_commission` atomicity (P1 + P2) | Both `settle()` and `credit_commission()` exist on `WalletPort` | Confirm whether P2 runs both inside one shared `AsyncSession` transaction when an agent is present, or prefers a single combined `WalletPort.settle(..., agent_wallet_id, commission_amount)` method. |
| **G-04** | Rounding tie-breaking mode (All) | `app/core/money.py` defaults to `ROUND_HALF_EVEN` (configurable) | Confirm whether 1.5% mobile fees and 40% commissions use `ROUND_HALF_EVEN` or `ROUND_HALF_UP` on exact half-piaster ties. |
| **G-05** | Agent cash top-up float (Q-06, P1) | `Q-06` is `PROPOSED` in `requirements.md` | Confirm whether `AGENT_CASH` top-up debits an agent's prepaid float wallet (rejecting if insufficient) or credits customer wallet with agent reference only. |
| **G-06** | Velocity & Daily limit basis (P1 + P2) | `Q-02` defines `Completed + FundsHeld + SentToBiller + Unknown` | Confirm whether `FR-18` single/daily limits apply to `bill_amount` or `total_amount`, and whether `FR-19` velocity (>5 in 60s) counts rejected attempts. |
| **G-07** | Live PostgreSQL migration verification (P1 + P4) | Tested on SQLite (`upgrade`, `downgrade`, `compare_metadata`) | Pending verification against a live PostgreSQL 16 instance (`alembic upgrade head` & `downgrade`) once P4/team runs Docker Compose DB. |
