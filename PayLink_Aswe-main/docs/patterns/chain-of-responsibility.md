# Chain of Responsibility Pattern — Fraud Screening Pipeline

**Module:** `app/modules/fraud/`  
**Contract:** [`app/modules/fraud/contracts.py`](../../app/modules/fraud/contracts.py) (`FraudPort`)  
**Owner:** P1 (Documentation prepared prior to Fraud Module implementation)  
**Brief References:** Section 2.2 Step 4, Section 2.6, Section 3.1, Section 3.4, FR-18, FR-19  

---

## 1. Pattern Purpose & Problem

Before PayLink reserves funds in a customer's wallet (`FundsHeld`), every payment request must pass a sequence of independent fraud and compliance checks:
1. Is the account currently blocked (manual support block or active 10-minute velocity block)?
2. Does the payment respect single-payment bounds (`5.00 EGP` to `10,000.00 EGP`)?
3. Does the payment stay within the customer's KYC daily limit (`5,000.00 EGP` Basic / `30,000.00 EGP` Verified)?
4. Has the customer exceeded the velocity threshold (`> 5 payments in 60 seconds`, which triggers an automatic 10-minute block)?

Putting all checks in a single monolithic `if/elif` function inside `PaymentService` couples payment orchestration to fraud rules and makes adding new rules risky. Applying **Chain of Responsibility** decouples each validation rule into an independent handler while exposing a single `FraudPort.check(context)` entry point to `PaymentService`.

---

## 2. Handler Responsibilities & Execution Flow

```
FraudPort.check(FraudCheckContext)
   │
   ▼
[1. AccountBlockCheckHandler]
   │  Checks UserStatus == BLOCKED or blocked_until > checked_at.
   │  If blocked -> short-circuit and return FraudCheckResult(allowed=False).
   │  Else -> forward to next handler.
   ▼
[2. SinglePaymentLimitCheckHandler]
   │  Checks 5.00 EGP <= amount <= 10,000.00 EGP (from Settings).
   │  If out of bounds -> short-circuit with clear limit reason.
   │  Else -> forward to next handler.
   ▼
[3. DailyLimitCheckHandler]
   │  Sums today's qualifying payments against customer's daily_payment_limit
   │  (5,000.00 Basic / 30,000.00 Verified).
   │  If exceeded -> short-circuit with daily limit reason.
   │  Else -> forward to next handler.
   ▼
[4. VelocityCheckHandler]
   │  Counts payments in the last 60 seconds.
   │  If > 5 -> trigger 10-minute block (blocked_until = checked_at + 10m)
   │  and return FraudCheckResult(allowed=False, blocked_until=...).
   │  Else -> return FraudCheckResult(allowed=True).
```

---

## 3. Request Forwarding Mechanism

Each handler implements a shared `FraudHandler` interface:
- Holds an optional reference `_next: FraudHandler | None`.
- Evaluates its own rule against `FraudCheckContext`.
- Appends a `RuleEvaluation(rule_name, passed, reason)` record.
- **Short-circuits** immediately on failure (`allowed=False`, `failed_rule=...`, `reason=...`), or delegates `return await self._next.handle(context)` if `_next` is set, otherwise returning `FraudCheckResult(allowed=True, evaluations=...)`.

---

## 4. Alignment with PayLink Architecture

- **Hexagonal Isolation:** `PaymentService` (P2) depends only on `FraudPort.check(FraudCheckContext)` in [`app/modules/fraud/contracts.py`](../../app/modules/fraud/contracts.py) and never imports concrete handlers from `app/modules/fraud/rules.py` or `chain.py`.
- **Extensibility (Individual Discussion / Live Change):** Adding a new fraud rule (e.g., biller-specific cap or suspicious hour check) requires only creating one new handler class and linking it in `chain.py`, without modifying `PaymentService` or existing handlers.
- **Note on Current Status:** Only `app/modules/fraud/contracts.py` is implemented so far; `rules.py`, `chain.py`, and `service.py` remain to be implemented in the next P1 phase after confirming `FR-18`/`FR-19` count semantics with P2.
