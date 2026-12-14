# Owner: P3 | SQLAlchemy fee repository database tests
"""Database-backed SQLite tests for SqlAlchemyFeeRepository rule precedence."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

import app.models  # noqa: F401 - ensure all ORM tables are registered for FKs
from app.core.database import Base
from app.modules.catalog.models import BillerModel, BillerServiceModel
from app.modules.fees.contracts import (
    FeeQuoteRequest,
    FeeRuleNotFoundError,
    FeeStrategyType,
)
from app.modules.fees.models import FeeRuleModel
from app.modules.fees.repository import SqlAlchemyFeeRepository
from app.modules.fees.service import FeeService


class _AsyncSqliteSessionAdapter:
    """AsyncSession-compatible wrapper delegating SQL execution to sync SQLite."""

    def __init__(self, sync_session: Session) -> None:
        self._sync = sync_session

    async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
        return self._sync.execute(statement, *args, **kwargs)


@pytest.fixture()
def db_session() -> Iterator[tuple[Session, _AsyncSqliteSessionAdapter]]:
    """Create an isolated in-memory SQLite database with the full PayLink schema."""
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _enable_sqlite_fks(dbapi_conn: Any, _connection_record: Any) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    sync_session = session_factory()
    try:
        yield sync_session, _AsyncSqliteSessionAdapter(sync_session)
    finally:
        sync_session.close()
        engine.dispose()


def _seed_biller_and_service(
    sync_session: Session,
    *,
    biller_code: str = "ELECTROCO",
    category: str = "ELECTRICITY",
    protocol: str = "REST_JSON",
    service_code: str = "POSTPAID_ELECTRICITY",
) -> tuple[BillerModel, BillerServiceModel]:
    biller = BillerModel(
        biller_code=biller_code,
        name=biller_code.title(),
        category=category,
        protocol=protocol,
        status="ACTIVE",
    )
    sync_session.add(biller)
    sync_session.flush()

    service = BillerServiceModel(
        biller_id=biller.id,
        service_code=service_code,
        service_name=f"{biller_code} Service",
        min_amount=Decimal("5.00"),
        max_amount=Decimal("10000.00"),
        required_fields_spec='[{"field_key":"meter","label":"Meter","input_type":"NUMERIC"}]',
        status="ACTIVE",
    )
    sync_session.add(service)
    sync_session.flush()
    return biller, service


def test_scope_precedence_service_over_biller_over_global(db_session) -> None:
    sync_session, async_session = db_session
    biller, service = _seed_biller_and_service(sync_session)
    other_biller, other_service = _seed_biller_and_service(
        sync_session,
        biller_code="AQUACO",
        category="WATER",
        protocol="SOAP_XML",
        service_code="WATER_BILL",
    )

    sync_session.add_all(
        [
            FeeRuleModel(
                biller_id=None,
                service_id=None,
                fee_type="FIXED",
                fixed_amount=Decimal("9.99"),
                status="ACTIVE",
            ),
            FeeRuleModel(
                biller_id=biller.id,
                service_id=None,
                fee_type="FIXED",
                fixed_amount=Decimal("2.50"),
                status="ACTIVE",
            ),
            FeeRuleModel(
                biller_id=biller.id,
                service_id=service.id,
                fee_type="FIXED",
                fixed_amount=Decimal("1.25"),
                status="ACTIVE",
            ),
            FeeRuleModel(
                biller_id=other_biller.id,
                service_id=None,
                fee_type="FIXED",
                fixed_amount=Decimal("3.00"),
                status="ACTIVE",
            ),
        ]
    )
    sync_session.commit()

    fee_service = FeeService(SqlAlchemyFeeRepository(async_session))  # type: ignore[arg-type]

    # Service-level wins over biller-level and global
    svc_quote = asyncio.run(
        fee_service.quote(
            FeeQuoteRequest(
                biller_code="ELECTROCO",
                category="ELECTRICITY",
                service_code="POSTPAID_ELECTRICITY",
                bill_amount=Decimal("100.00"),
            )
        )
    )
    assert svc_quote.fee_amount == Decimal("1.25")
    assert svc_quote.total_amount == Decimal("101.25")

    # Biller-level wins over global when no service-level rule matches
    biller_quote = asyncio.run(
        fee_service.quote(
            FeeQuoteRequest(
                biller_code="AQUACO",
                category="WATER",
                service_code=other_service.service_code,
                bill_amount=Decimal("100.00"),
            )
        )
    )
    assert biller_quote.fee_amount == Decimal("3.00")

    # Global fallback applies when biller has no biller/service rule
    global_quote = asyncio.run(
        fee_service.quote(
            FeeQuoteRequest(
                biller_code="UNKNOWNCO",
                category="INTERNET",
                bill_amount=Decimal("100.00"),
            )
        )
    )
    assert global_quote.fee_amount == Decimal("9.99")


def test_active_promotion_takes_priority_even_with_lower_id_than_standard_rule(
    db_session,
) -> None:
    sync_session, async_session = db_session
    biller, service = _seed_biller_and_service(sync_session)

    start = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    end = datetime(2026, 12, 31, 23, 59, tzinfo=UTC)

    # Active promo inserted FIRST (lower id)
    promo = FeeRuleModel(
        biller_id=biller.id,
        service_id=None,
        fee_type="FIXED",
        fixed_amount=Decimal("2.50"),
        is_promotional=True,
        promo_start_date=start,
        promo_end_date=end,
        status="ACTIVE",
    )
    # Standard rule inserted SECOND (higher id) at same biller scope
    standard = FeeRuleModel(
        biller_id=biller.id,
        service_id=None,
        fee_type="FIXED",
        fixed_amount=Decimal("2.50"),
        is_promotional=False,
        status="ACTIVE",
    )
    sync_session.add_all([promo, standard])
    sync_session.commit()

    fee_service = FeeService(SqlAlchemyFeeRepository(async_session))  # type: ignore[arg-type]

    quote = asyncio.run(
        fee_service.quote(
            FeeQuoteRequest(
                biller_code="ELECTROCO",
                category="ELECTRICITY",
                service_code=service.service_code,
                bill_amount=Decimal("250.00"),
                quoted_at=datetime(2026, 12, 15, 12, 0, tzinfo=UTC),
            )
        )
    )
    assert quote.applied_strategy is FeeStrategyType.PROMOTION
    assert quote.is_promotional is True
    assert quote.fee_amount == Decimal("0.00")
    assert quote.total_amount == Decimal("250.00")


def test_expired_and_future_promotions_exclude_and_fallback_to_standard_or_next_scope(
    db_session,
) -> None:
    sync_session, async_session = db_session
    biller, service = _seed_biller_and_service(sync_session)

    start = datetime(2026, 12, 10, 0, 0, tzinfo=UTC)
    end = datetime(2026, 12, 20, 23, 59, tzinfo=UTC)

    # Standard biller rule (lower id)
    biller_standard = FeeRuleModel(
        biller_id=biller.id,
        service_id=None,
        fee_type="FIXED",
        fixed_amount=Decimal("2.50"),
        is_promotional=False,
        status="ACTIVE",
    )
    # Promotional rule at biller scope (higher id)
    biller_promo = FeeRuleModel(
        biller_id=biller.id,
        service_id=None,
        fee_type="FIXED",
        fixed_amount=Decimal("2.50"),
        is_promotional=True,
        promo_start_date=start,
        promo_end_date=end,
        status="ACTIVE",
    )
    # Expired promo at service scope (no standard service rule -> must fall back to biller)
    service_expired_promo = FeeRuleModel(
        biller_id=biller.id,
        service_id=service.id,
        fee_type="FIXED",
        fixed_amount=Decimal("1.00"),
        is_promotional=True,
        promo_start_date=datetime(2026, 11, 1, 0, 0, tzinfo=UTC),
        promo_end_date=datetime(2026, 11, 30, 23, 59, tzinfo=UTC),
        status="ACTIVE",
    )
    sync_session.add_all([biller_standard, biller_promo, service_expired_promo])
    sync_session.commit()

    fee_service = FeeService(SqlAlchemyFeeRepository(async_session))  # type: ignore[arg-type]

    # Before biller_promo start date -> falls back to biller_standard (service_expired_promo excluded)
    before_start = asyncio.run(
        fee_service.quote(
            FeeQuoteRequest(
                biller_code="ELECTROCO",
                category="ELECTRICITY",
                service_code=service.service_code,
                bill_amount=Decimal("100.00"),
                quoted_at=start - timedelta(seconds=1),
            )
        )
    )
    assert before_start.applied_strategy is FeeStrategyType.FIXED
    assert before_start.is_promotional is False
    assert before_start.fee_amount == Decimal("2.50")
    assert before_start.total_amount == Decimal("102.50")

    # Exactly at start boundary -> promo active (0.00 EGP)
    at_start = asyncio.run(
        fee_service.quote(
            FeeQuoteRequest(
                biller_code="ELECTROCO",
                category="ELECTRICITY",
                service_code=service.service_code,
                bill_amount=Decimal("100.00"),
                quoted_at=start,
            )
        )
    )
    assert at_start.applied_strategy is FeeStrategyType.PROMOTION
    assert at_start.is_promotional is True
    assert at_start.fee_amount == Decimal("0.00")

    # Exactly at end boundary -> promo active (0.00 EGP)
    at_end = asyncio.run(
        fee_service.quote(
            FeeQuoteRequest(
                biller_code="ELECTROCO",
                category="ELECTRICITY",
                service_code=service.service_code,
                bill_amount=Decimal("100.00"),
                quoted_at=end,
            )
        )
    )
    assert at_end.applied_strategy is FeeStrategyType.PROMOTION
    assert at_end.is_promotional is True
    assert at_end.fee_amount == Decimal("0.00")

    # After end boundary -> expired promo excluded, falls back to biller_standard
    after_end = asyncio.run(
        fee_service.quote(
            FeeQuoteRequest(
                biller_code="ELECTROCO",
                category="ELECTRICITY",
                service_code=service.service_code,
                bill_amount=Decimal("100.00"),
                quoted_at=end + timedelta(seconds=1),
            )
        )
    )
    assert after_end.applied_strategy is FeeStrategyType.FIXED
    assert after_end.is_promotional is False
    assert after_end.fee_amount == Decimal("2.50")
    assert after_end.total_amount == Decimal("102.50")


def test_no_matching_or_only_expired_promo_raises_fee_rule_not_found(db_session) -> None:
    sync_session, async_session = db_session
    biller, _ = _seed_biller_and_service(sync_session)

    # Inactive rule + expired promo only
    sync_session.add_all(
        [
            FeeRuleModel(
                biller_id=biller.id,
                service_id=None,
                fee_type="FIXED",
                fixed_amount=Decimal("2.50"),
                status="INACTIVE",
            ),
            FeeRuleModel(
                biller_id=biller.id,
                service_id=None,
                fee_type="FIXED",
                fixed_amount=Decimal("2.50"),
                is_promotional=True,
                promo_start_date=datetime(2026, 1, 1, tzinfo=UTC),
                promo_end_date=datetime(2026, 1, 31, tzinfo=UTC),
                status="ACTIVE",
            ),
        ]
    )
    sync_session.commit()

    repo = SqlAlchemyFeeRepository(async_session)  # type: ignore[arg-type]
    fee_service = FeeService(repo)

    assert (
        asyncio.run(
            repo.get_active_rule(
                biller_code="ELECTROCO",
                quoted_at=datetime(2026, 12, 14, tzinfo=UTC),
            )
        )
        is None
    )

    with pytest.raises(FeeRuleNotFoundError):
        asyncio.run(
            fee_service.quote(
                FeeQuoteRequest(
                    biller_code="ELECTROCO",
                    category="ELECTRICITY",
                    bill_amount=Decimal("100.00"),
                    quoted_at=datetime(2026, 12, 14, tzinfo=UTC),
                )
            )
        )
