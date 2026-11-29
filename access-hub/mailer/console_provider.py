"""
Console email provider for local development. Logs the message instead of sending it.
"""
from __future__ import annotations

import logging
from mailer.provider import EmailMessage, EmailProvider, SendResult

logger = logging.getLogger("hub.mailer.console")


class ConsoleEmailProvider(EmailProvider):
    def send(self, message: EmailMessage) -> SendResult:
        logger.info(
            "=== [DEV CONSOLE EMAIL] ===\nFrom: %s\nTo: %s\nSubject: %s\nReply-To: %s\nBody (Text):\n%s\n===========================",
            message.from_address or "(default)",
            ", ".join(message.to),
            message.subject,
            message.reply_to or "(none)",
            message.body_text,
        )
        return SendResult(success=True, message_id="console-dev")
