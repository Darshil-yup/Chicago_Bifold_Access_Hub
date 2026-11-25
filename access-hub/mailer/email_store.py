"""
SQLite durable store for the Access Hub mailer.

Manages the outbox queue, delivery attempts, deduplication windows,
email settings, rules, and encrypted secrets.
"""
from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import config
import database
from mailer.security import (
    SecretDecryptError,
    decrypt_secret,
    encrypt_secret,
    parse_recipients,
    sanitize_header,
)

logger = logging.getLogger("hub.mailer.store")

# Default system rules seeded on startup
DEFAULT_RULES = [
    {
        "event": "pin_reset_requested",
        "description": "Worker requested a PIN reset from mobile app sign-in screen",
        "enabled": 1,
        "recipients": "",
        "mode": "instant",
    },
    {
        "event": "change_request_submitted",
        "description": "Worker submitted a timesheet change request",
        "enabled": 1,
        "recipients": "",
        "mode": "instant",
    },
    {
        "event": "change_request_decided",
        "description": "Timesheet change request approved or declined",
        "enabled": 1,
        "recipients": "",
        "mode": "instant",
    },
    {
        "event": "queue_needs_review",
        "description": "Pending queue transaction could not sync and was parked as needs_review",
        "enabled": 1,
        "recipients": "",
        "mode": "instant",
    },
    {
        "event": "hub_degraded",
        "description": "Access Hub health status transitioned to DEGRADED",
        "enabled": 1,
        "recipients": "",
        "mode": "instant",
    },
    {
        "event": "hub_recovered",
        "description": "Access Hub health recovered from degraded to OK",
        "enabled": 1,
        "recipients": "",
        "mode": "instant",
    },
    {
        "event": "customer_quote_response",
        "description": "A customer answered a quote follow-up email (set the recipient, e.g. Sunil, on the Email page)",
        "enabled": 1,
        "recipients": "",
        "mode": "instant",
    },
    {
        "event": "time_off_pending_reminder",
        "description": "Time-off requests still waiting for a decision after a day (one reminder a day until decided)",
        "enabled": 1,
        "recipients": "",
        "mode": "instant",
    },
    {
        "event": "time_off_revoked",
        "description": "A worker revoked time off that was already approved (a notice: nothing to approve, the hours go back to their balance)",
        "enabled": 1,
        "recipients": "",
        "mode": "instant",
    },
    {
        "event": "time_off_changed",
        "description": "A manager edited or revoked a worker's time-off request (the worker is e-mailed at the address on their contact in Access; these recipients get a copy)",
        "enabled": 1,
        "recipients": "",
        "mode": "instant",
    },
    {
        "event": "timesheet_week_submitted",
        "description": "A worker (or someone for them) submitted a weekly timesheet - a notice to the owner (nothing to approve; submitting locks the week)",
        "enabled": 1,
        "recipients": "",
        "mode": "instant",
    },
    {
        "event": "timesheet_week_decided",
        "description": "A weekly timesheet was reopened or locked again by a manager (a copy for the owner)",
        "enabled": 1,
        "recipients": "",
        "mode": "instant",
    },
    {
        "event": "timesheet_missing_submission",
        "description": "Workers with hours who have not submitted their weekly timesheet (a reminder to the owner, once a day until submitted)",
        "enabled": 1,
        "recipients": "",
        "mode": "instant",
    },
    {
        "event": "test_message",
        "description": "Diagnostic test message sent from Hub console",
        "enabled": 1,
        "recipients": "",
        "mode": "instant",
    },
]


def get_connection(db_path: Optional[str] = None) -> sqlite3.Connection:
    """Returns a SQLite connection with Row factory enabled."""
    target = db_path or config.QUEUE_DB_PATH
    conn = sqlite3.connect(target, timeout=30.0, check_same_thread=False)
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.row_factory = sqlite3.Row
    return conn


