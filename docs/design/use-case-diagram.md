
# PayLink - Use Case Diagram

## 1. Purpose
This diagram illustrates the interactions between PayLink
and its main external actors. It identifies the main
functionalities available to customers, agents,
administrators, support employees, and external billers.

## 2. Actors
- Customer: Uses PayLink to manage wallet activities and pay bills.
- Agent: Facilitates bill payments on behalf of customers.
- Admin: Manages billers and services.
- Support: Searches payments and manages account status.
- Biller: External service provider that processes bill inquiries and payments.

## 3. Diagram

(Paste the existing Mermaid diagram below this heading.)




# PayLink Use Case Diagram

```mermaid
flowchart LR
    Customer[Customer]
    Agent[Agent]
    Admin[Admin]
    Support[Support]
    Biller[Biller]

    subgraph PayLink["PayLink System"]
        UC1([View Billers and Required Fields])
        UC2([Run Bill Inquiry])
        UC3([View Fee and Total])
        UC4([Pay Bill])
        UC5([View Payment Result and Receipt])
        UC6([Pay on Behalf of Customer])
        UC7([Manage Billers and Services])
        UC8([Search Payment by Reference])
        UC9([View Full Payment History])
        UC10([Block Account])
        UC11([Unblock Account])
        UC12([Process Biller Inquiry])
        UC13([Receive Payment Request])
        UC14([Send Payment Confirmation or Refusal])
        UC15([Send Asynchronous Callback])
    end

    Customer --> UC1
    Customer --> UC2
    Customer --> UC3
    Customer --> UC4
    Customer --> UC5

    Agent --> UC6
    Agent --> UC2
    Agent --> UC3
    Agent --> UC5

    Admin --> UC7

    Support --> UC8
    Support --> UC9
    Support --> UC10
    Support --> UC11

    Biller --> UC12
    Biller --> UC13
    Biller --> UC14
    Biller --> UC15

    UC4 -. includes .-> UC2
    UC4 -. includes .-> UC3
    UC4 -. includes .-> UC5
    UC8 -. includes .-> UC9
    UC6 -. includes .-> UC4
```
    
