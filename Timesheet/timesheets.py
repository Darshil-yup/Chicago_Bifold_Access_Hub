"""
Loading, validating and saving a week of timesheet lines.

This is `SaveTimesheet` / `LoadEmployeeTimesheet` / `ClearRow` from the
workbook's TimeSht module, minus the sheet protection and the copy-paste. The
rules are unchanged; what changes is that a save is one transaction against one
row set instead of a macro walking rows 8..32 and pasting into the hidden `DB`
sheet.

Validation
----------
The workbook computed a per-row message in column O and a per-row error count
in column M, then refused to save while `SUM(M8:M32) <> 0`. Same contract here:
`validate_rows` returns a message per row, `save_week` refuses on any of them.
Two changes, both to messages rather than rules:

  * "Intermidiate empty row" is spelled correctly.
  * "Use Clear Row button" is gone — it told the user to invoke a macro that
    only existed because Excel could not delete a row inside a protected
    sheet. Deleting a row is now just deleting a row.
"""
from __future__ import annotations

import json
import math
import os
from datetime import date, datetime, timedelta

from .hoursfmt import hours_text

from . import db as tdb, pto, weeks

# The workbook's rule, from the `M` column: a full day is eight hours, and any
# weekday short of that on a week already under way is flagged. Advisory only —
# it never blocked a save, and it does not block one here either.
FULL_DAY_HOURS = 8

# This one does block. Not a policy, just arithmetic.
HOURS_IN_A_DAY = 24

# The client's clock-out grace rule (agreed 2026-09-17): 7:53 is the expected
# clocked day. Within 7 minutes short of it (7:46 up to but not including
# 7:53), record a flat 7:45 rather than the odd few minutes actually short -
# close enough to the target that it should not read as a shortfall. Further
# short than that, or at/over the target, the real number stands: someone who
# worked 7:23 sees 7:23, someone who worked 8:10 sees 8:10.
_SHIFT_TARGET_HOURS = 7 + 53 / 60
_SHIFT_GRACE_HOURS = 7 / 60
_SHIFT_ROUNDED_HOURS = 7.75  # 7:45


def _apply_shift_grace(hours: float | None) -> float | None:
    if hours is None or hours >= _SHIFT_TARGET_HOURS:
        return hours
    if hours >= _SHIFT_TARGET_HOURS - _SHIFT_GRACE_HOURS:
        return _SHIFT_ROUNDED_HOURS
    return hours


def _round_quarter(hours: float | None) -> float:
    """
    The client's pay rule (meeting of 3 Nov 2026): a day's paid hours are rounded to the nearest 15 minutes, halves up
    (1.39 -> 1.50, 7.96 -> 8.00, 7.39 -> 7.50). Never negative. The shift grace above gives the same result for 7:46-7:52
    (7.75), so it stays where punches are stored without changing any paid figure.
    """
    if not hours or hours <= 0:
        return 0.0
    return math.floor(hours * 4 + 0.5 + 1e-9) / 4


# Time-off service items under the "Time Off" job. The first four are paid time off and add to
# paid hours; Unpaid is time away that is not paid and is shown on its own.
HOLIDAY_PAY_ITEM = "holiday pay"
PAID_TIME_OFF_ITEMS = ("p.t.o.", "sick", "auth. t.o.", HOLIDAY_PAY_ITEM)
UNPAID_ITEM = "unpaid"


def _exact_hours(clock_in: str | None, clock_out: str | None, no_lunch: int) -> float | None:
    """Clock-out minus clock-in (less the 30-minute lunch unless waived), with no grace rule applied."""
    if not (clock_in and clock_out):
        return None
    try:
        span = (datetime.fromisoformat(clock_out) - datetime.fromisoformat(clock_in)).total_seconds() / 3600
    except ValueError:
        return None
    return round(max(0.0, span - (0 if no_lunch else 0.5)), 2)


