# Owner: P4 | audit service
"""Shared audit validation, in-memory storage, and the audit service."""

from __future__ import annotations

from datetime import UTC, datetime

from app.modules.audit.contracts import (
    ALLOWED_ACTOR_ROLES,
    AuditRecord,
    AuditValidationError,
)
from app.modules.audit.repository import AuditRepositoryProtocol

MAX_IP_ADDRESS_LENGTH = 45
_REASON_REQUIRED_ROLES = frozenset({"ADMIN", "SUPPORT"})


def validate_audit_input(
    *,
    actor_role: str,
    action: str,
    entity_name: str,
    entity_id: str,
    change_details: str | None,
    ip_address: str | None,
) -> None:
    """Validate the fields shared by every audit implementation.

    ``ADMIN`` and ``SUPPORT`` actions must carry a non-blank
    ``change_details`` value so the reason required by FR-25 is recorded.
    """
    _require_non_blank("action", action)
    _require_non_blank("entity_name", entity_name)
    _require_non_blank("entity_id", entity_id)

    if actor_role not in ALLOWED_ACTOR_ROLES:
        allowed = ", ".join(sorted(ALLOWED_ACTOR_ROLES))
        raise AuditValidationError(f"actor_role must be one of: {allowed}.")

    if actor_role in _REASON_REQUIRED_ROLES:
        _require_non_blank("change_details", change_details)

    if ip_address is not None and len(ip_address) > MAX_IP_ADDRESS_LENGTH:
        raise AuditValidationError(
            f"ip_address must not exceed {MAX_IP_ADDRESS_LENGTH} characters."
        )


def _require_non_blank(name: str, value: str | None) -> None:
    if not isinstance(value, str) or not value.strip():
        raise AuditValidationError(f"{name} must not be empty or whitespace.")


class InMemoryAudit:
    """Append-only, in-memory audit log for tests and local wiring."""

    def __init__(self) -> None:
        self._records: list[AuditRecord] = []

    async def record(
        self,
        *,
        actor_id: int | None,
        actor_role: str,
        action: str,
        entity_name: str,
        entity_id: str,
        change_details: str | None = None,
        ip_address: str | None = None,
    ) -> AuditRecord:
        """Validate, append, and return a new audit entry."""
        validate_audit_input(
            actor_role=actor_role,
            action=action,
            entity_name=entity_name,
            entity_id=entity_id,
            change_details=change_details,
            ip_address=ip_address,
        )
        record = AuditRecord(
            actor_id=actor_id,
            actor_role=actor_role,
            action=action,
            entity_name=entity_name,
            entity_id=entity_id,
            change_details=change_details,
            ip_address=ip_address,
            created_at=datetime.now(UTC),
        )
        self._records.append(record)
        return record

    def list_by_entity(
        self,
        entity_name: str,
        entity_id: str,
    ) -> list[AuditRecord]:
        """Return this entity's records in insertion order."""
        return [
            record
            for record in self._records
            if record.entity_name == entity_name
            and record.entity_id == entity_id
        ]


class AuditService:
    """Validate audit input and persist it through an audit repository."""

    def __init__(self, repository: AuditRepositoryProtocol) -> None:
        self._repository = repository

    async def record(
        self,
        *,
        actor_id: int | None,
        actor_role: str,
        action: str,
        entity_name: str,
        entity_id: str,
        change_details: str | None = None,
        ip_address: str | None = None,
    ) -> AuditRecord:
        """Validate, persist, and return a new audit entry."""
        validate_audit_input(
            actor_role=actor_role,
            action=action,
            entity_name=entity_name,
            entity_id=entity_id,
            change_details=change_details,
            ip_address=ip_address,
        )
        record = AuditRecord(
            actor_id=actor_id,
            actor_role=actor_role,
            action=action,
            entity_name=entity_name,
            entity_id=entity_id,
            change_details=change_details,
            ip_address=ip_address,
            created_at=datetime.now(UTC),
        )
        return await self._repository.add(record)
