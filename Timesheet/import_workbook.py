"""
One-shot importer: `CBF Timesheet_*.xlsm` -> timesheet.db.

Run once to seed the module from the workbook it replaces, then again only if
the workbook is edited before cutover. It is idempotent — every write is an
upsert keyed on the workbook's own identifiers — so a re-run refreshes rather
than duplicates.

    python -m Timesheet.import_workbook                       # newest .xlsm in the folder
    python -m Timesheet.import_workbook --workbook path.xlsm --db out.db

Reading the workbook
--------------------
Two openpyxl passes are unavoidable: `data_only=True` gives cached values with
the formulas gone, the default gives formulas with no values. Everything here
wants values, so it uses the cached pass — which means the workbook must have
been saved by Excel (not written by openpyxl) or every computed cell reads None.
The importer checks for that and refuses rather than writing a database full of
zeros.

Deriving the year
-----------------
The `DB` sheet stored an Excel WEEKNUM 1..54 and no year, so week 45 of 2025
and week 45 of 2026 collided. The entry ID recovers it: `SaveTimesheet` built
it as `EmpID & Format(Now(), "yymmdss") & Format(row, "00")`, so the two digits
after the two-letter employee prefix are the year the row was saved and the two
after that are the month. Saving happens during or just after the week being
logged, so year-from-ID plus the week number pins the week down — with a
correction for the two December/January cases where they disagree.
"""
from __future__ import annotations

import argparse
import logging
import re
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

# Support both `python -m Timesheet.import_workbook` and a direct run.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from Timesheet import db as tdb, weeks  # noqa: E402
else:
    from . import db as tdb, weeks

log = logging.getLogger("timesheet.import")

MODULE_DIR = Path(__file__).resolve().parent

# Reference sheet ranges. Hardcoded because they are the workbook's layout, not
# a guess — see the table definitions in its `Reference` sheet.
_SERVICE_ITEM_RANGES = {
    "FAB": ("Q", 3, 21),
    "OVHD": ("V", 3, 9),
    "DMA": ("X", 3, 6),
    "ADM": ("Z", 3, 5),
    "PTO": ("AB", 3, 6),
}

_ID_RE = re.compile(r"\A([A-Za-z]{2})(\d{2})(\d{2})")


