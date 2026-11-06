"""
Weekly sign-off: a worker saves their sheet through the week and submits it when the week ends (from Friday, or the last working
day before it when Friday is a holiday). Submitting is final - nobody approves it - and it locks the sheet. The owner is told, and
a manager (anyone who may edit other people's sheets) can reopen the week for a correction.

States
  open       nothing submitted yet (no row at all counts as open)
  submitted  submitted and locked - nobody changes it until a manager reopens it
  approved   kept only for rows written by an earlier build; treated exactly like submitted
  returned   reopened by a manager - editable again, to be submitted again

The record is kept in Access (T_Timesheet_Weeks, see access-hub/weeks_access.py); this table is the Hub's quick copy.
`unlocked` is a manager's grant to edit a past week directly (a past week is otherwise locked and changed by request).
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from . import db as tdb, holidays, weeks

logger = logging.getLogger("hub.timesheet.weekstatus")

OPEN, SUBMITTED, APPROVED, RETURNED = "open", "submitted", "approved", "returned"
FIELDS = ("employee", "week_start", "status", "unlocked", "submitted_at", "submitted_by", "decided_at", "decided_by",
          "note", "total_hours")


class WeekError(Exception):
    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _stamp() -> str:
    """Change marker with microseconds, so a write to Access never clears the mark of a newer change."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")


def _iso(week: date) -> str:
    return week.isoformat()


def get(conn, employee: str, week: date) -> dict:
    row = conn.execute("SELECT * FROM week_status WHERE employee = ? AND week_start = ?", (employee, _iso(week))).fetchone()
    if row is None:
        return {"id": None, "employee": employee, "week_start": _iso(week), "status": OPEN, "unlocked": 0, "submitted_at": None,
                "submitted_by": None, "decided_at": None, "decided_by": None, "note": None, "total_hours": None}
    return dict(row)


def get_by_id(conn, status_id: int) -> Optional[dict]:
    row = conn.execute("SELECT * FROM week_status WHERE id = ?", (int(status_id),)).fetchone()
    return dict(row) if row else None


def week_total(conn, employee: str, week: date) -> float:
    r = conn.execute("SELECT COALESCE(SUM(total), 0) FROM entries WHERE employee = ? AND week_start = ?",
                     (employee, _iso(week))).fetchone()
    return round(float(r[0] or 0), 2)


def _save(conn, employee: str, week: date, **changes) -> dict:
    """Write the row (creating it if needed) and mark it to be written to Access."""
    cur = get(conn, employee, week)
    cur.update(changes)
    with conn:
        conn.execute(
            "INSERT INTO week_status (employee, week_start, status, unlocked, submitted_at, submitted_by, decided_at, decided_by, "
            "note, total_hours, access_dirty, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,1,?) "
            "ON CONFLICT(employee, week_start) DO UPDATE SET status = excluded.status, unlocked = excluded.unlocked, "
            "submitted_at = excluded.submitted_at, submitted_by = excluded.submitted_by, decided_at = excluded.decided_at, "
            "decided_by = excluded.decided_by, note = excluded.note, total_hours = excluded.total_hours, access_dirty = 1, "
            "updated_at = excluded.updated_at",
            (employee, _iso(week), cur["status"], 1 if cur["unlocked"] else 0, cur["submitted_at"], cur["submitted_by"],
             cur["decided_at"], cur["decided_by"], cur["note"], cur["total_hours"], _stamp()))
    try:
        import weeks_access
        weeks_access.flush()
    except Exception:  # noqa: BLE001 - retried on the next refresh; the Hub already holds the change
        logger.warning("week status not written to Access just now", exc_info=True)
    return get(conn, employee, week)


# ── who may edit ────────────────────────────────────────────────────────────

def can_edit(conn, employee: str, week: date, today: Optional[date] = None) -> tuple[bool, str]:
    """May the sheet be changed directly (by the worker or an editing role)? -> (yes/no, why not)."""
    today = today or date.today()
    st = get(conn, employee, week)
    if st["status"] in (SUBMITTED, APPROVED):
        return False, "This week has been submitted and is locked. Ask a manager to reopen it."
    if week == weeks.week_start(today) or st["unlocked"]:
        return True, ""
    if week > weeks.week_start(today):
        return False, ("This week has not started yet. Hours are entered in the week they are worked; "
                       "you can ask for PTO or Unpaid time off here.")
    return False, "Past weeks are locked and cannot be edited. Ask a manager to unlock this week."


