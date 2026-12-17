# Owner: P3 | catalog domain
"""Domain entities and pure helpers for the biller catalog."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app.core.money import Money
from app.modules.catalog.contracts import (
    CatalogValidationError,
    ServiceInputValidationError,
)
from app.modules.catalog.schemas import (
    BillerCatalogSummary,
    BillerProtocol,
    BillerResponse,
    BillerServiceResponse,
    BillerStatus,
    RequiredFieldSpec,
    ServiceStatus,
)

PLATFORM_MIN_AMOUNT_EGP = Decimal("5.00")
PLATFORM_MAX_AMOUNT_EGP = Decimal("10000.00")
SUPPORTED_DB_CATEGORIES: frozenset[str] = frozenset(
    {"ELECTRICITY", "WATER", "MOBILE", "INTERNET"}
)


def normalize_code(value: str) -> str:
    """Normalize biller or service codes to uppercase trimmed form."""
    cleaned = value.strip().upper()
    if not cleaned:
        raise CatalogValidationError("Code must not be empty or whitespace.")
    return cleaned


def validate_category(category: str) -> str:
    """Normalize a biller category and require one of the DB-supported values."""
    normalized = normalize_code(category)
    if normalized not in SUPPORTED_DB_CATEGORIES:
        supported = ", ".join(sorted(SUPPORTED_DB_CATEGORIES))
        raise CatalogValidationError(
            f"Unsupported biller category {normalized!r}; expected one of: {supported}."
        )
    return normalized


def validate_required_fields_spec(
    specs: tuple[RequiredFieldSpec, ...] | list[RequiredFieldSpec],
) -> tuple[RequiredFieldSpec, ...]:
    """Validate uniqueness and regex compilation for required_fields_spec items."""
    if not specs:
        raise CatalogValidationError(
            "required_fields_spec must contain at least one field definition."
        )
    seen_keys: set[str] = set()
    validated: list[RequiredFieldSpec] = []
    for spec in specs:
        key = spec.field_key.strip()
        if key in seen_keys:
            raise CatalogValidationError(
                f"Duplicate field_key {key!r} in required_fields_spec."
            )
        seen_keys.add(key)
        if spec.regex_pattern is not None:
            try:
                re.compile(spec.regex_pattern)
            except re.error as exc:
                raise CatalogValidationError(
                    f"Invalid regex_pattern for field {key!r}: {exc}"
                ) from exc
        validated.append(spec)
    return tuple(validated)


def parse_required_fields_spec(raw_spec: str) -> tuple[RequiredFieldSpec, ...]:
    """Deserialize JSON-encoded required_fields_spec column into typed specs."""
    if not raw_spec or not raw_spec.strip():
        return ()
    decoded = json.loads(raw_spec)
    if not isinstance(decoded, list):
        raise TypeError("required_fields_spec JSON must be a list of field specs.")
    return tuple(RequiredFieldSpec.model_validate(item) for item in decoded)


def serialize_required_fields_spec(
    specs: tuple[RequiredFieldSpec, ...] | list[RequiredFieldSpec],
) -> str:
    """Serialize required field specs to JSON text for persistence."""
    return json.dumps([spec.model_dump() for spec in specs])


def build_money_bounds(
    min_amount: Decimal,
    max_amount: Decimal,
    *,
    platform_min: Decimal = PLATFORM_MIN_AMOUNT_EGP,
    platform_max: Decimal = PLATFORM_MAX_AMOUNT_EGP,
) -> tuple[Money, Money]:
    """Validate and wrap Decimal amount bounds against Brief §2.6 limits."""
    min_money = Money(Decimal(min_amount))
    max_money = Money(Decimal(max_amount))
    floor_money = Money(platform_min)
    ceil_money = Money(platform_max)
    if min_money < floor_money:
        raise CatalogValidationError(
            f"min_amount ({min_money.to_str()}) cannot be below platform minimum ({floor_money.to_str()} EGP)."
        )
    if max_money > ceil_money:
        raise CatalogValidationError(
            f"max_amount ({max_money.to_str()}) cannot exceed platform maximum ({ceil_money.to_str()} EGP)."
        )
    if min_money > max_money:
        raise CatalogValidationError("min_amount must not exceed max_amount.")
    return min_money, max_money


@dataclass(frozen=True, slots=True)
class BillerServiceEntity:
    """Domain entity representing a payable service under a biller."""

    id: int | None
    biller_code: str
    service_code: str
    service_name: str
    min_amount: Money
    max_amount: Money
    required_fields_spec: tuple[RequiredFieldSpec, ...]
    status: ServiceStatus = ServiceStatus.ACTIVE
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @property
    def is_active(self) -> bool:
        """Return True when the service is operationally active."""
        return self.status is ServiceStatus.ACTIVE

    def to_response(self) -> BillerServiceResponse:
        """Convert this domain entity to the public BillerServiceResponse DTO."""
        return BillerServiceResponse(
            service_code=self.service_code,
            biller_code=self.biller_code,
            service_name=self.service_name,
            min_amount=self.min_amount.to_decimal(),
            max_amount=self.max_amount.to_decimal(),
            required_fields_spec=list(self.required_fields_spec),
            status=self.status,
        )

    def validate_inputs(
        self,
        customer_account_number: str,
        extra_fields: dict[str, str] | None = None,
    ) -> None:
        """Validate billing inputs against required_fields_spec and regex patterns."""
        if not customer_account_number or not customer_account_number.strip():
            raise ServiceInputValidationError(
                "customer_account_number must not be empty or whitespace."
            )
        provided: dict[str, str] = {
            "customer_account_number": customer_account_number.strip(),
            **(extra_fields or {}),
        }
        for spec in self.required_fields_spec:
            value = provided.get(spec.field_key)
            if value is None or not str(value).strip():
                if (
                    spec.field_key == "customer_account_number"
                    or len(self.required_fields_spec) == 1
                ):
                    value = customer_account_number.strip()
                elif spec.required:
                    raise ServiceInputValidationError(
                        f"Missing required field '{spec.field_key}'."
                    )
                else:
                    value = None
            if (
                value is not None
                and str(value).strip()
                and spec.regex_pattern
                and not re.fullmatch(spec.regex_pattern, str(value).strip())
            ):
                raise ServiceInputValidationError(
                    f"Field '{spec.field_key}' does not match required format."
                )


@dataclass(frozen=True, slots=True)
class BillerEntity:
    """Domain entity representing a registered biller and its services."""

    id: int | None
    biller_code: str
    name: str
    category: str
    protocol: BillerProtocol
    status: BillerStatus = BillerStatus.ACTIVE
    services: tuple[BillerServiceEntity, ...] = ()
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @property
    def is_active(self) -> bool:
        """Return True when the biller is operationally active."""
        return self.status is BillerStatus.ACTIVE

    def to_response(self) -> BillerResponse:
        """Convert this domain entity to the public BillerResponse DTO."""
        return BillerResponse(
            biller_code=self.biller_code,
            name=self.name,
            category=self.category,
            protocol=self.protocol,
            status=self.status,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )

    def to_catalog_summary(self, *, active_only: bool = True) -> BillerCatalogSummary:
        """Convert this entity and its services to BillerCatalogSummary."""
        services = [
            svc.to_response()
            for svc in self.services
            if not active_only or svc.is_active
        ]
        return BillerCatalogSummary(
            biller=self.to_response(),
            services=services,
        )
