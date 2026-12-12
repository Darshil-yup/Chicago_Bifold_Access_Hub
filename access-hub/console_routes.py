"""
Owner-facing read-only views for the Hub console: timesheets, clock and
inventory.

Why these are separate from Timesheet/routes.py
-----------------------------------------------
The worker API authenticates with a per-employee PIN token, and its admin
reports need that token upgraded through the padlock. The owner console
authenticates with the dashboard session cookie and has no PIN. Rather than
teach one endpoint two auth schemes, the console gets its own read-only
endpoints guarded by `require_dashboard`.

They are read-only on purpose: editing a week still belongs to the timesheet
app, where the validation lives.
"""
from __future__ import annotations

import logging
import sqlite3
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

import dashboard_auth
from export_formats import Col, render_request, respond_export
from Timesheet import db as tdb
from Timesheet import iif as tsiif
from Timesheet import timesheets as tsheets
from Timesheet import weeks
from Timesheet import reports as tsreports

logger = logging.getLogger("hub.console")

# The same grace/target constants Timesheet.timesheets uses for a live punch --
# imported lazily inside the recompute helper so the console does not depend on
# private symbols at import time.
_LUNCH_HOURS = 0.5

router = APIRouter(
    prefix="/api/dashboard",
    tags=["console"],
    dependencies=[Depends(dashboard_auth.require_dashboard)],
)


def _conn() -> sqlite3.Connection:
    return tdb.get_connection()


def _parse_week(value: str | None) -> date:
    """The Sunday starting the requested week; this week when unspecified."""
    if value:
        try:
            return weeks.week_start(datetime.strptime(value[:10], "%Y-%m-%d").date())
        except ValueError:
            pass
    return weeks.week_start(date.today())


def _strict_week_start(value: str | None) -> date | None:
    """
    The Sunday of `value`'s week, or None when `value` is empty or not a
    YYYY-MM-DD date. Unlike `_parse_week`, this never falls back to today -- the
    caller decides what an absent/garbage week means, so a junk param from a
    stale client can degrade to real data instead of masquerading as "today".
    """
    if not value:
        return None
    try:
        return weeks.week_start(datetime.strptime(str(value)[:10], "%Y-%m-%d").date())
    except (ValueError, TypeError):
        return None


def _parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return datetime.strptime(value[:10], "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=422, detail=f"Invalid date: {value!r}. Use YYYY-MM-DD.")


CLOCK_PRESETS = ("today", "week", "last30")


def _clock_range(week: str | None, date_from: str | None, date_to: str | None,
                 preset: str | None = None) -> tuple[date, date, bool]:
    """
    Precedence: explicit from/to > preset (today | week | last30) > week > "this week so far".
    Returns (start, end, is_range), where is_range signals whether the caller passed
    from/to or a preset (so we can suppress the week banner in the UI).

    With nothing passed the range is this week so far: the Sunday through today, by the
    Hub's own calendar -- never the viewer's browser clock and never whichever week the
    Timesheets tab last showed. An explicit `week` still means that whole Sunday-Saturday week.

    from-only means "from that day up to today"; to-only means "start of that
    week up to that day". If both are supplied and from > to, swap so callers do
    not have to worry about order.
    """
    df = _parse_iso_date(date_from)
    dt = _parse_iso_date(date_to)
    if df or dt:
        if df and dt and df > dt:
            df, dt = dt, df
        start = df or (weeks.week_start(dt) if dt else weeks.week_start(date.today()))
        end = dt or date.today()
        return start, end, True
    today = date.today()
    key = (preset or "").strip().lower()
    if key == "today":
        return today, today, True
    if key == "last30":
        return today - timedelta(days=29), today, True
    if key == "week":
        return weeks.week_start(today), today, True
    if not week:
        return weeks.week_start(today), today, False
    start = _parse_week(week)
    return start, start + timedelta(days=6), False


def _parse_employees(value: str | None) -> list[str]:
    """
    A `?employee=` filter that accepts one name, or several separated by commas
    (`?employee=Chris,Hector`). Trimmed, de-duplicated case-insensitively, and
    empty entries dropped. An empty result means "everyone" to the caller.

    Comma-separated rather than repeated params so the same string round-trips
    through a plain <a download> href for the CSV exports, which cannot repeat a
    query key.
    """
    if not value:
        return []
    seen: dict[str, str] = {}
    for part in value.split(","):
        name = part.strip()
        if name and name.lower() not in seen:
            seen[name.lower()] = name
    return list(seen.values())


def _ts_week_range(
    week: str | None, date_from: str | None, date_to: str | None
) -> tuple[date, date, bool]:
    """
    The span of *weeks* an export or summary covers, as (first_sunday,
    last_sunday, is_range).

    Timesheet lines are keyed by their Sunday (`week_start`), so a from/to range
    is widened to whole weeks: a `from` mid-week pulls that whole week, a `to`
    mid-week pulls through the end of its week. Precedence mirrors the clock
    view — explicit from/to beats an explicit week — but the *default* here is
    deliberately LAST week, not this one: payroll runs the week after the fact,
    and the meeting set "last week" as the export default.
    """
    df = _parse_iso_date(date_from)
    dt = _parse_iso_date(date_to)
    if df or dt:
        if df and dt and df > dt:
            df, dt = dt, df
        first = weeks.week_start(df) if df else weeks.week_start(dt)
        last = weeks.week_start(dt) if dt else weeks.week_start(date.today())
        return first, last, True
    if week:
        s = _parse_week(week)
        return s, s, False
    last_week = weeks.week_start(date.today()) - timedelta(days=7)
    return last_week, last_week, False


def _recompute_duration(clock_in: str | None, clock_out: str | None, no_lunch: bool) -> float | None:
    """
    Same math as Timesheet.timesheets.record_punch: lunch deducted unless the
    worker skipped it, and the shop's shift-grace bump applied. Any parse error
    yields None so the row shows up as 'open' in the console rather than
    silently claiming a bogus duration.
    """
    if not (clock_in and clock_out):
        return None
    try:
        span = (datetime.fromisoformat(clock_out) - datetime.fromisoformat(clock_in)).total_seconds() / 3600
    except ValueError:
        return None
    if span < 0:
        return None
    # Lazy import: Timesheet.timesheets pulls in the mobile-app writer path,
    # which we do not need for a read-side helper.
    from Timesheet.timesheets import _apply_shift_grace
    raw = max(0.0, span) - (0.0 if no_lunch else _LUNCH_HOURS)
    return round(_apply_shift_grace(raw), 2)


def _active_employees(conn: sqlite3.Connection) -> list[str]:
    return [
        r["name"]
        for r in conn.execute("SELECT name FROM employees WHERE active = 1 ORDER BY name")
    ]


def _resync_week_to_access(conn: sqlite3.Connection, employee: str, week_start: str) -> bool:
    """
    Re-queue an employee-week for the Access sync after a console-side edit, so
    an admin correction (a direct entry edit, or an approved change request)
    reaches the company database the same way a worker's own save does.

    Without this, the correction lives only in the Hub's SQLite mirror and the
    hours in Access never move -- payroll run from Access would miss it.

    Best-effort: a failure to enqueue is logged, never raised. The entries write
    (the source of truth the console reads) has already committed by the time
    this runs; a queue hiccup must not turn a saved edit into an error.
    """
    try:
        from ts_queue import queue_week
        return queue_week(employee, week_start, tconn=conn, actor="Sunil")
    except Exception:
        logger.exception(
            "console edit saved but could not queue week %s for %s to Access",
            week_start, employee,
        )
        return False


class WorkerUpdateRequest(BaseModel):
    role: Optional[str] = None
    pin: Optional[str] = None
    active: Optional[bool] = None


class WorkerCreateRequest(BaseModel):
    emp_id: str = Field(min_length=1, max_length=10)
    name: str = Field(min_length=1, max_length=100)
    role: str = Field(default="employee")
    pin: str = Field(min_length=4, max_length=4)
    contact_id: Optional[int] = None


@router.get("/employees")
def employees_list(active_only: bool = Query(default=False, description="Leave out workers who are no longer active")):
    """
    Roster used by the filter dropdown on Timesheets and Clock, and the
    Timesheet Worker Access & PIN table on the Users tab.
    """
    conn = _conn()
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(employees)").fetchall()}
        has_pin = "pin" in cols
        q = (
            "SELECT name, emp_id, role, pin, active, contact_id FROM employees ORDER BY active DESC, name"
            if has_pin else
            "SELECT name, emp_id, role, active, contact_id FROM employees ORDER BY active DESC, name"
        )
        try:
            custom = {(r[0] or "").strip().lower(): r[1] for r in conn.execute("SELECT employee, COUNT(*) FROM access_overrides GROUP BY employee")}
        except sqlite3.Error:
            custom = {}
        return {
            "rows": [
                {
                    "name": r["name"],
                    "emp_id": r["emp_id"],
                    "role": r["role"],
                    "pin": r["pin"] if has_pin and r["pin"] else "",
                    "active": bool(r["active"]),
                    "contact_id": r["contact_id"],
                    "customized": custom.get((r["name"] or "").strip().lower(), 0),   # how many ticks differ from the role's defaults
                }
                for r in conn.execute(q)
                if r["active"] or not active_only
            ]
        }
    finally:
        conn.close()


@router.post("/export/render")
async def export_render(request: Request):
    """Render a table the page already shows (client-side data) as csv, xlsx or pdf. Owner session only; see export_formats.render_request."""
    return render_request(await request.body())


@router.get("/employees.csv")
def employees_export_csv(fmt: str = Query(default="csv", alias="format")):
    """Worker roster export for admin / payroll: CSV by default, or `?format=xlsx|pdf`."""
    conn = _conn()
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(employees)").fetchall()}
        has_pin = "pin" in cols
        q = (
            "SELECT emp_id, name, role, pin, active, contact_id FROM employees ORDER BY active DESC, name"
            if has_pin else
            "SELECT emp_id, name, role, '' AS pin, active, contact_id FROM employees ORDER BY active DESC, name"
        )
        rows = [[
            r["emp_id"], r["name"], r["role"],
            r["pin"] if has_pin and r["pin"] else "",
            "yes" if r["active"] else "no",
            r["contact_id"] or ""
        ] for r in conn.execute(q)]
    finally:
        conn.close()
    columns = [Col("Emp ID"), Col("Name"), Col("Role / Access Level"), Col("PIN", sensitive=True), Col("Active"), Col("Contact ID", kind="number")]
    return respond_export(fmt, "Timesheet workers", columns, rows, "timesheet-workers")


@router.patch("/employees/{emp_id}")
def update_worker(emp_id: str, body: WorkerUpdateRequest):
    """
    Update a Timesheet worker's access level (role), sign-in PIN, or active status.
    """
    emp_id = emp_id.strip()
    conn = _conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT emp_id, name, role, active FROM employees WHERE emp_id = ?", (emp_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Worker '{emp_id}' not found.")

        sets = []
        params = []

        if body.role is not None:
            clean_role = body.role.strip().lower()
            if clean_role not in ("employee", "supervisor", "manager", "payroll", "accountant", "sales", "dataentry", "admin"):
                raise HTTPException(status_code=400, detail="Invalid access level/role.")
            sets.append("role = ?")
            params.append(clean_role)

        if body.pin is not None:
            clean_pin = body.pin.strip()
            if not (len(clean_pin) == 4 and clean_pin.isdigit()):
                raise HTTPException(status_code=400, detail="PIN must be exactly 4 digits.")
            # Check collision with other employees
            others = cur.execute(
                "SELECT name, pin, pin_hash FROM employees WHERE emp_id != ?", (emp_id,)
            ).fetchall()
            from Timesheet import auth as ts_auth
            for o in others:
                if (o["pin"] and o["pin"] == clean_pin) or (o["pin_hash"] and ts_auth.verify_secret(clean_pin, o["pin_hash"])):
                    raise HTTPException(
                        status_code=409,
                        detail=f"That PIN is already used by {o['name']}. Choose another PIN.",
                    )
            pin_hash = ts_auth.hash_secret(clean_pin)
            cols = {r["name"] for r in cur.execute("PRAGMA table_info(employees)").fetchall()}
            if "pin" in cols:
                sets.append("pin = ?")
                params.append(clean_pin)
            sets.append("pin_hash = ?")
            params.append(pin_hash)

        if body.active is not None:
            sets.append("active = ?")
            params.append(1 if body.active else 0)

        if not sets:
            raise HTTPException(status_code=400, detail="Nothing to update.")

        params.append(emp_id)
        cur.execute(f"UPDATE employees SET {', '.join(sets)} WHERE emp_id = ?", params)
        conn.commit()

        # Read back updated row
        cols = {r["name"] for r in cur.execute("PRAGMA table_info(employees)").fetchall()}
        has_pin = "pin" in cols
        cur.execute(
            f"SELECT name, emp_id, role, {'pin,' if has_pin else ''} active, contact_id FROM employees WHERE emp_id = ?",
            (emp_id,)
        )
        updated = cur.fetchone()
        return {
            "success": True,
            "emp_id": updated["emp_id"],
            "name": updated["name"],
            "role": updated["role"],
            "pin": updated["pin"] if has_pin and updated["pin"] else "",
            "active": bool(updated["active"]),
            "contact_id": updated["contact_id"],
        }
    finally:
        conn.close()