def init_email_db(db_path: Optional[str] = None) -> None:
    """
    Initializes the email schema if tables do not exist and seeds default rules.
    Idempotent and safe to run on every startup.
    """
    conn = get_connection(db_path)
    try:
        with conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS email_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS email_secrets (
                    key TEXT PRIMARY KEY,
                    value_encrypted TEXT NOT NULL,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS email_rules (
                    event TEXT PRIMARY KEY,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    recipients TEXT NOT NULL DEFAULT '',
                    mode TEXT NOT NULL DEFAULT 'instant',
                    description TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS email_outbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event TEXT NOT NULL,
                    to_recipients TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    body_text TEXT NOT NULL,
                    body_html TEXT NULL,
                    dedupe_key TEXT NULL,
                    status TEXT NOT NULL DEFAULT 'queued',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    next_attempt_at TIMESTAMP NULL,
                    last_error TEXT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    sent_at TIMESTAMP NULL
                );

                CREATE INDEX IF NOT EXISTS idx_email_outbox_status
                    ON email_outbox (status);

                CREATE INDEX IF NOT EXISTS idx_email_outbox_next_attempt
                    ON email_outbox (next_attempt_at);

                CREATE INDEX IF NOT EXISTS idx_email_outbox_dedupe
                    ON email_outbox (dedupe_key);

                -- The outbox is recorded in Access (outbox_access.py): these remember which rows still have to be written
                -- there, and keep a refresh from Access from marking its own writes as changes.
                CREATE TABLE IF NOT EXISTS email_outbox_dirty (email_id INTEGER PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS email_outbox_sync_guard (active INTEGER NOT NULL DEFAULT 0);
                INSERT INTO email_outbox_sync_guard (active) SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM email_outbox_sync_guard);
                CREATE TRIGGER IF NOT EXISTS trg_email_outbox_ins AFTER INSERT ON email_outbox
                    WHEN (SELECT active FROM email_outbox_sync_guard LIMIT 1) = 0
                    BEGIN INSERT OR REPLACE INTO email_outbox_dirty (email_id) VALUES (NEW.id); END;
                CREATE TRIGGER IF NOT EXISTS trg_email_outbox_upd AFTER UPDATE ON email_outbox
                    WHEN (SELECT active FROM email_outbox_sync_guard LIMIT 1) = 0
                    BEGIN INSERT OR REPLACE INTO email_outbox_dirty (email_id) VALUES (NEW.id); END;
                """
            )

            # Migrations for multi-mailbox and reminder support
            for col_name, col_type in [
                ("sender_profile_id", "INTEGER NULL"),
                ("from_address", "TEXT NULL"),
                ("reply_to", "TEXT NULL"),
                ("cc_recipients", "TEXT NULL"),
            ]:
                try:
                    conn.execute(f"ALTER TABLE email_outbox ADD COLUMN {col_name} {col_type}")
                except sqlite3.OperationalError:
                    pass

            # View-only copy list per alert rule (e.g. a partner who may read replies but gets no Hub links)
            try:
                conn.execute("ALTER TABLE email_rules ADD COLUMN view_only_recipients TEXT NOT NULL DEFAULT ''")
            except sqlite3.OperationalError:
                pass

            # Seed default rules if not present
            for r in DEFAULT_RULES:
                conn.execute(
                    """
                    INSERT INTO email_rules (event, enabled, recipients, mode, description)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(event) DO UPDATE SET
                        description = excluded.description
                        WHERE description = '' OR description IS NULL
                    """,
                    (r["event"], r["enabled"], r["recipients"], r["mode"], r["description"]),
                )
    finally:
        conn.close()


# ─────────────────────────────────────────────────────────────
# Settings and Secrets
# ─────────────────────────────────────────────────────────────

def get_setting(key: str, default: Optional[str] = None, db_path: Optional[str] = None) -> Optional[str]:
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT value FROM email_settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row is not None else default
    finally:
        conn.close()


def _write_setting(key: str, value: Any, db_path: Optional[str] = None) -> None:
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO email_settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, str(value)),
            )
    finally:
        conn.close()


def set_setting(key: str, value: Any, db_path: Optional[str] = None) -> None:
    """Save an email setting. The mail-server ones are kept in Access too (see email_access); the rest stay in the Hub."""
    _write_setting(key, value, db_path)
    if db_path is None:
        import email_access
        if key in email_access.CONFIG_KEYS:
            try:
                email_access.push_setting(key, str(value))
            except email_access.EmailConfigUnavailable:
                email_access.restore_after_failure()
                raise


def replace_config_settings_from_access(settings: dict, db_path: Optional[str] = None) -> None:
    """Make the Hub's copy of the mail-server settings equal to what Access holds."""
    for k, v in settings.items():
        _write_setting(k, v, db_path)


def get_all_settings(db_path: Optional[str] = None) -> dict[str, str]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute("SELECT key, value FROM email_settings").fetchall()
        return {r["key"]: r["value"] for r in rows}
    finally:
        conn.close()


def get_secret(key: str, db_path: Optional[str] = None) -> Optional[str]:
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT value_encrypted FROM email_secrets WHERE key = ?", (key,)).fetchone()
        if row is None or not row["value_encrypted"]:
            return None
        return decrypt_secret(row["value_encrypted"])
    finally:
        conn.close()


def _write_secret(key: str, plaintext: str, db_path: Optional[str] = None) -> None:
    conn = get_connection(db_path)
    try:
        encrypted = encrypt_secret(plaintext) if plaintext else ""
        with conn:
            conn.execute(
                """
                INSERT INTO email_secrets (key, value_encrypted, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(key) DO UPDATE SET
                    value_encrypted = excluded.value_encrypted,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (key, encrypted),
            )
    finally:
        conn.close()


def set_secret(key: str, plaintext: str, db_path: Optional[str] = None) -> None:
    """Save a password (encrypted). Its encrypted form is kept in Access too (see email_access); the plain password never is."""
    _write_secret(key, plaintext, db_path)
    if db_path is None:
        import email_access
        try:
            email_access.push_secret(key)
        except email_access.EmailConfigUnavailable:
            email_access.restore_after_failure()
            raise


def secret_unreadable(key: str, db_path: Optional[str] = None) -> bool:
    """True when a secret is stored but cannot be decrypted by this process."""
    try:
        get_secret(key, db_path=db_path)
    except SecretDecryptError:
        return True
    return False


def has_secret(key: str, db_path: Optional[str] = None) -> bool:
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT 1 FROM email_secrets WHERE key = ? AND length(value_encrypted) > 0", (key,)
        ).fetchone()
        return row is not None
    finally:
        conn.close()


# ─────────────────────────────────────────────────────────────
# Rules Management
# ─────────────────────────────────────────────────────────────

def get_rules(db_path: Optional[str] = None) -> list[dict]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT event, enabled, recipients, view_only_recipients, mode, description FROM email_rules ORDER BY event"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_rule(event: str, db_path: Optional[str] = None) -> Optional[dict]:
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT event, enabled, recipients, view_only_recipients, mode, description FROM email_rules WHERE event = ?",
            (event,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def _write_rule(
    event: str,
    enabled: bool,
    recipients: str,
    mode: str = "instant",
    description: Optional[str] = None,
    db_path: Optional[str] = None,
    view_only_recipients: Optional[str] = None,
) -> None:
    conn = get_connection(db_path)
    try:
        cleaned_recipients = ", ".join(parse_recipients(recipients))
        with conn:
            if view_only_recipients is not None:
                conn.execute(
                    "INSERT INTO email_rules (event, view_only_recipients) VALUES (?, ?) "
                    "ON CONFLICT(event) DO UPDATE SET view_only_recipients = excluded.view_only_recipients",
                    (event, ", ".join(parse_recipients(view_only_recipients))),
                )
            if description is not None:
                conn.execute(
                    """
                    INSERT INTO email_rules (event, enabled, recipients, mode, description)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(event) DO UPDATE SET
                        enabled = excluded.enabled,
                        recipients = excluded.recipients,
                        mode = excluded.mode,
                        description = excluded.description
                    """,
                    (event, 1 if enabled else 0, cleaned_recipients, mode, description),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO email_rules (event, enabled, recipients, mode)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(event) DO UPDATE SET
                        enabled = excluded.enabled,
                        recipients = excluded.recipients,
                        mode = excluded.mode
                    """,
                    (event, 1 if enabled else 0, cleaned_recipients, mode),
                )
    finally:
        conn.close()


def set_rule(
    event: str,
    enabled: bool,
    recipients: str,
    mode: str = "instant",
    description: Optional[str] = None,
    db_path: Optional[str] = None,
    view_only_recipients: Optional[str] = None,
) -> None:
    """Save an alert rule. Access is the record: the change is written there too (see email_access)."""
    _write_rule(event, enabled, recipients, mode, description, db_path, view_only_recipients)
    if db_path is None:
        import email_access
        try:
            email_access.push_rule(event)
        except email_access.EmailConfigUnavailable:
            email_access.restore_after_failure()
            raise


def replace_rules_from_access(rules: list[dict], db_path: Optional[str] = None) -> None:
    """Make the Hub's copy of the alert rules equal to what Access holds (rules the Hub knows but Access lacks stay)."""
    conn = get_connection(db_path)
    try:
        with conn:
            for r in rules:
                conn.execute(
                    """
                    INSERT INTO email_rules (event, enabled, recipients, view_only_recipients, mode, description)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(event) DO UPDATE SET enabled = excluded.enabled, recipients = excluded.recipients,
                        view_only_recipients = excluded.view_only_recipients, mode = excluded.mode,
                        description = excluded.description
                    """,
                    (r["event"], 1 if r.get("enabled") else 0, r.get("recipients") or "", r.get("view_only_recipients") or "",
                     r.get("mode") or "instant", r.get("description") or ""),
                )
    finally:
        conn.close()


# ─────────────────────────────────────────────────────────────
# Outbox Operations
# ─────────────────────────────────────────────────────────────

def enqueue_email(
    event: str,
    to_recipients: list[str] | str,
    subject: str,
    body_text: str,
    body_html: Optional[str] = None,
    dedupe_key: Optional[str] = None,
    dedupe_window_seconds: int = 900,
    sender_profile_id: Optional[int] = None,
    from_address: Optional[str] = None,
    reply_to: Optional[str] = None,
    cc_recipients: Optional[str] = None,
    db_path: Optional[str] = None,
) -> dict:
    """
    Enqueues an email into the durable outbox.
    Returns:
      {"enqueued": True, "id": <row_id>}
      or
      {"enqueued": False, "suppressed": True, "existing_id": <id>}
    """
    recipients = parse_recipients(to_recipients)
    if not recipients:
        return {"enqueued": False, "reason": "no_valid_recipients"}

    to_str = ", ".join(recipients)
    clean_subj = sanitize_header(subject)

    conn = get_connection(db_path)
    try:
        with conn:
            # Check dedupe window if a key was provided
            if dedupe_key:
                row = conn.execute(
                    """
                    SELECT id, status FROM email_outbox
                    WHERE dedupe_key = ?
                      AND status IN ('queued', 'sending', 'sent')
                      AND created_at >= datetime('now', ?)
                    ORDER BY id DESC LIMIT 1
                    """,
                    (dedupe_key, f"-{int(dedupe_window_seconds)} seconds"),
                ).fetchone()

                if row is not None:
                    logger.info(
                        "Suppressed duplicate email for dedupe_key %r (existing id=%d, status=%s)",
                        dedupe_key,
                        row["id"],
                        row["status"],
                    )
                    return {"enqueued": False, "suppressed": True, "existing_id": row["id"]}

            cur = conn.execute(
                """
                INSERT INTO email_outbox
                (event, to_recipients, subject, body_text, body_html, dedupe_key, status,
                 sender_profile_id, from_address, reply_to, cc_recipients)
                VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?)
                """,
                (
                    event,
                    to_str,
                    clean_subj,
                    body_text,
                    body_html,
                    dedupe_key,
                    sender_profile_id,
                    from_address,
                    reply_to,
                    cc_recipients,
                ),
            )
            outbox_id = cur.lastrowid
            logger.info("Enqueued email #%d (event=%r, to=%s)", outbox_id, event, to_str)
            return {"enqueued": True, "id": outbox_id}
    finally:
        conn.close()


def requeue_interrupted(db_path: Optional[str] = None) -> int:
    """At startup nothing of this process is sending, so any row still 'sending' was cut off by a restart: queue it again.
    (If the mail server had already taken it, the recipient may get it twice; losing a quote or follow-up is worse.)"""
    conn = get_connection(db_path)
    try:
        with conn:
            n = conn.execute("UPDATE email_outbox SET status = 'queued' WHERE status = 'sending'").rowcount
    finally:
        conn.close()
    if n:
        logger.warning("%d e-mail(s) were left 'sending' by a restart and are queued again", n)
    return n


def claim_next_batch(limit: int = 10, db_path: Optional[str] = None) -> list[sqlite3.Row]:
    """
    Atomically claims queued items ready to be delivered by marking them as 'sending'.
    """
    conn = get_connection(db_path)
    try:
        with conn:
            rows = conn.execute(
                """
                SELECT id, event, to_recipients, subject, body_text, body_html, attempts,
                       sender_profile_id, from_address, reply_to, cc_recipients
                FROM email_outbox
                WHERE status = 'queued'
                  AND (next_attempt_at IS NULL OR next_attempt_at <= datetime('now'))
                ORDER BY id ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

            if rows:
                ids = [r["id"] for r in rows]
                placeholders = ",".join("?" for _ in ids)
                conn.execute(
                    f"UPDATE email_outbox SET status = 'sending' WHERE id IN ({placeholders})",
                    ids,
                )
            return rows
    finally:
        conn.close()


def get_daily_sent_count_for_profile(profile_id: int, db_path: Optional[str] = None) -> int:
    """Returns number of emails sent today through a specific sender profile."""
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM email_outbox
            WHERE sender_profile_id = ?
              AND status = 'sent'
              AND date(sent_at) = date('now')
            """,
            (profile_id,),
        ).fetchone()
        return row["count"] if row else 0
    finally:
        conn.close()


def mark_sent(outbox_id: int, db_path: Optional[str] = None) -> None:
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                """
                UPDATE email_outbox
                SET status = 'sent',
                    sent_at = datetime('now'),
                    last_error = NULL
                WHERE id = ?
                """,
                (outbox_id,),
            )
    finally:
        conn.close()


