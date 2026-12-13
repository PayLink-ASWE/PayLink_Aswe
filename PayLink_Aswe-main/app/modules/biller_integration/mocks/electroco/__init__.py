# Owner: P3 | electroco mock package marker
"""ElectroCo mock biller exports."""

from app.modules.biller_integration.mocks.electroco.main import (
    ElectroCoMockBiller,
    app,
)

__all__ = ["ElectroCoMockBiller", "app"]
