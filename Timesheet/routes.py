"""
HTTP surface for the timesheet module.

Mounted by the Hub (see README.md). Everything lives under /api/timesheet
except the page itself, which is served at /timesheet so a shop PC can be
pointed straight at it.

Authorisation
-------------
Every data route requires a session token from POST /api/timesheet/auth/login,
sent as `Authorization: Bearer …`. Two levels:

  * employee — may read and write *their own* week, and punch their own clock.
  * admin    — the workbook's shared admin password; may read and write any
               employee's week, move between weeks.

The employee-scoping is enforced server-side on every request rather than by
hiding controls, because the workbook's equivalent (`WSt.Protect`, hidden
columns) protected nothing: the password was a constant in a VBA module and
the employee PINs sat in plaintext on a hidden sheet.
"""
from __future__ import annotations

import logging
import os
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from . import access as ts_access, auth, db as tdb, hoursfmt, iif, pto, reports, timesheets, weekstatus, weeks
from .access import CLOCK, JOBS, STATUS, TIME, TIMEOFF
from .hoursfmt import hours_text

log = logging.getLogger("hub.timesheet")

# Who may see or change what comes from the access levels (access.py): the role's defaults from the client's
# "Access Permission Level" workbook, then any changes the admin made for one worker.

MODULE_DIR = Path(__file__).resolve().parent
# The module's own templates first, then the Hub's, so the shared shell
# partial (_hubnav.html) resolves here too without this package importing
# anything out of access-hub/. Starlette passes a sequence straight to
# jinja2.FileSystemLoader, which tries each directory in order.
_HUB_TEMPLATES = MODULE_DIR.parent / "access-hub" / "templates"
_template_dirs = []
_overlay = os.environ.get("HUB_RESOURCES_DIR", "").strip()
if _overlay and (Path(_overlay) / "templates").exists():
    _template_dirs.append(str(Path(_overlay) / "templates"))
_template_dirs.extend([str(MODULE_DIR / "templates"), str(_HUB_TEMPLATES)])
templates = Jinja2Templates(directory=_template_dirs)
templates.env.globals["hours_display"] = hoursfmt.mode      # 'decimal' or 'hhmm', set in Access (T_Hub_Settings)

# Same cache-bust as the Hub console — see main.py.
try:
    _static = _HUB_TEMPLATES.parent / "static"
    templates.env.globals["hub_css_v"] = str(int(max(
        (_static / n).stat().st_mtime for n in ("hub.css", "hub-polish.css", "hub-motion.js")
    )))
except OSError:
    templates.env.globals["hub_css_v"] = "0"


router = APIRouter(tags=["timesheet"])
api = APIRouter(prefix="/api/timesheet")


# ── request models ──────────────────────────────────────────────────────────

class LoginRequest(BaseModel):
    name: str = Field(min_length=1)
    pin: str = Field(min_length=1)


class AdminRequest(BaseModel):
    password: str = Field(min_length=1)


class ChangePinRequest(BaseModel):
    old_pin: str = Field(min_length=1)
    new_pin: str = Field(min_length=4, max_length=4)


class EntryRow(BaseModel):
    id: str = ""
    job: str = ""
    service_item: str = ""
    notes: str = ""
    status: str = ""
    sun: float = 0
    mon: float = 0
    tue: float = 0
    wed: float = 0
    thu: float = 0
    fri: float = 0
    sat: float = 0


class SaveWeekRequest(BaseModel):
    employee: str = Field(min_length=1)
    week_start: str
    rows: list[EntryRow] = Field(default_factory=list)


class PunchRequest(BaseModel):
    name: str = Field(min_length=1)
    pin: str = Field(min_length=1)
    kind: str = Field(pattern="^(in|out)$")
    no_lunch: bool = False
    confirm_overwrite: bool = False          # the worker saw the "replace it?" question and said yes


class SelfPunchRequest(BaseModel):
    kind: str = Field(pattern="^(in|out)$")
    no_lunch: bool = False
    confirm_overwrite: bool = False


class TimeOffDay(BaseModel):
    date: str
    hours: float = Field(gt=0, le=24)


class TimeOffRequestBody(BaseModel):
    # A worker's ask for time away, to be approved or rejected by email or on the dashboard.
    item: str = Field(min_length=1)                      # PTO | Sick | Auth | Unpaid
    days: list[TimeOffDay] = Field(min_length=1, max_length=31)
    reason: str = Field(default="", max_length=1000)
    replaces: int | None = None                          # the request this one corrects: it is withdrawn and its email link expires


class ChangeRequestBody(BaseModel):
    # A worker's or timesheet admin's ask to edit/add/delete one past-week line.
    entry_id: str = Field(min_length=1)
    reason: str = Field(min_length=1, max_length=1000)
    employee: str | None = None
    week_start: str | None = None
    job: str | None = None
    service_item: str | None = None
    action: str | None = None  # None | "add" | "delete"
    sun: float | None = Field(default=None, ge=0, le=24)
    mon: float | None = Field(default=None, ge=0, le=24)
    tue: float | None = Field(default=None, ge=0, le=24)
    wed: float | None = Field(default=None, ge=0, le=24)
    thu: float | None = Field(default=None, ge=0, le=24)
    fri: float | None = Field(default=None, ge=0, le=24)
    sat: float | None = Field(default=None, ge=0, le=24)
    notes: str | None = Field(default=None, max_length=2000)


# ── dependencies ────────────────────────────────────────────────────────────

def current_user(request: Request) -> dict:
    """The signed-in employee, from the bearer token. 401 when absent/invalid."""
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else None
    user = auth.read_token(token)
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    conn = tdb.get_connection()
    try:
        row = conn.execute(
            "SELECT role, active FROM employees WHERE name = ?", (user["name"],)
        ).fetchone()
        if row is not None:
            if not row["active"]:
                raise HTTPException(status_code=401, detail="Account is deactivated.")
            db_role = (row["role"] or "employee").strip().lower()
            if (user.get("role") or "").lower() != "admin":
                user["role"] = db_role
    finally:
        conn.close()
    return user


def require_admin(user: dict = Depends(current_user)) -> dict:
    if (user.get("role") or "").lower() != "admin":
        raise HTTPException(status_code=403, detail="Admin access only.")
    return user


def _perm(user: dict, resource: str, action: str, *, others: bool, week: date | None = None, unlocked: bool = False) -> bool:
    """May this signed-in worker view / edit this table (on their own records, or on other people's)? See access.py."""
    conn = tdb.get_connection()
    try:
        fn = ts_access.can_edit if action == "edit" else ts_access.can_view
        return fn(conn, user["name"], user.get("role"), resource, others=others, week=week, unlocked=unlocked, today=date.today())
    finally:
        conn.close()


def _require(user: dict, resource: str, action: str, *, others: bool, week: date | None = None, unlocked: bool = False,
             detail: str | None = None) -> None:
    if not _perm(user, resource, action, others=others, week=week, unlocked=unlocked):
        raise HTTPException(status_code=403, detail=detail or "Your access level does not allow this. Ask the admin.")


def _needs(name: str, resource: str, action: str = "view", others: bool = True, detail: str | None = None):
    """A FastAPI dependency: the signed-in worker must hold this permission (on other people's records by default)."""
    def dep(user: dict = Depends(current_user)) -> dict:
        _require(user, resource, action, others=others, detail=detail)
        return user
    dep.__name__ = name
    return dep


require_elevated = _needs("require_elevated", TIME, "edit", True, "Your access level does not allow editing other people's timesheets.")
require_viewer = _needs("require_viewer", TIME, "view", True, "Your access level does not allow viewing other people's timesheets.")
require_jobs_viewer = _needs("require_jobs_viewer", JOBS, "view", True, "Your access level does not allow viewing everyone's job hours.")
require_clock_viewer = _needs("require_clock_viewer", CLOCK, "view", True, "Your access level does not allow viewing everyone's clock log.")
require_status_viewer = _needs("require_status_viewer", STATUS, "view", False, "Your access level does not allow viewing project status.")


def _caps(name: str, role: str | None) -> dict:
    conn = tdb.get_connection()
    try:
        return ts_access.caps(conn, name, role)
    finally:
        conn.close()


def _scoped(user: dict, employee: str | None, write: bool = False, resource: str = TIME, week: date | None = None,
            unlocked: bool = False) -> str:
    """
    The employee whose data this request may touch.

    Naming yourself (or nobody) needs the "Self" permission on the table; naming anyone else, or everyone, needs "Others".
    Both come from the worker's access level (the role's defaults, then any changes the admin made for this worker).
    """
    who = (employee or user["name"]).strip()
    others = who.lower() != user["name"].strip().lower()
    if not _perm(user, resource, "edit" if write else "view", others=others, week=week, unlocked=unlocked):
        if others:
            raise HTTPException(status_code=403, detail="You can only " + ("change" if write else "view") + " your own timesheet.")
        raise HTTPException(status_code=403, detail="Your access level does not allow this. Ask the admin.")
    return who


def _parse_week(value: str | None) -> date:
    """A 'YYYY-MM-DD' query param, snapped to the Sunday of its week."""
    if not value:
        return weeks.week_start(date.today())
    try:
        return weeks.week_start(date.fromisoformat(value))
    except ValueError:
        raise HTTPException(status_code=400, detail=f"'{value}' is not a date (YYYY-MM-DD).")


def _too_many(state: dict) -> HTTPException:
    minutes = max(1, round(state["seconds_remaining"] / 60))
    return HTTPException(
        status_code=429,
        detail=f"Too many incorrect PINs. Try again in about {minutes} minute(s).",
        headers={"Retry-After": str(state["seconds_remaining"])},
    )


# ── auth ────────────────────────────────────────────────────────────────────

@api.post("/auth/login")
def login(body: LoginRequest):
    """Employee sign-in. Same answer for a bad name and a bad PIN."""
    name = body.name.strip()

    state = auth.lock_state(name)
    if state["locked"]:
        raise _too_many(state)

    conn = tdb.get_connection()
    try:
        row = conn.execute(
            "SELECT name, pin_hash, active, role FROM employees WHERE name = ?", (name,)
        ).fetchone()
    finally:
        conn.close()

    # A missing employee and a wrong PIN answer identically: returning 404 for
    # one of them would let anyone enumerate the roster.
    if row is None or not row["active"] or not auth.verify_secret(body.pin, row["pin_hash"]):
        result = auth.record_failure(name)
        if result["locked"]:
            raise _too_many(auth.lock_state(name))
        raise HTTPException(status_code=401, detail="Incorrect name or PIN.")

    auth.record_success(name)
    try:
        pto.ack(row["name"])
    except Exception:
        log.exception("could not clear seen time-off decisions for %s", row["name"])
    user_role = (row["role"] or "employee").strip().lower()
    return {
        "success": True,
        "name": row["name"],
        "role": user_role,
        "caps": _caps(row["name"], user_role),
        "token": auth.make_token(row["name"], user_role),
    }


