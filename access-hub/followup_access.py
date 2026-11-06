"""
Follow-up reminder schedules live in Access, not in the Hub.

Access holds each quote's schedule (T_Followup_Schedules: who is reminded, how often, how many sent, when the next one
is due, active / paused / stopped) and the reminder settings (T_Followup_Settings: sending window, master switch,
default copy address, subject). The Hub keeps a copy in its own tables only so the scheduler can read it quickly.

Reminders must keep going if Access is busy, so a change is saved in the Hub first and written to Access straight
after; if Access cannot be reached the row is remembered (followup_dirty) and written on the next refresh. While a row
is waiting to be written, a refresh never overwrites it with an older Access value - that is what stops a reminder
being sent twice. A change made in Access (a new due date, pausing a quote, a different frequency) reaches the Hub on
the next refresh, about a minute. Times are kept in UTC, exactly as the Hub uses them.

The first time the Hub finds the two tables empty it copies its current schedules and settings up, so nothing running
today is lost. Mailbox passwords and the send log stay in the Hub.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Optional

import config
from email_access import EmailConfigUnavailable

logger = logging.getLogger("hub.followup_access")

SCHEDULES_TABLE = "T_Followup_Schedules"
SETTINGS_TABLE = "T_Followup_Settings"
LOG_TABLE = "T_Followup_SendLog"
LOG_FIELDS = ("id", "series_id", "inquiry_id", "inquiry_number", "recipient_email", "sender_profile_id", "outbox_id",
              "due_at", "dispatched_at", "status", "error", "notes")
FIELDS = ("id", "inquiry_id", "inquiry_number", "customer_id", "customer_name", "recipient_email", "frequency",
          "sender_profile_id", "template_id", "max_count", "sent_count", "first_due", "next_due", "last_sent_at",
          "status", "stop_reason", "created_by")
TIME_FIELDS = ("first_due", "next_due", "last_sent_at")


def _to_dt(v: Any) -> Optional[datetime]:
    if not v:
        return None
    return datetime.fromisoformat(str(v).replace("T", " ")[:19])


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

    def read(self) -> dict:
        conn = self._conn()
        try:
            cur = conn.cursor()
            try:
                series = [
                    {"id": int(r[0]), "inquiry_id": int(r[1]), "inquiry_number": r[2] or "", "customer_id": _int(r[3]),
                     "customer_name": r[4] or "", "recipient_email": (r[5] or "").strip().lower(), "frequency": (r[6] or "bi-weekly").strip().lower(),
                     "sender_profile_id": _int(r[7]), "template_id": _int(r[8]), "max_count": int(r[9] or 0), "sent_count": int(r[10] or 0),
                     "first_due": _from_dt(r[11]), "next_due": _from_dt(r[12]), "last_sent_at": _from_dt(r[13]),
                     "status": (r[14] or "active").strip().lower(), "stop_reason": r[15] or None, "created_by": r[16] or "admin"}
                    for r in cur.execute(
                        "SELECT ID, Inquiry_ID, Inquiry_Number, Customer_ID, Customer_Name, Recipient_Email, Frequency, "
                        "Sender_Profile_ID, Template_ID, Max_Count, Sent_Count, First_Due, Next_Due, Last_Sent_At, Status, "
                        f"Stop_Reason, Created_By FROM {SCHEDULES_TABLE}").fetchall()]
                settings = {str(r[0]): r[1] or "" for r in cur.execute(
                    f"SELECT SettingName, SettingValue FROM {SETTINGS_TABLE}").fetchall()}
            except Exception as e:  # noqa: BLE001 - the Database Changes tool has not been run on this database
                raise EmailConfigUnavailable(f"The follow-up tables are not in this Access database yet: {e}") from e
            return {"series": series, "settings": settings}
        finally:
            conn.close()

    def read_log(self) -> list:
        conn = self._conn()
        try:
            try:
                return [{"id": int(r[0]), "series_id": _int(r[1]), "inquiry_id": _int(r[2]), "inquiry_number": r[3] or "",
                         "recipient_email": r[4] or "", "sender_profile_id": _int(r[5]), "outbox_id": _int(r[6]),
                         "due_at": _from_dt(r[7]), "dispatched_at": _from_dt(r[8]), "status": (r[9] or "queued").strip().lower(),
                         "error": r[10] or None, "notes": r[11] or None}
                        for r in conn.cursor().execute(
                            "SELECT ID, Series_ID, Inquiry_ID, Inquiry_Number, Recipient_Email, Sender_Profile_ID, Outbox_ID, Due_At, "
                            f"Dispatched_At, Status, Error, Notes FROM {LOG_TABLE}").fetchall()]
            except Exception as e:  # noqa: BLE001
                raise EmailConfigUnavailable(f"The reminder log table is not in this Access database yet: {e}") from e
        finally:
            conn.close()

    def upsert_log(self, r: dict) -> None:
        conn = self._conn()
        try:
            cur = conn.cursor()
            vals = (_int(r.get("series_id")), _int(r.get("inquiry_id")), (r.get("inquiry_number") or "")[:40],
                    (r.get("recipient_email") or "")[:255], _int(r.get("sender_profile_id")), _int(r.get("outbox_id")),
                    _to_dt(r.get("due_at")), _to_dt(r.get("dispatched_at")), r.get("status") or "queued", r.get("error"), r.get("notes"))
            if cur.execute(f"SELECT ID FROM {LOG_TABLE} WHERE ID = ?", (int(r["id"]),)).fetchone():
                cur.execute(f"UPDATE {LOG_TABLE} SET Series_ID = ?, Inquiry_ID = ?, Inquiry_Number = ?, Recipient_Email = ?, "
                            "Sender_Profile_ID = ?, Outbox_ID = ?, Due_At = ?, Dispatched_At = ?, Status = ?, Error = ?, Notes = ? WHERE ID = ?",
                            (*vals, int(r["id"])))
            else:
                cur.execute(f"INSERT INTO {LOG_TABLE} (ID, Series_ID, Inquiry_ID, Inquiry_Number, Recipient_Email, Sender_Profile_ID, "
                            "Outbox_ID, Due_At, Dispatched_At, Status, Error, Notes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                            (int(r["id"]), *vals))
            conn.commit()
        finally:
            conn.close()

    def upsert_series(self, s: dict) -> None:
        conn = self._conn()
        try:
            cur = conn.cursor()
            now = datetime.now().replace(microsecond=0)
            vals = (s["inquiry_number"][:40], _int(s.get("customer_id")), (s.get("customer_name") or "")[:255], (s.get("recipient_email") or "")[:255],
                    s.get("frequency") or "bi-weekly", _int(s.get("sender_profile_id")), _int(s.get("template_id")),
                    int(s.get("max_count") or 0), int(s.get("sent_count") or 0), _to_dt(s.get("first_due")), _to_dt(s.get("next_due")),
                    _to_dt(s.get("last_sent_at")), s.get("status") or "active", (s.get("stop_reason") or None) and str(s["stop_reason"])[:255])
            row = cur.execute(f"SELECT ID FROM {SCHEDULES_TABLE} WHERE Inquiry_ID = ?", (int(s["inquiry_id"]),)).fetchone()
            if row:
                cur.execute(f"UPDATE {SCHEDULES_TABLE} SET Inquiry_Number = ?, Customer_ID = ?, Customer_Name = ?, Recipient_Email = ?, "
                            "Frequency = ?, Sender_Profile_ID = ?, Template_ID = ?, Max_Count = ?, Sent_Count = ?, First_Due = ?, "
                            "Next_Due = ?, Last_Sent_At = ?, Status = ?, Stop_Reason = ?, DateModified = ?, ModifiedBy = ? WHERE ID = ?",
                            (*vals, now, "Hub", int(row[0])))
            else:
                cur.execute(f"INSERT INTO {SCHEDULES_TABLE} (ID, Inquiry_ID, Inquiry_Number, Customer_ID, Customer_Name, Recipient_Email, "
                            "Frequency, Sender_Profile_ID, Template_ID, Max_Count, Sent_Count, First_Due, Next_Due, Last_Sent_At, Status, "
                            "Stop_Reason, Created_By, DateCreated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (int(s["id"]), int(s["inquiry_id"]), *vals, (s.get("created_by") or "admin")[:60], now))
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


class MemoryBackend:
    """The same interface held in memory, for tests."""

    def __init__(self, series=None, settings=None):
        self.series = [dict(s) for s in (series or [])]
        self.settings = dict(settings or {})
        self.down = False
        self.no_log_table = False
        self.log = []

    def read(self) -> dict:
        if self.down:
            raise EmailConfigUnavailable("Access is not reachable")
        return {"series": [dict(s) for s in self.series], "settings": dict(self.settings)}

    def read_log(self) -> list:
        if self.down or self.no_log_table:
            raise EmailConfigUnavailable("Access is not reachable")
        return [dict(x) for x in self.log]

    def upsert_log(self, r: dict) -> None:
        if self.down:
            raise EmailConfigUnavailable("Access is not reachable")
        for o in self.log:
            if o["id"] == r["id"]:
                o.update(r)
                return
        self.log.append(dict(r))

    def upsert_series(self, s: dict) -> None:
        if self.down:
            raise EmailConfigUnavailable("Access is not reachable")
        for o in self.series:
            if o["inquiry_id"] == s["inquiry_id"]:
                o.update(s)
                return
        self.series.append(dict(s))

    def upsert_setting(self, name: str, value: str) -> None:
        if self.down:
            raise EmailConfigUnavailable("Access is not reachable")
        self.settings[name] = str(value)


_override = None


def set_backend(backend) -> None:
    """Tests (and nothing else) swap the Access layer."""
    global _override
    _override = backend


def get_backend():
    """The Access layer, or None when the Hub's own copy is the record (no Access, or the Hub may not write to it)."""
    if _override is not None:
        return _override
    if not config.ACCESS_DB_PATH or not config.TS_WRITE_THROUGH:
        return None
    return AccessBackend()


