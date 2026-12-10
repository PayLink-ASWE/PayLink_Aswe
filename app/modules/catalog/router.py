# Owner: P3 | catalog router
"""FastAPI router skeleton for read-only catalog queries."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.modules.catalog.contracts import CatalogQueryPort
from app.modules.catalog.repository import SqlAlchemyCatalogRepository
from app.modules.catalog.schemas import BillerCatalogSummary
from app.modules.catalog.service import CatalogService

router = APIRouter(prefix="/api/v1/billers", tags=["Catalog"])


def get_catalog_service(
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> CatalogQueryPort:
    """FastAPI dependency constructing CatalogService with its SQLAlchemy repository."""
    return CatalogService(SqlAlchemyCatalogRepository(session))


@router.get("", response_model=list[BillerCatalogSummary])
async def list_billers(
    category: str | None = Query(default=None),
    service: CatalogQueryPort = Depends(get_catalog_service),  # noqa: B008
) -> list[BillerCatalogSummary]:
    """Skeleton endpoint returning active billers and services (FR-7 / US-09)."""
    return await service.list_active_billers(category=category)
