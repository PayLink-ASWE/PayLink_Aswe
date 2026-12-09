# Owner: P4 | audit port tests
"""Async tests for the audit contract, validation, and in-memory storage."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from app.modules.audit.contracts import (
    AuditPort,
    AuditRecord,
    AuditValidationError,
)
from app.modules.audit.repository import AuditRepository
from app.modules.audit.service import AuditService, InMemoryAudit


class _StubAuditRepository:
    """Minimal repository double used to exercise AuditService without a DB."""

    def __init__(self) -> None:
        self.records: list[AuditRecord] = []

    async def add(self, record: AuditRecord) -> AuditRecord:
        self.records.append(record)
        return record

    async def list_by_entity(
        self,
        entity_name: str,
        entity_id: str,
    ) -> list[AuditRecord]:
        return [
            record
            for record in self.records
            if record.entity_name == entity_name
            and record.entity_id == entity_id
        ]

    async def count_by_action(self, action: str) -> int:
        return sum(1 for record in self.records if record.action == action)


def _valid_fields() -> dict[str, object]:
    return {
        "actor_id": 7,
        "actor_role": "CUSTOMER",
        "action": "payment.refund",
        "entity_name": "payment",
        "entity_id": "pay-123",
        "change_details": "Customer requested a refund",
    }


def test_in_memory_audit_when_checked_then_satisfies_audit_port() -> None:
    audit = InMemoryAudit()

    assert isinstance(audit, AuditPort)


def test_audit_service_when_checked_then_satisfies_audit_port() -> None:
    service = AuditService(_StubAuditRepository())

    assert isinstance(service, AuditPort)


def test_record_when_valid_input_then_returns_utc_timestamp() -> None:
    audit = InMemoryAudit()
    before = datetime.now(UTC)

    record = asyncio.run(audit.record(**_valid_fields()))

    after = datetime.now(UTC)
    assert record.actor_id == 7
    assert record.actor_role == "CUSTOMER"
    assert record.action == "payment.refund"
    assert record.entity_name == "payment"
    assert record.entity_id == "pay-123"
    assert record.change_details == "Customer requested a refund"
    assert record.ip_address is None
    assert record.created_at.tzinfo is UTC
    assert record.created_at.utcoffset() == timedelta(0)
    assert before <= record.created_at <= after


def test_record_when_actor_role_invalid_then_raises_audit_validation_error() -> None:
    fields = _valid_fields()
    fields["actor_role"] = "GUEST"

    with pytest.raises(AuditValidationError, match="actor_role"):
        asyncio.run(InMemoryAudit().record(**fields))


def test_record_when_action_empty_then_raises_audit_validation_error() -> None:
    fields = _valid_fields()
    fields["action"] = "   "

    with pytest.raises(AuditValidationError, match="action"):
        asyncio.run(InMemoryAudit().record(**fields))


def test_record_when_entity_id_empty_then_raises_audit_validation_error() -> None:
    fields = _valid_fields()
    fields["entity_id"] = ""

    with pytest.raises(AuditValidationError, match="entity_id"):
        asyncio.run(InMemoryAudit().record(**fields))


def test_record_when_admin_without_change_details_then_raises_audit_validation_error() -> None:
    fields = _valid_fields()
    fields["actor_role"] = "ADMIN"
    fields["change_details"] = "  "

    with pytest.raises(AuditValidationError, match="change_details"):
        asyncio.run(InMemoryAudit().record(**fields))


def test_record_when_system_without_change_details_then_accepts_record() -> None:
    fields = _valid_fields()
    fields["actor_role"] = "SYSTEM"
    fields["change_details"] = None

    record = asyncio.run(InMemoryAudit().record(**fields))

    assert record.actor_role == "SYSTEM"
    assert record.change_details is None


def test_record_when_ip_address_too_long_then_raises_audit_validation_error() -> None:
    fields = _valid_fields()
    fields["ip_address"] = "1" * 46

    with pytest.raises(AuditValidationError, match="ip_address"):
        asyncio.run(InMemoryAudit().record(**fields))


def test_record_when_called_with_wallet_keywords_then_persists_record() -> None:
    repository = _StubAuditRepository()
    service = AuditService(repository)

    record = asyncio.run(
        service.record(
            actor_id=None,
            actor_role="SYSTEM",
            action="WALLET_TOPUP",
            entity_name="wallet",
            entity_id="42",
            change_details="source=SIMULATED_CARD amount=10.00 ref=TOP-1",
        )
    )

    assert record.action == "WALLET_TOPUP"
    assert record.entity_name == "wallet"
    assert record.entity_id == "42"
    assert record.change_details == (
        "source=SIMULATED_CARD amount=10.00 ref=TOP-1"
    )
    assert repository.records == [record]


def test_audit_implementations_when_inspected_then_expose_no_update_or_delete_methods() -> None:
    service = AuditService(_StubAuditRepository())
    audit = InMemoryAudit()

    for candidate in (service, audit, AuditRepository):
        assert not hasattr(candidate, "update")
        assert not hasattr(candidate, "delete")
