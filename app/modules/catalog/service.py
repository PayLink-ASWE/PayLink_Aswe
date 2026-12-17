# Owner: P3 | catalog service
"""Catalog application service implementing read queries and admin CRUD."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.modules.audit.contracts import AuditPort
from app.modules.catalog.contracts import (
    BillerDisabledError,
    BillerNotFoundError,
    CatalogAuthorizationError,
    CatalogQueryPort,
    CatalogValidationError,
    ServiceNotFoundError,
)
from app.modules.catalog.domain import (
    PLATFORM_MAX_AMOUNT_EGP,
    PLATFORM_MIN_AMOUNT_EGP,
    build_money_bounds,
    normalize_code,
    validate_category,
    validate_required_fields_spec,
)
from app.modules.catalog.repository import (
    CatalogAdminRepositoryProtocol,
    CatalogRepositoryProtocol,
)
from app.modules.catalog.schemas import (
    BillerCatalogSummary,
    BillerCreateRequest,
    BillerResponse,
    BillerServiceCreateRequest,
    BillerServiceResponse,
    BillerServiceUpdateRequest,
    BillerStatus,
    BillerUpdateRequest,
    ServiceStatus,
)


@dataclass(frozen=True, slots=True)
class CatalogActor:
    """Authenticated actor context passed to Catalog admin operations."""

    user_id: int | None
    role: str
    ip_address: str | None = None


class CatalogService(CatalogQueryPort):
    """Application service for querying active billers and managing catalog CRUD."""

    def __init__(
        self,
        repository: CatalogRepositoryProtocol,
        *,
        audit_port: AuditPort | None = None,
        min_single_payment_egp: Decimal = PLATFORM_MIN_AMOUNT_EGP,
        max_single_payment_egp: Decimal = PLATFORM_MAX_AMOUNT_EGP,
    ) -> None:
        self._repository = repository
        self._audit = audit_port
        self._min_amount = min_single_payment_egp
        self._max_amount = max_single_payment_egp

    @staticmethod
    def _require_admin(actor: CatalogActor) -> None:
        if actor.role.strip().upper() != "ADMIN":
            raise CatalogAuthorizationError(
                f"Role {actor.role!r} is not authorized for catalog admin operations."
            )

    def _admin_repo(self) -> CatalogAdminRepositoryProtocol:
        if not isinstance(self._repository, CatalogAdminRepositoryProtocol):
            raise TypeError(
                "Configured catalog repository does not support admin CRUD mutations."
            )
        return self._repository

    async def _record_audit(
        self,
        *,
        actor: CatalogActor,
        action: str,
        entity_name: str,
        entity_id: str,
        reason: str,
    ) -> None:
        if self._audit is None:
            return
        await self._audit.record(
            actor_id=actor.user_id,
            actor_role=actor.role.strip().upper(),
            action=action,
            entity_name=entity_name,
            entity_id=entity_id,
            change_details=reason.strip(),
            ip_address=actor.ip_address,
        )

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
            raise ServiceNotFoundError(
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
            raise ServiceNotFoundError(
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

    async def get_biller(self, biller_code: str) -> BillerResponse:
        """Return a biller regardless of ACTIVE/DISABLED status."""
        biller = await self._repository.get_biller_by_code(biller_code)
        if biller is None:
            raise BillerNotFoundError(f"Biller {biller_code!r} was not found.")
        return biller.to_response()

    async def list_all_billers(
        self,
        *,
        actor: CatalogActor,
        category: str | None = None,
    ) -> list[BillerCatalogSummary]:
        """Return all billers and services (including DISABLED) for ADMIN inspection."""
        self._require_admin(actor)
        normalized_category = (
            normalize_code(category) if category is not None and category.strip() else None
        )
        billers = await self._admin_repo().list_billers(
            category=normalized_category,
            active_only=False,
        )
        return [biller.to_catalog_summary(active_only=False) for biller in billers]

    async def get_biller_summary_admin(
        self,
        biller_code: str,
        *,
        actor: CatalogActor,
    ) -> BillerCatalogSummary:
        """Return a biller and all its services (ACTIVE and DISABLED) for ADMIN."""
        self._require_admin(actor)
        biller = await self._repository.get_biller_by_code(biller_code)
        if biller is None:
            raise BillerNotFoundError(f"Biller {biller_code!r} was not found.")
        return biller.to_catalog_summary(active_only=False)

    async def get_service(
        self,
        biller_code: str,
        service_code: str,
    ) -> BillerServiceResponse:
        """Return service metadata regardless of ACTIVE/DISABLED status."""
        match = await self._repository.get_service_by_code(biller_code, service_code)
        if match is None:
            raise ServiceNotFoundError(
                f"Service '{service_code}' for biller '{biller_code}' was not found."
            )
        _, service = match
        return service.to_response()

    async def create_biller(
        self,
        request: BillerCreateRequest,
        *,
        actor: CatalogActor,
    ) -> BillerResponse:
        """Create a new biller in the catalog and record an audit event (FR-6)."""
        self._require_admin(actor)
        created = await self._admin_repo().create_biller(
            biller_code=normalize_code(request.biller_code),
            name=request.name.strip(),
            category=validate_category(request.category),
            protocol=request.protocol,
            status=request.status,
        )
        await self._record_audit(
            actor=actor,
            action="biller.created",
            entity_name="biller",
            entity_id=created.biller_code,
            reason=request.reason,
        )
        return created.to_response()

    async def update_biller(
        self,
        biller_code: str,
        request: BillerUpdateRequest,
        *,
        actor: CatalogActor,
    ) -> BillerResponse:
        """Update biller metadata or ACTIVE/DISABLED status and record audit (FR-6)."""
        self._require_admin(actor)
        if (
            request.name is None
            and request.category is None
            and request.protocol is None
            and request.status is None
        ):
            raise CatalogValidationError(
                "At least one field must be provided when updating a biller."
            )
        updated = await self._admin_repo().update_biller(
            normalize_code(biller_code),
            name=request.name.strip() if request.name is not None else None,
            category=(
                validate_category(request.category)
                if request.category is not None
                else None
            ),
            protocol=request.protocol,
            status=request.status,
        )
        action = (
            "biller.disabled"
            if request.status is BillerStatus.DISABLED
            else "biller.updated"
        )
        await self._record_audit(
            actor=actor,
            action=action,
            entity_name="biller",
            entity_id=updated.biller_code,
            reason=request.reason,
        )
        return updated.to_response()

    async def create_service(
        self,
        biller_code: str,
        request: BillerServiceCreateRequest,
        *,
        actor: CatalogActor,
    ) -> BillerServiceResponse:
        """Create a new biller service with validated bounds and field specs (FR-6)."""
        self._require_admin(actor)
        min_money, max_money = build_money_bounds(
            request.min_amount,
            request.max_amount,
            platform_min=self._min_amount,
            platform_max=self._max_amount,
        )
        validated_specs = validate_required_fields_spec(request.required_fields_spec)
        created = await self._admin_repo().create_service(
            normalize_code(biller_code),
            service_code=normalize_code(request.service_code),
            service_name=request.service_name.strip(),
            min_amount=min_money.to_decimal(),
            max_amount=max_money.to_decimal(),
            required_fields_spec=validated_specs,
            status=request.status,
        )
        await self._record_audit(
            actor=actor,
            action="biller_service.created",
            entity_name="biller_service",
            entity_id=f"{created.biller_code}:{created.service_code}",
            reason=request.reason,
        )
        return created.to_response()

    async def update_service(
        self,
        biller_code: str,
        service_code: str,
        request: BillerServiceUpdateRequest,
        *,
        actor: CatalogActor,
    ) -> BillerServiceResponse:
        """Update an existing biller service or toggle ACTIVE/DISABLED status (FR-6)."""
        self._require_admin(actor)
        if (
            request.service_name is None
            and request.min_amount is None
            and request.max_amount is None
            and request.required_fields_spec is None
            and request.status is None
        ):
            raise CatalogValidationError(
                "At least one field must be provided when updating a biller service."
            )
        norm_biller = normalize_code(biller_code)
        norm_service = normalize_code(service_code)
        match = await self._repository.get_service_by_code(norm_biller, norm_service)
        if match is None:
            raise ServiceNotFoundError(
                f"Service '{norm_service}' for biller '{norm_biller}' was not found."
            )
        _, existing = match

        merged_min = (
            request.min_amount
            if request.min_amount is not None
            else existing.min_amount.to_decimal()
        )
        merged_max = (
            request.max_amount
            if request.max_amount is not None
            else existing.max_amount.to_decimal()
        )
        min_money, max_money = build_money_bounds(
            merged_min,
            merged_max,
            platform_min=self._min_amount,
            platform_max=self._max_amount,
        )
        validated_specs = (
            validate_required_fields_spec(request.required_fields_spec)
            if request.required_fields_spec is not None
            else None
        )
        updated = await self._admin_repo().update_service(
            norm_biller,
            norm_service,
            service_name=(
                request.service_name.strip()
                if request.service_name is not None
                else None
            ),
            min_amount=min_money.to_decimal() if request.min_amount is not None else None,
            max_amount=max_money.to_decimal() if request.max_amount is not None else None,
            required_fields_spec=validated_specs,
            status=request.status,
        )
        if request.status is ServiceStatus.DISABLED:
            action = "biller_service.disabled"
        elif request.status is ServiceStatus.ACTIVE:
            action = "biller_service.activated"
        else:
            action = "biller_service.updated"
        await self._record_audit(
            actor=actor,
            action=action,
            entity_name="biller_service",
            entity_id=f"{updated.biller_code}:{updated.service_code}",
            reason=request.reason,
        )
        return updated.to_response()
