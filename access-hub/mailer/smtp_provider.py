"""
SMTP email provider using Python's standard smtplib.
Safe against header injection, supports STARTTLS / SSL, credentials, and timeouts.
"""
from __future__ import annotations

import logging
import smtplib
import socket
from email.message import EmailMessage as PyEmailMessage
from typing import Optional

from mailer.provider import EmailMessage, EmailProvider, SendResult
from mailer.security import sanitize_header

logger = logging.getLogger("hub.mailer.smtp")


class SMTPEmailProvider(EmailProvider):
    def __init__(
        self,
        host: str = "localhost",
        port: int = 587,
        use_tls: bool = True,
        username: str = "",
        password: str = "",
        default_from: str = "hub@chicagobifold.com",
        default_reply_to: str = "",
        timeout: float = 15.0,
    ):
        self.host = host
        self.port = port
        self.use_tls = use_tls
        self.username = username
        self.password = password
        self.default_from = default_from
        self.default_reply_to = default_reply_to
        self.timeout = timeout

    @staticmethod
    def _attach_inline_logo(msg: PyEmailMessage, body_html: str) -> None:
        """Embed the company logo when the HTML refers to it as cid:cb-logo (no remote image needed)."""
        from mailer.followup_email import LOGO_CID, logo_path

        if f"cid:{LOGO_CID}" not in body_html:
            return
        path = logo_path()
        if path is None:
            logger.warning("Email refers to the logo but logo.png was not found; sending without it")
            return
        msg.get_payload()[-1].add_related(
            path.read_bytes(), "image", "png", cid=f"<{LOGO_CID}>", disposition="inline", filename="logo.png"
        )

    @staticmethod
    def _attach_template_pictures(msg: PyEmailMessage, body_html: str) -> None:
        """Embed the pictures of an uploaded mail template (cid:tplimg-<template>-<n>) so they show in the customer's mail program."""
        import re as _re
        try:
            import oft_import
        except ImportError:                      # pragma: no cover
            return
        for tid, k in sorted(set(_re.findall(r"cid:tplimg-(\d+)-(\d+)", body_html))):
            path = oft_import.find_image(int(tid), int(k))
            if path is None:
                logger.warning("Email refers to template picture %s-%s but the file is gone; sending without it", tid, k)
                continue
            sub = "jpeg" if path.suffix.lower() in (".jpg", ".jpeg") else path.suffix.lower().lstrip(".") or "png"
            msg.get_payload()[-1].add_related(path.read_bytes(), "image", sub, cid=f"<tplimg-{tid}-{k}>", disposition="inline", filename=path.name)

    def send(self, message: EmailMessage) -> SendResult:
        if not message.to:
            return SendResult(success=False, error="No recipient addresses provided")

        from_addr = sanitize_header(message.from_address or self.default_from)
        if not from_addr:
            from_addr = "hub@chicagobifold.com"

        to_addrs = [sanitize_header(a) for a in message.to if a]
        if not to_addrs:
            return SendResult(success=False, error="No valid recipient addresses")

        msg = PyEmailMessage()
        msg["Subject"] = sanitize_header(message.subject)
        msg["From"] = from_addr
        msg["To"] = ", ".join(to_addrs)

        cc_list = message.metadata.get("cc", []) if message.metadata else []
        if cc_list:
            clean_cc = [sanitize_header(a) for a in cc_list if a]
            if clean_cc:
                msg["Cc"] = ", ".join(clean_cc)

        reply_to = sanitize_header(message.reply_to or self.default_reply_to)
        if reply_to:
            msg["Reply-To"] = reply_to

        msg.set_content(message.body_text or "")
        if message.body_html:
            msg.add_alternative(message.body_html, subtype="html")
            self._attach_inline_logo(msg, message.body_html)
            self._attach_template_pictures(msg, message.body_html)

        try:
            # Port 465 is conventionally implicit SSL; port 587/25 use explicit STARTTLS
            if self.port == 465:
                server: smtplib.SMTP = smtplib.SMTP_SSL(self.host, self.port, timeout=self.timeout)
            else:
                server = smtplib.SMTP(self.host, self.port, timeout=self.timeout)

            with server:
                server.ehlo()
                if self.use_tls and self.port != 465:
                    server.starttls()
                    server.ehlo()

                if self.username and self.password:
                    server.login(self.username, self.password)

                server.send_message(msg)

            logger.info("Successfully sent email to %s (subject: %r)", to_addrs, message.subject)
            return SendResult(success=True)

        except smtplib.SMTPAuthenticationError as e:
            err = f"SMTP authentication failed: {e.smtp_error.decode('utf-8', 'ignore') if isinstance(e.smtp_error, bytes) else e.smtp_error}"
            logger.warning("SMTP auth error sending to %s: %s", to_addrs, err)
            return SendResult(success=False, error=err)
        except smtplib.SMTPRecipientsRefused as e:
            err = f"Recipients refused: {e.recipients}"
            logger.warning("SMTP recipients refused: %s", err)
            return SendResult(success=False, error=err)
        except (socket.timeout, TimeoutError):
            err = f"Connection to SMTP host {self.host}:{self.port} timed out after {self.timeout}s"
            logger.warning(err)
            return SendResult(success=False, error=err)
        except (smtplib.SMTPException, OSError) as e:
            err = f"SMTP error ({type(e).__name__}): {e}"
            logger.warning("SMTP error sending to %s: %s", to_addrs, err)
            return SendResult(success=False, error=err)
        except Exception as e:
            err = f"Unexpected error ({type(e).__name__}): {e}"
            logger.exception("Unexpected error sending email to %s", to_addrs)
            return SendResult(success=False, error=err)
