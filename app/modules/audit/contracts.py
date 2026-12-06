# Owner: P4 | audit contracts
"""Public contract for the audit module."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class AuditRecord:
    """An immutable entry in the append-only audit log."""

    actor: str
    action: str
    entity_type: str
    entity_ref: str
    reason: str
    metadata: dict[str, object]
    occurred_at: datetime


@runtime_checkable
class AuditPort(Protocol):
    """Append-only interface every module uses to record audit events."""

    def record(
        self,
        actor: str,
        action: str,
        entity_type: str,
        entity_ref: str,
        reason: str,
        metadata: dict | None = None,
    ) -> AuditRecord:
        """Record and return an audit entry."""
        ...
