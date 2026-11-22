```mermaid
erDiagram
%% ==============================================================================
%% Project: PayLink - Bill-Payment & Digital Wallet Backend
%% Diagram: Entity-Relationship (ER) Diagram (Database Design)
%% Author: Person 1 (P1 - Product & Requirements Lead)
%% Date: November 2026
%% Phase: Phase 1 Deliverable
%% Status: Converted from PlantUML to Mermaid erDiagram syntax
%% Note on P2: P2's domain class diagram has not yet been pushed to the repository.
%% This ER diagram serves as a comprehensive first draft. All entity
%% names and relationships follow the shared glossary and Section 2.6
%% business rules. Review and alignment will occur upon P2's push.
%%
%% Core Architectural Rules Reflected:
%% 1. Money is always exact decimal (DECIMAL 12_2) in Egyptian Pounds (EGP).
%% 2. Balances are derived from immutable ledger entries (double-entry design).
%% Held balance is mathematically derived from active hold ledger entries.
%% 3. Payment states strictly follow brief Section 2.5:
%% Initiated, FundsHeld, SentToBiller, Completed, Failed, Unknown, Rejected, Refunded.
%% 4. Contains 14 normalized tables (exceeds minimum requirement of 10 tables).
%% ==============================================================================

    users {
        bigint id PK "generated"
        varchar_20 phone_number UK "unique phone number"
        varchar_100 email UK "unique email"
        varchar_255 password_hash
        varchar_150 full_name
        varchar_20 role "CUSTOMER, AGENT, ADMIN, SUPPORT"
        varchar_20 status "ACTIVE, BLOCKED, PENDING"
        timestamp blocked_until "For 10-minute velocity block"
        timestamp created_at
        timestamp updated_at
    }

    customers {
        bigint id PK "FK -> users.id"
        varchar_20 verification_level "BASIC, VERIFIED"
        varchar_14 national_id UK "unique, nullable for basic"
        timestamp kyc_verified_at "null until verified"
        decimal_12_2 daily_payment_limit "5000.00 Basic or 30000.00 Verified"
    }

    agents {
        bigint id PK "FK -> users.id"
        varchar_150 agency_name
        varchar_50 terminal_id UK "unique POS terminal ID"
        decimal_5_4 commission_rate "Fixed at 0.4000"
        varchar_255 location_address
    }

    wallets {
        bigint id PK "generated"
        bigint user_id UK "FK -> users.id, unique"
        varchar_3 currency "Always EGP"
        varchar_20 status "ACTIVE, FROZEN, CLOSED"
        timestamp created_at
        timestamp updated_at
    }

    ledger_entries {
        bigint id PK "generated"
        bigint wallet_id FK "FK -> wallets.id"
        varchar_10 entry_type "CREDIT, DEBIT"
        varchar_15 balance_type "AVAILABLE, HELD"
        varchar_30 operation_type "TOPUP, PAYMENT_HOLD, HOLD_RELEASE, PAYMENT_SETTLE, FEE_CHARGE, COMMISSION_CREDIT, REFUND"
        decimal_12_2 amount "Always positive exact decimal"
        varchar_3 currency "Always EGP"
        varchar_100 reference_id "Linked payment or topup reference"
        bigint payment_id FK "FK -> payments.id, nullable"
        varchar_255 description
        timestamp created_at "Immutable timestamp"
    }

    billers {
        bigint id PK "generated"
        varchar_50 biller_code UK "ELECTROCO, AQUACO, TOPUPNET, NETCO"
        varchar_100 name
        varchar_30 category "ELECTRICITY, WATER, MOBILE, INTERNET"
        varchar_30 protocol "REST_JSON, SOAP_XML, REST_ASYNC, BATCH_CSV"
        varchar_20 status "ACTIVE, DISABLED"
        timestamp created_at
        timestamp updated_at
    }

    biller_services {
        bigint id PK "generated"
        bigint biller_id FK "FK -> billers.id"
        varchar_50 service_code "POSTPAID_ELECTRICITY, PREPAID_TOPUP"
        varchar_100 service_name
        decimal_12_2 min_amount "Global min >= 5.00 EGP"
        decimal_12_2 max_amount "Global max <= 10000.00 EGP"
        text required_fields_spec "JSON schema for required fields"
        varchar_20 status "ACTIVE, DISABLED"
        timestamp created_at
        timestamp updated_at
    }

    payments {
        bigint id PK "generated"
        varchar_64 payment_reference UK "Unique payment reference"
        varchar_64 idempotency_key UK "Unique client idempotency key"
        bigint wallet_id FK "FK -> wallets.id"
        bigint biller_id FK "FK -> billers.id"
        bigint service_id FK "FK -> biller_services.id"
        bigint agent_id FK "FK -> agents.id, nullable"
        varchar_100 biller_reference "Returned transaction ID from biller"
        varchar_100 customer_account_number "Meter number, phone number"
        decimal_12_2 bill_amount
        decimal_12_2 service_fee
        decimal_12_2 agent_commission "40 percent of service fee if agent present"
        decimal_12_2 total_amount "bill_amount plus service_fee"
        varchar_3 currency "Always EGP"
        varchar_30 current_state "Initiated, FundsHeld, SentToBiller, Completed, Failed, Unknown, Rejected, Refunded"
        int retry_count "Re-queries for Unknown 0..3"
        timestamp created_at
        timestamp updated_at
    }

    payment_state_history {
        bigint id PK "generated"
        bigint payment_id FK "FK -> payments.id"
        varchar_30 from_state
        varchar_30 to_state
        varchar_100 transition_event
        varchar_255 reason
        timestamp created_at
    }

    fee_rules {
        bigint id PK "generated"
        bigint biller_id FK "FK -> billers.id, nullable"
        bigint service_id FK "FK -> biller_services.id, nullable"
        varchar_30 fee_type "FIXED, PERCENTAGE, TIERED"
        decimal_12_2 fixed_amount "2.50 EGP for Electricity and Water"
        decimal_5_4 percentage_rate "0.0150 for Mobile Top-up"
        decimal_12_2 min_fee "1.00 EGP for Mobile Top-up"
        decimal_12_2 tier_threshold "200.00 EGP for Internet"
        decimal_12_2 tier_below_fee "2.00 EGP"
        decimal_12_2 tier_above_fee "4.00 EGP"
        boolean is_promotional "True during promotion period"
        timestamp promo_start_date
        timestamp promo_end_date
        varchar_20 status "ACTIVE, INACTIVE"
        timestamp created_at
    }

    notifications {
        bigint id PK "generated"
        bigint user_id FK "FK -> users.id"
        bigint payment_id FK "FK -> payments.id, nullable"
        varchar_10 channel "SMS, PUSH, EMAIL"
        varchar_100 recipient "Phone number, email, or device token"
        text message_body
        varchar_20 status "PENDING, SENT, FAILED, UNDELIVERED"
        int retry_count "Retried up to 3 times"
        int max_retries "Default 3"
        timestamp sent_at
        timestamp created_at
    }

    settlement_records {
        bigint id PK "generated"
        bigint biller_id FK "FK -> billers.id"
        varchar_150 settlement_file_name
        date settlement_date
        varchar_100 biller_payment_reference
        bigint paylink_payment_id FK "FK -> payments.id, nullable"
        decimal_12_2 amount
        varchar_30 reconciliation_status "MATCHED, DISCREPANCY_AMOUNT, MISSING_IN_PAYLINK, MISSING_IN_BILLER"
        text discrepancy_details
        timestamp processed_at
    }

    audit_log {
        bigint id PK "generated"
        bigint actor_id FK "FK -> users.id, nullable"
        varchar_20 actor_role "CUSTOMER, AGENT, ADMIN, SUPPORT, SYSTEM"
        varchar_100 action "CONFIG_CHANGE, USER_BLOCKED, REFUND_APPROVED, LIMIT_CHANGE"
        varchar_50 entity_name
        varchar_100 entity_id
        text change_details "JSON formatted details"
        varchar_45 ip_address
        timestamp created_at "Immutable"
    }

    refund_requests {
        bigint id PK "generated"
        bigint payment_id UK "FK -> payments.id, unique"
        bigint customer_id FK "FK -> customers.id"
        text reason
        varchar_20 status "PENDING, APPROVED, REJECTED"
        bigint reviewed_by FK "FK -> users.id, nullable"
        text decision_notes
        timestamp reviewed_at
        timestamp created_at
    }

    users ||--o| customers : "specializes as"
    users ||--o| agents : "specializes as"
    users ||--|| wallets : "owns"

    wallets ||--o{ ledger_entries : "maintains history"
    wallets ||--o{ payments : "funds"

    billers ||--o{ biller_services : "offers"
    billers ||--o{ fee_rules : "configures"
    biller_services ||--o{ fee_rules : "refines"

    billers ||--o{ payments : "receives"
    biller_services ||--o{ payments : "categorizes"
    agents ||--o{ payments : "facilitates with commission"
    payments ||--o{ payment_state_history : "tracks transitions"
    payments ||--o{ ledger_entries : "generates holds and settlements"
    payments ||--o{ notifications : "triggers"
    users ||--o{ notifications : "receives"

    billers ||--o{ settlement_records : "provides file"
    payments ||--o{ settlement_records : "reconciled in"
    users ||--o{ audit_log : "performs action"

    payments ||--o| refund_requests : "disputed by"
    customers ||--o{ refund_requests : "submits"
    users ||--o{ refund_requests : "reviews"
```