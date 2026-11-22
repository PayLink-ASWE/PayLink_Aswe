%% ==============================================================================
%% Project:      PayLink – Bill-Payment & Digital Wallet Backend
%% Diagram:      Entity-Relationship (ER) Diagram (Database Design)
%% Author:       Person 1 (P1 – Product & Requirements Lead)
%% Date:         November 2026
%% Phase:        Phase 1 Deliverable
%% Status:       Converted from PlantUML to Mermaid erDiagram syntax
%% Note on P2:   P2's domain class diagram has not yet been pushed to the repository.
%%               This ER diagram serves as a comprehensive first draft. All entity
%%               names and relationships follow the shared glossary and Section 2.6
%%               business rules. Review and alignment will occur upon P2's push.
%%
%% Core Architectural Rules Reflected:
%% 1. Money is always exact decimal (DECIMAL(12,2)) in Egyptian Pounds (EGP).
%% 2. Balances are derived from immutable ledger entries (double-entry design).
%%    Held balance is mathematically derived from active hold ledger entries.
%% 3. Payment states strictly follow brief Section 2.5:
%%    Initiated, FundsHeld, SentToBiller, Completed, Failed, Unknown, Rejected, Refunded.
%% 4. Contains 14 normalized tables (exceeds minimum requirement of 10 tables).
%% ==============================================================================

