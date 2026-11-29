"""
The email outbox is recorded in Access (T_Email_Outbox).

Every email the Hub queues, sends, retries, fails or discards is a row in Access, so the client can see and check all
mail that went out (or is waiting) and change it there: set a queued email to discarded to cancel it, requeue a failed
one, fix an address. The Hub keeps its own working copy only because sending needs an instant, all-or-nothing "claim
this email" step that a shared Access file cannot do safely - two Hubs or a lock timeout would send mail twice.

Every change is written to Access straight after it happens; if Access is busy the row is remembered
(email_outbox_dirty) and written on the next refresh, and a refresh never overwrites a row that is still waiting to be
written, so a sent email is never turned back into a queued one. Changes made in Access reach the Hub on the next
refresh (about a minute). Times are UTC, as the Hub keeps them. The first time the Hub finds the table empty it copies
its existing outbox up once.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Any, Optional

import config
from email_access import EmailConfigUnavailable

logger = logging.getLogger("hub.outbox_access")

TABLE = "T_Email_Outbox"
FIELDS = ("id", "event", "to_recipients", "subject", "body_text", "body_html", "dedupe_key", "status", "attempts",
          "next_attempt_at", "last_error", "created_at", "sent_at", "sender_profile_id", "from_address", "reply_to",
          "cc_recipients")
LIGHT_FIELDS = ("id", "status", "attempts", "next_attempt_at", "last_error", "sent_at")
TIME_FIELDS = ("next_attempt_at", "created_at", "sent_at")
RECENT_SECONDS = 30                     # Access can show a just-written row's old value for a few seconds: do not believe it
_recent: dict = {}
COPIED_FLAG = "outbox_copied"          # a row in T_Email_Settings: the Hub's existing outbox has been copied up once


def _to_dt(v: Any) -> Optional[datetime]:
    return datetime.fromisoformat(str(v).replace("T", " ")[:19]) if v else None


def _from_dt(v: Any) -> Optional[str]:
    if v is None:
        return None
    return v.strftime("%Y-%m-%d %H:%M:%S") if isinstance(v, datetime) else str(v)[:19].replace("T", " ")


def _int(v: Any) -> Optional[int]:
    return None if v is None or v == "" else int(v)


class AccessBackend:
    """The real thing: pyodbc against the company database."""

    def _conn(self):
        from access_bridge_test import get_connection
        try:
            return get_connection()
        except Exception as e:  # noqa: BLE001
            raise EmailConfigUnavailable(f"Access is not reachable: {e}") from e

    @staticmethod
    def _full(r) -> dict:
        return {"id": int(r[0]), "event": r[1] or "", "to_recipients": r[2] or "", "subject": r[3] or "", "body_text": r[4] or "",
                "body_html": r[5] or None, "dedupe_key": r[6] or None, "status": (r[7] or "queued").strip().lower(),
                "attempts": int(r[8] or 0), "next_attempt_at": _from_dt(r[9]), "last_error": r[10] or None,
                "created_at": _from_dt(r[11]), "sent_at": _from_dt(r[12]), "sender_profile_id": _int(r[13]),
                "from_address": r[14] or None, "reply_to": r[15] or None, "cc_recipients": r[16] or None}

    _FULL_SQL = ("SELECT ID, EventName, ToRecipients, Subject, BodyText, BodyHtml, DedupeKey, Status, Attempts, NextAttemptAt, "
                 "LastError, DateCreated, SentAt, SenderProfile_ID, FromAddress, ReplyTo, CcRecipients FROM " + TABLE)

    def read(self, known_ids: set) -> list:
        """Waiting rows in full, every other row's status columns, and in full any row the Hub has not seen."""
        conn = self._conn()
        try:
            cur = conn.cursor()
            try:
                rows = {}
                for r in cur.execute(self._FULL_SQL + " WHERE Status IN ('queued', 'sending')").fetchall():
                    d = self._full(r)
                    rows[d["id"]] = d
                for r in cur.execute(f"SELECT ID, Status, Attempts, NextAttemptAt, LastError, SentAt FROM {TABLE} "
                                     "WHERE Status NOT IN ('queued', 'sending') OR Status IS NULL").fetchall():
                    if int(r[0]) in known_ids:
                        rows[int(r[0])] = {"id": int(r[0]), "status": (r[1] or "queued").strip().lower(), "attempts": int(r[2] or 0),
                                           "next_attempt_at": _from_dt(r[3]), "last_error": r[4] or None, "sent_at": _from_dt(r[5]),
                                           "light": True}
                    else:
                        full = cur.execute(self._FULL_SQL + " WHERE ID = ?", (int(r[0]),)).fetchone()
                        rows[int(r[0])] = self._full(full)
            except Exception as e:  # noqa: BLE001 - the Database Changes tool has not been run on this database
                raise EmailConfigUnavailable(f"The outbox table is not in this Access database yet: {e}") from e
            return list(rows.values())
        finally:
            conn.close()

    def count(self) -> int:
        conn = self._conn()
        try:
            try:
                return int(conn.cursor().execute(f"SELECT COUNT(*) FROM {TABLE}").fetchone()[0])
            except Exception as e:  # noqa: BLE001
                raise EmailConfigUnavailable(f"The outbox table is not in this Access database yet: {e}") from e
        finally:
            conn.close()

    def upsert_many(self, rows: list) -> None:
        conn = self._conn()
        try:
            cur = conn.cursor()
            now = datetime.now().replace(microsecond=0)
            for m in rows:
                vals = ((m.get("event") or "")[:60], m.get("to_recipients") or "", m.get("subject") or "", m.get("body_text") or "",
                        m.get("body_html") or None, m.get("dedupe_key") or None, m.get("status") or "queued",
                        int(m.get("attempts") or 0), _to_dt(m.get("next_attempt_at")), m.get("last_error"), _to_dt(m.get("created_at")),
                        _to_dt(m.get("sent_at")), _int(m.get("sender_profile_id")), (m.get("from_address") or None),
                        (m.get("reply_to") or None), (m.get("cc_recipients") or None))
                if cur.execute(f"SELECT ID FROM {TABLE} WHERE ID = ?", (int(m["id"]),)).fetchone():
                    cur.execute(f"UPDATE {TABLE} SET EventName = ?, ToRecipients = ?, Subject = ?, BodyText = ?, BodyHtml = ?, DedupeKey = ?, "
                                "Status = ?, Attempts = ?, NextAttemptAt = ?, LastError = ?, DateCreated = ?, SentAt = ?, SenderProfile_ID = ?, "
                                "FromAddress = ?, ReplyTo = ?, CcRecipients = ?, DateModified = ? WHERE ID = ?", (*vals, now, int(m["id"])))
                else:
                    cur.execute(f"INSERT INTO {TABLE} (ID, EventName, ToRecipients, Subject, BodyText, BodyHtml, DedupeKey, Status, Attempts, "
                                "NextAttemptAt, LastError, DateCreated, SentAt, SenderProfile_ID, FromAddress, ReplyTo, CcRecipients, DateModified) "
                                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (int(m["id"]), *vals, now))
            conn.commit()
        finally:
            conn.close()


