"""
Migration 006 - add the rest of the workbook's job sites, plus Jordon.

Where these come from
----------------------
Migration 005 added one job ("High Point NC") reactively, after it parked a
real queued row. That was fixing the symptom one at a time. This checks the
whole workbook job list — the CustomerJob table on the Reference sheet of
Timesheet/CBF Timesheet_20260711_2.xlsm, 20 real job names — against Access
in one pass, so the next thirteen don't surface the same way, one parked
timesheet at a time, over the following weeks.

Client authorization and the no-misattribution reasoning are the same as
migration 005: these are brand-new Job-Location contacts, not name-matches
against an existing one, so there is no candidate to confuse a real job site
with and no payroll-equivalent risk. "Overhead", "Administrative", "Time
Off", "Maple Street Project", "High Point NC" and "Weather Test-1" already exist
in Access under matching Company names and are skipped.

Jordon (workbook emp_id JF) has never logged an hour yet, so nothing has
surfaced this in the queue — but he is a real employee in the workbook's own
list (Reference!G8, PIN 5012) with no Access contact at all, which would
fail exactly like Chris and Evan did the moment he saves a week. Added
now rather than waited on.

Usage
-----
    python migrations/006_add_remaining_jobs_and_employee.py            # dry run
    python migrations/006_add_remaining_jobs_and_employee.py --apply     # write
"""
import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent.parent))

from access_bridge_test import get_connection

# Every workbook Job name (Reference!L3:M22) not already a Job-Location
# contact in Access, confirmed 2026-09-15.
NEW_JOBS = [
    "447 Spring Road",
    "Alta Flatirons",
    "AUto Showrom",
    "Briarcliff Road",
    "Fayetville-NC",
    "Holly Springs NC",
    "NCM",
    "Oak Street Car Club",
    "Olafson and Porter Vintage Goods",
    "Public Bar Rec",
    "Valentine Renovation",
    "Vanderbilt Room 100",
    "Velocity Sim Racing Lounge",
]

NEW_EMPLOYEES = ["Jordon"]  # workbook emp_id JF, PIN 5012


def _timesheet_db_path() -> Path:
    return Path(__file__).resolve().parent.parent.parent / "Timesheet" / "timesheet.db"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the rows")
    args = parser.parse_args()

    conn = get_connection()
    try:
        cur = conn.cursor()

        cur.execute("SELECT Company FROM T_Contacts WHERE [Contact Type] = 'Job-Location'")
        existing_jobs = {row[0] for row in cur.fetchall() if row[0]}
        jobs_to_add = [j for j in NEW_JOBS if j not in existing_jobs]

        cur.execute("SELECT [First Name] FROM T_Contacts WHERE [Contact Type] = 'Employee'")
        existing_names = {row[0] for row in cur.fetchall() if row[0]}
        employees_to_add = [n for n in NEW_EMPLOYEES if n not in existing_names]

        if not jobs_to_add and not employees_to_add:
            print("Nothing to add — all rows already exist.")
            return 0

        print(f"{'Adding' if args.apply else 'Would add'}:")
        for j in jobs_to_add:
            print(f"  Job-Location contact: Company={j!r}")
        for n in employees_to_add:
            print(f"  Employee contact:    First Name={n!r}, Last Name=(blank, "
                  f"fill in legal name later), Company='Chicago BiFold'")

        if not args.apply:
            print("\nDry run only. Re-run with --apply to write these rows.")
            return 0

        for j in jobs_to_add:
            cur.execute(
                "INSERT INTO T_Contacts ([Contact Type], Company, Active) VALUES (?, ?, ?)",
                ("Job-Location", j, True),
            )

        new_ids: dict[str, int] = {}
        for name in employees_to_add:
            cur.execute(
                "INSERT INTO T_Contacts ([Contact Type], Company, [First Name], Active) "
                "VALUES (?, ?, ?, ?)",
                ("Employee", "Chicago BiFold", name, True),
            )
            cur.execute("SELECT @@IDENTITY")
            new_ids[name] = int(cur.fetchone()[0])

        conn.commit()
        cur.close()

        for j in jobs_to_add:
            print(f"  added job: {j}")
        for name, cid in new_ids.items():
            print(f"  {name} -> T_Contacts.ID {cid}")

        if new_ids:
            ts_path = _timesheet_db_path()
            tconn = sqlite3.connect(str(ts_path))
            try:
                for name, cid in new_ids.items():
                    tconn.execute(
                        "UPDATE employees SET contact_id = ? WHERE name = ?", (cid, name)
                    )
                tconn.commit()
            finally:
                tconn.close()
            print(f"\nUpdated {ts_path} employees.contact_id for: {', '.join(new_ids)}")

        print("\nDone.")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
