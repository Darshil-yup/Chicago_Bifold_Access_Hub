"""
Deciding a time-off request. The request and its status live in Access (T_Timeoff_logs); this writes the decision
there (status, date decided, Approved_by) and, when approved, puts the hours on the worker's timesheet.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

import timeoff_access
from Timesheet import db as tdb, pto

logger = logging.getLogger("hub.timeoff_requests")


class RequestError(Exception):
    """A request cannot be decided (unknown, already decided, or Access cannot be reached)."""

    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


def waiting(conn) -> list[dict]:
    """Time-off requests nobody has decided yet, oldest first."""
    out = []
    for g in pto.requests(conn, status="pending"):
        login = conn.execute("SELECT name FROM employees WHERE contact_id = ? LIMIT 1", (g["contact_id"],)).fetchone()
        s = conn.execute("SELECT name FROM pto_staff WHERE contact_id = ?", (g["contact_id"],)).fetchone()
        out.append({**g, "employee": g["requested_by"] or (login["name"] if login else (s["name"] if s else "?"))})
    return out


def _book_on_timesheet(conn, employee: str, req: dict) -> list[str]:
    """Add the approved hours to the worker's Time Off line for each week (merging into an existing line)."""
    from Timesheet import timesheets, weeks
    booked = []
    by_week: dict[date, dict[str, float]] = {}
    for iso, hours in req["days"].items():
        d = date.fromisoformat(iso)
        by_week.setdefault(weeks.week_start(d), {})[tdb.DAY_COLUMNS[(d.weekday() + 1) % 7]] = hours
    emp_id = timesheets.employee_id(conn, employee) or "XX"
    now = datetime.now()
    iso_now = now.isoformat(timespec="seconds")
    for week, cells in sorted(by_week.items()):
        same = conn.execute(
            "SELECT id, " + ", ".join(tdb.DAY_COLUMNS) + " FROM entries WHERE employee = ? AND week_start = ? "
            "AND job = 'Time Off' AND service_item = ?", (employee, week.isoformat(), req["item"])).fetchone()
        with conn:
            if same is not None:
                merged = {c: round((same[c] or 0) + cells.get(c, 0.0), 2) for c in tdb.DAY_COLUMNS}
                conn.execute("UPDATE entries SET " + ", ".join(f"{c} = ?" for c in tdb.DAY_COLUMNS) + ", total = ?, updated_at = ? WHERE id = ?",
                             (*[merged[c] for c in tdb.DAY_COLUMNS], round(sum(merged.values()), 2), iso_now, same["id"]))
            else:
                merged = {c: float(cells.get(c, 0.0)) for c in tdb.DAY_COLUMNS}
                conn.execute(
                    "INSERT INTO entries (id, employee, job, service_item, notes, sun, mon, tue, wed, thu, fri, sat, total, "
                    "week_start, week_no, year, status, created_at, updated_at) VALUES (?,?,?,?,?, ?,?,?,?,?,?,?,?, ?,?,?,?, ?,?)",
                    (timesheets._next_id(conn, emp_id, 0, now), employee, "Time Off", req["item"], "",
                     *[merged[c] for c in tdb.DAY_COLUMNS], round(sum(merged.values()), 2),
                     week.isoformat(), weeks.week_number(week), weeks.week_year(week), "", iso_now, iso_now))
        try:
            from console_routes import _resync_week_to_access
            _resync_week_to_access(conn, employee, week.isoformat())
        except Exception:  # noqa: BLE001 - the booking stands; the week is re-queued on the next save
            logger.exception("approved time off booked for %s but the week could not be queued for Access", employee)
        booked.append(week.isoformat())
    return booked