@router.post("/timesheet-session")
def timesheet_session():
    """
    The owner's way into the workers' own timesheet screen, from the dashboard (Timesheets > Edit timesheets): the same grid, clock log,
    time off and reports a worker uses, with the admin's rights (any worker, any week). Returns a short-lived admin sign-in for that screen.
    The dashboard login is what proves who is asking; no PIN or password is typed or stored.
    """
    from Timesheet import auth as ts_auth
    token = ts_auth.make_token(ts_auth.OWNER_NAME, "admin", hours=8)
    return {"token": token, "url": "/timesheet?embed=1&login_token=" + token}


@router.post("/employees", status_code=201)
def create_worker(body: WorkerCreateRequest):
    """Register a new Timesheet worker with role and PIN."""
    emp_id = body.emp_id.strip().upper()
    name = body.name.strip()
    role = body.role.strip().lower()
    pin = body.pin.strip()

    if not emp_id:
        raise HTTPException(status_code=400, detail="Employee ID is required.")
    if not name:
        raise HTTPException(status_code=400, detail="Employee name is required.")
    if role not in ("employee", "supervisor", "manager", "payroll", "accountant", "sales", "dataentry", "admin"):
        raise HTTPException(status_code=400, detail="Invalid access level/role.")
    if not (len(pin) == 4 and pin.isdigit()):
        raise HTTPException(status_code=400, detail="PIN must be exactly 4 digits.")

    from Timesheet import auth as ts_auth
    conn = _conn()
    try:
        cur = conn.cursor()
        # Check collision on emp_id or name
        existing = cur.execute(
            "SELECT emp_id, name FROM employees WHERE emp_id = ? OR name = ?", (emp_id, name)
        ).fetchone()
        if existing:
            if existing["emp_id"] == emp_id:
                raise HTTPException(status_code=409, detail=f"Employee ID '{emp_id}' is already registered.")
            raise HTTPException(status_code=409, detail=f"Worker '{name}' is already registered.")

        # Check PIN collision
        for o in cur.execute("SELECT name, pin, pin_hash FROM employees").fetchall():
            if (o["pin"] and o["pin"] == pin) or (o["pin_hash"] and ts_auth.verify_secret(pin, o["pin_hash"])):
                raise HTTPException(status_code=409, detail=f"That PIN is already used by {o['name']}.")

        pin_hash = ts_auth.hash_secret(pin)
        cols = {r["name"] for r in cur.execute("PRAGMA table_info(employees)").fetchall()}
        has_pin = "pin" in cols
        if has_pin:
            cur.execute(
                "INSERT INTO employees (emp_id, name, role, pin, pin_hash, active, contact_id) VALUES (?, ?, ?, ?, ?, 1, ?)",
                (emp_id, name, role, pin, pin_hash, body.contact_id)
            )
        else:
            cur.execute(
                "INSERT INTO employees (emp_id, name, role, pin_hash, active, contact_id) VALUES (?, ?, ?, ?, 1, ?)",
                (emp_id, name, role, pin_hash, body.contact_id)
            )
        conn.commit()
        return {
            "success": True,
            "emp_id": emp_id,
            "name": name,
            "role": role,
            "pin": pin,
            "active": True,
            "contact_id": body.contact_id,
        }
    finally:
        conn.close()


