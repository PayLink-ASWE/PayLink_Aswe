# Owner: P3 | catalog router
"""FastAPI routers for catalog queries and catalog administration."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db_session
from app.core.security import AuthenticatedActor, require_admin
from app.modules.audit.contracts import AuditPort
from app.modules.audit.repository import AuditRepository
from app.modules.audit.service import AuditService
from app.modules.catalog.contracts import (
    BillerDisabledError,
    BillerNotFoundError,
    CatalogAuthorizationError,
    CatalogError,
    CatalogValidationError,
    DuplicateBillerError,
    DuplicateServiceError,
    ServiceNotFoundError,
)
from app.modules.catalog.repository import SqlAlchemyCatalogRepository
from app.modules.catalog.schemas import (
    BillerCatalogSummary,
    BillerCreateRequest,
    BillerResponse,
    BillerServiceCreateRequest,
    BillerServiceResponse,
    BillerServiceUpdateRequest,
    BillerUpdateRequest,
)
from app.modules.catalog.service import CatalogActor, CatalogService

router = APIRouter(prefix="/api/v1/billers", tags=["Catalog"])
admin_router = APIRouter(prefix="/api/v1/admin/billers", tags=["Catalog Admin"])


def get_audit_port(
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> AuditPort:
    """Provide the shared AuditPort backed by the request-scoped DB session."""
    return AuditService(AuditRepository(session))


def get_catalog_service(
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    audit_port: AuditPort = Depends(get_audit_port),  # noqa: B008
) -> CatalogService:
    """FastAPI dependency constructing CatalogService with repository and audit port."""
    settings = get_settings()
    return CatalogService(
        SqlAlchemyCatalogRepository(session),
        audit_port=audit_port,
        min_single_payment_egp=settings.min_single_payment_egp,
        max_single_payment_egp=settings.max_single_payment_egp,
    )


def require_admin_actor(
    actor: AuthenticatedActor = Depends(require_admin),  # noqa: B008
) -> CatalogActor:
    """Adapt the authenticated ADMIN actor into the catalog actor context."""
    return CatalogActor(
        user_id=actor.user_id,
        role=actor.role,
        ip_address=actor.ip_address,
    )


def _raise_http_for_catalog_error(exc: CatalogError) -> None:
    if isinstance(exc, CatalogAuthorizationError):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, (BillerNotFoundError, ServiceNotFoundError)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, (DuplicateBillerError, DuplicateServiceError)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, BillerDisabledError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Biller service temporarily unavailable",
        )
    if isinstance(exc, CatalogValidationError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.get("", response_model=list[BillerCatalogSummary])
async def list_billers(
    category: str | None = Query(default=None),
    service: CatalogService = Depends(get_catalog_service),  # noqa: B008
) -> list[BillerCatalogSummary]:
    """Return active billers and services, optionally filtered by category (FR-7)."""
    return await service.list_active_billers(category=category)


@router.get(
    "/{biller_code}/services/{service_code}",
    response_model=BillerServiceResponse,
)
async def get_active_service(
    biller_code: str,
    service_code: str,
    service: CatalogService = Depends(get_catalog_service),  # noqa: B008
) -> BillerServiceResponse:
    """Return active service metadata and required input field specs (FR-7)."""
    try:
        return await service.get_active_service(biller_code, service_code)
    except CatalogError as exc:
        _raise_http_for_catalog_error(exc)


@admin_router.get(
    "",
    response_model=list[BillerCatalogSummary],
)
async def list_billers_admin(
    category: str | None = Query(default=None),
    actor: CatalogActor = Depends(require_admin_actor),  # noqa: B008
    service: CatalogService = Depends(get_catalog_service),  # noqa: B008
) -> list[BillerCatalogSummary]:
    """List all billers and services including DISABLED entries (FR-6)."""
    try:
        return await service.list_all_billers(actor=actor, category=category)
    except CatalogError as exc:
        _raise_http_for_catalog_error(exc)


@admin_router.get(
    "/{biller_code}",
    response_model=BillerCatalogSummary,
)
async def get_biller_admin(
    biller_code: str,
    actor: CatalogActor = Depends(require_admin_actor),  # noqa: B008
    service: CatalogService = Depends(get_catalog_service),  # noqa: B008
) -> BillerCatalogSummary:
    """Inspect a biller and all of its services regardless of status (FR-6)."""
    try:
        return await service.get_biller_summary_admin(biller_code, actor=actor)
    except CatalogError as exc:
        _raise_http_for_catalog_error(exc)


@admin_router.post(
    "",
    response_model=BillerResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_biller(
    payload: BillerCreateRequest,
    actor: CatalogActor = Depends(require_admin_actor),  # noqa: B008
    service: CatalogService = Depends(get_catalog_service),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> BillerResponse:
    """Add a new biller to the catalog (FR-6 / US-08)."""
    try:
        # Same request-scoped session as CatalogService/AuditPort (FastAPI caches
        # the get_db_session dependency), so the mutation and its audit entry commit
        # together or roll back together.
        async with session.begin():
            return await service.create_biller(payload, actor=actor)
    except CatalogError as exc:
        _raise_http_for_catalog_error(exc)


@admin_router.patch(
    "/{biller_code}",
    response_model=BillerResponse,
)
async def update_biller(
    biller_code: str,
    payload: BillerUpdateRequest,
    actor: CatalogActor = Depends(require_admin_actor),  # noqa: B008
    service: CatalogService = Depends(get_catalog_service),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> BillerResponse:
    """Update a biller or toggle ACTIVE/DISABLED status (FR-6 / US-08)."""
    try:
        async with session.begin():
            return await service.update_biller(
                biller_code,
                payload,
                actor=actor,
            )
    except CatalogError as exc:
        _raise_http_for_catalog_error(exc)


@admin_router.post(
    "/{biller_code}/services",
    response_model=BillerServiceResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_service(
    biller_code: str,
    payload: BillerServiceCreateRequest,
    actor: CatalogActor = Depends(require_admin_actor),  # noqa: B008
    service: CatalogService = Depends(get_catalog_service),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> BillerServiceResponse:
    """Add a service under an existing biller (FR-6 / US-08)."""
    try:
        async with session.begin():
            return await service.create_service(
                biller_code,
                payload,
                actor=actor,
            )
    except CatalogError as exc:
        _raise_http_for_catalog_error(exc)


@admin_router.patch(
    "/{biller_code}/services/{service_code}",
    response_model=BillerServiceResponse,
)
async def update_service(
    biller_code: str,
    service_code: str,
    payload: BillerServiceUpdateRequest,
    actor: CatalogActor = Depends(require_admin_actor),  # noqa: B008
    service: CatalogService = Depends(get_catalog_service),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> BillerServiceResponse:
    """Update service metadata or activate/deactivate a service (FR-6 / US-08)."""
    try:
        async with session.begin():
            return await service.update_service(
                biller_code,
                service_code,
                payload,
                actor=actor,
            )
    except CatalogError as exc:
        _raise_http_for_catalog_error(exc)
