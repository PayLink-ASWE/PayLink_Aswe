
# PayLink - Refund a Failed Payment Sequence Diagram

This diagram describes the release of held funds
after a payment has reached the Failed state.

```mermaid
sequenceDiagram
    autonumber

    actor Customer
    participant Payment
    participant Wallet
    participant Ledger as Ledger Entry
    participant Notify as Notification Service

    Note over Payment: Payment has reached Failed

    Payment->>Payment: Start hold release process
    Payment->>Wallet: Release held amount

    Wallet->>Wallet: Return amount to available balance
    Wallet->>Ledger: Record hold release transaction
    Ledger-->>Wallet: Confirm ledger entry

    Wallet-->>Payment: Confirm funds released

    Payment->>Payment: Update payment state
    Note over Payment: Failed -> Refunded

    Payment->>Notify: Send payment failure notification
    Notify-->>Customer: Notify customer about returned funds

    Payment-->>Customer: Return refund status

    opt Payment is Unknown
        Note over Payment: Do not release funds automatically
        Payment-->>Customer: Inform customer that payment is being verified
    end
```
