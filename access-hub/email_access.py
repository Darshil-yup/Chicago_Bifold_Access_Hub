"""
Alert rules and follow-up email templates live in Access, not in the Hub.

Access holds the alert rules (T_Email_AlertRules: who is told about what) and the follow-up email templates
(T_Email_Templates: subject and wording). The Hub keeps a copy in its own small tables only so it can read them
quickly while sending; every edit made on the Email page is written to Access first, and every refresh reads Access
back, so a change made in Access shows up in the Hub within a minute. Mailbox passwords and the outbox are not here:
passwords must not sit in a database anyone can open, and the outbox is the Hub's working queue.

The first time the Hub finds the two tables empty it copies what it already has up to Access, so the rules and
templates in use today are the starting rows - nothing is replaced by defaults.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Optional

import config

logger = logging.getLogger("hub.email_access")

RULES_TABLE = "T_Email_AlertRules"
TEMPLATES_TABLE = "T_Email_Templates"
MAILBOXES_TABLE = "T_Email_Mailboxes"
SETTINGS_TABLE = "T_Email_Settings"
HUB_TABLE = "T_Hub_Settings"
SECRETS_TABLE = "T_Email_Secrets"
# The addresses the Hub puts in the links in its emails and on QR codes.
HUB_KEYS = ("public_app_url", "admin_link_url", "followup_public_url", "hours_display",
            "admin_url_local", "admin_url_tailscale", "admin_url_mode",
            "ts_lock_max_failures", "ts_lock_minutes", "ts_admin_password_hash")
# The email_settings the Email page edits. Anything else in that table is the Hub's own working state and stays out.
CONFIG_KEYS = ("enabled", "provider", "smtp_host", "smtp_port", "smtp_tls", "smtp_user", "from_address", "reply_to", "dev_redirect", "company_holidays")
MAILBOX_FIELDS = ("id", "label", "display_name", "from_address", "reply_to", "smtp_host", "smtp_port", "smtp_security",
                  "smtp_username", "daily_cap", "is_default", "enabled")


class EmailConfigUnavailable(RuntimeError):
    """Access cannot be reached, is read-only for the Hub, or does not have the email tables yet."""


def _flag(v: Any) -> int:
    return 1 if v in (True, 1, "1", "true", "True") else 0


class AccessBackend:
    """The real thing: pyodbc against the company database."""

    def _conn(self):
        from access_bridge_test import get_connection
        try:
            return get_connection()
        except Exception as e:  # noqa: BLE001
            raise EmailConfigUnavailable(f"Access is not reachable: {e}") from e

    def read(self) -> dict:
        conn = self._conn()
        try:
            cur = conn.cursor()
            try:
                rules = [{"event": r[0], "enabled": _flag(r[1]), "recipients": r[2] or "", "view_only_recipients": r[3] or "",
                          "mode": r[4] or "instant", "description": r[5] or ""}
                         for r in cur.execute("SELECT EventName, Enabled, Recipients, ViewOnlyRecipients, SendMode, Description "
                                              f"FROM {RULES_TABLE}").fetchall()]
                templates = [{"id": int(r[0]), "kind": r[1] or "quote_followup", "name": r[2] or "", "subject": r[3] or "",
                              "body_text": r[4] or "", "body_html": r[5] or None, "is_default": _flag(r[6])}
                             for r in cur.execute("SELECT ID, TemplateKind, TemplateName, Subject, BodyText, BodyHtml, IsDefault "
                                                  f"FROM {TEMPLATES_TABLE}").fetchall()]
            except Exception as e:  # noqa: BLE001 - the Database Changes tool has not been run on this database
                raise EmailConfigUnavailable(f"The email tables are not in this Access database yet: {e}") from e
            return {"rules": rules, "templates": templates}
        finally:
            conn.close()

    def read_config(self) -> dict:
        conn = self._conn()
        try:
            cur = conn.cursor()
            try:
                mailboxes = [{"id": int(r[0]), "label": r[1] or "", "display_name": r[2] or "", "from_address": r[3] or "",
                              "reply_to": r[4] or "", "smtp_host": r[5] or "", "smtp_port": int(r[6] or 587),
                              "smtp_security": (r[7] or "starttls").strip().lower(), "smtp_username": r[8] or "",
                              "daily_cap": int(r[9] or 0), "is_default": _flag(r[10]), "enabled": _flag(r[11])}
                             for r in cur.execute("SELECT ID, Label, DisplayName, FromAddress, ReplyTo, SmtpHost, SmtpPort, SmtpSecurity, "
                                                  f"SmtpUsername, DailyCap, IsDefault, Enabled FROM {MAILBOXES_TABLE}").fetchall()]
                settings = {str(r[0]): r[1] or "" for r in cur.execute(
                    f"SELECT SettingName, SettingValue FROM {SETTINGS_TABLE}").fetchall()}
            except Exception as e:  # noqa: BLE001 - the Database Changes tool has not been run on this database
                raise EmailConfigUnavailable(f"The mailbox tables are not in this Access database yet: {e}") from e
            return {"mailboxes": mailboxes, "settings": settings}
        finally:
            conn.close()

    def upsert_mailbox(self, m: dict) -> None:
        conn = self._conn()
        try:
            cur = conn.cursor()
            now = datetime.now().replace(microsecond=0)
            vals = ((m.get("label") or "")[:120], (m.get("display_name") or "")[:120], (m.get("from_address") or "")[:255],
                    (m.get("reply_to") or "")[:255], (m.get("smtp_host") or "")[:255], int(m.get("smtp_port") or 587),
                    m.get("smtp_security") or "starttls", (m.get("smtp_username") or "")[:255], int(m.get("daily_cap") or 0),
                    _flag(m.get("is_default")), _flag(m.get("enabled")), _flag(m.get("password_set")))
            if cur.execute(f"SELECT ID FROM {MAILBOXES_TABLE} WHERE ID = ?", (int(m["id"]),)).fetchone():
                cur.execute(f"UPDATE {MAILBOXES_TABLE} SET Label = ?, DisplayName = ?, FromAddress = ?, ReplyTo = ?, SmtpHost = ?, "
                            "SmtpPort = ?, SmtpSecurity = ?, SmtpUsername = ?, DailyCap = ?, IsDefault = ?, Enabled = ?, PasswordSet = ?, "
                            "DateModified = ?, ModifiedBy = ? WHERE ID = ?", (*vals, now, "Hub", int(m["id"])))
            else:
                cur.execute(f"INSERT INTO {MAILBOXES_TABLE} (ID, Label, DisplayName, FromAddress, ReplyTo, SmtpHost, SmtpPort, SmtpSecurity, "
                            "SmtpUsername, DailyCap, IsDefault, Enabled, PasswordSet, DateCreated, CreatedBy) "
                            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (int(m["id"]), *vals, now, "Hub"))
            conn.commit()
        finally:
            conn.close()

    def delete_mailbox(self, mailbox_id: int) -> None:
        conn = self._conn()
        try:
            conn.cursor().execute(f"DELETE FROM {MAILBOXES_TABLE} WHERE ID = ?", (int(mailbox_id),))
            conn.commit()
        finally:
            conn.close()

    def upsert_setting(self, name: str, value: str) -> None:
        conn = self._conn()
        try:
            cur = conn.cursor()
            now = datetime.now().replace(microsecond=0)
            row = cur.execute(f"SELECT ID FROM {SETTINGS_TABLE} WHERE SettingName = ?", (name,)).fetchone()
            if row:
                cur.execute(f"UPDATE {SETTINGS_TABLE} SET SettingValue = ?, DateModified = ?, ModifiedBy = ? WHERE ID = ?",
                            (str(value)[:255], now, "Hub", int(row[0])))
            else:
                cur.execute(f"INSERT INTO {SETTINGS_TABLE} (SettingName, SettingValue, DateCreated, CreatedBy) VALUES (?,?,?,?)",
                            (name[:60], str(value)[:255], now, "Hub"))
            conn.commit()
        finally:
            conn.close()

    def read_secrets(self) -> dict:
        conn = self._conn()
        try:
            try:
                return {str(r[0]): r[1] or "" for r in conn.cursor().execute(
                    f"SELECT SecretKey, SecretValue FROM {SECRETS_TABLE}").fetchall()}
            except Exception as e:  # noqa: BLE001
                raise EmailConfigUnavailable(f"The mailbox passwords table is not in this Access database yet: {e}") from e
        finally:
            conn.close()

    def upsert_secret(self, key: str, encrypted: str) -> None:
        conn = self._conn()
        try:
            cur = conn.cursor()
            now = datetime.now().replace(microsecond=0)
            row = cur.execute(f"SELECT ID FROM {SECRETS_TABLE} WHERE SecretKey = ?", (key,)).fetchone()
            if row:
                cur.execute(f"UPDATE {SECRETS_TABLE} SET SecretValue = ?, DateModified = ?, ModifiedBy = ? WHERE ID = ?",
                            (encrypted, now, "Hub", int(row[0])))
            else:
                cur.execute(f"INSERT INTO {SECRETS_TABLE} (SecretKey, SecretValue, DateCreated, CreatedBy) VALUES (?,?,?,?)",
                            (key[:100], encrypted, now, "Hub"))
            conn.commit()
        finally:
            conn.close()

    def read_hub(self) -> dict:
        conn = self._conn()
        try:
            try:
                return {str(r[0]): r[1] or "" for r in conn.cursor().execute(
                    f"SELECT SettingName, SettingValue FROM {HUB_TABLE}").fetchall()}
            except Exception as e:  # noqa: BLE001
                raise EmailConfigUnavailable(f"The Hub settings table is not in this Access database yet: {e}") from e
        finally:
            conn.close()

    def upsert_hub(self, name: str, value: str) -> None:
        conn = self._conn()
        try:
            cur = conn.cursor()
            now = datetime.now().replace(microsecond=0)
            row = cur.execute(f"SELECT ID FROM {HUB_TABLE} WHERE SettingName = ?", (name,)).fetchone()
            if row:
                cur.execute(f"UPDATE {HUB_TABLE} SET SettingValue = ?, DateModified = ?, ModifiedBy = ? WHERE ID = ?",
                            (str(value)[:255], now, "Hub", int(row[0])))
            else:
                cur.execute(f"INSERT INTO {HUB_TABLE} (SettingName, SettingValue, DateCreated, CreatedBy) VALUES (?,?,?,?)",
                            (name[:60], str(value)[:255], now, "Hub"))
            conn.commit()
        finally:
            conn.close()

    def upsert_rule(self, rule: dict) -> None:
        conn = self._conn()
        try:
            cur = conn.cursor()
            now = datetime.now().replace(microsecond=0)
            vals = (_flag(rule.get("enabled")), rule.get("recipients") or "", rule.get("view_only_recipients") or "",
                    rule.get("mode") or "instant", (rule.get("description") or "")[:255])
            row = cur.execute(f"SELECT ID FROM {RULES_TABLE} WHERE EventName = ?", (rule["event"],)).fetchone()
            if row:
                cur.execute(f"UPDATE {RULES_TABLE} SET Enabled = ?, Recipients = ?, ViewOnlyRecipients = ?, SendMode = ?, "
                            "Description = ?, DateModified = ?, ModifiedBy = ? WHERE ID = ?", (*vals, now, "Hub", int(row[0])))
            else:
                cur.execute(f"INSERT INTO {RULES_TABLE} (EventName, Enabled, Recipients, ViewOnlyRecipients, SendMode, "
                            "Description, DateCreated, CreatedBy) VALUES (?,?,?,?,?,?,?,?)", (rule["event"], *vals, now, "Hub"))
            conn.commit()
        finally:
            conn.close()

    def upsert_template(self, t: dict) -> None:
        conn = self._conn()
        try:
            cur = conn.cursor()
            now = datetime.now().replace(microsecond=0)
            vals = (t.get("kind") or "quote_followup", (t.get("name") or "Template")[:120], (t.get("subject") or "")[:255],
                    t.get("body_text") or "", t.get("body_html") or None, _flag(t.get("is_default")))
            if vals[5]:      # only one default per kind
                cur.execute(f"UPDATE {TEMPLATES_TABLE} SET IsDefault = 0 WHERE TemplateKind = ? AND ID <> ?", (vals[0], int(t["id"])))
            row = cur.execute(f"SELECT ID FROM {TEMPLATES_TABLE} WHERE ID = ?", (int(t["id"]),)).fetchone()
            if row:
                cur.execute(f"UPDATE {TEMPLATES_TABLE} SET TemplateKind = ?, TemplateName = ?, Subject = ?, BodyText = ?, BodyHtml = ?, "
                            "IsDefault = ?, DateModified = ?, ModifiedBy = ? WHERE ID = ?", (*vals, now, "Hub", int(t["id"])))
            else:     # the Hub numbers its own templates; Access keeps the same number
                cur.execute(f"INSERT INTO {TEMPLATES_TABLE} (ID, TemplateKind, TemplateName, Subject, BodyText, BodyHtml, IsDefault, "
                            "DateCreated, CreatedBy) VALUES (?,?,?,?,?,?,?,?,?)", (int(t["id"]), *vals, now, "Hub"))
            conn.commit()
        finally:
            conn.close()

    def delete_template(self, template_id: int) -> None:
        conn = self._conn()
        try:
            conn.cursor().execute(f"DELETE FROM {TEMPLATES_TABLE} WHERE ID = ?", (int(template_id),))
            conn.commit()
        finally:
            conn.close()


class MemoryBackend:
    """The same interface held in memory, for tests."""

    def __init__(self, rules=None, templates=None):
        self.rules = [dict(r) for r in (rules or [])]
        self.templates = [dict(t) for t in (templates or [])]
        self.mailboxes = []
        self.settings = {}
        self.no_config_table = False
        self.hub = {}
        self.secrets = {}
        self.no_secrets_table = False
        self.no_hub_table = False

    def read(self) -> dict:
        return {"rules": [dict(r) for r in self.rules], "templates": [dict(t) for t in self.templates]}

    def read_config(self) -> dict:
        if self.no_config_table:
            raise EmailConfigUnavailable("no mailbox tables")
        return {"mailboxes": [dict(m) for m in self.mailboxes], "settings": dict(self.settings)}

    def upsert_mailbox(self, m: dict) -> None:
        for o in self.mailboxes:
            if o["id"] == m["id"]:
                o.update(m)
                return
        self.mailboxes.append(dict(m))

    def delete_mailbox(self, mailbox_id: int) -> None:
        self.mailboxes = [m for m in self.mailboxes if m["id"] != int(mailbox_id)]

    def upsert_setting(self, name: str, value: str) -> None:
        self.settings[name] = str(value)

    def read_secrets(self) -> dict:
        if self.no_secrets_table:
            raise EmailConfigUnavailable("no passwords table")
        return dict(self.secrets)

    def upsert_secret(self, key: str, encrypted: str) -> None:
        self.secrets[key] = encrypted

    def read_hub(self) -> dict:
        if self.no_hub_table:
            raise EmailConfigUnavailable("no hub settings table")
        return dict(self.hub)

    def upsert_hub(self, name: str, value: str) -> None:
        self.hub[name] = str(value)

    def upsert_rule(self, rule: dict) -> None:
        for r in self.rules:
            if r["event"] == rule["event"]:
                r.update(rule)
                return
        self.rules.append(dict(rule))

    def upsert_template(self, t: dict) -> None:
        if t.get("is_default"):
            for o in self.templates:
                if o["kind"] == t["kind"] and o["id"] != t["id"]:
                    o["is_default"] = 0
        for o in self.templates:
            if o["id"] == t["id"]:
                o.update(t)
                return
        self.templates.append(dict(t))

    def delete_template(self, template_id: int) -> None:
        self.templates = [t for t in self.templates if t["id"] != int(template_id)]


_override = None


def set_backend(backend) -> None:
    """Tests (and nothing else) swap the Access layer."""
    global _override
    _override = backend


def get_backend(for_write: bool = False):
    """
    The Access layer, or None when the Hub's own copy is the record: no Access database configured, or this Hub is not
    allowed to write to Access (a test or demo Hub). Reading and writing are both off then, so a copy that cannot be
    saved back is never overwritten by what Access holds.
    """
    if _override is not None:
        return _override
    if not config.ACCESS_DB_PATH or not config.TS_WRITE_THROUGH:
        return None
    return AccessBackend()


# ── Hub -> Access (after the Hub's own copy has been written) ────────────────

def push_rule(event: str) -> None:
    backend = get_backend(for_write=True)
    if backend is None:
        return
    from mailer import email_store
    rule = email_store.get_rule(event)
    if rule:
        backend.upsert_rule(rule)


def push_template(template_id: int) -> None:
    backend = get_backend(for_write=True)
    if backend is None:
        return
    from mailer import reminder_store
    t = reminder_store.get_template(template_id)
    if t:
        backend.upsert_template(t)
        _mirror_defaults(backend, t["kind"])


def push_template_delete(template_id: int) -> None:
    backend = get_backend(for_write=True)
    if backend is not None:
        backend.delete_template(template_id)


def _mirror_defaults(backend, kind: str) -> None:
    """Saving a default template un-defaults the others of its kind in the Hub; do the same in Access."""
    from mailer import reminder_store
    for t in reminder_store.get_templates(kind):
        backend.upsert_template(t)


def push_setting(name: str, value: str) -> None:
    backend = get_backend(for_write=True)
    if backend is not None:
        backend.upsert_setting(name, str(value))


def push_hub_setting(name: str, value: str) -> None:
    backend = get_backend(for_write=True)
    if backend is None:
        return
    try:
        backend.read_hub()
    except EmailConfigUnavailable:
        return                     # no T_Hub_Settings yet: the Hub's own copy is the record for now
    backend.upsert_hub(name, str(value))


def push_secret(key: str) -> None:
    """A mailbox password was set on the Email page: write its ENCRYPTED form to Access (never the password itself)."""
    backend = get_backend(for_write=True)
    if backend is None:
        return
    try:
        backend.read_secrets()
    except EmailConfigUnavailable:
        return                     # no passwords table yet: the Hub's own copy is the record for now
    from mailer import email_store
    conn = email_store.get_connection()
    try:
        row = conn.execute("SELECT value_encrypted FROM email_secrets WHERE key = ?", (key,)).fetchone()
    finally:
        conn.close()
    backend.upsert_secret(key, row["value_encrypted"] if row else "")


def push_mailboxes() -> None:
    """Write every mailbox the Hub has to Access and remove the ones it no longer has (passwords are never written)."""
    backend = get_backend(for_write=True)
    if backend is None:
        return
    from mailer import reminder_store
    try:
        theirs = backend.read_config()["mailboxes"]
    except EmailConfigUnavailable:
        return                     # this database has no mailbox tables yet: the Hub's own copy is the record for now
    mine = reminder_store.get_sender_profiles()
    for m in mine:
        backend.upsert_mailbox(m)
    keep = {m["id"] for m in mine}
    for m in theirs:
        if m["id"] not in keep:
            backend.delete_mailbox(m["id"])


def restore_after_failure() -> None:
    """A write to Access failed: put the Hub's copy back to what Access holds (best effort)."""
    try:
        sync_cache()
    except Exception:  # noqa: BLE001
        pass