@api.post("/auth/admin")
def admin_unlock(body: AdminRequest, user: dict = Depends(current_user)):
    """
    Upgrade the current session to admin — the workbook's ADMIN-LK padlock.

    Still a single shared password, as it was in Excel. Unlike Excel it is
    stored as a PBKDF2 hash rather than sitting in a cell on a hidden sheet.
    """
    throttle_key = f"admin:{user['name']}"
    state = auth.lock_state(throttle_key)
    if state["locked"]:
        raise _too_many(state)

    try:
        stored = _hub_module("admin_unlock_routes").admin_hash()            # the dashboard's setting (kept in Access), else the timesheet file's
    except Exception:  # noqa: BLE001
        stored = tdb.get_setting("admin_password_hash")
    if not auth.verify_secret(body.password, stored):
        result = auth.record_failure(throttle_key)
        if result["locked"]:
            raise _too_many(auth.lock_state(throttle_key))
        raise HTTPException(status_code=401, detail="Incorrect admin password.")

    auth.record_success(throttle_key)
    return {
        "success": True,
        "name": user["name"],
        "role": "admin",
        "caps": _caps(user["name"], "admin"),
        "token": auth.make_token(user["name"], "admin"),
    }


@api.post("/auth/change-pin")
def change_pin(body: ChangePinRequest, user: dict = Depends(current_user)):
    """
    A worker resets their own PIN.

    There was no way to do this at all - migration 009 set 11 workers' first
    PIN by editing the database directly, since no admin screen exists for
    T_AppUsers-style PIN resets in Timesheet, and nothing here let a worker
    change it themselves afterward. The employee is always the signed-in
    user, taken from the token, never a name in the request body - a worker
    changing someone ELSE's PIN is a separate, admin-only feature this is not.
    """
    if not body.new_pin.isdigit():
        raise HTTPException(status_code=422, detail="PIN must be 4 digits.")

    name = user["name"]
    throttle_key = f"pin-change:{name}"
    state = auth.lock_state(throttle_key)
    if state["locked"]:
        raise _too_many(state)

    conn = tdb.get_connection()
    try:
        row = conn.execute(
            "SELECT pin_hash FROM employees WHERE name = ?", (name,)
        ).fetchone()
        if row is None or not auth.verify_secret(body.old_pin, row["pin_hash"]):
            result = auth.record_failure(throttle_key)
            if result["locked"]:
                raise _too_many(auth.lock_state(throttle_key))
            raise HTTPException(status_code=401, detail="Current PIN is incorrect.")

        # Collide-check against every OTHER employee's PIN, matching the
        # hygiene migration 009 assigned new PINs with - not a security
        # requirement (sign-in needs the name too) but two people sharing a
        # PIN by coincidence is confusing to support later.
        others = conn.execute(
            "SELECT pin_hash FROM employees WHERE name != ? AND pin_hash IS NOT NULL", (name,)
        ).fetchall()
        if any(auth.verify_secret(body.new_pin, r["pin_hash"]) for r in others):
            raise HTTPException(
                status_code=409,
                detail="That PIN is already in use by someone else - pick a different one.",
            )

        cols = {r["name"] for r in conn.execute("PRAGMA table_info(employees)").fetchall()}
        if "pin" in cols:
            conn.execute(
                "UPDATE employees SET pin_hash = ?, pin = ? WHERE name = ?",
                (auth.hash_secret(body.new_pin), body.new_pin, name),
            )
        else:
            conn.execute(
                "UPDATE employees SET pin_hash = ? WHERE name = ?",
                (auth.hash_secret(body.new_pin), name),
            )
        conn.commit()
        return {"success": True}
    finally:
        conn.close()


@api.get("/auth/me")
def me(user: dict = Depends(current_user)):
    user["token"] = auth.make_token(user["name"], user.get("role", "employee"))
    user["caps"] = _caps(user["name"], user.get("role"))
    return user


# ── reference data ──────────────────────────────────────────────────────────

@api.get("/reference")
def reference():
    """
    Everything the entry screen's dropdowns need, in one call.

    Unauthenticated: it is the employee picker on the sign-in screen, and it
    carries no credentials — only names, jobs and task lists.
    """
    conn = tdb.get_connection()
    try:
        employees = [r["name"] for r in conn.execute(
            "SELECT name FROM employees WHERE active = 1 ORDER BY name"
        )]
        jobs, seen_jobs = [], set()
        for r in conn.execute("SELECT sq, customer, job_name, customer_job, type FROM jobs WHERE active = 1 ORDER BY job_name, sq"):
            key = " ".join((r["job_name"] or "").split()).lower()
            if key in seen_jobs:                     # the same job listed twice (an old import): the worker sees it once
                continue
            seen_jobs.add(key)
            jobs.append(dict(r))
        items: dict[str, list[str]] = {}
        for r in conn.execute(
            "SELECT type, item FROM service_items ORDER BY type, position"
        ):
            items.setdefault(r["type"], []).append(r["item"])
        return {
            "employees": employees,
            "jobs": jobs,
            "service_items": items,
            "days": list(tdb.DAY_COLUMNS),
            "day_labels": list(tdb.DAY_LABELS),
            "max_rows": tdb.MAX_ROWS_PER_WEEK,
            "current_week": weeks.week_start(date.today()).isoformat(),
        }
    finally:
        conn.close()


# ── the week ────────────────────────────────────────────────────────────────

@api.get("/handbook")
def employee_handbook(user: dict = Depends(current_user)):
    """The Employee Handbook, for any signed-in worker: the PDF the owner uploaded on the dashboard, else the one that ships with the Hub."""
    from fastapi.responses import FileResponse
    from . import handbook
    path = handbook.current_path()
    if path is None:
        raise HTTPException(status_code=404, detail="The Employee Handbook has not been added to this Hub yet.")
    return FileResponse(path, media_type="application/pdf", headers={"Content-Disposition": 'inline; filename="Employee Handbook.pdf"',
                                                                  "Cache-Control": "no-cache"})


@api.get("/handbook/info")
def employee_handbook_info(user: dict = Depends(current_user)):
    """When the handbook was last updated (shown in the viewer)."""
    from . import handbook
    i = handbook.info()
    return {"available": i["available"], "updated_at": i.get("updated_at"), "source": i["source"]}


@api.get("/week")
def get_week(employee: str | None = None, week_start: str | None = None,
             user: dict = Depends(current_user)):
    """One employee-week: lines, daily totals, clock figures."""
    week = _parse_week(week_start)
    who = _scoped(user, employee, resource=TIME, week=week)
    data = timesheets.load_week(who, week)
    if not data.get("is_multi"):
        conn = tdb.get_connection()
        try:
            data["sheet"] = weekstatus.summary(conn, who, week)       # submitted / approved / locked, and what may be done
        finally:
            conn.close()
    # Clock figures belong to the Clock Log: left out when this worker may not see them for that person and week.
    if not _perm(user, CLOCK, "view", others=(who.strip().lower() != user["name"].strip().lower()), week=week):
        for k in ("clocked_daily", "clocked_total", "punches", "clock_daily"):
            if k in data:
                data[k] = {} if isinstance(data[k], dict) else None
        data["clock_hidden"] = True
    if not data.get("is_multi") and who.strip().lower() == user["name"].strip().lower():
        # Decisions are shown on the worker's own grid (never when an admin looks at it).
        conn = tdb.get_connection()
        try:
            pto.mark_shown(conn, who)
        finally:
            conn.close()
    return data


class WeekActionBody(BaseModel):
    employee: str | None = None
    week_start: str | None = None
    note: str | None = Field(default=None, max_length=255)


def _week_payload(conn, st: dict, **extra) -> dict:
    week = date.fromisoformat(st["week_start"])
    daily = {}
    for r in conn.execute("SELECT sun,mon,tue,wed,thu,fri,sat FROM entries WHERE employee = ? AND week_start = ?",
                          (st["employee"], st["week_start"])):
        for k in r.keys():
            daily[k] = daily.get(k, 0) + (r[k] or 0)
    return {"worker": st["employee"], "week_start": st["week_start"], "week_label": weeks.label(week),
            "total_hours": st["total_hours"] if st["total_hours"] is not None else weekstatus.week_total(conn, st["employee"], week),
            "status_id": st["id"], "daily": daily, **extra}


def _tell(event: str, payload: dict, key: str) -> None:
    try:
        from mailer import notify
        notify(event, payload, dedupe_key=key, dedupe_window_seconds=60)
    except Exception:  # noqa: BLE001 - mail never blocks a sign-off
        log.warning("could not queue the %s email", event, exc_info=True)


def _week_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except weekstatus.WeekError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))


@api.post("/week/submit")
def submit_week(body: WeekActionBody, user: dict = Depends(current_user)):
    """Submit the week (from Friday, or the last working day before a Friday holiday). Final: it locks the sheet and the owner is told. A manager may submit for a worker."""
    who = _scoped(user, body.employee)
    week = _parse_week(body.week_start)
    conn = tdb.get_connection()
    try:
        on_behalf = who.strip().lower() != user["name"].strip().lower()
        st = _week_call(weekstatus.submit, conn, who, week, user["name"], on_behalf=on_behalf)
        _tell("timesheet_week_submitted", _week_payload(conn, st, submitted_by=user["name"], on_behalf=on_behalf),
              f"ts_week_submitted:{st['id']}:{st['submitted_at']}")
        return {"sheet": weekstatus.summary(conn, who, week)}
    finally:
        conn.close()


@api.post("/week/unlock")
def unlock_week(body: WeekActionBody, user: dict = Depends(require_elevated)):
    """Reopen a submitted or past week so it can be corrected directly; it is submitted again afterwards."""
    who = (body.employee or "").strip()
    if not who:
        raise HTTPException(status_code=422, detail="Say whose week to unlock.")
    week = _parse_week(body.week_start)
    conn = tdb.get_connection()
    try:
        st = _week_call(weekstatus.unlock, conn, who, week, user["name"])
        _tell("timesheet_week_decided", _week_payload(conn, st, decision="unlocked", by=user["name"]), f"ts_week_decided:{st['id']}:{st['updated_at']}")
        return {"sheet": weekstatus.summary(conn, who, week)}
    finally:
        conn.close()


@api.post("/week/lock")
def lock_week(body: WeekActionBody, user: dict = Depends(require_elevated)):
    """Close an unlocked past week again."""
    who = (body.employee or "").strip()
    if not who:
        raise HTTPException(status_code=422, detail="Say whose week to lock.")
    week = _parse_week(body.week_start)
    conn = tdb.get_connection()
    try:
        st = _week_call(weekstatus.lock, conn, who, week, user["name"])
        _tell("timesheet_week_decided", _week_payload(conn, st, decision="locked", by=user["name"]), f"ts_week_decided:{st['id']}:{st['updated_at']}")
        return {"sheet": weekstatus.summary(conn, who, week)}
    finally:
        conn.close()