class MemoryBackend:
    """The same interface held in memory, for tests."""

    def __init__(self, rows=None):
        self.rows = [dict(r) for r in (rows or [])]
        self.down = False
        self.no_table = False

    def _check(self):
        if self.down or self.no_table:
            raise EmailConfigUnavailable("Access is not reachable")

    def read(self, known_ids: set) -> list:
        self._check()
        out = []
        for r in self.rows:
            if r["status"] not in ("queued", "sending") and r["id"] in known_ids:
                out.append({k: r[k] for k in LIGHT_FIELDS} | {"light": True})
            else:
                out.append(dict(r))
        return out

    def count(self) -> int:
        self._check()
        return len(self.rows)

    def upsert_many(self, rows: list) -> None:
        self._check()
        for m in rows:
            for o in self.rows:
                if o["id"] == m["id"]:
                    o.update(m)
                    break
            else:
                self.rows.append(dict(m))


_override = None


def set_backend(backend) -> None:
    """Tests (and nothing else) swap the Access layer."""
    global _override
    _override = backend


def get_backend():
    """The Access layer, or None when the Hub's own copy is the only record (no Access, or the Hub may not write to it)."""
    if _override is not None:
        return _override
    if not config.ACCESS_DB_PATH or not config.TS_WRITE_THROUGH:
        return None
    return AccessBackend()


def _conn():
    from mailer import email_store
    return email_store.get_connection()


