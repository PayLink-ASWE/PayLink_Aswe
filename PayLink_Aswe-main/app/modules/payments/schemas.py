"""Pydantic API schemas for the P2 Payments module."""
from datetime import datetime
from decimal import Decimal
from pydantic import BaseModel, ConfigDict, Field, field_validator


class CreatePaymentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wallet_id: int = Field(gt=0)
    biller_code: str = Field(min_length=1, max_length=50)
    service_code: str = Field(min_length=1, max_length=50)
    customer_account_number: str = Field(min_length=1, max_length=100)
    bill_amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    agent_id: int | None = Field(default=None, gt=0)
    extra_fields: dict[str, str] = Field(default_factory=dict)

    @field_validator("biller_code", "service_code", "customer_account_number")
    @classmethod
    def strip_required_strings(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Value cannot be empty.")
        return value


class PaymentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    payment_reference: str
    biller_id: int
    service_id: int
    bill_amount: Decimal
    service_fee: Decimal
    agent_commission: Decimal
    total_amount: Decimal
    currency: str
    current_state: str
    retry_count: int
    biller_reference: str | None = None
    provider_reference: str | None = None
    failure_reason: str | None = None
    created_at: datetime
    updated_at: datetime


class PaymentHistoryItem(BaseModel):
    from_state: str | None
    to_state: str
    transition_event: str
    reason: str | None
    created_at: datetime