def mark_retry(
    outbox_id: int, error: str, next_attempt_in_seconds: int, db_path: Optional[str] = None
) -> None:
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                """
                UPDATE email_outbox
                SET status = 'queued',
                    attempts = attempts + 1,
                    last_error = ?,
                    next_attempt_at = datetime('now', ?)
                WHERE id = ?
                """,
                (error[:500], f"+{int(next_attempt_in_seconds)} seconds", outbox_id),
            )
    finally:
        conn.close()


def mark_failed(outbox_id: int, error: str, db_path: Optional[str] = None) -> None:
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                """
                UPDATE email_outbox
                SET status = 'failed',
                    attempts = attempts + 1,
                    last_error = ?,
                    next_attempt_at = NULL
                WHERE id = ?
                """,
                (error[:500], outbox_id),
            )
    finally:
        conn.close()


def requeue_message(outbox_id: int, db_path: Optional[str] = None) -> bool:
    conn = get_connection(db_path)
    try:
        with conn:
            cur = conn.execute(
                """
                UPDATE email_outbox
                SET status = 'queued',
                    next_attempt_at = NULL,
                    last_error = NULL
                WHERE id = ?
                """,
                (outbox_id,),
            )
            return cur.rowcount > 0
    finally:
        conn.close()


def discard_message(outbox_id: int, db_path: Optional[str] = None) -> bool:
    conn = get_connection(db_path)
    try:
        with conn:
            cur = conn.execute(
                """
                UPDATE email_outbox
                SET status = 'discarded'
                WHERE id = ?
                """,
                (outbox_id,),
            )
            return cur.rowcount > 0
    finally:
        conn.close()


