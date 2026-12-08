# Owner: P4 | reconciliation models
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

BigIntPK = BigInteger().with_variant(Integer, "sqlite")


class SettlementRecordModel(Base):
    """ORM model for the settlement_records table (ER-Diagram)."""

    __tablename__ = "settlement_records"
    __table_args__ = (
        CheckConstraint(
            "reconciliation_status IN ("
            "'MATCHED', 'DISCREPANCY_AMOUNT', "
            "'MISSING_IN_PAYLINK', 'MISSING_IN_BILLER'"
            ")",
            name="valid_reconciliation_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    biller_id: Mapped[int] = mapped_column(
        BigIntPK,
        ForeignKey("billers.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    settlement_file_name: Mapped[str] = mapped_column(String(150), nullable=False)
    settlement_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    biller_payment_reference: Mapped[str] = mapped_column(
        String(100), nullable=False, index=True
    )
    paylink_payment_id: Mapped[int | None] = mapped_column(
        BigIntPK,
        ForeignKey("payments.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    reconciliation_status: Mapped[str] = mapped_column(String(30), nullable=False)
    discrepancy_details: Mapped[str | None] = mapped_column(Text, nullable=True)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