@router.get("/timesheets")
def timesheet_overview(
    week: str | None = Query(default=None),
    employee: str | None = Query(default=None),
):
    """
    One row per employee for a week: what they logged, what the clock recorded,
    and whether their hours can actually reach Access.

    `contact_id` is included because an unmapped employee is the single reason
    a timesheet week parks in needs_review — the console should show that next
    to the hours rather than only in a queue error message.
    """
    conn = _conn()
    try:
        # Land on the most recent week that actually has data, not today's
        # (usually empty) week: hours are logged the week they happen and the
        # console is opened days later, so defaulting to "this week" made a
        # freshly-loaded tab read all zeros even with a full history behind it.
        #
        # A week the caller sends is honoured ONLY when it parses as a date.
        # An empty OR unparseable value both fall through to latest-with-data.
        # The unparseable case matters: a stale cached dashboard once sent the
        # employee roster where a week was expected, which serialised to junk;
        # the old code fed that to _parse_week, which swallowed the error and
        # quietly returned today -- so every hour in the database rendered as a
        # zero and looked like a lost import. Degrading junk to "today" hid a
        # client bug as a data bug; degrading it to real data cannot.
        start = _strict_week_start(week)
        if start is None:
            # Only weeks up to the current one: approved time off books hours into weeks that
            # have not happened yet, and landing on one of those hid the real latest week.
            this_week = weeks.week_start(date.today()).isoformat()
            latest = conn.execute("SELECT MAX(week_start) AS w FROM entries WHERE week_start <= ?",
                                  (this_week,)).fetchone()
            # Punches count too: someone clocking in today creates a clock event
            # but no timesheet entry yet, and landing on an older week made the
            # Clock tab look as if the punch had not been recorded.
            latest_punch = conn.execute("SELECT MAX(work_date) AS d FROM clock_events WHERE work_date <= ?",
                                        (date.today().isoformat(),)).fetchone()
            candidates = [
                w for w in (
                    _strict_week_start(latest["w"] if latest else None),
                    _strict_week_start(latest_punch["d"] if latest_punch else None),
                ) if w is not None
            ]
            start = max(candidates) if candidates else weeks.week_start(date.today())
        end = start + timedelta(days=6)
        emp_filter = (employee or "").strip()
        if emp_filter:
            employees = conn.execute(
                "SELECT emp_id, name, role, active, contact_id FROM employees "
                "WHERE name = ? COLLATE NOCASE",
                (emp_filter,),
            ).fetchall()
        else:
            employees = conn.execute(
                "SELECT emp_id, name, role, active, contact_id FROM employees "
                "WHERE active = 1 ORDER BY name"
            ).fetchall()

        logged = {
            r["employee"]: r["hours"]
            for r in conn.execute(
                "SELECT employee, SUM(total) AS hours FROM entries "
                "WHERE week_start = ? GROUP BY employee",
                (start.isoformat(),),
            )
        }
        lines = {
            r["employee"]: r["n"]
            for r in conn.execute(
                "SELECT employee, COUNT(*) AS n FROM entries "
                "WHERE week_start = ? GROUP BY employee",
                (start.isoformat(),),
            )
        }
        clocked = {
            r["employee"]: r["hours"]
            for r in conn.execute(
                "SELECT employee, SUM(duration) AS hours FROM clock_events "
                "WHERE work_date BETWEEN ? AND ? GROUP BY employee",
                (start.isoformat(), end.isoformat()),
            )
        }
        open_punch = {
            r["employee"]: r["clock_in"]
            for r in conn.execute(
                "SELECT employee, clock_in FROM clock_events "
                "WHERE clock_out IS NULL AND work_date BETWEEN ? AND ?",
                (start.isoformat(), end.isoformat()),
            )
        }

        rows = []
        for e in employees:
            name = e["name"]
            lg = round(logged.get(name) or 0, 2)
            ck = round(clocked.get(name) or 0, 2)
            rows.append({
                "employee": name,
                "emp_id": e["emp_id"],
                "role": e["role"],
                "contact_id": e["contact_id"],
                # An unmapped employee's hours cannot be filed in Access at all.
                "mapped": e["contact_id"] is not None,
                "lines": lines.get(name, 0),
                "logged_hours": lg,
                "clocked_hours": ck,
                # Logged minus clocked. These are not required to match — a
                # worker can log hours for a day they forgot to punch — but a
                # large gap is usually a missing line or a missing punch.
                "variance": round(lg - ck, 2),
                "on_the_clock": name in open_punch,
            })

        # People who actually logged/clocked this week float to the top, still
        # alphabetical within each group. The roster lists all active employees
        # so payroll can see who is MISSING a week -- but in any single week most
        # of them are zero, and burying the five who worked under a screenful of
        # zeros read as "no data at all". Ordering by activity puts the numbers
        # where the eye lands without hiding the no-shows.
        rows.sort(key=lambda r: (
            0 if (r["logged_hours"] or r["clocked_hours"] or r["on_the_clock"]) else 1,
            r["employee"].lower(),
        ))

        return {
            "week_start": start.isoformat(),
            "week_end": end.isoformat(),
            "week_no": weeks.week_number(start),
            "year": start.year,
            "rows": rows,
            "totals": {
                "logged": round(sum(r["logged_hours"] for r in rows), 2),
                "clocked": round(sum(r["clocked_hours"] for r in rows), 2),
                "unmapped": sum(1 for r in rows if not r["mapped"]),
                "on_the_clock": sum(1 for r in rows if r["on_the_clock"]),
            },
        }
    finally:
        conn.close()


@router.get("/timesheets/summary")
def timesheet_summary(
    week: str | None = Query(default=None),
    employee: str | None = Query(default=None),
    date_from: str | None = Query(default=None, alias="from"),
    date_to: str | None = Query(default=None, alias="to"),
):
    """
    Per-employee total hours across a date range — the "employee total hours"
    view the accountant works from before exporting. Same filter surface as
    /timesheets.csv (from/to, or week, or nothing = last week; one or several
    employees), so the on-screen numbers and the CSV always agree.
    """
    first_week, last_week, is_range = _ts_week_range(week, date_from, date_to)
    day_start = first_week
    day_end = last_week + timedelta(days=6)
    names = _parse_employees(employee)
    conn = _conn()
    try:
        sql = (
            "SELECT employee, SUM(total) AS logged, COUNT(*) AS lines "
            "FROM entries WHERE week_start BETWEEN ? AND ?"
        )
        params: list = [first_week.isoformat(), last_week.isoformat()]
        if names:
            sql += " AND LOWER(employee) IN (%s)" % ",".join("?" * len(names))
            params.extend(n.lower() for n in names)
        sql += " GROUP BY employee"
        logged = {r["employee"]: (r["logged"], r["lines"]) for r in conn.execute(sql, params)}

        clk_sql = (
            "SELECT employee, SUM(duration) AS hours FROM clock_events "
            "WHERE work_date BETWEEN ? AND ?"
        )
        clk_params: list = [day_start.isoformat(), day_end.isoformat()]
        if names:
            clk_sql += " AND LOWER(employee) IN (%s)" % ",".join("?" * len(names))
            clk_params.extend(n.lower() for n in names)
        clk_sql += " GROUP BY employee"
        clocked = {r["employee"]: r["hours"] for r in conn.execute(clk_sql, clk_params)}

        roster = {
            r["name"]: r["contact_id"]
            for r in conn.execute("SELECT name, contact_id FROM employees")
        }
    finally:
        conn.close()

    all_names = set(logged) | set(clocked)
    if names:  # keep the caller's selection even when a person logged nothing
        all_names |= {n for n in roster if n.lower() in {x.lower() for x in names}}
    rows = []
    for name in sorted(all_names, key=str.lower):
        lg, lines = logged.get(name, (0, 0))
        rows.append({
            "employee": name,
            "contact_id": roster.get(name),
            "mapped": roster.get(name) is not None,
            "lines": lines,
            "logged_hours": round(lg or 0, 2),
            "clocked_hours": round(clocked.get(name) or 0, 2),
            "variance": round((lg or 0) - (clocked.get(name) or 0), 2),
        })
    return {
        "from": first_week.isoformat(),
        "to": (last_week + timedelta(days=6)).isoformat(),
        "weeks": weeks.week_number(last_week) - weeks.week_number(first_week) + 1
                 if first_week.year == last_week.year else None,
        "range": is_range or first_week != last_week,
        "employees": names,
        "rows": rows,
        "totals": {
            "logged": round(sum(r["logged_hours"] for r in rows), 2),
            "clocked": round(sum(r["clocked_hours"] for r in rows), 2),
            "people": len(rows),
        },
    }


@router.get("/clock")
def clock_detail(
    week: str | None = Query(default=None),
    date_from: str | None = Query(default=None, alias="from"),
    date_to: str | None = Query(default=None, alias="to"),
    employee: str | None = Query(default=None),
    preset: str | None = Query(default=None),
):
    """
    Every punch in the range, newest first -- the audit trail behind the totals.

    Accepts either `?week=YYYY-MM-DD` (Sunday of the week to load) OR a
    `?from=&?to=` pair for an arbitrary range. `?employee=` filters to one
    person, matched case-insensitively; a name that does not appear in the
    roster is not treated as an error (returns an empty range).

    With nothing supplied the range is this week so far (Sunday through today).
    `?preset=today|week|last30` are the quick ranges. The reply carries `today` (the Hub's
    calendar day) and a `summary` of the rows so the page can say what it is showing.
    """
    start, end, is_range = _clock_range(week, date_from, date_to, preset)
    conn = _conn()
    try:
        sql = (
            "SELECT id, employee, work_date, clock_in, clock_out, no_lunch, duration "
            "FROM clock_events WHERE work_date BETWEEN ? AND ?"
        )
        params: list = [start.isoformat(), end.isoformat()]
        emp = (employee or "").strip()
        if emp:
            sql += " AND employee = ? COLLATE NOCASE"
            params.append(emp)
        sql += " ORDER BY work_date DESC, employee, clock_in"

        flags = tsheets.punch_flags(conn, start, end, emp or None)
        rows = [
            {
                "id": r["id"],
                "employee": r["employee"],
                "work_date": r["work_date"],
                **tsheets.flag_fields(flags, r["employee"], r["work_date"]),
                "clock_in": r["clock_in"],
                "clock_out": r["clock_out"],
                "no_lunch": bool(r["no_lunch"]),
                "duration": round(r["duration"], 2) if r["duration"] is not None else None,
                # An open punch is someone still on the clock, or someone who
                # forgot to clock out — the console should surface both.
                "open": r["clock_out"] is None,
            }
            for r in conn.execute(sql, params)
        ]
        return {
            "week_start": start.isoformat(),
            "week_end": end.isoformat(),
            "today": date.today().isoformat(),
            "range": is_range,
            "employee": emp or None,
            "rows": rows,
            "open_count": sum(1 for r in rows if r["open"]),
            "summary": {
                "punches": len(rows),
                "people": len({str(r["employee"]).lower() for r in rows}),
                "hours": round(sum(r["duration"] or 0 for r in rows), 2),
                "open": sum(1 for r in rows if r["open"]),
            },
        }
    finally:
        conn.close()


@router.get("/clock/history")
def clock_history(employee: str = Query(min_length=1), day: str = Query(alias="date")):
    """
    Every punch record kept for one person on one day, oldest first (newest last): who punched or corrected what, the earlier value
    of each replaced one, and the effective clock-in / clock-out the hours use. An audit trail; it never feeds the hours.
    """
    d = _parse_iso_date(day)
    conn = _conn()
    try:
        name = conn.execute("SELECT name FROM employees WHERE name = ? COLLATE NOCASE", (employee.strip(),)).fetchone()
        return tsheets.punch_history(name["name"] if name else employee.strip(), d.isoformat(), conn=conn)
    finally:
        conn.close()


