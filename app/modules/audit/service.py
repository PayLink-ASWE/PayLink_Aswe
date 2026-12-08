# Owner: P4 | audit service
"""In-memory implementation of the audit port."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime

from app.modules.audit.contracts import AuditPort, AuditRecord


class InMemoryAudit(AuditPort):
    """Append-only, in-memory audit log."""

    def __init__(self) -> None:
        self._records: list[AuditRecord] = []

    def record(
        self,
        actor: str,
        action: str,
        entity_type: str,
        entity_ref: str,
        reason: str,
        metadata: dict | None = None,
    ) -> AuditRecord:
        """Validate, store and return a new audit entry."""
        _require_non_blank("actor", actor)
        _require_non_blank("action", action)
        _require_non_blank("entity_type", entity_type)
        _require_non_blank("entity_ref", entity_ref)
        _require_non_blank("reason", reason)

        record = AuditRecord(
            actor=actor,
            action=action,
            entity_type=entity_type,
            entity_ref=entity_ref,
            reason=reason,
            metadata=deepcopy(metadata) if metadata is not None else {},
            occurred_at=datetime.now(UTC),
        )
        self._records.append(record)
        return record

    def list_by_entity(self, entity_ref: str) -> list[AuditRecord]:
        """Return this entity's records in insertion order."""
        return [
            record for record in self._records if record.entity_ref == entity_ref
        ]


def _require_non_blank(name: str, value: str) -> None:
    if not value or not value.strip():
        raise ValueError(f"{name} must not be empty or whitespace")