def summary(conn, employee: str, week: date, today: Optional[date] = None) -> dict:
    """What the grid needs to show the sheet's state and which buttons to offer."""
    today = today or date.today()
    st = get(conn, employee, week)
    ok_edit, why = can_edit(conn, employee, week, today)
    opens = holidays.submit_opens(week)
    can_submit = st["status"] in (OPEN, RETURNED) and today >= opens and week <= weeks.week_start(today)
    hint = ""
    if st["status"] in (OPEN, RETURNED) and today < opens and week == weeks.week_start(today):
        hint = "You can submit this week from %s (%s)." % (opens.strftime("%A"), opens.strftime("%b %d").replace(" 0", " "))
        friday = week + timedelta(days=5)
        if opens < friday:
            hint += " %s is %s." % (friday.strftime("%A"), holidays.holiday_name(friday) or "a holiday")
    return {"id": st["id"], "status": st["status"], "unlocked": bool(st["unlocked"]), "submitted_at": st["submitted_at"],
            "submitted_by": st["submitted_by"], "decided_at": st["decided_at"], "decided_by": st["decided_by"], "note": st["note"],
            "can_edit": ok_edit, "locked_reason": "" if ok_edit else why, "can_submit": can_submit, "submit_hint": hint,
            "submit_opens": opens.isoformat()}


# ── actions ─────────────────────────────────────────────────────────────────

def submit(conn, employee: str, week: date, by: str, *, today: Optional[date] = None, on_behalf: bool = False) -> dict:
    """Submit the week. It is final: the sheet is locked from here on (a manager can reopen it)."""
    today = today or date.today()
    st = get(conn, employee, week)
    if st["status"] in (SUBMITTED, APPROVED):
        raise WeekError("This week is already submitted.", 409)
    if week > weeks.week_start(today):
        raise WeekError("That week has not started yet.")
    opens = holidays.submit_opens(week)
    if today < opens:
        raise WeekError("A week can be submitted from %s. It opens on %s." % (opens.strftime("%A"), opens.isoformat()))
    total = week_total(conn, employee, week)
    if total <= 0:
        raise WeekError("There are no hours on this week to submit.")
    return _save(conn, employee, week, status=SUBMITTED, unlocked=0, submitted_at=_now(), submitted_by=by, decided_at=None, decided_by=None,
                 note=None, total_hours=total)


def unlock(conn, employee: str, week: date, by: str) -> dict:
    """A manager reopens a week (submitted or past) so it can be corrected; it is submitted again afterwards."""
    st = get(conn, employee, week)
    changes = {"unlocked": 1}
    if st["status"] in (SUBMITTED, APPROVED):
        changes.update(status=RETURNED, decided_at=_now(), decided_by=by, note="Reopened by %s" % by)
    return _save(conn, employee, week, **changes)


def lock(conn, employee: str, week: date, by: str) -> dict:
    return _save(conn, employee, week, unlocked=0)


# ── overviews ───────────────────────────────────────────────────────────────

def overview(conn, week: date) -> list[dict]:
    """Every active worker's state for one week, with the hours on it."""
    out = []
    for e in conn.execute("SELECT name FROM employees WHERE active = 1 ORDER BY name COLLATE NOCASE").fetchall():
        st = get(conn, e["name"], week)
        out.append({"employee": e["name"], "status": st["status"], "unlocked": bool(st["unlocked"]), "total_hours": week_total(conn, e["name"], week),
                    "submitted_at": st["submitted_at"], "submitted_by": st["submitted_by"], "decided_at": st["decided_at"],
                    "decided_by": st["decided_by"], "note": st["note"], "id": st["id"]})
    return out


def missing(conn, week: date) -> list[dict]:
    """Workers with hours on the week who have not submitted (or had it approved)."""
    return [r for r in overview(conn, week) if r["total_hours"] > 0 and r["status"] in (OPEN, RETURNED)]