# ── the Hub's side ───────────────────────────────────────────────────────────

def _conn():
    from mailer import reminder_store
    return reminder_store.get_connection()


def _series_row(conn, inquiry_id: int) -> Optional[dict]:
    r = conn.execute("SELECT * FROM followup_series WHERE inquiry_id = ?", (inquiry_id,)).fetchone()
    return {k: r[k] for k in FIELDS} if r else None


def flush() -> int:
    """Write every changed schedule to Access. Never raises: what cannot be written now stays marked and is retried."""
    backend = get_backend()
    if backend is None:
        return 0
    conn = _conn()
    wrote = 0
    try:
        for d in conn.execute("SELECT inquiry_id FROM followup_dirty").fetchall():
            row = _series_row(conn, d["inquiry_id"])
            try:
                if row:
                    backend.upsert_series(row)
                with conn:
                    conn.execute("DELETE FROM followup_dirty WHERE inquiry_id = ?", (d["inquiry_id"],))
                wrote += 1
            except Exception as e:  # noqa: BLE001 - Access busy or tables missing: try again on the next refresh
                logger.warning("follow-up schedule for inquiry %s not written to Access yet: %s", d["inquiry_id"], e)
                break
        for d in conn.execute("SELECT log_id FROM reminder_log_dirty").fetchall():
            r = conn.execute("SELECT * FROM reminder_log WHERE id = ?", (d["log_id"],)).fetchone()
            try:
                if r:
                    backend.upsert_log({k: r[k] for k in LOG_FIELDS})
                with conn:
                    conn.execute("DELETE FROM reminder_log_dirty WHERE log_id = ?", (d["log_id"],))
                wrote += 1
            except Exception as e:  # noqa: BLE001
                logger.warning("reminder log %s not written to Access yet: %s", d["log_id"], e)
                break
    finally:
        conn.close()
    return wrote