def _time_off_daily(rows: list[dict]) -> tuple[dict, dict]:
    """(paid time off, unpaid) hours per day column, from the "Time Off" lines of `rows`."""
    paid = {col: 0.0 for col in tdb.DAY_COLUMNS}
    unpaid = {col: 0.0 for col in tdb.DAY_COLUMNS}
    for r in rows:
        if (r.get("job") or "").strip().lower() != "time off":
            continue
        item = (r.get("service_item") or "").strip().lower()
        target = paid if item in PAID_TIME_OFF_ITEMS else unpaid if item == UNPAID_ITEM else None
        if target is None:
            continue
        for col in tdb.DAY_COLUMNS:
            target[col] = round(target[col] + (r.get(col) or 0.0), 2)
    return paid, unpaid


def _time_off_all_daily(rows: list[dict]) -> dict:
    """Every hour on a "Time Off" line per day column, paid or not (those hours are not work the clock covers)."""
    out = {col: 0.0 for col in tdb.DAY_COLUMNS}
    for r in rows:
        if (r.get("job") or "").strip().lower() == "time off":
            for col in tdb.DAY_COLUMNS:
                out[col] = round(out[col] + (r.get(col) or 0.0), 2)
    return out


def _paid_daily(logged: dict, time_off_all: dict, counted: dict, paid_off: dict) -> dict:
    """
    Paid hours per day (the client's rule): the LESSER of the hours the worker logged on work lines and the hours the clock counted
    (clocked time with the shift grace), plus paid time off. A day logged at 8.00 and clocked at 8.05 pays 8.00; logged 8.00 and
    clocked 7.5 pays 7.5. Hours on Time Off lines are not work, so they are taken out of what was logged before the comparison.
    Each day's total (work plus paid time off) is then rounded to the nearest 15 minutes, per day, so a week's paid total is the sum
    of whole quarter hours.
    """
    out = {}
    for col in tdb.DAY_COLUMNS:
        work_logged = max(0.0, round((logged.get(col) or 0.0) - (time_off_all.get(col) or 0.0), 2))
        out[col] = _round_quarter(min(work_logged, counted.get(col, 0.0)) + (paid_off.get(col) or 0.0))
    return out


def _trim(value: float) -> str:
    """8.0 -> '8', 8.25 -> '8.25'. For messages, where a trailing .0 reads oddly."""
    return f"{value:g}"


class ValidationError(ValueError):
    """A week that cannot be saved. `.rows` maps row index -> message."""

    def __init__(self, rows: dict[int, str]):
        self.rows = rows
        super().__init__("; ".join(f"row {i + 1}: {m}" for i, m in sorted(rows.items())))


def _clean(row: dict) -> dict:
    """One posted row, coerced. Unknown keys are dropped."""
    days = {}
    for col in tdb.DAY_COLUMNS:
        v = row.get(col)
        try:
            hours = float(v) if v not in (None, "") else 0.0
        except (TypeError, ValueError):
            hours = 0.0
        # Negative hours are never meaningful and the workbook's numeric-only
        # Worksheet_Change guard did not catch them.
        days[col] = round(max(0.0, hours), 2)
    return {
        "id": (row.get("id") or "").strip(),
        "job": (row.get("job") or "").strip(),
        "service_item": (row.get("service_item") or "").strip(),
        "notes": (row.get("notes") or "").strip(),
        "status": (row.get("status") or "").strip(),
        **days,
        "total": round(sum(days.values()), 2),
    }


def validate_rows(rows: list[dict]) -> dict[int, str]:
    """
    {row_index: message} for every row that cannot be saved. Empty when clean.

    Order matters and matches the workbook's nested IFs: a duplicate is
    reported as a duplicate even if it is also missing time.
    """
    problems: dict[int, str] = {}
    seen: dict[tuple[str, str, str, str], int] = {}

    for i, row in enumerate(rows):
        # Status is part of the identity. A bank recall deliberately creates a
        # "Pay" row alongside the "Bank" row it came from, with the same job,
        # service item and notes — without this the recall left behind a week
        # that could never be saved again. (The workbook's own COUNTIFS ignored
        # status too, and had the same trap.)
        key = (row["job"], row["service_item"], row["notes"], row["status"])
        if row["job"] and key in seen:
            problems[i] = "Duplicate entry"
            continue
        if row["job"]:
            seen[key] = i

        if not row["job"]:
            if row["total"]:
                problems[i] = "Missing job selection"
            elif any(r["job"] for r in rows[i + 1:]):
                problems[i] = "Intermediate empty row"
        elif not row["service_item"]:
            problems[i] = "Select a service item"
        elif not row["total"]:
            problems[i] = "Enter time"
        elif any(row[col] > HOURS_IN_A_DAY for col in tdb.DAY_COLUMNS):
            # A day has 24 hours. Nothing stopped "99" being typed where "9"
            # was meant — the workbook checked only that the cell was numeric,
            # and an HTML `max` attribute does not constrain a typed value.
            problems[i] = f"No more than {HOURS_IN_A_DAY} hours in a day"

    # The same impossibility spread over several rows: four lines of 8 hours
    # against one Monday is 32. Flagged on every row that contributes, so it is
    # obvious which ones to correct.
    for col, label in zip(tdb.DAY_COLUMNS, tdb.DAY_LABELS):
        day_total = sum(r[col] for r in rows)
        if day_total > HOURS_IN_A_DAY:
            for i, row in enumerate(rows):
                if row[col]:
                    problems.setdefault(i, f"{label} totals {hours_text(day_total)} hours")

    return problems


