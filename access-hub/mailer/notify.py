"""
Main notification entry point for callers throughout Access Hub.
Fail-soft: never raises an exception to the caller, never blocks transactions.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

import config
from mailer import email_store
from mailer.security import parse_recipients
from mailer.templates import render_event

logger = logging.getLogger("hub.mailer.notify")


def is_email_globally_enabled(db_path: Optional[str] = None) -> bool:
    """
    Check if outbound email is enabled. Runtime database setting in email_settings
    takes precedence over config.EMAIL_ENABLED so it can be toggled live without restarts.
    """
    runtime = email_store.get_setting("enabled", db_path=db_path)
    if runtime is not None:
        return runtime.strip().lower() in ("1", "true", "yes", "on")
    return bool(config.EMAIL_ENABLED)


def active_dev_redirect(db_path: Optional[str] = None) -> str:
    """
    The test-mode redirect address, or "" when off. The dashboard setting wins over the
    EMAIL_DEV_REDIRECT env default, so an admin who sets it on the Email page really does
    capture all outbound mail (a blank saved value turns the redirect off).
    """
    saved = email_store.get_setting("dev_redirect", db_path=db_path)
    value = saved if saved is not None else config.EMAIL_DEV_REDIRECT
    return (value or "").strip()


def email_base_url() -> str:
    """
    The address links in admin emails open. Precedence: the dashboard's "admin
    email link" address (e.g. a Tailscale address that works away from the shop),
    then the dashboard worker-app address, then PUBLIC_APP_URL from hub.env.
    Returns "" when none is set (templates then fall back to localhost).
    """
    try:
        from database import get_setting
        for key in ("admin_link_url", "public_app_url"):
            v = (get_setting(key) or "").strip()
            if v:
                return v.rstrip("/")
    except Exception:
        pass
    return (config.PUBLIC_APP_URL or "").rstrip("/")


# Alerts that may be copied to a "view only" list. Only the customer's quote answer qualifies:
# its view-only version carries no Hub link, and no approve/decline links exist in it. Alerts that
# carry approval links (PIN reset, timesheet changes) must never be copied to anyone else.
VIEW_ONLY_EVENTS = frozenset({"customer_quote_response"})


def notify(
    event: str,
    payload: dict[str, Any],
    *,
    dedupe_key: Optional[str] = None,
    dedupe_window_seconds: int = 900,
    db_path: Optional[str] = None,
) -> bool:
    """
    Enqueue an email alert for the given event.

    - Returns True if an email was enqueued.
    - Returns False if email is disabled, the rule is off, no recipients are configured,
      or the event was suppressed by deduplication.
    - NEVER raises: mail failures or DB issues fail soft and log a warning.
    """
    try:
        if not is_email_globally_enabled(db_path=db_path):
            logger.debug("Email is disabled; ignoring event %r", event)
            return False

        # Look up rule
        rule = email_store.get_rule(event, db_path=db_path)
        if rule is None or not rule.get("enabled"):
            logger.debug("Rule for event %r is missing or disabled; skipping", event)
            return False

        # Determine recipients:
        # Dev redirect overrides all targets for safe testing
        redirect = active_dev_redirect(db_path=db_path)
        if redirect:
            recipients = parse_recipients(redirect)
        else:
            rule_recipients = parse_recipients(rule.get("recipients", ""))
            # If payload includes direct recipient(s) (e.g. employee email or test target), merge them
            direct_recipients = parse_recipients(payload.get("to", []))
            recipients = list(dict.fromkeys(rule_recipients + direct_recipients))

        if not recipients:
            logger.info("No recipients configured for event %r; skipping email", event)
            return False

        # Render content
        app_url = email_base_url()
        subject, body_text, body_html = render_event(event, payload, app_url=app_url)

        # Enqueue in durable outbox
        result = email_store.enqueue_email(
            event=event,
            to_recipients=recipients,
            subject=subject,
            body_text=body_text,
            body_html=body_html,
            dedupe_key=dedupe_key,
            dedupe_window_seconds=dedupe_window_seconds,
            db_path=db_path,
        )

        # View-only copy (e.g. a partner): same answer, no Hub link, no customer contact details.
        # Anyone already on the full list is left out so nobody gets two emails. In test mode the
        # copy goes to the test address too, so the two versions can be compared.
        if event in VIEW_ONLY_EVENTS and result.get("enqueued"):
            if redirect:
                copy_to = parse_recipients(redirect)
            else:
                full = {r.lower() for r in recipients}
                copy_to = [r for r in parse_recipients(rule.get("view_only_recipients", ""))
                           if r.lower() not in full]
            if copy_to:
                v_subject, v_text, v_html = render_event(event, {**payload, "view_only": True}, app_url="")
                email_store.enqueue_email(
                    event=event,
                    to_recipients=copy_to,
                    subject=v_subject,
                    body_text=v_text,
                    body_html=v_html,
                    dedupe_key=f"{dedupe_key}:view" if dedupe_key else None,
                    dedupe_window_seconds=dedupe_window_seconds,
                    db_path=db_path,
                )

        return bool(result.get("enqueued"))

    except Exception as e:
        # Fail-soft guarantee
        logger.warning("notify(%r) caught error (%s): %s", event, type(e).__name__, e, exc_info=True)
        return False
