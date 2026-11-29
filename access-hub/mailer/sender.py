"""
Background worker and dispatcher for draining the email outbox.
Executes delivery through the configured provider with exponential backoff.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Optional

import config
from mailer import email_store
from mailer.console_provider import ConsoleEmailProvider
from mailer.fake_provider import FakeEmailProvider
from mailer.notify import is_email_globally_enabled
from mailer.provider import EmailMessage, EmailProvider, SendResult
from mailer.security import SecretDecryptError, parse_recipients
from mailer.smtp_provider import SMTPEmailProvider

logger = logging.getLogger("hub.mailer.sender")

# Backoff retry delays in seconds (1m, 5m, 30m, 2h)
BACKOFF_STEPS = [60, 300, 1800, 7200]
MAX_ATTEMPTS = 4

PASSWORD_UNREADABLE_MESSAGE = (
    "The saved SMTP password cannot be decrypted (the Windows account running the "
    "Hub has changed since it was saved). Re-enter the password on the Email page."
)


class _UnusableProvider:
    """Fails every send with a clear message instead of trying a garbage password."""

    def __init__(self, error: str):
        self._error = error

    def send(self, message: EmailMessage) -> SendResult:
        return SendResult(success=False, error=self._error)


# Module-level registry for test overrides
_test_provider: Optional[EmailProvider] = None


def set_test_provider(provider: Optional[EmailProvider]) -> None:
    """Set an explicit provider instance (useful for unit tests with FakeEmailProvider)."""
    global _test_provider
    _test_provider = provider


def get_active_provider(db_path: Optional[str] = None) -> EmailProvider:
    """
    Instantiate the active EmailProvider based on runtime settings or environment defaults.
    """
    global _test_provider
    if _test_provider is not None:
        return _test_provider

    provider_name = (
        email_store.get_setting("provider", db_path=db_path) or config.EMAIL_PROVIDER
    ).strip().lower()

    if provider_name == "fake":
        return FakeEmailProvider()

    if provider_name == "console":
        return ConsoleEmailProvider()

    # Default to SMTP
    host = email_store.get_setting("smtp_host", db_path=db_path) or config.EMAIL_SMTP_HOST
    port_str = email_store.get_setting("smtp_port", db_path=db_path)
    port = int(port_str) if port_str and port_str.isdigit() else config.EMAIL_SMTP_PORT

    tls_str = email_store.get_setting("smtp_tls", db_path=db_path)
    use_tls = tls_str.lower() in ("1", "true", "yes") if tls_str is not None else config.EMAIL_SMTP_TLS

    username = email_store.get_setting("smtp_user", db_path=db_path) or config.EMAIL_SMTP_USER
    try:
        password = email_store.get_secret("smtp_password", db_path=db_path) or config.EMAIL_SMTP_PASS
    except SecretDecryptError:
        return _UnusableProvider(PASSWORD_UNREADABLE_MESSAGE)

    default_from = email_store.get_setting("from_address", db_path=db_path) or config.EMAIL_FROM
    default_reply_to = email_store.get_setting("reply_to", db_path=db_path) or config.EMAIL_REPLY_TO

    return SMTPEmailProvider(
        host=host,
        port=port,
        use_tls=use_tls,
        username=username,
        password=password,
        default_from=default_from,
        default_reply_to=default_reply_to,
    )


def _update_reminder_log_status(
    outbox_id: int, status: str, error: Optional[str] = None, db_path: Optional[str] = None
) -> None:
    try:
        conn = email_store.get_connection(db_path)
        with conn:
            conn.execute(
                "UPDATE reminder_log SET status = ?, error = ? WHERE outbox_id = ?",
                (status, error[:500] if error else None, outbox_id),
            )
        conn.close()
    except Exception:
        return
    if db_path is None:
        try:
            import followup_access
            followup_access.flush()          # the sent log lives in Access too (T_Followup_SendLog)
        except Exception:  # noqa: BLE001 - retried on the next refresh
            pass


def _resolve_row_provider(
    row: Any, default_provider: EmailProvider, db_path: Optional[str] = None
) -> EmailProvider:
    profile_id = row["sender_profile_id"] if "sender_profile_id" in row.keys() else None
    if not profile_id:
        return default_provider

    # A message tied to a mailbox is sent from THAT mailbox or not at all. Falling back to the
    # default mailbox would put the wrong name on a customer's email, so every problem below
    # fails the attempt (the message stays queued and is retried) instead.
    label = f"#{profile_id}"
    try:
        from mailer import reminder_store
        profile = reminder_store.get_sender_profile(profile_id, db_path=db_path)
        if not profile or not profile.get("enabled"):
            return _UnusableProvider(
                "The sender mailbox for this message is disabled or missing. "
                "Enable it or choose another mailbox on the Email tab."
            )
        label = f"'{profile.get('label') or label}'"

        daily_cap = int(profile.get("daily_cap") or 0)
        if daily_cap > 0:
            sent_today = email_store.get_daily_sent_count_for_profile(profile_id, db_path=db_path)
            if sent_today >= daily_cap:
                return _UnusableProvider(
                    f"Daily sending cap reached for mailbox '{profile['label']}' ({sent_today}/{daily_cap})"
                )

        password = reminder_store.get_sender_profile_password(profile_id, db_path=db_path) or ""
        sec = str(profile.get("smtp_security") or "starttls").lower()
        port = int(profile.get("smtp_port") or 587)
        use_tls = (sec == "starttls") or (port != 465 and sec != "none")

        return SMTPEmailProvider(
            host=profile.get("smtp_host", "localhost"),
            port=port,
            use_tls=use_tls,
            username=profile.get("smtp_username", ""),
            password=password,
            default_from=profile.get("from_address", ""),
            # A mailbox without its own Reply-To uses the system-wide one, as the Quotes page tells the office.
            default_reply_to=profile.get("reply_to") or email_store.get_setting("reply_to", db_path=db_path) or config.EMAIL_REPLY_TO or "",
        )
    except SecretDecryptError:
        return _UnusableProvider(
            f"The saved password for mailbox {label} cannot be read (the Windows account running "
            "the Hub has changed). Re-enter the password on the Email tab."
        )
    except Exception as e:
        logger.warning("Could not use sender mailbox %s: %s", profile_id, e)
        return _UnusableProvider(f"Could not use sender mailbox {label}: {e}")


def send_pending_emails(
    limit: int = 10,
    provider: Optional[EmailProvider] = None,
    db_path: Optional[str] = None,
) -> dict:
    """
    Drain one batch of queued emails from the outbox.
    Returns: {"processed": count, "succeeded": count, "failed": count}
    """
    claimed = email_store.claim_next_batch(limit=limit, db_path=db_path)
    if not claimed:
        return {"processed": 0, "succeeded": 0, "failed": 0}

    default_provider = provider or get_active_provider(db_path=db_path)
    succeeded = 0
    failed = 0

    for row in claimed:
        outbox_id = row["id"]
        to_addrs = parse_recipients(row["to_recipients"])
        from_addr = row["from_address"] if "from_address" in row.keys() and row["from_address"] else None
        reply_to_addr = row["reply_to"] if "reply_to" in row.keys() and row["reply_to"] else None
        cc_raw = row["cc_recipients"] if "cc_recipients" in row.keys() and row["cc_recipients"] else ""
        cc_addrs = parse_recipients(cc_raw)

        msg = EmailMessage(
            to=to_addrs,
            subject=row["subject"],
            body_text=row["body_text"],
            body_html=row["body_html"],
            from_address=from_addr,
            reply_to=reply_to_addr,
            event=row["event"],
            metadata={"cc": cc_addrs} if cc_addrs else {},
        )

        row_provider = (
            default_provider
            if (provider is not None or _test_provider is not None)
            else _resolve_row_provider(row, default_provider, db_path=db_path)
        )

        try:
            result = row_provider.send(msg)
            if result.success:
                email_store.mark_sent(outbox_id, db_path=db_path)
                _update_reminder_log_status(outbox_id, "sent", db_path=db_path)
                succeeded += 1
                logger.info("Sent outbox email #%d (%s)", outbox_id, row["event"])
            else:
                failed += 1
                attempts = (row["attempts"] or 0) + 1
                err_text = result.error or "Unknown delivery error"
                if attempts >= MAX_ATTEMPTS:
                    email_store.mark_failed(outbox_id, err_text, db_path=db_path)
                    _update_reminder_log_status(outbox_id, "failed", err_text, db_path=db_path)
                    logger.warning(
                        "Outbox email #%d permanently failed after %d attempts: %s",
                        outbox_id,
                        attempts,
                        err_text,
                    )
                else:
                    backoff = BACKOFF_STEPS[min(attempts - 1, len(BACKOFF_STEPS) - 1)]
                    email_store.mark_retry(outbox_id, err_text, backoff, db_path=db_path)
                    logger.info(
                        "Outbox email #%d failed (attempt %d/%d). Retrying in %ds: %s",
                        outbox_id,
                        attempts,
                        MAX_ATTEMPTS,
                        backoff,
                        err_text,
                    )
        except Exception as e:
            failed += 1
            attempts = (row["attempts"] or 0) + 1
            err_text = f"Unexpected sender exception ({type(e).__name__}): {e}"
            logger.exception("Exception delivering email #%d", outbox_id)
            if attempts >= MAX_ATTEMPTS:
                email_store.mark_failed(outbox_id, err_text, db_path=db_path)
                _update_reminder_log_status(outbox_id, "failed", err_text, db_path=db_path)
            else:
                backoff = BACKOFF_STEPS[min(attempts - 1, len(BACKOFF_STEPS) - 1)]
                email_store.mark_retry(outbox_id, err_text, backoff, db_path=db_path)

    return {"processed": len(claimed), "succeeded": succeeded, "failed": failed}


_sender_stop_event = threading.Event()


def stop_sender_loop() -> None:
    """Signal the background sender loop to terminate."""
    _sender_stop_event.set()


def email_sender_loop() -> None:
    """
    Background worker loop started in FastAPI lifespan.
    Periodically checks and delivers queued outbox emails.
    """
    interval = max(2, config.EMAIL_CHECK_INTERVAL_SECONDS)
    logger.info("Email sender loop started (interval: %ds)", interval)

    while not _sender_stop_event.is_set():
        try:
            # Same rule as notify(): the runtime toggle beats the env default.
            if is_email_globally_enabled():
                res = send_pending_emails(limit=10)
                if res["processed"] > 0:
                    logger.info("Email sender tick: %d sent, %d failed", res["succeeded"], res["failed"])
        except BaseException as e:
            if isinstance(e, KeyboardInterrupt):
                break
            logger.warning("email_sender_loop caught error (%s): %s", type(e).__name__, e)

        # Sleep with stop event interruptibility
        _sender_stop_event.wait(timeout=interval)

    logger.info("Email sender loop stopped")
