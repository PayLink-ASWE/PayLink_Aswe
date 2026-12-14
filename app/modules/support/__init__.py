# Owner: P2/P4 | support package marker (FR-20 Support API exports by P3)
"""Support module exports."""

from app.modules.support.router import router
from app.modules.support.service import SupportService

__all__ = ["SupportService", "router"]
