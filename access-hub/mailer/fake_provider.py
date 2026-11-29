"""
In-memory fake email provider for hermetic testing.
Records all sent messages and allows simulating failures.
"""
from __future__ import annotations

from typing import List, Optional
from mailer.provider import EmailMessage, EmailProvider, SendResult


class FakeEmailProvider(EmailProvider):
    def __init__(self):
        self.sent_messages: list[EmailMessage] = []
        self.fail_next: bool = False
        self.failure_error: str = "Simulated delivery failure"

    def send(self, message: EmailMessage) -> SendResult:
        if self.fail_next:
            self.fail_next = False
            return SendResult(success=False, error=self.failure_error)
        self.sent_messages.append(message)
        return SendResult(success=True, message_id=f"fake-{len(self.sent_messages)}")

    def clear(self):
        self.sent_messages.clear()
        self.fail_next = False
