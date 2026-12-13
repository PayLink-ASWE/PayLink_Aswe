# PayLink Payment Lifecycle State Machine

---

## Overview & Lifecycle Rules

This state diagram models the deterministic lifecycle of a payment in PayLink according to **Section 2.5** and **Section 2.6** of the Student Brief:
1. Every payment is in **exactly one state** at any given moment.
2. Only the **9 defined transitions** are allowed; no shortcuts or invalid state transitions are permitted.
3. `Completed`, `Rejected`, and `Refunded` are **terminal states** (no outgoing transitions).
4. **Critical Rule:** A payment in `Unknown` is **never refunded automatically**; money is only returned once the system confirms the biller did not receive it (via retries at 1, 5, and 15 minutes or nightly reconciliation).

---

## Mermaid State Diagram

```mermaid
stateDiagram-v2
    direction TB

    [*] --> Initiated : Payment request created

    Initiated --> FundsHeld : Fraud checks pass & wallet has enough funds
    Initiated --> Rejected : Fraud check fails or funds are insufficient

    FundsHeld --> SentToBiller : Request sent to biller

    SentToBiller --> Completed : Biller confirms
    SentToBiller --> Failed : Biller refuses
    SentToBiller --> Unknown : No answer within timeout (>10s)

    Unknown --> Completed : Biller later confirms (callback, retry, or settlement file)
    Unknown --> Failed : Biller later refuses, or reconciliation finds no payment

    Failed --> Refunded : Hold released to wallet

    Completed --> [*]
    Rejected --> [*]
    Refunded --> [*]

    note left of FundsHeld
        Hold funds before calling biller;
        release on failure.
    end note

    note right of Unknown
        Never auto-refunded;
        retries at 1, 5, 15m before reconciliation.
    end note

    note right of Completed
        Terminal states: Completed,
        Rejected, and Refunded.
    end note
```