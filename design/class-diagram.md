# PayLink Domain Class Diagram

**Project:** PayLink – Utility Bill-Payment & Digital Wallet Backend  
**Diagram:** Domain Class Diagram (Core Architecture & Design Patterns)  
**Location:** `design/class-diagram.md`  
**Author:** Person 2 (P2 – Architecture Lead, Core Domain)  
**Phase:** Phase 1 Deliverable  
**Specification Reference:** Student Brief Sections 2.2, 2.3, 2.4, 2.5, 2.6, 3.1 & 3.4  

---

## Architectural Highlights

This class diagram models the structural domain architecture of the PayLink platform, embodying the team-approved design patterns, hexagonal modular monolith architecture, and financial integrity rules defined in the Student Brief:

1. **Ledger-Derived Wallet Balances (Brief Section 2.3 & FR-5):**
   `Wallet` exposes `availableBalance` and `heldBalance`, but these values are strictly computed by summing historical, immutable `LedgerEntry` records (`BalanceType.AVAILABLE` and `BalanceType.HELD`). Balances are **never directly overwritten** via mutable columns or SQL updates.
   - `Wallet` has a **Composition** relationship (`*--`) with `LedgerEntry`, as the wallet owns its financial ledger history.
   - `Payment` has a directed **Association** relationship (`-->`) with `LedgerEntry`, as a payment references the hold, settlement, fee, or release entries it generates, but does not own them.

2. **State Pattern (Payment Lifecycle, Brief Section 2.5):**
   `Payment` delegates lifecycle state transitions to the `PaymentState` interface, realized by 8 concrete state classes (`InitiatedState`, `FundsHeldState`, `SentToBillerState`, `CompletedState`, `FailedState`, `UnknownState`, `RejectedState`, and `RefundedState`).
   - The interface explicitly defines transition handlers corresponding to Section 2.5 events: `handleHold`, `handleReject`, `handleDispatch`, `handleConfirm`, `handleRefuse`, `handleTimeout`, and `handleReleaseHold`.
   - Late confirmation and late refusal in `Unknown` state are supported via `handleConfirm` and `handleRefuse` in `UnknownState`.
   - Releasing held funds to the wallet is restricted to `handleReleaseHold` from `FailedState` into `RefundedState`.
   - `CompletedState`, `RejectedState`, and `RefundedState` enforce terminal state invariants where no further transitions are allowed.

3. **Adapter Pattern (Heterogeneous Billers, Brief Section 2.4):**
   `BillerAdapter` unifies disparate communication protocols behind a uniform domain interface:
   - `ElectroCoAdapter`: REST / JSON (Synchronous, under 1s).
   - `AquaCoAdapter`: SOAP-style XML over HTTP (Synchronous, 2 to 4s).
   - `TopUpNetAdapter`: REST / JSON (Asynchronous with webhook callback).
   - `NetCoAdapter`: Daily batch CSV file exchange.

4. **Strategy Pattern (Service Fee Engine, Brief Section 2.6):**
   `FeeStrategy` encapsulates category-specific fee formulas:
   - `FixedFeeStrategy`: Fixed 2.50 EGP for Electricity & Water.
   - `PercentageFeeStrategy`: 1.5% with minimum 1.00 EGP for Mobile Top-Up.
   - `TieredFeeStrategy`: 2.00 EGP up to 200.00 EGP; 4.00 EGP above 200.00 EGP for Internet.
   - `PromotionalFeeDecorator`: 0.00 EGP promotional waiver for a designated biller (implements Section 2.6 promotional rule; note that wrapping a base strategy constitutes a Decorator design pattern complementing the core Strategy pattern).

5. **Observer Pattern (Receipt Notifications, Brief Section 2.2 & FR-22):**
   `NotificationService` listens to payment lifecycle completion and failure events via `PaymentEventObserver`, dispatching receipts across SMS and Push channels with a 3-retry resilience policy.

6. **Chain of Responsibility Pattern (Fraud & Limits Screening, Brief Section 3.1 & 3.4):**
   `FraudCheckHandler` executes a sequential validation pipeline before funds are held:
   - `AccountBlockCheckHandler`: Verifies account active status and temporary block expiration.
   - `VelocityCheckHandler`: Enforces >5 payments in 60s triggers 10-minute block (Brief Section 2.6).
   - `DailyLimitCheckHandler`: Enforces 5,000.00 EGP basic / 30,000.00 EGP verified daily limits.
   - `SinglePaymentLimitCheckHandler`: Enforces global single payment bounds (5.00 EGP to 10,000.00 EGP).

