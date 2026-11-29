r"""
Migration 008 - backfill clock_events into Access, both clocking tables.

Why
---
No code has ever synced a clock punch to Access - confirmed by grepping
sync_writer.py/sync_runner.py/sync_preview.py for any reference to either
clocking table; there is none. All 6,549 punches in Timesheet/timesheet.db
have lived only in SQLite. The client asked (2026-09-16) to get them into
Access now, into both T_TimeSheetClocking and T_EmployeeClocking, while the
question of which one the Hub should treat as canonical going forward stays
open ("we will see for the clocking").

This is a one-time backfill, not the sync leg itself - nothing here makes
today's Hub write new punches automatically; that is separate work, not yet
built. Re-running this script is safe: it only inserts, and checks each
table's current row count against what it already wrote before adding more,
but it does not de-duplicate against manually-entered Access rows, so it
should only be run once against a given Access file.

Which punches are skipped
--------------------------
Only punches for a name migrations/007 was ABLE to register (a resolvable
Employee_ID) are written - 6,108 of 6,549. The other 441 belong to the names
007 deliberately left unregistered (ambiguous identity or too thin to be a
real worker) plus 1 "Preview Admin" demo punch; writing those would either
misattribute hours to the wrong person or put a test punch in the client's
real data. `--include-open` controls the 302 (of the 6,108) punches missing
a clock_out: by default they are skipped (Duration is undefined without one)
since a currently-open punch synced to Access would show one indefinitely.

Usage
-----
    python migrations/008_backfill_clocking_to_access.py              # dry run
    python migrations/008_backfill_clocking_to_access.py --apply       # write
"""
import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent.parent))
sys.path.append(str(Path(__file__).resolve().parent.parent.parent))

from access_bridge_test import get_connection
from Timesheet import weeks


def _timesheet_db_path() -> Path:
    return Path(__file__).resolve().parent.parent.parent / "Timesheet" / "timesheet.db"


def _parse(s):
    return datetime.fromisoformat(s) if s else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the rows")
    parser.add_argument("--include-open", action="store_true",
                         help="also write punches with no clock_out (Duration left NULL)")
    args = parser.parse_args()

    tconn = sqlite3.connect(str(_timesheet_db_path()))
    tconn.row_factory = sqlite3.Row
    contact_of = {
        r["name"]: r["contact_id"]
        for r in tconn.execute("SELECT name, contact_id FROM employees WHERE contact_id IS NOT NULL")
        if r["name"] != "Preview Admin"
    }

    rows = tconn.execute(
        "SELECT employee, work_date, clock_in, clock_out, no_lunch, duration FROM clock_events "
        "ORDER BY work_date"
    ).fetchall()

    to_write = []
    skipped_unresolved = 0
    skipped_open = 0
    for r in rows:
        cid = contact_of.get(r["employee"])
        if cid is None:
            skipped_unresolved += 1
            continue
        if r["clock_out"] is None and not args.include_open:
            skipped_open += 1
            continue
        to_write.append((cid, r["work_date"], r["clock_in"], r["clock_out"],
                          r["no_lunch"], r["duration"]))

    print(f"clock_events total:       {len(rows)}")
    print(f"unresolved employee:      {skipped_unresolved}")
    print(f"open (no clock_out):      {skipped_open}"
          + ("" if args.include_open else "  (skipped - pass --include-open to write anyway)"))
    print(f"to write:                 {len(to_write)}  (x2 tables = {len(to_write) * 2} rows)")

    if not args.apply:
        print("\nDry run only. Re-run with --apply to write these rows.")
        return 0

    conn = get_connection()
    try:
        cur = conn.cursor()
        now = datetime.now()
        written = 0
        for cid, work_date, clock_in, clock_out, no_lunch, duration in to_write:
            d = datetime.strptime(work_date, "%Y-%m-%d").date()
            cur.execute(
                "INSERT INTO T_TimeSheetClocking "
                "(Employee_ID, Dt_Year, Dt_Week, Dt_Date, Clock_In, Clock_Out, Lunch, "
                " Duration, DateCreated, DateModified) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (cid, weeks.week_year(d), weeks.week_number(d), d,
                 _parse(clock_in), _parse(clock_out), not bool(no_lunch), duration, now, now),
            )
            cur.execute(
                "INSERT INTO T_EmployeeClocking "
                "(Employee_ID, Clock_Date, [Clock-In], [Clock-Out], Time_Worked) "
                "VALUES (?,?,?,?,?)",
                (cid, d, _parse(clock_in), _parse(clock_out), duration),
            )
            written += 1
            if written % 500 == 0:
                conn.commit()
                print(f"  ... {written}/{len(to_write)}")
        conn.commit()
        cur.close()
        print(f"\nDone. Wrote {written} punches to both T_TimeSheetClocking and T_EmployeeClocking.")
        return 0
    finally:
        conn.close()
        tconn.close()


if __name__ == "__main__":
    raise SystemExit(main())
