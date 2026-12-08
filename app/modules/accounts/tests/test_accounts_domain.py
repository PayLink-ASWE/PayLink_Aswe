from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import pytest

from app.modules.accounts.contracts import (
    AccountError,
    UserStatus,
    VerificationError,
    VerificationLevel,
)
from app.modules.accounts.domain import (
    daily_limit_for_level,
    evaluate_is_blocked,
    hash_password,
    validate_email,
    validate_national_id,
    validate_phone_number,
)


def test_validate_phone_number_when_valid_and_invalid_then_enforced() -> None:
    assert validate_phone_number("01012345678") == "01012345678"
    assert validate_phone_number(" 01198765432 ") == "01198765432"

    for bad in ["12345", "02012345678", "0101234567", "010123456789", "abc"]:
        with pytest.raises(AccountError):
            validate_phone_number(bad)


def test_validate_email_and_national_id_when_valid_and_invalid_then_enforced() -> None:
    assert validate_email("Sara@Example.COM ") == "sara@example.com"
    with pytest.raises(AccountError):
        validate_email("not-an-email")

    assert validate_national_id("29901011234567") == "29901011234567"
    for bad in ["123", "2990101123456A", ""]:
        with pytest.raises(VerificationError):
            validate_national_id(bad)


def test_evaluate_is_blocked_when_manual_or_velocity_block_then_respects_expiry() -> None:
    now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc)

    assert evaluate_is_blocked(UserStatus.BLOCKED, None, at=now) is True
    assert evaluate_is_blocked(UserStatus.ACTIVE, None, at=now) is False
    assert (
        evaluate_is_blocked(UserStatus.ACTIVE, now + timedelta(minutes=5), at=now)
        is True
    )
    assert (
        evaluate_is_blocked(UserStatus.ACTIVE, now - timedelta(seconds=1), at=now)
        is False
    )


def test_daily_limit_for_level_and_password_hash() -> None:
    assert daily_limit_for_level(VerificationLevel.BASIC).to_decimal() == Decimal("5000.00")
    assert daily_limit_for_level(VerificationLevel.VERIFIED).to_decimal() == Decimal("30000.00")

    hashed = hash_password("StrongPass123!")
    assert hashed != "StrongPass123!"
    assert "$" in hashed