---

## Mermaid Class Diagram

```mermaid
classDiagram
    direction TB

    %% ====================================================================
    %% CORE MODULE 1: accounts_wallet (Mandatory)
    %% ====================================================================

    class User {
        <<abstract>>
        -Long id
        -String phoneNumber
        -String email
        -String passwordHash
        -String fullName
        -UserRole role
        -UserStatus status
        -DateTime blockedUntil
        -DateTime createdAt
        +isBlocked() Boolean
        +applyVelocityBlock(Int durationMinutes) Void
    }

    class Customer {
        -VerificationLevel verificationLevel
        -String nationalId
        -DateTime kycVerifiedAt
        -Decimal dailyPaymentLimit
        +isVerified() Boolean
        +getDailyPaymentLimit() Decimal
        +upgradeToVerified(String nationalId) Void
    }

    class Agent {
        -String agencyName
        -String terminalId
        -Decimal commissionRate
        -String locationAddress
        +getCommissionRate() Decimal
        +calculateCommission(Decimal serviceFee) Decimal
    }

    class Wallet {
        -Long id
        -Long userId
        -String currency
        -WalletStatus status
        -DateTime createdAt
        -DateTime updatedAt
        +getAvailableBalance() Decimal
        +getHeldBalance() Decimal
        +hasSufficientBalance(Decimal amount) Boolean
        +holdFunds(Decimal amount, String reference) LedgerEntry
        +releaseHold(Decimal amount, String reference) LedgerEntry
        +settlePayment(Decimal amount, Decimal fee, String reference) List~LedgerEntry~
    }

    class LedgerEntry {
        -Long id
        -Long walletId
        -EntryType entryType
        -BalanceType balanceType
        -OperationType operationType
        -Decimal amount
        -String currency
        -String referenceId
        -Long paymentId
        -String description
        -DateTime createdAt
        +isCredit() Boolean
        +isDebit() Boolean
    }

    %% ====================================================================
    %% CORE MODULE 2: biller_catalog (Mandatory)
    %% ====================================================================

    class Biller {
        -Long id
        -String billerCode
        -String name
        -BillerCategory category
        -BillerProtocol protocol
        -BillerStatus status
        -DateTime createdAt
        +isActive() Boolean
    }

    class BillerService {
        -Long id
        -Long billerId
        -String serviceCode
        -String serviceName
        -Decimal minAmount
        -Decimal maxAmount
        -String requiredFieldsSpec
        -ServiceStatus status
        +validateAmount(Decimal amount) Boolean
        +validateIdentifier(String identifier) Boolean
    }

    %% ====================================================================
    %% CORE MODULE 3: payment_processing (Mandatory - State Pattern)
    %% ====================================================================

    class Payment {
        -Long id
        -String paymentReference
        -String idempotencyKey
        -Long walletId
        -Long billerId
        -Long serviceId
        -Long agentId
        -String billerReference
        -String customerAccountNumber
        -Decimal billAmount
        -Decimal serviceFee
        -Decimal agentCommission
        -Decimal totalAmount
        -String currency
        -PaymentState currentState
        -Int retryCount
        -DateTime createdAt
        -DateTime updatedAt
        +transitionTo(PaymentState newState, String event, String reason) Void
        +calculateTotal() Decimal
        +incrementRetry() Void
        +isTerminal() Boolean
        +holdFunds() Void
        +dispatchToBiller() Void
        +confirmPayment(String billerRef) Void
        +refusePayment(String reason) Void
        +markUnknown() Void
        +releaseHold() Void
        +rejectPayment(String reason) Void
    }

    class PaymentStateHistory {
        -Long id
        -Long paymentId
        -String fromState
        -String toState
        -String transitionEvent
        -String reason
        -DateTime createdAt
    }

    class PaymentState {
        <<interface>>
        +getStateName() String
        +handleHold(Payment payment) Void
        +handleReject(Payment payment, String reason) Void
        +handleDispatch(Payment payment) Void
        +handleConfirm(Payment payment, String billerRef) Void
        +handleRefuse(Payment payment, String reason) Void
        +handleTimeout(Payment payment) Void
        +handleReleaseHold(Payment payment) Void
    }

    class InitiatedState {
        +getStateName() String
        +handleHold(Payment payment) Void
        +handleReject(Payment payment, String reason) Void
    }
    class FundsHeldState {
        +getStateName() String
        +handleDispatch(Payment payment) Void
    }
    class SentToBillerState {
        +getStateName() String
        +handleConfirm(Payment payment, String billerRef) Void
        +handleRefuse(Payment payment, String reason) Void
        +handleTimeout(Payment payment) Void
    }
    class CompletedState {
        +getStateName() String
    }
    class FailedState {
        +getStateName() String
        +handleReleaseHold(Payment payment) Void
    }
    class UnknownState {
        +getStateName() String
        +handleConfirm(Payment payment, String billerRef) Void
        +handleRefuse(Payment payment, String reason) Void
    }
    class RejectedState {
        +getStateName() String
    }
    class RefundedState {
        +getStateName() String
    }

    %% ====================================================================
    %% CORE MODULE 4: biller_integration (Mandatory - Adapter Pattern)
    %% ====================================================================

    class BillerAdapter {
        <<interface>>
        +inquireBill(String accountNumber) BillInquiryResult
        +sendPayment(BillerPaymentRequest request) BillerPaymentResult
        +queryPaymentStatus(String paymentReference) PaymentStatusResult
    }

    class ElectroCoAdapter {
        -HttpClient restClient
        +inquireBill(String accountNumber) BillInquiryResult
        +sendPayment(BillerPaymentRequest request) BillerPaymentResult
        +queryPaymentStatus(String paymentReference) PaymentStatusResult
    }

    class AquaCoAdapter {
        -SoapClient soapClient
        +inquireBill(String accountNumber) BillInquiryResult
        +sendPayment(BillerPaymentRequest request) BillerPaymentResult
        +queryPaymentStatus(String paymentReference) PaymentStatusResult
    }

    class TopUpNetAdapter {
        -HttpClient asyncClient
        +inquireBill(String accountNumber) BillInquiryResult
        +sendPayment(BillerPaymentRequest request) BillerPaymentResult
        +queryPaymentStatus(String paymentReference) PaymentStatusResult
        +handleCallback(CallbackPayload payload) CallbackResult
    }

    class NetCoAdapter {
        -BatchCsvManager batchManager
        +generateBatchFile(List~Payment~ payments) File
        +processResultFile(File resultFile) BatchResult
    }

    %% ====================================================================
    %% CORE MODULE 5: fees_commissions (Mandatory - Strategy Pattern)
    %% ====================================================================

    class FeeStrategy {
        <<interface>>
        +calculateFee(Decimal billAmount) Decimal
    }

    class FixedFeeStrategy {
        -Decimal fixedFee
        +calculateFee(Decimal billAmount) Decimal
    }

    class PercentageFeeStrategy {
        -Decimal percentageRate
        -Decimal minFee
        +calculateFee(Decimal billAmount) Decimal
    }

    class TieredFeeStrategy {
        -Decimal threshold
        -Decimal belowFee
        -Decimal aboveFee
        +calculateFee(Decimal billAmount) Decimal
    }

    class PromotionalFeeDecorator {
        -FeeStrategy wrappedStrategy
        -DateTime promoStartDate
        -DateTime promoEndDate
        -Boolean isPromoActive
        +calculateFee(Decimal billAmount) Decimal
    }

    class FeeCalculationService {
        +getFee(BillerCategory category, Decimal amount, Boolean promoActive) Decimal
        +calculateCommission(Decimal fee) Decimal
    }

    %% ====================================================================
    %% CORE MODULE 6: notifications (Mandatory - Observer Pattern)
    %% ====================================================================

    class Notification {
        -Long id
        -Long userId
        -Long paymentId
        -NotificationChannel channel
        -String recipient
        -String messageBody
        -NotificationStatus status
        -Int retryCount
        -Int maxRetries
        -DateTime sentAt
        -DateTime createdAt
        +canRetry() Boolean
        +incrementRetry() Void
        +markDelivered() Void
        +markUndelivered() Void
    }

    class PaymentEventObserver {
        <<interface>>
        +onPaymentCompleted(Payment payment) Void
        +onPaymentFailed(Payment payment, String reason) Void
    }

    class NotificationService {
        -SmsGatewayClient smsGateway
        -PushGatewayClient pushGateway
        +onPaymentCompleted(Payment payment) Void
        +onPaymentFailed(Payment payment, String reason) Void
        +retryFailedNotifications() Void
    }

    %% ====================================================================
    %% SUPPORTING MODULE A: fraud_checks (Chain of Responsibility Pattern)
    %% ====================================================================

    class FraudCheckHandler {
        <<interface>>
        +setNext(FraudCheckHandler handler) FraudCheckHandler
        +check(Payment payment, Customer customer) FraudCheckResult
    }

    class AccountBlockCheckHandler {
        -FraudCheckHandler nextHandler
        +setNext(FraudCheckHandler handler) FraudCheckHandler
        +check(Payment payment, Customer customer) FraudCheckResult
    }

    class VelocityCheckHandler {
        -FraudCheckHandler nextHandler
        +setNext(FraudCheckHandler handler) FraudCheckHandler
        +check(Payment payment, Customer customer) FraudCheckResult
    }

    class DailyLimitCheckHandler {
        -FraudCheckHandler nextHandler
        +setNext(FraudCheckHandler handler) FraudCheckHandler
        +check(Payment payment, Customer customer) FraudCheckResult
    }

    class SinglePaymentLimitCheckHandler {
        -FraudCheckHandler nextHandler
        +setNext(FraudCheckHandler handler) FraudCheckHandler
        +check(Payment payment, Customer customer) FraudCheckResult
    }

    %% ====================================================================
    %% SUPPORTING MODULE B: reconciliation
    %% ====================================================================

    class SettlementRecord {
        -Long id
        -Long billerId
        -String settlementFileName
        -Date settlementDate
        -String billerPaymentReference
        -Long paylinkPaymentId
        -Decimal amount
        -ReconciliationStatus status
        -DateTime processedAt
    }

    class ReconciliationService {
        +parseSettlementFile(File file, Long billerId) List~SettlementRecord~
        +reconcilePayments(List~SettlementRecord~ records) ReconciliationReport
    }

    %% ====================================================================
    %% DOMAIN VALUE OBJECTS & DTOs
    %% ====================================================================

    class FraudCheckResult {
        -Boolean passed
        -String reason
        -String ruleTriggered
        +isPassed() Boolean
        +getReason() String
    }

    class BillInquiryResult {
        -Boolean successful
        -Decimal billAmount
        -String billerReference
        -String customerName
        -String errorMessage
        +isSuccessful() Boolean
    }

    class BillerPaymentRequest {
        -String paymentReference
        -String customerAccountNumber
        -Decimal billAmount
        -String serviceCode
    }

    class BillerPaymentResult {
        -Boolean isConfirmed
        -Boolean isRefused
        -Boolean isPending
        -String billerReference
        -String errorCode
        -String errorMessage
    }

    class PaymentStatusResult {
        -String paymentReference
        -String billerReference
        -Boolean isConfirmed
        -Boolean isRefused
        -String statusMessage
    }

    class CallbackPayload {
        -String paymentReference
        -String status
        -String billerReference
        -String signature
    }

    class CallbackResult {
        -Boolean acknowledged
        -Boolean isDuplicate
        -String message
    }

    class ReconciliationReport {
        -Long billerId
        -Int totalRecords
        -Int matchedCount
        -Int discrepancyCount
        -DateTime generatedAt
    }

    %% ====================================================================
    %% ENUMERATIONS & VALUE TYPES
    %% ====================================================================

    class UserRole {
        <<enumeration>>
        CUSTOMER
        AGENT
        ADMIN
        SUPPORT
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

    %% ====================================================================
    %% RELATIONSHIPS & MULTIPLICITIES
    %% ====================================================================

    %% accounts_wallet
    User <|-- Customer
    User <|-- Agent
    User "1" *-- "1" Wallet : owns
    Wallet "1" *-- "0..*" LedgerEntry : maintains history
    Wallet "1" -- "0..*" Payment : funds

    %% biller_catalog
    Biller "1" *-- "1..*" BillerService : offers

    %% payment_processing & State Pattern
    Payment "1" --> "0..*" LedgerEntry : references generated
    Payment "1" --> "1" Biller : targets
    Payment "1" --> "1" BillerService : specifies
    Payment "0..*" --> "0..1" Agent : facilitated by
    Payment "1" *-- "1" PaymentState : current state
    Payment "1" *-- "0..*" PaymentStateHistory : logs transitions
    Payment "1" -- "0..*" Notification : triggers

    PaymentState <|.. InitiatedState
    PaymentState <|.. FundsHeldState
    PaymentState <|.. SentToBillerState
    PaymentState <|.. CompletedState
    PaymentState <|.. FailedState
    PaymentState <|.. UnknownState
    PaymentState <|.. RejectedState
    PaymentState <|.. RefundedState

    %% biller_integration & Adapter Pattern
    BillerAdapter <|.. ElectroCoAdapter
    BillerAdapter <|.. AquaCoAdapter
    BillerAdapter <|.. TopUpNetAdapter
    BillerAdapter <|.. NetCoAdapter
    Payment ..> BillerAdapter : dispatches via

    %% fees_commissions & Strategy Pattern
    FeeStrategy <|.. FixedFeeStrategy
    FeeStrategy <|.. PercentageFeeStrategy
    FeeStrategy <|.. TieredFeeStrategy
    FeeStrategy <|.. PromotionalFeeDecorator
    Payment ..> FeeCalculationService : queries
    FeeCalculationService o-- FeeStrategy : applies

    %% notifications & Observer Pattern
    PaymentEventObserver <|.. NotificationService
    NotificationService ..> Notification : creates and dispatches

    %% fraud_checks & Chain of Responsibility Pattern
    FraudCheckHandler <|.. AccountBlockCheckHandler
    FraudCheckHandler <|.. VelocityCheckHandler
    FraudCheckHandler <|.. DailyLimitCheckHandler
    FraudCheckHandler <|.. SinglePaymentLimitCheckHandler
    FraudCheckHandler o-- FraudCheckHandler : nextHandler
    Payment ..> FraudCheckHandler : screened by

    %% reconciliation
    Biller "1" *-- "0..*" SettlementRecord : provides
    Payment "0..1" -- "0..1" SettlementRecord : reconciled with
    ReconciliationService ..> SettlementRecord : processes
```

