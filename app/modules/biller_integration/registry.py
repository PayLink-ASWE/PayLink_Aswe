# Owner: P3 | biller adapter registry (HC-8 / NFR-4 extension point)
"""Build the application's ``BillerAdapterFactory`` from configuration.

Before this module existed the default factory was assembled inside
``app/modules/payments/router.py``. That meant onboarding a new biller edited a
core payment file, violating NFR-4 ("adding a new biller touches 0 lines of code
outside the Biller Integration module and configuration files").

Now every built-in adapter is described by a ``BillerAdapterSpec`` in this
package. Adding a biller means:

1. add an adapter package implementing ``BillerPort`` under ``adapters/``,
2. append one ``BillerAdapterSpec`` to ``BUILTIN_ADAPTER_SPECS`` below, and
3. add the base-URL setting in ``app/core/config.py`` / environment.

No payment, wallet, fee or catalog module is edited.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from app.modules.biller_integration.adapters.aquaco import AquaCoAdapter
from app.modules.biller_integration.adapters.electroco.v2 import (
    ElectroCoAdapterConfig,
    ElectroCoApiVersion,
    build_electroco_adapter,
)
from app.modules.biller_integration.adapters.testbiller import TestBillerAdapter
from app.modules.biller_integration.adapters.topupnet import TopUpNetAdapter
from app.modules.biller_integration.factory import BillerAdapterFactory
from app.modules.biller_integration.port import BillerPort

if TYPE_CHECKING:
    from app.core.config import Settings

AdapterBuilder = Callable[["Settings", str, float], BillerPort]


def _build_electroco(settings: Settings, base_url: str, timeout: float) -> BillerPort:
    """Select the configured ElectroCo version inside the adapter package (T-27)."""
    version = str(settings.electroco_api_version).strip().lower()
    if version not in ("v1", "v2"):
        raise ValueError(
            "ELECTROCO_API_VERSION must be 'v1' or 'v2'; "
            f"got {settings.electroco_api_version!r}."
        )
    return build_electroco_adapter(
        ElectroCoAdapterConfig(
            base_url=base_url,
            version=cast(ElectroCoApiVersion, version),
            timeout_seconds=timeout,
            signing_secret=(
                settings.electroco_v2_signing_secret.get_secret_value()
                if settings.electroco_v2_signing_secret is not None
                else None
            ),
        )
    )


@dataclass(frozen=True, slots=True)
class BillerAdapterSpec:
    """Declarative description of one biller adapter and its configuration."""

    biller_code: str
    base_url_setting: str
    build: AdapterBuilder
    enabled_setting: str | None = None


BUILTIN_ADAPTER_SPECS: tuple[BillerAdapterSpec, ...] = (
    BillerAdapterSpec(
        biller_code="ELECTROCO",
        base_url_setting="electroco_base_url",
        build=_build_electroco,
    ),
    BillerAdapterSpec(
        biller_code="AQUACO",
        base_url_setting="aquaco_base_url",
        build=lambda _settings, base_url, timeout: AquaCoAdapter(
            base_url=base_url,
            timeout_seconds=timeout,
        ),
    ),
    BillerAdapterSpec(
        biller_code="TOPUPNET",
        base_url_setting="topupnet_base_url",
        build=lambda _settings, base_url, timeout: TopUpNetAdapter(
            base_url=base_url,
            timeout_seconds=timeout,
        ),
    ),
    BillerAdapterSpec(
        biller_code="TESTBILLER",
        base_url_setting="testbiller_base_url",
        build=lambda _settings, base_url, timeout: TestBillerAdapter(
            base_url=base_url,
            timeout_seconds=timeout,
        ),
        # Only registered when explicitly configured, so production wiring does
        # not expose the reference adapter by default.
        enabled_setting="testbiller_base_url",
    ),
)


def build_biller_adapter_factory(
    settings: Settings,
    *,
    extra_adapters: Iterable[BillerPort] = (),
) -> BillerAdapterFactory:
    """Create the configured factory, optionally appending injected adapters.

    ``extra_adapters`` is the test/plugin seam: callers can register a
    just-implemented adapter without touching ``BUILTIN_ADAPTER_SPECS``. It is
    also how the HC-8 test proves the extension point.
    """
    timeout = float(settings.biller_timeout_seconds)
    adapters: list[BillerPort] = []
    for spec in BUILTIN_ADAPTER_SPECS:
        if spec.enabled_setting is not None:
            base_url = getattr(settings, spec.enabled_setting, None)
            if not base_url:
                continue
        else:
            base_url = getattr(settings, spec.base_url_setting)
        adapters.append(spec.build(settings, str(base_url), timeout))
    adapters.extend(extra_adapters)
    return BillerAdapterFactory(adapters)