@api.get("/approvals")
def week_approvals(week_start: str | None = None, user: dict = Depends(require_viewer)):
    """Every worker's sign-off state for one week, with the hours on it."""
    week = _parse_week(week_start)
    conn = tdb.get_connection()
    try:
        return {"week_start": week.isoformat(), "label": weeks.label(week), "rows": weekstatus.overview(conn, week)}
    finally:
        conn.close()


@api.get("/pto")
def get_pto(employee: str | None = None, user: dict = Depends(current_user)):
    """The PTO page: balances, eligibility and time-off history. Always the signed-in worker's own."""
    # Balances and history are private: everyone, whatever their access level, sees only their own.
    if employee and employee.strip().lower() != user["name"].strip().lower():
        raise HTTPException(status_code=403, detail="PTO details are private: you can only see your own.")
    _require(user, TIMEOFF, "view", others=False)
    name = user["name"]
    data = pto.balances(name)
    if data is None:
        return {"employee": name, "tracked": False}
    conn = tdb.get_connection()
    try:
        data["pto"]["pending"] = pto.pending_hours(conn, name, "pto")
    finally:
        conn.close()
    return {"tracked": True, **data}


def _time_off_flags(status: str, days) -> dict:
    """What can still be done to a request: a waiting, approved or declined one can be revoked or edited (an approved one even when its
    days have passed: its hours come off the weeks they were booked in, unless that week was submitted). A revoked one is closed."""
    ok = status in ("pending", "declined", "approved") and bool(list(days))
    return {"revocable": ok, "editable": ok}


@api.get("/time-off-requests")
def my_time_off_requests(user: dict = Depends(current_user)):
    """The signed-in worker's own time-off requests, newest first (from Access, through the Hub's cache)."""
    _require(user, TIMEOFF, "view", others=False)
    conn = tdb.get_connection()
    try:
        cid = pto.contact_for_login(conn, user["name"])
        if cid is None:
            hit = pto.resolve_staff(conn, user["name"])
            cid = hit["contact_id"] if hit else None
        rows = pto.requests(conn, contact_id=cid) if cid is not None else []
        return {"rows": [{"id": g["request_id"], "date": g["first_day"], "type": g["item"], "hours": g["total"],
                          "status": g["status"], "note": pto.decision_note(g),
                          "reason": g["reason"], "days": [{"date": d, "hours": h} for d, h in sorted(g["days"].items())],
                          "revoked_hours": round(sum(g["revoked_days"].values()), 2),
                          **_time_off_flags(g["status"], g["days"])}
                         for g in reversed(rows)]}
    finally:
        conn.close()


@api.get("/time-off-requests/all")
def all_time_off_requests(name: str | None = None, date_from: str | None = None, date_to: str | None = None,
                          status: str | None = None, user: dict = Depends(current_user)):
    """
    Every worker's time-off requests (who, which days, how many hours, the decision) for a supervisor - filtered by worker and by
    date. This is the requests only: balances stay private to each worker. Needs "view others" on the Time Off Log.
    """
    _require(user, TIMEOFF, "view", others=True, detail="Your access level does not allow viewing other people's time-off requests.")
    for label, v in (("date_from", date_from), ("date_to", date_to)):
        if v:
            try:
                date.fromisoformat(v)
            except ValueError:
                raise HTTPException(status_code=400, detail=f"{label} must be a date (YYYY-MM-DD).")
    if status and status not in ("pending", "approved", "declined", "revoked"):
        raise HTTPException(status_code=400, detail="status must be pending, approved, declined or revoked.")
    conn = tdb.get_connection()
    try:
        rows = pto.request_rows(conn, name=name or None, date_from=date_from or None, date_to=date_to or None, status=status or None)
        for r in rows:
            r.update(_time_off_flags(r["status"], [d["date"] for d in r["days"]]))
        workers = sorted({r["name"] for r in conn.execute("SELECT name FROM pto_staff WHERE status = 'Active' OR status IS NULL")}
                         | {r["worker"] for r in rows}, key=str.lower)
        return {"rows": rows, "workers": workers,
                "can_manage": _perm(user, TIMEOFF, "edit", others=True)}          # may this person revoke or edit other people's requests?
    finally:
        conn.close()


class RevokeBody(BaseModel):
    reason: str = Field(default="", max_length=200)


@api.post("/time-off-requests/{request_id}/revoke")
def revoke_time_off_request(request_id: int, body: RevokeBody, user: dict = Depends(current_user)):
    """
    Give back a time-off request in any state (waiting, approved or declined). A worker revokes their own; a manager with "edit others"
    on the Time Off Log can revoke anyone's. The other side is emailed; see timeoff_requests.revoke.
    """
    import timeoff_requests
    conn = tdb.get_connection()
    try:
        cid = pto.contact_for_login(conn, user["name"])
        if cid is None:
            hit = pto.resolve_staff(conn, user["name"])
            cid = hit["contact_id"] if hit else None
        req = pto.get_request(conn, request_id)
    finally:
        conn.close()
    own = req is not None and cid is not None and req["contact_id"] == cid
    if own:
        _require(user, TIMEOFF, "edit", others=False, detail="Your access level does not allow changing time off. Ask the admin.")
    elif req is None or not _perm(user, TIMEOFF, "edit", others=True):
        raise HTTPException(status_code=404, detail="That time-off request was not found.")       # someone else's is not shown to a worker
    try:
        return {"ok": True, **timeoff_requests.revoke(request_id, user["name"], body.reason, manager=not own)}
    except timeoff_requests.RequestError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))


class TimeOffEditBody(BaseModel):
    item: str = Field(min_length=1)
    days: list[TimeOffDay] = Field(min_length=1, max_length=31)
    reason: str = Field(default="", max_length=255)


@api.post("/time-off-requests/{request_id}/edit")
def edit_time_off_request(request_id: int, body: TimeOffEditBody, user: dict = Depends(current_user)):
    """
    A manager changes a worker's request in place (type, days, hours), in any state but revoked. The decision stays as it was, so
    nothing goes back for approval; an approved request's hours move on the timesheet. Workers change their own request with
    POST /time-off-requests (replaces=...), which sends it for approval again.
    """
    _require(user, TIMEOFF, "edit", others=True, detail="Your access level does not allow changing other people's time off.")
    import timeoff_requests
    try:
        return {"ok": True, **timeoff_requests.manager_edit(request_id, user["name"], body.item, [(d.date, d.hours) for d in body.days], body.reason)}
    except timeoff_requests.RequestError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))


@api.delete("/time-off-requests/{request_id}")
def cancel_time_off_request(request_id: int, user: dict = Depends(current_user)):
    """The worker withdraws a request that has not been decided. It leaves Access and its emailed link stops working."""
    _require(user, TIMEOFF, "edit", others=False, detail="Your access level does not allow changing time off. Ask the admin.")
    import timeoff_access
    conn = tdb.get_connection()
    try:
        cid = pto.contact_for_login(conn, user["name"])
        if cid is None:
            hit = pto.resolve_staff(conn, user["name"])
            cid = hit["contact_id"] if hit else None
        old = pto.get_request(conn, request_id)
    finally:
        conn.close()
    if old is None or cid is None or old["contact_id"] != cid:
        raise HTTPException(status_code=404, detail="That time-off request was not found.")
    if old["status"] != "pending":
        raise HTTPException(status_code=409, detail=f"That request was already {old['status']}, so it cannot be cancelled.")
    backend = timeoff_access.get_backend(for_write=True)
    if backend is None:
        raise HTTPException(status_code=503, detail="Time off needs the Access database, and the Hub cannot reach it right now.")
    try:
        backend.delete_request(request_id)
        timeoff_access.sync_cache()
    except Exception:
        log.exception("could not cancel time-off request %s", request_id)
        raise HTTPException(status_code=503, detail="Access did not accept the change (it may be busy). Please try again.")
    return {"ok": True, "id": request_id}


@api.post("/pto/confirm")
def confirm_pto(user: dict = Depends(current_user)):
    """The worker agrees with their beginning balance for the year (open 1 to 15 January)."""
    try:
        return {"ok": True, "confirmation": pto.confirm_balance(user["name"])}
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@api.put("/week")
def put_week(body: SaveWeekRequest, direct: bool = Query(default=False),
             user: dict = Depends(current_user)):
    """
    Replace an employee-week. Refuses on any validation error, as Excel did.

    Only current week can be written directly without review.
    Past and recent weeks cannot be edited directly by workers or timesheet admins:
    modifications to past/recent weeks must route to the Access Hub Server Admin
    for review (Accept/Decline).
    `direct=True` is an administrative parameter for internal fixtures only.
    """
    employee = (body.employee or user["name"]).strip()
    others = employee.lower() != user["name"].strip().lower()
    week = _parse_week(body.week_start)
    admin_direct = bool(direct and user.get("role") == "admin")

    conn = tdb.get_connection()
    try:
        sheet = weekstatus.get(conn, employee, week)
        _ok, why = weekstatus.can_edit(conn, employee, week)
    finally:
        conn.close()
    if sheet["status"] in (weekstatus.SUBMITTED, weekstatus.APPROVED) and not admin_direct:
        raise HTTPException(status_code=403, detail={"message": why, "action": "locked", "week_start": week.isoformat()})

    # Current week (or a past week an approver has unlocked): needs "Edit current week". Any other week: "Edit previous weeks".
    if not admin_direct and not _perm(user, TIME, "edit", others=others, week=week, unlocked=bool(sheet["unlocked"])):
        if _perm(user, TIME, "edit", others=others):          # allowed this week's sheet but not an old one
            raise HTTPException(
                status_code=403,
                detail={
                    "message": "Past and recent weeks are locked and cannot be edited. Ask a manager to unlock the week.",
                    "action": "change_request",
                    "week_start": week.isoformat(),
                },
            )
        raise HTTPException(status_code=403, detail="You can only " + ("change" if others else "edit") + " your own timesheet." if others
                            else "Your access level does not allow editing the timesheet. Ask the admin.")

    if not admin_direct and week > weeks.week_start(date.today()):
        # A week that has not started takes no hours of its own: time off is asked for (and approved) instead.
        if any((r.job or "").strip() and (r.job or "").strip().lower() != "time off" for r in body.rows):
            raise HTTPException(status_code=422, detail={
                "message": "Hours cannot be entered for a week that has not started. Only PTO or Unpaid time off can be requested here.",
                "rows": {}})

    if not _perm(user, TIME, "edit", others=True):
        _refuse_unrequested_time_off(employee, week, body.rows)

    try:
        saved = timesheets.save_week(employee, week, [r.model_dump() for r in body.rows], limit_to_clock=not admin_direct)
    except timesheets.ValidationError as e:
        raise HTTPException(
            status_code=422,
            detail={"message": "Fix the highlighted rows before saving.", "rows": e.rows},
        )

    # SQLite is written first and is what the grid reads back, so a worker sees
    # their save immediately even if Access is locked. The queue then carries it
    # to Access, which stays the system of record - the same single-writer path
    # every other transaction type uses. A failure to enqueue must not lose the
    # save that already succeeded, so it is logged and surfaced, not raised.
    saved["queued"] = _enqueue_week(employee, week, body.rows, actor=user["name"])
    return saved


