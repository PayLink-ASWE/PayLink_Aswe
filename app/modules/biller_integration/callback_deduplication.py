# Owner: P3 | persistent callback deduplication repository
"""SQLAlchemy-backed transactional callback deduplication (FR-14)."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.biller_integration.models import CallbackEventModel
from app.modules.biller_integration.port import (
    CallbackClaimResult,
    TransactionalCallbackDeduplicationPort,
)


def _norm_biller(biller_code: str) -> str:
    return biller_code.strip().upper()


def _norm_event(event_id: str) -> str:
    return event_id.strip()


class SqlAlchemyCallbackDeduplicator(TransactionalCallbackDeduplicationPort):
    """Database-backed callback deduplicator enforcing UNIQUE(biller_code, event_id)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _find_event(
        self,
        biller_code: str,
        event_id: str,
    ) -> CallbackEventModel | None:
        stmt = select(CallbackEventModel).where(
            CallbackEventModel.biller_code == _norm_biller(biller_code),
            CallbackEventModel.event_id == _norm_event(event_id),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def is_processed(self, biller_code: str, event_id: str) -> bool:
        """Return True if (biller_code, event_id) is already recorded."""
        existing = await self._find_event(biller_code, event_id)
        return existing is not None

    async def mark_processed(self, biller_code: str, event_id: str) -> None:
        """Idempotently record a callback event as PROCESSED."""
        norm_biller = _norm_biller(biller_code)
        norm_event = _norm_event(event_id)
        existing = await self._find_event(norm_biller, norm_event)
        if existing is not None:
            if existing.processing_status != "PROCESSED":
                existing.processing_status = "PROCESSED"
                existing.processed_at = datetime.now(UTC)
                await self._session.flush()
            return

        model = CallbackEventModel(
            biller_code=norm_biller,
            event_id=norm_event,
            payment_reference="LEGACY",
            outcome="unknown",
            processing_status="PROCESSED",
            processed_at=datetime.now(UTC),
        )
        try:
            async with self._session.begin_nested():
                self._session.add(model)
                await self._session.flush()
        except IntegrityError:
            return

    async def try_claim(
        self,
        *,
        biller_code: str,
        event_id: str,
        payment_reference: str,
        outcome: str,
        provider_reference: str | None = None,
    ) -> CallbackClaimResult:
        """Atomically insert (biller_code, event_id) or report duplicate."""
        norm_biller = _norm_biller(biller_code)
        norm_event = _norm_event(event_id)
        model = CallbackEventModel(
            biller_code=norm_biller,
            event_id=norm_event,
            payment_reference=payment_reference.strip(),
            outcome=outcome.strip().lower(),
            provider_reference=(
                provider_reference.strip()
                if provider_reference and provider_reference.strip()
                else None
            ),
            processing_status="CLAIMED",
        )
        try:
            async with self._session.begin_nested():
                self._session.add(model)
                await self._session.flush()
        except IntegrityError:
            existing = await self._find_event(norm_biller, norm_event)
            return CallbackClaimResult(
                claimed=False,
                payment_state=existing.payment_state if existing is not None else None,
            )
        return CallbackClaimResult(claimed=True, payment_state=None)

    async def complete_claim(
        self,
        *,
        biller_code: str,
        event_id: str,
        payment_state: str | None,
    ) -> None:
        """Mark an existing claimed callback event as PROCESSED."""
        existing = await self._find_event(biller_code, event_id)
        if existing is None:
            return
        existing.processing_status = "PROCESSED"
        existing.payment_state = payment_state
        existing.processed_at = datetime.now(UTC)
        await self._session.flush()
