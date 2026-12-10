# Owner: P3 | biller_integration callbacks router
"""Webhook callback endpoint and deduplication boundary for TopUpNet (P3 -> P2)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.modules.biller_integration.port import (
    BillerPort,
    CallbackDeduplicationPort,
    CallbackValidationError,
    CallbackVerificationError,
    PaymentResultPort,
    ProviderResultAck,
)

router = APIRouter(prefix="/api/v1/callbacks", tags=["Biller Callbacks"])


class InMemoryCallbackDeduplicator(CallbackDeduplicationPort):
    """In-memory CallbackDeduplicationPort for unit tests until DB table G-02 is agreed."""

    def __init__(self) -> None:
        self._processed: set[tuple[str, str]] = set()

    async def is_processed(self, biller_code: str, event_id: str) -> bool:
        return (biller_code.strip().upper(), event_id.strip()) in self._processed

    async def mark_processed(self, biller_code: str, event_id: str) -> None:
        self._processed.add((biller_code.strip().upper(), event_id.strip()))


def get_topupnet_adapter() -> BillerPort:
    """Dependency providing the TopUpNet BillerPort adapter (wired at app root)."""
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=(
            "TopUpNet adapter is not wired: awaiting confirmed TopUpNet base URL "
            "and callback signature configuration."
        ),
    )


def get_callback_deduplicator() -> CallbackDeduplicationPort:
    """Dependency providing CallbackDeduplicationPort (pending DB migration G-02)."""
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=(
            "Persistent callback deduplication requires team schema agreement "
            "(callback_events migration G-02)."
        ),
    )


def get_payment_result_port() -> PaymentResultPort:
    """Dependency providing P2's PaymentResultPort (awaiting P2 PaymentService)."""
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="P2 PaymentResultPort implementation is not yet wired.",
    )


@router.post("/topupnet", response_model=ProviderResultAck)
async def receive_topupnet_callback(
    request: Request,
    adapter: BillerPort = Depends(get_topupnet_adapter),  # noqa: B008
    deduplicator: CallbackDeduplicationPort = Depends(get_callback_deduplicator),  # noqa: B008
    payment_result_port: PaymentResultPort = Depends(get_payment_result_port),  # noqa: B008
) -> ProviderResultAck:
    """Verify, validate, deduplicate, normalize, and hand off TopUpNet callback to P2."""
    raw_body = await request.body()
    try:
        event = adapter.parse_callback(raw_body, request.headers)
    except CallbackVerificationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc
    except CallbackValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    if await deduplicator.is_processed(event.biller_code, event.event_id):
        return ProviderResultAck(
            payment_reference=event.payment_reference,
            accepted=True,
            duplicate=True,
            payment_state=None,
        )

    ack = await payment_result_port.apply_provider_result(event.result)
    await deduplicator.mark_processed(event.biller_code, event.event_id)
    return ack
