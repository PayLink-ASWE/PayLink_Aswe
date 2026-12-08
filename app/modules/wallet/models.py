# Owner: P1 | wallet models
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
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

BigIntPK = BigInteger().with_variant(Integer, "sqlite")


class WalletModel(Base):
    """ORM model for wallets (zero mutable balance columns; derived from ledger)."""

    __tablename__ = "wallets"
    __table_args__ = (
        CheckConstraint("currency = 'EGP'", name="valid_wallet_currency"),
        CheckConstraint(
            "status IN ('ACTIVE', 'FROZEN', 'CLOSED')",
            name="valid_wallet_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigIntPK,
        ForeignKey("users.id", ondelete="RESTRICT"),
        unique=True,
        nullable=False,
    )
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, server_default="EGP"
    )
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

    user: Mapped["UserModel"] = relationship(  # type: ignore[name-defined]  # noqa: F821
        "UserModel",
        back_populates="wallet",
    )
    ledger_entries: Mapped[list[LedgerEntryModel]] = relationship(
        "LedgerEntryModel",
        back_populates="wallet",
    )


class LedgerEntryModel(Base):
    """Immutable append-only double-entry financial ledger (ER-Diagram)."""

    __tablename__ = "ledger_entries"
    __table_args__ = (
        CheckConstraint(
            "entry_type IN ('CREDIT', 'DEBIT')",
            name="valid_entry_type",
        ),
        CheckConstraint(
            "balance_type IN ('AVAILABLE', 'HELD')",
            name="valid_balance_type",
        ),
        CheckConstraint(
            "operation_type IN ("
            "'TOPUP', 'PAYMENT_HOLD', 'HOLD_RELEASE', "
            "'PAYMENT_SETTLE', 'FEE_CHARGE', 'COMMISSION_CREDIT', 'REFUND'"
            ")",
            name="valid_operation_type",
        ),
        CheckConstraint("amount > 0", name="positive_ledger_amount"),
        CheckConstraint("currency = 'EGP'", name="valid_ledger_currency"),
        UniqueConstraint(
            "wallet_id",
            "entry_type",
            "balance_type",
            "operation_type",
            "reference_id",
            name="uq_ledger_entries_idempotent_op",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    wallet_id: Mapped[int] = mapped_column(
        BigIntPK,
        ForeignKey("wallets.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    entry_type: Mapped[str] = mapped_column(String(10), nullable=False)
    balance_type: Mapped[str] = mapped_column(String(15), nullable=False)
    operation_type: Mapped[str] = mapped_column(String(30), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, server_default="EGP"
    )
    reference_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    payment_id: Mapped[int | None] = mapped_column(
        BigIntPK,
        ForeignKey("payments.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    wallet: Mapped[WalletModel] = relationship(
        "WalletModel",
        back_populates="ledger_entries",
    )
