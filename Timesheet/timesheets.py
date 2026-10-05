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

from datetime import date, datetime

from . import db as tdb, weeks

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
                    problems.setdefault(i, f"{label} totals {_trim(day_total)} hours")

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
        clk_sql = (
            "SELECT work_date, employee, clock_in, clock_out, duration FROM clock_events "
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
                dur = c["duration"] or 0.0
                clocked[col] = round(clocked.get(col, 0.0) + dur, 2)
                if not is_multi:
                    punches[col] = {
                        "clock_in": c["clock_in"],
                        "clock_out": c["clock_out"],
                    }

        # Bank hours
        if is_all:
            b_row = conn.execute(
                "SELECT COALESCE(SUM(CASE status WHEN 'Bank' THEN total WHEN 'Pay' THEN -total ELSE 0 END), 0) FROM entries"
            ).fetchone()
            b_hours = round(b_row[0] if b_row else 0.0, 2)
        elif is_multi:
            b_sql = (
                "SELECT COALESCE(SUM(CASE status WHEN 'Bank' THEN total WHEN 'Pay' THEN -total ELSE 0 END), 0) FROM entries "
                "WHERE LOWER(employee) IN (%s)" % ",".join("?" * len(raw_names))
            )
            b_row = conn.execute(b_sql, [n.lower() for n in raw_names]).fetchone()
            b_hours = round(b_row[0] if b_row else 0.0, 2)
        else:
            target_emp = raw_names[0] if raw_names else emp_clean
            b_hours = bank_hours(target_emp, conn=conn)

        # Build by_employee summary when multi
        by_employee = {}
        if is_multi:
            for r in rows:
                emp = r.get("employee") or "Unknown"
                if emp not in by_employee:
                    by_employee[emp] = {
                        "employee": emp,
                        "rows": [],
                        "logged_total": 0.0,
                        "logged_daily": {col: 0.0 for col in tdb.DAY_COLUMNS},
                    }
                by_employee[emp]["rows"].append(r)
                by_employee[emp]["logged_total"] = round(by_employee[emp]["logged_total"] + (r.get("total") or 0.0), 2)
                for col in tdb.DAY_COLUMNS:
                    by_employee[emp]["logged_daily"][col] = round(by_employee[emp]["logged_daily"][col] + (r.get(col) or 0.0), 2)

        return {
            "employee": emp_clean,
            "is_multi": is_multi,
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
            "bank_hours": b_hours,
        }
    finally:
        if own:
            conn.close()


def bank_hours(employee: str, *, conn=None) -> float:
    """
    Hours banked and not yet recalled.

    The workbook read this from a `Bank` sheet that its macros wrote to but
    that shipped empty, so the figure on the entry screen was always 0. Here it
    is derived from the entries themselves — Bank rows add, Pay rows (bank
    recalls) subtract — which cannot drift out of step with the ledger.
    """
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        row = conn.execute(
            "SELECT COALESCE(SUM(CASE status WHEN 'Bank' THEN total "
            "WHEN 'Pay' THEN -total ELSE 0 END), 0) FROM entries WHERE employee = ?",
            (employee,),
        ).fetchone()
        return round(row[0], 2)
    finally:
        if own:
            conn.close()


def save_week(employee: str, week_start: date, rows: list[dict], *, conn=None) -> dict:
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

            placeholders = ",".join("?" * len(kept)) or "NULL"
            conn.execute(
                f"DELETE FROM entries WHERE employee = ? AND week_start = ? "
                f"AND id NOT IN ({placeholders})",
                (employee, week_start.isoformat(), *kept),
            )

        return load_week(employee, week_start, conn=conn)
    finally:
        if own:
            conn.close()


# ── clock in / out ──────────────────────────────────────────────────────────

def punch(employee: str, kind: str, *, no_lunch: bool = False, when: datetime | None = None,
          conn=None) -> dict:
    """
    Record a clock-in or clock-out for today.

    One row per employee per day, as the workbook enforced: punching twice
    overwrites, which is what its "you have already clocked-in today, overwrite?"
    prompt did once the user said yes. Duration follows the workbook formula —
    (out − in) less a half-hour lunch unless `no_lunch`.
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
                raw_duration = max(0.0, span) - (0 if no_lunch else 0.5)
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

        return {
            "employee": employee, "work_date": today,
            "clock_in": clock_in, "clock_out": clock_out,
            "no_lunch": no_lunch, "duration": duration,
        }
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


def recall_bank_hours(employee: str, entry_id: str, hours: float, day: str,
                      *, conn=None) -> dict:
    """
    Move `hours` off a banked entry into a new payable row in the same week.

    The workbook's `RecallBankHours`, admin-only. It appended a row with the
    same job/service item, status "Pay", and subtracted the hours from the
    banked row's day cell.
    """
    if day not in tdb.DAY_COLUMNS:
        raise ValidationError({0: f"'{day}' is not a day of the week."})

    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        src = conn.execute(
            "SELECT * FROM entries WHERE id = ? AND employee = ?", (entry_id, employee)
        ).fetchone()
        if src is None:
            raise ValidationError({0: "No such banked entry."})
        if src["status"] != "Bank":
            raise ValidationError({0: "That entry is not banked."})

        available = src[day]
        if hours <= 0 or hours > available:
            raise ValidationError(
                {0: f"Enter a number between 0 and {available} for {day.title()}."}
            )

        now = datetime.now()
        emp_id = employee_id(conn, employee) or "XX"
        new_id = _next_id(conn, emp_id, 0, now)
        iso_now = now.isoformat(timespec="seconds")

        with conn:
            conn.execute(
                f"UPDATE entries SET {day} = {day} - ?, total = total - ?, "
                f"paid_hours = COALESCE(paid_hours, 0) + ?, updated_at = ? WHERE id = ?",
                (hours, hours, hours, iso_now, entry_id),
            )
            conn.execute(
                """
                INSERT INTO entries (id, employee, job, service_item, notes,
                    sun, mon, tue, wed, thu, fri, sat, total,
                    week_start, week_no, year, status, created_at, updated_at)
                VALUES (?,?,?,?,?, 0,0,0,0,0,0,0, ?, ?,?,?, 'Pay', ?,?)
                """,
                (new_id, employee, src["job"], src["service_item"], src["notes"],
                 hours, src["week_start"], src["week_no"], src["year"], iso_now, iso_now),
            )
            conn.execute(
                f"UPDATE entries SET {day} = ? WHERE id = ?", (hours, new_id)
            )

        return {"recalled": hours, "from": entry_id, "to": new_id}
    finally:
        if own:
            conn.close()
