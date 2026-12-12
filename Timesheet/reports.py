"""
The workbook's four report sheets, as SQL.

Each function here reproduces a sheet that was a grid of SUMIFS/COUNTIFS over
the hidden `DB` sheet. The arithmetic is kept identical so a number on the web
page can be checked against the same number in Excel during cutover — the
importer's cross-check relies on exactly that.

Two deliberate deviations from the workbook, both bugs in it:

1. `Job Hours` computed its rightmost column, "Material Handling", with
   SUMIFS over the *Fabrication* header — a fill-right that was never
   corrected, so the sheet showed Fabrication's hours twice and never showed
   Material Handling's. (The `Job-Emp Hours` sheet, built later, has the same
   column and does it correctly.) Here it sums Material Handling.

2. `Ratio` was `=IF(OR(Target="",Target=0)="", "", Used/Target)`. The OR(...)
   is a boolean, never equal to "", so the guard was always False and the
   division ran regardless — a zero-panel job produced #DIV/0!. Here a zero
   target yields None, which renders as an em dash.

Hours are half-hour-grained in practice but stored as REAL, so every total is
rounded at the edge to keep 0.1 + 0.2 out of the UI.
"""
from __future__ import annotations

from datetime import date, timedelta

from . import db as tdb
from . import weeks as tweeks

DEFAULT_DAYS = 90            # every report opens on the last 90 days; the person can widen it


def default_range(since=None, until=None):
    """(since, until) as dates: the last 90 days when neither is given."""
    end = _as_date(until) or date.today()
    start = _as_date(since) or end - timedelta(days=DEFAULT_DAYS)
    return (start, end) if start <= end else (end, start)


def _as_date(v):
    if v is None or v == "":
        return None
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def _week_bounds(since, until):
    """Entries are kept by week (the Sunday): a week counts when it overlaps the range."""
    s, u = _as_date(since), _as_date(until)
    return (tweeks.week_start(s).isoformat() if s else None), (u.isoformat() if u else None)


def _like(text):
    return "%" + str(text).strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"

# The workbook's JobList column order. Not alphabetical and not the order of
# the FAB service-item list either — it is roughly shop sequence, which is how
# the foreman reads the sheet, so it is preserved verbatim.
TASK_COLUMNS = (
    "Drawing Review", "Cut list Preparation", "Material Pull", "Cutting",
    "Layout", "CNC", "Milling", "Drilling", "Machining", "Fabrication",
    "Assembly", "Vinyl", "Glazing", "Testing", "Packaging", "Crating",
    "Loading", "Unloading", "Material Handling",
)

# Job names the workbook treated as non-project buckets when splitting an
# employee's week. They are job *names*, not types, because that is what the
# `Employee Hours` SUMIFS matched on (DB!C:C).
OVERHEAD_JOB = "Overhead"
TIME_OFF_JOB = "Time Off"
TRAINING_ITEM = "Training"

# The workbook's target: seven hours of shop time per panel.
HOURS_PER_PANEL_TARGET = 7


def _r(v, places: int = 2):
    return None if v is None else round(v, places)


def _task_breakdown(conn, where: str, params: tuple) -> dict[str, float]:
    """{task: hours} for entries matching `where`, omitting tasks with no time."""
    rows = conn.execute(
        f"SELECT service_item, SUM(total) AS hrs FROM entries WHERE {where} "
        f"GROUP BY service_item",
        params,
    ).fetchall()
    return {r["service_item"]: _r(r["hrs"]) for r in rows if r["hrs"]}


