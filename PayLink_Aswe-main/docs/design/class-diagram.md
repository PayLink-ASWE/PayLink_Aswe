# PayLink - Domain Class Diagram

**Project:** PayLink – Utility Bill-Payment & Digital Wallet Backend  
**Diagram:** Domain Class Diagram (Phase 1 Deliverable)  
**Location:** `/docs/design/class-diagram.md`  
**Phase:** Phase 1 Design Pack  
**Architecture Style:** Hexagonal Modular Monolith (Python 3.12 + FastAPI + PostgreSQL)  
**Specification References:** Student Brief Sections 2.1–2.7, 3.1, 3.2 (FR-1 to FR-28), 3.3 (NFR-1 to NFR-6)  
**Status:** Approved by Team  

---

## 1. Description & Architectural Rules

This diagram represents the core business domain entities of the **PayLink** utility bill payment and digital wallet system, their attributes, methods, and relationships. It strictly adheres to the **Student Brief** and the approved Phase 1 architectural standards:

1. **Double-Entry Ledger & Derived Balances (Brief §2.3 & FR-5):**
   - The `Wallet` entity has **zero mutable balance columns**.
   - Available balance and held balance are strictly derived via `getAvailableBalance()` and `getHeldBalance()` by summing historical immutable `LedgerEntry` records (`BalanceType.AVAILABLE` and `BalanceType.HELD`).
   - `Wallet` has a **Composition** relationship (`*--`) with `LedgerEntry` (the wallet owns its transaction history).
   - `Payment` has a directed **Association** (`-->`) with `LedgerEntry`, referencing the hold, settlement, fee, and refund entries it generates without owning the ledger.

2. **Payment Lifecycle State Machine Alignment (Brief §2.5 & FR-11):**
   - Strictly enforces the 8 discrete states: `INITIATED`, `FUNDS_HELD`, `SENT_TO_BILLER`, `COMPLETED`, `FAILED`, `UNKNOWN`, `REJECTED`, and `REFUNDED`.
   - **Two-Phase Settlement Safety (FR-12):** Funds are reserved in `FundsHeld` *before* the biller adapter is called (`SentToBiller`).
   - **Financial Safety Rule for Unknown Payments (Brief §2.5):** A payment in `Unknown` is **never refunded automatically**. Money remains held while retries execute (at 1, 5, 15 minutes). Funds are only released to `Refunded` after transitioning through `Failed` once biller non-receipt is verified.
   - `Completed`, `Rejected`, and `Refunded` are **terminal states**.

3. **Dynamic Fee Strategy & Commissions (Brief §2.6, FR-16, FR-17):**
   - `FeeRule` models category pricing formulas: Fixed (2.50 EGP for Electricity & Water), Percentage (1.5%, min 1.00 EGP for Mobile Top-Up), Tiered (2.00 EGP $\le$ 200 EGP, 4.00 EGP $>$ 200 EGP for Internet), and promotional fee waivers (0.00 EGP).
   - `Agent` defines a fixed 40% commission rate (`commissionRate = 0.40`). When an agent facilitates a customer payment, 40% of the earned service fee is credited directly to the agent's wallet upon payment completion.

4. **Velocity Screening & Anti-Fraud (Brief §2.6, FR-18, FR-19):**
   - `User.blockedUntil` enforces the rule that $>5$ payments in 60 seconds automatically blocks the account for 10 minutes.
   - `Customer.dailyPaymentLimit` models tiered KYC daily volume limits (5,000.00 EGP for basic KYC, 30,000.00 EGP for verified KYC).

5. **Dispute Refunds vs. Automatic Hold Release (FR-12 vs. FR-27):**
   - Automatic hold release for failed payments is modeled as the `Failed` $\to$ `Refunded` state transition.
   - Disputed completed payments are handled via `RefundRequest`, submitted by customers and reviewed/approved by support employees (FR-27).

6. **Auditability (Brief §3.3, FR-25, NFR-5):**
   - `AuditLog` captures 100% of money movements and administrative actions.

---

## 2. Domain Class Diagram