def _catalogue_problems(conn, rows: list[dict], employee: str, week_start: date) -> dict[int, str]:
    """
    Reject a job or service item that is not on the lists the worker app offers.

    The screen only lets people pick from those lists, so this only ever trips on
    a hand-built request or a stale tab. It matters because an unknown job name
    does not stop at timesheet.db: the Access writer is built to CREATE a missing
    job as a new contact in the client's contact list, so a typo here would put a
    junk record into their company database.

    A line that is already saved (same id, same job, same item) is left alone, so
    an old week that mentions a since-retired job can still be re-saved.
    """
    job_types: dict[str, set[str]] = {}
    for r in conn.execute("SELECT job_name, type FROM jobs"):
        job_types.setdefault(r["job_name"], set()).add(r["type"])
    items = {(r["type"], r["item"]) for r in conn.execute("SELECT type, item FROM service_items")}
    saved = {
        r["id"]: (r["job"], r["service_item"])
        for r in conn.execute(
            "SELECT id, job, service_item FROM entries WHERE employee = ? AND week_start = ?",
            (employee, week_start.isoformat()),
        )
    }

    problems: dict[int, str] = {}
    for i, row in enumerate(rows):
        if not row["job"] or saved.get(row["id"]) == (row["job"], row["service_item"]):
            continue
        types = job_types.get(row["job"])
        if types is None:
            problems[i] = f"Unknown job '{row['job']}'. Pick one from the list."
        elif row["service_item"] and not any((t, row["service_item"]) in items for t in types):
            problems[i] = f"'{row['service_item']}' is not a service item for {row['job']}."
    return problems


def limit_enabled() -> bool:
    """The "logged hours cannot exceed clocked hours" rule is on unless TS_LIMIT_LOGGED_TO_CLOCKED is 0 / false / no / off in hub.env."""
    return os.getenv("TS_LIMIT_LOGGED_TO_CLOCKED", "1").strip().lower() not in ("0", "false", "no", "off")