def push_setting(name: str, value: str) -> None:
    """A reminder setting was changed on the Email page: write it to Access (raises if that fails, like the alert rules)."""
    backend = get_backend()
    if backend is not None:
        backend.upsert_setting(name, str(value))


def sync_cache() -> Optional[dict]:
    """
    Make the Hub's copy match Access. Changed schedules are written first; a schedule still waiting to be written is
    never overwritten. If Access has no schedules and no settings yet, the Hub's are copied up. Returns a summary, or
    None when there is no Access (or no follow-up tables yet).
    """
    backend = get_backend()
    if backend is None:
        return None
    from mailer import reminder_store
    try:
        snap = backend.read()
    except EmailConfigUnavailable as e:
        logger.info("follow-up sync skipped: %s", e)
        return None
    if flush():                  # what the Hub changed is in Access now: read it back so nothing stale is applied
        snap = backend.read()
    conn = _conn()
    copied = 0
    try:
        if not snap["series"] and not snap["settings"]:        # first time: what the Hub runs today becomes the starting rows
            for name, value in reminder_store.get_all_reminder_settings().items():
                backend.upsert_setting(name, value)
                copied += 1
            for r in conn.execute("SELECT inquiry_id FROM followup_series").fetchall():
                backend.upsert_series(_series_row(conn, r["inquiry_id"]))
                copied += 1
            with conn:
                conn.execute("DELETE FROM followup_dirty")
            snap = backend.read()
        else:
            for name, value in reminder_store.get_all_reminder_settings().items():
                if name not in snap["settings"]:
                    backend.upsert_setting(name, value)
                    copied += 1
                    snap["settings"][name] = value
        dirty = {r["inquiry_id"] for r in conn.execute("SELECT inquiry_id FROM followup_dirty").fetchall()}
        with conn:
            conn.execute("UPDATE followup_sync_guard SET active = 1")
            try:
                for name, value in snap["settings"].items():
                    conn.execute("INSERT INTO reminder_settings (key, value) VALUES (?, ?) "
                                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (name, value))
                seen = set()
                for s in snap["series"]:
                    seen.add(s["inquiry_id"])
                    if s["inquiry_id"] in dirty:
                        continue
                    mine = conn.execute("SELECT id FROM followup_series WHERE inquiry_id = ?", (s["inquiry_id"],)).fetchone()
                    if mine:
                        conn.execute(
                            "UPDATE followup_series SET inquiry_number = ?, customer_id = ?, customer_name = ?, recipient_email = ?, "
                            "frequency = ?, sender_profile_id = ?, template_id = ?, max_count = ?, sent_count = ?, first_due = ?, "
                            "next_due = ?, last_sent_at = ?, status = ?, stop_reason = ?, created_by = ? WHERE inquiry_id = ?",
                            (s["inquiry_number"], s["customer_id"], s["customer_name"], s["recipient_email"], s["frequency"],
                             s["sender_profile_id"], s["template_id"], s["max_count"], s["sent_count"], s["first_due"] or s["next_due"],
                             s["next_due"], s["last_sent_at"], s["status"], s["stop_reason"], s["created_by"], s["inquiry_id"]))
                    else:     # a schedule added in Access: keep its number if the Hub has not used it
                        taken = conn.execute("SELECT 1 FROM followup_series WHERE id = ?", (s["id"],)).fetchone()
                        conn.execute(
                            "INSERT INTO followup_series (" + ("id, " if not taken else "") + "inquiry_id, inquiry_number, customer_id, "
                            "customer_name, recipient_email, frequency, sender_profile_id, template_id, max_count, sent_count, first_due, "
                            "next_due, last_sent_at, status, stop_reason, created_by) VALUES (" + ("?, " if not taken else "") +
                            "?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (*(() if taken else (s["id"],)), s["inquiry_id"], s["inquiry_number"], s["customer_id"], s["customer_name"],
                             s["recipient_email"], s["frequency"], s["sender_profile_id"], s["template_id"], s["max_count"],
                             s["sent_count"], s["first_due"] or s["next_due"] or "1970-01-01 00:00:00", s["next_due"], s["last_sent_at"],
                             s["status"], s["stop_reason"], s["created_by"]))
                for r in conn.execute("SELECT inquiry_id FROM followup_series").fetchall():      # deleted in Access
                    if r["inquiry_id"] not in seen and r["inquiry_id"] not in dirty:
                        conn.execute("DELETE FROM followup_series WHERE inquiry_id = ?", (r["inquiry_id"],))
            finally:
                conn.execute("UPDATE followup_sync_guard SET active = 0")
        log_rows, log_copied = _sync_log(backend, conn, snap["settings"])
        return {"schedules": len(snap["series"]), "settings": len(snap["settings"]), "log": log_rows,
                "copied_to_access": copied + log_copied}
    finally:
        conn.close()