erDiagram

    %% --------------------------------------------------------------------------
    %% 1. Users & Authentication
    %% --------------------------------------------------------------------------
    users {
        bigint id PK "generated"
        varchar(20) phone_number UK "unique phone number"
        varchar(100) email UK "unique email"
        varchar(255) password_hash
        varchar(150) full_name
        varchar(20) role "CUSTOMER, AGENT, ADMIN, SUPPORT"
        varchar(20) status "ACTIVE, BLOCKED, PENDING"
        timestamp blocked_until "For 10-minute velocity block (Rule 2.6)"
        timestamp created_at
        timestamp updated_at
    }

    %% --------------------------------------------------------------------------
    %% 2. Customer Profiles (FR-1, FR-2)
    %% --------------------------------------------------------------------------
    customers {
        bigint id PK, FK "FK -> users.id"
        varchar(20) verification_level "BASIC, VERIFIED"
        varchar(14) national_id UK "unique, nullable for basic"
        timestamp kyc_verified_at "null until verified"
        decimal(12,2) daily_payment_limit "5000.00 Basic or 30000.00 Verified"
    }

    %% --------------------------------------------------------------------------
    %% 3. Agent Profiles (FR-4, FR-17)
    %% --------------------------------------------------------------------------
    agents {
        bigint id PK, FK "FK -> users.id"
        varchar(150) agency_name
        varchar(50) terminal_id UK "unique POS terminal ID"
        decimal(5,4) commission_rate "Fixed at 0.4000 (40% of service fee)"
        varchar(255) location_address
    }

    %% --------------------------------------------------------------------------
    %% 4. Wallets (FR-3, FR-5)
    %% --------------------------------------------------------------------------
    wallets {
        bigint id PK "generated"
        bigint user_id FK, UK "FK -> users.id, unique"
        varchar(3) currency "Always EGP"
        varchar(20) status "ACTIVE, FROZEN, CLOSED"
        timestamp created_at
        timestamp updated_at
    }

    %% --------------------------------------------------------------------------
    %% 5. Ledger Entries (FR-5, Double-Entry / Immutable Balance History)
    %% --------------------------------------------------------------------------
    ledger_entries {
        bigint id PK "generated"
        bigint wallet_id FK "FK -> wallets.id"
        varchar(10) entry_type "CREDIT, DEBIT"
        varchar(15) balance_type "AVAILABLE, HELD"
        varchar(30) operation_type "TOPUP, PAYMENT_HOLD, HOLD_RELEASE, PAYMENT_SETTLE, FEE_CHARGE, COMMISSION_CREDIT, REFUND"
        decimal(12,2) amount "Always positive exact decimal"
        varchar(3) currency "Always EGP"
        varchar(100) reference_id "Linked payment_reference or topup_reference"
        bigint payment_id FK "FK -> payments.id, nullable"
        varchar(255) description
        timestamp created_at "Immutable timestamp"
    }

    %% --------------------------------------------------------------------------
    %% 6. Billers Catalog (FR-6, FR-15)
    %% --------------------------------------------------------------------------
    billers {
        bigint id PK "generated"
        varchar(50) biller_code UK "ELECTROCO, AQUACO, TOPUPNET, NETCO"
        varchar(100) name
        varchar(30) category "ELECTRICITY, WATER, MOBILE, INTERNET"
        varchar(30) protocol "REST_JSON, SOAP_XML, REST_ASYNC, BATCH_CSV"
        varchar(20) status "ACTIVE, DISABLED"
        timestamp created_at
        timestamp updated_at
    }

    %% --------------------------------------------------------------------------
    %% 7. Biller Services (FR-6, FR-7)
    %% --------------------------------------------------------------------------
    biller_services {
        bigint id PK "generated"
        bigint biller_id FK "FK -> billers.id"
        varchar(50) service_code "e.g. POSTPAID_ELECTRICITY, PREPAID_TOPUP"
        varchar(100) service_name
        decimal(12,2) min_amount "Global min >= 5.00 EGP"
        decimal(12,2) max_amount "Global max <= 10000.00 EGP"
        text required_fields_spec "JSON schema for required fields (meter_number, phone, regex)"
        varchar(20) status "ACTIVE, DISABLED"
        timestamp created_at
        timestamp updated_at
    }

    %% --------------------------------------------------------------------------
    %% 8. Payments (FR-8, FR-9, FR-10, FR-11, FR-12, FR-13, FR-14)
    %% --------------------------------------------------------------------------
    payments {
        bigint id PK "generated"
        varchar(64) payment_reference UK "Unique payment reference"
        varchar(64) idempotency_key UK "Unique client idempotency key"
        bigint wallet_id FK "FK -> wallets.id"
        bigint biller_id FK "FK -> billers.id"
        bigint service_id FK "FK -> biller_services.id"
        bigint agent_id FK "FK -> agents.id, nullable"
        varchar(100) biller_reference "Returned transaction ID from biller"
        varchar(100) customer_account_number "Meter number, phone number, etc."
        decimal(12,2) bill_amount
        decimal(12,2) service_fee
        decimal(12,2) agent_commission "40% of service fee if agent present"
        decimal(12,2) total_amount "bill_amount + service_fee"
        varchar(3) currency "Always EGP"
        varchar(30) current_state "Initiated, FundsHeld, SentToBiller, Completed, Failed, Unknown, Rejected, Refunded"
        int retry_count "Re-queries for Unknown 0..3"
        timestamp created_at
        timestamp updated_at
    }

    %% --------------------------------------------------------------------------
    %% 9. Payment State History (FR-11, Audit Trail for State Machine)
    %% --------------------------------------------------------------------------
    payment_state_history {
        bigint id PK "generated"
        bigint payment_id FK "FK -> payments.id"
        varchar(30) from_state
        varchar(30) to_state
        varchar(100) transition_event
        varchar(255) reason
        timestamp created_at
    }

    %% --------------------------------------------------------------------------
    %% 10. Fee Rules (FR-16, Configurable Pricing & Promotion)
    %% --------------------------------------------------------------------------
    fee_rules {
        bigint id PK "generated"
        bigint biller_id FK "FK -> billers.id, nullable"
        bigint service_id FK "FK -> biller_services.id, nullable"
        varchar(30) fee_type "FIXED, PERCENTAGE, TIERED"
        decimal(12,2) fixed_amount "2.50 EGP for Electricity and Water"
        decimal(5,4) percentage_rate "0.0150 (1.5%) for Mobile Top-up"
        decimal(12,2) min_fee "1.00 EGP for Mobile Top-up"
        decimal(12,2) tier_threshold "200.00 EGP for Internet"
        decimal(12,2) tier_below_fee "2.00 EGP"
        decimal(12,2) tier_above_fee "4.00 EGP"
        boolean is_promotional "True during promotion period (fee = 0)"
        timestamp promo_start_date
        timestamp promo_end_date
        varchar(20) status "ACTIVE, INACTIVE"
        timestamp created_at
    }

    %% --------------------------------------------------------------------------
    %% 11. Notifications (FR-22, FR-23)
    %% --------------------------------------------------------------------------
    notifications {
        bigint id PK "generated"
        bigint user_id FK "FK -> users.id"
        bigint payment_id FK "FK -> payments.id, nullable"
        varchar(10) channel "SMS, PUSH, EMAIL"
        varchar(100) recipient "Phone number, email, or device token"
        text message_body
        varchar(20) status "PENDING, SENT, FAILED, UNDELIVERED"
        int retry_count "Retried up to 3 times"
        int max_retries "Default 3"
        timestamp sent_at
        timestamp created_at
    }

    %% --------------------------------------------------------------------------
    %% 12. Settlement Records (FR-26, Reconciliation from Daily Batch Files)
    %% --------------------------------------------------------------------------
    settlement_records {
        bigint id PK "generated"
        bigint biller_id FK "FK -> billers.id"
        varchar(150) settlement_file_name
        date settlement_date
        varchar(100) biller_payment_reference
        bigint paylink_payment_id FK "FK -> payments.id, nullable"
        decimal(12,2) amount
        varchar(30) reconciliation_status "MATCHED, DISCREPANCY_AMOUNT, MISSING_IN_PAYLINK, MISSING_IN_BILLER"
        text discrepancy_details
        timestamp processed_at
    }

    %% --------------------------------------------------------------------------
    %% 13. Audit Log (FR-25, Security & Privileged Operation Auditing)
    %% --------------------------------------------------------------------------
    audit_log {
        bigint id PK "generated"
        bigint actor_id FK "FK -> users.id, nullable"
        varchar(20) actor_role "CUSTOMER, AGENT, ADMIN, SUPPORT, SYSTEM"
        varchar(100) action "CONFIG_CHANGE, USER_BLOCKED, REFUND_APPROVED, LIMIT_CHANGE"
        varchar(50) entity_name
        varchar(100) entity_id
        text change_details "JSON formatted details of old vs new values"
        varchar(45) ip_address
        timestamp created_at "Immutable"
    }

    %% --------------------------------------------------------------------------
    %% 14. Refund Requests (FR-27, Customer Dispute & Support Approval)
    %% --------------------------------------------------------------------------
    refund_requests {
        bigint id PK "generated"
        bigint payment_id FK, UK "FK -> payments.id, unique"
        bigint customer_id FK "FK -> customers.id"
        text reason
        varchar(20) status "PENDING, APPROVED, REJECTED"
        bigint reviewed_by FK "FK -> users.id, nullable (Support employee)"
        text decision_notes
        timestamp reviewed_at
        timestamp created_at
    }

    %% ==========================================================================
    %% Entity Relationships
    %% ==========================================================================

    %% User specializations
    users ||--o| customers : "specializes as"
    users ||--o| agents : "specializes as"
    users ||--|| wallets : "owns"

    %% Wallet & Ledger (Held balance derived from ledger_entries)
    wallets ||--o{ ledger_entries : "maintains history"
    wallets ||--o{ payments : "funds"

    %% Biller Catalog hierarchy
    billers ||--o{ biller_services : "offers"
    billers ||--o{ fee_rules : "configures"
    biller_services ||--o{ fee_rules : "refines"

    %% Payments associations
    billers ||--o{ payments : "receives"
    biller_services ||--o{ payments : "categorizes"
    agents ||--o{ payments : "facilitates with commission"
    payments ||--o{ payment_state_history : "tracks transitions"
    payments ||--o{ ledger_entries : "generates holds and settlements"
    payments ||--o{ notifications : "triggers"
    users ||--o{ notifications : "receives"

    %% Reconciliation & Audit
    billers ||--o{ settlement_records : "provides file"
    payments ||--o{ settlement_records : "reconciled in"
    users ||--o{ audit_log : "performs action"

    %% Refund management
    payments ||--o| refund_requests : "disputed by"
    customers ||--o{ refund_requests : "submits"
    users ||--o{ refund_requests : "reviews"
