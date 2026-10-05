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

from . import db as tdb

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


def job_hours(*, conn=None) -> list[dict]:
    """
    `Job Hours` — one row per project, with target vs actual and a task split.

    Driven by the project list rather than by the entries, so a released job
    with no time logged still appears at zero (as it did in the workbook).
    """
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        out = []
        for p in conn.execute(
            "SELECT sq, priority, customer, job_name, status, panel_count "
            "FROM projects ORDER BY priority DESC"
        ):
            used = conn.execute(
                "SELECT COALESCE(SUM(total), 0) FROM entries WHERE job = ?",
                (p["job_name"],),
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
                    "tasks": _task_breakdown(conn, "job = ?", (p["job_name"],)),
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
                   conn=None) -> list[dict]:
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
              week_start, week_no, year, employee,
              SUM(total) AS total,
              SUM(CASE WHEN job = :ovh AND service_item = :trn THEN total ELSE 0 END) AS training,
              SUM(CASE WHEN job = :ovh AND service_item <> :trn THEN total ELSE 0 END) AS overhead,
              SUM(CASE WHEN job = :pto THEN total ELSE 0 END) AS pto
            FROM entries
            {where}
            GROUP BY week_start, employee
            ORDER BY week_start DESC, employee
        """
        params = {"ovh": OVERHEAD_JOB, "trn": TRAINING_ITEM, "pto": TIME_OFF_JOB}
        # Filtered in SQL, not after the fact: a worker's report must never
        # carry another employee's rows as far as the response builder.
        if employee:
            sql = sql.format(where="WHERE employee = :emp")
            params["emp"] = employee
        else:
            sql = sql.format(where="")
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


def project_status(*, conn=None) -> list[dict]:
    """`Project Release Status` — the release board, highest priority first."""
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT sq, priority, customer, job_name, status, panel_count "
                "FROM projects ORDER BY priority"
            )
        ]
    finally:
        if own:
            conn.close()
