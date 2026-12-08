# Owner: P4 | audit port tests
"""Tests for the audit port contract and in-memory implementation."""

from datetime import UTC, datetime, timedelta

import pytest

from app.modules.audit.contracts import AuditPort, AuditRecord
from app.modules.audit.service import InMemoryAudit


def _valid_fields() -> dict[str, object]:
    return {
        "actor": "admin-1",
        "action": "payment.refund",
        "entity_type": "payment",
        "entity_ref": "pay-123",
        "reason": "Customer requested a refund",
    }


def test_record_when_valid_entry_then_returns_record_with_utc_timestamp() -> None:
    audit = InMemoryAudit()
    before = datetime.now(UTC)

    record = audit.record(**_valid_fields())

    after = datetime.now(UTC)
    assert record.actor == "admin-1"
    assert record.action == "payment.refund"
    assert record.entity_type == "payment"
    assert record.entity_ref == "pay-123"
    assert record.reason == "Customer requested a refund"
    assert record.occurred_at.tzinfo is UTC
    assert record.occurred_at.utcoffset() == timedelta(0)
    assert before <= record.occurred_at <= after


def test_record_when_reason_empty_then_raises_value_error() -> None:
    audit = InMemoryAudit()
    fields = _valid_fields()
    fields["reason"] = "   "

    with pytest.raises(ValueError):
        audit.record(**fields)


def test_record_when_actor_empty_then_raises_value_error() -> None:
    audit = InMemoryAudit()
    fields = _valid_fields()
    fields["actor"] = ""

    with pytest.raises(ValueError):
        audit.record(**fields)


def test_list_by_entity_when_multiple_entities_then_returns_only_matching_in_order() -> None:
    audit = InMemoryAudit()
    audit.record(
        actor="admin-1",
        action="first",
        entity_type="payment",
        entity_ref="pay-1",
        reason="First entry",
    )
    audit.record(
        actor="admin-1",
        action="other",
        entity_type="payment",
        entity_ref="pay-2",
        reason="Other entity",
    )
    audit.record(
        actor="admin-1",
        action="second",
        entity_type="payment",
        entity_ref="pay-1",
        reason="Second entry",
    )

    records = audit.list_by_entity("pay-1")

    assert [record.action for record in records] == ["first", "second"]
    assert all(record.entity_ref == "pay-1" for record in records)


def test_record_when_original_metadata_mutated_then_stored_record_unchanged() -> None:
    audit = InMemoryAudit()
    metadata: dict[str, object] = {
        "source": "api",
        "amount": "150.00",
        "nested": {"note": "original"},
    }

    record = audit.record(**_valid_fields(), metadata=metadata)

    metadata["source"] = "changed"
    metadata["amount"] = "999.00"
    nested = metadata["nested"]
    assert isinstance(nested, dict)
    nested["note"] = "changed"

    assert record.metadata["source"] == "api"
    assert record.metadata["amount"] == "150.00"
    assert record.metadata["nested"] == {"note": "original"}
    assert audit.list_by_entity("pay-123")[0].metadata["source"] == "api"


def test_service_when_inspected_then_exposes_no_update_or_delete_method() -> None:
    audit = InMemoryAudit()

    assert not hasattr(audit, "update")
    assert not hasattr(audit, "delete")


def test_in_memory_audit_when_checked_then_satisfies_audit_port() -> None:
    audit = InMemoryAudit()

    assert isinstance(audit, AuditPort)

    port: AuditPort = audit
    record = port.record(**_valid_fields())

    assert isinstance(record, AuditRecord)
