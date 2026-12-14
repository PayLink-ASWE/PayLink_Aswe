# Owner: P3 | electroco v2 isolated scaffolding
"""Isolated ElectroCo v2 scaffolding and contract-independent utilities.

BLOCKED NOTICE (T-27):
The official ElectroCo v2 API contract (changed endpoint paths, request/response
field names, error codes, signature header names, and signing algorithm) is not
present in the repository. Per PayLink engineering rules, none of those
provider-specific details are invented here. Only contract-independent
components (piasters <-> EGP Decimal conversion via Money, fail-closed signer
interface, and v1/v2 selector isolated inside adapters/electroco/) are provided.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Protocol, runtime_checkable

import httpx

from app.core.money import Money, MoneyInput
from app.modules.biller_integration.adapters.electroco.adapter import ElectroCoAdapter
from app.modules.biller_integration.port import (
    BillerCallbackUnsupportedError,
    BillerInquiryRequest,
    BillerInquiryResult,
    BillerIntegrationError,
    BillerPaymentRequest,
    BillerPaymentResult,
    BillerPort,
    NormalizedCallbackEvent,
)

ElectroCoApiVersion = Literal["v1", "v2"]


def egp_to_piasters(amount: Money | MoneyInput) -> int:
    """Convert an exact EGP Money/Decimal/int/str amount to integer piasters.

    Rejects float and bool inputs. Example: Decimal("352.50") -> 35250.
    """
    if isinstance(amount, Money):
        return amount.to_piasters()
    return Money.from_value(amount).to_piasters()


def piasters_to_egp(piasters: int) -> Decimal:
    """Convert non-negative integer piasters to quantized 2-decimal EGP Decimal.

    Rejects bool, float, non-int, and negative integers. Example: 35250 -> Decimal("352.50").
    """
    return Money.from_piasters(piasters).to_decimal()


@runtime_checkable
class ElectroCoRequestSigner(Protocol):
    """Port for signing outbound ElectroCo v2 HTTP requests."""

    def sign(
        self,
        *,
        method: str,
        path: str,
        body: bytes,
    ) -> Mapping[str, str]:
        """Return provider authentication/signature headers for an outbound request."""
        ...


class UnconfiguredElectroCoSigner:
    """Fail-closed default signer until the official ElectroCo v2 signing spec is supplied."""

    def sign(
        self,
        *,
        method: str,
        path: str,
        body: bytes,
    ) -> Mapping[str, str]:
        _ = (method, path, body)
        raise BillerIntegrationError(
            "ElectroCo v2 request signing is blocked: official v2 signing algorithm, "
            "header names, and API contract are not yet supplied."
        )


@dataclass(frozen=True, slots=True)
class ElectroCoAdapterConfig:
    """Configuration isolating ElectroCo version selection inside adapters/electroco/."""

    base_url: str
    version: ElectroCoApiVersion = "v1"
    timeout_seconds: float = 10.0
    api_key: str | None = None
    signing_secret: str | None = None


class ElectroCoV2Adapter(BillerPort):
    """Isolated ElectroCo v2 BillerPort skeleton pending official v2 API contract."""

    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float = 10.0,
        signer: ElectroCoRequestSigner | None = None,
    ) -> None:
        if not base_url or not base_url.strip():
            raise ValueError("ElectroCo v2 base_url must not be empty.")
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._signer: ElectroCoRequestSigner = (
            signer or UnconfiguredElectroCoSigner()
        )

    @property
    def biller_code(self) -> str:
        return "ELECTROCO"

    async def inquire(self, request: BillerInquiryRequest) -> BillerInquiryResult:
        """Blocked pending official ElectroCo v2 inquiry endpoint and field schema."""
        _ = request
        self._signer.sign(method="POST", path="/", body=b"")
        raise BillerIntegrationError(
            "ElectroCo v2 inquiry is blocked: official v2 endpoint paths and "
            "request/response schemas are not yet supplied."
        )

    async def pay(self, request: BillerPaymentRequest) -> BillerPaymentResult:
        """Blocked pending official ElectroCo v2 payment endpoint and field schema."""
        _ = egp_to_piasters(request.bill_amount)
        self._signer.sign(method="POST", path="/", body=b"")
        raise BillerIntegrationError(
            "ElectroCo v2 payment is blocked: official v2 endpoint paths, "
            "request/response schemas, and error codes are not yet supplied."
        )

    async def query_status(
        self,
        payment_reference: str,
        provider_reference: str | None = None,
    ) -> BillerPaymentResult:
        """Blocked pending official ElectroCo v2 status query specification."""
        _ = (payment_reference, provider_reference)
        self._signer.sign(method="GET", path="/", body=b"")
        raise BillerIntegrationError(
            "ElectroCo v2 status query is blocked: official v2 endpoint paths and "
            "response schemas are not yet supplied."
        )

    def parse_callback(
        self,
        raw_body: bytes,
        headers: Mapping[str, str],
    ) -> NormalizedCallbackEvent:
        """ElectroCo is synchronous and does not support async callbacks."""
        _ = (raw_body, headers)
        raise BillerCallbackUnsupportedError(
            "ELECTROCO is a synchronous biller and does not support callbacks."
        )


def build_electroco_adapter(
    config: ElectroCoAdapterConfig,
    *,
    signer: ElectroCoRequestSigner | None = None,
    client: httpx.AsyncClient | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> BillerPort:
    """Construct the requested ElectroCo adapter version without touching callers."""
    if config.version == "v1":
        return ElectroCoAdapter(
            base_url=config.base_url,
            timeout_seconds=config.timeout_seconds,
            api_key=config.api_key,
            client=client,
            transport=transport,
        )
    if config.version == "v2":
        return ElectroCoV2Adapter(
            base_url=config.base_url,
            timeout_seconds=config.timeout_seconds,
            signer=signer,
        )
    raise ValueError(f"Unsupported ElectroCo API version: {config.version!r}")