def job_hours(*, conn=None, since=None, until=None, q: str | None = None, active_only: bool = False) -> list[dict]:
    """
    `Job Hours` — one row per project, with target vs actual and a task split.

    Driven by the project list rather than by the entries, so a released job
    with no time logged still appears at zero (as it did in the workbook).

    Filters: `since`/`until` count only the hours worked in that range (all time when both are left out), `q` matches the job or
    customer name, and `active_only` keeps the jobs that are on the Access job list (the active ones).
    """
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        out = []
        wk_from, wk_to = _week_bounds(since, until)
        rng, rng_args = "", ()
        if wk_from:
            rng += " AND week_start >= ?"; rng_args += (wk_from,)
        if wk_to:
            rng += " AND week_start <= ?"; rng_args += (wk_to,)
        where, args = [], []
        if q and q.strip():
            where.append("(p.job_name LIKE ? ESCAPE '\\' OR p.customer LIKE ? ESCAPE '\\')"); args += [_like(q), _like(q)]
        if active_only:
            where.append("EXISTS (SELECT 1 FROM jobs j WHERE j.job_name = p.job_name AND j.active = 1)")
        for p in conn.execute(
            "SELECT p.sq, p.priority, p.customer, p.job_name, p.status, p.panel_count FROM projects p"
            + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY p.priority DESC", args
        ):
            used = conn.execute(
                "SELECT COALESCE(SUM(total), 0) FROM entries WHERE job = ?" + rng,
                (p["job_name"],) + rng_args,
            ).fetchone()[0]
            panels = p["panel_count"]
            target = panels * HOURS_PER_PANEL_TARGET if panels else None
            out.append(
                {
                    "sq": p["sq"],
                    "priority": p["priority"],
                    "customer": p["customer"],
                    "job_name": p["job_name"],
                    "status": p["status"],
                    "panel_count": panels,
                    "target_hours": target,
                    "used_hours": _r(used),
                    # None, not #DIV/0! — see the module docstring.
                    "ratio": _r(used / target, 4) if target else None,
                    "hours_per_panel": _r(used / panels, 1) if panels else None,
                    "tasks": _task_breakdown(conn, "job = ?" + rng, (p["job_name"],) + rng_args),
                }
            )
        return out
    finally:
        if own:
            conn.close()


def job_employee_hours(job_name: str, *, conn=None) -> dict:
    """`Job-Emp Hours` — who worked one job, and on what."""
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        rows = []
        for e in conn.execute(
            "SELECT employee, SUM(total) AS hrs FROM entries WHERE job = ? "
            "GROUP BY employee ORDER BY employee",
            (job_name,),
        ):
            rows.append(
                {
                    "employee": e["employee"],
                    "total_hours": _r(e["hrs"]),
                    "tasks": _task_breakdown(
                        conn, "job = ? AND employee = ?", (job_name, e["employee"])
                    ),
                }
            )
        return {
            "job_name": job_name,
            "employees": rows,
            "total_hours": _r(sum(r["total_hours"] for r in rows)),
            # Named `task_totals`, not `tasks`: the route merges this dict into
            # a response whose `tasks` is the ordered column list, and the two
            # collided — the column list was replaced by this mapping and the
            # drill-down table rendered no columns at all.
            "task_totals": _task_breakdown(conn, "job = ?", (job_name,)),
        }
    finally:
        if own:
            conn.close()


def employee_hours(*, weeks_back: int | None = None, employee: str | None = None,
                   conn=None, since=None, until=None, active_only: bool = False, job: str | None = None) -> list[dict]:
    """
    `Employee Hours` — the weekly Project / Overhead / Training / PTO split.

    Project hours are the residual (total − overhead − training − PTO), which
    is how the workbook did it: anything not explicitly bucketed counts as
    project work, so a new job never silently drops out of the numerator.
    """
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        sql = """
            SELECT
              week_start, week_no, year, entries.employee AS employee,
              SUM(total) AS total,
              SUM(CASE WHEN job = :ovh AND service_item = :trn THEN total ELSE 0 END) AS training,
              SUM(CASE WHEN job = :ovh AND service_item <> :trn THEN total ELSE 0 END) AS overhead,
              SUM(CASE WHEN job = :pto THEN total ELSE 0 END) AS pto
            FROM entries
            {where}
            GROUP BY week_start, entries.employee
            ORDER BY week_start DESC, entries.employee
        """
        params = {"ovh": OVERHEAD_JOB, "trn": TRAINING_ITEM, "pto": TIME_OFF_JOB}
        # Filtered in SQL, not after the fact: a worker's report must never
        # carry another employee's rows as far as the response builder.
        clauses = []
        if employee:
            clauses.append("entries.employee = :emp")
            params["emp"] = employee
        wk_from, wk_to = _week_bounds(since, until)
        if wk_from:
            clauses.append("week_start >= :wf"); params["wf"] = wk_from
        if wk_to:
            clauses.append("week_start <= :wt"); params["wt"] = wk_to
        if active_only:
            clauses.append("entries.employee IN (SELECT name FROM employees WHERE active = 1)")
        if job and job.strip():
            clauses.append("entries.job = :job"); params["job"] = job.strip()
        sql = sql.format(where=("WHERE " + " AND ".join(clauses)) if clauses else "")
        rows = conn.execute(sql, params).fetchall()

        if weeks_back:
            keep = sorted({r["week_start"] for r in rows}, reverse=True)[:weeks_back]
            rows = [r for r in rows if r["week_start"] in keep]

        out = []
        for r in rows:
            total = r["total"] or 0
            project = total - r["overhead"] - r["training"] - r["pto"]
            pct = (lambda v: _r(v / total, 4) if total else None)
            out.append(
                {
                    "week_start": r["week_start"],
                    "week_no": r["week_no"],
                    "year": r["year"],
                    "employee": r["employee"],
                    "total": _r(total),
                    "project": _r(project),
                    "overhead": _r(r["overhead"]),
                    "training": _r(r["training"]),
                    "pto": _r(r["pto"]),
                    "project_pct": pct(project),
                    "overhead_pct": pct(r["overhead"]),
                    "training_pct": pct(r["training"]),
                    "pto_pct": pct(r["pto"]),
                }
            )
        return out
    finally:
        if own:
            conn.close()


