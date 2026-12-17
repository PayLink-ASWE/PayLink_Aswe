# Owner: P1 | accounts schemas
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.modules.accounts.contracts import UserRole, UserStatus, VerificationLevel


class RegisterCustomerRequest(BaseModel):
    """Request schema for POST /accounts/register (FR-1)."""

    full_name: str = Field(min_length=1, max_length=150)
    phone_number: str = Field(min_length=11, max_length=20)
    email: str = Field(min_length=3, max_length=100)
    password: str = Field(min_length=6, max_length=128)


class VerifyCustomerRequest(BaseModel):
    """Request schema for POST /accounts/{id}/verify (FR-2)."""

    national_id: str = Field(min_length=14, max_length=14)


class LoginRequest(BaseModel):
    """Request schema for POST /accounts/login."""

    identifier: str = Field(min_length=3, max_length=100)
    password: str = Field(min_length=1, max_length=128)


class LoginUserResponse(BaseModel):
    """Non-sensitive user summary returned after successful login."""

    user_id: int
    full_name: str
    role: UserRole
    status: UserStatus


class LoginResponse(BaseModel):
    """Response schema for POST /accounts/login."""

    access_token: str
    token_type: str = "Bearer"
    user: LoginUserResponse


class CustomerProfileResponse(BaseModel):
    """Response schema for customer registration and KYC verification."""

    user_id: int
    verification_level: VerificationLevel
    national_id: str | None
    daily_payment_limit: str
    kyc_verified_at: datetime | None
    status: UserStatus
    blocked_until: datetime | None
