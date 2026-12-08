# Owner: P1 | accounts domain
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import re
import secrets

from app.core.money import Money
from app.modules.accounts.contracts import (
    AccountError,
    UserStatus,
    VerificationError,
    VerificationLevel,
)

_EGYPTIAN_MOBILE_RE = re.compile(r"^01[0125][0-9]{8}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_NATIONAL_ID_RE = re.compile(r"^[0-9]{14}$")

BASIC_DAILY_LIMIT_EGP = Decimal("5000.00")
VERIFIED_DAILY_LIMIT_EGP = Decimal("30000.00")
DEFAULT_AGENT_COMMISSION_RATE = Decimal("0.4000")


def validate_phone_number(phone_number: str) -> str:
    """Validate and normalize an Egyptian mobile phone number."""
    cleaned = phone_number.strip()
    if not _EGYPTIAN_MOBILE_RE.match(cleaned):
        raise AccountError(
            f"Invalid Egyptian mobile phone number: {phone_number!r}."
        )
    return cleaned


def validate_email(email: str) -> str:
    """Validate and normalize an email address."""
    cleaned = email.strip().lower()
    if not _EMAIL_RE.match(cleaned) or len(cleaned) > 100:
        raise AccountError(f"Invalid email address: {email!r}.")
    return cleaned


def validate_national_id(national_id: str) -> str:
    """Validate a 14-digit Egyptian National ID for KYC verification."""
    cleaned = national_id.strip()
    if not _NATIONAL_ID_RE.match(cleaned):
        raise VerificationError(
            "National ID must be exactly 14 numeric digits."
        )
    return cleaned


def hash_password(password: str) -> str:
    """Hash a raw password using PBKDF2-HMAC-SHA256 with a random salt."""
    if not password or len(password) < 6:
        raise AccountError("Password must be at least 6 characters long.")
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        100_000,
    ).hex()
    return f"pbkdf2_sha256${salt}${digest}"


def daily_limit_for_level(
    level: VerificationLevel,
    *,
    basic_limit: Decimal = BASIC_DAILY_LIMIT_EGP,
    verified_limit: Decimal = VERIFIED_DAILY_LIMIT_EGP,
) -> Money:
    """Return the configured daily payment limit for a KYC verification level."""
    if level == VerificationLevel.VERIFIED:
        return Money(verified_limit)
    return Money(basic_limit)


def evaluate_is_blocked(
    status: UserStatus,
    blocked_until: datetime | None,
    *,
    at: datetime | None = None,
) -> bool:
    """Evaluate whether an account is currently blocked (manual or velocity)."""
    if status == UserStatus.BLOCKED:
        return True
    if blocked_until is None:
        return False
    now = at or datetime.now(timezone.utc)
    if blocked_until.tzinfo is None:
        blocked_until = blocked_until.replace(tzinfo=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return blocked_until > now
