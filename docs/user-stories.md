# PayLink – User Stories (US-10 to US-16, US-24 to US-30)

**Project:** PayLink – Utility Bill-Payment & Digital Wallet Backend  
**Document:** Functional Requirements Specification (Phase 1 Deliverable)  
**Author / Role:** Person 2 (P2 – Architecture Lead, Core Domain) and Person 4 (P4 – Quality & DevOps Lead)  
**Assigned Scope:** FR-8 to FR-14 (P2 – Payment Core Domain & Biller Integration) and FR-22 to FR-28 (P4 – Notifications, Configuration, Audit, Reconciliation, Refund Requests & Reporting)  
**Specification Reference:** Student Brief Sections 2.2–2.6, 3.1 & 3.2  

---

## 1. Traceability Summary

| Story ID | Requirement Ref | Priority | Functional Topic | Lifecycle Module | Brief Source Section |
|---|---|---|---|---|---|
| **US-10** | FR-8 | **Must** | Bill inquiry (amount, fee, total) | Payment Processing | Section 2.2 Step 2–3, Section 2.6 |
| **US-11** | FR-9 | **Must** | Pay a bill from wallet | Payment Processing | Section 2.2 Step 1–8, Section 2.6 |
| **US-12** | FR-10 | **Must** | Idempotency key returns original result | Payment Processing | Section 2.3, Section 2.7 #1 |
| **US-13** | FR-11 | **Must** | Payment follows the defined lifecycle only | Payment Processing | Section 2.5, Section 3.1 |
| **US-14** | FR-12 | **Must** | Funds held before biller call; released on failure | Payment Processing | Section 2.2 Step 5, Section 2.5, Section 2.7 #3 |
| **US-15** | FR-13 | **Must** | Timeout becomes Unknown; re-queried by retry rules | Payment Processing | Section 2.5, Section 2.6, Section 2.7 #2 |
| **US-16** | FR-14 | **Must** | TopUpNet callback handling; ignore duplicates | Biller Integration | Section 2.4, Section 2.7 #6 |
| **US-24** | FR-22 | **Must** | SMS and push notifications on completion and failure | Notifications | Section 2.2 Step 8, Section 3.2 |
| **US-25** | FR-23 | **Should** | Failed notification retried 3 times then marked undelivered | Notifications | Section 2.6, Section 2.7 #5, Section 3.2 |
| **US-26** | FR-24 | **Should** | Admin edits fee and limit values without redeploy | Configuration | Section 2.6, Section 3.2 |
| **US-27** | FR-25 | **Must** | Audit log for money movements and admin actions | Audit | Section 3.2, Section 3.3 |
| **US-28** | FR-26 | **Should** | Daily reconciliation report from settlement file | Reconciliation | Section 2.2 Step 9, Section 2.7 #7, Section 3.2 |
| **US-29** | FR-27 | **Could** | Customer requests refund; support approves | Payment Processing (refund request workflow) | Section 2.5, Section 3.2 |
| **US-30** | FR-28 | **Could** | Admin views daily totals | Reporting / Admin | Section 3.2 |

---

## 2. User Stories & Acceptance Criteria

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

## 3. P4 User Stories & Acceptance Criteria (US-24 to US-30)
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
