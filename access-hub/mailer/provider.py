"""
Provider interface and message models for outbound email.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Protocol, runtime_checkable


@dataclass
class EmailMessage:
    to: list[str]
    subject: str
    body_text: str
    body_html: Optional[str] = None
    from_address: Optional[str] = None
    reply_to: Optional[str] = None
    event: Optional[str] = None
    metadata: dict = field(default_factory=dict)


@dataclass
class SendResult:
    success: bool
    error: Optional[str] = None
    message_id: Optional[str] = None


@runtime_checkable
class EmailProvider(Protocol):
    """Protocol implemented by all email transport backends."""

    def send(self, message: EmailMessage) -> SendResult:
        """Attempt to deliver the given EmailMessage."""
        ...