def clock_limit_problems(conn, employee: str, week_start: date, rows: list[dict], today: date | None = None) -> dict[int, str]:
    """
    {row_index: message} for every row on a day where the job hours would exceed the clock (the client's rule, 3 Nov 2026).

    Per day, the work lines (everything except the "Time Off" job, which has no punch) are added together and compared with the
    clocked time for that day rounded to the nearest 15 minutes, the figure paid hours use. A day with no punch has nothing clocked;
    a punch with no clock-out counts as nothing too, except today, while the worker is still clocked in. Days after today are not
    checked. A save may keep or lower the hours a day already holds, so an old week that is over can still be re-saved, but it can
    never add to them.
    """
    today = today or date.today()
    cols = tdb.DAY_COLUMNS

    def is_work(job: str) -> bool:
        return (job or "").strip().lower() != "time off"

    logged = {c: round(sum(r[c] for r in rows if is_work(r["job"])), 2) for c in cols}
    if not any(logged.values()):
        return {}
    stored = {c: 0.0 for c in cols}
    for r in conn.execute("SELECT job, sun, mon, tue, wed, thu, fri, sat FROM entries WHERE employee = ? AND week_start = ?",
                          (employee, week_start.isoformat())):
        if is_work(r["job"]):
            for c in cols:
                stored[c] = round(stored[c] + (r[c] or 0.0), 2)
    days = [week_start + timedelta(days=i) for i in range(7)]
    punches = {r["work_date"]: r for r in conn.execute(
        "SELECT work_date, clock_in, clock_out, duration FROM clock_events WHERE employee = ? AND work_date BETWEEN ? AND ?",
        (employee, days[0].isoformat(), days[6].isoformat()))}

    problems: dict[int, str] = {}
    for i, (col, day) in enumerate(zip(cols, days)):
        hours = logged[col]
        if hours <= 0 or day > today or hours <= stored[col] + 1e-6:
            continue
        p = punches.get(day.isoformat())
        label, h = tdb.DAY_LABELS[i], hours_text(hours)
        if p is None or not p["clock_in"]:
            msg = f"{label}: {h} h logged but there is no clock record for this day"
        elif not p["clock_out"]:
            if day == today:
                continue                                    # still clocked in: the day's total is not known yet
            msg = f"{label}: {h} h logged but the clock-out is missing"
        else:
            cap = _round_quarter(p["duration"] or 0.0)
            if hours <= cap + 1e-6:
                continue
            msg = f"{label}: {h} h logged, only {hours_text(cap)} h clocked"
        for j, r in enumerate(rows):
            if is_work(r["job"]) and r[col]:
                problems.setdefault(j, msg)
    return problems


def _next_id(conn, emp_id: str, index: int, when: datetime) -> str:
    """
    The workbook's ID shape: EmpID + Format(Now(),"yymmdss") + row number.

    Kept so IDs created before and after cutover sort and read alike. A clash
    is only possible if the same employee saved the same row index in the same
    second of the same day, which the disambiguating suffix covers rather than
    silently overwriting someone's line.
    """
    stem = f"{emp_id}{when:%y%m}{when.day}{when:%S}{index + 1:02d}"
    candidate = stem
    suffix = 0
    while conn.execute("SELECT 1 FROM entries WHERE id = ?", (candidate,)).fetchone():
        suffix += 1
        candidate = f"{stem}-{suffix}"
    return candidate


def employee_id(conn, name: str) -> str | None:
    row = conn.execute("SELECT emp_id FROM employees WHERE name = ?", (name,)).fetchone()
    return row["emp_id"] if row else None


