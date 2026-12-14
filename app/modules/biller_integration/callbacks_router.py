# Owner: P3 | biller_integration callbacks router
"""Webhook callback endpoint and deduplication boundary for TopUpNet (P3 -> P2)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db_session
from app.modules.audit.contracts import AuditPort
from app.modules.audit.repository import AuditRepository
from app.modules.audit.service import AuditService
from app.modules.biller_integration.adapters.topupnet import TopUpNetAdapter
from app.modules.biller_integration.callback_deduplication import (
    SqlAlchemyCallbackDeduplicator,
)
from app.modules.biller_integration.port import (
    BillerPort,
    CallbackClaimResult,
    CallbackDeduplicationPort,
    CallbackValidationError,
    CallbackVerificationError,
    PaymentResultPort,
    ProviderResultAck,
    TransactionalCallbackDeduplicationPort,
)
from app.modules.payments.router import get_payment_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/callbacks", tags=["Biller Callbacks"])


class InMemoryCallbackDeduplicator(TransactionalCallbackDeduplicationPort):
    """Concurrency-safe in-memory CallbackDeduplicationPort for unit tests."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._events: dict[tuple[str, str], str | None] = {}

    async def is_processed(self, biller_code: str, event_id: str) -> bool:
        async with self._lock:
            return (biller_code.strip().upper(), event_id.strip()) in self._events

    async def mark_processed(self, biller_code: str, event_id: str) -> None:
        async with self._lock:
            key = (biller_code.strip().upper(), event_id.strip())
            self._events.setdefault(key, None)

    async def try_claim(
        self,
        *,
        biller_code: str,
        event_id: str,
        payment_reference: str,
        outcome: str,
        provider_reference: str | None = None,
    ) -> CallbackClaimResult:
        _ = (payment_reference, outcome, provider_reference)
        async with self._lock:
            key = (biller_code.strip().upper(), event_id.strip())
            if key in self._events:
                return CallbackClaimResult(
                    claimed=False,
                    payment_state=self._events[key],
                )
            self._events[key] = None
            return CallbackClaimResult(claimed=True, payment_state=None)

    async def complete_claim(
        self,
        *,
        biller_code: str,
        event_id: str,
        payment_state: str | None,
    ) -> None:
        async with self._lock:
            key = (biller_code.strip().upper(), event_id.strip())
            self._events[key] = payment_state


async def get_topupnet_adapter() -> AsyncIterator[BillerPort]:
    """Provide the configured TopUpNet BillerPort adapter.

    Until TopUpNet's official signature header and signing algorithm are
    finalized, TopUpNetAdapter uses UnconfiguredCallbackVerifier and fails
    closed with CallbackVerificationError (HTTP 401).
    """
    settings = get_settings()
    adapter = TopUpNetAdapter(
        base_url=settings.topupnet_base_url,
        timeout_seconds=float(settings.biller_timeout_seconds),
    )
    try:
        yield adapter
    finally:
        await adapter.aclose()


