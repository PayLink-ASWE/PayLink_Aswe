# Owner: P3 | mock billers package marker
"""Mock biller services and BillerPort-compliant mock implementations."""

from app.modules.biller_integration.factory import BillerAdapterFactory
from app.modules.biller_integration.mocks.aquaco import AquaCoMockBiller
from app.modules.biller_integration.mocks.electroco import ElectroCoMockBiller
from app.modules.biller_integration.mocks.topupnet import TopUpNetMockBiller


def build_mock_biller_factory() -> BillerAdapterFactory:
    """Create a BillerAdapterFactory wired with all three Day 2 mock billers."""
    return BillerAdapterFactory(
        [
            ElectroCoMockBiller(),
            AquaCoMockBiller(),
            TopUpNetMockBiller(),
        ]
    )


__all__ = [
    "AquaCoMockBiller",
    "ElectroCoMockBiller",
    "TopUpNetMockBiller",
    "build_mock_biller_factory",
]