def load_week(employee: str, week_start: date, *, conn=None) -> dict:
    """Every line, daily total and clock figure for one or more employees."""
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        emp_clean = (employee or "").strip()
        is_all = emp_clean.lower() in ("__all__", "all", "*")
        raw_names = [n.strip() for n in emp_clean.split(",") if n.strip() and n.strip().lower() not in ("__all__", "all", "*")]
        is_multi = is_all or len(raw_names) > 1

        if is_all:
            sql = (
                "SELECT id, employee, job, service_item, notes, sun, mon, tue, wed, thu, fri, sat, "
                "total, status, paid_hours FROM entries "
                "WHERE week_start = ? ORDER BY employee, rowid"
            )
            params: list = [week_start.isoformat()]
        elif is_multi:
            sql = (
                "SELECT id, employee, job, service_item, notes, sun, mon, tue, wed, thu, fri, sat, "
                "total, status, paid_hours FROM entries "
                "WHERE week_start = ? AND LOWER(employee) IN (%s) ORDER BY employee, rowid"
                % ",".join("?" * len(raw_names))
            )
            params = [week_start.isoformat(), *(n.lower() for n in raw_names)]
        else:
            target_emp = raw_names[0] if raw_names else emp_clean
            sql = (
                "SELECT id, employee, job, service_item, notes, sun, mon, tue, wed, thu, fri, sat, "
                "total, status, paid_hours FROM entries "
                "WHERE employee = ? AND week_start = ? ORDER BY rowid"
            )
            params = [target_emp, week_start.isoformat()]

        rows = [dict(r) for r in conn.execute(sql, params)]

        days = weeks.week_days(week_start)
        logged = {
            col: round(sum(r[col] for r in rows), 2) for col in tdb.DAY_COLUMNS
        }

        # Clocked hours
        clocked, punches = {}, {}
        counted: dict[str, float] = {}                       # graced hours the pay is based on
        counted_by_emp: dict[str, dict[str, float]] = {}
        clocked_by_emp: dict[str, dict[str, float]] = {}  # employee -> day column -> hours, multi-mode only
        clk_sql = (
            "SELECT work_date, employee, clock_in, clock_out, no_lunch, duration FROM clock_events "
            "WHERE work_date BETWEEN ? AND ?"
        )
        clk_params: list = [days[0].isoformat(), days[6].isoformat()]
        if is_multi and not is_all:
            clk_sql += " AND LOWER(employee) IN (%s)" % ",".join("?" * len(raw_names))
            clk_params.extend(n.lower() for n in raw_names)
        elif not is_multi:
            target_emp = raw_names[0] if raw_names else emp_clean
            clk_sql += " AND employee = ?"
            clk_params.append(target_emp)

        for c in conn.execute(clk_sql, clk_params):
            i = (date.fromisoformat(c["work_date"]) - week_start).days
            if 0 <= i < 7:
                col = tdb.DAY_COLUMNS[i]
                # Clocked shows the true punch-to-punch time; the stored duration (with the 7:46-7:52
                # grace) is what paid hours are based on.
                graced = c["duration"] or 0.0
                exact = _exact_hours(c["clock_in"], c["clock_out"], c["no_lunch"])
                dur = graced if exact is None else exact
                clocked[col] = round(clocked.get(col, 0.0) + dur, 2)
                counted[col] = round(counted.get(col, 0.0) + graced, 2)
                counted_by_emp.setdefault(c["employee"] or "Unknown", {})
                counted_by_emp[c["employee"] or "Unknown"][col] = round(
                    counted_by_emp[c["employee"] or "Unknown"].get(col, 0.0) + graced, 2)
                if not is_multi:
                    punches[col] = {
                        "clock_in": c["clock_in"],
                        "clock_out": c["clock_out"],
                    }
                elif dur:
                    per_day = clocked_by_emp.setdefault(c["employee"] or "Unknown", {})
                    per_day[col] = round(per_day.get(col, 0.0) + dur, 2)

        # Build by_employee summary when multi
        by_employee = {}
        if is_multi:
            def _blank_emp(emp: str) -> dict:
                return {
                    "employee": emp,
                    "rows": [],
                    "logged_total": 0.0,
                    "logged_daily": {col: 0.0 for col in tdb.DAY_COLUMNS},
                    "clocked_total": 0.0,
                    "clocked_daily": {col: 0.0 for col in tdb.DAY_COLUMNS},
                }

            for r in rows:
                emp = r.get("employee") or "Unknown"
                if emp not in by_employee:
                    by_employee[emp] = _blank_emp(emp)
                by_employee[emp]["rows"].append(r)
                by_employee[emp]["logged_total"] = round(by_employee[emp]["logged_total"] + (r.get("total") or 0.0), 2)
                for col in tdb.DAY_COLUMNS:
                    by_employee[emp]["logged_daily"][col] = round(by_employee[emp]["logged_daily"][col] + (r.get(col) or 0.0), 2)

            # A worker can punch the clock without logging a job line (or vice
            # versa) - the combined "Logged vs Clocked" comparison this screen
            # exists for only means something if both figures show up per
            # worker even when one side of them is empty.
            for emp, per_day in clocked_by_emp.items():
                if emp not in by_employee:
                    by_employee[emp] = _blank_emp(emp)
                by_employee[emp]["clocked_daily"].update(per_day)
                by_employee[emp]["clocked_total"] = round(sum(per_day.values()), 2)

        paid_off, unpaid = _time_off_daily(rows)
        paid_daily = _paid_daily(logged, _time_off_all_daily(rows), counted, paid_off)
        for emp, info in by_employee.items():
            e_off, e_unpaid = _time_off_daily(info["rows"])
            e_counted = counted_by_emp.get(emp, {})
            info["paid_time_off_daily"] = e_off
            info["unpaid_daily"] = e_unpaid
            info["paid_daily"] = _paid_daily(info["logged_daily"], _time_off_all_daily(info["rows"]), e_counted, e_off)
            info["paid_total"] = round(sum(info["paid_daily"].values()), 2)

        return {
            "employee": emp_clean,
            "is_multi": is_multi,
            "time_off_requests": ([] if is_multi else pto.week_requests(conn, raw_names[0] if raw_names else emp_clean, week_start)),
            "paid_time_off_daily": paid_off,
            "unpaid_daily": unpaid,
            "paid_daily": paid_daily,
            "paid_total": round(sum(paid_daily.values()), 2),
            "selected_employees": raw_names if raw_names else (["All active workers"] if is_all else [emp_clean]),
            "by_employee": by_employee,
            "week_start": week_start.isoformat(),
            "week_no": weeks.week_number(week_start),
            "year": weeks.week_year(week_start),
            "label": weeks.label(week_start),
            "dates": [d.isoformat() for d in days],
            "rows": rows,
            "logged_daily": logged,
            "logged_total": round(sum(logged.values()), 2),
            "clocked_daily": clocked,
            "clocked_total": round(sum(v for v in clocked.values() if v), 2),
            "punches": punches,
        }
    finally:
        if own:
            conn.close()


