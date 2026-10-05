"""
Cross-check timesheet.db against MS Access.

Access is the system of record for hours and clock punches; timesheet.db is the
Hub's working copy that the screens read. This module proves the two agree:

  * verify_queue_row()  - runs after every write-through push: reads the record
                          it just filed back out of Access and compares it with
                          timesheet.db. Logs, never raises.
  * reconcile()         - the full report, for a date range: every employee-week
                          and every clock day, matched or not. Read-only on both
                          sides.

What "agree" means
------------------
Timesheet week   same number of lines, and the same hours on each of the seven
                 days (summed across lines). Job/service-item identity is not
                 compared by name because Access stores ids; per-day sums plus
                 the line count is what payroll depends on, and a mislabelled
                 line with the right hours does not change anyone's pay.
Clock day        same clock-in and clock-out (to the minute) and the same
                 duration (to 0.01h) in T_TimeSheetClocking, and a matching row
                 present in T_EmployeeClocking.

Anything in timesheet.db that is not yet in Access because it is still in the
retry queue is reported separately (`queued`), not as a mismatch: it is late,
not wrong.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

import config  # noqa: F401 - puts the repo root on sys.path for Timesheet
from Timesheet import db as tdb
from Timesheet import weeks

log = logging.getLogger("hub.reconcile")

DAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")
ACCESS_DAY_COLS = (
    "Time_Sunday", "Time_Monday", "Time_Tuesday", "Time_Wednesday",
    "Time_Thursday", "Time_Friday", "Time_Saturday",
)
DEFAULT_LOOKBACK_DAYS = 28

# Access's engine keeps a read cache and, for about 5 s after another connection
# commits, may still show the old row (measured: a committed insert stayed
# invisible to a second connection for 5.1 s). A comparison made inside that
# window can report a difference that is not there, so anything that looks wrong
# is looked at again after the cache has expired and only reported if it persists.
ACCESS_CACHE_SECONDS = 5.0


# ── small helpers ────────────────────────────────────────────────────────────

def _r(x) -> float:
    return round(float(x or 0), 2)


def _minute(dt: Optional[datetime]) -> Optional[str]:
    return dt.strftime("%Y-%m-%d %H:%M") if isinstance(dt, datetime) else None


def _iso_minute(s: Optional[str]) -> Optional[str]:
    if not s:
        return None
    return datetime.fromisoformat(s).strftime("%Y-%m-%d %H:%M")


def cutover_date() -> Optional[date]:
    """First day Access became the record for hours (timesheet.db setting)."""
    raw = tdb.get_setting("access_cutover")
    try:
        return date.fromisoformat(raw) if raw else None
    except ValueError:
        return None


def _access():
    from access_bridge_test import get_connection
    return get_connection()


def _contact_ids(tconn) -> Dict[str, Optional[int]]:
    return {r["name"]: r["contact_id"] for r in tconn.execute("SELECT name, contact_id FROM employees")}


def _week_key(contact_id: int, week_start: date) -> str:
    return f"{contact_id}_{week_start.strftime('%y')}_{weeks.week_number(week_start)}"


# ── one employee-week ────────────────────────────────────────────────────────

def sqlite_week(tconn, employee: str, week_start: date) -> Dict[str, Any]:
    rows = tconn.execute(
        "SELECT " + ", ".join(DAYS) + " FROM entries WHERE employee = ? AND week_start = ?",
        (employee, week_start.isoformat()),
    ).fetchall()
    return {"lines": len(rows), "days": [_r(sum(r[d] or 0 for r in rows)) for d in DAYS]}


def access_week(aconn, key: str) -> Dict[str, Any]:
    cur = aconn.cursor()
    header = cur.execute("SELECT COUNT(*) FROM T_TimeSheetList WHERE EmpID_YY_WK = ?", (key,)).fetchone()[0]
    rows = cur.execute(
        "SELECT " + ", ".join(ACCESS_DAY_COLS) + " FROM T_TimeSheetDetails WHERE EmpID_YY_WK = ?",
        (key,),
    ).fetchall()
    cur.close()
    return {
        "header": int(header), "lines": len(rows),
        "days": [_r(sum((r[i] or 0) for r in rows)) for i in range(7)],
    }


def _week_diff(sq: Dict[str, Any], ac: Dict[str, Any]) -> Optional[str]:
    if ac["lines"] == 0 and sq["lines"] == 0:
        return None
    if ac["lines"] != sq["lines"]:
        return f"line count: timesheet.db {sq['lines']} vs Access {ac['lines']}"
    for i, (a, b) in enumerate(zip(sq["days"], ac["days"])):
        if abs(a - b) > 0.005:
            return f"{DAYS[i]} hours: timesheet.db {a} vs Access {b}"
    return None


# ── one clock day ────────────────────────────────────────────────────────────

def access_clock_day(aconn, contact_id: int, day: date) -> Dict[str, Any]:
    d = datetime(day.year, day.month, day.day)
    cur = aconn.cursor()
    ts = cur.execute(
        "SELECT Clock_In, Clock_Out, Duration FROM T_TimeSheetClocking "
        "WHERE Employee_ID = ? AND Dt_Date = ? ORDER BY ID", (contact_id, d)
    ).fetchall()
    ec = cur.execute(
        "SELECT COUNT(*) FROM T_EmployeeClocking WHERE Employee_ID = ? AND Clock_Date = ?",
        (contact_id, d),
    ).fetchone()[0]
    cur.close()
    first = ts[0] if ts else None
    return {
        "rows": len(ts),
        "clock_in": _minute(first[0]) if first else None,
        "clock_out": _minute(first[1]) if first else None,
        "duration": None if not first or first[2] is None else _r(first[2]),
        "employee_clocking_rows": int(ec),
    }


def sqlite_clock_day(row) -> Dict[str, Any]:
    return {
        "clock_in": _iso_minute(row["clock_in"]),
        "clock_out": _iso_minute(row["clock_out"]),
        "duration": None if row["duration"] is None else _r(row["duration"]),
    }


def _clock_diff(sq: Dict[str, Any], ac: Dict[str, Any]) -> Optional[str]:
    if ac["rows"] == 0:
        return "no row in T_TimeSheetClocking"
    if ac["rows"] > 1:
        return f"{ac['rows']} rows in T_TimeSheetClocking for one day"
    for f in ("clock_in", "clock_out"):
        if sq[f] != ac[f]:
            return f"{f}: timesheet.db {sq[f]} vs Access {ac[f]}"
    if sq["duration"] != ac["duration"] and not (
        sq["duration"] is not None and ac["duration"] is not None
        and abs(sq["duration"] - ac["duration"]) <= 0.011
    ):
        return f"duration: timesheet.db {sq['duration']} vs Access {ac['duration']}"
    if ac["employee_clocking_rows"] == 0:
        return "no row in T_EmployeeClocking"
    return None


# ── per-write verification ───────────────────────────────────────────────────

def _remember(ok: bool, note: str) -> None:
    """Keep the last verification outcome where the console can show it."""
    try:
        from database import get_setting, set_setting
        checked = int(get_setting("ts_verify_checked", "0") or 0) + 1
        set_setting("ts_verify_checked", checked)
        if not ok:
            bad = int(get_setting("ts_verify_mismatches", "0") or 0) + 1
            set_setting("ts_verify_mismatches", bad)
            set_setting("ts_verify_last_mismatch", f"{datetime.now().isoformat(timespec='seconds')} {note}")
    except Exception:  # noqa: BLE001 - bookkeeping must never disturb a sync
        pass


def verify_queue_row(row, res: Dict[str, Any]) -> Optional[str]:
    """First check right after the write; a mismatch is confirmed later (see _recheck)."""
    return _verify_once(row, res, schedule_recheck=True)


def _verify_once(row, res: Dict[str, Any], schedule_recheck: bool = False) -> Optional[str]:
    """
    Compare what a just-synced queue row put in Access with timesheet.db.
    Returns None when they agree, otherwise the difference. Logs either way.
    """
    ttype = (row["transaction_type"] or "").lower()
    try:
        payload = json.loads(row["payload"])
    except Exception:  # noqa: BLE001
        return None
    employee = payload.get("employee")
    # A newer save for the same week/day is already queued behind this one, so
    # timesheet.db has moved on from what this row filed. Comparing now would
    # flag a healthy sequence of quick edits; the newer row gets its own check.
    field, value = (("week_start", str(payload.get("week_start"))[:10]) if ttype == "timesheet"
                    else ("work_date", str(payload.get("work_date"))[:10]))
    if _queue_state(employee, ttype, field, value) == "pending":
        return None
    tconn = tdb.get_connection()
    aconn = _access()
    try:
        if ttype == "timesheet":
            ws = weeks.week_start(date.fromisoformat(str(payload["week_start"])[:10]))
            cid = payload.get("employee_contact_id") or _contact_ids(tconn).get(employee)
            if cid is None:
                return None
            diff = _week_diff(sqlite_week(tconn, employee, ws), access_week(aconn, _week_key(int(cid), ws)))
            where = f"{employee} week {ws}"
        elif ttype == "clock":
            day = date.fromisoformat(str(payload["work_date"])[:10])
            r = tconn.execute(
                "SELECT clock_in, clock_out, duration FROM clock_events WHERE employee = ? AND work_date = ?",
                (employee, day.isoformat()),
            ).fetchone()
            cid = res.get("detail", {}).get("employee_id") or _contact_ids(tconn).get(employee)
            if r is None or cid is None:
                return None
            diff = _clock_diff(sqlite_clock_day(r), access_clock_day(aconn, int(cid), day))
            where = f"{employee} clock {day}"
        else:
            return None
    finally:
        tconn.close()
        try:
            aconn.close()
        except Exception:
            pass

    if not schedule_recheck:
        return diff
    if diff:
        # Possibly just the read cache; look again once it has expired, in the
        # background so the next queued write is not held up behind a sleep.
        log.info("verify: %s looks different (%s); re-checking after the Access cache expires", where, diff)
        threading.Timer(ACCESS_CACHE_SECONDS + 1.0, _recheck, args=(row, res, where)).start()
        return diff
    log.info("verify ok: %s", where)
    _remember(True, "")
    return None


def _recheck(row, res, where) -> None:
    """Second look at a write that did not match; this answer is the one that counts."""
    try:
        diff = _verify_once(row, res)
    except Exception as e:  # noqa: BLE001
        log.warning("verify re-check failed for %s: %s", where, e)
        return
    if diff:
        log.warning("VERIFY MISMATCH %s: %s", where, diff)
    else:
        log.info("verify ok after re-check: %s", where)
    _remember(diff is None, f"{where}: {diff}" if diff else "")


# ── full report ──────────────────────────────────────────────────────────────

def _queue_state(employee: str, ttype: str, field: str, value: str) -> Optional[str]:
    """'pending' / 'needs_review' if the retry queue still holds this record."""
    try:
        from database import get_db_connection
        conn = get_db_connection()
        try:
            r = conn.execute(
                f"SELECT status FROM pending_transactions WHERE transaction_type = ? "
                f"AND employee_name = ? AND json_extract(payload, '$.{field}') = ? "
                f"AND status IN ('pending','needs_review') ORDER BY id DESC LIMIT 1",
                (ttype, employee, value),
            ).fetchone()
            return r["status"] if r else None
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return None


def reconcile(since: Optional[date] = None, until: Optional[date] = None,
              employee: Optional[str] = None, _recheck_pass: bool = True) -> Dict[str, Any]:
    """Read-only comparison of timesheet.db and Access over [since, until].

    If the first pass finds differences, the whole comparison is repeated once
    after Access's read cache has expired and THAT result is returned
    (`rechecked: True`), so a stale read is never reported as a real mismatch."""
    first = _reconcile_once(since, until, employee)
    if _recheck_pass and (first["mismatches"] or first["only_in_access"]):
        time.sleep(ACCESS_CACHE_SECONDS + 1.0)
        second = _reconcile_once(since, until, employee)
        second["rechecked"] = True
        second["first_pass_differences"] = len(first["mismatches"]) + len(first["only_in_access"])
        return second
    first["rechecked"] = False
    return first


def _reconcile_once(since: Optional[date] = None, until: Optional[date] = None,
                    employee: Optional[str] = None) -> Dict[str, Any]:
    since = since or cutover_date() or (date.today() - timedelta(days=DEFAULT_LOOKBACK_DAYS))
    until = until or date.today()
    since_week = weeks.week_start(since)

    report: Dict[str, Any] = {
        "since": since.isoformat(), "until": until.isoformat(),
        "weeks_checked": 0, "weeks_match": 0,
        "clock_days_checked": 0, "clock_days_match": 0,
        "mismatches": [], "queued": [], "unmapped": [], "only_in_access": [],
    }

    tconn = tdb.get_connection()
    aconn = _access()
    try:
        cids = _contact_ids(tconn)
        name_by_cid = {v: k for k, v in cids.items() if v is not None}

        # -- timesheet weeks
        wsql = ("SELECT DISTINCT employee, week_start FROM entries "
                "WHERE week_start >= ? AND week_start <= ?")
        wparams: List[Any] = [since_week.isoformat(), until.isoformat()]
        if employee:
            wsql += " AND employee = ?"
            wparams.append(employee)
        seen_keys = set()
        for r in tconn.execute(wsql + " ORDER BY week_start, employee", wparams):
            name, ws = r["employee"], date.fromisoformat(r["week_start"])
            cid = cids.get(name)
            if cid is None:
                if name not in report["unmapped"]:
                    report["unmapped"].append(name)
                continue
            key = _week_key(int(cid), ws)
            seen_keys.add(key)
            report["weeks_checked"] += 1
            diff = _week_diff(sqlite_week(tconn, name, ws), access_week(aconn, key))
            if diff is None:
                report["weeks_match"] += 1
                continue
            state = _queue_state(name, "timesheet", "week_start", ws.isoformat())
            entry = {"kind": "timesheet", "employee": name, "week_start": ws.isoformat(), "detail": diff}
            (report["queued"] if state else report["mismatches"]).append(
                {**entry, "queue": state} if state else entry)

        # -- clock days
        csql = ("SELECT employee, work_date, clock_in, clock_out, duration FROM clock_events "
                "WHERE work_date >= ? AND work_date <= ? AND clock_out IS NOT NULL")
        cparams: List[Any] = [since.isoformat(), until.isoformat()]
        if employee:
            csql += " AND employee = ?"
            cparams.append(employee)
        for r in tconn.execute(csql + " ORDER BY work_date, employee", cparams):
            name = r["employee"]
            cid = cids.get(name)
            if cid is None:
                if name not in report["unmapped"]:
                    report["unmapped"].append(name)
                continue
            day = date.fromisoformat(r["work_date"])
            report["clock_days_checked"] += 1
            diff = _clock_diff(sqlite_clock_day(r), access_clock_day(aconn, int(cid), day))
            if diff is None:
                report["clock_days_match"] += 1
                continue
            state = _queue_state(name, "clock", "work_date", day.isoformat())
            entry = {"kind": "clock", "employee": name, "date": day.isoformat(), "detail": diff}
            (report["queued"] if state else report["mismatches"]).append(
                {**entry, "queue": state} if state else entry)

        # -- weeks that exist in Access for the window but not in timesheet.db
        cur = aconn.cursor()
        for key, cid, wk_st in cur.execute(
            "SELECT EmpID_YY_WK, Employee_ID, Wk_St_Date FROM T_TimeSheetList "
            "WHERE Wk_St_Date >= ? AND Wk_St_Date <= ?",
            (datetime(since_week.year, since_week.month, since_week.day),
             datetime(until.year, until.month, until.day)),
        ).fetchall():
            if key and key not in seen_keys and (not employee or name_by_cid.get(cid) == employee):
                acc = access_week(aconn, key)
                if acc["lines"]:
                    report["only_in_access"].append({
                        "employee": name_by_cid.get(cid, f"contact {cid}"),
                        "week_start": wk_st.date().isoformat() if wk_st else None,
                        "key": key, "lines": acc["lines"], "days": acc["days"],
                    })
        cur.close()
    finally:
        tconn.close()
        try:
            aconn.close()
        except Exception:
            pass

    report["ok"] = not report["mismatches"] and not report["only_in_access"]
    return report


def format_report(rep: Dict[str, Any]) -> str:
    L = [
        f"Reconciliation {rep['since']} .. {rep['until']}",
        f"  timesheet weeks : {rep['weeks_match']}/{rep['weeks_checked']} match",
        f"  clock days      : {rep['clock_days_match']}/{rep['clock_days_checked']} match",
        f"  still queued    : {len(rep['queued'])}   (late, retried automatically)",
        f"  MISMATCHES      : {len(rep['mismatches'])}",
        f"  only in Access  : {len(rep['only_in_access'])}",
        f"  unmapped people : {', '.join(rep['unmapped']) or 'none'}",
    ]
    for m in rep["mismatches"]:
        L.append(f"    ! {m['kind']:9} {m['employee']:14} {m.get('week_start') or m.get('date')}  {m['detail']}")
    for m in rep["queued"][:20]:
        L.append(f"    ~ {m['kind']:9} {m['employee']:14} {m.get('week_start') or m.get('date')}  queue={m['queue']}")
    for m in rep["only_in_access"]:
        L.append(f"    ? only in Access: {m['employee']} {m['week_start']} ({m['lines']} lines)")
    L.append("RESULT: " + ("OK - timesheet.db and Access agree" if rep["ok"] else "DIFFERENCES FOUND"))
    return "\n".join(L)