def _refuse_unrequested_time_off(employee: str, week: date, rows) -> None:
    """
    Time Off hours reach a worker's sheet only when a manager approves a request. Saving the grid may
    keep or lower what is already there, but never add to it, so the approval step cannot be skipped.
    """
    def key(item: str) -> str:
        return (item or "").strip().lower()

    wanted: dict[str, float] = {}
    for r in rows:
        if (r.job or "").strip().lower() == "time off":
            wanted[key(r.service_item)] = wanted.get(key(r.service_item), 0.0) + sum(
                float(getattr(r, c) or 0) for c in _DAY_CELLS)
    if not wanted:
        return
    conn = tdb.get_connection()
    try:
        have: dict[str, float] = {}
        for r in conn.execute("SELECT service_item, total FROM entries WHERE employee = ? AND week_start = ? "
                              "AND LOWER(job) = 'time off'", (employee, week.isoformat())):
            have[key(r["service_item"])] = have.get(key(r["service_item"]), 0.0) + float(r["total"] or 0)
    finally:
        conn.close()
    for item, hours in wanted.items():
        if hours > have.get(item, 0.0) + 1e-6:
            raise HTTPException(status_code=422, detail={
                "message": "Time off has to be requested: choose Time Off and the type, then press "
                           "'Submit time-off request'. Your manager approves it before it counts.",
                "rows": {},
            })


# ── change requests (worker and timesheet admin side) ─────────────────────────
#
# A worker or timesheet admin who modifies a past/recent week submits one of these;
# the Access Hub Server Admin lists them under Notifications and Accepts or Declines.
# Applying an approved request runs through validation and queues the week for Access sync.

_DAY_CELLS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")


def _extract_change_fields(body: ChangeRequestBody) -> dict:
    """Only the fields the worker or admin actually provided."""
    fields: dict = {}
    if body.action:
        fields["action"] = body.action
    if body.job:
        fields["job"] = body.job
    if body.service_item:
        fields["service_item"] = body.service_item
    for c in _DAY_CELLS:
        v = getattr(body, c)
        if v is not None:
            fields[c] = v
    if body.notes is not None:
        fields["notes"] = body.notes
    return fields


@api.post("/change-requests", status_code=201)
def create_change_request(body: ChangeRequestBody, user: dict = Depends(current_user)):
    """
    Submit a timesheet change request for the Access Hub Server Admin to review.
    Workers may submit for their own lines; elevated roles (admin, manager, payroll, accountant)
    may submit for any worker.
    """
    import json as _json

    fields = _extract_change_fields(body)
    if not fields:
        raise HTTPException(
            status_code=400,
            detail="Provide at least one day cell (sun..sat), note, or line change.",
        )

    is_elevated = _perm(user, TIME, "edit", others=True)

    conn = tdb.get_connection()
    try:
        now = datetime.now().isoformat(timespec="seconds")
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(change_requests)").fetchall()}
        has_emp_col = "employee" in cols

        # Check if this is a newly added line
        if body.entry_id.startswith("new") or body.action == "add":
            target_emp = (body.employee or user["name"]).strip()
            if not is_elevated and target_emp.lower() != user["name"].strip().lower():
                raise HTTPException(
                    status_code=403,
                    detail="You can only request changes to your own lines.",
                )
            target_week = body.week_start or weeks.week_start(date.today() - timedelta(days=7)).isoformat()
            if has_emp_col:
                cur = conn.execute(
                    "INSERT INTO change_requests (requester, employee, entry_id, week_start, reason, "
                    "changes, status, created_at) VALUES (?,?,?,?,?,?, 'pending', ?)",
                    (user["name"], target_emp, body.entry_id, target_week, body.reason,
                     _json.dumps(fields, separators=(",", ":")), now),
                )
            else:
                cur = conn.execute(
                    "INSERT INTO change_requests (requester, entry_id, week_start, reason, "
                    "changes, status, created_at) VALUES (?,?,?,?,?, 'pending', ?)",
                    (user["name"], body.entry_id, target_week, body.reason,
                     _json.dumps(fields, separators=(",", ":")), now),
                )
            conn.commit()
            req_id = cur.lastrowid
            log.info("Change request (add) #%s from %s for %s on week %s", req_id, user["name"], target_emp, target_week)
            try:
                from mailer import notify
                notify(
                    "change_request_submitted",
                    {
                        "req_id": req_id,
                        "worker": target_emp,
                        "requester": user["name"],
                        "week_start": target_week,
                        "reason": body.reason,
                        "entry_id": body.entry_id,
                        "action": "add",
                        "changes": fields,
                        "current": None,
                    },
                    dedupe_key=f"change_req_sub:{req_id}",
                    dedupe_window_seconds=900,
                )
            except Exception:
                pass
            return {"id": req_id, "status": "pending", "requester": user["name"],
                    "employee": target_emp, "entry_id": body.entry_id,
                    "week_start": target_week, "changes": fields}

        row = conn.execute(
            "SELECT id, employee, week_start, job, service_item, sun, mon, tue, wed, thu, fri, sat, total, notes "
            "FROM entries WHERE id = ?",
            (body.entry_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="That line no longer exists.")

        current_entry = {
            "job": row["job"],
            "service_item": row["service_item"],
            "sun": row["sun"],
            "mon": row["mon"],
            "tue": row["tue"],
            "wed": row["wed"],
            "thu": row["thu"],
            "fri": row["fri"],
            "sat": row["sat"],
            "total": row["total"],
            "notes": row["notes"] or "",
        }

        # Workers can only request changes to their own lines.
        # Elevated roles (admin, manager, payroll, accountant) can request changes for any employee.
        if not is_elevated and row["employee"].strip().lower() != user["name"].strip().lower():
            raise HTTPException(
                status_code=403,
                detail="You can only request changes to your own lines.",
            )

        # Do not accept a request for the CURRENT week for regular workers: they can edit that directly.
        if not is_elevated and row["week_start"] == weeks.week_start(date.today()).isoformat():
            raise HTTPException(
                status_code=400,
                detail="Edit the current week directly; a change request is for past weeks.",
            )

        if has_emp_col:
            cur = conn.execute(
                "INSERT INTO change_requests (requester, employee, entry_id, week_start, reason, "
                "changes, status, created_at) VALUES (?,?,?,?,?,?, 'pending', ?)",
                (user["name"], row["employee"], body.entry_id, row["week_start"], body.reason,
                 _json.dumps(fields, separators=(",", ":")), now),
            )
        else:
            cur = conn.execute(
                "INSERT INTO change_requests (requester, entry_id, week_start, reason, "
                "changes, status, created_at) VALUES (?,?,?,?,?, 'pending', ?)",
                (user["name"], body.entry_id, row["week_start"], body.reason,
                 _json.dumps(fields, separators=(",", ":")), now),
            )
        conn.commit()
        req_id = cur.lastrowid
        log.info("Change request #%s from %s for %s on entry %s", req_id, user["name"], row["employee"], body.entry_id)
    finally:
        conn.close()

    try:
        from mailer import notify
        notify(
            "change_request_submitted",
            {
                "req_id": req_id,
                "worker": row["employee"],
                "requester": user["name"],
                "week_start": row["week_start"],
                "reason": body.reason,
                "entry_id": body.entry_id,
                "action": body.action or "edit",
                "changes": fields,
                "current": current_entry,
            },
            dedupe_key=f"change_req_sub:{req_id}",
            dedupe_window_seconds=900,
        )
    except Exception:
        pass

    return {"id": req_id, "status": "pending", "requester": user["name"],
            "employee": row["employee"], "entry_id": body.entry_id,
            "week_start": row["week_start"], "changes": fields}



_TIME_OFF_ITEMS = {"pto": "P.T.O.", "sick": "Sick", "auth": "Auth. T.O.", "unpaid": "Unpaid"}
_FUTURE_TIME_OFF_ITEMS = ("P.T.O.", "Unpaid")      # the only kinds that can be planned for a week that has not started


@api.post("/time-off-requests", status_code=201)
def create_time_off_request(body: TimeOffRequestBody, user: dict = Depends(current_user)):
    """
    Ask for time off. One request is stored per timesheet week (the approval adds a "Time Off" line
    to that week), and the approvers get an email with Approve / Decline buttons that also shows
    the worker's PTO balance. Approving puts the hours on the worker's timesheet.
    """
    import json as _json

    _require(user, TIMEOFF, "edit", others=False, detail="Your access level does not allow asking for time off. Ask the admin.")
    item = _TIME_OFF_ITEMS.get(body.item.strip().lower())
    if item is None:
        raise HTTPException(status_code=422, detail="Choose PTO, Sick, Authorized absence or Unpaid.")
    worker = user["name"]
    today = date.today()

    old_req = None
    if body.replaces is not None:
        # Correcting a request that is still waiting: the new one takes its place and the old email link expires.
        _c = tdb.get_connection()
        try:
            mine = pto.contact_for_login(_c, worker)
            if mine is None:
                hit = pto.resolve_staff(_c, worker)
                mine = hit["contact_id"] if hit else None
            old_req = pto.get_request(_c, body.replaces)
        finally:
            _c.close()
        if old_req is None or mine is None or old_req["contact_id"] != mine:
            raise HTTPException(status_code=404, detail="The request you are changing was not found.")
        if old_req["status"] == "revoked":
            raise HTTPException(status_code=409, detail="That request was revoked, so it cannot be changed. Send a new request instead.")
        import timeoff_requests
        try:
            timeoff_requests.precheck_replace(worker, old_req)           # an approved one gives back its future days: they must be free
        except timeoff_requests.RequestError as e:
            raise HTTPException(status_code=e.status_code, detail=str(e))

    by_week: dict[date, dict[str, float]] = {}
    day_hours: dict[date, float] = {}
    seen: set[date] = set()
    for d in body.days:
        try:
            day = date.fromisoformat(d.date)
        except ValueError:
            raise HTTPException(status_code=422, detail=f"'{d.date}' is not a date (YYYY-MM-DD).")
        # A new request starts this week; a request that REPLACES an earlier one may reach back to that one's first day, so a worker can
        # correct days that were already taken.
        earliest = weeks.week_start(today)
        if old_req is not None and old_req["days"]:
            earliest = min(earliest, date.fromisoformat(min(old_req["days"])))
        if day < earliest:
            raise HTTPException(status_code=422, detail="Time off can only be requested for this week or later. "
                                "For an earlier week, use a change request on the timesheet.")
        if weeks.week_start(day) > weeks.week_start(today) and item not in _FUTURE_TIME_OFF_ITEMS:
            raise HTTPException(status_code=422, detail="For a future week only PTO or Unpaid time off can be requested. "
                                "Sick leave and authorized absence are recorded in the week they happen.")
        if day in seen:
            raise HTTPException(status_code=422, detail=f"{day.isoformat()} is listed twice.")
        seen.add(day)
        if item == "P.T.O." and day.weekday() >= 5:
            raise HTTPException(status_code=422, detail="PTO cannot be taken on a Saturday or Sunday.")
        day_hours[day] = round(float(d.hours), 2)
        col = tdb.DAY_COLUMNS[(day.weekday() + 1) % 7]          # Sunday = first column
        by_week.setdefault(weeks.week_start(day), {})[col] = round(float(d.hours), 2)

    requested_hours = round(sum(h for cells in by_week.values() for h in cells.values()), 2)
    first_day = min(seen)
    balance = None
    try:
        balance = pto.balances(worker)
    except Exception:
        log.exception("could not read PTO balance for %s", worker)
    notes = []
    if item == "P.T.O.":
        # PTO can only be requested against hours the worker really has, less what is already waiting.
        if balance is None:
            raise HTTPException(status_code=422, detail="You are not in the PTO tracker yet, so PTO cannot be "
                                "requested. Ask your manager to add you.")
        if not balance["eligibility"]["pto"]["eligible"]:
            raise HTTPException(status_code=422, detail="You are not yet eligible for PTO.")
        _c = tdb.get_connection()
        try:
            reserved = pto.pending_hours(_c, worker, "pto")
        finally:
            _c.close()
        give_back = 0.0
        if old_req is not None and old_req["kind"] == "pto":
            if old_req["status"] == "pending":
                reserved = round(max(0.0, reserved - old_req["total"]), 2)      # the request being replaced no longer holds hours
            elif old_req["status"] == "approved":                               # the approval is given back, so its hours return to the balance
                give_back = round(sum(old_req["days"].values()), 2)
        free = round(balance["pto"]["remaining"] + give_back - reserved, 2)
        if requested_hours > free + 1e-9:
            raise HTTPException(status_code=422, detail=(
                f"You asked for {hours_text(requested_hours)} h of PTO but only {hours_text(max(free, 0))} h is available"
                + (f" ({hours_text(reserved)} h more is already waiting for approval)" if reserved else "") + "."))
        _c2 = tdb.get_connection()
        try:
            notice_h = pto.policy(_c2)["PTO_Notice_Hours"]
        finally:
            _c2.close()
        if (first_day - today).days * 24 < notice_h:
            notes.append(f"Less than {notice_h:g} hours' notice (the handbook asks for at least {notice_h:g} hours).")
    if item == "Sick" and balance and not balance["eligibility"]["sick"]["eligible"]:
        notes.append("Worker is still inside the first 90 days (no sick leave yet).")

    # The request is written to Access (T_Timeoff_logs, status Pending); the Hub only keeps a cache of it.
    import timeoff_access
    backend = timeoff_access.get_backend(for_write=True)
    if backend is None:
        raise HTTPException(status_code=503, detail="Time off needs the Access database, and the Hub cannot reach it "
                            "right now. Please try again shortly.")
    conn = tdb.get_connection()
    try:
        contact_id = pto.contact_for_login(conn, worker)
        if contact_id is None:
            hit = pto.resolve_staff(conn, worker)
            contact_id = hit["contact_id"] if hit else None
    finally:
        conn.close()
    if contact_id is None:
        raise HTTPException(status_code=422, detail="Your login is not linked to your contact in Access yet, so time off "
                            "cannot be requested. Ask your manager to link it.")
    try:
        reason_text = (body.reason or "").strip() or f"{item} request"
        if old_req is not None:
            reason_text = (reason_text + f" (replaces request #{old_req['request_id']})")[:255]
        request_id = backend.create_request(
            contact_id, item, [(d.isoformat(), h) for d, h in sorted(day_hours.items())], reason_text, worker)
        if old_req is not None and old_req["status"] == "pending":
            backend.delete_request(old_req["request_id"])           # its emailed Approve / Decline link now says "expired"
        elif old_req is not None and old_req["status"] == "approved":
            # The old approval is given back (its future days come off the timesheet and back into the balance) as the new request
            # goes out for approval. If that fails the new request is withdrawn again, so the worker is never left with both.
            import timeoff_requests
            try:
                timeoff_requests.revoke(old_req["request_id"], worker, f"Replaced by the edited request #{request_id}", notify_managers=False)
            except timeoff_requests.RequestError as e:
                backend.delete_request(request_id)
                timeoff_access.sync_cache()
                raise HTTPException(status_code=e.status_code, detail=str(e))
        timeoff_access.sync_cache()
    except timeoff_access.TimeOffUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))
    except HTTPException:
        raise
    except Exception:
        log.exception("could not write the time-off request to Access")
        raise HTTPException(status_code=503, detail="Access did not accept the request (it may be busy). Please try again.")
    created = [{"id": request_id, "week_start": w.isoformat(),
                "changes": {"service_item": item, **cells}} for w, cells in sorted(by_week.items())]
    try:
        from mailer import notify
        notify(
            "change_request_submitted",
            {
                "req_id": request_id, "worker": worker, "requester": worker, "week_start": min(by_week).isoformat(),
                "reason": (body.reason or "").strip() or f"{item} request", "entry_id": "time-off",
                "action": "add", "changes": {"action": "add", "job": "Time Off", "service_item": item, **by_week[min(by_week)]},
                "current": None, "kind": "time_off", "time_off_item": item, "requested_hours": requested_hours,
                "pto_remaining": balance["pto"]["remaining"] if balance else None,
                "sick_remaining": balance["sick"]["remaining"] if balance else None,
                "warnings": notes, "replaces": old_req["request_id"] if old_req else None,
                "edited_from": ({"request_id": old_req["request_id"], "was": old_req["status"], "type": old_req["item"],
                                 "hours": old_req["total"], "days": [{"date": d, "hours": h} for d, h in sorted(old_req["days"].items())]}
                                if old_req else None),
            },
            dedupe_key=f"time_off_req:{request_id}",
            dedupe_window_seconds=900,
        )
    except Exception:
        log.exception("time-off request saved but the email could not be queued")
    log.info("Time-off request #%s from %s: %s %sh over %d week(s)", request_id, worker, item, requested_hours, len(created))
    return {"requests": created, "requested_hours": requested_hours, "warnings": notes}


