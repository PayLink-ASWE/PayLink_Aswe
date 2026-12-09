# Owner: P4 | notifications events
"""Notification request model."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class NotificationRequest:
    """A notification request that carries no sensitive data."""

    event_id: str
    payment_ref: str
    user_id: str
    channel: Literal["sms", "push"]
    message: str