# ── Access -> Hub ────────────────────────────────────────────────────────────

def sync_cache() -> Optional[dict]:
    """
    Make the Hub's copy match Access. If Access has neither rules nor templates yet, the Hub's current ones are copied
    up first. Rules the Hub knows but Access lacks (a newly added alert) are added to Access. Returns a summary, or None
    when there is no Access (or no email tables yet), in which case the Hub's copy is left as it is.
    """
    backend = get_backend()
    if backend is None:
        return None
    from mailer import email_store, reminder_store
    try:
        snap = backend.read()
    except EmailConfigUnavailable as e:
        logger.info("email settings sync skipped: %s", e)
        return None
    writer = get_backend(for_write=True)

    pushed = 0
    in_access = {r["event"] for r in snap["rules"]}
    if writer is not None:
        for r in email_store.get_rules():
            if r["event"] not in in_access:
                writer.upsert_rule(r)
                pushed += 1
        if not snap["templates"]:
            for t in reminder_store.get_templates():
                writer.upsert_template(t)
                pushed += 1
        if pushed:
            snap = backend.read()

    email_store.replace_rules_from_access(snap["rules"])
    if snap["templates"]:
        reminder_store.replace_templates_from_access(snap["templates"])
    cfg_pushed = _sync_config(backend, writer) + _sync_hub(backend, writer) + _sync_secrets(backend, writer)
    return {"rules": len(snap["rules"]), "templates": len(snap["templates"]), "copied_to_access": pushed + cfg_pushed}


