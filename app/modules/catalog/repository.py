# Owner: P3 | catalog repository
"""Repository port and async SQLAlchemy implementation for the biller catalog."""

from __future__ import annotations

from decimal import Decimal
from typing import Protocol, runtime_checkable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.money import Money
from app.modules.catalog.domain import (
    BillerEntity,
    BillerServiceEntity,
    normalize_code,
    parse_required_fields_spec,
)
from app.modules.catalog.models import BillerModel, BillerServiceModel
from app.modules.catalog.schemas import BillerProtocol, BillerStatus, ServiceStatus


@runtime_checkable
class CatalogRepositoryProtocol(Protocol):
    """Repository abstraction decoupling CatalogService from SQLAlchemy."""

    async def list_active_billers(
        self,
        *,
        category: str | None = None,
    ) -> list[BillerEntity]:
        """Return active billers with their services, optionally filtered by category."""
        ...

    async def get_biller_by_code(self, biller_code: str) -> BillerEntity | None:
        """Return a biller entity by biller_code or None if not found."""
        ...

    async def get_service_by_code(
        self,
        biller_code: str,
        service_code: str,
    ) -> tuple[BillerEntity, BillerServiceEntity] | None:
        """Return (biller, service) pair for the given codes, or None if missing."""
        ...


class SqlAlchemyCatalogRepository:
    """Async SQLAlchemy repository backed by P1's BillerModel and BillerServiceModel."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_service_entity(
        biller_code: str,
        model: BillerServiceModel,
    ) -> BillerServiceEntity:
        return BillerServiceEntity(
            id=model.id,
            biller_code=biller_code,
            service_code=model.service_code,
            service_name=model.service_name,
            min_amount=Money(Decimal(model.min_amount)),
            max_amount=Money(Decimal(model.max_amount)),
            required_fields_spec=parse_required_fields_spec(model.required_fields_spec),
            status=ServiceStatus(model.status),
            created_at=model.created_at,
            updated_at=model.updated_at,
        )

    @classmethod
    def _to_biller_entity(cls, model: BillerModel) -> BillerEntity:
        services = tuple(
            cls._to_service_entity(model.biller_code, svc)
            for svc in sorted(model.services, key=lambda item: item.service_code)
        )
        return BillerEntity(
            id=model.id,
            biller_code=model.biller_code,
            name=model.name,
            category=model.category,
            protocol=BillerProtocol(model.protocol),
            status=BillerStatus(model.status),
            services=services,
            created_at=model.created_at,
            updated_at=model.updated_at,
        )

    async def list_active_billers(
        self,
        *,
        category: str | None = None,
    ) -> list[BillerEntity]:
        """Query active billers and eagerly load their services."""
        stmt = (
            select(BillerModel)
            .options(selectinload(BillerModel.services))
            .where(BillerModel.status == BillerStatus.ACTIVE.value)
            .order_by(BillerModel.biller_code)
        )
        if category is not None and category.strip():
            stmt = stmt.where(BillerModel.category == normalize_code(category))
        result = await self._session.execute(stmt)
        models = result.scalars().all()
        return [self._to_biller_entity(model) for model in models]

    async def get_biller_by_code(self, biller_code: str) -> BillerEntity | None:
        """Fetch a single biller and its services by biller_code."""
        normalized = normalize_code(biller_code)
        stmt = (
            select(BillerModel)
            .options(selectinload(BillerModel.services))
            .where(BillerModel.biller_code == normalized)
        )
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        if model is None:
            return None
        return self._to_biller_entity(model)

    async def get_service_by_code(
        self,
        biller_code: str,
        service_code: str,
    ) -> tuple[BillerEntity, BillerServiceEntity] | None:
        """Fetch a biller and matching service by normalized codes."""
        biller = await self.get_biller_by_code(biller_code)
        if biller is None:
            return None
        target_service = normalize_code(service_code)
        for service in biller.services:
            if service.service_code.upper() == target_service:
                return biller, service
        return None
