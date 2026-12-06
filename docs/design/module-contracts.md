# Module Contracts

## AuditPort

Every module records its own audit events through
`app.modules.audit.contracts.AuditPort`. The audit module owns the audit log;
other modules never write to it directly.

### Signature

```python
from typing import Protocol

class AuditPort(Protocol):
    def record(
        self,
        actor: str,
        action: str,
        entity_type: str,
        entity_ref: str,
        reason: str,
        metadata: dict | None = None,
    ) -> AuditRecord: ...
```

### Rules

- **Append-only.** There is no update or delete operation. Corrections are
  recorded as new entries.
- **Reason is required.** `actor`, `action`, `entity_type`, `entity_ref` and
  `reason` must be non-blank. `record` raises `ValueError` otherwise.
- **Nobody writes to the audit table directly.** Every module owner calls
  `AuditPort.record` for the actions they own.
- **Timestamps are service-owned.** `occurred_at` is set by the implementation
  in UTC; callers do not pass it.
- **Metadata is copied.** The implementation stores a copy so later caller
  mutations do not alter the saved record.

### Usage

```python
from app.modules.audit.service import InMemoryAudit

audit = InMemoryAudit()

record = audit.record(
    actor="admin-42",
    action="refund.approved",
    entity_type="payment",
    entity_ref="pay-1001",
    reason="Customer reported a duplicate charge",
    metadata={"amount": "150.00", "currency": "EGP"},
)
```

`audit.list_by_entity("pay-1001")` returns that entity's records in insertion
order.
