# Owner: P2 | authentication and security helpers
"""Authentication, password verification, HS256 JWT tokens, and RBAC helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.errors import AuthenticationError, AuthorizationError

_DEFAULT_DEV_SECRET = "paylink-dev-insecure-secret-change-in-production"
_PBKDF2_PREFIX = "pbkdf2_sha256"
_PBKDF2_ITERATIONS = 100_000

_bearer_scheme = HTTPBearer(auto_error=False, scheme_name="BearerAuth")


def _get_jwt_secret() -> str:
    env_secret = (
        os.environ.get("JWT_SECRET_KEY") or os.environ.get("SECRET_KEY") or ""
    ).strip()
    return env_secret or _DEFAULT_DEV_SECRET


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    try:
        return base64.urlsafe_b64decode(segment + padding)
    except Exception as exc:
        raise AuthenticationError("Malformed authentication token.") from exc


@dataclass(frozen=True, slots=True)
class AuthenticatedActor:
    """Authenticated caller identity extracted from a verified JWT."""

    user_id: int
    role: str
    ip_address: str | None = None


def verify_password(raw_password: str, password_hash: str) -> bool:
    """Verify a raw password against a PBKDF2-HMAC-SHA256 hash from Accounts."""
    if not raw_password or not password_hash:
        return False
    parts = password_hash.split("$")
    if len(parts) != 3 or parts[0] != _PBKDF2_PREFIX:
        return False
    _, salt, expected_digest = parts
    if not salt or not expected_digest:
        return False
    computed = hashlib.pbkdf2_hmac(
        "sha256",
        raw_password.encode("utf-8"),
        salt.encode("utf-8"),
        _PBKDF2_ITERATIONS,
    ).hex()
    return hmac.compare_digest(computed, expected_digest)


def create_access_token(
    user_id: int,
    role: str,
    *,
    secret_key: str | None = None,
    expires_minutes: int = 60,
    now: datetime | None = None,
) -> str:
    """Create a signed HS256 JWT access token for a PayLink user."""
    if user_id <= 0:
        raise ValueError("user_id must be a positive integer.")
    normalized_role = role.strip().upper()
    if not normalized_role:
        raise ValueError("role must not be empty.")
    if expires_minutes <= 0:
        raise ValueError("expires_minutes must be positive.")

    issued_at = (now or datetime.now(UTC)).astimezone(UTC)
    expires_at = issued_at + timedelta(minutes=expires_minutes)

    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": str(user_id),
        "role": normalized_role,
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
    }

    header_seg = _b64url_encode(
        json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    payload_seg = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signing_input = f"{header_seg}.{payload_seg}".encode("ascii")

    secret = (secret_key or _get_jwt_secret()).encode("utf-8")
    signature = hmac.new(secret, signing_input, hashlib.sha256).digest()
    return f"{header_seg}.{payload_seg}.{_b64url_encode(signature)}"


def decode_access_token(
    token: str,
    *,
    secret_key: str | None = None,
    now: datetime | None = None,
    ip_address: str | None = None,
) -> AuthenticatedActor:
    """Verify an HS256 JWT access token and return the AuthenticatedActor."""
    cleaned = token.strip()
    segments = cleaned.split(".")
    if len(segments) != 3:
        raise AuthenticationError("Invalid JWT token format.")

    header_seg, payload_seg, sig_seg = segments
    try:
        header = json.loads(_b64url_decode(header_seg).decode("utf-8"))
        payload = json.loads(_b64url_decode(payload_seg).decode("utf-8"))
    except AuthenticationError:
        raise
    except Exception as exc:
        raise AuthenticationError("Malformed JWT token encoding.") from exc

    if not isinstance(header, dict) or header.get("alg") != "HS256":
        raise AuthenticationError("Unsupported JWT signing algorithm.")
    if not isinstance(payload, dict):
        raise AuthenticationError("Invalid JWT claims payload.")

    signing_input = f"{header_seg}.{payload_seg}".encode("ascii")
    secret = (secret_key or _get_jwt_secret()).encode("utf-8")
    expected_sig = hmac.new(secret, signing_input, hashlib.sha256).digest()
    actual_sig = _b64url_decode(sig_seg)
    if not hmac.compare_digest(actual_sig, expected_sig):
        raise AuthenticationError("Invalid token signature.")

    exp = payload.get("exp")
    if not isinstance(exp, int):
        raise AuthenticationError("Token missing expiration claim.")
    current_ts = int((now or datetime.now(UTC)).astimezone(UTC).timestamp())
    if current_ts >= exp:
        raise AuthenticationError("Token has expired.")

    sub = payload.get("sub")
    role = payload.get("role")
    try:
        user_id = int(str(sub))
    except (TypeError, ValueError) as exc:
        raise AuthenticationError("Token contains invalid subject claim.") from exc
    if user_id <= 0:
        raise AuthenticationError("Token contains invalid subject claim.")

    if not isinstance(role, str) or not role.strip():
        raise AuthenticationError("Token missing role claim.")

    return AuthenticatedActor(
        user_id=user_id,
        role=role.strip().upper(),
        ip_address=ip_address,
    )


def extract_bearer_token(authorization: str | None) -> str:
    """Extract raw JWT token from an HTTP Authorization Bearer header."""
    if not authorization or not authorization.strip():
        raise AuthenticationError("Missing Authorization header.")
    parts = authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise AuthenticationError("Authorization header must use Bearer scheme.")
    return parts[1].strip()


async def get_current_actor(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),  # noqa: B008
) -> AuthenticatedActor:
    """FastAPI dependency returning the authenticated caller from Bearer JWT."""
    if credentials is None or not credentials.credentials:
        raise AuthenticationError("Missing Authorization header.")
    if credentials.scheme.lower() != "bearer":
        raise AuthenticationError("Authorization header must use Bearer scheme.")
    client_ip = request.client.host if request.client is not None else None
    return decode_access_token(credentials.credentials, ip_address=client_ip)


def require_roles(
    *allowed_roles: str,
) -> Callable[..., Coroutine[Any, Any, AuthenticatedActor]]:
    """Build a FastAPI dependency enforcing that the caller holds an allowed role."""
    normalized_allowed = frozenset(r.strip().upper() for r in allowed_roles if r.strip())

    async def _dependency(
        actor: AuthenticatedActor = Depends(get_current_actor),  # noqa: B008
    ) -> AuthenticatedActor:
        if actor.role not in normalized_allowed:
            raise AuthorizationError(
                f"Role {actor.role!r} is not authorized for this operation."
            )
        return actor

    return _dependency


require_customer = require_roles("CUSTOMER")
require_agent = require_roles("AGENT")
require_customer_or_agent = require_roles("CUSTOMER", "AGENT")
require_support = require_roles("SUPPORT")
require_admin = require_roles("ADMIN")
require_support_or_admin = require_roles("SUPPORT", "ADMIN")