def _unbook_from_timesheet(conn, employee: str, item: str, days: dict) -> list[str]:
    """Take revoked days off the worker's Time Off line (the line goes when nothing is left on it)."""
    from Timesheet import weeks
    by_week: dict[date, dict[str, float]] = {}
    for iso, hours in days.items():
        d = date.fromisoformat(iso)
        by_week.setdefault(weeks.week_start(d), {})[tdb.DAY_COLUMNS[(d.weekday() + 1) % 7]] = hours
    touched = []
    iso_now = datetime.now().isoformat(timespec="seconds")
    for week, cells in sorted(by_week.items()):
        line = conn.execute(
            "SELECT id, " + ", ".join(tdb.DAY_COLUMNS) + " FROM entries WHERE employee = ? AND week_start = ? "
            "AND job = 'Time Off' AND service_item = ?", (employee, week.isoformat(), item)).fetchone()
        if line is None:
            continue
        left = {c: max(0.0, round((line[c] or 0) - cells.get(c, 0.0), 2)) for c in tdb.DAY_COLUMNS}
        with conn:
            if sum(left.values()) <= 0.004:
                conn.execute("DELETE FROM entries WHERE id = ?", (line["id"],))
            else:
                conn.execute("UPDATE entries SET " + ", ".join(f"{c} = ?" for c in tdb.DAY_COLUMNS) + ", total = ?, updated_at = ? WHERE id = ?",
                             (*[left[c] for c in tdb.DAY_COLUMNS], round(sum(left.values()), 2), iso_now, line["id"]))
        try:
            from console_routes import _resync_week_to_access
            _resync_week_to_access(conn, employee, week.isoformat())
        except Exception:  # noqa: BLE001 - the change stands; the week is re-queued on the next save
            logger.exception("revoked time off removed for %s but the week could not be queued for Access", employee)
        touched.append(week.isoformat())
    return touched


ITEM_LABEL = {"pto": "P.T.O.", "sick": "Sick", "auth": "Auth. T.O.", "unpaid": "Unpaid"}
MAX_DAYS = 31


def employee_of(conn, req: dict) -> str:
    """The login name of the worker a request belongs to."""
    name = req.get("requested_by") or ""
    if not name:
        row = conn.execute("SELECT name FROM employees WHERE contact_id = ? LIMIT 1", (req["contact_id"],)).fetchone()
        name = row["name"] if row else ""
    if not name:
        row = conn.execute("SELECT name FROM pto_staff WHERE contact_id = ?", (req["contact_id"],)).fetchone()
        name = row["name"] if row else ""
    return name


def _check_unlocked(conn, employee: str, days) -> None:
    """A week that was submitted is locked: its time off cannot change until a manager reopens it."""
    from Timesheet import weekstatus, weeks
    for wk in sorted({weeks.week_start(date.fromisoformat(d)) for d in days}):
        if weekstatus.get(conn, employee, wk)["status"] in (weekstatus.SUBMITTED, weekstatus.APPROVED):
            raise RequestError(f"The week of {wk.isoformat()} has already been submitted and is locked. "
                               "Ask a manager to reopen it, then change the time off.", 409)


def _owner_ok(conn, worker: str, req: dict) -> bool:
    cid = pto.contact_for_login(conn, worker)
    if cid is None:
        hit = pto.resolve_staff(conn, worker)
        cid = hit["contact_id"] if hit else None
    return cid is not None and req["contact_id"] == cid


def _worker_email(contact_id: int) -> str:
    try:
        backend = timeoff_access.get_backend()
        return (backend.contact_email(contact_id) if backend is not None and hasattr(backend, "contact_email") else "") or ""
    except Exception:  # noqa: BLE001 - an address that cannot be read just means no copy goes to the worker
        logger.exception("could not read the worker's e-mail address")
        return ""


def precheck_replace(worker: str, req: dict, today: date | None = None) -> None:
    """Before a worker's edit of an APPROVED request is sent: all its days (past ones too) must be free to give back, i.e. no week locked."""
    if req["status"] != "approved":
        return
    conn = tdb.get_connection()
    try:
        _check_unlocked(conn, worker, list(req["days"]))
    finally:
        conn.close()


