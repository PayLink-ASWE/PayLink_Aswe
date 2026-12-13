# PayLink – User Stories (US-01 to US-30)

**Project:** PayLink – Utility Bill-Payment & Digital Wallet Backend  
**Document:** Functional Requirements Specification (Phase 1 Deliverable)  
**Author / Role:** Person 1 (P1 – Product & Requirements Lead), Person 2 (P2 – Architecture Lead, Core Domain), Person 3 (P3 – Payment Flows & Interaction Design) and Person 4 (P4 – Quality & DevOps Lead)  
**Assigned Scope:** FR-1 to FR-7 (P1 – Accounts, Wallet & Biller Catalog), FR-8 to FR-14 (P2 – Payment Core Domain & Biller Integration), FR-15 to FR-21 (P3 – Biller Integration, Fees & Commissions, Fraud Checks, Payment Processing & Account Controls) and FR-22 to FR-28 (P4 – Notifications, Configuration, Audit, Reconciliation, Refund Requests & Reporting)  
**Specification Reference:** Student Brief Sections 2.2–2.6, 3.1 & 3.2  

---

## 1. Traceability Summary

| Story ID | Requirement Ref | Priority | Functional Topic | Lifecycle Module | Brief Source Section |
|---|---|---|---|---|---|
| **US-01** | FR-1 | **Must** | Register, basic level | Accounts and Wallet | Section 3.2 |
| **US-02** | FR-2 | **Should** | Upgrade to verified | Accounts and Wallet | Section 3.2 |
| **US-03** | FR-3 | **Must** | View balance (available and held) | Accounts and Wallet | Section 3.2 |
| **US-04** | FR-3 | **Must** | View transaction history | Accounts and Wallet | Section 3.2 |
| **US-05** | FR-4 | **Must** | Top up by card (simulated) | Accounts and Wallet | Section 3.2 |
| **US-06** | FR-4 | **Must** | Top up by agent cash | Accounts and Wallet | Section 3.2 |
| **US-07** | FR-5 | **Must** | Ledger entry for every balance change | Accounts and Wallet | Section 3.2 |
| **US-08** | FR-6 | **Must** | Admin adds, edits or disables a biller | Biller Catalog | Section 3.2 |
| **US-09** | FR-7 | **Must** | Customer views billers and required fields | Biller Catalog | Section 3.2 |
| **US-10** | FR-8 | **Must** | Bill inquiry (amount, fee, total) | Payment Processing | Section 2.2 Step 2–3, Section 2.6 |
| **US-11** | FR-9 | **Must** | Pay a bill from wallet | Payment Processing | Section 2.2 Step 1–8, Section 2.6 |
| **US-12** | FR-10 | **Must** | Idempotency key returns original result | Payment Processing | Section 2.3, Section 2.7 #1 |
| **US-13** | FR-11 | **Must** | Payment follows the defined lifecycle only | Payment Processing | Section 2.5, Section 3.1 |
| **US-14** | FR-12 | **Must** | Funds held before biller call; released on failure | Payment Processing | Section 2.2 Step 5, Section 2.5, Section 2.7 #3 |
| **US-15** | FR-13 | **Must** | Timeout becomes Unknown; re-queried by retry rules | Payment Processing | Section 2.5, Section 2.6, Section 2.7 #2 |
| **US-16** | FR-14 | **Must** | TopUpNet callback handling; ignore duplicates | Biller Integration | Section 2.4, Section 2.7 #6 |
| **US-17** | FR-15 | **Must** | Support 3 billers with distinct formats | Biller Integration | Section 2.4, Section 3.2 |
| **US-18** | FR-16 | **Must** | Fee calculation (fixed, %, tiered, promotion) | Fees and Commissions | Section 2.6, Section 3.2 |
| **US-19** | FR-17 | **Should** | Agent pays on behalf of customer (40% commission) | Fees and Commissions | Section 2.3, Section 3.2 |
| **US-20** | FR-18 | **Must** | Payment above single/daily limit rejected | Fraud Checks | Section 2.6, Section 3.2 |
| **US-21** | FR-19 | **Should** | Velocity rule: >5 payments in 60s blocks 10 min | Fraud Checks | Section 2.6, Section 3.2 |
| **US-22** | FR-20 | **Must** | Support searches payment by reference & history | Payment Processing | Section 3.2 |
| **US-23** | FR-21 | **Should** | Support blocks and unblocks an account | Accounts and Wallet | Section 3.2 |
| **US-24** | FR-22 | **Must** | SMS and push notifications on completion and failure | Notifications | Section 2.2 Step 8, Section 3.2 |
| **US-25** | FR-23 | **Should** | Failed notification retried 3 times then marked undelivered | Notifications | Section 2.6, Section 2.7 #5, Section 3.2 |
| **US-26** | FR-24 | **Should** | Admin edits fee and limit values without redeploy | Configuration | Section 2.6, Section 3.2 |
| **US-27** | FR-25 | **Must** | Audit log for money movements and admin actions | Audit | Section 3.2, Section 3.3 |
| **US-28** | FR-26 | **Should** | Daily reconciliation report from settlement file | Reconciliation | Section 2.2 Step 9, Section 2.7 #7, Section 3.2 |
| **US-29** | FR-27 | **Could** | Customer requests refund; support approves | Payment Processing (refund request workflow) | Section 2.5, Section 3.2 |
| **US-30** | FR-28 | **Could** | Admin views daily totals | Reporting / Admin | Section 3.2 |