def _sync_log(backend, conn, settings: dict) -> tuple:
    """The reminder sent log: Access is the record. The first time, the Hub's log is copied up (once, noted in the settings)."""
    try:
        rows = backend.read_log()
    except EmailConfigUnavailable as e:
        logger.info("reminder log sync skipped: %s", e)
        return 0, 0
    copied = 0
    if "send_log_copied" not in settings:
        for r in conn.execute("SELECT * FROM reminder_log ORDER BY id").fetchall():
            backend.upsert_log({k: r[k] for k in LOG_FIELDS})
            copied += 1
        backend.upsert_setting("send_log_copied", "1")
        with conn:
            conn.execute("DELETE FROM reminder_log_dirty")
            conn.execute("INSERT INTO reminder_settings (key, value) VALUES ('send_log_copied', '1') "
                         "ON CONFLICT(key) DO UPDATE SET value = '1'")
        rows = backend.read_log()
    dirty = {r["log_id"] for r in conn.execute("SELECT log_id FROM reminder_log_dirty").fetchall()}
    with conn:
        conn.execute("UPDATE followup_sync_guard SET active = 1")
        try:
            seen = set()
            for r in rows:
                seen.add(r["id"])
                if r["id"] in dirty:
                    continue
                conn.execute(
                    "INSERT INTO reminder_log (id, series_id, inquiry_id, inquiry_number, recipient_email, sender_profile_id, outbox_id, "
                    "due_at, dispatched_at, status, error, notes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(id) DO UPDATE SET series_id = excluded.series_id, inquiry_id = excluded.inquiry_id, "
                    "inquiry_number = excluded.inquiry_number, recipient_email = excluded.recipient_email, "
                    "sender_profile_id = excluded.sender_profile_id, outbox_id = excluded.outbox_id, due_at = excluded.due_at, "
                    "dispatched_at = excluded.dispatched_at, status = excluded.status, error = excluded.error, notes = excluded.notes",
                    tuple(r[k] for k in LOG_FIELDS))
            for r in conn.execute("SELECT id FROM reminder_log").fetchall():
                if r["id"] not in seen and r["id"] not in dirty:
                    conn.execute("DELETE FROM reminder_log WHERE id = ?", (r["id"],))
        finally:
            conn.execute("UPDATE followup_sync_guard SET active = 0")
    return len(rows), copied