def revoke(request_id: int, worker: str, reason: str = "", today: date | None = None, *, manager: bool = False,
           notify_managers: bool = True) -> dict:
    """
    Give back time off, in any state: waiting, approved or declined.

    A worker revokes their own request; a manager (`manager=True`, `worker` = the manager's name) can revoke anyone's. Access keeps every
    revoked day as Revoked (a record, and the balance simply stops counting it). Waiting and declined requests were never on the
    timesheet, so only Access changes. An APPROVED request gives back ALL its days, past ones too: the hours come off the timesheet (the
    weeks they were booked in), and a week that was already submitted is locked and must be reopened first. Then the other side is
    told: the managers when a worker revokes, the worker when a manager does.
    """
    today = today or date.today()
    reason = (reason or "").strip()[:200]
    conn = tdb.get_connection()
    try:
        req = pto.get_request(conn, int(request_id))
        if req is None or (not manager and not _owner_ok(conn, worker, req)):
            raise RequestError("That time-off request was not found.", 404)
        was = req["status"]
        if was == "revoked":
            raise RequestError("That request has already been revoked.", 409)
        employee = employee_of(conn, req) if manager else worker
        if was == "approved":
            give = dict(req["days"])
            if not give:
                raise RequestError("There is nothing left on this request to revoke.", 422)
            _check_unlocked(conn, employee, give)
        else:
            give = dict(req["days"])
            if not give:
                raise RequestError("There is nothing left on this request to revoke.", 422)
        backend = timeoff_access.get_backend(for_write=True)
        if backend is None:
            raise RequestError("The Hub cannot reach Access to record the change. Try again shortly.", 503)
        try:
            n = backend.revoke_days(int(request_id), sorted(give), worker, datetime.now().replace(microsecond=0), reason, statuses=(was,))
        except timeoff_access.TimeOffUnavailable as e:
            raise RequestError(str(e), 503)
        except Exception:  # noqa: BLE001
            logger.exception("could not revoke time off in Access")
            raise RequestError("Access did not accept the change (it may be busy). Try again shortly.", 503)
        if not n:
            raise RequestError("Nothing was left to revoke in Access.", 409)
        timeoff_access.sync_cache()
        if was == "approved":
            _unbook_from_timesheet(conn, employee, req["item"], give)
        try:
            bal = pto.balances(employee, conn=conn)
        except Exception:  # noqa: BLE001
            bal = None
    finally:
        conn.close()
    total = round(sum(give.values()), 2)
    days_list = [{"date": d, "hours": h} for d, h in sorted(give.items())]
    pto_left = bal["pto"]["remaining"] if bal else None
    try:
        from mailer import notify
        if manager:
            to = [a for a in (_worker_email(req["contact_id"]),) if a]
            notify("time_off_changed",
                   {"worker": employee, "by": worker, "what": "revoked", "was": was, "type": req["item"], "request_id": int(request_id),
                    "hours": total, "days": days_list, "reason": reason, "pto_remaining": pto_left, "to": to},
                   dedupe_key=f"time_off_changed:{request_id}:revoked:{min(give)}")
        elif notify_managers:
            notify("time_off_revoked",
                   {"worker": worker, "type": req["item"], "request_id": int(request_id), "hours": total, "reason": reason, "was": was,
                    "days": days_list, "approved_by": req["approved_by"], "approved_on": (req["approval_date"] or "")[:10],
                    "pto_remaining": pto_left},
                   dedupe_key=f"time_off_revoked:{request_id}:{min(give)}")
    except Exception:  # noqa: BLE001
        logger.exception("time off revoked but the notification could not be queued")
    return {"id": int(request_id), "revoked_days": sorted(give), "hours": total, "was": was}