```mermaid
classDiagram
    direction TB

    %% =========================
    %% Accounts and Wallet
    %% =========================

    class User {
        +Long id
        +String fullName
        +String phoneNumber
        +String email
        +String passwordHash
        +UserRole role
        +UserStatus status
        +DateTime blockedUntil
        +DateTime createdAt
        +DateTime updatedAt
        +isBlocked() Boolean
    }

    class Customer {
        +VerificationLevel verificationLevel
        +String nationalId
        +DateTime kycVerifiedAt
        +Decimal dailyPaymentLimit
        +upgradeToVerified() void
    }

    class Agent {
        +String agencyName
        +String terminalId
        +Decimal commissionRate
        +String locationAddress
    }

    class Wallet {
        +Long id
        +String currency
        +WalletStatus status
        +DateTime createdAt
        +DateTime updatedAt
        +getAvailableBalance() Decimal
        +getHeldBalance() Decimal
        +hasSufficientBalance(amount: Decimal) Boolean
        +holdFunds(amount: Decimal, reference: String) LedgerEntry
        +releaseHold(amount: Decimal, reference: String) LedgerEntry
    }

    class LedgerEntry {
        +Long id
        +EntryType entryType
        +BalanceType balanceType
        +OperationType operationType
        +Decimal amount
        +String currency
        +String referenceId
        +String description
        +DateTime createdAt
    }

    %% =========================
    %% Biller Catalog
    %% =========================

    class Biller {
        +Long id
        +String billerCode
        +String name
        +BillerCategory category
        +BillerProtocol protocol
        +BillerStatus status
        +DateTime createdAt
        +DateTime updatedAt
    }

    class BillerService {
        +Long id
        +String serviceCode
        +String serviceName
        +Decimal minAmount
        +Decimal maxAmount
        +String requiredFieldsSpec
        +ServiceStatus status
        +DateTime createdAt
        +DateTime updatedAt
        +validateAmount(amount: Decimal) Boolean
    }

    %% =========================
    %% Payment Processing
    %% =========================

    class Payment {
        +Long id
        +String paymentReference
        +String idempotencyKey
        +Decimal billAmount
        +Decimal serviceFee
        +Decimal agentCommission
        +Decimal totalAmount
        +String currency
        +String customerAccountNumber
        +String billerReference
        +PaymentStatus currentState
        +Int retryCount
        +DateTime createdAt
        +DateTime updatedAt
        +calculateTotal() Decimal
        +canTransitionTo(nextState: PaymentStatus) Boolean
        +holdFunds() void
        +dispatchToBiller() void
        +confirmPayment(billerRef: String) void
        +releaseHold() void
    }

    class PaymentStateHistory {
        +Long id
        +PaymentStatus fromState
        +PaymentStatus toState
        +String transitionEvent
        +String reason
        +DateTime createdAt
    }

    %% =========================
    %% Fees and Commissions
    %% =========================

    class FeeRule {
        +Long id
        +BillerCategory category
        +FeeType feeType
        +Decimal fixedAmount
        +Decimal percentageRate
        +Decimal minFee
        +Decimal tierThreshold
        +Decimal tierBelowFee
        +Decimal tierAboveFee
        +Boolean isPromotional
        +DateTime promoStartDate
        +DateTime promoEndDate
        +RuleStatus status
        +DateTime createdAt
        +calculateFee(amount: Decimal, now: DateTime) Decimal
    }

    class Commission {
        +Long id
        +Decimal amount
        +Decimal commissionRate
        +DateTime createdAt
    }

    %% =========================
    %% Refunds
    %% =========================

    class RefundRequest {
        +Long id
        +String refundReference
        +Decimal amount
        +String reason
        +RefundStatus status
        +String decisionNotes
        +DateTime createdAt
        +DateTime reviewedAt
        +approve(supportUserId: Long, notes: String) void
        +reject(supportUserId: Long, notes: String) void
    }

    %% =========================
    %% Notifications
    %% =========================

    class Notification {
        +Long id
        +NotificationChannel channel
        +String recipient
        +String messageBody
        +NotificationStatus status
        +Int retryCount
        +Int maxRetries
        +DateTime sentAt
        +DateTime createdAt
        +canRetry() Boolean
    }

    %% =========================
    %% Fraud Checks & Audit
    %% =========================

    class FraudCheck {
        +Long id
        +String ruleName
        +Boolean passed
        +String reason
        +DateTime checkedAt
    }

    class AuditLog {
        +Long id
        +UserRole actorRole
        +String action
        +String entityName
        +String entityId
        +String changeDetails
        +String ipAddress
        +DateTime createdAt
    }

    %% =========================
    %% Reconciliation
    %% =========================

    class SettlementRecord {
        +Long id
        +String settlementFileName
        +Date settlementDate
        +String billerPaymentReference
        +Decimal amount
        +ReconciliationStatus reconciliationStatus
        +String discrepancyDetails
        +DateTime processedAt
    }

    class ReconciliationReport {
        +Long id
        +Date reportDate
        +Int totalRecords
        +Int matchedCount
        +Int discrepancyCount
        +DateTime generatedAt
    }

    %% =========================
    %% Enumerations
    %% =========================

    class UserRole {
        <<enumeration>>
        CUSTOMER
        AGENT
        ADMIN
        SUPPORT
        SYSTEM
    }

    class UserStatus {
        <<enumeration>>
        ACTIVE
        BLOCKED
        PENDING
    }

    class VerificationLevel {
        <<enumeration>>
        BASIC
        VERIFIED
    }

    class WalletStatus {
        <<enumeration>>
        ACTIVE
        FROZEN
        CLOSED
    }

    class EntryType {
        <<enumeration>>
        CREDIT
        DEBIT
    }

    class BalanceType {
        <<enumeration>>
        AVAILABLE
        HELD
    }

    class OperationType {
        <<enumeration>>
        TOPUP
        PAYMENT_HOLD
        HOLD_RELEASE
        PAYMENT_SETTLE
        FEE_CHARGE
        COMMISSION_CREDIT
        REFUND
    }

    class BillerCategory {
        <<enumeration>>
        ELECTRICITY
        WATER
        MOBILE
        INTERNET
    }

    class BillerProtocol {
        <<enumeration>>
        REST_JSON
        SOAP_XML
        REST_ASYNC
        BATCH_CSV
    }

    class BillerStatus {
        <<enumeration>>
        ACTIVE
        DISABLED
    }

    class ServiceStatus {
        <<enumeration>>
        ACTIVE
        DISABLED
    }

    class RuleStatus {
        <<enumeration>>
        ACTIVE
        INACTIVE
    }

    class FeeType {
        <<enumeration>>
        FIXED
        PERCENTAGE
        TIERED
    }

    class PaymentStatus {
        <<enumeration>>
        INITIATED
        FUNDS_HELD
        SENT_TO_BILLER
        COMPLETED
        FAILED
        UNKNOWN
        REJECTED
        REFUNDED
    }

    class RefundStatus {
        <<enumeration>>
        PENDING
        APPROVED
        REJECTED
    }

    class NotificationChannel {
        <<enumeration>>
        SMS
        PUSH
        EMAIL
    }

    class NotificationStatus {
        <<enumeration>>
        PENDING
        SENT
        FAILED
        UNDELIVERED
    }

    class ReconciliationStatus {
        <<enumeration>>
        MATCHED
        DISCREPANCY_AMOUNT
        MISSING_IN_PAYLINK
        MISSING_IN_BILLER
    }

    %% =========================
    %% Relationships
    %% =========================

    User <|-- Customer
    User <|-- Agent

    Customer "1" -- "1" Wallet : owns
    Agent "1" -- "1" Wallet : owns
    Wallet "1" *-- "0..*" LedgerEntry : contains

    Customer "0..1" -- "0..*" Payment : initiates
    Wallet "1" -- "0..*" Payment : funds
    Agent "0..1" -- "0..*" Payment : facilitates

    Biller "1" *-- "1..*" BillerService : offers
    Biller "0..1" -- "0..*" FeeRule : configures
    BillerService "0..1" -- "0..*" FeeRule : refines

    Biller "1" -- "0..*" Payment : receives
    BillerService "1" -- "0..*" Payment : used for

    Payment "1" *-- "0..*" PaymentStateHistory : tracks transitions
    Payment "1" -- "0..*" LedgerEntry : generates

    Payment "1" -- "0..1" FeeRule : priced by
    Payment "1" -- "0..1" Commission : generates
    Agent "1" -- "0..*" Commission : earns

    Payment "1" -- "0..1" RefundRequest : disputed by
    Customer "1" -- "0..*" RefundRequest : submits
    User "0..1" -- "0..*" RefundRequest : reviews

    Payment "0..1" -- "0..*" Notification : triggers
    User "1" -- "0..*" Notification : receives

    Payment "1" *-- "0..*" FraudCheck : screened by
    User "0..1" -- "0..*" AuditLog : performs

    Biller "1" -- "0..*" SettlementRecord : provides
    Payment "0..1" -- "0..1" SettlementRecord : reconciled with
    ReconciliationReport "1" -- "0..*" SettlementRecord : summarizes
```