def get_callback_deduplicator(
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> CallbackDeduplicationPort:
    """Provide durable SQLAlchemy-backed CallbackDeduplicationPort."""
    return SqlAlchemyCallbackDeduplicator(session)


def get_payment_result_port(
    payment_service: PaymentResultPort = Depends(get_payment_service),  # noqa: B008
) -> PaymentResultPort:
    """Provide P2's PaymentResultPort (PaymentService.apply_provider_result)."""
    return payment_service


def get_callback_audit_port() -> AuditPort | None:
    """Optional AuditPort override hook; DB requests resolve AuditService via session."""
    return None


@asynccontextmanager
async def _atomic_callback_scope(
    deduplicator: CallbackDeduplicationPort,
) -> AsyncIterator[AsyncSession | None]:
    session = getattr(deduplicator, "_session", None)
    if session is None:
        yield None
        return
    if session.in_transaction():
        async with session.begin_nested():
            yield session
    else:
        async with session.begin():
            yield session


def _resolve_audit_port(
    explicit_audit: AuditPort | None,
    session: AsyncSession | None,
) -> AuditPort | None:
    if explicit_audit is not None:
        return explicit_audit
    if session is not None:
        return AuditService(AuditRepository(session))
    return None


async def _record_callback_audit(
    audit: AuditPort | None,
    *,
    action: str,
    biller_code: str,
    event_id: str,
    payment_reference: str,
    details: str,
) -> None:
    if audit is None:
        return
    await audit.record(
        actor_id=None,
        actor_role="SYSTEM",
        action=action,
        entity_name="biller_callback",
        entity_id=f"{biller_code}:{event_id}",
        change_details=f"payment_reference={payment_reference} {details}",
    )


@router.post("/topupnet", response_model=ProviderResultAck)
async def receive_topupnet_callback(
    request: Request,
    adapter: BillerPort = Depends(get_topupnet_adapter),  # noqa: B008
    deduplicator: CallbackDeduplicationPort = Depends(get_callback_deduplicator),  # noqa: B008
    payment_result_port: PaymentResultPort = Depends(get_payment_result_port),  # noqa: B008
    audit_port: AuditPort | None = Depends(get_callback_audit_port),  # noqa: B008
) -> ProviderResultAck:
    """Verify, validate, deduplicate, normalize, and hand off TopUpNet callback to P2."""
    raw_body = await request.body()
    try:
        event = adapter.parse_callback(raw_body, request.headers)
    except CallbackVerificationError as exc:
        logger.warning("Rejected TopUpNet callback due to invalid/missing signature.")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc
    except CallbackValidationError as exc:
        logger.warning("Rejected malformed TopUpNet callback payload.")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    async with _atomic_callback_scope(deduplicator) as session:
        audit = _resolve_audit_port(audit_port, session)

        if isinstance(deduplicator, TransactionalCallbackDeduplicationPort):
            claim = await deduplicator.try_claim(
                biller_code=event.biller_code,
                event_id=event.event_id,
                payment_reference=event.payment_reference,
                outcome=event.result.outcome.value,
                provider_reference=event.result.provider_reference,
            )
            if not claim.claimed:
                logger.info(
                    "Duplicate biller callback ignored biller=%s event_id=%s payment_reference=%s",
                    event.biller_code,
                    event.event_id,
                    event.payment_reference,
                )
                await _record_callback_audit(
                    audit,
                    action="CALLBACK_DUPLICATE_IGNORED",
                    biller_code=event.biller_code,
                    event_id=event.event_id,
                    payment_reference=event.payment_reference,
                    details=f"state={claim.payment_state}",
                )
                return ProviderResultAck(
                    payment_reference=event.payment_reference,
                    accepted=True,
                    duplicate=True,
                    payment_state=claim.payment_state,
                )

            ack = await payment_result_port.apply_provider_result(event.result)
            await deduplicator.complete_claim(
                biller_code=event.biller_code,
                event_id=event.event_id,
                payment_state=ack.payment_state,
            )
            await _record_callback_audit(
                audit,
                action=(
                    "CALLBACK_DUPLICATE_IGNORED"
                    if ack.duplicate
                    else "CALLBACK_PROCESSED"
                ),
                biller_code=event.biller_code,
                event_id=event.event_id,
                payment_reference=event.payment_reference,
                details=(
                    f"outcome={event.result.outcome.value} state={ack.payment_state}"
                ),
            )
            return ack

        if await deduplicator.is_processed(event.biller_code, event.event_id):
            logger.info(
                "Duplicate biller callback ignored biller=%s event_id=%s payment_reference=%s",
                event.biller_code,
                event.event_id,
                event.payment_reference,
            )
            await _record_callback_audit(
                audit,
                action="CALLBACK_DUPLICATE_IGNORED",
                biller_code=event.biller_code,
                event_id=event.event_id,
                payment_reference=event.payment_reference,
                details="state=unknown",
            )
            return ProviderResultAck(
                payment_reference=event.payment_reference,
                accepted=True,
                duplicate=True,
                payment_state=None,
            )

        ack = await payment_result_port.apply_provider_result(event.result)
        await deduplicator.mark_processed(event.biller_code, event.event_id)
        await _record_callback_audit(
            audit,
            action=(
                "CALLBACK_DUPLICATE_IGNORED" if ack.duplicate else "CALLBACK_PROCESSED"
            ),
            biller_code=event.biller_code,
            event_id=event.event_id,
            payment_reference=event.payment_reference,
            details=f"outcome={event.result.outcome.value} state={ack.payment_state}",
        )
        return ack
