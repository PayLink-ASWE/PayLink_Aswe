# PayLink Payment Lifecycle State Machine

**Project:** PayLink – Utility Bill-Payment & Digital Wallet Backend  
**Diagram:** Payment Lifecycle State Machine Diagram  
**Author:** Person 2 (P2 – Architecture Lead, Core Domain)  
**Phase:** Phase 1 Deliverable  
**Specification Reference:** Student Brief Section 2.5 (Payment Life Cycle) & Section 2.6 (Business Rules)  

---

## Overview & Lifecycle Rules

This state diagram models the deterministic lifecycle of a payment in PayLink. In strict accordance with **Section 2.5 of the Student Brief**:
1. Every payment is in **exactly one state** at any given moment.
2. The design allows **only the 9 defined transitions**. No state skips or unauthorized shortcuts are permitted.
3. `Completed`, `Rejected`, and `Refunded` are **terminal states** (final states).
4. **Critical Financial Safety Invariant:** A payment in `Unknown` is **never refunded automatically**: money is returned only once the system is sure the biller did not receive it (via retries or nightly settlement reconciliation).

---

## Mermaid State Diagram

```mermaid
stateDiagram-v2
    direction TB

    [*] --> Initiated : Customer initiates payment request

    Initiated : Validation, limit check, and fraud screening
    FundsHeld : Funds reserved in ledger (available to held balance; not spent yet)
    SentToBiller : Request dispatched to external biller adapter
    Completed : Biller confirmed, held funds captured as charge, fee and commission recorded
    Failed : Biller refused payment or non-receipt confirmed
    Unknown : Biller call timed out (>10s), funds remain held, re-queried at 1, 5, 15 min
    Rejected : Pre-check failed, no funds were held
    Refunded : Hold released in ledger back to available balance

    Initiated --> FundsHeld : Fraud checks pass and wallet has enough funds
    Initiated --> Rejected : Fraud check fails or funds are insufficient

    FundsHeld --> SentToBiller : Request sent to biller

    SentToBiller --> Completed : Biller confirms
    SentToBiller --> Failed : Biller refuses
    SentToBiller --> Unknown : No answer within timeout (>10s)

    Unknown --> Completed : Biller later confirms (callback, retry or settlement file)
    Unknown --> Failed : Biller later refuses, or reconciliation finds no payment

    Failed --> Refunded : Hold released to the wallet

    Completed --> [*]
    Rejected --> [*]
    Refunded --> [*]

    note right of Completed
        Final States (Brief Section 2.5):
        Completed, Rejected, and Refunded.
        No further transitions allowed.
    end note

    note right of Unknown
        Critical Rule (Brief Section 2.5):
        A payment in Unknown is NEVER refunded automatically:
        money is only returned once the system is sure
        the biller did not receive it.
    end note

    note left of FundsHeld
        Two-Phase Safety (FR-12):
        Funds are held before the biller
        is called and released if payment fails.
    end note
```

---

## State Transition Reference Table

| Transition # | Source State | Event / Trigger | Target State | Financial & Ledger Action |
|:---:|---|---|---|---|
| **1** | `Initiated` | Fraud checks pass and wallet has enough funds | `FundsHeld` | Move total amount (`bill_amount` + `service_fee`) from `AVAILABLE` to `HELD` balance in ledger. |
| **2** | `Initiated` | Fraud check fails or funds are insufficient | `Rejected` | **Terminal.** No money held. Zero ledger impact. Informative reason returned to client. |
| **3** | `FundsHeld` | Request sent to biller | `SentToBiller` | Payment dispatched to external biller adapter with unique reference ID. |
| **4** | `SentToBiller` | Biller confirms | `Completed` | **Terminal.** Convert held balance into final debit; credit PayLink fee; credit agent commission (40%). SMS/Push receipt. |
| **5** | `SentToBiller` | Biller refuses | `Failed` | Biller returned explicit error (e.g., bill already paid). Triggers automatic hold release. |
| **6** | `SentToBiller` | No answer within timeout ($>$10s) | `Unknown` | Live biller took $>$10s. Funds remain held. Progressive retries scheduled at 1, 5, and 15 min. |
| **7** | `Unknown` | Biller later confirms (callback, retry, or settlement) | `Completed` | **Terminal.** Late confirmation successfully settles payment; converts held funds to final charge. |
| **8** | `Unknown` | Biller later refuses, or reconciliation finds no payment | `Failed` | Non-receipt verified. Payment marked failed to trigger release of held funds. |
| **9** | `Failed` | Hold released to the wallet | `Refunded` | **Terminal.** Ledger entry created moving held funds back to available balance. Customer notified. |

---