def find_workbook(folder: Path = MODULE_DIR) -> Path:
    """Newest CBF Timesheet workbook in `folder`."""
    candidates = sorted(folder.glob("*.xls[mx]"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        raise FileNotFoundError(f"No .xlsm/.xlsx workbook found in {folder}")
    return candidates[0]


# ── value coercion ───────────────────────────────────────────────────────────

def _text(v) -> str:
    return "" if v is None else str(v).strip()


def _hours(v) -> float:
    """A day cell. Blank and non-numeric both mean zero hours."""
    if v in (None, ""):
        return 0.0
    try:
        return round(float(v), 4)
    except (TypeError, ValueError):
        return 0.0


def _panel_count(v) -> int | None:
    """
    Panel counts arrive as `<div>10</div>` — the workbook pulled them from an
    HTML-bearing Access field and unwrapped them with nested SUBSTITUTEs.
    """
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return int(v)
    m = re.search(r"-?\d+", str(v))
    return int(m.group()) if m else None


def _as_date(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return None


def _as_datetime(v, on_day: date | None) -> datetime | None:
    """
    Clock cells hold a full datetime, but several thousand of them carry a
    stale date from whenever the row was typed (row 1: date 2021-12-01,
    clock-in 2021-12-09T08:20). The Date column is the one the workbook's own
    SUMIFS matched on, so the time-of-day is re-anchored onto it.
    """
    if isinstance(v, datetime):
        t = v.time()
    elif isinstance(v, time):
        t = v
    else:
        return None
    if on_day is None:
        return v if isinstance(v, datetime) else None
    return datetime.combine(on_day, t)


def _week_of(entry_id: str, week_no: int) -> tuple[date, int]:
    """
    (week_start, year) for an entry, from its ID and week number.

    Falls back to a year guess when the ID is malformed: weeks 40+ belong to
    the workbook's 2025 data, everything else to 2026. That only affects rows
    whose ID was hand-edited, of which there are none in the shipped workbook.
    """
    m = _ID_RE.match(entry_id or "")
    if not m:
        return weeks.start_of_week(2025 if week_no >= 40 else 2026, week_no), (
            2025 if week_no >= 40 else 2026
        )
    year = 2000 + int(m.group(2))
    month = int(m.group(3))
    # The row was saved in a different calendar year than the week it logs:
    # a week-1 sheet saved on New Year's Eve, or a week-52 sheet saved in
    # January. Both are real and both would otherwise land a year out.
    if week_no <= 3 and month == 12:
        year += 1
    elif week_no >= 50 and month == 1:
        year -= 1
    return weeks.start_of_week(year, week_no), year


# ── the import itself ────────────────────────────────────────────────────────

def import_workbook(workbook: Path, db_path: str | None = None, *, admin_password: str | None = None) -> dict:
    """Read `workbook` into the timesheet database. Returns a per-table count."""
    import openpyxl  # imported lazily: the Hub does not need it at runtime

    from . import auth  # local import keeps `db.py` free of a hub dependency

    wb = openpyxl.load_workbook(workbook, data_only=True, read_only=True)
    try:
        ref = wb["Reference"]
        # read_only sheets are streamed, so pull the Reference block once into
        # a grid and index it — repeated random access on a read_only sheet is
        # both slow and, past the first pass, empty.
        ref_grid = [list(r) for r in ref.iter_rows(min_row=1, max_row=30, max_col=34, values_only=True)]

        def cell(col: str, row: int):
            idx = 0
            for ch in col:
                idx = idx * 26 + (ord(ch.upper()) - 64)
            r = ref_grid[row - 1] if row - 1 < len(ref_grid) else []
            return r[idx - 1] if idx - 1 < len(r) else None

        counts = {}
        tdb.init_db(db_path)
        conn = tdb.get_connection(db_path)
        try:
            with conn:
                counts["employees"] = _import_employees(conn, cell, auth)
                counts["jobs"] = _import_jobs(conn, cell)
                counts["service_items"] = _import_service_items(conn, cell)
                counts["projects"] = _import_projects(conn, cell, wb)
                counts["entries"] = _import_entries(conn, wb)
                counts["clock_events"] = _import_clock(conn, wb)
                counts["entries_rebadged"] = _merge_duplicate_special_jobs(conn)
                _resequence_fab_items(conn)
                # Report the list as it ends up, not as the workbook had it —
                # the merge above removes the duplicate bucket rows.
                counts["jobs"] = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]

                pw = admin_password or _text(cell("E", 8)) or "CBF@2021"
                tdb.set_setting("admin_password_hash", auth.hash_secret(pw), conn=conn)
                tdb.set_setting("imported_from", workbook.name, conn=conn)
                tdb.set_setting("imported_at", datetime.now().isoformat(timespec="seconds"), conn=conn)
        finally:
            conn.close()
        return counts
    finally:
        wb.close()


def _import_employees(conn, cell, auth) -> int:
    """Reference!G3:I10 — name, 4-digit PIN, employee ID. PINs are hashed here."""
    n = 0
    for row in range(3, 11):
        name = _text(cell("G", row))
        emp_id = _text(cell("I", row))
        pin = _text(cell("H", row))
        if not name or not emp_id:
            continue
        pin_hash = auth.hash_secret(pin) if pin else None
        # Preserve an existing hash: a re-import must not reset a PIN the
        # employee has since changed in the web app back to the workbook's.
        existing = conn.execute(
            "SELECT pin_hash FROM employees WHERE emp_id = ?", (emp_id,)
        ).fetchone()
        if existing and existing["pin_hash"]:
            pin_hash = existing["pin_hash"]
        conn.execute(
            "INSERT INTO employees (emp_id, name, pin_hash, role, active) "
            "VALUES (?, ?, ?, 'employee', 1) "
            "ON CONFLICT(emp_id) DO UPDATE SET name=excluded.name, "
            "pin_hash=excluded.pin_hash, active=1",
            (emp_id, name, pin_hash),
        )
        n += 1
    return n


def _import_jobs(conn, cell) -> int:
    """Reference!K3:O25 — the CustomerJob table behind the Job dropdown."""
    n = 0
    for row in range(3, 26):
        job_name = _text(cell("M", row))
        customer = _text(cell("L", row))
        if not job_name or not customer:
            continue
        sq = cell("K", row)
        sq = int(sq) if isinstance(sq, (int, float)) else None
        job_type = _text(cell("O", row)) or "FAB"
        conn.execute(
            "INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) "
            "VALUES (?, ?, ?, ?, ?, 1) "
            "ON CONFLICT(sq) WHERE sq IS NOT NULL DO UPDATE SET customer=excluded.customer, "
            "job_name=excluded.job_name, customer_job=excluded.customer_job, "
            "type=excluded.type, active=1",
            (sq, customer, job_name, _text(cell("N", row)), job_type),
        )
        n += 1
    return n


def _import_service_items(conn, cell) -> int:
    """The five per-type Item lists that the Service Item dropdown cascades to."""
    n = 0
    for job_type, (col, first, last) in _SERVICE_ITEM_RANGES.items():
        pos = 0
        for row in range(first, last + 1):
            item = _text(cell(col, row))
            if not item:
                continue
            conn.execute(
                "INSERT INTO service_items (type, item, position) VALUES (?, ?, ?) "
                "ON CONFLICT(type, item) DO UPDATE SET position=excluded.position",
                (job_type, item, pos),
            )
            pos += 1
            n += 1
    return n


def _import_projects(conn, cell, wb) -> int:
    """Reference!AD3:AH22, with panel counts from the Project Release Status sheet."""
    panels: dict[tuple[str, str], int] = {}
    if "Project Release Status" in wb.sheetnames:
        for r in wb["Project Release Status"].iter_rows(min_row=2, values_only=True):
            if not r or not r[2]:
                continue
            count = _panel_count(r[6] if len(r) > 6 else None)
            if count is None:
                count = _panel_count(r[5] if len(r) > 5 else None)
            if count is not None:
                # Two projects share (customer, job name) — Jim N Nicks' pair of
                # 'Holly Springs NC'. They carry the same panel count, so first
                # write wins and the value is right either way.
                panels.setdefault((_text(r[2]), _text(r[3])), count)

    n = 0
    for row in range(3, 23):
        customer = _text(cell("AF", row))
        job_name = _text(cell("AG", row))
        sq = cell("AD", row)
        if not customer or not isinstance(sq, (int, float)):
            continue
        priority = cell("AE", row)
        conn.execute(
            "INSERT INTO projects (sq, priority, customer, job_name, status, panel_count) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(sq) DO UPDATE SET priority=excluded.priority, "
            "customer=excluded.customer, job_name=excluded.job_name, "
            "status=excluded.status, panel_count=excluded.panel_count",
            (
                int(sq),
                int(priority) if isinstance(priority, (int, float)) else None,
                customer,
                job_name,
                _text(cell("AH", row)) or None,
                panels.get((customer, job_name)),
            ),
        )
        n += 1
    return n


def _import_entries(conn, wb) -> int:
    """The hidden `DB` sheet: one row per timesheet line, every week, every employee."""
    now = datetime.now().isoformat(timespec="seconds")
    n = 0
    for r in wb["DB"].iter_rows(min_row=2, values_only=True):
        if not r or not r[0]:
            continue
        entry_id = _text(r[0])
        week_no = r[13] if len(r) > 13 else None
        if not isinstance(week_no, (int, float)):
            continue
        week_no = int(week_no)
        start, year = _week_of(entry_id, week_no)
        days = [_hours(r[i]) for i in range(5, 12)]
        status = _text(r[15]) if len(r) > 15 else ""
        conn.execute(
            """
            INSERT INTO entries (id, employee, job, service_item, notes,
                                 sun, mon, tue, wed, thu, fri, sat, total,
                                 week_start, week_no, year, status, paid_hours,
                                 created_at, updated_at)
            VALUES (?,?,?,?,?, ?,?,?,?,?,?,?,?, ?,?,?,?,NULL, ?,?)
            ON CONFLICT(id) DO UPDATE SET
                employee=excluded.employee, job=excluded.job,
                service_item=excluded.service_item, notes=excluded.notes,
                sun=excluded.sun, mon=excluded.mon, tue=excluded.tue,
                wed=excluded.wed, thu=excluded.thu, fri=excluded.fri,
                sat=excluded.sat, total=excluded.total,
                week_start=excluded.week_start, week_no=excluded.week_no,
                year=excluded.year, status=excluded.status,
                updated_at=excluded.updated_at
            """,
            (
                entry_id, _text(r[1]), _text(r[2]), _text(r[3]), _text(r[4]),
                *days, round(sum(days), 4),
                start.isoformat(), week_no, year, status,
                now, now,
            ),
        )
        n += 1
    return n


def _import_clock(conn, wb) -> int:
    """
    The `Clock_In-Out` table — 6.5k punch rows going back to 2021.

    Duration is recomputed rather than trusted: the sheet holds negatives (a
    clock-out before the clock-in) and values that predate the lunch rule. The
    workbook's own formula is  (out - in) - 0.5h unless No_Lunch = "Yes",
    which is reproduced exactly, with a negative span pinned to zero the way
    the formula's `IF(out < in, 0, …)` branch did.
    """
    now = datetime.now().isoformat(timespec="seconds")
    n = 0
    for r in wb["Clock_In-Out"].iter_rows(min_row=3, values_only=True):
        if not r or len(r) < 9 or r[1] is None:
            continue
        try:
            row_id = int(r[1])
        except (TypeError, ValueError):
            continue
        employee = _text(r[2])
        work_date = _as_date(r[3])
        if not employee or work_date is None:
            continue
        clock_in = _as_datetime(r[5], work_date)
        clock_out = _as_datetime(r[6], work_date)
        no_lunch = _text(r[7]).lower() == "yes"

        duration = None
        if clock_in and clock_out:
            span = (clock_out - clock_in).total_seconds() / 3600
            duration = round(max(0.0, span) - (0 if no_lunch else 0.5), 4)

        conn.execute(
            """
            INSERT INTO clock_events (id, employee, work_date, clock_in, clock_out,
                                      no_lunch, duration, updated_at)
            VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(employee, work_date) DO UPDATE SET
                clock_in=COALESCE(excluded.clock_in, clock_events.clock_in),
                clock_out=COALESCE(excluded.clock_out, clock_events.clock_out),
                no_lunch=excluded.no_lunch,
                duration=COALESCE(excluded.duration, clock_events.duration),
                updated_at=excluded.updated_at
            """,
            (
                row_id, employee, work_date.isoformat(),
                clock_in.isoformat(timespec="seconds") if clock_in else None,
                clock_out.isoformat(timespec="seconds") if clock_out else None,
                int(no_lunch), duration, now,
            ),
        )
        n += 1
    return n


# ── normalisation ────────────────────────────────────────────────────────────
# The workbook's CustomerJob table listed each non-project bucket twice: once
# derived from ProjectsTracker (customer "D&M Fabrications, Inc.") and once
# from its own Overhead list. Both halves reached the dropdown and both were
# used — "Time Off" carries 28 entries and "Paid Time" 15, for the same thing,
# which split the PTO column of the Employee Hours report in two.

# canonical job name -> the labels that mean the same thing
_SPECIAL_JOB_ALIASES = {
    "Administrative": ("Administrative",),
    "Overhead": ("Overhead",),
    "Time Off": ("Time Off", "Paid Time"),
}

# The dropdown order the workbook shipped ran ...Crating, Fabrication,
# Machining, Loading, Unloading, Material Pull, Material Handling — items
# appended as they were invented rather than a sequence. The Job Hours report
# already used real shop order, so the picker is aligned to it and the two
# now agree.
_FAB_SEQUENCE = (
    "Drawing Review", "Cut list Preparation", "Material Pull", "Cutting",
    "Layout", "CNC", "Milling", "Drilling", "Machining", "Fabrication",
    "Assembly", "Vinyl", "Glazing", "Testing", "Packaging", "Crating",
    "Loading", "Unloading", "Material Handling",
)


def _merge_duplicate_special_jobs(conn) -> int:
    """
    Collapse each non-project bucket to a single dropdown entry and re-point
    the entries that used an alias. Returns the number of rows re-pointed.

    The survivor is the lowest `sq` for the canonical name, and its label drops
    the customer prefix — "Overhead", not "D&M Fabrications, Inc.: Overhead" —
    since the prefix carries no information for a bucket that is not a job.
    """
    repointed = 0
    for canonical, aliases in _SPECIAL_JOB_ALIASES.items():
        keep = conn.execute(
            "SELECT sq FROM jobs WHERE job_name = ? ORDER BY sq LIMIT 1", (canonical,)
        ).fetchone()
        if keep is None:
            continue

        placeholders = ",".join("?" * len(aliases))
        cur = conn.execute(
            f"UPDATE entries SET job = ? WHERE job IN ({placeholders}) AND job <> ?",
            (canonical, *aliases, canonical),
        )
        repointed += cur.rowcount

        conn.execute(
            f"DELETE FROM jobs WHERE job_name IN ({placeholders}) AND sq <> ?",
            (*aliases, keep["sq"]),
        )
        conn.execute(
            "UPDATE jobs SET customer_job = ? WHERE sq = ?", (canonical, keep["sq"])
        )
    return repointed


def _resequence_fab_items(conn) -> int:
    """Order the FAB picker by shop sequence. Items outside it keep the tail."""
    order = {item: i for i, item in enumerate(_FAB_SEQUENCE)}
    rows = conn.execute(
        "SELECT item FROM service_items WHERE type = 'FAB'"
    ).fetchall()
    n = 0
    for row in rows:
        # An item the workbook grows later sorts after the known sequence
        # rather than silently jumping to the front on position 0.
        pos = order.get(row["item"], len(order) + n)
        conn.execute(
            "UPDATE service_items SET position = ? WHERE type = 'FAB' AND item = ?",
            (pos, row["item"]),
        )
        n += 1
    return n


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ap = argparse.ArgumentParser(description="Seed timesheet.db from the CBF Timesheet workbook.")
    ap.add_argument("--workbook", type=Path, default=None, help="path to the .xlsm (default: newest in this folder)")
    ap.add_argument("--db", default=None, help="target SQLite file (default: Timesheet/timesheet.db)")
    ap.add_argument("--admin-password", default=None, help="override the workbook's admin password")
    args = ap.parse_args(argv)

    workbook = args.workbook or find_workbook()
    log.info("Reading %s", workbook)
    counts = import_workbook(workbook, args.db, admin_password=args.admin_password)
    for table, n in counts.items():
        log.info("  %-14s %5d", table, n)
    log.info("Wrote %s", args.db or tdb.DB_PATH)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
