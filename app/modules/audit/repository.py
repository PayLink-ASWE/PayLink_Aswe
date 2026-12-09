# Owner: P4 | audit repository
"""Async SQLAlchemy repository for the append-only audit log."""

from __future__ import annotations

from datetime import UTC
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.audit.contracts import AuditRecord
from app.modules.audit.models import AuditLogModel


class AuditRepositoryProtocol(Protocol):
    """Repository abstraction decoupling AuditService from SQLAlchemy."""

    async def add(self, record: AuditRecord) -> AuditRecord: ...

    async def list_by_entity(
        self,
        entity_name: str,
        entity_id: str,
    ) -> list[AuditRecord]: ...

    async def count_by_action(self, action: str) -> int: ...


class AuditRepository:
    """Async SQLAlchemy repository for audit_log rows.

    The repository only inserts and flushes. It never commits or rolls back,
    so the caller keeps ownership of the surrounding transaction.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, record: AuditRecord) -> AuditRecord:
        """Insert and flush one audit row without committing it."""
        model = AuditLogModel(
            actor_id=record.actor_id,
            actor_role=record.actor_role,
            action=record.action,
            entity_name=record.entity_name,
            entity_id=record.entity_id,
            change_details=record.change_details,
            ip_address=record.ip_address,
        )
        self._session.add(model)
        await self._session.flush()

        if model.created_at is None:
            await self._session.refresh(model, attribute_names=["created_at"])

        return self._to_record(model)

    async def list_by_entity(
        self,
        entity_name: str,
        entity_id: str,
    ) -> list[AuditRecord]:
        """Return matching rows ordered by ID to preserve insertion order."""
        stmt = (
            select(AuditLogModel)
            .where(
                AuditLogModel.entity_name == entity_name,
                AuditLogModel.entity_id == entity_id,
            )
            .order_by(AuditLogModel.id)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [self._to_record(row) for row in rows]

    async def count_by_action(self, action: str) -> int:
        """Return how many rows have the given action."""
        stmt = (
            select(func.count())
            .select_from(AuditLogModel)
            .where(AuditLogModel.action == action)
        )
        return int((await self._session.execute(stmt)).scalar_one())

    @staticmethod
    def _to_record(model: AuditLogModel) -> AuditRecord:
        created_at = model.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)
        else:
            created_at = created_at.astimezone(UTC)

        return AuditRecord(
            actor_id=model.actor_id,
            actor_role=model.actor_role,
            action=model.action,
            entity_name=model.entity_name,
            entity_id=model.entity_id,
            change_details=model.change_details,
            ip_address=model.ip_address,
            created_at=created_at,
        )