@api.get("/change-requests")
def list_change_requests(status: str | None = None,
                         user: dict = Depends(current_user)):
    """
    Always scoped to the signed-in worker's own requests (and requests
    affecting them) -- this backs the Timesheet app's personal "My requests"
    panel, never a company-wide inbox. An "admin"/"manager"/"payroll"/
    "accountant" role here is a Timesheet-level elevation (job-costing
    reports, the employee picker) that is scoped to Timesheet, not a stand-in
    for the Hub owner -- full cross-worker visibility and the actual
    approve/decline actions live only on the Hub's Notifications page
    (console_routes.py), gated by the separate owner password. Letting an
    elevated Timesheet role see everyone else's requests here (including,
    say, another worker's forgot-PIN request) was a mismatch between what
    this role is actually authorised for and what it could see.
    `?status=` filters to pending / approved / declined.
    """
    import json as _json

    conn = tdb.get_connection()
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(change_requests)").fetchall()}
        has_emp_col = "employee" in cols
        emp_select = "cr.employee," if has_emp_col else "NULL AS employee,"
        sql = (f"SELECT cr.id, cr.requester, {emp_select} cr.entry_id, cr.week_start, cr.reason, cr.changes, "
               "cr.status, cr.admin_note, cr.decided_by, cr.created_at, cr.decided_at, cr.kind, "
               "e.employee AS e_employee "
               "FROM change_requests cr "
               "LEFT JOIN entries e ON e.id = cr.entry_id")
        clauses: list[str] = [
            "(cr.requester = ? COLLATE NOCASE OR cr.employee = ? COLLATE NOCASE OR e.employee = ? COLLATE NOCASE)"
        ]
        params: list = [user["name"], user["name"], user["name"]]
        if status in {"pending", "approved", "declined"}:
            clauses.append("cr.status = ?")
            params.append(status)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY cr.created_at DESC, cr.id DESC"

        rows = []
        for r in conn.execute(sql, params):
            target_emp = (r["employee"] if has_emp_col and r["employee"] else None) or r["e_employee"] or r["requester"]
            rows.append({
                "id": r["id"], "requester": r["requester"], "employee": target_emp,
                "entry_id": r["entry_id"],
                "week_start": r["week_start"], "reason": r["reason"],
                "changes": _json.loads(r["changes"] or "{}"),
                "status": r["status"], "admin_note": r["admin_note"],
                "decided_by": r["decided_by"], "created_at": r["created_at"],
                "decided_at": r["decided_at"], "kind": r["kind"] or "timesheet_edit",
            })
        return {"rows": rows}
    finally:
        conn.close()


def _hub_module(name: str):
    """Import a module from the sibling access-hub package.

    The queue and the Access writers live in access-hub, which is only on
    sys.path when the Hub itself started the process. Put it there explicitly
    so this works when the timesheet app is run or tested on its own, rather
    than failing with a bare "No module named 'database'".
    """
    import importlib
    import sys as _sys
    from pathlib import Path as _Path

    hub = _Path(__file__).resolve().parent.parent / "access-hub"
    if hub.is_dir() and str(hub) not in _sys.path:
        _sys.path.append(str(hub))
    return importlib.import_module(name)


def _enqueue_week(employee: str, week: date, rows=None, actor: str | None = None) -> bool:
    """Queue one employee-week for Access and start pushing it. True if queued.

    Reads the week back out of timesheet.db (the row set that was just saved),
    so what reaches Access is exactly what the worker's grid now shows.
    """
    try:
        return _hub_module("ts_queue").queue_week(employee, week, actor=actor)
    except Exception:
        log.exception("timesheet saved locally but could not be queued for Access "
                      "(employee=%s week=%s)", employee, week)
        return False


def _enqueue_clock(employee: str, work_date, actor: str | None = None) -> bool:
    """Queue one employee-day of clock data for Access. Never raises."""
    try:
        return _hub_module("ts_queue").queue_clock_day(employee, work_date, actor=actor or employee)
    except Exception:
        log.exception("clock saved locally but could not be queued for Access "
                      "(employee=%s day=%s)", employee, work_date)
        return False


# ── clock ───────────────────────────────────────────────────────────────────

@api.get("/clock")
def get_clock(employee: str | None = None, user: dict = Depends(current_user)):
    """Today's punch for an employee, or null if they have not clocked in."""
    return timesheets.today_punch(_scoped(user, employee, resource=CLOCK))