---

## Domain Mapping Matrix

| Domain Class | Module | Architectural Role | Pattern / Principle | Brief Reference |
|---|---|---|---|---|
| `Wallet` | `accounts_wallet` | Financial Aggregator | Ledger-derived balance calculation (Composition with `LedgerEntry`) | Section 2.3, FR-3, FR-5 |
| `LedgerEntry` | `accounts_wallet` | Transaction Record | Append-only financial movement entry | Section 2.3, FR-5, NFR-1 |
| `Customer` | `accounts_wallet` | End-User Profile | Tiered Limits (5,000.00 / 30,000.00 EGP) | Section 2.6, FR-1, FR-2 |
| `Agent` | `accounts_wallet` | POS Retail Partner | 40% Service Fee Commission Model | Section 2.2, FR-17 |
| `Biller` | `biller_catalog` | Utility Enterprise | Catalog Registry & Protocol Spec | Section 2.3, 2.4, FR-6 |
| `BillerService` | `biller_catalog` | Service Type | Required Fields & Amount Bounds | Section 2.4, 2.6, FR-7 |
| `Payment` | `payment_processing` | Aggregate Root | Orchestrator & Idempotency Boundary (Association to `LedgerEntry`) | Section 2.2, FR-9, FR-10 |
| `PaymentState` | `payment_processing` | State Machine | **State Pattern** (9 deterministic transitions) | Section 2.5, FR-11 |
| `BillerAdapter` | `biller_integration` | Protocol Gateway | **Adapter Pattern** (REST, SOAP, Async, Batch) | Section 2.4, FR-15, NFR-4 |
| `FeeStrategy` | `fees_commissions` | Pricing Rule | **Strategy Pattern** (Fixed, %, Tiered, Promo) | Section 2.6, FR-16 |
| `PaymentEventObserver` | `notifications` | Event Dispatcher | **Observer Pattern** (SMS/Push receipts) | Section 2.2, FR-22 |
| `FraudCheckHandler` | `fraud_checks` | Pre-Check Chain | **Chain of Responsibility Pattern** | Section 2.2 Step 4, Section 2.6 |
| `SettlementRecord` | `reconciliation` | Batch Record | Daily reconciliation audit | Section 2.2 Step 9, FR-26 |
