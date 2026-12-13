# State Pattern — Payment Lifecycle

**Owner:** Person 2 (P2 – Architecture Lead, Core Domain)  
**Implementation:** [`app/modules/payments/states.py`](../../app/modules/payments/states.py), [`app/modules/payments/domain.py`](../../app/modules/payments/domain.py)  
**Related Requirements:** FR-11, FR-12, FR-13, US-13, US-14, US-15, Brief §2.5

---

## 1. Architectural Rationale

A payment in PayLink moves through **8 discrete states** with **exactly 9 permitted transitions**. Using ad-hoc string comparisons or scattered `if/elif` guards inside service methods risks illegal state skips (such as `Initiated -> Completed` or prematurely refunding an `Unknown` payment before non-receipt is proven).

The **State Pattern** encapsulates each state's allowed transitions inside a dedicated concrete `PaymentState` subclass:
- `InitiatedState` (`Initiated`) -> `FundsHeldState` (`hold_funds`) or `RejectedState` (`reject`)
- `FundsHeldState` (`FundsHeld`) -> `SentToBillerState` (`dispatch_to_biller`)
- `SentToBillerState` (`SentToBiller`) -> `CompletedState` (`confirm`), `FailedState` (`fail`), or `UnknownState` (`mark_unknown`)
- `UnknownState` (`Unknown`) -> `CompletedState` (`confirm`) or `FailedState` (`fail`)
- `FailedState` (`Failed`) -> `RefundedState` (`refund`)
- Terminal states (`CompletedState`, `RejectedState`, `RefundedState`) override `is_terminal = True` and reject every outgoing transition with `InvalidStateTransitionError`.

## 2. Critical Financial Invariant

`UnknownState` does **not** implement `refund()`. Calling `refund()` while in `Unknown` raises `InvalidStateTransitionError`, enforcing Student Brief §2.5:
> *"A payment in Unknown is never refunded automatically: money is only returned once the system is sure the biller did not receive it."*
