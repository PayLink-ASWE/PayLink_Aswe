# Owner: P3 | shared adapter parsing and HTTP helpers
"""Internal helpers shared across biller adapters without leaking provider specifics."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

import httpx


def parse_egp_amount(value: object) -> Decimal:
    """Parse an external monetary value into quantized 2-decimal-place Decimal."""
    if isinstance(value, bool):
        raise TypeError(f"Boolean is not a valid monetary value: {value!r}")
    try:
        dec = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Invalid provider monetary value: {value!r}") from exc
    if not dec.is_finite():
        raise ValueError(f"Non-finite provider monetary value: {value!r}")
    return dec.quantize(Decimal("0.01"))


def create_async_http_client(
    *,
    base_url: str,
    timeout_seconds: float,
    headers: dict[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> httpx.AsyncClient:
    """Construct an isolated httpx.AsyncClient for a single biller adapter."""
    return httpx.AsyncClient(
        base_url=base_url.rstrip("/"),
        timeout=httpx.Timeout(timeout_seconds),
        headers=headers or {},
        transport=transport,
    )
