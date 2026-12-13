# Owner: P2 | shared error definitions
"""Shared application error hierarchy and FastAPI exception mapping."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse


class PayLinkError(Exception):
    """Base error raised by PayLink domain and application services."""

    default_code = "paylink_error"
    default_status_code = status.HTTP_400_BAD_REQUEST

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.default_code
        self.status_code = status_code or self.default_status_code
        self.details = dict(details) if details is not None else {}

    def to_dict(self) -> dict[str, Any]:
        """Serialize error into a consistent JSON response payload."""
        payload: dict[str, Any] = {
            "error": {
                "code": self.code,
                "message": self.message,
            }
        }
        if self.details:
            payload["error"]["details"] = self.details
        return payload


class DomainValidationError(PayLinkError):
    """Raised when input or domain invariants fail validation."""

    default_code = "validation_error"
    default_status_code = status.HTTP_400_BAD_REQUEST


class AuthenticationError(PayLinkError):
    """Raised when caller credentials or JWT token are missing/invalid."""

    default_code = "authentication_failed"
    default_status_code = status.HTTP_401_UNAUTHORIZED


class AuthorizationError(PayLinkError):
    """Raised when an authenticated actor lacks required role/ownership."""

    default_code = "forbidden"
    default_status_code = status.HTTP_403_FORBIDDEN


class ResourceNotFoundError(PayLinkError):
    """Raised when a requested entity does not exist."""

    default_code = "not_found"
    default_status_code = status.HTTP_404_NOT_FOUND


class ConflictError(PayLinkError):
    """Raised when an operation conflicts with current resource state."""

    default_code = "conflict"
    default_status_code = status.HTTP_409_CONFLICT


class IdempotencyConflictError(ConflictError):
    """Raised when an Idempotency-Key is reused with a different payload."""

    default_code = "idempotency_payload_mismatch"
    default_status_code = status.HTTP_409_CONFLICT


class InvalidStateTransitionError(ConflictError):
    """Raised when a state machine transition violates allowed lifecycle rules."""

    default_code = "invalid_state_transition"
    default_status_code = status.HTTP_409_CONFLICT


class RateLimitExceededError(PayLinkError):
    """Raised when velocity or rate-limit protection blocks an account."""

    default_code = "rate_limit_exceeded"
    default_status_code = status.HTTP_429_TOO_MANY_REQUESTS


class UpstreamUnavailableError(PayLinkError):
    """Raised when a required biller or external service is disabled/unavailable."""

    default_code = "service_unavailable"
    default_status_code = status.HTTP_503_SERVICE_UNAVAILABLE


def to_http_exception(exc: PayLinkError) -> HTTPException:
    """Convert a PayLinkError into a FastAPI HTTPException."""
    headers = (
        {"WWW-Authenticate": "Bearer"}
        if exc.status_code == status.HTTP_401_UNAUTHORIZED
        else None
    )
    return HTTPException(
        status_code=exc.status_code,
        detail=exc.message,
        headers=headers,
    )


async def paylink_error_handler(
    _request: Request,
    exc: PayLinkError,
) -> JSONResponse:
    """FastAPI exception handler serializing PayLinkError uniformly."""
    headers = (
        {"WWW-Authenticate": "Bearer"}
        if exc.status_code == status.HTTP_401_UNAUTHORIZED
        else None
    )
    return JSONResponse(
        status_code=exc.status_code,
        content=exc.to_dict(),
        headers=headers,
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Register PayLinkError handler on a FastAPI application."""
    app.add_exception_handler(PayLinkError, paylink_error_handler)  # type: ignore[arg-type]
