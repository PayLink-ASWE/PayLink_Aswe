# Owner: P3 | catalog models
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

BigIntPK = BigInteger().with_variant(Integer, "sqlite")


class BillerModel(Base):
    """ORM model for the billers table (ER-Diagram)."""

    __tablename__ = "billers"
    __table_args__ = (
        CheckConstraint(
            "category IN ('ELECTRICITY', 'WATER', 'MOBILE', 'INTERNET')",
            name="valid_biller_category",
        ),
        CheckConstraint(
            "protocol IN ('REST_JSON', 'SOAP_XML', 'REST_ASYNC', 'BATCH_CSV')",
            name="valid_biller_protocol",
        ),
        CheckConstraint(
            "status IN ('ACTIVE', 'DISABLED')",
            name="valid_biller_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    biller_code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    category: Mapped[str] = mapped_column(String(30), nullable=False)
    protocol: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="ACTIVE"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    services: Mapped[list[BillerServiceModel]] = relationship(
        "BillerServiceModel",
        back_populates="biller",
    )


class BillerServiceModel(Base):
    """ORM model for the biller_services table (ER-Diagram)."""

    __tablename__ = "biller_services"
    __table_args__ = (
        UniqueConstraint("biller_id", "service_code", name="uq_biller_service_code"),
        CheckConstraint("min_amount >= 5.00", name="valid_service_min_amount"),
        CheckConstraint("max_amount <= 10000.00", name="valid_service_max_amount"),
        CheckConstraint("max_amount >= min_amount", name="valid_service_amount_range"),
        CheckConstraint(
            "status IN ('ACTIVE', 'DISABLED')",
            name="valid_service_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    biller_id: Mapped[int] = mapped_column(
        BigIntPK,
        ForeignKey("billers.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    service_code: Mapped[str] = mapped_column(String(50), nullable=False)
    service_name: Mapped[str] = mapped_column(String(100), nullable=False)
    min_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    max_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    required_fields_spec: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="ACTIVE"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    biller: Mapped[BillerModel] = relationship(
        "BillerModel",
        back_populates="services",
    )
