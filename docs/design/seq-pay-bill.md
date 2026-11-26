
# PayLink - Pay a Bill Sequence Diagram

This diagram describes the complete bill payment workflow, including login and payment limits, bill inquiry, fee calculation, idempotency validation, fraud checks, wallet balance validation, fund holding, ledger entries, biller communication, asynchronous callbacks, retries, and payment notifications.

```mermaid
sequenceDiagram
    autonumber

    actor Customer
    participant API as PayLink API
    participant Catalog as Biller Catalog
    participant Adapter as Biller Adapter
    participant Biller as External Biller
    participant Fee as Fee Calculation Service
    participant Fraud as Fraud Check Handler
    participant Payment
    participant Wallet
    participant Ledger as Ledger
    participant Idempotency as Idempotency Store
    participant Notify as Notification Service

    Customer->>API: Login
    API->>API: Authenticate customer
    API-->>Customer: Login successful

    Customer->>API: Select biller
    API->>Catalog: Get biller details and required fields
    Catalog-->>API: Return biller details

    Customer->>API: Submit account or meter number
    API->>Adapter: Request bill inquiry
    Adapter->>Biller: Send inquiry request
    Biller-->>Adapter: Return bill details
    Adapter-->>API: Return inquiry result

    API->>Fee: Calculate service fee
    Fee-->>API: Return service fee

    API-->>Customer: Display bill amount, fee and total
    Customer->>API: Confirm payment with Idempotency Key

    API->>Idempotency: Check Idempotency Key

    alt Idempotency Key already exists
        Idempotency-->>API: Return original payment result
        API-->>Customer: Display original payment result

    else New Idempotency Key
        Idempotency-->>API: Key not found
        API->>Idempotency: Register Idempotency Key
        API->>Payment: Create payment
        Note over Payment: State: Initiated

        API->>Fraud: Validate account, limits and fraud rules
        Note over Fraud: Check account status, single payment limit,<br/>daily payment limit and velocity rule

        alt Fraud or limits validation fails
            Fraud-->>API: Reject with reason
            API->>Payment: Reject payment
            Note over Payment: State: Rejected
            API-->>Customer: Display rejection reason

        else Fraud and limits validation pass
            Fraud-->>API: Validation successful
            API->>Wallet: Check available balance

            alt Insufficient balance
                Wallet-->>API: Insufficient funds
                API->>Payment: Reject payment
                Note over Payment: State: Rejected
                API-->>Customer: Display insufficient balance

            else Sufficient balance
                Wallet-->>API: Balance available
                API->>Payment: Request fund hold
                Payment->>Wallet: Hold bill amount and service fee
                Wallet->>Ledger: Create fund hold ledger entry
                Ledger-->>Wallet: Hold entry recorded
                Wallet-->>Payment: Hold confirmed
                Note over Payment: State: FundsHeld
                Note over Wallet,Ledger: Funds move from available balance to held balance

                Payment->>Payment: Mark payment as SentToBiller
                Note over Payment: State: SentToBiller

                Payment->>Adapter: Send payment request
                Adapter->>Biller: Process payment request

                alt Biller confirms payment
                    Biller-->>Adapter: Payment successful
                    Adapter-->>Payment: Return success result

                    Payment->>Wallet: Settle held payment
                    Wallet->>Ledger: Record payment settlement entries
                    Ledger-->>Wallet: Settlement entries recorded
                    Wallet-->>Payment: Settlement confirmed

                    Payment->>Payment: Confirm payment
                    Note over Payment: State: Completed

                    Payment->>Notify: Send completion notification
                    Notify-->>Customer: Send payment receipt
                    API-->>Customer: Display successful payment

                else Biller refuses payment
                    Biller-->>Adapter: Payment refused
                    Adapter-->>Payment: Return failure reason

                    Payment->>Payment: Mark payment as Failed
                    Note over Payment: State: Failed

                    Payment->>Wallet: Release held funds
                    Wallet->>Ledger: Create hold release ledger entry
                    Ledger-->>Wallet: Release entry recorded
                    Wallet-->>Payment: Funds released

                    Payment->>Payment: Confirm refund state
                    Note over Payment: State: Refunded

                    Payment->>Notify: Send failure notification
                    Notify-->>Customer: Notify customer with failure reason
                    API-->>Customer: Display failed payment result

                else Biller timeout
                    Note over Adapter,Biller: No response within 10 seconds

                    Payment->>Payment: Mark payment as Unknown
                    Note over Payment: State: Unknown

                    API-->>Customer: Display pending payment status
                    Note over Payment,Wallet: Keep funds held until the outcome is verified

                    opt TopUpNet asynchronous callback received
                        Biller-->>Adapter: Send payment callback
                        Adapter->>Payment: Forward callback with unique reference

                        Payment->>Payment: Check callback reference and processing status

                        alt Duplicate callback
                            Payment-->>Adapter: Ignore duplicate callback
                            Note over Payment: Duplicate callback ignored and logged

                        else New callback - payment successful
                            Payment->>Wallet: Settle held payment
                            Wallet->>Ledger: Record payment settlement entries
                            Ledger-->>Wallet: Settlement entries recorded
                            Wallet-->>Payment: Settlement confirmed

                            Payment->>Payment: Confirm payment
                            Note over Payment: State: Completed

                            Payment->>Notify: Send completion notification
                            Notify-->>Customer: Send payment receipt

                        else New callback - payment refused
                            Payment->>Payment: Mark payment as Failed
                            Note over Payment: State: Failed

                            Payment->>Wallet: Release held funds
                            Wallet->>Ledger: Create hold release ledger entry
                            Ledger-->>Wallet: Release entry recorded
                            Wallet-->>Payment: Funds released

                            Payment->>Payment: Confirm refund state
                            Note over Payment: State: Refunded

                            Payment->>Notify: Send failure notification
                            Notify-->>Customer: Notify customer with failure reason
                        end
                    end

                    loop Re-query up to 3 times after 1, 5 and 15 minutes while state is Unknown
                        Payment->>Adapter: Request payment status
                        Adapter->>Biller: Re-query payment status

                        alt Biller confirms payment
                            Biller-->>Adapter: Payment successful
                            Adapter-->>Payment: Return success result

                            Payment->>Wallet: Settle held payment
                            Wallet->>Ledger: Record payment settlement entries
                            Ledger-->>Wallet: Settlement entries recorded
                            Wallet-->>Payment: Settlement confirmed

                            Payment->>Payment: Confirm payment
                            Note over Payment: State: Completed

                            Payment->>Notify: Send completion notification
                            Notify-->>Customer: Send payment receipt

                        else Biller confirms payment was not made
                            Biller-->>Adapter: Payment not completed
                            Adapter-->>Payment: Return verified failure result

                            Payment->>Payment: Mark payment as Failed
                            Note over Payment: State: Failed

                            Payment->>Wallet: Release held funds
                            Wallet->>Ledger: Create hold release ledger entry
                            Ledger-->>Wallet: Release entry recorded
                            Wallet-->>Payment: Funds released

                            Payment->>Payment: Confirm refund state
                            Note over Payment: State: Refunded

                            Payment->>Notify: Send failure notification
                            Notify-->>Customer: Notify customer

                        else No final result
                            Biller-->>Adapter: Status still pending or unavailable
                            Adapter-->>Payment: Return unresolved status
                            Note over Payment: Remain in Unknown state
                            Note over Payment,Wallet: Keep funds held; do not refund automatically
                        end
                    end

                    opt Still Unknown after 3 retries
                        Note over Payment,Biller: Wait for nightly settlement reconciliation
                        Note over Payment,Wallet: Funds remain held until the outcome is verified
                    end
                end
            end
        end
    end
```
