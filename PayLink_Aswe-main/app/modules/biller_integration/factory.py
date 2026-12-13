# Owner: P3 | biller_integration factory
"""Registry-based factory for selecting biller adapters by biller code."""

from __future__ import annotations

from collections.abc import Iterable

from app.modules.biller_integration.port import BillerIntegrationError, BillerPort


class UnknownBillerError(BillerIntegrationError, LookupError):
    """Raised when no adapter is registered for the requested biller code."""

    def __init__(self, biller_code: str) -> None:
        self.biller_code = biller_code
        super().__init__(f"Unsupported or unknown biller code: {biller_code!r}")


class BillerAdapterFactory:
    """Selects the appropriate BillerPort implementation by biller_code."""

    def __init__(self, adapters: Iterable[BillerPort] = ()) -> None:
        self._adapters: dict[str, BillerPort] = {}
        for adapter in adapters:
            self.register(adapter)

    def register(self, adapter: BillerPort) -> None:
        """Register or replace an adapter using its declared biller_code."""
        code = _normalize_code(adapter.biller_code)
        self._adapters[code] = adapter

    def get_adapter(self, biller_code: str) -> BillerPort:
        """Return the adapter for biller_code or raise UnknownBillerError."""
        if not biller_code or not biller_code.strip():
            raise UnknownBillerError(biller_code)
        code = _normalize_code(biller_code)
        adapter = self._adapters.get(code)
        if adapter is None:
            raise UnknownBillerError(code)
        return adapter

    def is_registered(self, biller_code: str) -> bool:
        """Return True if an adapter exists for biller_code."""
        if not biller_code or not biller_code.strip():
            return False
        return _normalize_code(biller_code) in self._adapters

    def list_billers(self) -> tuple[str, ...]:
        """Return all registered biller codes in sorted order."""
        return tuple(sorted(self._adapters))


def _normalize_code(biller_code: str) -> str:
    cleaned = biller_code.strip().upper()
    if not cleaned:
        raise ValueError("biller_code must not be empty or whitespace")
    return cleaned