---

## 3. Domain Entities & Responsibilities Breakdown

| Class | Module | Architectural Role | Key Responsibilities & Invariants |
|---|---|---|---|
| `User` | Accounts & Wallet | Identity Root  | Authentication base; tracks account status and handles temporary velocity blocking (Brief §2.6). |
| `Customer` | Accounts & Wallet | End-User Profile | Tiered daily payment limits (5,000 basic / 30,000 verified) and KYC status (FR-1, FR-2). |
| `Agent` | Accounts & Wallet | POS Retail Partner | Retail terminal identity; earns 40% commission on service fee for customer payments (FR-17). |
| `Wallet` | Accounts & Wallet | Financial Aggregator | Denominated in EGP. Balances are derived from `LedgerEntry` (no mutable columns). Never goes below 0 (FR-3, FR-5, NFR-1). |
| `LedgerEntry` | Accounts & Wallet | Financial Record | Immutable, append-only double-entry transaction entry (`AVAILABLE` vs `HELD`). |
| `Biller` | Biller Catalog | Utility Enterprise | Catalog provider (ElectroCo, AquaCo, TopUpNet, NetCo) and communication protocol (FR-6, FR-15). |
| `BillerService` | Biller Catalog | Service Offering | Service limits (min 5 EGP, max 10,000 EGP) and required customer input validation schema (FR-7). |
| `Payment` | Payment Processing | Aggregate Root | Coordinates the 8 lifecycle states, enforces idempotency, calculates fees, and handles retries (FR-8 to FR-13). |
| `PaymentStateHistory` | Payment Processing | Transition Audit | Chronological log of state transitions, trigger events, and failure reasons (Brief §2.5, FR-20). |
| `FeeRule` | Fees & Commissions | Pricing Rule | Dynamic fee formula configuration (fixed 2.50 EGP, 1.5% percentage, tiered, promotional waiver) (FR-16, FR-24). |
| `Commission` | Fees & Commissions | Revenue Split | Records 40% service fee commission credited to agent wallet upon payment completion (FR-17). |
| `RefundRequest` | Refund Disputes | Dispute Management | Customer dispute for completed payment; requires support employee approval (FR-27). |
| `Notification` | Notifications | Receipt Dispatch | Multi-channel receipts (SMS, Push, Email) with 3-retry resilience policy (FR-22, FR-23). |
| `FraudCheck` | Fraud Screening | Risk Evaluation | Records results of pre-hold screening (velocity, daily limit, account block) (Brief §2.2 Step 4). |
| `SettlementRecord` | Reconciliation | Line Item | Individual settlement transaction from biller reconciled against PayLink payments (Brief §2.2 Step 9, FR-26). |
| `ReconciliationReport` | Reconciliation | Audit Summary | Daily discrepancy and match summary report (Hard Case 7). |
| `AuditLog` | Governance | Compliance Trail | Regulatory audit log for 100% of money movements and administrative operations (FR-25, NFR-5). |

---

