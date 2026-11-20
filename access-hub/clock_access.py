"""
Clock punches are recorded in Access (T_TimeSheetClocking, and the client's own T_EmployeeClocking). The Hub keeps a quick copy
(timesheet.db clock_events) that the worker's clock log, the supervisor's Clock log and the hour checks read.

Until now punches only travelled one way (Hub -> Access), so a punch typed straight into Access, or one the Hub never filed, never
showed on the Hub's clock log. This pulls them back: every refresh reads the clock tables and makes the Hub's copy agree with Access.

Rules
  * Access is the record: a day that differs is brought in line with Access.
  * A day still waiting in the Hub's queue to be written to Access is left alone (it is late, not wrong), and so is a punch the
    Hub saved in the last few seconds (Access can show the old value for a moment).
  * T_TimeSheetClocking is the Hub's own table and wins; T_EmployeeClocking fills in days it has no row for (the client's history,
    and anything entered on the Access form). That table keeps times of day on Access's zero date and Time_Worked in days.
  * Punches of people the Hub has no timesheet worker for (no link to an Access contact) cannot be named; they are counted, not lost.
  * Nothing is deleted from the Hub's copy.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import date, datetime, timedelta
from typing import Any, Optional

import config
from email_access import EmailConfigUnavailable

logger = logging.getLogger("hub.clock_access")

RECENT_SECONDS = 30


def _iso(dt: Any) -> Optional[str]:
    if dt is None:
        return None
    if isinstance(dt, datetime):
        return dt.replace(microsecond=0).isoformat(timespec="seconds")
    return str(dt).replace(" ", "T")[:19]


def _day(v: Any) -> Optional[str]:
    if v is None:
        return None
    return v.strftime("%Y-%m-%d") if isinstance(v, (datetime, date)) else str(v)[:10]


def _on_day(day: str, tod: Any) -> Optional[str]:
    """A time of day (Access stores it on 1899-12-30) placed on its working day."""
    if tod is None or not isinstance(tod, datetime):
        return None
    base = date.fromisoformat(day)
    return datetime(base.year, base.month, base.day, tod.hour, tod.minute, tod.second).isoformat(timespec="seconds")


class AccessBackend:
    """The real thing: pyodbc against the company database."""

    def _conn(self):
        from access_bridge_test import get_connection
        try:
            return get_connection()
        except Exception as e:  # noqa: BLE001
            raise EmailConfigUnavailable(f"Access is not reachable: {e}") from e

    def read(self, since: Optional[date] = None) -> list:
        conn = self._conn()
        try:
            cur = conn.cursor()
            out: dict = {}
            try:
                sql = "SELECT Employee_ID, Dt_Date, Clock_In, Clock_Out, Lunch, Duration FROM T_TimeSheetClocking"
                args: tuple = ()
                if since:
                    sql += " WHERE Dt_Date >= ?"
                    args = (datetime(since.year, since.month, since.day),)
                for r in cur.execute(sql + " ORDER BY ID", args).fetchall():
                    day = _day(r[1])
                    if r[0] is None or not day:
                        continue
                    out[(int(r[0]), day)] = {
                        "contact_id": int(r[0]), "work_date": day, "clock_in": _iso(r[2]), "clock_out": _iso(r[3]),
                        "no_lunch": 0 if r[4] in (True, 1, None) else 1, "duration": None if r[5] is None else round(float(r[5]), 2),
                        "source": "T_TimeSheetClocking"}
            except Exception as e:  # noqa: BLE001 - the Hub's clock table is missing: nothing to compare with
                raise EmailConfigUnavailable(f"T_TimeSheetClocking could not be read: {e}") from e
            try:
                sql = "SELECT Employee_ID, Clock_Date, [Clock-In], [Clock-Out], Time_Worked FROM T_EmployeeClocking"
                args = ()
                if since:
                    sql += " WHERE Clock_Date >= ?"
                    args = (datetime(since.year, since.month, since.day),)
                for r in cur.execute(sql + " ORDER BY ID", args).fetchall():
                    day = _day(r[1])
                    if r[0] is None or not day or (int(r[0]), day) in out:
                        continue
                    cin, cout = _on_day(day, r[2]), _on_day(day, r[3])
                    if not (cin or cout):
                        continue
                    hours = None if r[4] is None else round(float(r[4]) * 24.0, 2)
                    out[(int(r[0]), day)] = {
                        "contact_id": int(r[0]), "work_date": day, "clock_in": cin, "clock_out": cout,
                        "no_lunch": 0, "duration": hours, "source": "T_EmployeeClocking"}
            except Exception as e:  # noqa: BLE001 - this table is the client's own: fine if it is not there
                logger.info("T_EmployeeClocking not read: %s", e)
            return list(out.values())
        finally:
            conn.close()


class MemoryBackend:
    """The same interface held in memory, for tests."""

    def __init__(self, rows=None):
        self.rows = [dict(r) for r in (rows or [])]
        self.down = False

    def read(self, since: Optional[date] = None) -> list:
        if self.down:
            raise EmailConfigUnavailable("Access is not reachable")
        return [dict(r) for r in self.rows if not since or r["work_date"] >= since.isoformat()]


_override = None


def set_backend(backend) -> None:
    """Tests (and nothing else) swap the Access layer."""
    global _override
    _override = backend


def get_backend():
    """The Access layer, or None when the Hub's own copy is the record (no Access configured)."""
    if _override is not None:
        return _override
    if not config.ACCESS_DB_PATH:
        return None
    return AccessBackend()


