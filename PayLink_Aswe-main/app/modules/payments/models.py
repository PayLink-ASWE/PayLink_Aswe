# Owner: P2 | payments models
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
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

BigIntPK = BigInteger().with_variant(Integer, "sqlite")


class PaymentModel(Base):
    """ORM model for the payments table (ER-Diagram)."""

    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint("bill_amount > 0", name="positive_bill_amount"),
        CheckConstraint("service_fee >= 0", name="nonnegative_service_fee"),
        CheckConstraint("agent_commission >= 0", name="nonnegative_agent_commission"),
        CheckConstraint("total_amount > 0", name="positive_total_amount"),
        CheckConstraint("currency = 'EGP'", name="valid_payment_currency"),
        CheckConstraint(
            "current_state IN ("
            "'Initiated', 'FundsHeld', 'SentToBiller', 'Completed', "
            "'Failed', 'Unknown', 'Rejected', 'Refunded'"
            ")",
            name="valid_payment_state",
        ),
        CheckConstraint(
            "retry_count >= 0 AND retry_count <= 3",
            name="valid_payment_retry_count",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    payment_reference: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False
    )
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    wallet_id: Mapped[int] = mapped_column(
        BigIntPK,
        ForeignKey("wallets.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    biller_id: Mapped[int] = mapped_column(
        BigIntPK,
        ForeignKey("billers.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    service_id: Mapped[int] = mapped_column(
        BigIntPK,
        ForeignKey("biller_services.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    agent_id: Mapped[int | None] = mapped_column(
        BigIntPK,
        ForeignKey("agents.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    biller_reference: Mapped[str | None] = mapped_column(String(100), nullable=True)
    provider_reference: Mapped[str | None] = mapped_column(String(100), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    dispatch_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    customer_account_number: Mapped[str] = mapped_column(String(100), nullable=False)
    bill_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    service_fee: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    agent_commission: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, server_default="0.00"
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, server_default="EGP"
    )
    current_state: Mapped[str] = mapped_column(
        String(30), nullable=False, server_default="Initiated", index=True
    )
    retry_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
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

    state_history: Mapped[list[PaymentStateHistoryModel]] = relationship(
        "PaymentStateHistoryModel",
        back_populates="payment",
    )
    refund_request: Mapped[RefundRequestModel | None] = relationship(
        "RefundRequestModel",
        back_populates="payment",
        uselist=False,
    )


class PaymentStateHistoryModel(Base):
    """Append-only audit trail of payment lifecycle transitions (ER-Diagram)."""

    __tablename__ = "payment_state_history"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    payment_id: Mapped[int] = mapped_column(
        BigIntPK,
        ForeignKey("payments.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    from_state: Mapped[str | None] = mapped_column(String(30), nullable=True)
    to_state: Mapped[str] = mapped_column(String(30), nullable=False)
    transition_event: Mapped[str] = mapped_column(String(100), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    payment: Mapped[PaymentModel] = relationship(
        "PaymentModel",
        back_populates="state_history",
    )


class RefundRequestModel(Base):
    """Customer refund dispute requests for Completed payments (FR-27)."""

    __tablename__ = "refund_requests"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'APPROVED', 'REJECTED')",
            name="valid_refund_request_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    payment_id: Mapped[int] = mapped_column(
        BigIntPK,
        ForeignKey("payments.id", ondelete="RESTRICT"),
        unique=True,
        nullable=False,
    )
    customer_id: Mapped[int] = mapped_column(
        BigIntPK,
        ForeignKey("customers.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="PENDING"
    )
    reviewed_by: Mapped[int | None] = mapped_column(
        BigIntPK,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    decision_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    payment: Mapped[PaymentModel] = relationship(
        "PaymentModel",
        back_populates="refund_request",
    )
