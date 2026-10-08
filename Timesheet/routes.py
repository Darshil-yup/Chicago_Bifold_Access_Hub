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
               employee's week, move between weeks, and recall banked hours.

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
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from . import auth, db as tdb, reports, timesheets, weeks

log = logging.getLogger("hub.timesheet")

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

# Same cache-bust as the Hub console — see main.py.
try:
    templates.env.globals["hub_css_v"] = str(
        int((_HUB_TEMPLATES.parent / "static" / "hub.css").stat().st_mtime)
    )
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


class SelfPunchRequest(BaseModel):
    kind: str = Field(pattern="^(in|out)$")
    no_lunch: bool = False


class RecallRequest(BaseModel):
    employee: str = Field(min_length=1)
    entry_id: str = Field(min_length=1)
    hours: float = Field(gt=0)
    day: str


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


def require_elevated(user: dict = Depends(current_user)) -> dict:
    """Admin, Manager, Payroll, or Accountant roles."""
    role = (user.get("role") or "").lower()
    if role not in ("admin", "manager", "payroll", "accountant"):
        raise HTTPException(status_code=403, detail="Elevated access required.")
    return user


def _scoped(user: dict, employee: str | None) -> str:
    """
    The employee whose data this request may touch.

    An employee is pinned to themselves whatever they ask for; an elevated role
    (admin, manager, payroll, accountant) may name anyone.
    """
    role = (user.get("role") or "").lower()
    if role in ("admin", "manager", "payroll", "accountant"):
        return (employee or user["name"]).strip()
    if employee and employee.strip() != user["name"]:
        raise HTTPException(status_code=403, detail="You can only view your own timesheet.")
    return user["name"]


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
    user_role = (row["role"] or "employee").strip().lower()
    return {
        "success": True,
        "name": row["name"],
        "role": user_role,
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
        jobs = [dict(r) for r in conn.execute(
            "SELECT sq, customer, job_name, customer_job, type FROM jobs "
            "WHERE active = 1 ORDER BY job_name"
        )]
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

@api.get("/week")
def get_week(employee: str | None = None, week_start: str | None = None,
             user: dict = Depends(current_user)):
    """One employee-week: lines, daily totals, clock figures, bank balance."""
    return timesheets.load_week(_scoped(user, employee), _parse_week(week_start))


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
    employee = _scoped(user, body.employee)
    week = _parse_week(body.week_start)

    is_current_week = (week == weeks.week_start(date.today()))
    if not is_current_week and not (direct and user.get("role") == "admin"):
        raise HTTPException(
            status_code=403,
            detail={
                "message": "Past and recent weeks cannot be edited directly. Submit a change request "
                           "for the Access Hub Server Admin to review.",
                "action": "change_request",
                "week_start": week.isoformat(),
            },
        )

    try:
        saved = timesheets.save_week(employee, week, [r.model_dump() for r in body.rows])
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
    saved["queued"] = _enqueue_week(employee, week, body.rows)
    return saved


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

    user_role = (user.get("role") or "").lower()
    is_elevated = user_role in ("admin", "manager", "payroll", "accountant")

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
               "cr.status, cr.admin_note, cr.decided_by, cr.created_at, cr.decided_at, "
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
                "decided_at": r["decided_at"],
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


def _enqueue_week(employee: str, week: date, rows=None) -> bool:
    """Queue one employee-week for Access and start pushing it. True if queued.

    Reads the week back out of timesheet.db (the row set that was just saved),
    so what reaches Access is exactly what the worker's grid now shows.
    """
    try:
        return _hub_module("ts_queue").queue_week(employee, week)
    except Exception:
        log.exception("timesheet saved locally but could not be queued for Access "
                      "(employee=%s week=%s)", employee, week)
        return False


def _enqueue_clock(employee: str, work_date) -> bool:
    """Queue one employee-day of clock data for Access. Never raises."""
    try:
        return _hub_module("ts_queue").queue_clock_day(employee, work_date)
    except Exception:
        log.exception("clock saved locally but could not be queued for Access "
                      "(employee=%s day=%s)", employee, work_date)
        return False


@api.post("/week/recall-bank")
def recall_bank(body: RecallRequest, user: dict = Depends(require_admin)):
    """Move hours off a banked entry into a payable row. Admin only, as in Excel."""
    try:
        employee = body.employee.strip()
        result = timesheets.recall_bank_hours(employee, body.entry_id, body.hours, body.day)
        # The recall moved hours between two lines of that week; Access has to
        # see the new split or its Bank/Pay totals would drift from the Hub's.
        conn = tdb.get_connection()
        try:
            wk = conn.execute("SELECT week_start FROM entries WHERE id = ?", (body.entry_id,)).fetchone()
        finally:
            conn.close()
        if wk:
            result["queued"] = _enqueue_week(employee, date.fromisoformat(wk["week_start"]))
        return result
    except timesheets.ValidationError as e:
        raise HTTPException(status_code=422, detail={"message": str(e), "rows": e.rows})


# ── clock ───────────────────────────────────────────────────────────────────

@api.get("/clock")
def get_clock(employee: str | None = None, user: dict = Depends(current_user)):
    """Today's punch for an employee, or null if they have not clocked in."""
    return timesheets.today_punch(_scoped(user, employee))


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
    punched = timesheets.punch(row["name"], body.kind, no_lunch=body.no_lunch)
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
    punched = timesheets.punch(user["name"], body.kind, no_lunch=body.no_lunch)
    _enqueue_clock(user["name"], punched["work_date"])
    return punched


# ── reports ─────────────────────────────────────────────────────────────────

# Job costing, per-job employee breakdowns and project status describe the
# whole shop's commercial position — budgets, ratios, which jobs are over.
# They were reachable by any signed-in worker, which is a data leak rather
# than a UI oversight: hiding the tab would still leave the endpoint open.
@api.get("/reports/job-hours")
def report_job_hours(user: dict = Depends(require_elevated)):
    return {"tasks": list(reports.TASK_COLUMNS), "rows": reports.job_hours()}


@api.get("/reports/job-employee-hours")
def report_job_employee_hours(job: str, user: dict = Depends(require_elevated)):
    return {"tasks": list(reports.TASK_COLUMNS), **reports.job_employee_hours(job)}


@api.get("/reports/employee-hours")
def report_employee_hours(weeks_back: int = 12, user: dict = Depends(current_user)):
    """
    Weekly Project / Overhead / Training / PTO split.

    An employee sees only their own rows; an admin, manager, or payroll user sees everyone.
    Scoped here rather than in the template so the numbers a worker can reach never
    include a colleague's hours.
    """
    role = (user.get("role") or "").lower()
    only = None if role in ("admin", "manager", "payroll", "accountant") else user["name"]
    # Every sibling report wraps its list in {"rows": [...]}; this one
    # returned the bare array, so the frontend's `data.rows` was always
    # undefined and "My hours" failed for every worker with "Cannot read
    # properties of undefined (reading 'length')" - never caught because no
    # test ever called this endpoint.
    return {"rows": reports.employee_hours(weeks_back=weeks_back, employee=only)}


@api.get("/reports/project-status")
def report_project_status(user: dict = Depends(require_elevated)):
    return {"rows": reports.project_status()}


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


@api.get("/export.csv")
def export_timesheets_csv(
    request: Request,
    week: str | None = Query(default=None),
    employee: str | None = Query(default=None),
    date_from: str | None = Query(default=None, alias="from"),
    date_to: str | None = Query(default=None, alias="to"),
    token: str | None = Query(default=None),
):
    """
    CSV export of timesheet lines with daily hours and employee clocked totals.
    Elevated roles (admin, payroll, manager, accountant) can export any or all workers.
    Standard employees can only export their own timesheets.
    """
    import csv
    import io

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
        if row is None or not row["active"]:
            raise HTTPException(status_code=401, detail="Account is deactivated or not found.")
        db_role = (row["role"] or "employee").strip().lower()
        user_role = "admin" if (user.get("role") or "").lower() == "admin" else db_role
    finally:
        conn.close()

    is_elevated = user_role in ("admin", "manager", "payroll", "accountant")
    if not is_elevated:
        employee = user["name"]

    names = [n.strip() for n in employee.split(",") if n.strip() and n.strip().lower() not in ("__all__", "all", "*")] if employee else []

    first_week, last_week, is_range = _ts_export_range(week, date_from, date_to)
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
    finally:
        conn.close()

    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow([
        "Week start", "Week end", "Week no", "Employee", "Access contact id",
        "Job", "Service item", "Notes", "Status",
        "Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat",
        "Line total", "Employee clocked total (range)",
    ])
    seen = set()
    for e in entries:
        name = e["employee"]
        clock_cell = "" if name in seen else clocked.get(name, 0)
        seen.add(name)
        ws = e["week_start"]
        try:
            we = (datetime.strptime(ws, "%Y-%m-%d").date() + timedelta(days=6)).isoformat()
        except (ValueError, TypeError):
            we = ""
        w.writerow([
            ws, we, e["week_no"], name,
            contacts.get(name) or "",
            e["job"], e["service_item"], e["notes"] or "", e["status"] or "",
            e["sun"], e["mon"], e["tue"], e["wed"], e["thu"], e["fri"], e["sat"],
            e["total"], clock_cell,
        ])

    if is_range or first_week != last_week:
        tag = f"{first_week.isoformat()}_{last_week.isoformat()}"
    else:
        tag = f"week-{weeks.week_number(first_week)}-{first_week.isoformat()}"
    if names:
        tag += "_" + "-".join(n.replace(" ", "") for n in names)[:40]
    filename = f"timesheet-{tag}.csv"
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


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