def save_week(employee: str, week_start: date, rows: list[dict], *, conn=None, today: date | None = None,
              limit_to_clock: bool = True) -> dict:
    """
    Replace one employee-week with `rows`.

    Rows absent from the payload are deleted — that is how the workbook's
    "clear the row and save" worked, and it keeps the screen the whole truth
    for that week. Raises ValidationError before touching anything.
    """
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        cleaned = [_clean(r) for r in rows]
        # Trailing blank rows are the empty grid lines, not omissions.
        while cleaned and not cleaned[-1]["job"] and not cleaned[-1]["total"]:
            cleaned.pop()

        if len(cleaned) > tdb.MAX_ROWS_PER_WEEK:
            raise ValidationError(
                {tdb.MAX_ROWS_PER_WEEK: f"A week holds at most {tdb.MAX_ROWS_PER_WEEK} rows."}
            )

        problems = validate_rows(cleaned)
        for i, msg in _catalogue_problems(conn, cleaned, employee, week_start).items():
            problems.setdefault(i, msg)
        if limit_to_clock and limit_enabled():
            for i, msg in clock_limit_problems(conn, employee, week_start, cleaned, today).items():
                problems.setdefault(i, msg)
        if problems:
            raise ValidationError(problems)

        emp_id = employee_id(conn, employee)
        if emp_id is None:
            raise ValidationError({0: f"Unknown employee '{employee}'."})

        now = datetime.now()
        iso_now = now.isoformat(timespec="seconds")
        week_no = weeks.week_number(week_start)
        year = weeks.week_year(week_start)
        kept: list[str] = []

        with conn:
            for i, row in enumerate(cleaned):
                entry_id = row["id"] or _next_id(conn, emp_id, i, now)
                kept.append(entry_id)
                conn.execute(
                    """
                    INSERT INTO entries (id, employee, job, service_item, notes,
                        sun, mon, tue, wed, thu, fri, sat, total,
                        week_start, week_no, year, status, created_at, updated_at)
                    VALUES (?,?,?,?,?, ?,?,?,?,?,?,?,?, ?,?,?,?, ?,?)
                    ON CONFLICT(id) DO UPDATE SET
                        job=excluded.job, service_item=excluded.service_item,
                        notes=excluded.notes, sun=excluded.sun, mon=excluded.mon,
                        tue=excluded.tue, wed=excluded.wed, thu=excluded.thu,
                        fri=excluded.fri, sat=excluded.sat, total=excluded.total,
                        status=excluded.status, updated_at=excluded.updated_at
                    """,
                    (
                        entry_id, employee, row["job"], row["service_item"], row["notes"],
                        row["sun"], row["mon"], row["tue"], row["wed"], row["thu"],
                        row["fri"], row["sat"], row["total"],
                        week_start.isoformat(), week_no, year, row["status"],
                        iso_now, iso_now,
                    ),
                )

            if kept:
                placeholders = ",".join("?" * len(kept))
                conn.execute(
                    f"DELETE FROM entries WHERE employee = ? AND week_start = ? "
                    f"AND id NOT IN ({placeholders})",
                    (employee, week_start.isoformat(), *kept),
                )
            else:
                # An empty sheet clears the week. (`id NOT IN (NULL)` is never true, so deleting the last line did nothing.)
                conn.execute("DELETE FROM entries WHERE employee = ? AND week_start = ?", (employee, week_start.isoformat()))

        return load_week(employee, week_start, conn=conn)
    finally:
        if own:
            conn.close()


