# Owner: P4 | audit contracts
"""Public contract for the audit module."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable

ALLOWED_ACTOR_ROLES: set[str] = {
    "CUSTOMER",
    "AGENT",
    "ADMIN",
    "SUPPORT",
    "SYSTEM",
}


class AuditValidationError(ValueError):
    """Raised when an audit record fails validation."""


@dataclass(frozen=True)
class AuditRecord:
    """An immutable entry in the append-only audit log."""

    actor_id: int | None
    actor_role: str
    action: str
    entity_name: str
    entity_id: str
    change_details: str | None
    ip_address: str | None
    created_at: datetime


@runtime_checkable
class AuditPort(Protocol):
    """Append-only async interface every module uses to record audit events."""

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
        """Record and return an audit entry."""
        ...
