# Owner: P3 | fees models
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

BigIntPK = BigInteger().with_variant(Integer, "sqlite")


class FeeRuleModel(Base):
    """ORM model for the fee_rules table (ER-Diagram)."""

    __tablename__ = "fee_rules"
    __table_args__ = (
        CheckConstraint(
            "fee_type IN ('FIXED', 'PERCENTAGE', 'TIERED')",
            name="valid_fee_type",
        ),
        CheckConstraint(
            "status IN ('ACTIVE', 'INACTIVE')",
            name="valid_fee_rule_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    biller_id: Mapped[int | None] = mapped_column(
        BigIntPK,
        ForeignKey("billers.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    service_id: Mapped[int | None] = mapped_column(
        BigIntPK,
        ForeignKey("biller_services.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    fee_type: Mapped[str] = mapped_column(String(30), nullable=False)
    fixed_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    percentage_rate: Mapped[Decimal | None] = mapped_column(
        Numeric(5, 4), nullable=True
    )
    min_fee: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    tier_threshold: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 2), nullable=True
    )
    tier_below_fee: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 2), nullable=True
    )
    tier_above_fee: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 2), nullable=True
    )
    is_promotional: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa.false()
    )
    promo_start_date: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    promo_end_date: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="ACTIVE"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