# ── clock in / out ──────────────────────────────────────────────────────────

class PunchExists(Exception):
    """
    A clock-in (or clock-out) was tapped when that day already has one. Nothing was changed: the caller shows the worker the
    earlier time and, if they confirm, repeats the punch with confirm_overwrite=True.
    """

    def __init__(self, attempted: str, existing: dict, at: str):
        super().__init__(f"clock-{attempted} already recorded for the day")
        self.attempted, self.existing, self.at = attempted, existing, at


def _exec_log(conn, sql: str, args: tuple) -> None:
    try:
        conn.execute(sql, args)
    except Exception as e:  # noqa: BLE001 - a database that predates the table: create it, then go on
        if "no such table" not in str(e):
            raise
        tdb.ensure_punch_log(conn)
        conn.execute(sql, args)


def log_clock_change(conn, employee: str, work_date: str, action: str, field: str, old: str | None, new: str | None, *,
                     source: str, actor: str | None, at: str | None = None) -> None:
    """
    Append one record to the punch history (clock_punch_log), in the caller's transaction. When a value is being replaced, the
    earlier records for that time are flagged `replaced` (the only column ever updated). The history is an audit trail only: hours
    are always read from clock_events.
    """
    at = at or datetime.now().isoformat(timespec="seconds")
    if old is not None:
        _exec_log(conn, "UPDATE clock_punch_log SET replaced = 1 WHERE employee = ? AND work_date = ? AND field = ? AND replaced = 0",
                  (employee, work_date, field))
    _exec_log(conn, "INSERT INTO clock_punch_log (employee, work_date, action, field, old_value, new_value, replaced, source, actor, logged_at) "
                    "VALUES (?,?,?,?,?,?,0,?,?,?)", (employee, work_date, action, field, old, new, source, actor, at))


def punch(employee: str, kind: str, *, no_lunch: bool = False, when: datetime | None = None,
          conn=None, confirm_overwrite: bool = False, source: str = "self", actor: str | None = None) -> dict:
    """
    Record a clock-in or clock-out for today.

    One row per employee per day, as the workbook enforced. The workbook asked "you have already clocked-in today, overwrite?"
    before a second punch replaced the first; here that question is `PunchExists`, raised (and nothing changed) when the day
    already has that punch and `confirm_overwrite` is False. Every punch is also appended to the history (clock_punch_log) in the
    same transaction. Duration follows the workbook formula - (out - in) less a half-hour lunch unless `no_lunch`.
    """
    if kind not in ("in", "out"):
        raise ValueError("kind must be 'in' or 'out'")

    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        when = when or datetime.now()
        today = when.date().isoformat()
        stamp = when.isoformat(timespec="seconds")

        # Take the write lock BEFORE reading. The next row id is MAX(id)+1 and a
        # person's day-row is read-then-written; with a deferred transaction two
        # people clocking in within the same instant (a shop terminal at 7:00)
        # both read the same MAX and the loser failed with "UNIQUE constraint
        # failed: clock_events.id" - a 500 on the worker's screen and a lost
        # punch. BEGIN IMMEDIATE makes the whole read-modify-write one step.
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        with conn:
            row = conn.execute(
                "SELECT * FROM clock_events WHERE employee = ? AND work_date = ?",
                (employee, today),
            ).fetchone()

            clock_in = row["clock_in"] if row else None
            clock_out = row["clock_out"] if row else None
            previous = clock_in if kind == "in" else clock_out
            if previous and not confirm_overwrite:
                raise PunchExists(kind, {"clock_in": clock_in, "clock_out": clock_out}, stamp)
            if kind == "in":
                clock_in = stamp
            else:
                clock_out = stamp

            duration = None
            if clock_in and clock_out:
                span = (
                    datetime.fromisoformat(clock_out) - datetime.fromisoformat(clock_in)
                ).total_seconds() / 3600
                # Full precision into the grace check, THEN round: 7:53 as a
                # decimal (7.8833...) does not survive a 2-decimal round
                # cleanly (7.88 < 7.8833...), which falsely put an exact 7:53
                # punch inside the grace window below it.
                raw_duration = max(0.0, max(0.0, span) - (0 if no_lunch else 0.5))     # a short punch pair is 0, never negative
                duration = round(_apply_shift_grace(raw_duration), 2)

            if row:
                conn.execute(
                    "UPDATE clock_events SET clock_in=?, clock_out=?, no_lunch=?, "
                    "duration=?, updated_at=? WHERE employee=? AND work_date=?",
                    (clock_in, clock_out, int(no_lunch), duration, stamp, employee, today),
                )
            else:
                next_id = conn.execute(
                    "SELECT COALESCE(MAX(id), 0) + 1 FROM clock_events"
                ).fetchone()[0]
                conn.execute(
                    "INSERT INTO clock_events (id, employee, work_date, clock_in, "
                    "clock_out, no_lunch, duration, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                    (next_id, employee, today, clock_in, clock_out,
                     int(no_lunch), duration, stamp),
                )
            log_clock_change(conn, employee, today, kind, kind, previous, stamp, source=source, actor=actor or employee, at=stamp)

        return {
            "employee": employee, "work_date": today,
            "clock_in": clock_in, "clock_out": clock_out,
            "no_lunch": no_lunch, "duration": duration,
        }
    finally:
        if own:
            conn.close()


