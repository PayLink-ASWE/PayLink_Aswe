"""Stable request hashing and replay validation for payment creation."""
import hashlib
import json
from typing import Any


class IdempotencyConflictError(ValueError):
    """An idempotency key was reused with a different request body."""


def request_fingerprint(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def ensure_same_request(stored_fingerprint: str | None, incoming_fingerprint: str) -> None:
    if stored_fingerprint is not None and stored_fingerprint != incoming_fingerprint:
        raise IdempotencyConflictError(
            "Idempotency-Key was already used with a different payment request."
        )