def _is_encrypted(value: str) -> bool:
    return value.startswith(("dpapi:", "enc:"))


def _readable(encrypted: str) -> bool:
    """True when this Hub can decrypt the value (Windows ties it to this PC and account)."""
    from mailer.security import decrypt_secret
    if not _is_encrypted(encrypted):
        return False
    try:
        decrypt_secret(encrypted)
        return True
    except Exception:  # noqa: BLE001
        return False


def _sync_secrets(backend, writer) -> int:
    """
    The mailbox passwords, kept in Access in their encrypted form only. Access's value is used when this Hub can decrypt it;
    a value it cannot read (a database restored from another PC) never replaces a working one - the working one is written back.
    """
    from mailer import email_store
    try:
        theirs = backend.read_secrets()
    except EmailConfigUnavailable as e:
        logger.info("mailbox password sync skipped: %s", e)
        return 0
    conn = email_store.get_connection()
    copied = 0
    try:
        mine = {r["key"]: r["value_encrypted"] for r in conn.execute("SELECT key, value_encrypted FROM email_secrets").fetchall()}
        with conn:
            for key, enc in mine.items():
                if not enc:
                    continue
                if key not in theirs or (theirs[key] != enc and not _readable(theirs[key]) and _readable(enc)):
                    if writer is not None:
                        writer.upsert_secret(key, enc)
                        copied += 1
            for key, enc in theirs.items():
                if enc and not _is_encrypted(enc):
                    # a password typed into Access: the Hub locks it (encrypts it for this PC) and replaces the typed text
                    from mailer.security import SecretStoreUnavailable, encrypt_secret
                    try:
                        locked = encrypt_secret(enc)
                    except SecretStoreUnavailable as e:        # no safe way to lock it on this PC: leave it as typed, say so in the log
                        logger.warning("mailbox password %s left as typed in Access: %s", key, e)
                        continue
                    conn.execute("INSERT INTO email_secrets (key, value_encrypted, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP) "
                                 "ON CONFLICT(key) DO UPDATE SET value_encrypted = excluded.value_encrypted, updated_at = CURRENT_TIMESTAMP",
                                 (key, locked))
                    if writer is not None:
                        writer.upsert_secret(key, locked)
                        copied += 1
                elif enc and enc != mine.get(key) and _readable(enc):
                    conn.execute("INSERT INTO email_secrets (key, value_encrypted, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP) "
                                 "ON CONFLICT(key) DO UPDATE SET value_encrypted = excluded.value_encrypted, updated_at = CURRENT_TIMESTAMP",
                                 (key, enc))
    finally:
        conn.close()
    return copied


