"""
The weekly sign-off of timesheets is recorded in Access (T_Timesheet_Weeks): who submitted which week, who approved or
returned it, whether it is locked. The Hub keeps a quick copy (timesheet.db week_status) for the app.

A change is saved in the Hub first and written to Access straight after; if Access is busy the row stays marked
(access_dirty) and is written on the next refresh, and a refresh never overwrites a row that is waiting to be written.
A change made in Access (setting a week back to open, unlocking it) reaches the Hub within about a minute. Times are UTC.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Any, Optional

import config
from email_access import EmailConfigUnavailable

logger = logging.getLogger("hub.weeks_access")

TABLE = "T_Timesheet_Weeks"
FIELDS = ("employee", "week_start", "status", "unlocked", "submitted_at", "submitted_by", "decided_at", "decided_by", "note",
          "total_hours")
RECENT_SECONDS = 30            # Access can show a just-written row's old value for a few seconds: do not believe it
_recent: dict = {}


def _to_dt(v: Any) -> Optional[datetime]:
    return datetime.fromisoformat(str(v).replace("T", " ")[:19]) if v else None


def _from_dt(v: Any, date_only: bool = False) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d" if date_only else "%Y-%m-%d %H:%M:%S")
    return str(v)[:10 if date_only else 19].replace("T", " ")


class AccessBackend:
    """The real thing: pyodbc against the company database."""

    def _conn(self):
        from access_bridge_test import get_connection
        try:
            return get_connection()
        except Exception as e:  # noqa: BLE001
            raise EmailConfigUnavailable(f"Access is not reachable: {e}") from e

    def read(self) -> list:
        conn = self._conn()
        try:
            try:
                rows = conn.cursor().execute(
                    "SELECT EmployeeName, WeekStart, Status, Unlocked, SubmittedAt, SubmittedBy, DecidedAt, DecidedBy, WeekNote, "
                    f"TotalHours FROM {TABLE}").fetchall()
            except Exception as e:  # noqa: BLE001 - the Database Changes tool has not been run on this database
                raise EmailConfigUnavailable(f"The weekly sign-off table is not in this Access database yet: {e}") from e
            return [{"employee": (r[0] or "").strip(), "week_start": _from_dt(r[1], True), "status": (r[2] or "open").strip().lower(),
                     "unlocked": 1 if r[3] in (True, 1) else 0, "submitted_at": _from_dt(r[4]), "submitted_by": r[5] or None,
                     "decided_at": _from_dt(r[6]), "decided_by": r[7] or None, "note": r[8] or None,
                     "total_hours": None if r[9] is None else float(r[9])} for r in rows]
        finally:
            conn.close()

    def upsert_many(self, rows: list) -> None:
        conn = self._conn()
        try:
            cur = conn.cursor()
            now = datetime.now().replace(microsecond=0)
            for m in rows:
                vals = (m["status"], 1 if m.get("unlocked") else 0, _to_dt(m.get("submitted_at")), (m.get("submitted_by") or None),
                        _to_dt(m.get("decided_at")), (m.get("decided_by") or None), (m.get("note") or None), m.get("total_hours"))
                wk = _to_dt(m["week_start"])
                row = cur.execute(f"SELECT ID FROM {TABLE} WHERE EmployeeName = ? AND WeekStart = ?", (m["employee"], wk)).fetchone()
                if row:
                    cur.execute(f"UPDATE {TABLE} SET Status = ?, Unlocked = ?, SubmittedAt = ?, SubmittedBy = ?, DecidedAt = ?, "
                                "DecidedBy = ?, WeekNote = ?, TotalHours = ?, DateModified = ?, ModifiedBy = ? WHERE ID = ?",
                                (*vals, now, "Hub", int(row[0])))
                else:
                    cur.execute(f"INSERT INTO {TABLE} (EmployeeName, WeekStart, Status, Unlocked, SubmittedAt, SubmittedBy, DecidedAt, "
                                "DecidedBy, WeekNote, TotalHours, DateCreated, CreatedBy) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                                (m["employee"][:100], wk, *vals, now, "Hub"))
            conn.commit()
        finally:
            conn.close()


class MemoryBackend:
    """The same interface held in memory, for tests."""

    def __init__(self, rows=None):
        self.rows = [dict(r) for r in (rows or [])]
        self.down = False
        self.no_table = False

    def read(self) -> list:
        if self.down or self.no_table:
            raise EmailConfigUnavailable("Access is not reachable")
        return [dict(r) for r in self.rows]

    def upsert_many(self, rows: list) -> None:
        if self.down:
            raise EmailConfigUnavailable("Access is not reachable")
        for m in rows:
            for o in self.rows:
                if o["employee"].lower() == m["employee"].lower() and o["week_start"] == m["week_start"]:
                    o.update({k: m.get(k) for k in FIELDS})
                    break
            else:
                self.rows.append({k: m.get(k) for k in FIELDS})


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


def _conn():
    from Timesheet import db as tdb
    return tdb.get_connection()


def _just_written(key) -> bool:
    at = _recent.get(key)
    return at is not None and time.monotonic() - at < RECENT_SECONDS


_FLUSH_LOCK = threading.Lock()   # request threads and the refresh both flush; two at once could each insert the same new row


def flush() -> int:
    with _FLUSH_LOCK:
        return _flush()


def _flush() -> int:
    """Write every changed row to Access. Never raises: what cannot be written now stays marked for the next refresh."""
    backend = get_backend()
    if backend is None:
        return 0
    conn = _conn()
    try:
        rows = [dict(r) for r in conn.execute("SELECT * FROM week_status WHERE access_dirty = 1").fetchall()]
        if not rows:
            return 0
        try:
            backend.upsert_many(rows)
        except Exception as e:  # noqa: BLE001
            logger.warning("%d weekly sign-off row(s) not written to Access yet: %s", len(rows), e)
            return 0
        now = time.monotonic()
        with conn:
            for r in rows:
                # only clear the mark if nothing changed since we read it
                conn.execute("UPDATE week_status SET access_dirty = 0 WHERE id = ? AND updated_at = ?", (r["id"], r["updated_at"]))
                _recent[(r["employee"].lower(), r["week_start"])] = now
        return len(rows)
    finally:
        conn.close()


def sync_cache() -> Optional[dict]:
    """Make the Hub's copy match Access. None when there is no Access (or no sign-off table yet)."""
    backend = get_backend()
    if backend is None:
        return None
    try:
        theirs = backend.read()
    except EmailConfigUnavailable as e:
        logger.info("weekly sign-off sync skipped: %s", e)
        return None
    flush()
    conn = _conn()
    try:
        # rows the Hub wrote that Access may not show yet are protected; everything else follows Access
        have = {(r["employee"].lower(), r["week_start"]): r for r in conn.execute("SELECT * FROM week_status").fetchall()}
        seen = set()
        with conn:
            for r in theirs:
                key = (r["employee"].lower(), r["week_start"])
                seen.add(key)
                mine = have.get(key)
                if mine is not None and (mine["access_dirty"] or _just_written(key)):
                    continue
                if mine is None:
                    conn.execute("INSERT INTO week_status (employee, week_start, status, unlocked, submitted_at, submitted_by, decided_at, "
                                 "decided_by, note, total_hours, access_dirty, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,0,?)",
                                 (*[r[k] for k in FIELDS], datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S.%f")))
                else:
                    conn.execute("UPDATE week_status SET status = ?, unlocked = ?, submitted_at = ?, submitted_by = ?, decided_at = ?, "
                                 "decided_by = ?, note = ?, total_hours = ? WHERE id = ?",
                                 (r["status"], r["unlocked"], r["submitted_at"], r["submitted_by"], r["decided_at"], r["decided_by"],
                                  r["note"], r["total_hours"], mine["id"]))
            if have and not theirs:
                logger.warning("Access returned no weekly sign-off rows but the Hub holds %d: nothing is deleted (restored backup?)", len(have))
            for key, mine in have.items():
                if theirs and key not in seen and not mine["access_dirty"] and not _just_written(key):
                    conn.execute("DELETE FROM week_status WHERE id = ?", (mine["id"],))     # removed in Access
        return {"rows": len(theirs)}
    finally:
        conn.close()
