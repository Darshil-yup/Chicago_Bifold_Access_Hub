"""
Durable store for Quote Follow-up Reminders and Multi-Mailbox Sender Profiles.
Manages sender_profiles, message_templates, followup_series, reminder_log,
reminder_settings, and do_not_contact tables in the local SQLite database.
Zero modifications to the MS Access database.
"""
from __future__ import annotations

import datetime
import logging
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

import config
from mailer import email_store, security
from mailer.security import SecretDecryptError, decrypt_secret, encrypt_secret, is_valid_email, parse_recipients, sanitize_header
from mailer.timezone import chicago_to_utc, get_chicago_now

logger = logging.getLogger("hub.mailer.reminders")

DEFAULT_REMINDER_SETTINGS = {
    "master_enabled": "1",
    "window_start_hour": "8",
    "window_end_hour": "17",
    "window_days": "0,1,2,3,4",  # Mon-Fri
    "window_timezone": "America/Chicago",
    "default_cc": "",
    "subject_format": "{inquiry_number} – {project_name}",
}

_LEGACY_DEFAULT_BODY = (
        "Hi {customer_name},\n\n"
        "I hope this message finds you well.\n\n"
        "I am following up on the quotation #{inquiry_number} for {project_name} "
        "that we submitted on {quote_date}.\n\n"
        "Please let us know if you have any questions, if you would like any revisions made, "
        "or if you are ready to move forward.\n\n"
        "Thank you,\n"
        "{sender_name}\n"
        "Chicago BiFold"
    )

_PREVIOUS_DEFAULT_SUBJECT = "Follow-up: Quote #{inquiry_number} – {project_name}"
_PREVIOUS_DEFAULT_BODY = (
        "Hi {customer_name},\n\n"
        "I'm following up on the Chicago BiFold quote #{inquiry_number} we provided for {project_name}.\n\n"
        "To make it easy, just click the option below that best describes your current status. "
        "If your requirements, quantities, dimensions, or project schedule have changed, "
        "please let us know and we will be happy to update the quote.\n\n"
        "{response_options}\n\n"
        "Your feedback is very helpful to us, especially if you chose another supplier or contractor. "
        "If you are comfortable sharing the reason, it helps us improve our pricing, product quality, "
        "lead times, and service.\n\n"
        "Thank you for considering Chicago BiFold for your project. "
        "We appreciate the opportunity to work with you.\n\n"
        "Best regards,\n"
        "{sender_name}\n"
        "Chicago BiFold Team"
    )

DEFAULT_FOLLOWUP_TEMPLATE = {
    "kind": "quote_followup",
    "name": "Standard Quote Follow-up",
    "subject": "Your quote #{inquiry_number} for {project_name} is ready when you are",
    "body_text": (
        "Hi {customer_name},\n\n"
        "Thank you again for considering Chicago BiFold for {project_name}. "
        "Your quote #{inquiry_number} is ready whenever you are, and we would love to help you take the next step.\n\n"
        "Plans change, and that is perfectly fine. If your sizes, quantities, finishes or schedule have moved, "
        "we will gladly revise your quote so it fits your project. Just tell us where things stand:\n\n"
        "{response_options}\n\n"
        "If you chose another supplier or contractor, congratulations on moving ahead. "
        "A word on price, quality or lead time helps us do better, and you are always welcome back.\n\n"
        "Thank you for thinking of Chicago BiFold. We would be proud to be part of your project "
        "and look forward to earning your business.\n\n"
        "Warm regards,\n"
        "{sender_name}\n"
        "Chicago BiFold Team"
    ),
    "body_html": None,
    "is_default": 1,
}


def get_connection(db_path: Optional[str] = None) -> sqlite3.Connection:
    return email_store.get_connection(db_path)