def punch_flags(conn, start: date, end: date, employee: str | None = None) -> dict:
    """{(employee lower-cased, 'YYYY-MM-DD'): (records kept, any replaced, any correction)} for the days in a range, for the history chip."""
    sql = ("SELECT lower(trim(employee)) AS e, work_date, COUNT(*) AS n, MAX(replaced) AS r, MAX(action = 'edit') AS ed FROM clock_punch_log "
           "WHERE work_date BETWEEN ? AND ?")
    args: list = [start.isoformat(), end.isoformat()]
    if employee:
        sql += " AND lower(trim(employee)) = ?"
        args.append(employee.strip().lower())
    try:
        return {(r["e"], r["work_date"]): (r["n"], bool(r["r"]), bool(r["ed"])) for r in conn.execute(sql + " GROUP BY e, work_date", args)}
    except Exception:  # noqa: BLE001            # a database from before the history existed
        return {}


def flag_fields(flags: dict, employee: str, work_date: str) -> dict:
    """The history-chip fields a clock log row carries: records kept, whether a value was replaced, whether it was corrected."""
    n, replaced, edited = flags.get((str(employee).strip().lower(), work_date), (0, False, False))
    return {"punches": n, "replaced": replaced, "edited": edited}


def punch_history(employee: str, work_date: str, *, conn=None) -> dict:
    """The kept records for one employee-day, oldest first (newest last), with the effective clock-in / clock-out beside them."""
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        eff = conn.execute("SELECT clock_in, clock_out FROM clock_events WHERE employee = ? AND work_date = ? COLLATE NOCASE",
                           (employee, work_date)).fetchone()
        try:
            recs = [dict(r) for r in conn.execute(
                "SELECT id, action, field, old_value, new_value, replaced, source, actor, logged_at FROM clock_punch_log "
                "WHERE lower(trim(employee)) = ? AND work_date = ? ORDER BY id", (employee.strip().lower(), work_date))]
        except Exception:  # noqa: BLE001 - a database from before the history existed
            recs = []
        for r in recs:
            r["replaced"] = bool(r["replaced"])
        return {"employee": employee, "date": work_date, "records": recs,
                "effective": {"clock_in": eff["clock_in"] if eff else None, "clock_out": eff["clock_out"] if eff else None}}
    finally:
        if own:
            conn.close()


def today_punch(employee: str, *, on: date | None = None, conn=None) -> dict | None:
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        row = conn.execute(
            "SELECT employee, work_date, clock_in, clock_out, no_lunch, duration "
            "FROM clock_events WHERE employee = ? AND work_date = ?",
            (employee, (on or date.today()).isoformat()),
        ).fetchone()
        return dict(row) if row else None
    finally:
        if own:
            conn.close()
