"""
Timesheet lines typed or changed directly in Access reach the Hub.

A week entered in the Hub is written to Access at once. The other direction was missing: hours changed in Access (a corrected line, a week
entered in the Access form) never showed on the Hub's screens, reports or exports. Now every refresh compares the recent weeks (the last 10)
in Access with the Hub's copy, and a week that differs is taken from Access.

Care taken
  * Access is the record, so it wins, but never over a week the Hub has not finished sending: a week with a pending change in the queue, or saved
    in the Hub in the last two minutes (Access can show the old rows for a few seconds after a write), is left alone.
  * A week is compared line by line (job, service item, notes, the seven days, bank/pay status). Only a real difference changes anything.
  * Only weeks that exist in Access are looked at, and only the recent ones. A Hub week Access does not have is left as it is (it may be on its way).
  * A person with two Hub logins on one contact is matched to the login that already has lines that week, else the first.
  * Weeks whose person is not linked to an Access contact, or whose job or service item has no name, are counted and skipped.
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from typing import Any, Optional

import config
from email_access import EmailConfigUnavailable

logger = logging.getLogger("hub.entries_access")

WEEKS_BACK = 10
RECENT_SECONDS = 120
DAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")
ACCESS_DAYS = ("Time_Sunday", "Time_Monday", "Time_Tuesday", "Time_Wednesday", "Time_Thursday", "Time_Friday", "Time_Saturday")


def _f(v: Any) -> float:
    try:
        return round(float(v or 0), 2)
    except (TypeError, ValueError):
        return 0.0


class AccessBackend:
    """The real thing: pyodbc against the company database."""

    def _conn(self):
        from access_bridge_test import get_connection
        try:
            return get_connection()
        except Exception as e:  # noqa: BLE001
            raise EmailConfigUnavailable(f"Access is not reachable: {e}") from e

    def read(self, since: date) -> list:
        """[{contact_id, week_start, key, lines: [{job, service_item, notes, sun..sat, status}]}] for weeks starting on or after `since`."""
        conn = self._conn()
        try:
            cur = conn.cursor()
            when = datetime(since.year, since.month, since.day)
            try:
                heads = cur.execute("SELECT Employee_ID, Wk_St_Date, EmpID_YY_WK FROM T_TimeSheetList WHERE Wk_St_Date >= ?", (when,)).fetchall()
                try:
                    lines = cur.execute("SELECT EmpID_YY_WK, Project_ID, ServiceItem_ID, Notes, " + ", ".join(ACCESS_DAYS) +
                                        ", Status FROM T_TimeSheetDetails WHERE Wk_St_Date >= ?", (when,)).fetchall()
                except Exception:  # noqa: BLE001 - an older table without Status
                    lines = [tuple(r) + ("",) for r in cur.execute("SELECT EmpID_YY_WK, Project_ID, ServiceItem_ID, Notes, " + ", ".join(ACCESS_DAYS) +
                                                                  " FROM T_TimeSheetDetails WHERE Wk_St_Date >= ?", (when,)).fetchall()]
            except Exception as e:  # noqa: BLE001
                raise EmailConfigUnavailable(f"The timesheet tables could not be read: {e}") from e
            jobs = {int(r[0]): (r[1] or "").strip() for r in cur.execute("SELECT ID, Company FROM T_Contacts").fetchall() if r[0] is not None}
            items = {int(r[0]): (r[1] or "").strip() for r in cur.execute("SELECT ID, ServiceItem FROM T_TimeSheetServiceItems").fetchall() if r[0] is not None}
            by_key: dict = {}
            for emp, wk, key in heads:
                if emp is None or wk is None or not key:
                    continue
                d = wk.date() if isinstance(wk, datetime) else date.fromisoformat(str(wk)[:10])
                by_key[str(key).strip().lower()] = {"contact_id": int(emp), "week_start": d.isoformat(), "key": str(key).strip(), "lines": []}
            for r in lines:
                w = by_key.get(str(r[0] or "").strip().lower())
                if w is None:
                    continue
                w["lines"].append({"job": jobs.get(int(r[1]), "") if r[1] is not None else "", "service_item": items.get(int(r[2]), "") if r[2] is not None else "",
                                   "notes": (r[3] or "").strip(), **{d: _f(v) for d, v in zip(DAYS, r[4:11])},
                                   "status": (r[11] or "").strip() if len(r) > 11 else ""})
            return list(by_key.values())
        finally:
            conn.close()


class MemoryBackend:
    """The same interface held in memory, for tests."""

    def __init__(self, weeks=None):
        self.weeks = [dict(w) for w in (weeks or [])]
        self.down = False

    def read(self, since: date) -> list:
        if self.down:
            raise EmailConfigUnavailable("Access is not reachable")
        return [dict(w) for w in self.weeks if w["week_start"] >= since.isoformat()]


_override = None


def set_backend(backend) -> None:
    """Tests (and nothing else) swap the Access layer."""
    global _override
    _override = backend


def get_backend():
    if _override is not None:
        return _override
    if not config.ACCESS_DB_PATH:
        return None
    return AccessBackend()


def _norm(lines: list) -> list:
    return sorted((" ".join((x.get("job") or "").split()).lower(), " ".join((x.get("service_item") or "").split()).lower(),
                   (x.get("notes") or "").strip(), *[_f(x.get(d)) for d in DAYS], (x.get("status") or "").strip().lower())
                  for x in lines if (x.get("job") or "").strip() or any(_f(x.get(d)) for d in DAYS))


def _waiting() -> set:
    """(employee, week) pairs with a change still on its way to Access."""
    out: set = set()
    try:
        from database import get_db_connection
        c = get_db_connection()
        try:
            for r in c.execute("SELECT employee_name, payload FROM pending_transactions WHERE transaction_type = 'timesheet' AND synced = 0"):
                try:
                    out.add((str(r["employee_name"]).strip().lower(), str(json.loads(r["payload"]).get("week_start"))[:10]))
                except Exception:  # noqa: BLE001
                    continue
        finally:
            c.close()
    except Exception:  # noqa: BLE001
        logger.warning("could not read the timesheet queue", exc_info=True)
    return out


def sync_cache(weeks_back: int = WEEKS_BACK) -> Optional[dict]:
    """Bring recent weeks changed in Access into the Hub. Returns the counts, or None when there is no Access."""
    backend = get_backend()
    if backend is None:
        return None
    from Timesheet import db as tdb
    from Timesheet import timesheets, weeks as wk
    since = wk.week_start(date.today()) - timedelta(days=7 * weeks_back)
    try:
        access_weeks = backend.read(since)
    except EmailConfigUnavailable as e:
        logger.info("timesheet lines pull skipped: %s", e)
        return None
    res = {"read": len(access_weeks), "same": 0, "adopted": 0, "waiting": 0, "unlinked": 0, "skipped": 0}
    waiting = _waiting()
    conn = tdb.get_connection()
    try:
        names: dict[int, list[str]] = {}
        for r in conn.execute("SELECT name, contact_id FROM employees WHERE contact_id IS NOT NULL ORDER BY active DESC, emp_id"):
            names.setdefault(int(r["contact_id"]), []).append(r["name"])
        now = datetime.now()
        for w in access_weeks:
            logins = names.get(w["contact_id"])
            if not logins:
                res["unlinked"] += 1
                continue
            ws = w["week_start"]
            mine = [r["employee"] for r in conn.execute("SELECT DISTINCT employee FROM entries WHERE week_start = ? AND employee IN (%s)" % ",".join("?" * len(logins)),
                                                        (ws, *logins))]
            emp = mine[0] if mine else logins[0]
            hub = [dict(r) for r in conn.execute("SELECT job, service_item, notes, sun, mon, tue, wed, thu, fri, sat, status, updated_at FROM entries "
                                                 "WHERE employee = ? AND week_start = ?", (emp, ws))]
            if _norm(hub) == _norm(w["lines"]):
                res["same"] += 1
                continue
            if hub and not [x for x in w["lines"] if any(_f(x.get(d)) for d in DAYS)]:
                res["skipped"] += 1                       # Access has the week's header but no hours: not taken as "the week was emptied" (it could be mid-write)
                continue
            recent = any(h.get("updated_at") and (now - datetime.fromisoformat(str(h["updated_at"]))).total_seconds() < RECENT_SECONDS for h in hub)
            if (emp.strip().lower(), ws) in waiting or recent:
                res["waiting"] += 1
                continue
            if any(not (x.get("job") and x.get("service_item")) for x in w["lines"] if any(_f(x.get(d)) for d in DAYS)):
                res["skipped"] += 1                       # a line with hours but no job or service item name cannot be shown
                continue
            week_date = date.fromisoformat(ws)
            emp_id = timesheets.employee_id(conn, emp)
            iso_now = now.isoformat(timespec="seconds")
            with conn:
                conn.execute("DELETE FROM entries WHERE employee = ? AND week_start = ?", (emp, ws))
                for i, x in enumerate([x for x in w["lines"] if x.get("job")]):
                    total = round(sum(_f(x.get(d)) for d in DAYS), 2)
                    conn.execute(
                        "INSERT INTO entries (id, employee, job, service_item, notes, sun, mon, tue, wed, thu, fri, sat, total, week_start, week_no, year, "
                        "status, created_at, updated_at) VALUES (?,?,?,?,?, ?,?,?,?,?,?,?,?, ?,?,?,?, ?,?)",
                        (timesheets._next_id(conn, emp_id or "AC", i, now), emp, x["job"], x["service_item"], x.get("notes") or "",
                         *[_f(x.get(d)) for d in DAYS], total, ws, wk.week_number(week_date), wk.week_year(week_date), x.get("status") or "", iso_now, iso_now))
            res["adopted"] += 1
            logger.info("timesheet week of %s (%s) taken from Access: %d line(s)", emp, ws, len(w["lines"]))
    finally:
        conn.close()
    return res