@api.get("/clock/daily")
def clock_daily(day: str | None = Query(default=None, alias="date"), user: dict = Depends(require_clock_viewer)):
    """
    Everyone's clock-in and clock-out for one day, for the roles that may see the whole shop (supervisor, manager, payroll,
    accountant, admin - the admin picks who gets which role on the dashboard). Workers with no punch that day are listed too.
    """
    try:
        the_day = date.fromisoformat(day) if day else date.today()
    except ValueError:
        raise HTTPException(status_code=400, detail=f"'{day}' is not a date (YYYY-MM-DD).")
    _require(user, CLOCK, "view", others=True, week=weeks.week_start(the_day))        # an earlier week needs "View previous weeks"
    conn = tdb.get_connection()
    try:
        punches = {r["employee"].strip().lower(): dict(r) for r in conn.execute(
            "SELECT employee, clock_in, clock_out, no_lunch, duration FROM clock_events WHERE work_date = ?", (the_day.isoformat(),))}
        rows = []
        for e in conn.execute("SELECT name FROM employees WHERE active = 1 ORDER BY name COLLATE NOCASE").fetchall():
            p = punches.pop(e["name"].strip().lower(), None)
            state = "none" if not p or not p["clock_in"] else ("out" if p["clock_out"] else "in")
            rows.append({"employee": e["name"], "clock_in": p["clock_in"] if p else None, "clock_out": p["clock_out"] if p else None,
                         "no_lunch": bool(p["no_lunch"]) if p else False, "hours": p["duration"] if p else None, "state": state})
        for p in punches.values():                          # a punch under a name no longer on the roster is still shown
            rows.append({"employee": p["employee"], "clock_in": p["clock_in"], "clock_out": p["clock_out"], "no_lunch": bool(p["no_lunch"]),
                         "hours": p["duration"], "state": "out" if p["clock_out"] else "in"})
        rows.sort(key=lambda r: ({"in": 0, "out": 1, "none": 2}[r["state"]], (r["clock_in"] or ""), r["employee"].lower()))
        return {"date": the_day.isoformat(), "rows": rows}
    finally:
        conn.close()


@api.get("/clock/history")
def clock_history(employee: str | None = None, day: str | None = Query(default=None, alias="date"), user: dict = Depends(current_user)):
    """
    Every punch record kept for one person on one day, oldest first (newest last): clock-ins, clock-outs and corrections, with the
    earlier value of each replaced one, who made it and when. `effective` is the value the timesheet uses. Same permission as the
    clock log: your own day, or someone else's where the access level allows (an earlier week needs "View previous weeks").
    This is an audit trail; the hours are always worked out from `effective`.
    """
    try:
        the_day = date.fromisoformat(day) if day else date.today()
    except ValueError:
        raise HTTPException(status_code=400, detail=f"'{day}' is not a date (YYYY-MM-DD).")
    who = _scoped(user, employee, resource=CLOCK, week=weeks.week_start(the_day))
    return timesheets.punch_history(who, the_day.isoformat())


DEFAULT_LOG_DAYS = 90        # the clock log and the history open on the last 90 days; the person can widen it


def _range(date_from: str | None, date_to: str | None) -> tuple[date, date]:
    """A from/to pair of YYYY-MM-DD query values; today and the 90 days before it when left out."""
    try:
        end = date.fromisoformat(date_to[:10]) if date_to else date.today()
        start = date.fromisoformat(date_from[:10]) if date_from else end - timedelta(days=DEFAULT_LOG_DAYS)
    except ValueError:
        raise HTTPException(status_code=400, detail="Dates must look like 2026-10-25.")
    if start > end:
        start, end = end, start
    return start, end


@api.get("/clock/mine")
def my_clock_log(employee: str | None = None, date_from: str | None = Query(default=None, alias="from"),
                 date_to: str | None = Query(default=None, alias="to"), user: dict = Depends(current_user)):
    """
    A worker's own clock-in / clock-out log, a day per line, newest first, with each week's total. It is the Hub's copy of what Access
    holds (T_TimeSheetClocking), refreshed every minute, so a punch entered in Access shows here too. Opens on the last 90 days.
    Seeing earlier weeks needs the "View previous weeks" permission on the Clock Log; without it the log starts at the current week.
    """
    who = _scoped(user, employee, resource=CLOCK)
    others = who.strip().lower() != user["name"].strip().lower()
    start, end = _range(date_from, date_to)
    clamped = False
    this_week = weeks.week_start(date.today())
    if start < this_week and not _perm(user, CLOCK, "view", others=others, week=weeks.week_start(start)):
        start, clamped = this_week, True
        end = max(end, start)
    conn = tdb.get_connection()
    try:
        rows = []
        by_week: dict = {}
        flags = timesheets.punch_flags(conn, start, end, who)
        for r in conn.execute("SELECT work_date, clock_in, clock_out, no_lunch, duration FROM clock_events "
                              "WHERE employee = ? AND work_date BETWEEN ? AND ? ORDER BY work_date DESC",
                              (who, start.isoformat(), end.isoformat())):
            d = date.fromisoformat(r["work_date"])
            hours = r["duration"]
            wk = weeks.week_start(d).isoformat()
            rows.append({"date": r["work_date"], "weekday": d.strftime("%a"), "week_start": wk, "clock_in": r["clock_in"],
                         "clock_out": r["clock_out"], "lunch_taken": not bool(r["no_lunch"]), "hours": hours,
                         "open": bool(r["clock_in"] and not r["clock_out"]),
                         **timesheets.flag_fields(flags, who, r["work_date"])})
            by_week[wk] = round(by_week.get(wk, 0.0) + (hours or 0.0), 2)
        return {"employee": who, "from": start.isoformat(), "to": end.isoformat(), "clamped": clamped, "rows": rows,
                "week_totals": by_week, "total_hours": round(sum(by_week.values()), 2), "days": len(rows)}
    finally:
        conn.close()