def init_reminder_db(db_path: Optional[str] = None) -> None:
    """
    Initializes reminder tables and seeds defaults.
    Safe and idempotent on every startup.
    """
    # Ensure email_outbox migrations are executed first
    email_store.init_email_db(db_path)

    conn = get_connection(db_path)
    try:
        with conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sender_profiles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    label TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    from_address TEXT NOT NULL,
                    reply_to TEXT NOT NULL DEFAULT '',
                    smtp_host TEXT NOT NULL,
                    smtp_port INTEGER NOT NULL DEFAULT 587,
                    smtp_security TEXT NOT NULL DEFAULT 'starttls',
                    smtp_username TEXT NOT NULL DEFAULT '',
                    secret_key TEXT NOT NULL,
                    daily_cap INTEGER NOT NULL DEFAULT 0,
                    is_default INTEGER NOT NULL DEFAULT 0,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS message_templates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL DEFAULT 'quote_followup',
                    name TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    body_text TEXT NOT NULL,
                    body_html TEXT NULL,
                    is_default INTEGER NOT NULL DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS followup_series (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    inquiry_id INTEGER NOT NULL UNIQUE,
                    inquiry_number TEXT NOT NULL,
                    customer_id INTEGER NULL,
                    customer_name TEXT NOT NULL DEFAULT '',
                    recipient_email TEXT NOT NULL,
                    frequency TEXT NOT NULL DEFAULT 'bi-weekly',
                    sender_profile_id INTEGER NULL,
                    template_id INTEGER NULL,
                    max_count INTEGER NOT NULL DEFAULT 5,
                    sent_count INTEGER NOT NULL DEFAULT 0,
                    first_due TIMESTAMP NOT NULL,
                    next_due TIMESTAMP NULL,
                    last_sent_at TIMESTAMP NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    stop_reason TEXT NULL,
                    created_by TEXT NOT NULL DEFAULT 'admin',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE INDEX IF NOT EXISTS idx_followup_series_inq
                    ON followup_series (inquiry_id);

                CREATE INDEX IF NOT EXISTS idx_followup_series_status_due
                    ON followup_series (status, next_due);

                CREATE TABLE IF NOT EXISTS reminder_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    series_id INTEGER NULL,
                    inquiry_id INTEGER NULL,
                    inquiry_number TEXT NOT NULL DEFAULT '',
                    recipient_email TEXT NOT NULL,
                    sender_profile_id INTEGER NULL,
                    outbox_id INTEGER NULL,
                    due_at TIMESTAMP NULL,
                    dispatched_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    status TEXT NOT NULL DEFAULT 'queued',
                    error TEXT NULL,
                    notes TEXT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_reminder_log_series
                    ON reminder_log (series_id);

                CREATE INDEX IF NOT EXISTS idx_reminder_log_inq
                    ON reminder_log (inquiry_id);

                CREATE INDEX IF NOT EXISTS idx_reminder_log_status
                    ON reminder_log (status);

                CREATE TABLE IF NOT EXISTS reminder_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS do_not_contact (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT NOT NULL UNIQUE,
                    customer_id INTEGER NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    added_by TEXT NOT NULL DEFAULT 'admin',
                    added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE INDEX IF NOT EXISTS idx_dnc_email
                    ON do_not_contact (email);

                -- Follow-up schedules live in Access (see followup_access.py): these remember which rows still have
                -- to be written there, and keep a refresh from Access from marking its own writes as changes.
                CREATE TABLE IF NOT EXISTS followup_dirty (inquiry_id INTEGER PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS followup_sync_guard (active INTEGER NOT NULL DEFAULT 0);
                INSERT INTO followup_sync_guard (active) SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM followup_sync_guard);
                CREATE TABLE IF NOT EXISTS reminder_log_dirty (log_id INTEGER PRIMARY KEY);
                CREATE TRIGGER IF NOT EXISTS trg_reminder_log_ins AFTER INSERT ON reminder_log
                    WHEN (SELECT active FROM followup_sync_guard LIMIT 1) = 0
                    BEGIN INSERT OR REPLACE INTO reminder_log_dirty (log_id) VALUES (NEW.id); END;
                CREATE TRIGGER IF NOT EXISTS trg_reminder_log_upd AFTER UPDATE ON reminder_log
                    WHEN (SELECT active FROM followup_sync_guard LIMIT 1) = 0
                    BEGIN INSERT OR REPLACE INTO reminder_log_dirty (log_id) VALUES (NEW.id); END;
                CREATE TRIGGER IF NOT EXISTS trg_followup_series_ins AFTER INSERT ON followup_series
                    WHEN (SELECT active FROM followup_sync_guard LIMIT 1) = 0
                    BEGIN INSERT OR REPLACE INTO followup_dirty (inquiry_id) VALUES (NEW.inquiry_id); END;
                CREATE TRIGGER IF NOT EXISTS trg_followup_series_upd AFTER UPDATE ON followup_series
                    WHEN (SELECT active FROM followup_sync_guard LIMIT 1) = 0
                    BEGIN INSERT OR REPLACE INTO followup_dirty (inquiry_id) VALUES (NEW.inquiry_id); END;
                """
            )

            # Seed default settings
            for k, v in DEFAULT_REMINDER_SETTINGS.items():
                conn.execute(
                    "INSERT INTO reminder_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING",
                    (k, v),
                )

            # Seed default template if none exist
            count = conn.execute("SELECT COUNT(*) AS c FROM message_templates WHERE kind = 'quote_followup'").fetchone()["c"]
            if count == 0:
                conn.execute(
                    """
                    INSERT INTO message_templates (kind, name, subject, body_text, body_html, is_default)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        DEFAULT_FOLLOWUP_TEMPLATE["kind"],
                        DEFAULT_FOLLOWUP_TEMPLATE["name"],
                        DEFAULT_FOLLOWUP_TEMPLATE["subject"],
                        DEFAULT_FOLLOWUP_TEMPLATE["body_text"],
                        DEFAULT_FOLLOWUP_TEMPLATE["body_html"],
                        DEFAULT_FOLLOWUP_TEMPLATE["is_default"],
                    ),
                )

            # Upgrade the untouched original default text to the company's wording; edited ones stay.
            conn.execute(
                "UPDATE message_templates SET body_text = ? WHERE kind = 'quote_followup' "
                "AND body_text = ? AND body_html IS NULL",
                (DEFAULT_FOLLOWUP_TEMPLATE["body_text"], _LEGACY_DEFAULT_BODY),
            )
            # Same for the previous company wording: only a template nobody has edited moves on.
            conn.execute(
                "UPDATE message_templates SET body_text = ?, subject = CASE WHEN subject = ? THEN ? ELSE subject END "
                "WHERE kind = 'quote_followup' AND body_text = ? AND body_html IS NULL",
                (DEFAULT_FOLLOWUP_TEMPLATE["body_text"], _PREVIOUS_DEFAULT_SUBJECT,
                 DEFAULT_FOLLOWUP_TEMPLATE["subject"], _PREVIOUS_DEFAULT_BODY),
            )

            # Seed default sender profile if none exist
            p_count = conn.execute("SELECT COUNT(*) AS c FROM sender_profiles").fetchone()["c"]
            if p_count == 0:
                # Mirror system email settings or default configuration
                sys_host = email_store.get_setting("smtp_host", db_path=db_path) or config.EMAIL_SMTP_HOST
                sys_port = int(email_store.get_setting("smtp_port", db_path=db_path) or config.EMAIL_SMTP_PORT or 587)
                sys_tls = email_store.get_setting("smtp_tls", db_path=db_path)
                security_mode = "ssl" if sys_port == 465 else "starttls"
                sys_user = email_store.get_setting("smtp_user", db_path=db_path) or config.EMAIL_SMTP_USER or ""
                sys_from = email_store.get_setting("from_address", db_path=db_path) or config.EMAIL_FROM or "quotes@chicagobifold.com"
                sys_reply = email_store.get_setting("reply_to", db_path=db_path) or config.EMAIL_REPLY_TO or ""

                cur = conn.execute(
                    """
                    INSERT INTO sender_profiles (
                        label, display_name, from_address, reply_to, smtp_host, smtp_port,
                        smtp_security, smtp_username, secret_key, daily_cap, is_default, enabled
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1)
                    """,
                    (
                        "Primary Mailbox",
                        "Chicago BiFold",
                        sys_from,
                        sys_reply,
                        sys_host,
                        sys_port,
                        security_mode,
                        sys_user,
                        "smtp_password",  # shares system password by default
                        0,
                    ),
                )
                logger.info("Seeded initial default sender profile #%d", cur.lastrowid)

    finally:
        conn.close()

    from mailer.quote_response import init_response_table
    init_response_table(db_path)


