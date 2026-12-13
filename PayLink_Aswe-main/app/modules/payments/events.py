"""Shared in-process payment event bus for P4 notification subscribers."""
from app.core.event_bus import InProcessEventBus

payment_event_bus = InProcessEventBus()