def _just_written(email_id: int) -> bool:
    at = _recent.get(email_id)
    return at is not None and time.monotonic() - at < RECENT_SECONDS


_FLUSH_LOCK = threading.Lock()   # request threads and the refresh both flush; two at once could each insert the same new row


def flush() -> int:
    with _FLUSH_LOCK:
        return _flush()


def _flush() -> int:
    """Write every changed outbox row to Access. Never raises: what cannot be written now stays marked for the next refresh."""
    backend = get_backend()
    if backend is None:
        return 0
    conn = _conn()
    try:
        ids = [d["email_id"] for d in conn.execute("SELECT email_id FROM email_outbox_dirty").fetchall()]
        wrote = 0
        for i in range(0, len(ids), 200):
            chunk = ids[i:i + 200]
            rows = [dict(r) for r in conn.execute(
                "SELECT " + ", ".join(FIELDS) + " FROM email_outbox WHERE id IN (%s)" % ",".join("?" * len(chunk)), chunk).fetchall()]
            try:
                backend.upsert_many(rows)
            except Exception as e:  # noqa: BLE001 - Access busy or the table is missing: try again on the next refresh
                logger.warning("%d outbox row(s) not written to Access yet: %s", len(chunk), e)
                break
            with conn:
                conn.execute("DELETE FROM email_outbox_dirty WHERE email_id IN (%s)" % ",".join("?" * len(chunk)), chunk)
            now = time.monotonic()
            for i2 in chunk:
                _recent[i2] = now
            wrote += len(chunk)
        return wrote
    finally:
        conn.close()


def sync_cache() -> Optional[dict]:
    """Make the Hub's outbox match Access (see the module note). None when there is no Access or no outbox table yet."""
    backend = get_backend()
    if backend is None:
        return None
    import email_access
    conn = _conn()
    try:
        try:
            in_access = backend.count()
        except EmailConfigUnavailable as e:
            logger.info("outbox sync skipped: %s", e)
            return None
        copied = 0
        mail = email_access.get_backend()
        try:
            flag_known = COPIED_FLAG in mail.read_config()["settings"]
        except EmailConfigUnavailable as e:         # the settings table is created by the same tool: wait for it
            logger.info("outbox sync skipped: %s", e)
            return None
        if not flag_known:                           # first time: everything in the Hub's outbox becomes the starting rows
            conn.execute("INSERT OR REPLACE INTO email_outbox_dirty (email_id) SELECT id FROM email_outbox")
            conn.commit()
            copied = flush()
            if conn.execute("SELECT COUNT(*) FROM email_outbox_dirty").fetchone()[0]:
                return None                          # Access would not take them all: try again next refresh
            mail.upsert_setting(COPIED_FLAG, "1")
        else:
            flush()
        known = {r["id"] for r in conn.execute("SELECT id FROM email_outbox").fetchall()}
        rows = backend.read(known)
        dirty = {r["email_id"] for r in conn.execute("SELECT email_id FROM email_outbox_dirty").fetchall()}
        with conn:
            conn.execute("UPDATE email_outbox_sync_guard SET active = 1")
            try:
                seen = set()
                for r in rows:
                    seen.add(r["id"])
                    if r["id"] in dirty or _just_written(r["id"]):
                        continue
                    if r.get("light"):
                        conn.execute("UPDATE email_outbox SET status = ?, attempts = ?, next_attempt_at = ?, last_error = ?, sent_at = ? "
                                     "WHERE id = ?", (r["status"], r["attempts"], r["next_attempt_at"], r["last_error"], r["sent_at"], r["id"]))
                    else:
                        conn.execute(
                            "INSERT INTO email_outbox (" + ", ".join(FIELDS) + ") VALUES (" + ",".join("?" * len(FIELDS)) + ") "
                            "ON CONFLICT(id) DO UPDATE SET " + ", ".join(f"{k} = excluded.{k}" for k in FIELDS if k != "id"),
                            tuple(r[k] for k in FIELDS))
                for r in conn.execute("SELECT id FROM email_outbox").fetchall():
                    if r["id"] not in seen and r["id"] not in dirty and not _just_written(r["id"]):
                        conn.execute("DELETE FROM email_outbox WHERE id = ?", (r["id"],))
            finally:
                conn.execute("UPDATE email_outbox_sync_guard SET active = 0")
        return {"rows": len(rows), "copied_to_access": copied}
    finally:
        conn.close()