# ─────────────────────────────────────────────────────────────
# Reminder Settings & Master Switch
# ─────────────────────────────────────────────────────────────

def get_reminder_setting(key: str, default: Optional[str] = None, db_path: Optional[str] = None) -> Optional[str]:
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT value FROM reminder_settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default
    finally:
        conn.close()


def set_reminder_setting(key: str, value: Any, db_path: Optional[str] = None) -> None:
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO reminder_settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, str(value)),
            )
    finally:
        conn.close()


def get_all_reminder_settings(db_path: Optional[str] = None) -> dict[str, str]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute("SELECT key, value FROM reminder_settings").fetchall()
        settings = dict(DEFAULT_REMINDER_SETTINGS)
        for r in rows:
            settings[r["key"]] = r["value"]
        return settings
    finally:
        conn.close()


def is_master_enabled(db_path: Optional[str] = None) -> bool:
    val = get_reminder_setting("master_enabled", default="1", db_path=db_path)
    return str(val).strip().lower() in ("1", "true", "yes", "on")


# ─────────────────────────────────────────────────────────────
# Sender Profiles
# ─────────────────────────────────────────────────────────────

def get_sender_profiles(enabled_only: bool = False, db_path: Optional[str] = None) -> list[dict]:
    conn = get_connection(db_path)
    try:
        sql = "SELECT * FROM sender_profiles"
        if enabled_only:
            sql += " WHERE enabled = 1"
        sql += " ORDER BY is_default DESC, id ASC"

        rows = conn.execute(sql).fetchall()
        profiles = []
        for r in rows:
            p = dict(r)
            sec_key = p["secret_key"]
            p["password_set"] = email_store.has_secret(sec_key, db_path=db_path)
            p["password_unreadable"] = email_store.secret_unreadable(sec_key, db_path=db_path)
            # Never expose secrets
            p.pop("secret_key", None)
            profiles.append(p)
        return profiles
    finally:
        conn.close()


def get_sender_profile(profile_id: int, db_path: Optional[str] = None) -> Optional[dict]:
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM sender_profiles WHERE id = ?", (profile_id,)).fetchone()
        if not row:
            return None
        p = dict(row)
        sec_key = p["secret_key"]
        p["password_set"] = email_store.has_secret(sec_key, db_path=db_path)
        p["password_unreadable"] = email_store.secret_unreadable(sec_key, db_path=db_path)
        p.pop("secret_key", None)
        return p
    finally:
        conn.close()


def get_default_sender_profile(db_path: Optional[str] = None) -> Optional[dict]:
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM sender_profiles WHERE is_default = 1 AND enabled = 1 LIMIT 1").fetchone()
        if not row:
            row = conn.execute("SELECT * FROM sender_profiles WHERE enabled = 1 ORDER BY id ASC LIMIT 1").fetchone()
        if not row:
            return None
        p = dict(row)
        sec_key = p["secret_key"]
        p["password_set"] = email_store.has_secret(sec_key, db_path=db_path)
        p["password_unreadable"] = email_store.secret_unreadable(sec_key, db_path=db_path)
        p.pop("secret_key", None)
        return p
    finally:
        conn.close()


def get_sender_profile_password(profile_id: int, db_path: Optional[str] = None) -> Optional[str]:
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT secret_key FROM sender_profiles WHERE id = ?", (profile_id,)).fetchone()
        if not row or not row["secret_key"]:
            return None
        return email_store.get_secret(row["secret_key"], db_path=db_path)
    finally:
        conn.close()


def save_sender_profile(
    data: dict[str, Any],
    password: Optional[str] = None,
    db_path: Optional[str] = None,
) -> int:
    """Creates or updates a sender profile. If password is provided, updates encrypted secret."""
    conn = get_connection(db_path)
    try:
        profile_id = data.get("id")
        label = sanitize_header(data.get("label", "Sender Mailbox")).strip()
        display_name = sanitize_header(data.get("display_name", "")).strip() or label
        from_address = sanitize_header(data.get("from_address", "")).strip()
        reply_to = sanitize_header(data.get("reply_to", "")).strip()
        smtp_host = sanitize_header(data.get("smtp_host", "localhost")).strip()
        smtp_port = int(data.get("smtp_port") or 587)
        smtp_security = str(data.get("smtp_security") or "starttls").strip().lower()
        if smtp_security not in ("starttls", "ssl", "none"):
            smtp_security = "starttls"
        smtp_username = sanitize_header(data.get("smtp_username", "")).strip()
        daily_cap = max(0, int(data.get("daily_cap") or 0))
        is_default = 1 if data.get("is_default") else 0
        enabled = 1 if data.get("enabled", True) else 0

        with conn:
            if is_default == 1:
                # Clear existing default flags
                conn.execute("UPDATE sender_profiles SET is_default = 0")

            if profile_id:
                existing = conn.execute("SELECT secret_key FROM sender_profiles WHERE id = ?", (profile_id,)).fetchone()
                secret_key = existing["secret_key"] if existing else f"sender_profile_{profile_id}_password"

                conn.execute(
                    """
                    UPDATE sender_profiles SET
                        label = ?, display_name = ?, from_address = ?, reply_to = ?,
                        smtp_host = ?, smtp_port = ?, smtp_security = ?, smtp_username = ?,
                        daily_cap = ?, is_default = ?, enabled = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (
                        label,
                        display_name,
                        from_address,
                        reply_to,
                        smtp_host,
                        smtp_port,
                        smtp_security,
                        smtp_username,
                        daily_cap,
                        is_default,
                        enabled,
                        profile_id,
                    ),
                )
            else:
                secret_key = f"sender_profile_temp_{datetime.datetime.now().timestamp()}"
                cur = conn.execute(
                    """
                    INSERT INTO sender_profiles (
                        label, display_name, from_address, reply_to, smtp_host, smtp_port,
                        smtp_security, smtp_username, secret_key, daily_cap, is_default, enabled
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        label,
                        display_name,
                        from_address,
                        reply_to,
                        smtp_host,
                        smtp_port,
                        smtp_security,
                        smtp_username,
                        secret_key,
                        daily_cap,
                        is_default,
                        enabled,
                    ),
                )
                profile_id = cur.lastrowid
                real_key = f"sender_profile_{profile_id}_password"
                conn.execute("UPDATE sender_profiles SET secret_key = ? WHERE id = ?", (real_key, profile_id))
                secret_key = real_key

        if password:
            email_store.set_secret(secret_key, password, db_path=db_path)

        return int(profile_id)
    finally:
        conn.close()