def project_status(*, conn=None, active_only: bool = False) -> list[dict]:
    """`Project Release Status` — the release board, highest priority first. `active_only` keeps the jobs on the Access job list."""
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        where = " WHERE EXISTS (SELECT 1 FROM jobs j WHERE j.job_name = p.job_name AND j.active = 1)" if active_only else ""
        return [
            dict(r)
            for r in conn.execute(
                "SELECT p.sq, p.priority, p.customer, p.job_name, p.status, p.panel_count "
                "FROM projects p" + where + " ORDER BY (p.priority IS NULL OR p.priority = 0), p.priority, p.job_name COLLATE NOCASE"
            )
        ]
    finally:
        if own:
            conn.close()


HISTORY_COLUMNS = ("id", "employee", "job", "service_item", "notes", "sun", "mon", "tue", "wed", "thu", "fri", "sat", "total",
                   "week_start", "week_no", "year", "status", "created_at", "updated_at")


def history(*, since=None, until=None, employee: str | None = None, job: str | None = None, service_item: str | None = None,
            q: str | None = None, active_only: bool = False, limit: int = 0, offset: int = 0, conn=None) -> dict:
    """
    Every timesheet line the Hub holds (the Excel workbook's five years and everything entered since), newest week first.

    Filters: the weeks that overlap `since`..`until`, one employee, one job, one service item, text in the notes / job / item,
    and `active_only` to leave out workers who are no longer active. `limit` 0 = every row; a page is only for the screen.
    The totals cover all matching rows, not just the page.
    """
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        wk_from, wk_to = _week_bounds(since, until)

        def build(skip=""):
            """The WHERE for these filters, leaving out the one named `skip` (a dropdown offers what the OTHER filters still leave)."""
            clauses, args = [], []
            if wk_from:
                clauses.append("e.week_start >= ?"); args.append(wk_from)
            if wk_to:
                clauses.append("e.week_start <= ?"); args.append(wk_to)
            if employee and employee.strip() and skip != "employee":
                clauses.append("e.employee = ?"); args.append(employee.strip())
            if job and job.strip() and skip != "job":
                clauses.append("e.job = ?"); args.append(job.strip())
            if service_item and service_item.strip() and skip != "service_item":
                clauses.append("e.service_item = ?"); args.append(service_item.strip())
            if q and q.strip():
                clauses.append("(e.notes LIKE ? ESCAPE '\\' OR e.job LIKE ? ESCAPE '\\' OR e.service_item LIKE ? ESCAPE '\\' OR e.employee LIKE ? ESCAPE '\\')")
                args += [_like(q)] * 4
            if active_only:
                clauses.append("e.employee IN (SELECT name FROM employees WHERE active = 1)")
            return ((" WHERE " + " AND ".join(clauses)) if clauses else ""), args
        where, args = build()
        agg = conn.execute("SELECT COUNT(*) AS n, COALESCE(SUM(e.total), 0) AS hrs, COUNT(DISTINCT e.employee) AS people, "
                           "COUNT(DISTINCT e.job) AS jobs FROM entries e" + where, args).fetchone()
        span = conn.execute("SELECT MIN(week_start) AS first, MAX(week_start) AS last FROM entries").fetchone()
        sql = ("SELECT " + ", ".join("e." + c for c in HISTORY_COLUMNS) + " FROM entries e" + where +
               " ORDER BY e.week_start DESC, e.employee COLLATE NOCASE, e.job COLLATE NOCASE, e.id")
        qargs = list(args)
        if limit and limit > 0:
            sql += " LIMIT ? OFFSET ?"; qargs += [int(limit), max(0, int(offset))]
        rows = [dict(r) for r in conn.execute(sql, qargs)]
        lists = {}
        for key, col in (("employee_list", "employee"), ("job_list", "job"), ("service_item_list", "service_item")):
            w, a = build(col)
            lists[key] = [r[0] for r in conn.execute(f"SELECT DISTINCT e.{col} FROM entries e{w}{' AND' if w else ' WHERE'} e.{col} <> '' "
                                                     f"ORDER BY e.{col} COLLATE NOCASE", a)]
        return {**lists, "rows": rows, "total_rows": agg["n"], "total_hours": _r(agg["hrs"]), "people": agg["people"], "jobs": agg["jobs"],
                "first_week": span["first"], "last_week": span["last"], "offset": max(0, int(offset)), "limit": int(limit or 0)}
    finally:
        if own:
            conn.close()


MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_DAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")


def monthly_hours(year: int, *, employee: str | None = None, active_only: bool = False, conn=None) -> dict:
    """Hours per worker per calendar month of one year. A week's days are counted in the month each day falls in (a week that
    straddles two months is split), so the months add up to the same total as the lines."""
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        years = [int(r[0]) for r in conn.execute("SELECT DISTINCT CAST(substr(week_start, 1, 4) AS INTEGER) FROM entries ORDER BY 1 DESC") if r[0]]
        # a week that starts in the last days of the previous year can reach into this one
        lo, hi = date(year - 1, 12, 25).isoformat(), date(year, 12, 31).isoformat()
        sql = "SELECT employee, week_start, " + ", ".join(_DAYS) + " FROM entries WHERE week_start BETWEEN ? AND ?"
        args: list = [lo, hi]
        if employee and employee.strip():
            sql += " AND employee = ?"; args.append(employee.strip())
        if active_only:
            sql += " AND employee IN (SELECT name FROM employees WHERE active = 1)"
        by: dict[str, list[float]] = {}
        for r in conn.execute(sql, args):
            start = date.fromisoformat(r["week_start"][:10])
            for i, d in enumerate(_DAYS):
                day = start + timedelta(days=i)
                if day.year == year and r[d]:
                    by.setdefault(r["employee"], [0.0] * 12)[day.month - 1] += float(r[d])
        rows = [{"employee": n, "months": [_r(h) for h in m], "total": _r(sum(m))} for n, m in sorted(by.items(), key=lambda kv: kv[0].lower())]
        totals = [_r(sum(r["months"][i] for r in rows)) for i in range(12)]
        return {"year": year, "years": years, "rows": rows, "totals": totals, "total": _r(sum(totals))}
    finally:
        if own:
            conn.close()


def my_job_hours(employee: str, *, conn=None) -> list[dict]:
    """
    The jobs one worker has put hours on: their own hours, what the whole job has used, and the hours allotted to it
    (panels x the shop target). `state` is green while the job is within its allotted hours, amber from 85%, red over.
    A job with no panel count has no allotted hours, so it is listed with the worker's hours only.
    """
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        out = []
        for e in conn.execute(
            "SELECT job, SUM(total) AS hrs FROM entries WHERE employee = ? AND LOWER(job) <> 'time off' "
            "GROUP BY job HAVING SUM(total) > 0", (employee,)
        ).fetchall():
            p = conn.execute("SELECT priority, customer, status, panel_count FROM projects WHERE job_name = ?", (e["job"],)).fetchone()
            used = conn.execute("SELECT COALESCE(SUM(total), 0) FROM entries WHERE job = ?", (e["job"],)).fetchone()[0]
            panels = p["panel_count"] if p else None
            allotted = panels * HOURS_PER_PANEL_TARGET if panels else None
            ratio = _r(used / allotted, 4) if allotted else None
            state = None if ratio is None else "red" if ratio > 1 else "amber" if ratio > 0.85 else "green"
            out.append({
                "job_name": e["job"], "customer": p["customer"] if p else "", "status": p["status"] if p else "",
                "priority": p["priority"] if p else None, "panel_count": panels, "allotted_hours": allotted,
                "used_hours": _r(used), "my_hours": _r(e["hrs"]), "ratio": ratio, "state": state,
                "my_share": _r(e["hrs"] / used, 4) if used else None,
            })
        out.sort(key=lambda r: (-(r["priority"] or 0), r["job_name"]))
        return out
    finally:
        if own:
            conn.close()
