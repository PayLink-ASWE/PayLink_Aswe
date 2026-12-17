# Owner: P3 | catalog repository
"""Repository port and async SQLAlchemy implementation for the biller catalog."""

from __future__ import annotations

from decimal import Decimal
from typing import Protocol, runtime_checkable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.money import Money
from app.modules.catalog.contracts import (
    BillerNotFoundError,
    CatalogValidationError,
    DuplicateBillerError,
    DuplicateServiceError,
    ServiceNotFoundError,
)
from app.modules.catalog.domain import (
    BillerEntity,
    BillerServiceEntity,
    normalize_code,
    parse_required_fields_spec,
    serialize_required_fields_spec,
)
from app.modules.catalog.models import BillerModel, BillerServiceModel
from app.modules.catalog.schemas import (
    BillerProtocol,
    BillerStatus,
    RequiredFieldSpec,
    ServiceStatus,
)

_UNIQUE_SQLSTATE = "23505"


def _is_unique_violation(error: IntegrityError) -> bool:
    """Return True only when the database rejected a duplicate unique key."""
    original = error.orig
    if getattr(original, "sqlstate", None) == _UNIQUE_SQLSTATE:
        return True
    if getattr(original, "pgcode", None) == _UNIQUE_SQLSTATE:
        return True
    if getattr(original, "code", None) == _UNIQUE_SQLSTATE:
        return True
    if "uniqueviolation" in type(original).__name__.lower():
        return True
    message = str(original).lower()
    return "unique constraint" in message or "duplicate key value" in message


@runtime_checkable
class CatalogRepositoryProtocol(Protocol):
    """Read-only repository abstraction decoupling CatalogQueryPort from SQLAlchemy."""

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