def delete_sender_profile(profile_id: int, db_path: Optional[str] = None) -> bool:
    conn = get_connection(db_path)
    try:
        with conn:
            row = conn.execute("SELECT is_default, secret_key FROM sender_profiles WHERE id = ?", (profile_id,)).fetchone()
            if not row:
                return False
            was_default = row["is_default"] == 1
            cur = conn.execute("DELETE FROM sender_profiles WHERE id = ?", (profile_id,))
            if was_default:
                # Promote another profile to default
                conn.execute(
                    """
                    UPDATE sender_profiles SET is_default = 1
                    WHERE id = (SELECT id FROM sender_profiles WHERE enabled = 1 ORDER BY id ASC LIMIT 1)
                    """
                )
            return cur.rowcount > 0
    finally:
        conn.close()


def set_default_sender_profile(profile_id: int, db_path: Optional[str] = None) -> bool:
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute("UPDATE sender_profiles SET is_default = 0")
            cur = conn.execute("UPDATE sender_profiles SET is_default = 1 WHERE id = ?", (profile_id,))
            return cur.rowcount > 0
    finally:
        conn.close()


# ─────────────────────────────────────────────────────────────
# Message Templates
# ─────────────────────────────────────────────────────────────

def get_templates(kind: Optional[str] = None, db_path: Optional[str] = None) -> list[dict]:
    conn = get_connection(db_path)
    try:
        sql = "SELECT * FROM message_templates"
        params = []
        if kind:
            sql += " WHERE kind = ?"
            params.append(kind)
        sql += " ORDER BY is_default DESC, id ASC"
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_template(template_id: int, db_path: Optional[str] = None) -> Optional[dict]:
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM message_templates WHERE id = ?", (template_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_default_template(kind: str = "quote_followup", db_path: Optional[str] = None) -> Optional[dict]:
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM message_templates WHERE kind = ? AND is_default = 1 LIMIT 1", (kind,)
        ).fetchone()
        if not row:
            row = conn.execute("SELECT * FROM message_templates WHERE kind = ? ORDER BY id ASC LIMIT 1", (kind,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def _write_template(data: dict[str, Any], db_path: Optional[str] = None) -> int:
    conn = get_connection(db_path)
    try:
        tid = data.get("id")
        kind = str(data.get("kind") or "quote_followup").strip()
        name = str(data.get("name") or "Template").strip()
        subject = sanitize_header(data.get("subject", "")).strip()
        body_text = str(data.get("body_text") or "").strip()
        body_html = data.get("body_html")
        is_default = 1 if data.get("is_default") else 0

        with conn:
            if is_default == 1:
                conn.execute("UPDATE message_templates SET is_default = 0 WHERE kind = ?", (kind,))

            if tid:
                conn.execute(
                    """
                    UPDATE message_templates SET
                        name = ?, subject = ?, body_text = ?, body_html = ?,
                        is_default = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (name, subject, body_text, body_html, is_default, tid),
                )
            else:
                cur = conn.execute(
                    """
                    INSERT INTO message_templates (kind, name, subject, body_text, body_html, is_default)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (kind, name, subject, body_text, body_html, is_default),
                )
                tid = cur.lastrowid
        return int(tid)
    finally:
        conn.close()


def _delete_template_row(template_id: int, db_path: Optional[str] = None) -> bool:
    conn = get_connection(db_path)
    try:
        with conn:
            cur = conn.execute("DELETE FROM message_templates WHERE id = ?", (template_id,))
            return cur.rowcount > 0
    finally:
        conn.close()


def save_template(data: dict[str, Any], db_path: Optional[str] = None) -> int:
    """Save a follow-up email template. Access is the record: the change is written there too (see email_access)."""
    tid = _write_template(data, db_path)
    if db_path is None:
        import email_access
        try:
            email_access.push_template(tid)
        except email_access.EmailConfigUnavailable:
            email_access.restore_after_failure()
            raise
    return tid


def delete_template(template_id: int, db_path: Optional[str] = None) -> bool:
    ok = _delete_template_row(template_id, db_path)
    if ok and db_path is None:
        import email_access
        try:
            email_access.push_template_delete(template_id)
        except email_access.EmailConfigUnavailable:
            email_access.restore_after_failure()
            raise
    return ok


def replace_templates_from_access(templates: list[dict], db_path: Optional[str] = None) -> None:
    """Make the Hub's copy of the templates equal to what Access holds, keeping Access's numbers."""
    conn = get_connection(db_path)
    try:
        with conn:
            ids = [int(t["id"]) for t in templates]
            conn.execute(f"DELETE FROM message_templates WHERE id NOT IN ({','.join('?' * len(ids))})", ids)
            for t in templates:
                conn.execute(
                    """
                    INSERT INTO message_templates (id, kind, name, subject, body_text, body_html, is_default)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET kind = excluded.kind, name = excluded.name, subject = excluded.subject,
                        body_text = excluded.body_text, body_html = excluded.body_html, is_default = excluded.is_default,
                        updated_at = CURRENT_TIMESTAMP
                    """,
                    (int(t["id"]), t["kind"], t["name"], t["subject"], t["body_text"], t["body_html"], 1 if t["is_default"] else 0),
                )
    finally:
        conn.close()


def render_template_tokens(text: str, context: dict[str, Any]) -> str:
    """
    Substitutes token placeholders in text with sanitized context values.
    Handles placeholders like {customer_name}, {inquiry_number}, {project_name}, etc.
    """
    if not text:
        return ""
    rendered = text
    for key, val in context.items():
        placeholder = f"{{{key}}}"
        clean_val = str(val or "").strip()
        rendered = rendered.replace(placeholder, clean_val)
    return rendered


# ─────────────────────────────────────────────────────────────
# Followup Series & Schedules
# ─────────────────────────────────────────────────────────────

def calculate_next_due(from_dt: datetime.datetime, frequency: str) -> datetime.datetime:
    """Computes next due datetime based on chosen frequency interval."""
    freq = (frequency or "weekly").strip().lower()
    if freq == "weekly":
        return from_dt + datetime.timedelta(days=7)
    elif freq == "bi-weekly":
        return from_dt + datetime.timedelta(days=14)
    elif freq == "monthly":
        return from_dt + datetime.timedelta(days=30)
    elif freq == "quarterly":
        return from_dt + datetime.timedelta(days=90)
    else:
        return from_dt + datetime.timedelta(days=7)


def _chicago_day(value: Any) -> datetime.date:
    if isinstance(value, str):
        value = datetime.datetime.strptime(value[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=datetime.timezone.utc)
    return get_chicago_now(value).date()


def _as_naive_utc(value: datetime.datetime) -> datetime.datetime:
    if value.tzinfo is not None:
        value = value.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return value


def next_due_after(
    current_due: datetime.datetime,
    frequency: str,
    now: datetime.datetime,
) -> datetime.datetime:
    """
    The first slot on the series' own rhythm that is strictly after `now`. After downtime or
    a long pause this skips every missed slot, so the customer gets one reminder, not a burst.
    """
    due = _as_naive_utc(current_due)
    limit = _as_naive_utc(now)
    for _ in range(2000):
        due = calculate_next_due(due, frequency)
        if due > limit:
            break
    return due.replace(tzinfo=datetime.timezone.utc) if current_due.tzinfo is not None else due


def parse_first_due(raw: Any, start_hour: int = 8) -> Optional[datetime.datetime]:
    """
    Turn what the dashboard (or a caller) sends into an aware UTC datetime, or None if blank.

      * "YYYY-MM-DD"            -> that day at `start_hour` Chicago time
      * naive date-time string  -> Chicago wall-clock time
      * string with Z / offset  -> converted to UTC
      * datetime                -> aware: converted to UTC; naive: already UTC (internal callers)

    Anything unreadable raises ValueError rather than silently becoming "now".
    """
    if raw is None:
        return None
    if isinstance(raw, datetime.datetime):
        if raw.tzinfo is None:
            return raw.replace(tzinfo=datetime.timezone.utc)
        return raw.astimezone(datetime.timezone.utc)

    text = str(raw).strip()
    if not text:
        return None
    try:
        if len(text) == 10:
            day = datetime.date.fromisoformat(text)
            return chicago_to_utc(datetime.datetime.combine(day, datetime.time(hour=start_hour)))
        parsed = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"Invalid reminder date: {text!r}. Use a date such as 2026-10-12.") from None
    if parsed.tzinfo is None:
        return chicago_to_utc(parsed)
    return parsed.astimezone(datetime.timezone.utc)


def default_first_due(
    frequency: str,
    now: datetime.datetime,
    start_hour: int = 8,
) -> datetime.datetime:
    """One interval after `now`, at the start of the sending window in Chicago (aware UTC)."""
    local_now = get_chicago_now(now)
    target_day = calculate_next_due(local_now, frequency).date()
    return chicago_to_utc(datetime.datetime.combine(target_day, datetime.time(hour=start_hour)))


def _window_start_hour(db_path: Optional[str] = None) -> int:
    raw = get_reminder_setting("window_start_hour", default="8", db_path=db_path)
    return int(raw) if raw and str(raw).isdigit() and 0 <= int(raw) <= 23 else 8


def get_followup_series(inquiry_id: int, db_path: Optional[str] = None) -> Optional[dict]:
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM followup_series WHERE inquiry_id = ?", (inquiry_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_reminder_states(inquiry_ids: list[int], db_path: Optional[str] = None) -> dict[int, str]:
    """inquiry_id -> 'on' (active) | 'paused'. A quote with no schedule, or a stopped one, is 'off' (absent)."""
    ids = [int(i) for i in inquiry_ids if i is not None]
    if not ids:
        return {}
    conn = get_connection(db_path)
    try:
        out: dict[int, str] = {}
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            for r in conn.execute(
                "SELECT inquiry_id, status FROM followup_series WHERE inquiry_id IN (%s)" % ",".join("?" * len(chunk)),
                chunk,
            ):
                out[int(r["inquiry_id"])] = "on" if r["status"] == "active" else "paused" if r["status"] == "paused" else "off"
        return out
    finally:
        conn.close()


def get_followup_series_by_ref(inquiry_ref: str, db_path: Optional[str] = None) -> Optional[dict]:
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM followup_series WHERE inquiry_number = ? OR inquiry_id = ?",
            (inquiry_ref, inquiry_ref),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def save_followup_series(
    inquiry_id: int,
    data: dict[str, Any],
    db_path: Optional[str] = None,
) -> dict:
    """
    Creates or updates the follow-up reminder schedule for a specific inquiry.
    Validates recipient email and checks Do Not Contact list.
    """
    conn = get_connection(db_path)
    try:
        inquiry_number = str(data.get("inquiry_number", "")).strip()
        customer_id = data.get("customer_id")
        customer_name = str(data.get("customer_name", "")).strip()
        from mailer.security import normalize_recipients
        raw_recipient = sanitize_header(data.get("recipient_email", "")).strip().lower()
        recipient_email = normalize_recipients(raw_recipient)           # one address, or several separated by commas

        if not recipient_email:
            raise ValueError(f"A valid customer recipient email address is required. Provided: {raw_recipient!r}")

        # Check Do Not Contact list
        if is_do_not_contact(recipient_email, customer_id=customer_id, db_path=db_path):
            raise ValueError(f"Cannot enable reminders: {recipient_email} is flagged on the Do Not Contact list.")

        frequency = str(data.get("frequency") or "bi-weekly").strip().lower()
        if frequency not in ("weekly", "bi-weekly", "monthly", "quarterly"):
            frequency = "bi-weekly"

        sender_profile_id = data.get("sender_profile_id")
        template_id = data.get("template_id")
        max_count = max(0, int(data.get("max_count") if data.get("max_count") is not None else 5))
        created_by = str(data.get("created_by") or "admin").strip()

        # First reminder: what the admin chose, else one interval from now at the start of the
        # sending window. Stored as UTC; chosen dates are read as Chicago time.
        start_hour = _window_start_hour(db_path=db_path)
        chosen_due = parse_first_due(data.get("first_due"), start_hour=start_hour)
        first_due = chosen_due or default_first_due(
            frequency, datetime.datetime.now(datetime.timezone.utc), start_hour=start_hour
        )
        first_due_str = first_due.strftime("%Y-%m-%d %H:%M:%S")

        with conn:
            existing = conn.execute("SELECT * FROM followup_series WHERE inquiry_id = ?", (inquiry_id,)).fetchone()
            if existing:
                cur_status = existing["status"]
                next_due = existing["next_due"]
                # If series was stopped or paused and is being re-saved, activate it
                new_status = "active" if data.get("enabled", True) else "paused"
                if new_status == "active":
                    if not next_due or cur_status in ("stopped", "paused"):
                        next_due = first_due_str
                    elif chosen_due is not None and _chicago_day(chosen_due) != _chicago_day(next_due):
                        next_due = first_due_str  # the admin moved the date; an echoed date keeps the time

                conn.execute(
                    """
                    UPDATE followup_series SET
                        recipient_email = ?, frequency = ?, sender_profile_id = ?, template_id = ?,
                        max_count = ?, next_due = ?, status = ?, stop_reason = NULL,
                        customer_name = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE inquiry_id = ?
                    """,
                    (
                        recipient_email,
                        frequency,
                        sender_profile_id,
                        template_id,
                        max_count,
                        next_due,
                        new_status,
                        customer_name,
                        inquiry_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO followup_series (
                        inquiry_id, inquiry_number, customer_id, customer_name, recipient_email,
                        frequency, sender_profile_id, template_id, max_count, sent_count,
                        first_due, next_due, status, created_by
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, 'active', ?)
                    """,
                    (
                        inquiry_id,
                        inquiry_number,
                        customer_id,
                        customer_name,
                        recipient_email,
                        frequency,
                        sender_profile_id,
                        template_id,
                        max_count,
                        first_due_str,
                        first_due_str,
                        created_by,
                    ),
                )

        return get_followup_series(inquiry_id, db_path=db_path) or {}
    finally:
        conn.close()


def set_series_note(series_id: int, note: Optional[str], db_path: Optional[str] = None) -> None:
    """Set the visible note on a series without changing its status. No write if unchanged."""
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                "UPDATE followup_series SET stop_reason = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ? AND COALESCE(stop_reason, '') != COALESCE(?, '')",
                (note, series_id, note),
            )
    finally:
        conn.close()


def pause_followup_series(inquiry_ref: str, reason: str = "Paused by admin", db_path: Optional[str] = None) -> dict:
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                """
                UPDATE followup_series SET
                    status = 'paused', stop_reason = ?, updated_at = CURRENT_TIMESTAMP
                WHERE (inquiry_number = ? OR inquiry_id = ?) AND status = 'active'
                """,
                (reason, inquiry_ref, inquiry_ref),
            )
        return get_followup_series_by_ref(inquiry_ref, db_path=db_path) or {}
    finally:
        conn.close()


def resume_followup_series(inquiry_ref: str, db_path: Optional[str] = None) -> dict:
    conn = get_connection(db_path)
    try:
        now_str = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        with conn:
            # Check if current next_due is in the past; if so, schedule immediately for now
            row = conn.execute(
                "SELECT next_due FROM followup_series WHERE inquiry_number = ? OR inquiry_id = ?",
                (inquiry_ref, inquiry_ref),
            ).fetchone()
            next_due = now_str
            if row and row["next_due"] and row["next_due"] > now_str:
                next_due = row["next_due"]

            conn.execute(
                """
                UPDATE followup_series SET
                    status = 'active', stop_reason = NULL, next_due = ?, updated_at = CURRENT_TIMESTAMP
                WHERE (inquiry_number = ? OR inquiry_id = ?)
                """,
                (next_due, inquiry_ref, inquiry_ref),
            )
        return get_followup_series_by_ref(inquiry_ref, db_path=db_path) or {}
    finally:
        conn.close()


def active_series_by_address(exclude_inquiry_ids: Optional[set] = None, db_path: Optional[str] = None) -> dict[str, str]:
    """Every customer e-mail address that already has an ACTIVE reminder schedule -> the number of the quote that owns it
    (schedules of the excluded inquiry ids are not counted: they are the ones being changed)."""
    from mailer.security import parse_recipients
    skip = {int(i) for i in (exclude_inquiry_ids or set())}
    conn = get_connection(db_path)
    try:
        rows = conn.execute("SELECT inquiry_id, inquiry_number, recipient_email FROM followup_series WHERE status = 'active'").fetchall()
    finally:
        conn.close()
    out: dict[str, str] = {}
    for r in rows:
        if int(r["inquiry_id"]) in skip:
            continue
        for addr in parse_recipients(r["recipient_email"] or ""):
            out.setdefault(addr, str(r["inquiry_number"]))
    return out


def set_series_template(inquiry_ref: str, template_id: Optional[int], db_path: Optional[str] = None) -> dict:
    """Switch a quote's reminder schedule to another message template (None = the default one). Nothing else changes."""
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                "UPDATE followup_series SET template_id = ?, updated_at = CURRENT_TIMESTAMP WHERE inquiry_number = ? OR inquiry_id = ?",
                (template_id, inquiry_ref, inquiry_ref),
            )
        return get_followup_series_by_ref(inquiry_ref, db_path=db_path) or {}
    finally:
        conn.close()


def stop_followup_series(inquiry_ref: str, reason: str = "Stopped by admin", db_path: Optional[str] = None) -> dict:
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                """
                UPDATE followup_series SET
                    status = 'stopped', stop_reason = ?, next_due = NULL, updated_at = CURRENT_TIMESTAMP
                WHERE inquiry_number = ? OR inquiry_id = ?
                """,
                (reason, inquiry_ref, inquiry_ref),
            )
        return get_followup_series_by_ref(inquiry_ref, db_path=db_path) or {}
    finally:
        conn.close()


# ─────────────────────────────────────────────────────────────
# Reminder Logs & Summary
# ─────────────────────────────────────────────────────────────

def record_reminder_log(
    series_id: Optional[int],
    inquiry_id: Optional[int],
    inquiry_number: str,
    recipient_email: str,
    sender_profile_id: Optional[int],
    outbox_id: Optional[int],
    due_at: Optional[str],
    status: str = "queued",
    error: Optional[str] = None,
    notes: Optional[str] = None,
    db_path: Optional[str] = None,
) -> int:
    conn = get_connection(db_path)
    try:
        with conn:
            cur = conn.execute(
                """
                INSERT INTO reminder_log (
                    series_id, inquiry_id, inquiry_number, recipient_email,
                    sender_profile_id, outbox_id, due_at, status, error, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    series_id,
                    inquiry_id,
                    inquiry_number,
                    recipient_email,
                    sender_profile_id,
                    outbox_id,
                    due_at,
                    status,
                    error,
                    notes,
                ),
            )
            return cur.lastrowid
    finally:
        conn.close()


def get_reminder_logs(
    inquiry_id: Optional[int] = None,
    limit: int = 50,
    db_path: Optional[str] = None,
) -> list[dict]:
    conn = get_connection(db_path)
    try:
        sql = """
            SELECT l.*, p.label AS sender_label
            FROM reminder_log l
            LEFT JOIN sender_profiles p ON l.sender_profile_id = p.id
        """
        params: list[Any] = []
        if inquiry_id is not None:
            sql += " WHERE l.inquiry_id = ?"
            params.append(inquiry_id)
        sql += " ORDER BY l.id DESC"
        if limit and limit > 0:
            sql += " LIMIT ?"
            params.append(limit)

        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_reminder_summary(db_path: Optional[str] = None) -> dict[str, Any]:
    """Returns KPIs, master toggle status, and upcoming queue items."""
    conn = get_connection(db_path)
    try:
        master_on = is_master_enabled(db_path=db_path)

        # Series counts by status
        counts = {"active": 0, "paused": 0, "stopped": 0, "completed": 0, "total": 0}
        for r in conn.execute("SELECT status, count(*) AS c FROM followup_series GROUP BY status").fetchall():
            st = r["status"]
            if st in counts:
                counts[st] = r["c"]
            counts["total"] += r["c"]

        # Sent today count
        sent_today = conn.execute(
            """
            SELECT count(*) AS c FROM reminder_log
            WHERE status = 'sent' AND date(dispatched_at) = date('now')
            """
        ).fetchone()["c"]

        # Failed logs count
        failed_count = conn.execute(
            "SELECT count(*) AS c FROM reminder_log WHERE status = 'failed'"
        ).fetchone()["c"]

        # Due soon (active with next_due within 7 days)
        due_soon_count = conn.execute(
            """
            SELECT count(*) AS c FROM followup_series
            WHERE status = 'active'
              AND next_due IS NOT NULL
              AND next_due <= datetime('now', '+7 days')
            """
        ).fetchone()["c"]

        # Top upcoming due items
        due_items = conn.execute(
            """
            SELECT s.*, p.label AS sender_label
            FROM followup_series s
            LEFT JOIN sender_profiles p ON s.sender_profile_id = p.id
            WHERE s.status = 'active' AND s.next_due IS NOT NULL
            ORDER BY s.next_due ASC
            LIMIT 20
            """
        ).fetchall()

        # Recent logs
        recent_logs = conn.execute(
            """
            SELECT l.*, p.label AS sender_label
            FROM reminder_log l
            LEFT JOIN sender_profiles p ON l.sender_profile_id = p.id
            ORDER BY l.id DESC
            LIMIT 15
            """
        ).fetchall()

        return {
            "master_enabled": master_on,
            "kpis": {
                "active_series": counts["active"],
                "paused_series": counts["paused"],
                "stopped_series": counts["stopped"] + counts["completed"],
                "due_soon": due_soon_count,
                "sent_today": sent_today,
                "failed_count": failed_count,
            },
            "due_soon_items": [dict(r) for r in due_items],
            "recent_logs": [dict(r) for r in recent_logs],
        }
    finally:
        conn.close()


# ─────────────────────────────────────────────────────────────
# Do Not Contact
# ─────────────────────────────────────────────────────────────

def allowed_recipients(emails, customer_id: Optional[int] = None, db_path: Optional[str] = None) -> list[str]:
    """
    The addresses (one, or several separated by commas) that may be emailed: valid ones that are not on the Do Not Contact list.
    A customer flagged as a whole has none.
    """
    from mailer.security import parse_recipients
    wanted = parse_recipients(emails)
    if not wanted:
        return []
    conn = get_connection(db_path)
    try:
        if customer_id and conn.execute("SELECT 1 FROM do_not_contact WHERE customer_id = ?", (customer_id,)).fetchone():
            return []
        blocked = {r["email"].strip().lower() for r in conn.execute(
            "SELECT email FROM do_not_contact WHERE email IS NOT NULL AND email != ''").fetchall()}
        return [e for e in wanted if e not in blocked]
    finally:
        conn.close()


def is_do_not_contact(email: str, customer_id: Optional[int] = None, db_path: Optional[str] = None) -> bool:
    """
    True when nobody at this address (or these addresses, separated by commas) may be emailed. With several addresses
    only the ones on the list are left out, so it is True only when every one of them is blocked.
    """
    from mailer.security import parse_recipients
    if not sanitize_header(email or "").strip():
        return False
    if not parse_recipients(email):
        return False
    return not allowed_recipients(email, customer_id=customer_id, db_path=db_path)


def get_do_not_contact_list(db_path: Optional[str] = None) -> list[dict]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute("SELECT * FROM do_not_contact ORDER BY id DESC").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def add_do_not_contact(
    email: str,
    customer_id: Optional[int] = None,
    reason: str = "",
    added_by: str = "admin",
    db_path: Optional[str] = None,
) -> dict:
    clean = sanitize_header(email).strip().lower()
    if not is_valid_email(clean):
        raise ValueError(f"Invalid email: {clean!r}")
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO do_not_contact (email, customer_id, reason, added_by)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(email) DO UPDATE SET
                    reason = excluded.reason,
                    customer_id = coalesce(excluded.customer_id, do_not_contact.customer_id)
                """,
                (clean, customer_id, reason, added_by),
            )
            # Also stop any active follow-up series for this email
            conn.execute(
                """
                UPDATE followup_series SET
                    status = 'stopped', stop_reason = 'Email added to Do Not Contact list',
                    next_due = NULL, updated_at = CURRENT_TIMESTAMP
                WHERE lower(recipient_email) = ? AND status = 'active'
                """,
                (clean,),
            )
        return {"email": clean, "customer_id": customer_id, "reason": reason}
    finally:
        conn.close()


def remove_do_not_contact(email: str, db_path: Optional[str] = None) -> bool:
    clean = sanitize_header(email).strip().lower()
    conn = get_connection(db_path)
    try:
        with conn:
            cur = conn.execute("DELETE FROM do_not_contact WHERE lower(email) = ?", (clean,))
            return cur.rowcount > 0
    finally:
        conn.close()


# ── Access is the record for the schedules and settings (followup_access.py) ──

def flushing(fn):
    """Run fn, then write any schedule it changed to Access (never raises: unwritten rows are retried on the next refresh)."""
    import functools

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        result = fn(*args, **kwargs)
        if kwargs.get("db_path") is None:
            try:
                import followup_access
                followup_access.flush()
            except Exception:  # noqa: BLE001
                logger.warning("could not write follow-up schedules to Access just now", exc_info=True)
        return result
    return wrapper


for _name in ("save_followup_series", "pause_followup_series", "resume_followup_series", "stop_followup_series",
              "set_series_note", "add_do_not_contact"):
    globals()[_name] = flushing(globals()[_name])

_write_reminder_setting = set_reminder_setting


def set_reminder_setting(key: str, value: Any, db_path: Optional[str] = None) -> None:
    """Save a reminder setting. Access is the record: the change is written there too (raises if that fails)."""
    _write_reminder_setting(key, value, db_path=db_path)
    if db_path is None:
        import followup_access
        from email_access import EmailConfigUnavailable
        try:
            followup_access.push_setting(key, str(value))
        except EmailConfigUnavailable:
            followup_access.sync_cache()
            raise


# ── Mailboxes: Access is the record (email_access.py); passwords stay encrypted in the Hub ──

def replace_mailboxes_from_access(rows: list[dict], db_path: Optional[str] = None) -> None:
    """Make the Hub's copy of the mailboxes equal to what Access holds. A mailbox added in Access has no password until one is set here."""
    conn = get_connection(db_path)
    try:
        with conn:
            ids = [int(r["id"]) for r in rows]
            for stale in conn.execute(f"SELECT id FROM sender_profiles WHERE id NOT IN ({','.join('?' * len(ids))})", ids).fetchall():
                conn.execute("DELETE FROM sender_profiles WHERE id = ?", (stale["id"],))
            for r in rows:
                have = conn.execute("SELECT 1 FROM sender_profiles WHERE id = ?", (r["id"],)).fetchone()
                vals = (r["label"], r["display_name"] or r["label"], r["from_address"], r["reply_to"], r["smtp_host"], r["smtp_port"],
                        r["smtp_security"] if r["smtp_security"] in ("starttls", "ssl", "none") else "starttls", r["smtp_username"],
                        r["daily_cap"], 1 if r["is_default"] else 0, 1 if r["enabled"] else 0)
                if have:
                    conn.execute("UPDATE sender_profiles SET label = ?, display_name = ?, from_address = ?, reply_to = ?, smtp_host = ?, "
                                 "smtp_port = ?, smtp_security = ?, smtp_username = ?, daily_cap = ?, is_default = ?, enabled = ? WHERE id = ?",
                                 (*vals, r["id"]))
                else:
                    conn.execute("INSERT INTO sender_profiles (id, label, display_name, from_address, reply_to, smtp_host, smtp_port, "
                                 "smtp_security, smtp_username, daily_cap, is_default, enabled, secret_key) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                 (r["id"], *vals, f"sender_profile_{r['id']}_password"))
    finally:
        conn.close()


def _mailbox_write_through(fn):
    import functools

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        result = fn(*args, **kwargs)
        if kwargs.get("db_path") is None:
            import email_access
            try:
                email_access.push_mailboxes()
            except email_access.EmailConfigUnavailable:
                email_access.restore_after_failure()
                raise
        return result
    return wrapper


for _name in ("save_sender_profile", "delete_sender_profile", "set_default_sender_profile"):
    globals()[_name] = _mailbox_write_through(globals()[_name])
