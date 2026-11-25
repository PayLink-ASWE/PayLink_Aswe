
# PayLink - Pay a Bill Sequence Diagram

This diagram describes the complete bill payment process,
including bill inquiry, fee calculation, fraud validation,
wallet balance validation, fund holding and biller response.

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
    participant Notify as Notification Service

    Customer->>API: Login and select biller
    API->>Catalog: Get biller details
    Catalog-->>API: Return required fields

    Customer->>API: Submit account or meter number
    API->>Adapter: Request bill inquiry
    Adapter->>Biller: Send inquiry request
    Biller-->>Adapter: Return bill details
    Adapter-->>API: Return inquiry result

    API->>Fee: Calculate service fee
    Fee-->>API: Return service fee

    API-->>Customer: Display bill amount, fee and total
    Customer->>API: Confirm payment

    API->>Payment: Create payment
    API->>Fraud: Validate payment

    alt Fraud validation fails
        Fraud-->>API: Reject with reason
        API->>Payment: Reject payment
        Note over Payment: State: Rejected
        API-->>Customer: Display rejection reason

    else Fraud validation passes
        Fraud-->>API: Validation successful
        API->>Wallet: Check available balance

        alt Insufficient balance
            Wallet-->>API: Insufficient funds
            API->>Payment: Reject payment
            Note over Payment: State: Rejected
            API-->>Customer: Display insufficient balance

        else Sufficient balance
            Wallet-->>API: Balance available
            API->>Payment: Hold payment amount
            Payment->>Wallet: Hold funds
            Wallet-->>Payment: Hold confirmed
            Note over Payment: State: FundsHeld

            Payment->>Adapter: Send payment request
            Adapter->>Biller: Process payment
            Note over Payment: State: SentToBiller

            alt Biller confirms payment
                Biller-->>Adapter: Payment successful
                Adapter-->>Payment: Return success result
                Payment->>Wallet: Settle payment
                Payment->>Payment: Confirm payment
                Note over Payment: State: Completed

                Payment->>Notify: Send completion notification
                Notify-->>Customer: Send receipt
                API-->>Customer: Display successful payment

            else Biller refuses payment
                Biller-->>Adapter: Payment refused
                Adapter-->>Payment: Return failure reason
                Payment->>Payment: Mark payment as Failed
                Note over Payment: State: Failed

                Payment->>Wallet: Release held funds
                Wallet-->>Payment: Funds released
                Note over Payment: State: Refunded

                Payment->>Notify: Send failure notification
                Notify-->>Customer: Notify customer
                API-->>Customer: Display failed payment

            else Biller timeout
                Note over Adapter,Biller: No response within configured timeout
                Payment->>Payment: Mark payment as Unknown
                Note over Payment: State: Unknown

                API-->>Customer: Display pending status
                Note over Payment,Wallet: Keep funds held until payment outcome is verified
            end
        end
    end
```


