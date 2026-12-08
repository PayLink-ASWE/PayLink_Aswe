# Owner: P1 | accounts models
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
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

BigIntPK = BigInteger().with_variant(Integer, "sqlite")


class UserModel(Base):
    """ORM model for the users table (ER-Diagram)."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "role IN ('CUSTOMER', 'AGENT', 'ADMIN', 'SUPPORT', 'SYSTEM')",
            name="valid_user_role",
        ),
        CheckConstraint(
            "status IN ('ACTIVE', 'BLOCKED', 'PENDING')",
            name="valid_user_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    phone_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="ACTIVE"
    )
    blocked_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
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

    customer: Mapped[CustomerModel | None] = relationship(
        "CustomerModel",
        back_populates="user",
        uselist=False,
    )
    agent: Mapped[AgentModel | None] = relationship(
        "AgentModel",
        back_populates="user",
        uselist=False,
    )
    wallet: Mapped["WalletModel | None"] = relationship(  # type: ignore[name-defined]  # noqa: F821
        "WalletModel",
        back_populates="user",
        uselist=False,
    )


class CustomerModel(Base):
    """ORM model for the customers table (ER-Diagram)."""

    __tablename__ = "customers"
    __table_args__ = (
        CheckConstraint(
            "verification_level IN ('BASIC', 'VERIFIED')",
            name="valid_verification_level",
        ),
        CheckConstraint(
            "daily_payment_limit > 0",
            name="positive_daily_payment_limit",
        ),
    )

    id: Mapped[int] = mapped_column(
        BigIntPK,
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    verification_level: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="BASIC"
    )
    national_id: Mapped[str | None] = mapped_column(
        String(14), unique=True, nullable=True
    )
    kyc_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    daily_payment_limit: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, server_default="5000.00"
    )

    user: Mapped[UserModel] = relationship("UserModel", back_populates="customer")


class AgentModel(Base):
    """ORM model for the agents table (ER-Diagram)."""

    __tablename__ = "agents"
    __table_args__ = (
        CheckConstraint(
            "commission_rate >= 0 AND commission_rate <= 1",
            name="valid_commission_rate",
        ),
    )

    id: Mapped[int] = mapped_column(
        BigIntPK,
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    agency_name: Mapped[str] = mapped_column(String(150), nullable=False)
    terminal_id: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    commission_rate: Mapped[Decimal] = mapped_column(
        Numeric(5, 4), nullable=False, server_default="0.4000"
    )
    location_address: Mapped[str | None] = mapped_column(String(255), nullable=True)

    user: Mapped[UserModel] = relationship("UserModel", back_populates="agent")
