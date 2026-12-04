# PayLink System Requirements Specification (SRS)

**Project Name:** PayLink – Utility Bill-Payment & Digital Wallet Backend  
**Document Version:** 1.0.0 (Phase 1 Draft)  
**Author / Role:** Person 1 (P1 – Product & Requirements Lead)  
**Date:** November 2026  
**Status:** Under Review (Phase 1 Deliverable)  

---

## Table of Contents
1. [Section 1: Problem Summary](#section-1-problem-summary)
2. [Section 2: Stakeholders and Their Needs](#section-2-stakeholders-and-their-needs)
3. [Section 3: Functional Requirements & User Stories](#section-3-functional-requirements--user-stories)
   - [3.1 User Stories](#31-user-stories)
   - [3.2 Traceability & Assignment of Team User Stories (US-01 to US-30)](#32-traceability--assignment-of-team-user-stories-us-01-to-us-30)
4. [Section 4: Non-Functional Requirements](#section-4-non-functional-requirements)
5. [Section 5: Requirements Priorities (MoSCoW Matrix)](#section-5-requirements-priorities-moscow-matrix)
6. [Section 6: Shared Glossary & Business Rules Reference](#section-6-shared-glossary--business-rules-reference)
7. [Section 7: Questions and Ambiguities Log](#section-7-questions-and-ambiguities-log)

---

## Section 1: Problem Summary

In Egypt, paying routine monthly utility bills—such as electricity, municipal water, fixed-line internet, and mobile recharges—remains an everyday friction point for millions of citizens. Traditional bill settlement frequently forces customers to visit physical utility offices or retail bank branches, stand in long queues during restricted working hours, and rely almost entirely on physical cash. For utility companies (billers), physical collections introduce substantial administrative costs, cash-handling risks, delayed revenue recognition, and manual reconciliation discrepancies across dispersed branches.

PayLink is designed as a centralized, robust financial technology backend platform that bridges customers, retail agents, and utility billers. The platform empowers consumers to settle their utility bills instantly through a mobile application powered by a prepaid digital wallet in Egyptian Pounds (EGP). To support citizens who are unbanked or prefer cash transactions, PayLink integrates a network of local retail agents (neighborhood grocery stores, kiosks, and pharmacies equipped with PayLink terminals) who can accept physical cash for wallet top-ups or execute bill settlements directly on behalf of consumers. PayLink generates revenue by charging a small, transparent service fee on each settled transaction while sharing a fixed percentage of this fee as commission with retail agents to incentivize network participation.

Because PayLink acts as a financial custodian holding real customer money in digital wallets, the platform carries strict legal, fiduciary, and technical responsibilities:
1. **Financial Integrity and Double-Entry Accounting:** Balances cannot simply be stored as mutable numbers in a database. Every financial movement must be recorded through immutable, double-entry ledger entries where current balances are strictly verifiable and mathematically provable from the ledger history. The platform must guarantee zero double-charging and zero negative balances under any concurrency conditions.
2. **Two-Phase Settlement Safety:** In order to prevent lost money when external utility servers fail or experience network latency, funds must be reserved in a `FundsHeld` state before the biller is contacted. Only when the biller confirms settlement are funds permanently captured (`Completed`). If the biller rejects the payment, reserved funds are automatically released back to the customer (`Refunded`).
3. **Resilience Across Heterogeneous Billers:** Utility providers operate wildly divergent, legacy technical interfaces—ranging from modern REST/JSON endpoints (ElectroCo) and legacy SOAP/XML web services (AquaCo) to asynchronous webhook-driven protocols (TopUpNet) and offline daily batch CSV file exchanges (NetCo). A failure, slow response, or complete outage in one biller must be isolated so it never impairs transactions destined for healthy billers.
4. **Auditability, Fraud Defense, and Extensibility:** PayLink enforces strict regulatory compliance, including tiered customer verification limits (5,000 EGP/day for basic accounts versus 30,000 EGP/day for verified accounts), transaction velocity protection against fraud, and complete immutable audit trails for every monetary movement and administrative action. Furthermore, the architecture must support rapid onboarding of new billers and seamless adaptation to biller API updates without requiring modifications to core wallet or payment engine modules.

---

## Section 2: Stakeholders and Their Needs

The PayLink platform serves a diverse group of primary, secondary, and regulatory stakeholders. The table and detailed descriptions below identify each stakeholder and their critical operational and business needs.

| Stakeholder | Category | Core Objective | Primary Needs & Expectations |
|---|---|---|---|
| **Customer** | End-User (Direct) | Settle utility bills quickly, safely, and transparently from a mobile device. | - Simple, friction-free registration with immediate basic account activation.<br>- Transparent, real-time visibility into wallet balances (clearly distinguishing available funds from held funds).<br>- Clear bill inquiry displaying bill amount, service fee, and total amount before payment commitment.<br>- Ability to top up wallet balance via simulated debit/credit card or physical cash at retail agents.<br>- Immediate payment confirmation receipts via SMS and push notifications.<br>- Absolute protection against duplicate charges or unrecorded debits.<br>- Automated refund of held funds whenever a biller declines or fails a payment.<br>- Ability to upgrade account to verified status to access higher daily transaction limits. |
| **Agent** | Commercial Partner | Earn revenue by facilitating cash deposits and bill payments for walk-in customers. | - Dedicated agent terminal workflow to accept cash and top up customer wallets securely.<br>- Ability to query and pay utility bills on behalf of walk-in customers using customer billing identifiers.<br>- Guaranteed, automated crediting of 40% service fee commission into the agent's wallet upon payment completion.<br>- Real-time earning summaries and transaction history for commercial tracking.<br>- Fast, dependable transaction processing to maintain short customer queues in retail shops. |
| **Admin** | Internal Operations | Manage the biller catalog, configure fees and limits dynamically, and oversee platform performance. | - Comprehensive catalog administration: add new billers, configure service types, define customer input validation rules (e.g., meter number regex), and disable failing/inactive billers without code changes.<br>- Dynamic runtime configuration of service fee models (fixed, percentage, tiered), promotional fee waivers, and transaction limits without redeploying applications.<br>- High-level operational dashboards reporting daily system-wide totals: payment volume, gross fee revenue, commissions paid out, and per-biller failure rates. |
| **Support Employee** | Internal Customer Care | Resolve customer inquiries, investigate transaction anomalies, and remediate failed payments. | - Rapid payment lookup by unique payment reference number with full chronological state history.<br>- Visibility into transaction logs, retry attempts, and settlement reconciliation flags for `Unknown` payments.<br>- Authority to review, approve, or reject customer refund requests for completed payments under legitimate dispute.<br>- Administrative ability to manually block compromised or fraudulent accounts and unblock verified accounts. |
| **Biller** | External Partner | Collect utility payments accurately, efficiently, and in full alignment with existing IT infrastructure. | - Adherence to individual technical interface contracts (REST/JSON, SOAP/XML, asynchronous callbacks, daily batch CSV files).<br>- Idempotent transaction processing to ensure duplicate requests from PayLink never cause duplicate credit postings.<br>- Timely delivery of payment details and generation of daily settlement files for nightly reconciliation.<br>- Structured error reporting enabling PayLink to provide actionable error explanations to consumers. |
| **Regulator** | Compliance Authority | Ensure financial consumer protection, anti-money laundering (AML) compliance, and audit integrity. | - Enforcement of strict tiered daily transaction limits based on Know-Your-Customer (KYC) verification status (5,000 EGP basic vs. 30,000 EGP verified).<br>- Absolute prohibition of negative balances and unbacked electronic money issuance.<br>- Tamper-proof, immutable audit logs tracking 100% of money movements and privileged administrative operations.<br>- Automated velocity controls blocking accounts exhibiting abnormal transaction bursts (>5 payments in 60 seconds). |
| **Management** | Executive Sponsor | Achieve sustainable commercial growth, brand trust, and operational efficiency. | - High system availability and resilience, especially during peak month-end billing cycles.<br>- Scalable architecture capable of sustaining at least 100 payments/second under heavy load.<br>- Highly modular architecture enabling new biller onboarding with minimal engineering overhead and zero regression risk.<br>- Profitable revenue capture via service fees with zero financial leakage from double payments or uncollected funds. |

---

## Section 3: Functional Requirements & User Stories

### 3.1 User Stories
All 30 user stories (US-01 to US-30) are listed below in ID order with their full acceptance criteria. The same stories are also maintained in `/docs/requirements/user-stories.md`, and their ownership is summarised in the traceability matrix in Section 3.2.


**P1 User Stories (US-01 to US-09)**

#### US-01: Register, Basic Level
- **Requirement Ref:** FR-1
- **Priority:** Must
- **Lifecycle Module:** Accounts and Wallet
- **Brief Reference:** Section 3.2

**User Story:**
> **As a** new customer,  
> **I want to** register a PayLink account using my mobile number and basic personal details,  
> **So that** I immediately receive an active digital wallet and can pay bills within basic limits.

**Acceptance Criteria:**

- **AC-01.1 (Successful Basic Registration):**
  - **Given** a new customer provides a valid Egyptian mobile phone number, full legal name, email, and password
  - **When** the customer submits the registration request
  - **Then** the system creates a customer account with verification level "basic", automatically provisions a digital wallet denominated in EGP with available balance 0.00 EGP and held balance 0.00 EGP, and assigns a daily payment limit of 5,000.00 EGP to the account.

- **AC-01.2 (Duplicate Account Prevention):**
  - **Given** an existing customer account is already registered with mobile number "01012345678"
  - **When** another registration request is submitted using mobile number "01012345678"
  - **Then** the system rejects the registration request with an informative error message indicating the phone number is already registered and creates no duplicate user or wallet record.

- **AC-01.3 (Validation of Input Fields):**
  - **Given** a customer attempts to register with missing required fields or an invalid phone number format
  - **When** the registration request is submitted
  - **Then** the system rejects the request with HTTP 400 Bad Request and provides specific field validation error messages without creating an account.

---

#### US-02: Upgrade to Verified Level
- **Requirement Ref:** FR-2
- **Priority:** Should
- **Lifecycle Module:** Accounts and Wallet
- **Brief Reference:** Section 3.2

**User Story:**
> **As a** basic customer,  
> **I want to** submit my national identification details to upgrade my account to verified status,  
> **So that** my daily payment limit increases from 5,000 EGP to 30,000 EGP.

**Acceptance Criteria:**

- **AC-02.1 (Successful Verification Upgrade Submission):**
  - **Given** an authenticated customer with an active account in "basic" verification level
  - **When** the customer submits a valid 14-digit Egyptian National ID number and required identification documents
  - **Then** the system records the KYC verification request, updates the customer's verification level to "verified", and immediately increases the customer's daily payment limit to 30,000.00 EGP.

- **AC-02.2 (Rejection of Invalid National ID):**
  - **Given** an authenticated basic customer
  - **When** the customer submits an invalid National ID (not 14 numeric digits or containing invalid date encoding)
  - **Then** the system rejects the upgrade request with an error stating "Invalid National ID format" and the customer's verification level remains "basic" with daily limit 5,000.00 EGP.

- **AC-02.3 (Duplicate National ID Prevention):**
  - **Given** National ID "29801011234567" is already associated with an existing verified account
  - **When** a customer attempts to upgrade using National ID "29801011234567"
  - **Then** the system rejects the upgrade request with an error indicating the National ID is already registered and an audit alert is logged.

- **AC-02.4 (Immediate Limit Enforcement Post-Upgrade):**
  - **Given** a customer whose status has been successfully upgraded to "verified"
  - **When** the customer attempts a bill payment of 8,000.00 EGP on the same day (which exceeds the 5,000 EGP basic limit but is under the 30,000 EGP verified limit)
  - **Then** the system allows the payment to proceed to the funds hold step without triggering a daily limit rejection.

---

#### US-03: View Balance (Available and Held)
- **Requirement Ref:** FR-3
- **Priority:** Must
- **Lifecycle Module:** Accounts and Wallet
- **Brief Reference:** Section 3.2

**User Story:**
> **As an** account holder (customer or agent),  
> **I want to** view my current available balance and held balance in EGP,  
> **So that** I know exactly how much money is freely spendable and how much is reserved for pending transactions.

**Acceptance Criteria:**

- **AC-03.1 (Itemized Balance Display):**
  - **Given** an authenticated user with an active wallet
  - **When** the user requests their wallet balance
  - **Then** the system returns both the "available balance" and the "held balance" formatted to exact two decimal places in EGP and confirms currency code is "EGP".

- **AC-03.2 (Derivation from Ledger Entries):**
  - **Given** a customer wallet with total historical ledger credits of 1,000.00 EGP, settled charges of 200.00 EGP, and an active hold of 352.50 EGP
  - **When** the wallet balance query is processed
  - **Then** the system calculates available balance as 447.50 EGP (1,000.00 - 200.00 - 352.50), calculates held balance as 352.50 EGP strictly derived from active hold ledger entries, and never reads from an unverified or overwritten mutable balance field.

- **AC-03.3 (Zero Balances for Newly Provisioned Wallets):**
  - **Given** a newly registered customer with no transaction history
  - **When** the customer views their balance
  - **Then** the system returns available balance as 0.00 EGP and held balance as 0.00 EGP.

---

#### US-04: View Transaction History
- **Requirement Ref:** FR-3
- **Priority:** Must
- **Lifecycle Module:** Accounts and Wallet
- **Brief Reference:** Section 3.2

**User Story:**
> **As an** account holder,  
> **I want to** view a chronological history of all my wallet transactions,  
> **So that** I can monitor and verify all top-ups, bill payments, service fees, and refunds.

**Acceptance Criteria:**

- **AC-04.1 (Chronological Paginated Transaction Listing):**
  - **Given** an authenticated user with past wallet activity
  - **When** the user requests their transaction history
  - **Then** the system returns a paginated list of transactions ordered by timestamp descending (newest first), and each entry includes transaction date/time, unique reference, transaction type (Top-Up, Bill Payment, Refund), gross amount, service fee, net wallet impact, and final status.

- **AC-04.2 (Transparent State Representation):**
  - **Given** a customer has payments in different lifecycle stages (e.g., Completed, Failed, Unknown, Refunded)
  - **When** the customer views transaction history
  - **Then** each payment displays its exact lifecycle status as defined in the system specification and payments in "Unknown" state clearly indicate "Processing - Awaiting Confirmation".

- **AC-04.3 (Filter by Transaction Type and Date Range):**
  - **Given** an authenticated user with multiple historical transactions
  - **When** the user filters the transaction history by date range or transaction type (e.g., "Top-Up")
  - **Then** the system returns only matching transaction records adhering to the filter parameters.

---

#### US-05: Top Up by Card (Simulated)
- **Requirement Ref:** FR-4
- **Priority:** Must
- **Lifecycle Module:** Accounts and Wallet
- **Brief Reference:** Section 3.2

**User Story:**
> **As a** customer,  
> **I want to** top up my digital wallet using a simulated debit or credit card,  
> **So that** I have sufficient available balance in my wallet to pay utility bills.

**Acceptance Criteria:**

- **AC-05.1 (Successful Card Top-Up):**
  - **Given** an authenticated customer with an active wallet
  - **When** the customer submits a top-up request for 500.00 EGP with valid simulated card credentials
  - **Then** the simulated card gateway returns a successful authorization response, the system creates an immutable ledger credit entry of 500.00 EGP for the customer's wallet, the customer's available balance increases by exactly 500.00 EGP, and a receipt confirmation is returned with a unique top-up reference.

- **AC-05.2 (Simulated Card Decline):**
  - **Given** an authenticated customer attempts a card top-up
  - **When** the simulated payment gateway declines the card (e.g., test decline card number or simulated insufficient bank funds)
  - **Then** the system aborts the top-up operation, creates no ledger entry, leaves the customer's wallet balance completely unchanged, and returns a clear failure explanation to the customer.

- **AC-05.3 (Enforcement of Top-Up Amount Bounds):**
  - **Given** an authenticated customer
  - **When** the customer attempts to top up an amount less than 5.00 EGP or a negative/zero amount
  - **Then** the system rejects the request with HTTP 400 Bad Request and indicates that the minimum allowable top-up amount is 5.00 EGP.

---

#### US-06: Top Up by Agent Cash
- **Requirement Ref:** FR-4
- **Priority:** Must
- **Lifecycle Module:** Accounts and Wallet
- **Brief Reference:** Section 3.2

**User Story:**
> **As a** customer visiting a retail shop,  
> **I want to** give physical cash to an authorized PayLink agent,  
> **So that** the agent deposits the equivalent amount into my PayLink wallet immediately.

**Acceptance Criteria:**

- **AC-06.1 (Successful Agent Cash Deposit):**
  - **Given** an authorized PayLink agent logged into the agent terminal and a customer presenting 200.00 EGP in physical cash
  - **When** the agent enters the customer's registered mobile number and deposits 200.00 EGP
  - **Then** the system creates an immutable ledger entry crediting 200.00 EGP to the customer's wallet, the customer's available balance increases immediately by 200.00 EGP, the system sends an SMS receipt notification to the customer, and the agent terminal prints/displays a cash deposit confirmation receipt referencing the transaction ID.

- **AC-06.2 (Unregistered Customer Phone Number):**
  - **Given** an authorized agent attempting a cash top-up
  - **When** the agent enters a mobile number that does not exist in PayLink
  - **Then** the system rejects the transaction with error "Customer account not found", no funds are moved, and no ledger entry is created.

- **AC-06.3 (Agent Cash Deposit Limits Validation):**
  - **Given** an authorized agent
  - **When** the agent attempts to deposit an amount below 5.00 EGP or above the allowable single cash-in threshold
  - **Then** the system rejects the request with a clear limit validation error.

---

#### US-07: Ledger Entry for Every Balance Change
- **Requirement Ref:** FR-5
- **Priority:** Must
- **Lifecycle Module:** Accounts and Wallet
- **Brief Reference:** Section 3.2

**User Story:**
> **As a** system auditor and platform operator,  
> **I want** every balance change to generate an immutable double-entry ledger record,  
> **So that** wallet balances are 100% auditable, provable, and never altered by direct updates.

**Acceptance Criteria:**

- **AC-07.1 (Immutable Ledger Generation on Every Money Movement):**
  - **Given** any transaction affecting wallet funds (card top-up, agent cash-in, payment hold, fee deduction, commission credit, or refund)
  - **When** the transaction state transition occurs
  - **Then** the system creates an immutable ledger entry containing entry ID, wallet ID, entry type (CREDIT/DEBIT), balance category (AVAILABLE/HELD), operation type, amount in exact decimal EGP, timestamp, and linked reference ID.

- **AC-07.2 (Prohibition of Direct Balance Overwrites):**
  - **Given** any balance calculation or inquiry operation
  - **When** the system determines a wallet's available or held balance
  - **Then** the balance is calculated as the mathematical sum of its historical ledger entries and direct SQL UPDATE statements on wallet balance columns without corresponding ledger records are architecturally blocked.

- **AC-07.3 (Ledger Atomicity in Database Transaction):**
  - **Given** a multi-step operation (such as holding 352.50 EGP for an electricity bill)
  - **When** the operation executes
  - **Then** the creation of the payment record and the corresponding ledger entry occur within a single atomic ACID database transaction, and if any step fails the entire transaction rolls back leaving zero orphan ledger entries or phantom holds.

---

#### US-08: Admin Adds, Edits, or Disables a Biller
- **Requirement Ref:** FR-6
- **Priority:** Must
- **Lifecycle Module:** Biller Catalog
- **Brief Reference:** Section 3.2

**User Story:**
> **As an** administrator,  
> **I want to** add new billers, modify service configurations, and disable failing billers,  
> **So that** the catalog remains accurate and operational without requiring application redeployment.

**Acceptance Criteria:**

- **AC-08.1 (Admin Adds a New Biller and Service):**
  - **Given** an authenticated user with "Admin" privileges
  - **When** the admin submits a new biller profile (code "GASCO", name "National Gas Co", category "GAS", protocol "REST_JSON") and an associated service with required input fields (regex for meter number, min 5.00 EGP, max 5,000.00 EGP)
  - **Then** the system persists the biller and service in the catalog with status "ACTIVE" and logs the action in the administrative audit log.

- **AC-08.2 (Admin Modifies Biller Configuration):**
  - **Given** an existing biller in the catalog
  - **When** the admin updates the service name, description, or input validation regex
  - **Then** the catalog updates immediately and all subsequent customer inquiries use the updated configuration.

- **AC-08.3 (Admin Disables a Biller):**
  - **Given** an active biller experiencing upstream server failures
  - **When** the admin sets the biller status to "DISABLED"
  - **Then** the biller is immediately flagged as inactive in the catalog, any new customer inquiry or payment attempt for that biller is rejected gracefully with message "Biller service temporarily unavailable", and ongoing payments already in flight continue their standard lifecycle.

- **AC-08.4 (Non-Admin Access Rejection):**
  - **Given** an authenticated user with role "Customer" or "Support"
  - **When** the user attempts to add, edit, or disable a biller via catalog administrative APIs
  - **Then** the system rejects the request with HTTP 403 Forbidden.

---

#### US-09: Customer Views Billers and Required Fields
- **Requirement Ref:** FR-7
- **Priority:** Must
- **Lifecycle Module:** Biller Catalog
- **Brief Reference:** Section 3.2

**User Story:**
> **As a** customer,  
> **I want to** browse available utility billers and view the required input fields for each service,  
> **So that** I can provide the accurate billing identifiers (meter number, phone number) before inquiring about my bill.

**Acceptance Criteria:**

- **AC-09.1 (Browse Active Billers by Category):**
  - **Given** a customer opening the bill payment section of the app
  - **When** the customer views the biller catalog
  - **Then** the system displays all billers with status "ACTIVE" grouped by utility category (Electricity, Water, Mobile Top-Up, Internet) and excludes any billers currently marked as "DISABLED".

- **AC-09.2 (View Service Details and Field Requirements):**
  - **Given** a customer selecting a specific biller (e.g., ElectroCo)
  - **When** the customer views the biller's services
  - **Then** the system returns the required input fields metadata (e.g., field key "meter_number", label "Electricity Meter Number", input type "NUMERIC", regex pattern, helper text, and min/max acceptable amounts).

- **AC-09.3 (Input Field Format Validation Feedback):**
  - **Given** a customer entering an identifier for a chosen biller service
  - **When** the customer enters a value violating the service's configured regex (e.g., entering letters in a numeric meter field)
  - **Then** the client and backend validation reject the input with a clear error prompt explaining the required format before initiating a bill inquiry.

---

**P2 User Stories (US-10 to US-16)**

#### US-10: Bill Inquiry (Amount, Fee, Total)
- **Requirement Ref:** FR-8
- **Priority:** Must
- **Lifecycle Module:** Payment Processing & Biller Integration
- **Brief Reference:** Section 2.2 Step 2–3, Section 2.6

**User Story:**
> **As a** customer,  
> **I want to** inquire about my utility bill by providing my biller service and account identifier,  
> **So that** I see the bill amount, the calculated service fee, and the total amount due before committing to payment.

**Acceptance Criteria:**

- **AC-10.1 (Itemized Inquiry Breakdown):**
  - **Given** an authenticated customer selects an active biller and service and enters a valid billing identifier (e.g., meter number)
  - **When** the customer submits the inquiry
  - **Then** the system queries the biller adapter and returns the bill amount due, the calculated service fee, and the total amount due (bill amount + service fee) in exact decimal EGP.

- **AC-10.2 (Service Fee Rules by Category):**
  - **Given** an inquiry for different utility categories
  - **When** the service fee is calculated
  - **Then** the fee is a fixed 2.50 EGP for Electricity and Water, 1.5% of the bill amount (minimum 1.00 EGP) for Mobile Top-Up, and tiered for Internet bills (2.00 EGP for amounts up to 200.00 EGP; 4.00 EGP for amounts above 200.00 EGP).

- **AC-10.3 (Promotional Fee Waiver):**
  - **Given** an active promotion period for a designated biller
  - **When** a customer runs a bill inquiry for that biller
  - **Then** the service fee is 0.00 EGP and the total amount due equals the bill amount.

- **AC-10.4 (Account Not Found or Disabled Biller):**
  - **Given** an invalid billing identifier or a biller marked as disabled
  - **When** the inquiry is submitted
  - **Then** the system returns a clear error message without creating any payment record.

---

#### US-11: Pay Bill from Wallet
- **Requirement Ref:** FR-9
- **Priority:** Must
- **Lifecycle Module:** Payment Processing
- **Brief Reference:** Section 2.2 Step 1–8, Section 2.6

**User Story:**
> **As a** customer with an active wallet,  
> **I want to** pay an inquired utility bill from my digital wallet,  
> **So that** my bill is settled with the provider and I receive an immediate receipt.

**Acceptance Criteria:**

- **AC-11.1 (Successful Bill Payment):**
  - **Given** an authenticated customer with sufficient available balance who has completed a bill inquiry
  - **When** the customer confirms the payment
  - **Then** the system reserves the total amount from available to held balance (`FundsHeld`), dispatches the request to the biller (`SentToBiller`), and upon biller confirmation marks the payment `Completed`, capturing the held funds and sending an SMS and push receipt.

- **AC-11.2 (Agent Commission on Assisted Payment):**
  - **Given** an authorized agent paying a bill on behalf of a customer at an agent terminal
  - **When** the payment completes successfully
  - **Then** the system automatically credits 40% of the earned service fee as commission to the agent's wallet.

- **AC-11.3 (Insufficient Funds Rejection):**
  - **Given** a customer whose available balance is less than the total payment amount
  - **When** the customer confirms payment
  - **Then** the payment transitions directly from `Initiated` to `Rejected` with an "Insufficient available wallet balance" error and no funds are held.

- **AC-11.4 (Payment Limits Validation):**
  - **Given** a payment amount outside single bounds (5.00 EGP to 10,000.00 EGP) or exceeding the daily limit (5,000.00 EGP basic / 30,000.00 EGP verified)
  - **When** payment is initiated
  - **Then** the payment transitions to `Rejected` with a clear explanation of the exceeded limit.

---

#### US-12: Idempotency Key Returns Original Result
- **Requirement Ref:** FR-10
- **Priority:** Must
- **Lifecycle Module:** Payment Processing
- **Brief Reference:** Section 2.3, Section 2.7 #1

**User Story:**
> **As a** client application (mobile app or agent terminal),  
> **I want to** submit payment requests with a unique Idempotency Key,  
> **So that** duplicate requests caused by network retries return the original result without charging the customer twice.

**Acceptance Criteria:**

- **AC-12.1 (Duplicate Request Returns Original Result):**
  - **Given** a payment previously submitted with a specific idempotency key has been processed
  - **When** a second request arrives with the identical idempotency key and payload
  - **Then** the system returns the original payment result and status without executing a new biller call or charging the wallet again (zero double charges).

- **AC-12.2 (Concurrent In-Flight Request Handling):**
  - **Given** a payment request is currently in-flight
  - **When** an identical concurrent request arrives with the same idempotency key
  - **Then** the system prevents duplicate processing and returns the in-progress status.

- **AC-12.3 (Payload Mismatch Rejection):**
  - **Given** an idempotency key was previously recorded for a transaction
  - **When** a new request arrives with the same key but different payment parameters (different amount, biller, or account)
  - **Then** the system rejects the request with an idempotency payload conflict error.

---

#### US-13: Payment Follows Defined Lifecycle Only
- **Requirement Ref:** FR-11
- **Priority:** Must
- **Lifecycle Module:** Payment Processing
- **Brief Reference:** Section 2.5, Section 3.1

**User Story:**
> **As a** system auditor and architect,  
> **I want** payments to strictly follow the defined lifecycle transitions,  
> **So that** unauthorized state skips are prevented and transaction integrity is maintained.

**Acceptance Criteria:**

- **AC-13.1 (Permitted Lifecycle Transitions):**
  - **Given** an active payment
  - **When** processing events occur
  - **Then** the payment permits only the 9 transitions defined in Section 2.5:
    1. `Initiated` $\rightarrow$ `FundsHeld` (fraud checks pass and wallet has enough funds)
    2. `Initiated` $\rightarrow$ `Rejected` (fraud check fails or funds are insufficient)
    3. `FundsHeld` $\rightarrow$ `SentToBiller` (request sent to biller)
    4. `SentToBiller` $\rightarrow$ `Completed` (biller confirms)
    5. `SentToBiller` $\rightarrow$ `Failed` (biller refuses)
    6. `SentToBiller` $\rightarrow$ `Unknown` (no answer within 10s timeout)
    7. `Unknown` $\rightarrow$ `Completed` (biller later confirms via callback, retry, or settlement file)
    8. `Unknown` $\rightarrow$ `Failed` (biller later refuses, or reconciliation finds no payment)
    9. `Failed` $\rightarrow$ `Refunded` (hold released to wallet).

- **AC-13.2 (Terminal State Invariants):**
  - **Given** a payment in a terminal state (`Completed`, `Rejected`, or `Refunded`)
  - **When** any subsequent event is received
  - **Then** the system rejects the state transition and maintains the payment in its terminal state.

- **AC-13.3 (Invalid State Skip Prevention):**
  - **Given** a payment in any state
  - **When** an unlisted transition is attempted (e.g., `Initiated` $\rightarrow$ `Completed`, or `Unknown` $\rightarrow$ `Refunded` directly)
  - **Then** the system blocks the transition and raises an invalid transition error.

---

#### US-14: Funds Held Before Biller Call, Released on Failure
- **Requirement Ref:** FR-12
- **Priority:** Must
- **Lifecycle Module:** Payment Processing & Accounts and Wallet
- **Brief Reference:** Section 2.2 Step 5, Section 2.5, Section 2.7 #3

**User Story:**
> **As a** customer,  
> **I want** my money held before the biller is contacted and released immediately if the biller refuses the payment,  
> **So that** funds are never permanently deducted for an unsuccessful transaction.

**Acceptance Criteria:**

- **AC-14.1 (Two-Phase Funds Reservation):**
  - **Given** a validated payment ready for dispatch
  - **When** the payment transitions from `Initiated` to `FundsHeld`
  - **Then** the total amount is moved from available balance to held balance in the wallet ledger before the biller is contacted.

- **AC-14.2 (Automatic Release on Biller Refusal):**
  - **Given** a payment in `SentToBiller` with funds held
  - **When** the biller refuses the payment with an error code
  - **Then** the payment transitions to `Failed`, immediately followed by `Refunded`
  - **And** the held balance is returned to the customer's available balance in the ledger.

- **AC-14.3 (Failure Notification Delivery):**
  - **Given** a payment that transitioned to `Refunded` after biller refusal
  - **When** the hold release completes
  - **Then** the system sends an SMS notification to the customer explaining the refusal reason and confirming that no funds were deducted.

---

#### US-15: Timeout Becomes Unknown, Re-Queried by Retry Rules
- **Requirement Ref:** FR-13
- **Priority:** Must
- **Lifecycle Module:** Payment Processing & Biller Integration
- **Brief Reference:** Section 2.5, Section 2.6, Section 2.7 #2

**User Story:**
> **As a** customer and system operator,  
> **I want** a payment that times out after 10 seconds to transition to Unknown with funds kept held, and be re-queried at 1, 5, and 15 minutes,  
> **So that** temporary provider latency does not trigger premature refunds or duplicate payments.

**Acceptance Criteria:**

- **AC-15.1 (10-Second Timeout Transitions to Unknown):**
  - **Given** a payment dispatched to a live biller in `SentToBiller`
  - **When** 10 seconds elapse without a biller response
  - **Then** the payment transitions to `Unknown`, funds remain held in the wallet, and the customer is notified that the payment is processing.

- **AC-15.2 (Prohibition of Automatic Refund in Unknown):**
  - **Given** a payment in `Unknown` state
  - **When** refund checks are evaluated
  - **Then** the system prohibits automatic refund until non-receipt is definitively proven.

- **AC-15.3 (Scheduled Retries at 1, 5, and 15 Minutes):**
  - **Given** a payment in `Unknown` state
  - **When** the retry scheduler runs
  - **Then** the system re-queries the biller at 1 minute, 5 minutes, and 15 minutes:
    - If confirmed: transitions `Unknown` $\rightarrow$ `Completed` and captures the hold.
    - If refused: transitions `Unknown` $\rightarrow$ `Failed` $\rightarrow$ `Refunded` and releases the hold.

- **AC-15.4 (Escalation to Nightly Reconciliation):**
  - **Given** an `Unknown` payment where all 3 retries conclude without resolution
  - **When** the 15-minute retry expires
  - **Then** the payment remains in `Unknown` with funds held until resolved by the nightly settlement file reconciliation.

---

#### US-16: TopUpNet Callback Handling, Duplicate Callbacks Ignored
- **Requirement Ref:** FR-14
- **Priority:** Must
- **Lifecycle Module:** Biller Integration & Payment Processing
- **Brief Reference:** Section 2.4, Section 2.7 #6

**User Story:**
> **As a** biller integration service,  
> **I want to** process asynchronous callbacks from TopUpNet and ignore duplicate callbacks,  
> **So that** asynchronous mobile top-up payments settle correctly without duplicate charges.

**Acceptance Criteria:**

- **AC-16.1 (Asynchronous Success Callback):**
  - **Given** an asynchronous top-up payment where TopUpNet replied "accepted", leaving the payment in `SentToBiller`
  - **When** TopUpNet calls the webhook with status "success" and a valid signature
  - **Then** the payment transitions to `Completed`, held funds are captured, and an SMS receipt is sent to the customer.

- **AC-16.2 (Asynchronous Failure Callback):**
  - **Given** an asynchronous top-up payment in `SentToBiller`
  - **When** TopUpNet calls the webhook with status "failed"
  - **Then** the payment transitions `SentToBiller` $\rightarrow$ `Failed` $\rightarrow$ `Refunded` and the held funds are released to available balance.

- **AC-16.3 (Duplicate Callback Ignored):**
  - **Given** a TopUpNet payment that has already transitioned to `Completed`
  - **When** a duplicate "success" callback is received from TopUpNet
  - **Then** the system acknowledges the callback (HTTP 200), ignores the duplicate state change, and executes zero additional ledger entries or charges.

- **AC-16.4 (Callback Security Validation):**
  - **Given** an incoming callback to the webhook endpoint
  - **When** the callback signature or authentication token is invalid
  - **Then** the system rejects the callback and leaves the payment state unchanged.

---

**P3 User Stories (US-17 to US-23)**

#### US-17: Support Multiple Billers
- **Requirement Ref:** FR-15
- **Priority:** Must
- **Lifecycle Module:** Biller Integration

**User Story:**
> **As a** PayLink customer,  
> **I want** the system to support different billers using their own communication protocols and data formats,
> **So that** I can pay electricity, water, and mobile bills through one platform.

**Acceptance Criteria:**

- **AC-17.1 (ElectroCo – REST/JSON):**
  - **Given** that the customer selects an electricity service and provides a valid meter number
  - **When** PayLink sends an inquiry through the ElectroCo adapter
  - **Then** the adapter sends a REST request using JSON and receives the bill inquiry response.
  - **Given** that ElectroCo confirms a payment
  - **When** PayLink receives the confirmation
  - **Then** the payment can proceed to `Completed`.

- **AC-17.2 (AquaCo – SOAP-style XML):**
  - **Given** that the customer selects a water service and provides the required bill details
  - **When** PayLink sends a request through the AquaCo adapter
  - **Then** the adapter communicates using SOAP-style XML over HTTP and handles AquaCo-specific field names and error codes.
  - **Given** that AquaCo rejects a payment because its amount exceeds the bill amount
  - **When** PayLink receives the rejection
  - **Then** the payment is handled as a biller refusal and moves to `Failed`.

- **AC-17.3 (TopUpNet – Asynchronous REST/JSON):**
  - **Given** that the customer requests a mobile top-up
  - **When** PayLink sends the payment request to TopUpNet
  - **Then** TopUpNet may initially respond with `accepted`, without treating that response as final success.
  - **Given** that TopUpNet later sends a callback to PayLink
  - **When** the callback contains `success` or `failed`
  - **Then** PayLink processes the corresponding final payment result.

- **AC-17.4 (Optional NetCo Integration):**
  - **Given** that NetCo batch integration is enabled
  - **When** PayLink processes internet payments for NetCo
  - **Then** it supports the daily CSV upload and the result file received the next morning.
  - NetCo batch integration is optional and is not part of the minimum three-biller requirement.

---

#### US-18: Calculate Service Fees
- **Requirement Ref:** FR-16
- **Priority:** Must
- **Lifecycle Module:** Fees and Commissions

**User Story:**
> **As a** PayLink customer,  
> **I want to** the service fee to be calculated according to the selected biller and service rules,  
> **So that** I can see the correct total amount before confirming payment.

**Acceptance Criteria:**

- **AC-18.1 (Electricity and Water Fees):**
  - **Given** that the customer is paying an electricity or water bill
  - **When** PayLink calculates the service fee
  - **Then** it applies a fixed fee of **2.50 EGP**.

- **AC-18.2 (Mobile Top-up Fee):**
  - **Given** that the customer is paying for a mobile top-up
  - **When** PayLink calculates the service fee
  - **Then** it applies **1.5% of the payment amount**, with a minimum fee of **1 EGP**.

- **AC-18.3 (Internet Fee):**
  - **Given** that the customer is paying an internet bill
  - **When** the bill amount is up to and including **200 EGP**
  - **Then** the service fee is **2 EGP**.
  - **Given** that the bill amount is above **200 EGP**
  - **When** PayLink calculates the service fee
  - **Then** the service fee is **4 EGP**.

- **AC-18.4 (Promotion):**
  - **Given** that an active promotion applies to the selected biller and the current date is within its configured start and end dates
  - **When** PayLink calculates the service fee
  - **Then** the service fee is **0 EGP** for that biller during the promotion period.

- **AC-18.5 (Total Before Payment):**
  - **Given** that the bill amount and service fee have been calculated
  - **When** PayLink displays the payment summary
  - **Then** it shows the bill amount, service fee, and total amount before the customer confirms payment.

---

#### US-19: Agent Pays on Behalf of a Customer
- **Requirement Ref:** FR-17
- **Priority:** Should
- **Lifecycle Module:** Fees and Commissions

**User Story:**
> **As a** PayLink agent,  
> **I want to** pay a customer's bill through my agent terminal,  
> **So that** I can provide bill-payment services and receive the applicable commission.

**Acceptance Criteria:**

- **AC-19.1 (Initiate Payment for a Customer):**
  - **Given** that an agent is authenticated and the customer provides the required bill details
  - **When** the agent initiates a payment on behalf of that customer
  - **Then** PayLink creates the payment associated with the customer and records the agent who facilitated it.

- **AC-19.2 (Commission Calculation):**
  - **Given** that the payment was facilitated by an agent
  - **When** the payment reaches `Completed`
  - **Then** PayLink calculates the agent commission as **40% of the service fee**.

- **AC-19.3 (Commission Credit):**
  - **Given** that the agent-facilitated payment has completed successfully
  - **When** PayLink records the financial settlement
  - **Then** it credits the calculated commission to the agent's wallet.

- **AC-19.4 (Payment Does Not Complete):**
  - **Given** that the agent-facilitated payment is rejected or fails
  - **When** the payment does not reach `Completed`
  - **Then** no commission is credited to the agent's wallet.

---

#### US-20: Reject Payments Above Allowed Limits
- **Requirement Ref:** FR-18
- **Priority:** Must
- **Lifecycle Module:** Fraud Checks

**User Story:**
> **As a** PayLink customer,  
> **I want** the system to validate payment amounts against my single-payment and daily limits,  
> **So that** payments exceeding the allowed limits are rejected with a clear reason.

**Acceptance Criteria:**

- **AC-20.1 (Single-Payment Maximum):**
  - **Given** that the customer initiates a payment above **10,000 EGP**
  - **When** PayLink validates the payment amount
  - **Then** it rejects the payment and returns a clear reason indicating that the single-payment limit was exceeded.

- **AC-20.2 (Basic Account Daily Limit):**
  - **Given** that the customer has a basic verification level and the payment would exceed the daily limit of **5,000 EGP**
  - **When** PayLink validates the payment
  - **Then** it rejects the payment and explains that the daily limit was exceeded.

- **AC-20.3 (Verified Account Daily Limit):**
  - **Given** that the customer has a verified account and the payment would exceed the daily limit of **30,000 EGP**
  - **When** PayLink validates the payment
  - **Then** it rejects the payment and explains that the daily limit was exceeded.

- **AC-20.4 (Payment Within Limits):**
  - **Given** that the payment amount is within the applicable single-payment and daily limits
  - **When** PayLink performs the limit validation
  - **Then** the payment passes this validation and may proceed to the remaining checks.

- **AC-20.5 (Rejected Payment Safety):**
  - **Given** that a payment is rejected during the initial validation
  - **When** PayLink records the rejection
  - **Then** the payment moves to `Rejected` and no funds are held for that payment.

---

#### US-21: Detect Excessive Payment Velocity
- **Requirement Ref:** FR-19
- **Priority:** Should
- **Lifecycle Module:** Fraud Checks

**User Story:**
> **As a** PayLink system operator,  
> **I want** the system to detect when an account initiates more than five payments within 60 seconds,  
> **So that** the account can be blocked temporarily to reduce suspicious activity.

**Acceptance Criteria:**

- **AC-21.1 (Velocity Threshold):**
  - **Given** that an account initiates more than **5 payments within 60 seconds**
  - **When** PayLink evaluates the account's payment activity
  - **Then** it blocks the account for **10 minutes**.

- **AC-21.2 (Activity Within the Threshold):**
  - **Given** that an account initiates no more than 5 payments within 60 seconds
  - **When** PayLink evaluates the account's payment activity
  - **Then** this velocity rule does not block the account.

- **AC-21.3 (Blocked Account):**
  - **Given** that an account is blocked by the velocity rule
  - **When** the account attempts another payment during the 10-minute block period
  - **Then** PayLink rejects the attempt and informs the user that the account is temporarily blocked.

- **AC-21.4 (Block Expiration):**
  - **Given** that the 10-minute blocking period has elapsed
  - **When** the account attempts a payment
  - **Then** PayLink allows the account to proceed to the normal payment validations, provided no other blocking condition exists.

---

#### US-22: Search Payment by Reference
- **Requirement Ref:** FR-20
- **Priority:** Must
- **Lifecycle Module:** Payment Processing

**User Story:**
> **As a** PayLink support employee,  
> **I want to** search for a payment using its unique reference,  
> **So that** I can inspect its full history and help resolve customer inquiries.

**Acceptance Criteria:**

- **AC-22.1 (Successful Search):**
  - **Given** that a support employee is authenticated and provides an existing payment reference
  - **When** the employee searches for the payment
  - **Then** PayLink returns the matching payment details.

- **AC-22.2 (Full Payment History):**
  - **Given** that the payment exists
  - **When** the support employee opens its details
  - **Then** PayLink displays its current state and recorded state-transition history.

- **AC-22.3 (Unknown Reference):**
  - **Given** that the support employee enters a reference that does not match any payment
  - **When** PayLink performs the search
  - **Then** it displays a clear message that no payment was found.

- **AC-22.4 (Access Restriction):**
  - **Given** that a user is not authorized as a support employee
  - **When** they attempt to access the support payment-search function
  - **Then** PayLink denies access.

---

#### US-23: Block and Unblock an Account
- **Requirement Ref:** FR-21
- **Priority:** Should
- **Lifecycle Module:** Accounts and Wallet

**User Story:**
> **As a** PayLink support employee,  
> **I want to** block or unblock a customer account,  
> **So that** I can help protect accounts and restore access when appropriate.

**Acceptance Criteria:**

- **AC-23.1 (Block an Account):**
  - **Given** that a support employee is authenticated and selects an existing account
  - **When** the employee requests to block the account
  - **Then** PayLink changes the account status to `BLOCKED`.

- **AC-23.2 (Blocked Account Restriction):**
  - **Given** that an account is blocked
  - **When** its owner attempts to initiate a payment
  - **Then** PayLink prevents the payment from proceeding and provides a clear reason.

- **AC-23.3 (Unblock an Account):**
  - **Given** that a support employee is authenticated and selects a blocked account
  - **When** the employee requests to unblock it
  - **Then** PayLink changes the account status to `ACTIVE`.

- **AC-23.4 (Unauthorized Action):**
  - **Given** that a user is not authorized as a support employee
  - **When** they attempt to block or unblock an account
  - **Then** PayLink denies the action.

- **AC-23.5 (Account Not Found):**
  - **Given** that the selected account does not exist
  - **When** the support employee requests a status change
  - **Then** PayLink reports that the account could not be found and makes no change.

---

**P4 User Stories (US-24 to US-30)**

#### US-24: Payment Result Notifications (SMS and Push)
- **Requirement Ref:** FR-22
- **Priority:** Must
- **Lifecycle Module:** Notifications
- **Brief Reference:** Section 2.2 Step 8, Section 3.2

**User Story:**
> **As a** customer,  
> **I want to** receive an SMS and a push message when my payment completes or fails,  
> **So that** I know the result without opening the app.

**Acceptance Criteria:**

- **AC-24.1 (Completion Notification):**
  - **Given** a payment has just transitioned to `Completed`
  - **When** the state transition is saved
  - **Then** the system sends one SMS and one push message to the customer containing the biller, the amount in exact EGP and the unique payment reference.

- **AC-24.2 (Failure Notification With Clear Reason):**
  - **Given** a payment has transitioned to `Failed`
  - **When** the state transition is saved
  - **Then** the system sends an SMS to the customer with a clear reason (for example "biller refused the payment") and confirms that no funds were deducted.

- **AC-24.3 (Unknown Is Not Reported as Failed):**
  - **Given** a payment is in `Unknown` after the 10-second biller timeout
  - **When** the customer checks the payment or the notification is generated
  - **Then** the message states that the payment is still being processed and no failure or refund message is sent.

---

#### US-25: Notification Retry
- **Requirement Ref:** FR-23
- **Priority:** Should
- **Lifecycle Module:** Notifications
- **Brief Reference:** Section 2.6, Section 2.7 #5, Section 3.2

**User Story:**
> **As a** customer,  
> **I want to** have a failed SMS or push notification retried automatically,  
> **So that** a short provider outage does not make me miss my payment receipt.

**Acceptance Criteria:**

- **AC-25.1 (Payment Unaffected by Notification Failure):**
  - **Given** the SMS provider is unavailable when a payment reaches `Completed`
  - **When** the notification is dispatched and fails
  - **Then** the payment remains `Completed`, no ledger entry is changed, and the notification is queued for retry.

- **AC-25.2 (Three Retries Then Undelivered):**
  - **Given** a notification has failed its initial send
  - **When** it is retried 3 times and every attempt fails
  - **Then** the notification is marked `undelivered` and the failure is logged, with no further retries attempted.

- **AC-25.3 (Successful Retry Stops Further Attempts):**
  - **Given** a notification is waiting for retry
  - **When** a retry succeeds and the provider answers OK
  - **Then** the notification is marked `delivered` and the retry schedule is stopped.

---

#### US-26: Edit Fee and Limit Values Without Redeploying
- **Requirement Ref:** FR-24
- **Priority:** Should
- **Lifecycle Module:** Configuration
- **Brief Reference:** Section 2.6, Section 3.2

**User Story:**
> **As an** admin,  
> **I want to** edit fee and limit values at runtime,  
> **So that** business rule changes, including promotions, take effect without a new deployment.

**Acceptance Criteria:**

- **AC-26.1 (Limit Change Takes Effect Immediately):**
  - **Given** the basic daily payment limit is configured as 5,000.00 EGP
  - **When** an admin changes it to 6,000.00 EGP and saves
  - **Then** the next payment limit check uses 6,000.00 EGP without restarting or redeploying the application.

- **AC-26.2 (Fee and Promotion Values Are Editable):**
  - **Given** the configured fee values (2.50 EGP fixed for electricity and water, 1.5% with a 1.00 EGP minimum for mobile top-up, 2.00 EGP up to 200.00 EGP and 4.00 EGP above it for internet)
  - **When** an admin edits a fee value or the start and end dates of the zero-fee promotion for one chosen biller
  - **Then** subsequent inquiries and payments use the saved values while the calculation logic itself is unchanged.

- **AC-26.3 (Invalid Values Rejected):**
  - **Given** an admin enters a negative fee, a zero or negative limit, or a promotion end date before its start date
  - **When** the admin saves the configuration
  - **Then** the change is rejected with a validation message and the previous values remain active.

- **AC-26.4 (Configuration Change Is Audited):**
  - **Given** an admin has changed a fee or limit value
  - **When** the change is saved
  - **Then** an audit record is written with the admin identity, timestamp, old value and new value.

---

#### US-27: Immutable Audit Log
- **Requirement Ref:** FR-25
- **Priority:** Must
- **Lifecycle Module:** Audit
- **Brief Reference:** Section 3.2, Section 3.3

**User Story:**
> **As a** support or compliance employee,  
> **I want to** have every money movement and administrative action written to an append-only audit log,  
> **So that** I can explain any balance or configuration change to a customer or a regulator.

**Acceptance Criteria:**

- **AC-27.1 (Money Movements Are Audited):**
  - **Given** any money movement (top-up, hold, charge, fee capture, commission payout or refund)
  - **When** the corresponding ledger entry is created
  - **Then** an audit record is saved with who performed it, when, why, the action and the linked payment reference.

- **AC-27.2 (Administrative Actions Are Audited):**
  - **Given** an admin adds, edits or disables a biller, edits a fee or limit, or a support employee approves a refund request
  - **When** the action is saved
  - **Then** an audit record is written with the actor, timestamp and reason.

- **AC-27.3 (Append-Only Log):**
  - **Given** an existing audit record
  - **When** any user attempts to edit or delete it
  - **Then** the system refuses the operation and the original record remains unchanged.

- **AC-27.4 (Audit Completeness):**
  - **Given** all financial and administrative operations in a test run
  - **When** the audit completeness check is executed across the ledger and the audit log
  - **Then** 100% of money movements and 100% of administrative actions have a matching audit record with zero gaps.

---

#### US-28: Daily Reconciliation Report
- **Requirement Ref:** FR-26
- **Priority:** Should
- **Lifecycle Module:** Reconciliation
- **Brief Reference:** Section 2.2 Step 9, Section 2.7 #7, Section 3.2

**User Story:**
> **As a** support employee,  
> **I want to** receive a daily report comparing PayLink's payments with the biller's settlement file,  
> **So that** I can find and review differences quickly.

**Acceptance Criteria:**

- **AC-28.1 (Matched Payment):**
  - **Given** a settlement file lists a payment that PayLink records as `Completed` with the same reference and amount
  - **When** the nightly reconciliation runs
  - **Then** the payment is marked matched in the reconciliation report.

- **AC-28.2 (Difference Flagged for Support):**
  - **Given** a settlement file lists a payment that PayLink records as `Failed`
  - **When** the nightly reconciliation runs
  - **Then** the payment appears as a difference in the report for support review and no automatic refund is performed.

- **AC-28.3 (Unknown Payment Resolved by Settlement File):**
  - **Given** a payment is in `Unknown` after all three retries and the settlement file does not list it
  - **When** reconciliation confirms non-receipt
  - **Then** the payment transitions to `Failed` and the held funds are released to the customer's available balance through a ledger entry.

- **AC-28.4 (Dated Daily Report):**
  - **Given** settlement files were received for a business day
  - **When** reconciliation completes for that day
  - **Then** a dated report is produced containing matched payments, differences and a total count for each biller.

---

#### US-29: Refund Request for a Completed Payment
- **Requirement Ref:** FR-27
- **Priority:** Could
- **Lifecycle Module:** Payment Processing (refund request workflow)
- **Brief Reference:** Section 2.5, Section 3.2

**User Story:**
> **As a** customer,  
> **I want to** request a refund of a completed payment,  
> **So that** I can recover money paid by mistake after support reviews the case.

**Acceptance Criteria:**

- **AC-29.1 (Request Saved as Pending):**
  - **Given** a payment in `Completed` state
  - **When** the customer submits a refund request with a reason
  - **Then** the request is saved as `pending` with the payment reference, reason and timestamp, and is visible to support.

- **AC-29.2 (Support Approval Returns Funds):**
  - **Given** a pending refund request for a completed payment
  - **When** support approves it
  - **Then** the charged amount is returned to the customer's wallet with ledger entries, a `Refund` record linked to the original payment is created, and the customer is notified; the original `Completed` state remains terminal as required by Section 2.5.

- **AC-29.3 (Refund Request Refused):**
  - **Given** a payment that is `Rejected`, `Unknown` or already `Refunded`, or a payment that already has an approved refund
  - **When** the customer submits a refund request
  - **Then** the request is refused with a clear reason and no funds or ledger entries are created.

- **AC-29.4 (Support Rejection):**
  - **Given** a pending refund request
  - **When** support rejects it with a reason
  - **Then** the request is marked `rejected`, no money is moved, and the customer is notified of the decision.

---

#### US-30: Daily Totals for Admin
- **Requirement Ref:** FR-28
- **Priority:** Could
- **Lifecycle Module:** Reporting / Admin
- **Brief Reference:** Section 3.2

**User Story:**
> **As an** admin,  
> **I want to** view daily totals for the platform,  
> **So that** I can follow revenue and operational problems without querying the database manually.

**Acceptance Criteria:**

- **AC-30.1 (Daily Totals):**
  - **Given** payments were made during a day
  - **When** the admin opens the daily summary for that day
  - **Then** the system shows total payments, fees earned in exact EGP, commissions paid in exact EGP, and failures per biller.

- **AC-30.2 (Empty Day):**
  - **Given** no payments were made on a day
  - **When** the admin opens that day's summary
  - **Then** every monetary total is shown as 0.00 EGP and each biller shows zero failures.

- **AC-30.3 (Promotion Totals):**
  - **Given** a payment was completed during a promotion with a 0.00 EGP fee
  - **When** daily totals are calculated
  - **Then** that payment is counted in total payments while fees earned increases by 0.00 EGP.

---

### 3.2 Traceability & Assignment of Team User Stories (US-01 to US-30)
In strict compliance with the Phase 1 team distribution agreement, each team member authors their designated user stories in their own feature branches. The complete traceability matrix below confirms the division of responsibilities across the entire project scope:

| Story ID | FR Ref | Functional Topic | Priority | Assigned Owner | Lifecycle Module |
|---|---|---|---|---|---|
| **US-01** | FR-1 | Register, basic verification level | **Must** | **P1 (Author)** | Accounts and Wallet |
| **US-02** | FR-2 | Upgrade to verified status (raises limits) | **Should** | **P1 (Author)** | Accounts and Wallet |
| **US-03** | FR-3 | View wallet balance (available and held) | **Must** | **P1 (Author)** | Accounts and Wallet |
| **US-04** | FR-3 | View transaction history | **Must** | **P1 (Author)** | Accounts and Wallet |
| **US-05** | FR-4 | Top up wallet by simulated card | **Must** | **P1 (Author)** | Accounts and Wallet |
| **US-06** | FR-4 | Top up wallet by agent cash | **Must** | **P1 (Author)** | Accounts and Wallet |
| **US-07** | FR-5 | Ledger entry for every balance change | **Must** | **P1 (Author)** | Accounts and Wallet |
| **US-08** | FR-6 | Admin adds, edits, or disables a biller | **Must** | **P1 (Author)** | Biller Catalog |
| **US-09** | FR-7 | Customer views billers and required fields | **Must** | **P1 (Author)** | Biller Catalog |
| *US-10* | FR-8 | Bill inquiry: amount, fee, and total | Must | P2 | Payment Processing |
| *US-11* | FR-9 | Pay a bill from wallet | Must | P2 | Payment Processing |
| *US-12* | FR-10 | Idempotency key returns original result | Must | P2 | Payment Processing |
| *US-13* | FR-11 | Payment strictly follows lifecycle states | Must | P2 | Payment Processing |
| *US-14* | FR-12 | Funds held before biller call; released on fail | Must | P2 | Payment Processing |
| *US-15* | FR-13 | Timeout becomes Unknown; re-queried by retries | Must | P2 | Payment Processing |
| *US-16* | FR-14 | TopUpNet callback handling; ignore duplicates | Must | P2 | Biller Integration |
| *US-17* | FR-15 | Support 3 billers with distinct formats | Must | P3 | Biller Integration |
| *US-18* | FR-16 | Fee calculation (fixed, %, tiered, promotion) | Must | P3 | Fees and Commissions |
| *US-19* | FR-17 | Agent pays on behalf of customer (40% commission)| Should | P3 | Fees and Commissions |
| *US-20* | FR-18 | Payment above single/daily limit rejected | Must | P3 | Fraud Checks |
| *US-21* | FR-19 | Velocity rule: >5 payments in 60s blocks 10 min | Should | P3 | Fraud Checks |
| *US-22* | FR-20 | Support searches payment by reference & history | Must | P3 | Payment Processing |
| *US-23* | FR-21 | Support blocks and unblocks an account | Should | P3 | Accounts and Wallet |
| *US-24* | FR-22 | SMS and push notification on completion/failure | Must | P4 | Notifications |
| *US-25* | FR-23 | Failed notification retried 3 times then undelivered | Should | P4 | Notifications |
| *US-26* | FR-24 | Admin edits fees and limits without redeploy | Should | P4 | Configuration |
| *US-27* | FR-25 | Audit log for money movements and admin actions | Must | P4 | Audit |
| *US-28* | FR-26 | Daily reconciliation report from settlement file | Should | P4 | Reconciliation |
| *US-29* | FR-27 | Customer requests refund; support approves | Could | P4 | Payment Processing |
| *US-30* | FR-28 | Admin views daily totals dashboard | Could | P4 | Reporting / Admin |

---

## Section 4: Non-Functional Requirements

The following seven non-functional requirements define the quality attributes of the PayLink platform. Each requirement specifies a precise, numerically verifiable target and a concrete measurement methodology for Phase 1 and Phase 2 testing.

```
====================================================================================================
NFR-1: Financial Correctness & Concurrency Safety
====================================================================================================
Quality Attribute:  Correctness / Transactional Integrity
Target Metric:      0 double charges and 0 negative balances across all concurrency and duplicate tests.
Context & Rationale: Under high load or race conditions (e.g., twin requests submitted simultaneously
                    from mobile app and POS terminal against a wallet with only enough funds for one),
                    the system must ensure that exactly one transaction succeeds and the other is
                    rejected. Under no circumstances may a wallet balance drop below 0.00 EGP.
Measurement Method: Automated concurrency integration test using parallel execution threads:
                    - Execute 50 concurrent payment requests of 100.00 EGP against a wallet holding exactly 100.00 EGP.
                    - Submit identical requests with identical idempotency keys simultaneously.
                    - Query database to assert: exactly 1 payment in Completed, 49 in Rejected,
                      wallet available balance = 0.00 EGP, wallet held balance = 0.00 EGP,
                      and 0 ledger balance discrepancies.
====================================================================================================

====================================================================================================
NFR-2: High-Throughput Performance
====================================================================================================
Quality Attribute:  Performance / Throughput
Target Metric:      100 payments per second sustained continuously for 1 minute (60 seconds)
                    against mock billers, with 95th percentile response time (p95) <= 2.0 seconds.
Context & Rationale: Month-end billing spikes create concentrated transaction bursts across Egypt.
                    The backend must sustain high throughput without thread exhaustion, database
                    deadlocks, or connection pool degradation.
Measurement Method: Load testing tool (e.g., k6 or Apache JMeter) executing an end-to-end payment
                    pipeline (inquiry -> hold -> biller call -> confirmation) continuously for 60 seconds
                    against simulated low-latency mock billers (ElectroCo under 1s). The test harness
                    measures throughput rate and latency percentiles.
====================================================================================================

====================================================================================================
NFR-3: Fault Isolation & Biller Resilience
====================================================================================================
Quality Attribute:  Resilience / Availability
Target Metric:      100% fault isolation: an outage, 10-second timeout, or complete failure of one
                    biller must cause 0 payment failures and <= 10% latency deviation for payments
                    destined for other operational billers.
Context & Rationale: External utility billers operate independently. If AquaCo or TopUpNet is down
                    or experiencing network timeouts, electricity bill payments to ElectroCo must
                    continue operating seamlessly without thread pool starvation.
Measurement Method: Automated resilience test suite:
                    - Configure AquaCo mock server to inject 100% HTTP 500 errors and 15-second timeouts.
                    - Concurrently send 50 payments to AquaCo and 50 payments to ElectroCo.
                    - Verify: 100% of ElectroCo payments complete successfully with standard latency;
                      100% of AquaCo payments transition gracefully to Failed or Unknown without
                      blocking the application runtime or exhausting connection pools.
====================================================================================================

====================================================================================================
NFR-4: Modifiability & Biller Extensibility
====================================================================================================
Quality Attribute:  Modifiability / Maintainability
Target Metric:      Adding a new biller or applying an external API contract change (such as ElectroCo v2)
                    touches 0 lines of code outside the Biller Integration module and configuration files.
Context & Rationale: Business growth requires onboarding dozens of utility companies and absorbing
                    inevitable external API changes without risking regressions in core wallet,
                    payment orchestration, or ledger modules.
Measurement Method: Automated Git diff analysis during Phase 2 change request evaluation:
                    - Implement new biller adapter or update ElectroCo to v2 (field name changes,
                      pounds to piasters conversion, request signing).
                    - Inspect `git diff --stat` to verify that 100% of modified and newly created source
                      files are strictly confined to `src/biller_integration/` and configuration files.
                    - Core modules (`accounts`, `wallet`, `payment_processing`, `fees`) show 0 diffs.
====================================================================================================

====================================================================================================
NFR-5: Comprehensive Financial & Administrative Auditability
====================================================================================================
Quality Attribute:  Auditability / Traceability
Target Metric:      100% of money movements and 100% of administrative privilege actions produce an
                    immutable audit log entry detailing who, when, what, and why.
Context & Rationale: Financial regulatory compliance mandates an unbroken chain of custody. Any fund
                    transfer, hold reservation, fee capture, commission payout, refund, or configuration
                    change must be permanently traceable.
Measurement Method: Automated test assertion executed across the complete test suite:
                    - Run all functional integration tests.
                    - Execute verification script comparing total financial events against total rows
                      inserted into `ledger_entries` and `audit_log`.
                    - Assert 0 untracked monetary operations and 0 untracked administrative modifications.
====================================================================================================

====================================================================================================
NFR-6: Testability & Domain Test Coverage
====================================================================================================
Quality Attribute:  Testability / Maintainability
Target Metric:      At least 70% line coverage on domain business logic, verified and enforced in the
                    automated CI/CD pipeline on every commit.
Context & Rationale: In a financial system, untested edge cases lead directly to financial loss and
                    regulatory sanctions. A continuous quality gate prevents code degradation.
Measurement Method: GitHub Actions CI workflow runs unit and integration test suites with coverage
                    tooling (e.g., JaCoCo / pytest-cov / Coverlet). The pipeline automatically fails
                    if line coverage across domain packages (`accounts`, `wallet`, `payment`, `fees`,
                    `fraud`) falls below 70.0%.
====================================================================================================

====================================================================================================
NFR-7: Rate Limiting & Velocity Security
====================================================================================================
Quality Attribute:  Security / Fraud Prevention
Target Metric:      Any account submitting more than 5 payments in a 60-second window is automatically
                    blocked from initiating further payments for exactly 10 minutes (600 seconds).
Context & Rationale: Fraudsters and compromised customer devices may attempt automated credential
                    stuffing, card testing, or rapid wallet draining. The system must enforce immediate
                    temporary locking.
Measurement Method: Automated integration security test:
                    - Submit 5 successful/valid payment requests from account A within 30 seconds.
                    - Submit a 6th payment request at second 35.
                    - Verify the 6th request is rejected with HTTP 429 Too Many Requests / 403 Forbidden
                      with reason "Account temporarily blocked due to velocity limit".
                    - Attempt a 7th payment at minute 5; verify it remains blocked.
                    - Simulate clock advance past 10 minutes; verify account automatically unblocks.
====================================================================================================
```

---

## Section 5: Requirements Priorities (MoSCoW Matrix)

To ensure that core business value and system stability are achieved first, all 28 Functional Requirements defined in the professor's assignment brief are prioritized using the MoSCoW methodology. 

**Mandatory Integrity Rule:** Every requirement designated as **Must** in the original assignment brief remains strictly **Must** in this specification. No requirement has been downgraded or removed.

| Requirement ID | Requirement Description | MoSCoW Priority | Brief Category | Business Justification & Technical Impact |
|---|---|---|---|---|
| **FR-1** | Customer registration with basic verification level | **Must** | Core Accounts | Essential entry point for onboarding users and provisioning initial wallets. |
| **FR-2** | Upgrade customer to verified level (raises limits) | **Should** | Accounts | High business value for high-volume users; basic functionality works without it. |
| **FR-3** | View wallet balance (available & held) and history | **Must** | Wallet Core | Mandatory financial transparency; users must know their spendable balance. |
| **FR-4** | Top up wallet (simulated card or agent cash) | **Must** | Wallet Core | Critical; without wallet top-ups, users cannot fund bill payments. |
| **FR-5** | Ledger entry for every balance change | **Must** | Financial Integrity | Foundational architectural requirement; guarantees auditability and 0 balance drift. |
| **FR-6** | Admin adds, edits, and disables billers and services | **Must** | Catalog Core | Critical for catalog maintenance and operational disabling of failing billers. |
| **FR-7** | Customer views billers and required input fields | **Must** | Catalog Core | Essential user interaction; customers must know what fields to supply for inquiry. |
| **FR-8** | Bill inquiry: amount, fee, and total before payment | **Must** | Payment Core | Legal and regulatory requirement; customers must consent to total charges. |
| **FR-9** | Pay a bill from wallet | **Must** | Payment Core | Primary business capability of the PayLink platform. |
| **FR-10** | Idempotency key returns original result on repeat | **Must** | Concurrency Safety | Mandatory network safety; prevents double charges during network retries. |
| **FR-11** | Payment strictly follows defined lifecycle states | **Must** | Core Domain | Preserves deterministic payment state machine; prevents illegal state skips. |
| **FR-12** | Funds held before biller call; released on failure | **Must** | Two-Phase Safety | Core financial safeguard; reserves money without premature charging. |
| **FR-13** | Timeout becomes Unknown; re-queried by retry rules | **Must** | Resilience | Prevents premature refund or charge when external biller latency spikes. |
| **FR-14** | TopUpNet asynchronous callback; ignore duplicates | **Must** | Biller Integration | Required to support asynchronous biller protocol safely. |
| **FR-15** | Support at least 3 distinct billers (ElectroCo, AquaCo, TopUpNet) | **Must** | Biller Integration | Core project requirement demonstrating heterogeneous protocol adaptation. |
| **FR-16** | Service fee calculation rules including promotion | **Must** | Revenue Engine | Core revenue generation logic and promotional campaign support. |
| **FR-17** | Agent pays for customer and earns 40% commission | **Should** | Commercial Network | Important commercial feature for retail network expansion. |
| **FR-18** | Rejection of payments above single/daily limits | **Must** | Compliance / Fraud | Mandatory regulatory limit enforcement (Basic 5,000 / Verified 30,000 EGP). |
| **FR-19** | Velocity rule: >5 payments in 60s blocks 10 min | **Should** | Fraud Defense | High security value preventing brute-force and rapid wallet draining. |
| **FR-20** | Support employee searches payment & full history | **Must** | Operations / Care | Essential customer service tool to remediate disputed or stuck payments. |
| **FR-21** | Support employee blocks and unblocks an account | **Should** | Operations / Care | Operational security control for compromised customer accounts. |
| **FR-22** | SMS and push notification on completion/failure | **Must** | User Communication | Mandatory receipt delivery keeping customer informed of transaction results. |
| **FR-23** | Failed notification retried 3 times then undelivered | **Should** | Notification Robustness | Enhances communication resilience without blocking payment completion. |
| **FR-24** | Admin edits fee and limit values without redeploy | **Should** | Modifiability | High operational agility; enables instant fee adjustments and promo launches. |
| **FR-25** | Audit log for money movements and admin actions | **Must** | Compliance / Audit | Mandatory compliance requirement for regulatory reporting and forensic analysis. |
| **FR-26** | Daily reconciliation report from settlement file | **Should** | Nightly Settlement | Essential accounting control comparing internal records with biller settlement. |
| **FR-27** | Customer requests refund; support approves | **Could** | Dispute Management | Value-add exception handling for completed payments; can be manual in early phase. |
| **FR-28** | Admin views daily totals dashboard | **Could** | Executive Analytics | Business visibility feature; operational reporting can initially rely on SQL queries. |

---

## Section 6: Shared Glossary & Business Rules Reference

To ensure 100% conceptual consistency across requirements, class diagrams, sequence diagrams, and database schemas, the team adheres strictly to the shared glossary and numerical business rules defined in the brief.

### 6.1 Shared Glossary
1. **Customer:** An authenticated individual account holder who maintains a digital wallet in EGP and uses PayLink to inquire about and pay utility bills.
2. **Agent:** A trusted commercial partner (small shop, kiosk) equipped with a PayLink terminal who accepts physical cash from walk-in customers to execute wallet top-ups or bill settlements on their behalf.
3. **Admin:** A privileged system operator responsible for catalog management, fee/limit configuration, and platform monitoring.
4. **Support Employee:** A customer care representative who investigates transaction histories, assists customers with payment issues, approves valid refunds, and manages account blocks.
5. **Biller:** An external utility enterprise (e.g., electricity, water, telecom, internet provider) that generates customer bills and accepts digital settlement payments.
6. **Wallet:** A digital financial account held in Egyptian Pounds (EGP) tied to a customer or agent, featuring an available balance and a held balance.
7. **Ledger Entry:** An immutable, append-only record of a financial transaction. A wallet's balance is strictly the sum of its historical ledger entries; balances are never overwritten directly.
8. **Hold:** An atomic financial reservation that locks a specified amount of money from a customer's available balance to a held balance while external biller confirmation is pending.
9. **Payment:** The end-to-end business transaction representing a customer's bill settlement attempt, governed strictly by the payment lifecycle state machine.
10. **Service Fee:** The operational fee charged by PayLink to the customer on each bill payment transaction.
11. **Commission:** The commercial remuneration (40% of the service fee) credited to an agent's wallet when a payment is processed through the agent's terminal.
12. **Idempotency Key:** A unique cryptographic client-generated identifier attached to a payment request ensuring that duplicate network submissions execute exactly once.
13. **Settlement File:** A structured electronic batch file transmitted daily by a biller detailing all payments received and processed on the biller's side during the billing cycle.
14. **Reconciliation:** The automated nightly process of comparing PayLink's internal payment records against the biller's settlement file to detect and flag discrepancies.
15. **Refund:** The financial operation of returning held or previously captured funds to a customer's available wallet balance following a failed, rejected, or disputed payment.

### 6.2 Standard Payment Lifecycle States
Every payment transaction is in exactly one state at any moment. Allowed states are spelled strictly as defined in Section 2.5 of the student brief:
- `Initiated`: Payment request received, undergoing validation, limit checks, and fraud screening.
- `FundsHeld`: Fraud checks passed; funds reserved from available balance into held balance.
- `SentToBiller`: Payment dispatch message transmitted to the external biller adapter.
- `Completed`: Biller confirmed payment receipt; held funds captured permanently as final charge. *(Final state)*
- `Failed`: Biller explicitly refused payment, or reconciliation confirmed non-receipt; held funds released.
- `Unknown`: Biller call timed out (>10s) with no response; awaiting background retries or nightly reconciliation.
- `Rejected`: Pre-checks failed (insufficient balance, limit exceeded, fraud trigger); no funds held. *(Final state)*
- `Refunded`: Previously held or captured funds returned to wallet; ledger credit recorded. *(Final state)*

### 6.3 Numerical Business Rules (Strict Brief Values)
*No team member or AI assistant may alter, round, or invent values for these rules.*
- **Currency & Precision:** Egyptian Pounds (EGP). All monetary amounts stored and calculated using exact decimal arithmetic (`DECIMAL(12,2)`), never floating-point types.
- **Daily Payment Limit:** 
  - `Basic` Accounts: Maximum **5,000.00 EGP** per calendar day.
  - `Verified` Accounts: Maximum **30,000.00 EGP** per calendar day.
- **Single Payment Limits:** Minimum **5.00 EGP**, Maximum **10,000.00 EGP**.
- **Service Fees:**
  - Electricity & Water: Fixed **2.50 EGP** per bill payment.
  - Mobile Top-Up: **1.5%** of the bill amount, with a minimum fee of **1.00 EGP**.
  - Internet Bills: Tiered fee: **2.00 EGP** for bill amounts up to 200.00 EGP; **4.00 EGP** for bill amounts above 200.00 EGP.
- **Promotional Fee Waiver:** During an active promotion period, the service fee is **0.00 EGP** for one designated biller (governed by configurable start and end dates).
- **Agent Commission:** Exactly **40%** of the earned service fee, credited to the agent's wallet upon payment completion.
- **Velocity Rule:** Submitting more than **5 payments in 60 seconds** from a single account triggers an automatic account block lasting **10 minutes** (600 seconds).
- **Biller Timeout:** If a live biller fails to respond within **10 seconds**, the payment state immediately transitions to `Unknown`.
- **Unknown Payment Retries:** A payment in `Unknown` state is re-queried up to **3 times** at progressive intervals: after **1 minute**, after **5 minutes**, and after **15 minutes**. If still unresolved, it awaits nightly settlement reconciliation.
- **Notification Retries:** A failed SMS or email notification is retried **3 times** before being permanently marked as `undelivered`.

---

## Section 7: Questions and Ambiguities Log

During requirements analysis and system design, the team and AI assistants identified several ambiguities and edge cases in the assignment brief. Below is the official log of questions, analysis, decisions taken, and items requiring confirmation.

```
====================================================================================================
Question ID:   Q-01
Topic:         Account Verification Workflow
Brief Context: FR-1 and FR-2 state that a customer registers at "basic" verification level and can
               be upgraded to "verified" which raises limits from 5,000 EGP to 30,000 EGP/day.
               The brief does not state whether this upgrade is fully automated or manually approved.
Ambiguity:     Can a basic account be upgraded automatically upon submitting KYC documents, or does
               it require human approval by an Admin or Support employee?
Decision Taken:
  1. For Phase 1 specification and Phase 2 backend implementation, a customer submits a valid
     14-digit Egyptian National ID and ID card image.
  2. To support automated end-to-end integration testing and CI pipelines, an automated KYC
     validation service immediately verifies the format, uniqueness, and simulated validity of the
     National ID, setting status to "verified" immediately upon successful submission.
  3. In addition, an administrative API endpoint (PUT /admin/customers/{id}/verify) is provided
     so that Admin or Support employees can manually review, approve, or reject pending verifications.
Rationale:     Automated verification enables repeatable CI/CD test automation, while administrative
               endpoints satisfy operational governance requirements.
Status:        DECIDED (Recommended for human/TA confirmation).
====================================================================================================

====================================================================================================
Question ID:   Q-02
Topic:         Daily Limit Calculation Scope
Brief Context: Section 2.6 establishes a daily payment limit of 5,000 EGP (Basic) and 30,000 EGP (Verified).
Ambiguity:     Is the daily limit accumulated strictly from payments in "Completed" state, or does
               it also include payments currently in "FundsHeld", "SentToBiller", and "Unknown"?
Decision Taken:
  1. To prevent limit circumvention through concurrent requests or pending transactions, the daily
     limit calculation aggregates all payments initiated within the current calendar day (00:00:00 to
     23:59:59 Egypt Standard Time, UTC+2) that are in any of the following states:
     `Completed`, `FundsHeld`, `SentToBiller`, and `Unknown`.
  2. If a payment transitions to `Failed` or `Rejected`, its amount is immediately released and
     no longer consumes the daily limit quota.
Rationale:     If only "Completed" payments counted, a basic customer could initiate six concurrent
               payments of 5,000 EGP simultaneously while in "FundsHeld", exceeding the daily limit
               six-fold before any single payment completed.
Status:        DECIDED (Essential financial risk mitigation).
====================================================================================================

====================================================================================================
Question ID:   Q-03
Topic:         System Recovery for In-Flight Holds Post-Crash
Brief Context: Step 5 of the payment lifecycle reserves funds in "FundsHeld" before contacting the biller.
Ambiguity:     What happens to customer funds locked in "FundsHeld" if the PayLink application server
               crashes or restarts between Step 5 (Hold) and Step 6 (Call the biller)?
Decision Taken:
  1. A background startup recovery worker inspects all payments residing in `FundsHeld` state upon
     system initialization or via periodic health polling.
  2. If a payment has remained in `FundsHeld` for longer than 60 seconds without a dispatch timestamp
     recorded in the biller integration log, the system concludes the request was never transmitted.
  3. The recovery worker triggers the release transition (`FundsHeld -> Failed -> Refunded`),
     unlocking the hold in the ledger, restoring the customer's available balance, and sending an SMS.
Rationale:     Guarantees that customer funds are never indefinitely stranded due to infrastructure
               restarts or network partitions occurring prior to biller dispatch.
Status:        DECIDED.
====================================================================================================

====================================================================================================
Question ID:   Q-04
Topic:         Refund Authorization and Applicable States
Brief Context: The brief mentions two refund concepts: (1) automated hold release on payment failure
               (section 2.5), and (2) FR-27: "A customer can request a refund of a completed payment;
               support approves it".
Ambiguity:     Who authorizes refunds, and from which lifecycle states are refunds permitted?
Decision Taken:
  1. Automated Hold Release (`Failed -> Refunded`): When an external biller explicitly refuses a
     payment or when nightly reconciliation proves an `Unknown` payment was never received, the system
     automatically transitions the payment to `Refunded` and releases the held ledger funds without
     requiring human intervention.
  2. Manual Refund for Completed Payments (FR-27): If a payment is in `Completed` state (e.g., customer
     claims meter number was mistyped or bill was already paid elsewhere), only a Support Employee or
     Admin can approve the refund. The refund creates a formal dispute ticket, and upon approval,
     creates a compensatory ledger credit entry to the customer's wallet.
  3. Strict Prohibition: Payments in `Unknown` state can NEVER be refunded automatically or manually
     until definitive proof of non-receipt is established via retries or nightly settlement reconciliation.
Rationale:     Strictly adheres to Section 2.5 ("A payment in Unknown is never refunded automatically:
               money is only returned once the system is sure the biller did not receive it").
Status:        DECIDED.
====================================================================================================

====================================================================================================
Question ID:   Q-05
Topic:         Derivation of Held Balance from the Ledger
Brief Context: The team distribution document states: "Held balance must be derived from the ledger".
Ambiguity:     Traditional accounting ledgers record permanent credits and debits. How should transient
               holds be modeled in an append-only ledger?
Decision Taken:
  1. The `ledger_entries` table includes a `balance_type` column (`AVAILABLE` vs `HELD`) and an
     `operation_type` column (`TOPUP`, `PAYMENT_HOLD`, `HOLD_RELEASE`, `PAYMENT_SETTLE`, `FEE_CHARGE`,
     `COMMISSION_CREDIT`, `REFUND`).
  2. Reserving funds inserts a ledger debit to `AVAILABLE` balance and a ledger credit to `HELD` balance.
  3. Releasing a failed hold inserts a debit to `HELD` balance and a credit to `AVAILABLE` balance.
  4. Finalizing a payment inserts a debit to `HELD` balance, a debit for the service fee, and credits
     to PayLink's fee revenue account (and agent commission).
  5. Current `available_balance` and `held_balance` are mathematically computed by summing ledger
     entries grouped by `balance_type`.
Rationale:     Maintains strict double-entry ledger purity without violating the append-only constraint.
Status:        DECIDED (Reflected in Section 4 and ER diagram).
====================================================================================================

====================================================================================================
Question ID:   Q-06
Topic:         Agent Float Accounting on Cash Top-Ups
Brief Context: FR-4 states: "A customer can top up the wallet (simulated card or agent cash)".
Ambiguity:     When an agent deposits cash into a customer's wallet, does the system debit an agent
               prepaid float account, or does it record an unbacked cash receivable?
Decision Taken:
  1. In commercial agency banking, agents maintain a prepaid agent wallet (float). When accepting cash,
     the agent's wallet is debited by the deposit amount, and the customer's wallet is credited.
  2. For Phase 1 requirements and Phase 2 testing, if an agent has insufficient float balance, the
     cash top-up is rejected. For simple mock testing, an agent top-up endpoint allows depositing cash
     by referencing the agent ID, creating an explicit credit ledger entry tied to the agent's identifier.
Rationale:     Prevents unauthorized creation of unbacked electronic money while preserving simple
               mechanisms for automated test suites.
Status:        PROPOSED (Pending confirmation from team/TA).
====================================================================================================

====================================================================================================
Question ID:   Q-07
Topic:         Interaction Between Global Bounds and Biller Service Bounds
Brief Context: Section 2.6 specifies global single payment bounds of 5.00 EGP to 10,000.00 EGP.
               Section 3.1 states biller catalog services can configure min and max amounts.
Ambiguity:     If a biller service configures a min or max amount, which rule takes precedence?
Decision Taken:
  1. The global limits (5.00 EGP minimum, 10,000.00 EGP maximum) serve as hard platform guardrails.
  2. An individual biller service may specify tighter bounds (e.g., minimum 20.00 EGP for Internet,
     or maximum 3,000.00 EGP for mobile top-up), but can never configure a minimum below 5.00 EGP
     or a maximum above 10,000.00 EGP.
  3. Pre-payment validation checks the payment amount against both the biller service bounds and the
     customer's daily verification limit.
Rationale:     Guarantees systemic compliance while respecting external biller operational constraints.
Status:        DECIDED.
====================================================================================================

====================================================================================================
Question ID:   Q-08
Topic:         Agent Commission Calculation During Promotional Fee Waivers
Brief Context: Section 2.6 states: "During a promotion period the fee is 0 for one chosen biller"
               and "Agent commission: 40% of the service fee, credited to the agent's wallet".
Ambiguity:     If a customer pays a promotional bill with a 0.00 EGP service fee through an agent,
               does the agent receive 0.00 EGP commission, or does PayLink pay a subsidized commission?
Decision Taken:
  1. In strict adherence to the formula "40% of the service fee", when the service fee is 0.00 EGP,
     the calculated agent commission is mathematically 0.00 EGP (0.40 * 0.00 = 0.00 EGP).
  2. The system records 0.00 EGP commission and does not generate a commission ledger entry.
Rationale:     Strictly adheres to the written mathematical formula in the brief without inventing
               unauthorized promotional subsidy mechanisms.
Status:        DECIDED (Documented for team/professor verification).
====================================================================================================
```

---
*End of Requirements Specification Document — Authored by Person 1 (P1)*