# Owner: P3 | catalog integrity-error mapping tests
"""Verify only true unique violations are translated into 409-level errors."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError

from app.modules.catalog.contracts import (
    CatalogValidationError,
    DuplicateBillerError,
)
from app.modules.catalog.repository import (
    SqlAlchemyCatalogRepository,
    _is_unique_violation,
)
from app.modules.catalog.schemas import BillerProtocol, BillerStatus


class _DatabaseError(Exception):
    """Minimal DBAPI error carrying PostgreSQL-style error metadata."""

    def __init__(self, message: str, *, sqlstate: str | None = None) -> None:
        super().__init__(message)
        self.sqlstate = sqlstate


class _FailingSession:
    """Session double that raises a configured IntegrityError on flush."""

    def __init__(self, original: Exception) -> None:
        self._original = original
        self.rolled_back = False

    def add(self, instance: Any) -> None:
        _ = instance

    async def flush(self) -> None:
        raise IntegrityError("INSERT INTO billers ...", {}, self._original)

    async def rollback(self) -> None:
        self.rolled_back = True

    async def refresh(self, instance: Any, attribute_names: Any = None) -> None:
        _ = (instance, attribute_names)


def _create_biller(repository: SqlAlchemyCatalogRepository) -> None:
    asyncio.run(
        repository.create_biller(
            biller_code="TESTCO",
            name="Test Utility Co",
            category="ELECTRICITY",
            protocol=BillerProtocol.REST_JSON,
            status=BillerStatus.ACTIVE,
        )
    )


def test_unique_violation_detection_matches_sqlite_and_postgres_shapes() -> None:
    sqlite_unique = IntegrityError(
        "INSERT ...", {}, Exception("UNIQUE constraint failed: billers.biller_code")
    )
    postgres_unique = IntegrityError(
        "INSERT ...",
        {},
        _DatabaseError("duplicate key value violates unique constraint", sqlstate="23505"),
    )
    postgres_check = IntegrityError(
        "INSERT ...",
        {},
        _DatabaseError(
            'new row for relation "billers" violates check constraint '
            '"valid_biller_category"'
        ),
    )

    assert _is_unique_violation(sqlite_unique) is True
    assert _is_unique_violation(postgres_unique) is True
    assert _is_unique_violation(postgres_check) is False


def test_create_biller_maps_only_unique_violations_to_duplicate() -> None:
    unique_session = _FailingSession(
        Exception("UNIQUE constraint failed: billers.biller_code")
    )
    with pytest.raises(DuplicateBillerError):
        _create_biller(SqlAlchemyCatalogRepository(unique_session))  # type: ignore[arg-type]
    assert unique_session.rolled_back is True

    check_session = _FailingSession(
        Exception("CHECK constraint failed: valid_biller_category")
    )
    with pytest.raises(CatalogValidationError):
        _create_biller(SqlAlchemyCatalogRepository(check_session))  # type: ignore[arg-type]
    assert check_session.rolled_back is True
