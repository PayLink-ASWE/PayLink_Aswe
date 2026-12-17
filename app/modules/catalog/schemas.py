# Owner: P3 | catalog schemas
"""Pydantic DTOs for biller catalog management, required fields, and inquiry."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)
from pydantic_core import PydanticCustomError

_EGP_QUANTUM = Decimal("0.01")


def _require_non_blank(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Value must not be empty or whitespace")
    return cleaned


def _parse_egp_decimal(value: object) -> Decimal:
    if isinstance(value, (bool, float)):
        raise PydanticCustomError(
            "invalid_monetary_type",
            "Monetary values must use Decimal, int, or str; float and bool are not allowed",
        )
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"Invalid decimal monetary value: {value!r}") from exc
    if not dec.is_finite():
        raise ValueError("Monetary values must be finite")
    exponent = dec.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise ValueError("EGP monetary values must have at most 2 decimal places")
    return dec.quantize(_EGP_QUANTUM)


def _require_non_negative(value: Decimal) -> Decimal:
    if value < Decimal("0.00"):
        raise ValueError("Monetary value must be zero or positive")
    return value


def _require_positive(value: Decimal) -> Decimal:
    if value <= Decimal("0.00"):
        raise ValueError("Monetary value must be strictly positive")
    return value


NonBlankStr = Annotated[str, AfterValidator(_require_non_blank)]
NonNegativeEgp = Annotated[
    Decimal, BeforeValidator(_parse_egp_decimal), AfterValidator(_require_non_negative)
]
PositiveEgp = Annotated[
    Decimal, BeforeValidator(_parse_egp_decimal), AfterValidator(_require_positive)
]


class BillerProtocol(StrEnum):
    """Supported integration protocols from Brief Section 2.4."""

    REST_JSON = "REST_JSON"
    SOAP_XML = "SOAP_XML"
    REST_ASYNC = "REST_ASYNC"
    BATCH_CSV = "BATCH_CSV"


class BillerStatus(StrEnum):
    """Operational status of a biller in the catalog."""

    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"


class ServiceStatus(StrEnum):
    """Operational status of a biller service in the catalog."""

    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"


class RequiredFieldSpec(BaseModel):
    """Metadata describing an input field required by a biller service (US-09)."""

    model_config = ConfigDict(extra="forbid")

    field_key: NonBlankStr
    label: NonBlankStr
    input_type: NonBlankStr
    required: bool = True
    regex_pattern: str | None = None
    helper_text: str | None = None


class BillerCreateRequest(BaseModel):
    """Admin DTO for registering a new biller in the catalog (US-08)."""

    model_config = ConfigDict(extra="forbid")

    biller_code: NonBlankStr
    name: NonBlankStr
    category: NonBlankStr
    protocol: BillerProtocol
    status: BillerStatus = BillerStatus.ACTIVE
    reason: NonBlankStr


class BillerUpdateRequest(BaseModel):
    """Admin DTO for editing or disabling an existing biller (US-08)."""

    model_config = ConfigDict(extra="forbid")

    name: NonBlankStr | None = None
    category: NonBlankStr | None = None
    protocol: BillerProtocol | None = None
    status: BillerStatus | None = None
    reason: NonBlankStr


class BillerServiceCreateRequest(BaseModel):
    """Admin DTO for adding a service under a biller (US-08)."""

    model_config = ConfigDict(extra="forbid")

    service_code: NonBlankStr
    service_name: NonBlankStr
    min_amount: PositiveEgp
    max_amount: PositiveEgp
    required_fields_spec: list[RequiredFieldSpec] = Field(min_length=1)
    status: ServiceStatus = ServiceStatus.ACTIVE
    reason: NonBlankStr

    @model_validator(mode="after")
    def _validate_amount_bounds(self) -> BillerServiceCreateRequest:
        if self.min_amount > self.max_amount:
            raise ValueError("min_amount must not exceed max_amount")
        return self


class BillerServiceUpdateRequest(BaseModel):
    """Admin DTO for editing or disabling a biller service (US-08)."""

    model_config = ConfigDict(extra="forbid")

    service_name: NonBlankStr | None = None
    min_amount: PositiveEgp | None = None
    max_amount: PositiveEgp | None = None
    required_fields_spec: list[RequiredFieldSpec] | None = None
    status: ServiceStatus | None = None
    reason: NonBlankStr

    @model_validator(mode="after")
    def _validate_amount_bounds(self) -> BillerServiceUpdateRequest:
        if (
            self.min_amount is not None
            and self.max_amount is not None
            and self.min_amount > self.max_amount
        ):
            raise ValueError("min_amount must not exceed max_amount")
        return self


class BillerServiceResponse(BaseModel):
    """Public/admin representation of a biller service and its field schema."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    service_code: NonBlankStr
    biller_code: NonBlankStr
    service_name: NonBlankStr
    min_amount: PositiveEgp
    max_amount: PositiveEgp
    required_fields_spec: list[RequiredFieldSpec]
    status: ServiceStatus


class BillerResponse(BaseModel):
    """Public/admin representation of a biller record."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    biller_code: NonBlankStr
    name: NonBlankStr
    category: NonBlankStr
    protocol: BillerProtocol
    status: BillerStatus
    created_at: datetime | None = None
    updated_at: datetime | None = None


class BillerCatalogSummary(BaseModel):
    """Customer-facing catalog entry grouping an active biller and its services."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    biller: BillerResponse
    services: list[BillerServiceResponse]


class BillInquiryRequest(BaseModel):
    """Inbound API DTO for customer/agent bill inquiry (FR-8 / US-10)."""

    model_config = ConfigDict(extra="forbid")

    biller_code: NonBlankStr
    service_code: NonBlankStr
    customer_account_number: NonBlankStr
    extra_fields: dict[str, str] = Field(default_factory=dict)


class BillInquiryPathRequest(BaseModel):
    """Body for the catalog-path inquiry alias (biller/service are in the path).

    ``biller_code`` and ``service_code`` are optional duplicates so a client can
    post the same body as ``POST /api/v1/payments/inquiry``. When supplied they
    must match the path segments.
    """

    model_config = ConfigDict(extra="forbid")

    customer_account_number: NonBlankStr
    extra_fields: dict[str, str] = Field(default_factory=dict)
    biller_code: NonBlankStr | None = None
    service_code: NonBlankStr | None = None


class BillInquiryResponse(BaseModel):
    """Normalized API response showing bill amount, service fee, and total in EGP."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    biller_code: NonBlankStr
    service_code: NonBlankStr
    customer_account_number: NonBlankStr
    bill_amount: NonNegativeEgp
    service_fee: NonNegativeEgp
    total_amount: NonNegativeEgp
    currency: Literal["EGP"] = "EGP"
    applied_strategy: NonBlankStr
    biller_reference: str | None = None
    customer_name: str | None = None
    is_payable: bool = True
    reason: str | None = None

    @model_validator(mode="after")
    def _validate_total(self) -> BillInquiryResponse:
        expected = (self.bill_amount + self.service_fee).quantize(_EGP_QUANTUM)
        if self.total_amount != expected:
            raise ValueError(
                f"total_amount ({self.total_amount}) must equal "
                f"bill_amount + service_fee ({expected})"
            )
        return self
