# Owner: P3 | catalog contracts
"""Public contracts for querying active billers, services, and input specs."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from app.modules.catalog.schemas import BillerCatalogSummary, BillerServiceResponse


class CatalogError(Exception):
    """Base error raised across the biller catalog boundary."""


class BillerNotFoundError(CatalogError, LookupError):
    """Raised when a requested biller_code does not exist in the catalog."""


class BillerDisabledError(CatalogError):
    """Raised when a biller or service is currently DISABLED."""


class ServiceInputValidationError(CatalogError, ValueError):
    """Raised when customer input fails the service's required_fields_spec."""


class ServiceNotFoundError(BillerNotFoundError):
    """Raised when a requested service_code does not exist under a biller."""


class DuplicateBillerError(CatalogError, ValueError):
    """Raised when attempting to create a biller with an existing biller_code."""


class DuplicateServiceError(CatalogError, ValueError):
    """Raised when attempting to create a service with an existing service_code."""


class CatalogValidationError(CatalogError, ValueError):
    """Raised when catalog configuration violates platform or domain constraints."""


class CatalogAuthorizationError(CatalogError, PermissionError):
    """Raised when a non-ADMIN actor attempts a catalog admin mutation."""


@runtime_checkable
class CatalogQueryPort(Protocol):
    """Read-only contract exposing catalog metadata to Inquiry and Payment modules."""

    async def list_active_billers(
        self,
        category: str | None = None,
    ) -> list[BillerCatalogSummary]:
        """Return active billers and their active services, optionally by category."""
        ...

    async def get_active_service(
        self,
        biller_code: str,
        service_code: str,
    ) -> BillerServiceResponse:
        """Return active service metadata or raise BillerNotFoundError/BillerDisabledError."""
        ...

    async def validate_service_inputs(
        self,
        biller_code: str,
        service_code: str,
        customer_account_number: str,
        extra_fields: dict[str, str] | None = None,
    ) -> None:
        """Validate billing inputs against the active service's required_fields_spec."""
        ...