@runtime_checkable
class CatalogAdminRepositoryProtocol(CatalogRepositoryProtocol, Protocol):
    """Full CRUD repository abstraction for catalog administration."""

    async def list_billers(
        self,
        *,
        category: str | None = None,
        active_only: bool = False,
    ) -> list[BillerEntity]:
        """Return billers with their services, optionally filtered."""
        ...

    async def create_biller(
        self,
        *,
        biller_code: str,
        name: str,
        category: str,
        protocol: BillerProtocol,
        status: BillerStatus,
    ) -> BillerEntity:
        """Persist a new biller record."""
        ...

    async def update_biller(
        self,
        biller_code: str,
        *,
        name: str | None = None,
        category: str | None = None,
        protocol: BillerProtocol | None = None,
        status: BillerStatus | None = None,
    ) -> BillerEntity:
        """Update an existing biller record."""
        ...

    async def create_service(
        self,
        biller_code: str,
        *,
        service_code: str,
        service_name: str,
        min_amount: Decimal,
        max_amount: Decimal,
        required_fields_spec: tuple[RequiredFieldSpec, ...],
        status: ServiceStatus,
    ) -> BillerServiceEntity:
        """Persist a new service under an existing biller."""
        ...

    async def update_service(
        self,
        biller_code: str,
        service_code: str,
        *,
        service_name: str | None = None,
        min_amount: Decimal | None = None,
        max_amount: Decimal | None = None,
        required_fields_spec: tuple[RequiredFieldSpec, ...] | None = None,
        status: ServiceStatus | None = None,
    ) -> BillerServiceEntity:
        """Update an existing service under a biller."""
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

    async def _get_biller_model(self, biller_code: str) -> BillerModel | None:
        normalized = normalize_code(biller_code)
        stmt = (
            select(BillerModel)
            .options(selectinload(BillerModel.services))
            .where(BillerModel.biller_code == normalized)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_billers(
        self,
        *,
        category: str | None = None,
        active_only: bool = False,
    ) -> list[BillerEntity]:
        """Query billers and eagerly load their services."""
        stmt = (
            select(BillerModel)
            .options(selectinload(BillerModel.services))
            .order_by(BillerModel.biller_code)
        )
        if active_only:
            stmt = stmt.where(BillerModel.status == BillerStatus.ACTIVE.value)
        if category is not None and category.strip():
            stmt = stmt.where(BillerModel.category == normalize_code(category))
        result = await self._session.execute(stmt)
        models = result.scalars().all()
        return [self._to_biller_entity(model) for model in models]

    async def list_active_billers(
        self,
        *,
        category: str | None = None,
    ) -> list[BillerEntity]:
        """Query active billers and eagerly load their services."""
        return await self.list_billers(category=category, active_only=True)

    async def get_biller_by_code(self, biller_code: str) -> BillerEntity | None:
        """Fetch a single biller and its services by biller_code."""
        model = await self._get_biller_model(biller_code)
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

    async def _flush_or_savepoint(self, *, add_model: object | None = None) -> None:
        """Flush changes inside a savepoint when in an active transaction.

        Using a savepoint prevents IntegrityError handling from rolling back an
        outer ``async with session.begin():`` block while still keeping unit-test
        session doubles (which do not implement ``in_transaction``) working.
        """
        in_tx = getattr(self._session, "in_transaction", None)
        if callable(in_tx) and in_tx():
            async with self._session.begin_nested():
                if add_model is not None:
                    self._session.add(add_model)
                await self._session.flush()
            return
        if add_model is not None:
            self._session.add(add_model)
        try:
            await self._session.flush()
        except IntegrityError:
            await self._session.rollback()
            raise

    async def create_biller(
        self,
        *,
        biller_code: str,
        name: str,
        category: str,
        protocol: BillerProtocol,
        status: BillerStatus,
    ) -> BillerEntity:
        """Insert a new biller and return its domain entity."""
        model = BillerModel(
            biller_code=normalize_code(biller_code),
            name=name.strip(),
            category=normalize_code(category),
            protocol=protocol.value,
            status=status.value,
        )
        try:
            await self._flush_or_savepoint(add_model=model)
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateBillerError(
                    f"Biller {model.biller_code!r} already exists."
                ) from exc
            raise CatalogValidationError(
                f"Biller {model.biller_code!r} violates a database constraint."
            ) from exc
        await self._session.refresh(model, attribute_names=["services"])
        return self._to_biller_entity(model)

    async def update_biller(
        self,
        biller_code: str,
        *,
        name: str | None = None,
        category: str | None = None,
        protocol: BillerProtocol | None = None,
        status: BillerStatus | None = None,
    ) -> BillerEntity:
        """Update an existing biller and return the refreshed entity."""
        model = await self._get_biller_model(biller_code)
        if model is None:
            raise BillerNotFoundError(f"Biller {biller_code!r} was not found.")
        if name is not None:
            model.name = name.strip()
        if category is not None:
            model.category = normalize_code(category)
        if protocol is not None:
            model.protocol = protocol.value
        if status is not None:
            model.status = status.value
        try:
            await self._flush_or_savepoint()
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateBillerError(
                    f"Biller {model.biller_code!r} already exists."
                ) from exc
            raise CatalogValidationError(
                f"Biller {model.biller_code!r} update violates a database constraint."
            ) from exc
        await self._session.refresh(model, attribute_names=["services"])
        return self._to_biller_entity(model)

    async def create_service(
        self,
        biller_code: str,
        *,
        service_code: str,
        service_name: str,
        min_amount: Decimal,
        max_amount: Decimal,
        required_fields_spec: tuple[RequiredFieldSpec, ...],
        status: ServiceStatus,
    ) -> BillerServiceEntity:
        """Insert a new service under biller_code."""
        biller = await self._get_biller_model(biller_code)
        if biller is None:
            raise BillerNotFoundError(f"Biller {biller_code!r} was not found.")
        model = BillerServiceModel(
            biller_id=biller.id,
            service_code=normalize_code(service_code),
            service_name=service_name.strip(),
            min_amount=min_amount,
            max_amount=max_amount,
            required_fields_spec=serialize_required_fields_spec(required_fields_spec),
            status=status.value,
        )
        try:
            await self._flush_or_savepoint(add_model=model)
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateServiceError(
                    f"Service {model.service_code!r} already exists for biller {biller.biller_code!r}."
                ) from exc
            raise CatalogValidationError(
                f"Service {model.service_code!r} for biller {biller.biller_code!r} "
                "violates a database constraint."
            ) from exc
        await self._session.refresh(model)
        return self._to_service_entity(biller.biller_code, model)

    async def update_service(
        self,
        biller_code: str,
        service_code: str,
        *,
        service_name: str | None = None,
        min_amount: Decimal | None = None,
        max_amount: Decimal | None = None,
        required_fields_spec: tuple[RequiredFieldSpec, ...] | None = None,
        status: ServiceStatus | None = None,
    ) -> BillerServiceEntity:
        """Update an existing biller service."""
        biller = await self._get_biller_model(biller_code)
        if biller is None:
            raise BillerNotFoundError(f"Biller {biller_code!r} was not found.")
        normalized_svc = normalize_code(service_code)
        stmt = select(BillerServiceModel).where(
            BillerServiceModel.biller_id == biller.id,
            BillerServiceModel.service_code == normalized_svc,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise ServiceNotFoundError(
                f"Service {normalized_svc!r} for biller {biller.biller_code!r} was not found."
            )
        if service_name is not None:
            model.service_name = service_name.strip()
        if min_amount is not None:
            model.min_amount = min_amount
        if max_amount is not None:
            model.max_amount = max_amount
        if required_fields_spec is not None:
            model.required_fields_spec = serialize_required_fields_spec(
                required_fields_spec
            )
        if status is not None:
            model.status = status.value
        try:
            await self._flush_or_savepoint()
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateServiceError(
                    f"Service {normalized_svc!r} already exists for biller "
                    f"{biller.biller_code!r}."
                ) from exc
            raise CatalogValidationError(
                f"Service {normalized_svc!r} for biller {biller.biller_code!r} "
                "update violates a database constraint."
            ) from exc
        await self._session.refresh(model)
        return self._to_service_entity(biller.biller_code, model)
