# Owner: P3 | biller_integration models
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

BigIntPK = BigInteger().with_variant(Integer, "sqlite")


class CallbackEventModel(Base):
    """Durable deduplication log for verified async biller callbacks (FR-14)."""

    __tablename__ = "biller_callback_events"
    __table_args__ = (
        UniqueConstraint(
            "biller_code",
            "event_id",
            name="uq_biller_callback_events_biller_event",
        ),
        CheckConstraint(
            "processing_status IN ('CLAIMED', 'PROCESSED')",
            name="valid_callback_processing_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    biller_code: Mapped[str] = mapped_column(String(50), nullable=False)
    event_id: Mapped[str] = mapped_column(String(120), nullable=False)
    payment_reference: Mapped[str] = mapped_column(
        String(64), nullable=False, index=True
    )
    outcome: Mapped[str] = mapped_column(String(20), nullable=False)
    provider_reference: Mapped[str | None] = mapped_column(String(100), nullable=True)
    processing_status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="CLAIMED"
    )
    payment_state: Mapped[str | None] = mapped_column(String(30), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