def _sync_hub(backend, writer) -> int:
    """The link addresses. Missing ones are copied up from the Hub; then Access's values are the record."""
    import database
    try:
        theirs = backend.read_hub()
    except EmailConfigUnavailable as e:
        logger.info("link address sync skipped: %s", e)
        return 0
    copied = 0
    if writer is not None:
        for k in HUB_KEYS:
            v = database.get_setting(k)
            if k not in theirs and v is not None:
                writer.upsert_hub(k, v)
                theirs[k] = v
                copied += 1
    for k in HUB_KEYS:
        if k in theirs:
            database._write_setting(k, theirs[k])
    return copied


def _sync_config(backend, writer) -> int:
    """Mailboxes and mail-server settings. The first time (both tables empty) the Hub's are copied up. Returns rows copied."""
    from mailer import email_store, reminder_store
    try:
        cfg = backend.read_config()
    except EmailConfigUnavailable as e:
        logger.info("mailbox settings sync skipped: %s", e)
        return 0
    copied = 0
    if writer is not None:
        mine = {k: v for k, v in email_store.get_all_settings().items() if k in CONFIG_KEYS}
        if not cfg["mailboxes"] and not cfg["settings"]:
            for m in reminder_store.get_sender_profiles():
                writer.upsert_mailbox(m)
                copied += 1
        for k, v in mine.items():
            if k not in cfg["settings"]:
                writer.upsert_setting(k, v)
                copied += 1
        if copied:
            cfg = backend.read_config()
    email_store.replace_config_settings_from_access({k: v for k, v in cfg["settings"].items() if k in CONFIG_KEYS})
    reminder_store.replace_mailboxes_from_access(cfg["mailboxes"])
    return copied