def _waiting_in_queue() -> set:
    """(employee, day) pairs whose punch is still in the queue to Access."""
    waiting: set = set()
    try:
        from database import get_db_connection
        c = get_db_connection()
        try:
            for r in c.execute("SELECT employee_name, payload FROM pending_transactions "
                               "WHERE transaction_type = 'clock' AND synced = 0"):
                try:
                    waiting.add((str(r["employee_name"]).strip().lower(), str(json.loads(r["payload"]).get("work_date"))[:10]))
                except Exception:  # noqa: BLE001 - one unreadable row must not hide the rest
                    continue
        finally:
            c.close()
    except Exception:  # noqa: BLE001
        logger.warning("could not read the clock queue", exc_info=True)
    return waiting


RECENT_DAYS = 120            # a normal refresh looks at the last 120 days; the whole history is read at start-up and then once a day
FULL_EVERY_SECONDS = 24 * 3600
_last_full = 0.0


def sync_cache(since: Optional[date] = None, full: bool = False) -> Optional[dict]:
    """Make the Hub's clock copy agree with Access. Returns the counts, or None when there is no Access."""
    global _last_full
    backend = get_backend()
    if backend is None:
        return None
    if since is None and not full and time.monotonic() - _last_full < FULL_EVERY_SECONDS and _last_full:
        since = date.today() - timedelta(days=RECENT_DAYS)
    is_full = since is None
    try:
        rows = backend.read(since)
    except EmailConfigUnavailable as e:
        logger.info("clock pull skipped: %s", e)
        return None
    from Timesheet import db as tdb, timesheets as tsheets
    conn = tdb.get_connection()
    waiting = _waiting_in_queue()
    res = {"read": len(rows), "added": 0, "updated": 0, "unchanged": 0, "unmapped": 0, "waiting": 0}
    try:
        names = {}
        for r in conn.execute("SELECT name, contact_id FROM employees WHERE contact_id IS NOT NULL ORDER BY active DESC, name"):
            names.setdefault(int(r["contact_id"]), r["name"])
        now = datetime.now().replace(microsecond=0)
        conn.execute("BEGIN IMMEDIATE")
        for a in rows:
            name = names.get(a["contact_id"])
            if name is None:
                res["unmapped"] += 1
                continue
            if (name.lower(), a["work_date"]) in waiting:
                res["waiting"] += 1
                continue
            cur = conn.execute("SELECT id, clock_in, clock_out, no_lunch, duration, updated_at FROM clock_events "
                               "WHERE employee = ? AND work_date = ?", (name, a["work_date"])).fetchone()
            dur = a["duration"]
            if dur is None and a["clock_in"] and a["clock_out"]:
                try:
                    span = (datetime.fromisoformat(a["clock_out"]) - datetime.fromisoformat(a["clock_in"])).total_seconds() / 3600
                    dur = round(max(0.0, span - (0 if a["no_lunch"] else 0.5)), 2)
                except ValueError:
                    dur = None
            if cur is None:
                nid = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM clock_events").fetchone()[0]
                conn.execute("INSERT INTO clock_events (id, employee, work_date, clock_in, clock_out, no_lunch, duration, updated_at) "
                             "VALUES (?,?,?,?,?,?,?,?)",
                             (nid, name, a["work_date"], a["clock_in"], a["clock_out"], a["no_lunch"], dur, now.isoformat()))
                res["added"] += 1
                continue
            same = ((cur["clock_in"] or "")[:16] == (a["clock_in"] or "")[:16] and (cur["clock_out"] or "")[:16] == (a["clock_out"] or "")[:16]
                    and (cur["duration"] is None) == (dur is None) and (dur is None or abs(float(cur["duration"]) - dur) < 0.005))
            if same:
                res["unchanged"] += 1
                continue
            try:
                if cur["updated_at"] and time.time() - datetime.fromisoformat(str(cur["updated_at"])).timestamp() < RECENT_SECONDS:
                    res["waiting"] += 1
                    continue
            except ValueError:
                pass
            conn.execute("UPDATE clock_events SET clock_in = ?, clock_out = ?, no_lunch = ?, duration = ?, updated_at = ? WHERE id = ?",
                         (a["clock_in"], a["clock_out"], a["no_lunch"], dur, now.isoformat(), cur["id"]))
            for field, old, new in (("in", cur["clock_in"], a["clock_in"]), ("out", cur["clock_out"], a["clock_out"])):
                if (old or "")[:16] != (new or "")[:16]:         # a change made in Access: kept in the Hub's punch history
                    tsheets.log_clock_change(conn, name, a["work_date"], "edit", field, old, new, source="access-sync", actor="Access",
                                             at=now.isoformat())
            res["updated"] += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    if is_full:
        _last_full = time.monotonic()
    if res["added"] or res["updated"]:
        logger.info("clock pull: %s", res)
    return res