@api.get("/clock/log")
def clock_log(employee: str | None = None, date_from: str | None = Query(default=None, alias="from"),
              date_to: str | None = Query(default=None, alias="to"), page: int = Query(default=1, ge=1),
              page_size: int = Query(default=200, ge=1, le=200), user: dict = Depends(require_clock_viewer)):
    """
    Everyone's clock-in / clock-out over a date range, newest day first then by name, filtered by date, week and employee (blank
    employee = everyone). Opens on the current week. Totals (hours, days, workers, each week's hours) cover the whole filtered range,
    not just the page. For a single day with no employee chosen, active workers with no punch are listed too (state "none").
    Earlier weeks need "View previous weeks" on the Clock Log; without it the range starts at the current week (clamped).
    """
    try:
        if date_from or date_to:
            end_given = date.fromisoformat(date_to[:10]) if date_to else None
            start = date.fromisoformat(date_from[:10]) if date_from else weeks.week_start(end_given)
            end = end_given or start + timedelta(days=6)
        else:
            start = weeks.week_start(date.today())
            end = start + timedelta(days=6)
    except ValueError:
        raise HTTPException(status_code=400, detail="Dates must look like 2026-10-25.")
    if start > end:
        start, end = end, start
    who = (employee or "").strip()
    this_week = weeks.week_start(date.today())
    clamped = False
    if start < this_week and not _perm(user, CLOCK, "view", others=True, week=weeks.week_start(start)):
        start, clamped = this_week, True
        end = max(end, start)
    sql, args = ("SELECT employee, work_date, clock_in, clock_out, no_lunch, duration FROM clock_events WHERE work_date BETWEEN ? AND ?",
                 [start.isoformat(), end.isoformat()])
    if who:
        sql += " AND lower(trim(employee)) = ?"
        args.append(who.lower())
    conn = tdb.get_connection()
    try:
        punches = []
        by_week: dict = {}
        flags = timesheets.punch_flags(conn, start, end, who or None)
        for r in conn.execute(sql, args):
            d = date.fromisoformat(r["work_date"])
            wk = weeks.week_start(d).isoformat()
            hours = r["duration"]
            punches.append({"employee": r["employee"], "date": r["work_date"], "weekday": d.strftime("%a"), "week_start": wk,
                            "clock_in": r["clock_in"], "clock_out": r["clock_out"], "lunch_taken": not bool(r["no_lunch"]),
                            "hours": hours, "open": bool(r["clock_in"] and not r["clock_out"]),
                            "state": "none" if not r["clock_in"] else ("out" if r["clock_out"] else "in"),
                            **timesheets.flag_fields(flags, r["employee"], r["work_date"])})
            by_week[wk] = round(by_week.get(wk, 0.0) + (hours or 0.0), 2)
        rows = list(punches)
        if start == end and not who:                    # one day: show who did not clock in
            seen = {p["employee"].strip().lower() for p in punches}
            wk = weeks.week_start(start).isoformat()
            for e in conn.execute("SELECT name FROM employees WHERE active = 1").fetchall():
                if e["name"].strip().lower() not in seen:
                    rows.append({"employee": e["name"], "date": start.isoformat(), "weekday": start.strftime("%a"), "week_start": wk,
                                 "clock_in": None, "clock_out": None, "lunch_taken": False, "hours": None, "open": False, "state": "none"})
        rows.sort(key=lambda r: r["employee"].strip().lower())
        rows.sort(key=lambda r: r["date"], reverse=True)
        total = len(rows)
        first = (page - 1) * page_size
        return {"from": start.isoformat(), "to": end.isoformat(), "employee": who, "clamped": clamped,
                "rows": rows[first:first + page_size], "total": total, "page": page, "page_size": page_size,
                "pages": max(1, -(-total // page_size)), "days": len(punches), "workers": len({p["employee"].strip().lower() for p in punches}),
                "total_hours": round(sum(by_week.values()), 2), "week_totals": by_week}
    finally:
        conn.close()


class ClockEditBody(BaseModel):
    employee: str | None = None
    work_date: str = Field(min_length=10, max_length=10)
    clock_in: str | None = Field(default=None, max_length=40)       # "HH:MM" (or a full date and time); "" clears it; left out keeps it
    clock_out: str | None = Field(default=None, max_length=40)
    no_lunch: bool | None = None


def _stamp(day: date, value: str, field: str) -> str | None:
    """A time typed as 07:30 (or as a whole date and time) as the stored 'YYYY-MM-DDTHH:MM:SS'; '' is no time."""
    v = value.strip()
    if not v:
        return None
    try:
        if len(v) <= 8 and ":" in v:
            parts = [int(x) for x in v.split(":")]
            hh, mm = parts[0], parts[1]
            ss = parts[2] if len(parts) > 2 else 0
            return datetime(day.year, day.month, day.day, hh, mm, ss).isoformat(timespec="seconds")
        return datetime.fromisoformat(v).isoformat(timespec="seconds")
    except (ValueError, IndexError):
        raise HTTPException(status_code=422, detail=f"{field} must look like 07:30.")


@api.put("/clock/day")
def edit_clock_day(body: ClockEditBody, user: dict = Depends(current_user)):
    """
    Correct (or add) one person's clock-in / clock-out for one day. Allowed for whoever the access level says may edit the Clock Log, for
    themself ("Self") or for others ("Others"), in the current week or in earlier weeks. The day's hours are worked out again, the change is
    sent to Access, and it is logged with who made it.
    """
    who = (body.employee or user["name"]).strip()
    others = who.lower() != user["name"].strip().lower()
    try:
        day = date.fromisoformat(body.work_date)
    except ValueError:
        raise HTTPException(status_code=422, detail="The date must look like 2026-10-25.")
    _require(user, CLOCK, "edit", others=others, week=weeks.week_start(day),
             detail="Your access level does not allow changing " + ("other people's" if others else "your own") + " clock times for that week.")
    conn = tdb.get_connection()
    try:
        emp = conn.execute("SELECT name FROM employees WHERE name = ? COLLATE NOCASE", (who,)).fetchone()
        if emp is None:
            raise HTTPException(status_code=404, detail=f"{who} is not a timesheet worker.")
        who = emp["name"]
        row = conn.execute("SELECT clock_in, clock_out, no_lunch FROM clock_events WHERE employee = ? AND work_date = ?", (who, day.isoformat())).fetchone()
        cin = _stamp(day, body.clock_in, "clock_in") if body.clock_in is not None else (row["clock_in"] if row else None)
        cout = _stamp(day, body.clock_out, "clock_out") if body.clock_out is not None else (row["clock_out"] if row else None)
        no_lunch = bool(body.no_lunch) if body.no_lunch is not None else bool(row["no_lunch"]) if row else False
        if cin is None and cout is None:
            raise HTTPException(status_code=422, detail="A punch needs a clock-in or a clock-out.")
        if cin and cout and datetime.fromisoformat(cout) < datetime.fromisoformat(cin):
            raise HTTPException(status_code=422, detail="Clock-out cannot be before clock-in.")
        duration = None
        if cin and cout:
            span = (datetime.fromisoformat(cout) - datetime.fromisoformat(cin)).total_seconds() / 3600
            duration = round(timesheets._apply_shift_grace(max(0.0, span - (0 if no_lunch else 0.5))), 2)
        stamp = datetime.now().isoformat(timespec="seconds")
        with conn:
            if row:
                conn.execute("UPDATE clock_events SET clock_in=?, clock_out=?, no_lunch=?, duration=?, updated_at=? WHERE employee=? AND work_date=?",
                             (cin, cout, int(no_lunch), duration, stamp, who, day.isoformat()))
            else:
                nid = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM clock_events").fetchone()[0]
                conn.execute("INSERT INTO clock_events (id, employee, work_date, clock_in, clock_out, no_lunch, duration, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                             (nid, who, day.isoformat(), cin, cout, int(no_lunch), duration, stamp))
            # a deliberate correction: no prompt, but every time it changes is kept in the punch history
            for field, old, new in (("in", row["clock_in"] if row else None, cin), ("out", row["clock_out"] if row else None, cout)):
                if old != new:
                    timesheets.log_clock_change(conn, who, day.isoformat(), "edit", field, old, new, source="edit", actor=user["name"], at=stamp)
    finally:
        conn.close()
    log.info("clock for %s on %s set to %s - %s by %s", who, day, cin, cout, user["name"])
    queued = _enqueue_clock(who, day, actor=user["name"])
    return {"employee": who, "work_date": day.isoformat(), "clock_in": cin, "clock_out": cout, "no_lunch": no_lunch, "hours": duration, "queued": queued}


def _clock_time_text(iso: str | None) -> str:
    """'2026-07-06T07:02:00' as '7:02 AM'."""
    try:
        d = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return ""
    return f"{d.hour % 12 or 12}:{d.minute:02d} {'AM' if d.hour < 12 else 'PM'}"


def _punch_or_ask(name: str, body, *, source: str) -> dict:
    """
    Punch for `name`. A second clock-in (or clock-out) on a day that already has one is not applied silently: the reply is a 409
    carrying the earlier time, and the worker's confirmation (the same request with confirm_overwrite=true) replaces it. The person is
    always the one who signed in / gave the PIN, so a confirmation can only ever replace their own punch for today.
    """
    try:
        return timesheets.punch(name, body.kind, no_lunch=body.no_lunch, confirm_overwrite=body.confirm_overwrite, source=source, actor=name)
    except timesheets.PunchExists as e:
        word = "clocked in" if e.attempted == "in" else "clocked out"
        had = e.existing["clock_in" if e.attempted == "in" else "clock_out"]
        raise HTTPException(status_code=409, detail={
            "code": "punch_exists",
            "message": f"You already {word} today at {_clock_time_text(had)}. Clock {e.attempted} again at {_clock_time_text(e.at)} and replace it?",
            "existing": e.existing, "attempted": e.attempted, "at": e.at})


@api.post("/clock")
def post_clock(body: PunchRequest):
    """
    Clock in or out. Name and PIN every time, and no session is created.

    Deliberately not behind `current_user`: punching is its own act, the way
    the workbook's Clock-In form was — an employee walks up to the shared shop
    terminal, picks their name, enters their PIN and walks away. Attaching it
    to a timesheet session instead would leave that person signed in for the
    next twelve hours for whoever used the terminal next.

    The punch is always for the person whose PIN was given, so nobody can
    punch anybody else's clock.
    """
    name = body.name.strip()

    state = auth.lock_state(name)
    if state["locked"]:
        raise _too_many(state)

    conn = tdb.get_connection()
    try:
        row = conn.execute(
            "SELECT name, pin_hash, active FROM employees WHERE name = ?", (name,)
        ).fetchone()
    finally:
        conn.close()

    if row is None or not row["active"] or not auth.verify_secret(body.pin, row["pin_hash"]):
        result = auth.record_failure(name)
        if result["locked"]:
            raise _too_many(auth.lock_state(name))
        raise HTTPException(status_code=401, detail="Incorrect name or PIN.")

    auth.record_success(name)
    punched = _punch_or_ask(row["name"], body, source="pin")
    _enqueue_clock(row["name"], punched["work_date"])
    return punched


@api.post("/clock/self")
def post_clock_self(body: SelfPunchRequest, user: dict = Depends(current_user)):
    """
    Clock in/out for whoever this Bearer token belongs to. No PIN.

    /clock (above) stays PIN-gated on purpose - it is the walk-up-to-the-
    shared-terminal path, and asking name + PIN every time is what stops one
    person's punch leaving the NEXT person at that terminal signed in as
    them. This is a different situation: the worker already typed their PIN
    once to open their own Timesheet session, and clicking a button inside
    that session to punch again does not create the shared-terminal risk -
    re-asking for a PIN they just used, on their own already-open page, is
    friction with no matching safety benefit.

    Always the token's own name, never a name in the request body or
    `?employee=` - an admin looking at someone else's week must not be able
    to punch that person's clock without their PIN.
    """
    punched = _punch_or_ask(user["name"], body, source="self")
    _enqueue_clock(user["name"], punched["work_date"])
    return punched


# ── reports ─────────────────────────────────────────────────────────────────

# Job costing, per-job employee breakdowns and project status describe the
# whole shop's commercial position — budgets, ratios, which jobs are over.
# They were reachable by any signed-in worker, which is a data leak rather
# than a UI oversight: hiding the tab would still leave the endpoint open.
def _opt_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        raise HTTPException(status_code=400, detail="Dates must look like 2026-10-25.")


@api.get("/reports/job-hours")
def report_job_hours(date_from: str | None = Query(default=None, alias="from"), date_to: str | None = Query(default=None, alias="to"),
                     q: str | None = None, active_only: bool = False, user: dict = Depends(require_jobs_viewer)):
    """Hours per job. All time unless a date range is given; `q` matches job or customer; `active_only` keeps the jobs on the Access job list."""
    return {"tasks": list(reports.TASK_COLUMNS),
            "rows": reports.job_hours(since=_opt_date(date_from), until=_opt_date(date_to), q=q, active_only=active_only)}


@api.get("/reports/my-job-hours")
def report_my_job_hours(employee: str | None = None, user: dict = Depends(current_user)):
    """Jobs the worker has logged hours on, with each job's allotted hours against what it has used (green / red)."""
    who = _scoped(user, employee, resource=JOBS)
    return {"employee": who, "rows": reports.my_job_hours(who)}


@api.get("/reports/job-employee-hours")
def report_job_employee_hours(job: str, user: dict = Depends(require_jobs_viewer)):
    return {"tasks": list(reports.TASK_COLUMNS), **reports.job_employee_hours(job)}


@api.get("/reports/employee-hours")
def report_employee_hours(weeks_back: int = 0, date_from: str | None = Query(default=None, alias="from"),
                          date_to: str | None = Query(default=None, alias="to"), all_time: bool = False,
                          employee: str | None = None, active_only: bool = False, job: str | None = None,
                          user: dict = Depends(current_user)):
    """
    Weekly Project / Overhead / Training / PTO split.

    An employee sees only their own rows; an admin, manager, or payroll user sees everyone.
    Scoped here rather than in the template so the numbers a worker can reach never
    include a colleague's hours.
    """
    only = None if _perm(user, TIME, "view", others=True) else user["name"]
    if only is None and employee and employee.strip():
        only = employee.strip()                                  # a manager narrowing to one person
    since, until = _opt_date(date_from), _opt_date(date_to)
    if not weeks_back and not all_time and not since and not until:
        since, until = reports.default_range()                   # opens on the last 90 days
    # Every sibling report wraps its list in {"rows": [...]}; this one
    # returned the bare array, so the frontend's `data.rows` was always
    # undefined and "My hours" failed for every worker with "Cannot read
    # properties of undefined (reading 'length')" - never caught because no
    # test ever called this endpoint.
    return {"rows": reports.employee_hours(weeks_back=weeks_back or None, employee=only, since=since, until=until,
                                           active_only=active_only, job=job),
            "from": since.isoformat() if since else None, "to": until.isoformat() if until else None}


@api.get("/reports/project-status")
def report_project_status(active_only: bool = False, user: dict = Depends(require_status_viewer)):
    return {"rows": reports.project_status(active_only=active_only)}


# ── timesheet csv export ───────────────────────────────────────────────────

def _ts_export_range(
    week: str | None, date_from: str | None, date_to: str | None
) -> tuple[date, date, bool]:
    df = None
    dt = None
    if date_from:
        try:
            df = date.fromisoformat(date_from[:10])
        except ValueError:
            pass
    if date_to:
        try:
            dt = date.fromisoformat(date_to[:10])
        except ValueError:
            pass
    if df or dt:
        if df and dt and df > dt:
            df, dt = dt, df
        first = weeks.week_start(df) if df else weeks.week_start(dt)
        last = weeks.week_start(dt) if dt else weeks.week_start(date.today())
        return first, last, True
    if week:
        s = _parse_week(week)
        return s, s, False
    current_wk = weeks.week_start(date.today())
    return current_wk, current_wk, False


def _ts_clip_bounds(date_from: str | None, date_to: str | None) -> tuple[date | None, date | None]:
    """The exact day bounds of a custom range (None per missing/invalid side); a single-week export has none."""
    def _p(v):
        try:
            return date.fromisoformat(v[:10]) if v else None
        except ValueError:
            return None
    df, dt = _p(date_from), _p(date_to)
    if df and dt and df > dt:
        df, dt = dt, df
    return df, dt


def _csv_hours(v):
    """A CSV hours cell: nothing entered (empty or 0) is left blank, so a spreadsheet does not show 0s."""
    if v is None or v == "" or v == 0:
        return ""
    return v


def _export_load(request: Request, week, employee, date_from, date_to, token) -> dict:
    """
    Who is asking and which timesheet lines they get: the part the CSV and IIF
    exports share. Elevated roles (admin, payroll, manager, accountant) can
    export any or all workers; everyone else is narrowed to their own lines.
    """
    auth_header = request.headers.get("authorization", "")
    raw_token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else token
    user = auth.read_token(raw_token)
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in to continue.")

    conn = tdb.get_connection()
    try:
        row = conn.execute(
            "SELECT role, active FROM employees WHERE name = ?", (user["name"],)
        ).fetchone()
        owner_admin = row is None and (user.get("role") or "").lower() == "admin"   # the owner's admin session needs no worker row (same rule as /export/render)
        if not owner_admin and (row is None or not row["active"]):
            raise HTTPException(status_code=401, detail="Account is deactivated or not found.")
        db_role = "admin" if owner_admin else (row["role"] or "employee").strip().lower()
        user_role = "admin" if (user.get("role") or "").lower() == "admin" else db_role
    finally:
        conn.close()

    is_elevated = _perm({"name": user["name"], "role": user_role}, TIME, "edit", others=True)
    if not is_elevated:
        employee = user["name"]

    names = [n.strip() for n in employee.split(",") if n.strip() and n.strip().lower() not in ("__all__", "all", "*")] if employee else []

    first_week, last_week, is_range = _ts_export_range(week, date_from, date_to)
    clip_from, clip_to = _ts_clip_bounds(date_from, date_to) if is_range else (None, None)
    day_start = first_week
    day_end = last_week + timedelta(days=6)
    conn = tdb.get_connection()
    try:
        sql = (
            "SELECT employee, week_start, week_no, year, job, service_item, notes, status, "
            "       sun, mon, tue, wed, thu, fri, sat, total "
            "FROM entries WHERE week_start BETWEEN ? AND ?"
        )
        params: list = [first_week.isoformat(), last_week.isoformat()]
        if names:
            sql += " AND LOWER(employee) IN (%s)" % ",".join("?" * len(names))
            params.extend(n.lower() for n in names)
        sql += " ORDER BY employee, week_start, job"
        entries = conn.execute(sql, params).fetchall()

        clk_sql = (
            "SELECT employee, SUM(duration) AS hours FROM clock_events "
            "WHERE work_date BETWEEN ? AND ?"
        )
        clk_params: list = [day_start.isoformat(), day_end.isoformat()]
        if names:
            clk_sql += " AND LOWER(employee) IN (%s)" % ",".join("?" * len(names))
            clk_params.extend(n.lower() for n in names)
        clk_sql += " GROUP BY employee"
        clocked = {
            r["employee"]: round(r["hours"] or 0, 2)
            for r in conn.execute(clk_sql, clk_params)
        }
        contacts = {
            r["name"]: r["contact_id"]
            for r in conn.execute("SELECT name, contact_id FROM employees")
        }
        job_map = iif.load_job_map(conn)
        job_types = iif.load_job_types(conn)
    finally:
        conn.close()
    return {"entries": entries, "clocked": clocked, "contacts": contacts, "names": names,
            "first_week": first_week, "last_week": last_week, "is_range": is_range, "job_map": job_map,
            "job_types": job_types,
            "date_from": clip_from, "date_to": clip_to}


@api.post("/export/render")
async def export_render(request: Request, token: str | None = Query(default=None)):
    """
    Render a table the page is already showing (job hours, employee hours, project status) as csv, xlsx or pdf.
    The server reads nothing for it: the page posts {title, columns, rows, format, ...} and gets the file back, so any
    signed-in, active account may use it (it can only format what the caller already holds). Same limits as the Hub's
    /api/dashboard/export/render; see export_formats.render_request.
    """
    auth_header = request.headers.get("authorization", "")
    raw_token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else token
    user = auth.read_token(raw_token)
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    if (user.get("role") or "").lower() != "admin":        # the owner's admin session needs no worker row (it could read these tables before)
        conn = tdb.get_connection()
        try:
            row = conn.execute("SELECT active FROM employees WHERE name = ?", (user["name"],)).fetchone()
        finally:
            conn.close()
        if row is None or not row["active"]:
            raise HTTPException(status_code=401, detail="Account is deactivated or not found.")
    return _hub_module("export_formats").render_request(await request.body())


def _iif_quickbooks_names(d) -> tuple[dict, list]:
    """{Hub name: 'First Middle Last'} from each exported employee's Access contact, and the names QuickBooks cannot be given that way."""
    used = sorted({e["employee"] for e in d["entries"]})
    try:
        lookup = _hub_module("mirror.store").mirror_store().get_contact
    except Exception:  # noqa: BLE001 - the timesheet app running on its own has no contact copy: the stored names are used
        lookup = lambda cid: None  # noqa: E731
    return iif.resolve_employee_names({n: d["contacts"].get(n) for n in used}, lookup)


@api.get("/export.iif")
def export_timesheets_iif(
    request: Request,
    week: str | None = Query(default=None),
    employee: str | None = Query(default=None),
    date_from: str | None = Query(default=None, alias="from"),
    date_to: str | None = Query(default=None, alias="to"),
    token: str | None = Query(default=None),
):
    """The same timesheet lines as /export.csv (same filters, same permission), as a QuickBooks .IIF file."""
    d = _export_load(request, week, employee, date_from, date_to, token)
    qb_names, no_qb_name = _iif_quickbooks_names(d)
    text = iif.build_iif(d["entries"], d["job_map"], job_types=d["job_types"],
                         date_from=d["date_from"], date_to=d["date_to"], qb_names=qb_names)
    filename = iif.filename(d["first_week"], d["last_week"], d["is_range"], d["names"])
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    if no_qb_name:
        headers["X-IIF-Warnings"] = iif.warning_header(no_qb_name)
    return Response(content=text.encode("utf-8"), media_type="text/plain; charset=utf-8", headers=headers)


@api.get("/export.csv")
def export_timesheets_csv(
    request: Request,
    week: str | None = Query(default=None),
    employee: str | None = Query(default=None),
    date_from: str | None = Query(default=None, alias="from"),
    date_to: str | None = Query(default=None, alias="to"),
    token: str | None = Query(default=None),
    fmt: str = Query(default="csv", alias="format"),
):
    """
    Export of timesheet lines with daily hours and employee clocked totals: CSV by default, or `?format=xlsx|pdf`.
    Elevated roles (admin, payroll, manager, accountant) can export any or all workers.
    Standard employees can only export their own timesheets.
    """
    ef = _hub_module("export_formats")
    d = _export_load(request, week, employee, date_from, date_to, token)
    entries, clocked, contacts, names = d["entries"], d["clocked"], d["contacts"], d["names"]
    first_week, last_week, is_range = d["first_week"], d["last_week"], d["is_range"]

    Col = ef.Col
    columns = [
        Col("Week start", kind="date"), Col("Week end", kind="date"), Col("Week no", kind="number"), Col("Employee"), Col("Employee ID"),
        Col("Job"), Col("Service item"), Col("Notes"), Col("Status"),
        Col("Sun", kind="hours"), Col("Mon", kind="hours"), Col("Tue", kind="hours"), Col("Wed", kind="hours"),
        Col("Thu", kind="hours"), Col("Fri", kind="hours"), Col("Sat", kind="hours"),
        Col("Line total", kind="hours"), Col("Employee clocked total (range)", kind="hours"),
    ]
    rows = []
    seen = set()
    for e in entries:
        name = e["employee"]
        clock_cell = "" if name in seen else _csv_hours(clocked.get(name))
        seen.add(name)
        ws = e["week_start"]
        try:
            we = (datetime.strptime(ws, "%Y-%m-%d").date() + timedelta(days=6)).isoformat()
        except (ValueError, TypeError):
            we = ""
        rows.append([
            ws, we, e["week_no"], name,
            contacts.get(name) or "",
            e["job"], e["service_item"], e["notes"] or "", e["status"] or "",
            *(_csv_hours(e[d]) for d in ("sun", "mon", "tue", "wed", "thu", "fri", "sat")),
            _csv_hours(e["total"]), clock_cell,
        ])

    if is_range or first_week != last_week:
        tag = f"{first_week.isoformat()}_{last_week.isoformat()}"
    else:
        tag = f"week-{weeks.week_number(first_week)}-{first_week.isoformat()}"
    if names:
        tag += "_" + "-".join(n.replace(" ", "") for n in names)[:40]
    return ef.respond_export(fmt, "Timesheet lines", columns, rows, f"timesheet-{tag}",
                             {"filters": {"Weeks": f"{first_week.isoformat()} to {last_week.isoformat()}",
                                          "Employees": ", ".join(names) if names else "everyone"}})


# ── the page ────────────────────────────────────────────────────────────────

@router.get("/timesheet", response_class=HTMLResponse, include_in_schema=False)
def timesheet_page(request: Request):
    """The single-page app. Everything else it needs it fetches from /api/timesheet."""
    return _page(request, "timesheet")


@router.get("/timesheet/clock", response_class=HTMLResponse, include_in_schema=False)
def clock_page(request: Request):
    """
    The same app opened straight onto the clock.

    A shop terminal by the door can be parked here all day: it never shows a
    timesheet and never holds a session, so there is nothing on screen for the
    next person to walk into.
    """
    return _page(request, "clock")


def _page(request: Request, mode: str) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "timesheet.html",
        {"mode": mode,
         "imported_from": tdb.get_setting("imported_from", ""),
         "year": datetime.now().year,
         # No shared module bar here: this is a single-page app that already
         # navigates itself (the sign-in card's Timesheet / Clock tabs, then
         # the in-app tabs), so a second copy of the same two destinations in
         # the header was pure duplication. The owner console's links have no
         # business on a shop-floor tablet either — they only lead to a
         # password prompt these users do not have.
         },
    )


router.include_router(api)
