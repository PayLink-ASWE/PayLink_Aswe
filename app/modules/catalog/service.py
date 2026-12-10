# Owner: P3 | catalog service
"""Catalog application service skeleton implementing CatalogQueryPort."""

from __future__ import annotations

from app.modules.catalog.contracts import (
    BillerDisabledError,
    BillerNotFoundError,
    CatalogQueryPort,
)
from app.modules.catalog.domain import normalize_code
from app.modules.catalog.repository import CatalogRepositoryProtocol
from app.modules.catalog.schemas import BillerCatalogSummary, BillerServiceResponse


class CatalogService(CatalogQueryPort):
    """Application service for querying active billers and validating inputs.

    Full Admin CRUD operations are intentionally deferred to subsequent days.
    """

    def __init__(self, repository: CatalogRepositoryProtocol) -> None:
        self._repository = repository

    async def list_active_billers(
        self,
        category: str | None = None,
    ) -> list[BillerCatalogSummary]:
        """Return active billers and their active services, optionally by category."""
        normalized_category = (
            normalize_code(category) if category is not None and category.strip() else None
        )
        billers = await self._repository.list_active_billers(category=normalized_category)
        return [
            biller.to_catalog_summary(active_only=True)
            for biller in billers
            if biller.is_active
        ]

    async def get_active_service(
        self,
        biller_code: str,
        service_code: str,
    ) -> BillerServiceResponse:
        """Return active service metadata or raise BillerNotFoundError/BillerDisabledError."""
        match = await self._repository.get_service_by_code(biller_code, service_code)
        if match is None:
            raise BillerNotFoundError(
                f"Service '{service_code}' for biller '{biller_code}' was not found."
            )
        biller, service = match
        if not biller.is_active:
            raise BillerDisabledError(f"Biller '{biller.biller_code}' is disabled.")
        if not service.is_active:
            raise BillerDisabledError(
                f"Service '{service.service_code}' for biller '{biller.biller_code}' is disabled."
            )
        return service.to_response()

    async def validate_service_inputs(
        self,
        biller_code: str,
        service_code: str,
        customer_account_number: str,
        extra_fields: dict[str, str] | None = None,
    ) -> None:
        """Validate billing inputs against the active service's required_fields_spec."""
        match = await self._repository.get_service_by_code(biller_code, service_code)
        if match is None:
            raise BillerNotFoundError(
                f"Service '{service_code}' for biller '{biller_code}' was not found."
            )
        biller, service = match
        if not biller.is_active:
            raise BillerDisabledError(f"Biller '{biller.biller_code}' is disabled.")
        if not service.is_active:
            raise BillerDisabledError(
                f"Service '{service.service_code}' for biller '{biller.biller_code}' is disabled."
            )
        service.validate_inputs(customer_account_number, extra_fields=extra_fields)