class ClockPatch(BaseModel):
    # Every field optional -- the client sends only what changed. clock_in /
    # clock_out are ISO 8601 datetimes OR an empty string, which means "clear
    # this time" (used to reopen a punch by blanking clock_out). No min_length
    # on those two: the empty string has to survive validation so the handler
    # can turn it into NULL. Format is checked in the handler instead.
    clock_in: str | None = Field(default=None, max_length=40)
    clock_out: str | None = Field(default=None, max_length=40)
    no_lunch: bool | None = None
    work_date: str | None = Field(default=None, min_length=10, max_length=10)

    model_config = ConfigDict(extra="forbid")


@router.patch("/clock/{clock_id}")
def clock_patch(clock_id: int, body: ClockPatch):
    """
    Admin fix for a punch: correct a mistyped time, mark a lunch-skipped shift,
    or move a punch to the right day. The duration is recomputed from the final
    (in, out, no_lunch) so a caller cannot leave the display out of sync with
    the underlying times.
    """
    updates = body.model_dump(exclude_none=True)
    if not updates:
        raise HTTPException(status_code=400, detail="Nothing to update.")

    # Validate any ISO datetimes the caller supplied. sqlite happily stores
    # garbage; we should not. An empty string is allowed here -- it means
    # "clear this time" (reopen the punch) and is turned into NULL below.
    for field in ("clock_in", "clock_out"):
        v = updates.get(field)
        if v:  # non-empty only; "" is the intentional clear sentinel
            try:
                datetime.fromisoformat(v)
            except ValueError:
                raise HTTPException(status_code=422, detail=f"{field} is not a valid ISO datetime.")
    if "work_date" in updates:
        try:
            datetime.strptime(updates["work_date"], "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=422, detail="work_date must be YYYY-MM-DD.")

    conn = _conn()
    try:
        row = conn.execute(
            "SELECT id, employee, work_date, clock_in, clock_out, no_lunch "
            "FROM clock_events WHERE id = ?",
            (clock_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="No such clock event.")

        merged = {
            "clock_in": updates.get("clock_in", row["clock_in"]),
            "clock_out": updates.get("clock_out", row["clock_out"]),
            "no_lunch": bool(updates.get("no_lunch", row["no_lunch"])),
            "work_date": updates.get("work_date", row["work_date"]),
        }
        # A caller who clears an open punch's clock_out (explicitly "") reverts
        # to open. Pydantic filtered None already; treat "" the same way.
        if merged["clock_in"] == "":
            merged["clock_in"] = None
        if merged["clock_out"] == "":
            merged["clock_out"] = None

        if merged["clock_in"] and merged["clock_out"]:
            if datetime.fromisoformat(merged["clock_out"]) < datetime.fromisoformat(merged["clock_in"]):
                raise HTTPException(status_code=422, detail="clock_out cannot be before clock_in.")

        duration = _recompute_duration(
            merged["clock_in"], merged["clock_out"], merged["no_lunch"]
        )
        with conn:
            conn.execute(
                "UPDATE clock_events SET clock_in=?, clock_out=?, no_lunch=?, "
                "work_date=?, duration=?, updated_at=? WHERE id=?",
                (merged["clock_in"], merged["clock_out"], int(merged["no_lunch"]),
                 merged["work_date"], duration, datetime.now().isoformat(timespec="seconds"), clock_id),
            )
            # a deliberate correction: no prompt, every changed time is kept in the punch history
            same_day = merged["work_date"] == row["work_date"]
            for field, old, new in (("in", row["clock_in"], merged["clock_in"]), ("out", row["clock_out"], merged["clock_out"])):
                if (old != new or not same_day) and (old is not None or new is not None):
                    tsheets.log_clock_change(conn, row["employee"], merged["work_date"], "edit", field, old if same_day else None, new,
                                             source="edit", actor="Sunil")
        logger.info("Admin edited clock event %s (%s)", clock_id, row["employee"])
        # Access is the record for punches: push the corrected day, and if the
        # punch moved to another day, clear the day it left.
        try:
            from ts_queue import queue_clock_day, queue_clock_delete
            if merged["work_date"] != row["work_date"]:
                queue_clock_delete(row["employee"], row["work_date"])
            queue_clock_day(row["employee"], merged["work_date"], tconn=conn, actor="Sunil")
        except Exception:
            logger.exception("clock edit saved but could not be queued for Access")
        return {
            "id": clock_id,
            "employee": row["employee"],
            "work_date": merged["work_date"],
            "clock_in": merged["clock_in"],
            "clock_out": merged["clock_out"],
            "no_lunch": merged["no_lunch"],
            "duration": duration,
        }
    finally:
        conn.close()


class EntryPatch(BaseModel):
    sun: float | None = Field(default=None, ge=0, le=24)
    mon: float | None = Field(default=None, ge=0, le=24)
    tue: float | None = Field(default=None, ge=0, le=24)
    wed: float | None = Field(default=None, ge=0, le=24)
    thu: float | None = Field(default=None, ge=0, le=24)
    fri: float | None = Field(default=None, ge=0, le=24)
    sat: float | None = Field(default=None, ge=0, le=24)
    notes: str | None = Field(default=None, max_length=2000)

    model_config = ConfigDict(extra="forbid")


_DAY_COLS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")


@router.patch("/timesheets/entries/{entry_id}")
def entry_patch(entry_id: str, body: EntryPatch):
    """
    Admin correction of a single timesheet line. Day cells + notes only -- the
    line's job/service_item/employee bindings stay put (a mis-assigned line
    should be discarded and re-entered rather than patched, so the audit trail
    still points at who logged it).

    The `total` column is denormalised; recompute it here so the weekly
    overview above (which SUMs `total`) stays consistent.
    """
    updates = body.model_dump(exclude_none=True)
    if not updates:
        raise HTTPException(status_code=400, detail="Nothing to update.")

    conn = _conn()
    try:
        row = conn.execute(
            "SELECT employee, week_start, " + ", ".join(_DAY_COLS) + ", notes "
            "FROM entries WHERE id = ?",
            (entry_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="No such entry.")

        merged = {c: updates.get(c, row[c]) for c in _DAY_COLS}
        notes = updates.get("notes", row["notes"] or "")
        total = round(sum(float(merged[c] or 0) for c in _DAY_COLS), 2)

        with conn:
            conn.execute(
                "UPDATE entries SET sun=?, mon=?, tue=?, wed=?, thu=?, fri=?, sat=?, "
                "total=?, notes=?, updated_at=? WHERE id=?",
                (*[merged[c] for c in _DAY_COLS], total, notes,
                 datetime.now().isoformat(timespec="seconds"), entry_id),
            )
        # Push the corrected week to Access, exactly as a worker save would.
        queued = _resync_week_to_access(conn, row["employee"], row["week_start"])
        logger.info("Admin edited timesheet entry %s (total=%.2f, queued=%s)",
                    entry_id, total, queued)
        return {
            "id": entry_id,
            "notes": notes,
            "total": total,
            "queued": queued,
            **{c: merged[c] for c in _DAY_COLS},
        }
    finally:
        conn.close()


@router.get("/inventory")
def inventory_overview(date_str: str | None = Query(default=None, alias="date"),
                       limit: int = Query(default=0, ge=0, le=100000, description="0 = every line of that date")):
    """
    Physical counts for one date, newest date by default.

    Read straight from Access rather than the mirror: counts are entered by the
    shop and the mirror only carries parts and projects. Opening that ODBC
    connection costs ~500 ms, so the console asks for this on demand — when the
    Inventory section is opened — and never on the 4-second poll.
    """
    import config
    from access_bridge_test import get_connection as get_access_connection
    from mirror.store import mirror_store

    if not config.ACCESS_DB_PATH:
        return {"available": False, "reason": "No Access database configured.",
                "dates": [], "date": None, "rows": []}

    try:
        conn = get_access_connection()
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": f"Access is unreachable: {exc}",
                "dates": [], "date": None, "rows": []}

    try:
        cur = conn.cursor()
        dates = [
            d[0].strftime("%Y-%m-%d")
            for d in cur.execute(
                "SELECT DISTINCT Inventory_Date FROM T_InventoryLog "
                "ORDER BY Inventory_Date DESC"
            ).fetchall()
            if d[0] is not None
        ]
        if not dates:
            return {"available": True, "dates": [], "date": None, "rows": []}

        target = date_str if date_str in dates else dates[0]
        # Columns verified against the live schema: T_InventoryLog carries no
        # Employee_ID. Access reports an unknown identifier as "Too few
        # parameters" rather than "no such column", which is a confusing way to
        # learn you guessed a column name.
        # Every line of the date. This used to be "TOP 400", which silently cut a busy count day (710 lines) short on the screen
        # and in the CSV export; a caller that really wants fewer can still pass ?limit=.
        limit = limit if isinstance(limit, int) else 0           # called directly (the CSV export) the default is a Query object
        day = datetime.strptime(target, "%Y-%m-%d")
        total = cur.execute("SELECT COUNT(*) FROM T_InventoryLog WHERE Inventory_Date = ?", (day,)).fetchone()[0]
        cur.execute(
            "SELECT " + (f"TOP {int(limit)} " if limit else "") + "ID, Part_ID, Quantity, Location_ID, Length, Location_Status "
            "FROM T_InventoryLog WHERE Inventory_Date = ? ORDER BY ID DESC",
            (day,),
        )
        raw = cur.fetchall()

        # Part numbers come from the mirror: it already holds them and a join
        # back into Access per row would multiply the cost of this view.
        store = mirror_store()
        parts = {p["cbf_part_no"]: p for p in store.get_parts()}
        by_id = {}
        for r in cur.execute("SELECT ID, CBFPartNumber FROM T_Parts"):
            by_id[r[0]] = r[1]

        locations = {
            r[0]: f'{r[1]}-{r[2]}-{r[3]}'
            for r in cur.execute("SELECT ID, Rack, [Level], Bin FROM T_StorageLocation")
        }

        rows = []
        for r in raw:
            part_no = by_id.get(r[1])
            meta = parts.get(part_no, {})
            rows.append({
                "id": int(r[0]),
                "part": part_no or f"#{r[1]}",
                "description": meta.get("part_description", ""),
                "quantity": r[2],
                "location": locations.get(r[3], ""),
                "length": r[4],
                "location_status": r[5],
            })

        return {"available": True, "dates": dates, "date": target,
                "rows": rows, "total": int(total), "truncated": len(raw) < int(total)}
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


@router.get("/timesheets/entries")
def timesheet_entries(
    week: str | None = Query(default=None),
    employee: str | None = Query(default=None),
):
    """
    Every line the weekly overview aggregates -- exposed so the admin edit
    modal can list, patch, and re-render one row without a full week refresh.
    """
    start = _parse_week(week)
    conn = _conn()
    try:
        sql = (
            "SELECT id, employee, job, service_item, notes, status, "
            "       sun, mon, tue, wed, thu, fri, sat, total "
            "FROM entries WHERE week_start = ?"
        )
        params: list = [start.isoformat()]
        emp = (employee or "").strip()
        if emp:
            sql += " AND employee = ? COLLATE NOCASE"
            params.append(emp)
        sql += " ORDER BY employee, job"
        return {
            "week_start": start.isoformat(),
            "employee": emp or None,
            "rows": [dict(r) for r in conn.execute(sql, params)],
        }
    finally:
        conn.close()


def _csv_hours(v):
    """A CSV hours cell: nothing entered (empty or 0) is left blank, so a spreadsheet does not show 0s."""
    if v is None or v == "" or v == 0:
        return ""
    return v


def _ts_export_load(week, employee, date_from, date_to) -> dict:
    """The timesheet lines, clocked totals and roster an export covers: shared by the CSV and the QuickBooks IIF."""
    first_week, last_week, is_range = _ts_week_range(week, date_from, date_to)
    clip_from = clip_to = None          # the exact days of a custom range (the IIF writes days, not whole weeks)
    if is_range:
        clip_from, clip_to = _parse_iso_date(date_from), _parse_iso_date(date_to)
        if clip_from and clip_to and clip_from > clip_to:
            clip_from, clip_to = clip_to, clip_from
    day_start = first_week
    day_end = last_week + timedelta(days=6)
    names = _parse_employees(employee)
    conn = _conn()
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
        job_map = tsiif.load_job_map(conn)
        job_types = tsiif.load_job_types(conn)
    finally:
        conn.close()
    return {"entries": entries, "clocked": clocked, "contacts": contacts, "names": names,
            "first_week": first_week, "last_week": last_week, "is_range": is_range, "job_map": job_map,
            "job_types": job_types,
            "date_from": clip_from, "date_to": clip_to}


@router.get("/timesheets.iif")
def timesheet_export_iif(
    week: str | None = Query(default=None),
    employee: str | None = Query(default=None),
    date_from: str | None = Query(default=None, alias="from"),
    date_to: str | None = Query(default=None, alias="to"),
):
    """The same timesheet lines as /timesheets.csv (same filters, same default of last week), as a QuickBooks .IIF file."""
    d = _ts_export_load(week, employee, date_from, date_to)
    used = sorted({e["employee"] for e in d["entries"]})
    try:
        from mirror.store import mirror_store
        lookup = mirror_store().get_contact
    except Exception:  # noqa: BLE001 - no contact copy: the stored names are used
        lookup = lambda cid: None  # noqa: E731
    qb_names, no_qb_name = tsiif.resolve_employee_names({n: d["contacts"].get(n) for n in used}, lookup)
    text = tsiif.build_iif(d["entries"], d["job_map"], job_types=d["job_types"],
                           date_from=d["date_from"], date_to=d["date_to"], qb_names=qb_names)
    filename = tsiif.filename(d["first_week"], d["last_week"], d["is_range"], d["names"])
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    if no_qb_name:
        headers["X-IIF-Warnings"] = tsiif.warning_header(no_qb_name)
    return Response(content=text.encode("utf-8"), media_type="text/plain; charset=utf-8", headers=headers)


TS_EXPORT_COLUMNS = [
    Col("Week start", kind="date"), Col("Week end", kind="date"), Col("Week no", kind="number"), Col("Employee"), Col("Employee ID"),
    Col("Job"), Col("Service item"), Col("Notes"), Col("Status"),
    Col("Sun", kind="hours"), Col("Mon", kind="hours"), Col("Tue", kind="hours"), Col("Wed", kind="hours"),
    Col("Thu", kind="hours"), Col("Fri", kind="hours"), Col("Sat", kind="hours"),
    Col("Line total", kind="hours"), Col("Employee clocked total (range)", kind="hours"),
]


@router.get("/timesheets.csv")
def timesheet_export(
    week: str | None = Query(default=None),
    employee: str | None = Query(default=None),
    date_from: str | None = Query(default=None, alias="from"),
    date_to: str | None = Query(default=None, alias="to"),
    fmt: str = Query(default="csv", alias="format"),
):
    """
    Timesheet lines as CSV (or `?format=xlsx|pdf`), for payroll or a spreadsheet.

    Filter surface (all optional):
      * `?from=&to=`  — an arbitrary date range; widened to whole weeks. This is
        what the accountant uses for a month/quarter/year export.
      * `?week=YYYY-MM-DD` — a single week (back-compatible with the old export).
      * `?employee=A,B,C` — one or several people; blank means everyone.
      * nothing at all — defaults to LAST week, the payroll default.

    One row per employee per timesheet line per week, with the daily split — the
    shape a payroll run needs — plus a once-per-employee clocked total for the
    whole range so logged and clocked can be reconciled outside the Hub.
    """
    d = _ts_export_load(week, employee, date_from, date_to)
    entries, clocked, contacts, names = d["entries"], d["clocked"], d["contacts"], d["names"]
    first_week, last_week, is_range = d["first_week"], d["last_week"], d["is_range"]

    rows = []
    seen = set()
    for e in entries:
        name = e["employee"]
        # The clocked total belongs to the person, not the line: repeating it on
        # every row would double-count the moment anyone sums the column.
        clock_cell = "" if name in seen else _csv_hours(clocked.get(name))
        seen.add(name)
        ws = e["week_start"]
        try:
            we = (datetime.strptime(ws, "%Y-%m-%d").date() + timedelta(days=6)).isoformat()
        except (ValueError, TypeError):
            we = ""
        rows.append([
            ws, we, e["week_no"], name,
            contacts.get(name) or "NOT LINKED",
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
    return respond_export(fmt, "Timesheet lines", TS_EXPORT_COLUMNS, rows, f"timesheet-{tag}",
                          {"filters": {"Weeks": f"{first_week.isoformat()} to {last_week.isoformat()}",
                                       "Employees": ", ".join(names) if names else "everyone"}})


# ── the three admin-only reports, previously reachable only by opening the
# worker-facing Timesheet app and unlocking it with the ADMIN-LK password.
# Wrapping Timesheet.reports directly rather than re-deriving these numbers:
# the whole point is that a figure here and the same figure in the Timesheet
# app's own admin view must never be able to drift apart.

# ── change requests (admin side) ─────────────────────────────────────────
#
# Workers submit these via POST /api/timesheet/change-requests when they need
# a past week corrected. The admin's Notifications tab reads pending ones and
# calls approve/decline here. Approving runs the requested diff through the
# same UPDATE the direct-edit PATCH uses (no separate write path).


class ChangeRequestDecision(BaseModel):
    admin_note: str | None = Field(default=None, max_length=1000)
    model_config = ConfigDict(extra="forbid")


@router.get("/change-requests")
def list_change_requests(status: str | None = Query(default=None)):
    """
    Everything the workers and timesheet admins have submitted, newest first.
    `?status=pending` is what the Notifications tab uses.
    """
    import json as _json

    conn = _conn()
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(change_requests)").fetchall()}
        has_emp_col = "employee" in cols
        emp_select = "cr.employee AS cr_employee," if has_emp_col else "NULL AS cr_employee,"
        kind_select = ("cr.kind AS cr_kind," if "kind" in cols
                       else "'timesheet_edit' AS cr_kind,")
        sql = (
            f"SELECT cr.id, cr.requester, {emp_select} {kind_select} cr.entry_id, cr.week_start, cr.reason, "
            "       cr.changes, cr.status, cr.admin_note, cr.decided_by, "
            "       cr.created_at, cr.decided_at, "
            "       e.employee AS e_employee, "
            "       e.job AS e_job, e.service_item AS e_item, e.notes AS e_notes, "
            "       e.sun AS e_sun, e.mon AS e_mon, e.tue AS e_tue, e.wed AS e_wed, "
            "       e.thu AS e_thu, e.fri AS e_fri, e.sat AS e_sat, e.total AS e_total "
            "FROM change_requests cr "
            "LEFT JOIN entries e ON e.id = cr.entry_id"
        )
        params: list = []
        if status in {"pending", "approved", "declined"}:
            sql += " WHERE cr.status = ?"
            params.append(status)
        sql += " ORDER BY (cr.status = 'pending') DESC, cr.created_at DESC, cr.id DESC"

        rows = []
        for r in conn.execute(sql, params):
            entry = None
            if r["e_job"] is not None:
                entry = {
                    "employee": r["e_employee"],
                    "job": r["e_job"],
                    "service_item": r["e_item"],
                    "notes": r["e_notes"] or "",
                    "total": r["e_total"],
                    "current": {c: r[f"e_{c}"] for c in _DAY_COLS},
                }
            target_emp = (r["cr_employee"] if has_emp_col and r["cr_employee"] else None) or r["e_employee"] or r["requester"]
            rows.append({
                "id": r["id"], "kind": r["cr_kind"] or "timesheet_edit",
                "requester": r["requester"], "employee": target_emp,
                "entry_id": r["entry_id"],
                "week_start": r["week_start"], "reason": r["reason"],
                "changes": _json.loads(r["changes"] or "{}"),
                "entry": entry,
                "status": r["status"], "admin_note": r["admin_note"],
                "decided_by": r["decided_by"], "created_at": r["created_at"],
                "decided_at": r["decided_at"],
            })
        return {"rows": rows}
    finally:
        conn.close()


@router.get("/change-requests/pending-count")
def pending_count():
    """A cheap poll target for the Notifications badge in the nav bar."""
    conn = _conn()
    try:
        n = conn.execute(
            "SELECT COUNT(*) FROM change_requests WHERE status = 'pending'"
        ).fetchone()[0]
        return {"pending": int(n)}
    finally:
        conn.close()


def _load_change_request(conn: sqlite3.Connection, req_id: int) -> sqlite3.Row:
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(change_requests)").fetchall()}
    has_emp = "employee" in cols
    emp_sel = "employee," if has_emp else "NULL AS employee,"
    kind_sel = "kind," if "kind" in cols else "'timesheet_edit' AS kind,"
    row = conn.execute(
        f"SELECT id, requester, {emp_sel} {kind_sel} entry_id, week_start, reason, changes, status "
        "FROM change_requests WHERE id = ?",
        (req_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="No such change request.")
    if row["status"] != "pending":
        raise HTTPException(
            status_code=409,
            detail=f"Change request #{req_id} is already {row['status']}.",
        )
    return row


def _approve_pin_reset(conn: sqlite3.Connection, req: sqlite3.Row,
                       body: ChangeRequestDecision | None) -> dict:
    """
    Grant a "forgot my PIN" request: mint a temporary PIN, force a change on
    next sign-in, and hand the PIN back for the admin to read to the worker.

    Deliberately the same primitives the Users tab already exposes (reset PIN
    + force change), so an approval here and an admin doing it by hand leave
    the account in exactly the same state. The temporary PIN is returned once,
    in this response — it is not stored anywhere the console can re-read it,
    beyond the plaintext column T_AppUsers already keeps.
    """
    import secrets

    import app_users
    import hub_auth
    import login_throttle

    name = (req["requester"] or "").strip()
    user = app_users.get_user(name)
    if user is None:
        raise HTTPException(
            status_code=409,
            detail=f"'{name}' no longer has an app account, so there is no PIN to reset.",
        )

    # Four digits because the app's sign-in pad only types digits, and
    # secrets (not random) because this is a credential, however short-lived.
    temp_pin = f"{secrets.randbelow(10_000):04d}"

    if not app_users.set_pin_hash(user["user_id"], hub_auth.hash_pin(temp_pin), pin=temp_pin):
        raise HTTPException(
            status_code=503,
            detail="Could not write the new PIN to Access (it may be locked). Try again shortly.",
        )
    # Best effort: if the flag column is missing the worker still gets in with
    # the temporary PIN, they just are not forced to replace it.
    app_users.set_must_change_pin(user["user_id"], True)
    # Without this the worker is handed a new PIN and still cannot use it,
    # because the failed attempts that led them here are still counted.
    login_throttle.record_success(user["username"])

    now = datetime.now().isoformat(timespec="seconds")
    with conn:
        conn.execute(
            "UPDATE change_requests SET status='approved', admin_note=?, "
            "decided_by='admin', decided_at=? WHERE id=?",
            ((body.admin_note if body else None) or None, now, req["id"]),
        )
    logger.info("Approved PIN reset #%s for %s (UserID=%s)",
                req["id"], user["username"], user["user_id"])
    return {
        "id": req["id"],
        "status": "approved",
        "kind": "pin_reset",
        "name": user["username"],
        "temp_pin": temp_pin,
        "must_change_pin": True,
    }


@router.post("/change-requests/{req_id}/approve")
def approve_change_request(req_id: int, body: ChangeRequestDecision | None = None):
    """
    Apply the requested diff and mark the request approved. The write goes
    through validation and pushes the updated week to Access via _resync_week_to_access.
    """
    import json as _json

    conn = _conn()
    try:
        req = _load_change_request(conn, req_id)

        # A "forgot my PIN" request is not a timesheet diff — approving it
        # issues a new temporary PIN instead of touching any entry. Handled
        # first so none of the hours validation below runs against its empty
        # `changes`.
        if (req["kind"] or "timesheet_edit") == "pin_reset":
            return _approve_pin_reset(conn, req, body)

        changes = _json.loads(req["changes"] or "{}")

        # Guard rails: validate hour limits
        for c in _DAY_COLS:
            if c in changes:
                v = changes[c]
                if not isinstance(v, (int, float)) or v < 0 or v > 24:
                    raise HTTPException(
                        status_code=422,
                        detail=f"Bad hours on {c}: {v!r} (0-24 only).",
                    )
        if "notes" in changes and not isinstance(changes["notes"], str):
            raise HTTPException(status_code=422, detail="Notes must be text.")

        action = changes.get("action")
        now = datetime.now().isoformat(timespec="seconds")

        # Handle added line
        if action == "add" or str(req["entry_id"]).startswith("new"):
            target_emp = (req["employee"] if ("employee" in req.keys() and req["employee"]) else req["requester"]).strip()
            week_start_str = req["week_start"]
            week_date = date.fromisoformat(week_start_str)
            from Timesheet import timesheets, weeks as ts_weeks
            emp_id = timesheets.employee_id(conn, target_emp) or "XX"
            now_dt = datetime.now()
            entry_id = timesheets._next_id(conn, emp_id, 0, now_dt)
            iso_now = now_dt.isoformat(timespec="seconds")
            week_no = ts_weeks.week_number(week_date)
            year = ts_weeks.week_year(week_date)
            merged = {c: float(changes.get(c) or 0) for c in _DAY_COLS}
            total = round(sum(merged.values()), 2)
            if (req["kind"] or "") == "time_off":
                # The week may already have a line for this kind of time off; a second identical
                # job/item line would be flagged as a duplicate on the worker's grid, so add to it.
                same = conn.execute(
                    "SELECT id, " + ", ".join(_DAY_COLS) + " FROM entries WHERE employee = ? AND week_start = ? "
                    "AND job = ? AND service_item = ?",
                    (target_emp, week_start_str, changes.get("job", ""), changes.get("service_item", "")),
                ).fetchone()
                if same is not None:
                    new_cells = {c: round((same[c] or 0) + merged[c], 2) for c in _DAY_COLS}
                    new_total = round(sum(new_cells.values()), 2)
                    with conn:
                        conn.execute(
                            "UPDATE entries SET " + ", ".join(f"{c} = ?" for c in _DAY_COLS) +
                            ", total = ?, updated_at = ? WHERE id = ?",
                            (*[new_cells[c] for c in _DAY_COLS], new_total, iso_now, same["id"]),
                        )
                        conn.execute(
                            "UPDATE change_requests SET status='approved', admin_note=?, "
                            "decided_by='admin', decided_at=? WHERE id=?",
                            ((body.admin_note if body else None) or None, iso_now, req_id),
                        )
                    queued = _resync_week_to_access(conn, target_emp, week_start_str)
                    logger.info("Approved time-off request #%s (added to entry %s for %s)", req_id, same["id"], target_emp)
                    return {"id": req_id, "status": "approved", "entry_id": same["id"],
                            "total": new_total, "applied": changes, "queued": queued}
            with conn:
                conn.execute(
                    """
                    INSERT INTO entries (id, employee, job, service_item, notes,
                        sun, mon, tue, wed, thu, fri, sat, total,
                        week_start, week_no, year, status, created_at, updated_at)
                    VALUES (?,?,?,?,?, ?,?,?,?,?,?,?,?, ?,?,?,?, ?,?)
                    """,
                    (
                        entry_id, target_emp, changes.get("job", ""), changes.get("service_item", ""),
                        changes.get("notes", ""),
                        merged["sun"], merged["mon"], merged["tue"], merged["wed"],
                        merged["thu"], merged["fri"], merged["sat"], total,
                        week_start_str, week_no, year, "",
                        iso_now, iso_now,
                    )
                )
                conn.execute(
                    "UPDATE change_requests SET status='approved', admin_note=?, "
                    "decided_by='admin', decided_at=? WHERE id=?",
                    ((body.admin_note if body else None) or None, iso_now, req_id),
                )
            queued = _resync_week_to_access(conn, target_emp, week_start_str)
            logger.info("Approved change request #%s (added new entry %s for %s, queued=%s)",
                        req_id, entry_id, target_emp, queued)
            return {"id": req_id, "status": "approved", "entry_id": entry_id,
                    "total": total, "applied": changes, "queued": queued}

        # Handle deleted line
        if action == "delete":
            row = conn.execute(
                "SELECT employee, week_start FROM entries WHERE id = ?",
                (req["entry_id"],),
            ).fetchone()
            if row:
                emp = row["employee"]
                week_start_str = row["week_start"]
                with conn:
                    conn.execute("DELETE FROM entries WHERE id = ?", (req["entry_id"],))
                    conn.execute(
                        "UPDATE change_requests SET status='approved', admin_note=?, "
                        "decided_by='admin', decided_at=? WHERE id=?",
                        ((body.admin_note if body else None) or None, now, req_id),
                    )
                queued = _resync_week_to_access(conn, emp, week_start_str)
            else:
                with conn:
                    conn.execute(
                        "UPDATE change_requests SET status='approved', admin_note=?, "
                        "decided_by='admin', decided_at=? WHERE id=?",
                        ((body.admin_note if body else None) or None, now, req_id),
                    )
                queued = False
            return {"id": req_id, "status": "approved", "entry_id": req["entry_id"],
                    "applied": changes, "queued": queued}

        # Handle line edit
        row = conn.execute(
            "SELECT employee, week_start, job, service_item, " + ", ".join(_DAY_COLS) + ", notes "
            "FROM entries WHERE id = ?",
            (req["entry_id"],),
        ).fetchone()
        if row is None:
            # The line was deleted between submission and approval.
            raise HTTPException(
                status_code=410,
                detail="That line no longer exists. Decline this request instead.",
            )

        merged = {c: (changes[c] if c in changes else row[c]) for c in _DAY_COLS}
        notes = changes.get("notes", row["notes"] or "")
        job = changes.get("job", row["job"])
        service_item = changes.get("service_item", row["service_item"])
        total = round(sum(float(merged[c] or 0) for c in _DAY_COLS), 2)

        with conn:
            conn.execute(
                "UPDATE entries SET job=?, service_item=?, sun=?, mon=?, tue=?, wed=?, thu=?, fri=?, sat=?, "
                "total=?, notes=?, updated_at=? WHERE id=?",
                (job, service_item, *[merged[c] for c in _DAY_COLS], total, notes, now, req["entry_id"]),
            )
            conn.execute(
                "UPDATE change_requests SET status='approved', admin_note=?, "
                "decided_by='admin', decided_at=? WHERE id=?",
                ((body.admin_note if body else None) or None, now, req_id),
            )
        # Re-sync corrected week to Access
        queued = _resync_week_to_access(conn, row["employee"], row["week_start"])
        logger.info("Approved change request #%s -> entry %s for %s (queued=%s)",
                    req_id, req["entry_id"], row["employee"], queued)

        try:
            from mailer import notify
            notify(
                "change_request_decided",
                {
                    "worker": row["employee"],
                    "requester": req["requester"],
                    "week_start": row["week_start"],
                    "decision": "approved",
                    "reviewer": "Admin",
                    "notes": (body.admin_note if body else "") or "",
                },
                dedupe_key=f"change_req_decided:{req_id}",
            )
        except Exception:
            pass

        return {"id": req_id, "status": "approved", "entry_id": req["entry_id"],
                "total": total, "applied": changes, "queued": queued}
    finally:
        conn.close()


@router.post("/change-requests/{req_id}/decline")
def decline_change_request(req_id: int, body: ChangeRequestDecision | None = None):
    """Mark the request declined. No write to entries."""
    conn = _conn()
    try:
        req = _load_change_request(conn, req_id)
        now = datetime.now().isoformat(timespec="seconds")
        with conn:
            conn.execute(
                "UPDATE change_requests SET status='declined', admin_note=?, "
                "decided_by='admin', decided_at=? WHERE id=?",
                ((body.admin_note if body else None) or None, now, req_id),
            )
        logger.info("Declined change request #%s", req_id)

        try:
            from mailer import notify
            notify(
                "change_request_decided",
                {
                    "worker": req["employee"],
                    "requester": req["requester"],
                    "week_start": req["week_start"] if "week_start" in req.keys() else "",
                    "decision": "declined",
                    "reviewer": "Admin",
                    "notes": (body.admin_note if body else "") or "",
                },
                dedupe_key=f"change_req_decided:{req_id}",
            )
        except Exception:
            pass

        return {"id": req_id, "status": "declined"}
    finally:
        conn.close()



@router.get("/clock.csv")
def clock_export(
    week: str | None = Query(default=None),
    date_from: str | None = Query(default=None, alias="from"),
    date_to: str | None = Query(default=None, alias="to"),
    employee: str | None = Query(default=None),
    preset: str | None = Query(default=None),
    fmt: str = Query(default="csv", alias="format"),
):
    """The same filter surface as GET /clock, exported as one row per punch (CSV, or `?format=xlsx|pdf`)."""
    start, end, is_range = _clock_range(week, date_from, date_to, preset)
    conn = _conn()
    try:
        sql = (
            "SELECT employee, work_date, clock_in, clock_out, no_lunch, duration "
            "FROM clock_events WHERE work_date BETWEEN ? AND ?"
        )
        params: list = [start.isoformat(), end.isoformat()]
        emp = (employee or "").strip()
        if emp:
            sql += " AND employee = ? COLLATE NOCASE"
            params.append(emp)
        sql += " ORDER BY work_date, employee, clock_in"
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()

    columns = [Col("Employee"), Col("Work date", kind="date"), Col("Clock in"), Col("Clock out"), Col("No lunch"),
               Col("Duration (h)", kind="hours"), Col("Status")]
    data = [[
        r["employee"], r["work_date"],
        r["clock_in"] or "", r["clock_out"] or "",
        "yes" if r["no_lunch"] else "",
        "" if r["duration"] is None else r["duration"],
        "open" if r["clock_out"] is None else "closed",
    ] for r in rows]
    tag = f"{start.isoformat()}_{end.isoformat()}" + (f"_{emp}" if emp else "")
    return respond_export(fmt, "Clock punches", columns, data, f"clock-{tag}",
                          {"filters": {"From": start.isoformat(), "To": end.isoformat(), "Employee": emp}})


@router.get("/inventory.csv")
def inventory_export(date_str: str | None = Query(default=None, alias="date"), fmt: str = Query(default="csv", alias="format")):
    """
    Physical counts for one date as CSV (or `?format=xlsx|pdf`). Reuses `inventory_overview` so the two
    can never drift; guards the same 'Access unreachable' case by returning a
    single-row file that says so, rather than a confusing empty one.
    """
    body = inventory_overview(date_str=date_str)  # type: ignore[misc]
    if not body.get("available"):
        return respond_export(fmt, "Inventory unavailable", [Col("Inventory unavailable")], [[body.get("reason", "unknown")]],
                              "inventory-unavailable")

    rows = body.get("rows") or []
    target = body.get("date") or "unknown"
    columns = [Col("Date", kind="date"), Col("Part"), Col("Description"), Col("Quantity", kind="number"),
               Col("Length", kind="number"), Col("Location"), Col("Location status")]
    data = [[target, r["part"], r.get("description", ""),
             r.get("quantity", ""), r.get("length", "") or "",
             r.get("location", ""), r.get("location_status", "") or ""] for r in rows]
    return respond_export(fmt, "Inventory counts", columns, data, f"inventory-{target}", {"filters": {"Date": target}})


def _date_arg(value: Optional[str], name: str) -> Optional[date]:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{name} must look like 2026-10-25.")


@router.get("/job-hours")
def job_hours(
    date_from: Optional[str] = Query(default=None, alias="from", description="Count hours worked from this day (blank = all time)"),
    date_to: Optional[str] = Query(default=None, alias="to"),
    q: Optional[str] = Query(default=None, description="Job or customer contains"),
    active_only: bool = Query(default=False, description="Only jobs on the Access job list"),
):
    """Shop-wide hours per job, task-by-task - the workbook's `Job Hours` sheet. Filter by dates, name and active jobs."""
    conn = _conn()
    try:
        return {"tasks": list(tsreports.TASK_COLUMNS),
                "rows": tsreports.job_hours(conn=conn, since=_date_arg(date_from, "from"), until=_date_arg(date_to, "to"), q=q,
                                            active_only=active_only)}
    finally:
        conn.close()


@router.get("/employee-hours")
def employee_hours(
    weeks_back: int = Query(default=0, description="The latest N weeks that have hours; 0 = use the dates (last 90 days to start)"),
    date_from: Optional[str] = Query(default=None, alias="from"),
    date_to: Optional[str] = Query(default=None, alias="to"),
    employee: Optional[str] = Query(default=None),
    job: Optional[str] = Query(default=None),
    active_only: bool = Query(default=False, description="Leave out workers who are no longer active"),
    all_time: bool = Query(default=False, description="Ignore the 90-day default and use every week on file"),
):
    """Weekly Project / Overhead / Training / PTO split. Opens on the last 90 days; filter by dates, person, job and active workers."""
    conn = _conn()
    try:
        since, until = _date_arg(date_from, "from"), _date_arg(date_to, "to")
        if not weeks_back and not all_time and not since and not until:
            since, until = tsreports.default_range()
        return {"rows": tsreports.employee_hours(weeks_back=weeks_back or None, conn=conn, since=since, until=until,
                                                 employee=(employee or "").strip() or None, job=job, active_only=active_only),
                "from": since.isoformat() if since else None, "to": until.isoformat() if until else None}
    finally:
        conn.close()


@router.get("/project-status")
def project_status(active_only: bool = Query(default=False, description="Only jobs on the Access job list")):
    """The release board, highest priority first - the workbook's `Project Release Status`."""
    conn = _conn()
    try:
        return {"rows": tsreports.project_status(conn=conn, active_only=active_only)}
    finally:
        conn.close()


@router.get("/timesheets/history")
def timesheet_history(
    date_from: Optional[str] = Query(default=None, alias="from"),
    date_to: Optional[str] = Query(default=None, alias="to"),
    employee: Optional[str] = Query(default=None),
    job: Optional[str] = Query(default=None),
    service_item: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None, description="Text in the notes, job, item or name"),
    active_only: bool = Query(default=False),
    all_time: bool = Query(default=False, description="Every week on file (5+ years), not just the last 90 days"),
    limit: int = Query(default=500, ge=0, le=100000, description="Rows per page; 0 = every row"),
    offset: int = Query(default=0, ge=0),
):
    """
    Every timesheet line on file, years of it, with filters. Opens on the last 90 days. The page size only sets how much is sent to the
    screen at a time; the counts and hours cover every matching line, and `/timesheets/history.csv` carries them all.
    """
    conn = _conn()
    try:
        since, until = _date_arg(date_from, "from"), _date_arg(date_to, "to")
        if not all_time and not since and not until:
            since, until = tsreports.default_range()
        out = tsreports.history(since=since, until=until, employee=employee, job=job, service_item=service_item, q=q,
                                active_only=active_only, limit=limit, offset=offset, conn=conn)
        out["from"] = since.isoformat() if since else None
        out["to"] = until.isoformat() if until else None
        out["employee_list"] = [r["name"] for r in conn.execute("SELECT name FROM employees ORDER BY active DESC, name COLLATE NOCASE")]
        out["job_list"] = [r["job"] for r in conn.execute("SELECT DISTINCT job FROM entries ORDER BY job COLLATE NOCASE")]
        out["service_item_list"] = [r["service_item"] for r in conn.execute("SELECT DISTINCT service_item FROM entries ORDER BY service_item COLLATE NOCASE")]
        return out
    finally:
        conn.close()


@router.get("/timesheets/monthly")
def timesheet_monthly(year: int = Query(default=None, ge=2000, le=2100), employee: Optional[str] = Query(default=None), active_only: bool = Query(default=False)):
    """Hours per worker per month for one year (this year when none is given), for the History page's Monthly summary."""
    conn = _conn()
    try:
        return tsreports.monthly_hours(year or date.today().year, employee=employee, active_only=active_only, conn=conn)
    finally:
        conn.close()


@router.get("/timesheets/monthly.csv")
def timesheet_monthly_csv(year: int = Query(default=None, ge=2000, le=2100), employee: Optional[str] = Query(default=None),
                          active_only: bool = Query(default=False), fmt: str = Query(default="csv", alias="format")):
    """The monthly summary as a spreadsheet file (CSV, or `?format=xlsx|pdf`)."""
    conn = _conn()
    try:
        data = tsreports.monthly_hours(year or date.today().year, employee=employee, active_only=active_only, conn=conn)
    finally:
        conn.close()
    columns = [Col("Employee"), *(Col(m, kind="hours") for m in tsreports.MONTHS), Col("Total", kind="hours")]
    rows = [[r["employee"], *r["months"], r["total"]] for r in data["rows"]] + [["All employees", *data["totals"], data["total"]]]
    return respond_export(fmt, f"Hours per month {data['year']}", columns, rows, f"timesheet-monthly_{data['year']}",
                          {"filters": {"Year": str(data["year"]), "Employee": employee, "Active only": "yes" if active_only else ""}, "csv_lineterminator": "\r\n"})


@router.get("/timesheets/history.csv")
def timesheet_history_csv(
    date_from: Optional[str] = Query(default=None, alias="from"),
    date_to: Optional[str] = Query(default=None, alias="to"),
    employee: Optional[str] = Query(default=None),
    job: Optional[str] = Query(default=None),
    service_item: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    active_only: bool = Query(default=False),
    all_time: bool = Query(default=False),
    fmt: str = Query(default="csv", alias="format"),
):
    """The same filtered lines as a spreadsheet file - every row, no page size (CSV, or `?format=xlsx|pdf`)."""
    conn = _conn()
    try:
        since, until = _date_arg(date_from, "from"), _date_arg(date_to, "to")
        if not all_time and not since and not until:
            since, until = tsreports.default_range()
        data = tsreports.history(since=since, until=until, employee=employee, job=job, service_item=service_item, q=q,
                                 active_only=active_only, conn=conn)
    finally:
        conn.close()

    columns = [Col("Week starting", kind="date"), Col("Week", kind="number"), Col("Year", kind="number"), Col("Employee"), Col("Job"),
               Col("Service item"), Col("Notes"), *(Col(d, kind="hours") for d in ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")),
               Col("Total", kind="hours"), Col("Status"), Col("Entered"), Col("Last changed")]
    rows = [[r["week_start"], r["week_no"], r["year"], r["employee"], r["job"], r["service_item"], r["notes"] or "",
             *[("" if not r[d] else r[d]) for d in ("sun", "mon", "tue", "wed", "thu", "fri", "sat")],
             r["total"], r["status"] or "", r["created_at"] or "", r["updated_at"] or ""] for r in data["rows"]]
    name = "timesheet-history_" + (since.isoformat() if since else "all") + "_to_" + (until.isoformat() if until else "latest")
    filters = {"From": since.isoformat() if since else "", "To": until.isoformat() if until else "", "Employee": employee, "Job": job,
               "Service item": service_item, "Search": q, "Active only": "yes" if active_only else ""}
    return respond_export(fmt, "Timesheet history", columns, rows, name, {"filters": filters, "csv_lineterminator": "\r\n"})


@router.get("/timesheets/reconcile")
def timesheet_reconcile(
    since: Optional[str] = Query(default=None, description="YYYY-MM-DD; default = Access cutover or last 28 days"),
    until: Optional[str] = Query(default=None, description="YYYY-MM-DD; default = today"),
    employee: Optional[str] = None,
):
    """
    Proof that timesheet.db and MS Access agree for hours and clock punches.
    Read-only on both sides. `queued` items are late, not wrong; `mismatches`
    and `only_in_access` need a look.
    """
    from database import get_setting
    import timesheet_reconcile as rec

    try:
        s = date.fromisoformat(since) if since else None
        u = date.fromisoformat(until) if until else None
    except ValueError:
        raise HTTPException(status_code=422, detail="since/until must be YYYY-MM-DD.")
    try:
        report = rec.reconcile(s, u, employee)
    except Exception as e:  # noqa: BLE001 - Access unreachable etc.
        raise HTTPException(status_code=503, detail=f"Could not compare with Access: {e}")
    report["live_checks"] = {
        "writes_verified": int(get_setting("ts_verify_checked", "0") or 0),
        "mismatches_seen": int(get_setting("ts_verify_mismatches", "0") or 0),
        "last_mismatch": get_setting("ts_verify_last_mismatch"),
    }
    return report


# ── timesheet access levels: role defaults, and the changes an admin makes for one worker ──────────────

class AccessCell(BaseModel):
    resource: str
    permission: str
    self_: bool = Field(alias="self")
    others: bool
    model_config = {"populate_by_name": True}


class AccessSave(BaseModel):
    cells: list[AccessCell]


def _access_layout() -> list[dict]:
    from Timesheet import access
    return [{"key": k, "label": v[0], "perms": [{"key": p, "label": lbl} for p, lbl in v[1]]} for k, v in access.RESOURCES.items()]


def _cells(d: dict) -> dict:
    return {f"{r}|{p}": [int(v[0]), int(v[1])] for (r, p), v in d.items()}


@router.get("/access-levels")
def access_levels(role: str = Query(default="employee"), emp_id: Optional[str] = Query(default=None)):
    """
    The role's default access for each table (the client's Access Permission Level workbook, as kept in Access), and - when a
    worker is named - the changes made for that worker and what they add up to.
    """
    from Timesheet import access
    conn = _conn()
    try:
        name = None
        if emp_id:
            row = conn.execute("SELECT name, role FROM employees WHERE emp_id = ?", (emp_id.strip(),)).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail=f"Worker '{emp_id}' not found.")
            name = row["name"]
        defaults = access.role_defaults(conn, role)
        overrides = access.overrides_for(conn, name) if name else {}
        eff = dict(defaults)
        eff.update(overrides)
        return {"role": role, "role_name": access.role_name(role), "worker": name, "resources": _access_layout(),
                "defaults": _cells(defaults), "overrides": _cells(overrides), "effective": _cells(eff)}
    finally:
        conn.close()


@router.put("/access-levels/{emp_id}")
def save_access_levels(emp_id: str, body: AccessSave):
    """
    Save what the admin ticked for one worker. Only the cells that differ from the worker's role defaults are kept, so
    changing the role's defaults later still reaches everything the admin did not touch. Written to Access first.
    """
    from Timesheet import access
    import access_perms
    conn = _conn()
    try:
        row = conn.execute("SELECT name, role FROM employees WHERE emp_id = ?", (emp_id.strip(),)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail=f"Worker '{emp_id}' not found.")
        defaults = access.role_defaults(conn, row["role"])
        valid = {(r, p) for r, (_l, perms) in access.RESOURCES.items() for p, _x in perms}
        diff = []
        for c in body.cells:
            key = (c.resource, c.permission)
            if key not in valid:
                raise HTTPException(status_code=400, detail=f"Unknown access cell {c.resource}/{c.permission}.")
            if c.resource in access.SINGLE:                 # project status and the workbook's other pages are one yes/no
                c.others = c.self_
            want = (1 if c.self_ else 0, 1 if c.others else 0)
            if tuple(defaults.get(key, (0, 0))) != want:
                diff.append({"resource": c.resource, "permission": c.permission, "self": want[0], "others": want[1]})
    finally:
        conn.close()
    access_perms.save_user_overrides(row["name"], diff)
    return {"success": True, "worker": row["name"], "changed_cells": len(diff)}