def manager_edit(request_id: int, manager_name: str, item: str, days: list, reason: str = "") -> dict:
    """
    A manager changes a worker's request in place, in any state but revoked: the type, the days and the hours. The decision stays as it
    was (an approved request stays approved, a waiting one stays waiting), so nothing goes back for approval. For an approved request the
    hours on the timesheet move to match; a week that was already submitted is locked and must be reopened first. The worker is told.
    """
    label = ITEM_LABEL.get((item or "").strip().lower())
    if label is None:
        raise RequestError("Choose PTO, Sick, Authorized absence or Unpaid.", 422)
    if not days or len(days) > MAX_DAYS:
        raise RequestError("Give at least one day, and no more than 31.", 422)
    clean: dict[str, float] = {}
    for d, h in days:
        try:
            day = date.fromisoformat(str(d))
        except ValueError:
            raise RequestError(f"'{d}' is not a date (YYYY-MM-DD).", 422)
        try:
            hours = round(float(h), 2)
        except (TypeError, ValueError):
            raise RequestError(f"The hours for {d} are not a number.", 422)
        if not 0 < hours <= 24:
            raise RequestError(f"The hours for {d} must be more than 0 and at most 24.", 422)
        if day.isoformat() in clean:
            raise RequestError(f"{day.isoformat()} is listed twice.", 422)
        if label == "P.T.O." and day.weekday() >= 5:
            raise RequestError("PTO cannot be taken on a Saturday or Sunday.", 422)
        clean[day.isoformat()] = hours
    reason = (reason or "").strip()[:255]
    conn = tdb.get_connection()
    try:
        req = pto.get_request(conn, int(request_id))
        if req is None:
            raise RequestError("That time-off request was not found.", 404)
        was = req["status"]
        if was == "revoked":
            raise RequestError("A revoked request cannot be edited. Send a new request instead.", 409)
        employee = employee_of(conn, req)
        if was == "approved":
            _check_unlocked(conn, employee, set(req["days"]) | set(clean))
        backend = timeoff_access.get_backend(for_write=True)
        if backend is None:
            raise RequestError("The Hub cannot reach Access to record the change. Try again shortly.", 503)
        try:
            n = backend.edit_request(int(request_id), label, sorted(clean.items()), reason, manager_name, datetime.now().replace(microsecond=0))
        except timeoff_access.TimeOffUnavailable as e:
            raise RequestError(str(e), 503)
        except Exception:  # noqa: BLE001
            logger.exception("could not edit time off in Access")
            raise RequestError("Access did not accept the change (it may be busy). Try again shortly.", 503)
        if not n:
            raise RequestError("Nothing on this request could be changed in Access.", 409)
        timeoff_access.sync_cache()
        if was == "approved":
            _unbook_from_timesheet(conn, employee, req["item"], req["days"])
            fresh = pto.get_request(conn, int(request_id))
            if fresh and fresh["status"] == "approved":
                _book_on_timesheet(conn, employee, fresh)
        warnings = []
        try:
            bal = pto.balances(employee, conn=conn)
            if label == "P.T.O." and bal["pto"]["remaining"] < -1e-9:
                warnings.append(f"{employee}'s PTO balance is now {abs(bal['pto']['remaining']):g} h below zero.")
        except Exception:  # noqa: BLE001
            bal = None
    finally:
        conn.close()
    total = round(sum(clean.values()), 2)
    try:
        from mailer import notify
        to = [a for a in (_worker_email(req["contact_id"]),) if a]
        notify("time_off_changed",
               {"worker": employee, "by": manager_name, "what": "edited", "was": was, "type": label, "request_id": int(request_id),
                "hours": total, "days": [{"date": d, "hours": h} for d, h in sorted(clean.items())], "reason": reason,
                "before": {"type": req["item"], "hours": req["total"], "days": [{"date": d, "hours": h} for d, h in sorted(req["days"].items())]},
                "pto_remaining": bal["pto"]["remaining"] if bal else None, "to": to},
               dedupe_key=f"time_off_changed:{request_id}:edited:{abs(hash((label, tuple(sorted(clean.items())))))}")
    except Exception:  # noqa: BLE001
        logger.exception("time off edited but the notification could not be queued")
    return {"id": int(request_id), "status": was, "type": label, "hours": total, "days": sorted(clean), "warnings": warnings}


def decide(request_id: int, status: str, note: str | None = None, by: str | None = None) -> dict:
    """Approve or decline a pending request: Access first, then the timesheet, then the notification."""
    if status not in ("approved", "declined"):
        raise RequestError("Decision must be approved or declined.")
    conn = tdb.get_connection()
    try:
        req = pto.get_request(conn, int(request_id))
        if req is None:
            raise RequestError(f"This link has expired: time-off request #{request_id} was changed or cancelled by the worker. Use the newest email about it.", 410)
        if req["status"] != "pending":
            raise RequestError(f"Time-off request #{request_id} was already {req['status']}.", 409)
        backend = timeoff_access.get_backend(for_write=True)
        if backend is None:
            raise RequestError("The Hub cannot reach Access to record the decision. Try again shortly.", 503)
        name = (by or timeoff_access.approver_name())[:60]
        try:
            changed = backend.set_request_status(int(request_id), status, name, datetime.now().replace(microsecond=0))
        except timeoff_access.TimeOffUnavailable as e:
            raise RequestError(str(e), 503)
        except Exception as e:  # noqa: BLE001
            logger.exception("could not record the decision in Access")
            raise RequestError("Access did not accept the decision (it may be busy). Try again shortly.", 503)
        if not changed:
            raise RequestError(f"Time-off request #{request_id} has nothing waiting in Access.", 409)
        timeoff_access.sync_cache()
        employee = req["requested_by"] or ""
        if not employee:
            row = conn.execute("SELECT name FROM employees WHERE contact_id = ? LIMIT 1", (req["contact_id"],)).fetchone()
            employee = row["name"] if row else ""
        booked = _book_on_timesheet(conn, employee, req) if status == "approved" and employee else []
    finally:
        conn.close()
    try:
        from mailer import notify
        notify("change_request_decided",
               {"worker": employee, "requester": employee, "week_start": min(req["days"]) if req["days"] else "",
                "decision": status, "reviewer": name, "notes": note or ""},
               dedupe_key=f"time_off_decided:{request_id}")
    except Exception:  # noqa: BLE001
        logger.exception("decision recorded but the notification could not be queued")
    return {"id": int(request_id), "status": status, "approved_by": name, "booked_weeks": booked}