def get_outbox(
    status: Optional[str] = None,
    event: Optional[str] = None,
    limit: int = 50,
    db_path: Optional[str] = None,
    offset: int = 0,
) -> list[dict]:
    """Newest first. `limit` is a page size for the screen (0 = every row); `offset` starts a later page."""
    conn = get_connection(db_path)
    try:
        query = "SELECT * FROM email_outbox WHERE 1=1"
        params: list[Any] = []
        if status:
            query += " AND status = ?"
            params.append(status)
        if event:
            query += " AND event = ?"
            params.append(event)
        query += " ORDER BY id DESC"
        if limit and limit > 0:
            query += " LIMIT ? OFFSET ?"
            params += [limit, max(0, offset)]

        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_email_status(db_path: Optional[str] = None) -> dict:
    conn = get_connection(db_path)
    try:
        counts = {
            "queued": 0,
            "sending": 0,
            "sent": 0,
            "failed": 0,
            "suppressed": 0,
            "discarded": 0,
            "total": 0,
        }
        for row in conn.execute(
            "SELECT status, count(*) as count FROM email_outbox GROUP BY status"
        ).fetchall():
            st = row["status"]
            if st in counts:
                counts[st] = row["count"]
            counts["total"] += row["count"]

        last_sent = conn.execute(
            "SELECT sent_at FROM email_outbox WHERE status = 'sent' ORDER BY id DESC LIMIT 1"
        ).fetchone()

        last_error = conn.execute(
            "SELECT last_error, created_at FROM email_outbox WHERE last_error IS NOT NULL ORDER BY id DESC LIMIT 1"
        ).fetchone()

        return {
            **counts,
            "last_sent_at": last_sent["sent_at"] if last_sent else None,
            "last_error": last_error["last_error"] if last_error else None,
        }
    finally:
        conn.close()


# ── The outbox is recorded in Access (outbox_access.py) ──

def _flushing(fn):
    """Run fn, then write any outbox row it changed to Access (never raises: unwritten rows are retried on the next refresh)."""
    import functools

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        result = fn(*args, **kwargs)
        if kwargs.get("db_path") is None:
            try:
                import outbox_access
                outbox_access.flush()
            except Exception:  # noqa: BLE001
                logger.warning("could not write the outbox to Access just now", exc_info=True)
        return result
    return wrapper


for _name in ("enqueue_email", "mark_sent", "mark_retry", "mark_failed", "requeue_message", "discard_message"):
    globals()[_name] = _flushing(globals()[_name])