---

## 2. P1 User Stories & Acceptance Criteria (US-01 to US-09)
*Note: Person 1 is exclusively responsible for authoring user stories US-01 through US-09 covering Accounts, Wallet and Biller Catalog modules (FR-1 through FR-7). Acceptance criteria are strictly structured using the Given / When / Then format.*

---

### US-01: Register, Basic Level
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

### US-02: Upgrade to Verified Level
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

### US-03: View Balance (Available and Held)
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

### US-04: View Transaction History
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

### US-05: Top Up by Card (Simulated)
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

### US-06: Top Up by Agent Cash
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

### US-07: Ledger Entry for Every Balance Change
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

### US-08: Admin Adds, Edits, or Disables a Biller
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

### US-09: Customer Views Billers and Required Fields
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

## 3. P2 User Stories & Acceptance Criteria (US-10 to US-16)

### US-10: Bill Inquiry (Amount, Fee, Total)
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

### US-11: Pay Bill from Wallet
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

### US-12: Idempotency Key Returns Original Result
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

### US-13: Payment Follows Defined Lifecycle Only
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

### US-14: Funds Held Before Biller Call, Released on Failure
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

### US-15: Timeout Becomes Unknown, Re-Queried by Retry Rules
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

### US-16: TopUpNet Callback Handling, Duplicate Callbacks Ignored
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

## 4. P3 User Stories & Acceptance Criteria (US-17 to US-23)

*Note: Person 3 (P3) is exclusively responsible for authoring user stories US-17 through US-23 covering Biller Integration, Fees and Commissions, Fraud Checks, Payment Processing, and Accounts and Wallet (FR-15 through FR-21). Acceptance criteria are strictly structured using the Given / When / Then format.*

---

### US-17: Support Multiple Billers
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

### US-18: Calculate Service Fees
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

### US-19: Agent Pays on Behalf of a Customer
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

### US-20: Reject Payments Above Allowed Limits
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

### US-21: Detect Excessive Payment Velocity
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

### US-22: Search Payment by Reference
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

### US-23: Block and Unblock an Account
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
## 5. P4 User Stories & Acceptance Criteria (US-24 to US-30)
*Note: Person 4 is exclusively responsible for authoring user stories US-24 through US-30 covering Notifications, Configuration, Audit, Reconciliation, Refund Requests and Reporting (FR-22 through FR-28). Acceptance criteria are strictly structured using the Given / When / Then format.*

---

### US-24: Payment Result Notifications (SMS and Push)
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

### US-25: Notification Retry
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

### US-26: Edit Fee and Limit Values Without Redeploying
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

### US-27: Immutable Audit Log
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

### US-28: Daily Reconciliation Report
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

### US-29: Refund Request for a Completed Payment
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

### US-30: Daily Totals for Admin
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
