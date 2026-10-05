"""
Migration 005 - create the T_Contacts rows the queue has been parking on.

What this does
---------------
Three real gaps have been blocking every "Chris" and "Emanuel" timesheet week
plus one job:

  * "Chris" and "Emanuel" appear nowhere in T_Contacts as any type. The client
    confirmed by phone (2026-09-15) that workers can be added to the contact
    table the same way the existing Employee contacts are shaped, and
    authorized modifying Access directly to make the timesheet flow work.
  * "High Point NC" — a real job in the workbook's own job list
    (Jim N Nicks Bar B Q: High Point NC) — has no Job-Location contact either.

This is NOT the ambiguous-name-matching migration 003 warns about. 003 is
about guessing which of several *existing* contacts a nickname refers to,
where a wrong guess puts one real person's hours on another real person's
payroll. Here there is no candidate to confuse with: these rows do not exist
yet anywhere in T_Contacts, so creating a new one cannot misattribute
anything — the worst case is an incomplete record, not a wrong one.

What is deliberately left blank
--------------------------------
Only the nickname is known for "Chris" and "Emanuel" — not a legal last
name. Leaving Last Name blank rather than inventing one is the same
principle 003 is built on, just applied to a new row instead of a match:
guessing here would put a wrong name on a real person's Access record
for no gain, since the actual sync never reads Access's name fields — it
resolves by contact_id, wired up by this script into
Timesheet/timesheet.db employees.contact_id directly. The client can fill in
the legal name himself whenever convenient; nothing depends on it.

Usage
-----
    python migrations/005_add_unmapped_workers_and_job.py            # dry run
    python migrations/005_add_unmapped_workers_and_job.py --apply     # write
"""
import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent.parent))

from access_bridge_test import get_connection

NEW_EMPLOYEES = ["Chris", "Emanuel"]  # workbook emp_id CL, EI
NEW_JOBS = ["High Point NC"]           # Jim N Nicks Bar B Q: High Point NC


def _timesheet_db_path() -> Path:
    return Path(__file__).resolve().parent.parent.parent / "Timesheet" / "timesheet.db"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the rows")
    args = parser.parse_args()

    conn = get_connection()
    try:
        cur = conn.cursor()

        cur.execute(
            "SELECT ID, [First Name] FROM T_Contacts WHERE [Contact Type] = 'Employee'"
        )
        existing_first_names = {row[1] for row in cur.fetchall() if row[1]}
        employees_to_add = [n for n in NEW_EMPLOYEES if n not in existing_first_names]

        cur.execute(
            "SELECT Company FROM T_Contacts WHERE [Contact Type] = 'Job-Location'"
        )
        existing_jobs = {row[0] for row in cur.fetchall() if row[0]}
        jobs_to_add = [j for j in NEW_JOBS if j not in existing_jobs]

        if not employees_to_add and not jobs_to_add:
            print("Nothing to add — all rows already exist.")
            return 0

        print(f"{'Adding' if args.apply else 'Would add'}:")
        for name in employees_to_add:
            print(f"  Employee contact:    First Name={name!r}, Last Name=(blank, "
                  f"fill in legal name later), Company='Chicago BiFold'")
        for job in jobs_to_add:
            print(f"  Job-Location contact: Company={job!r}")

        if not args.apply:
            print("\nDry run only. Re-run with --apply to write these rows.")
            return 0

        new_ids: dict[str, int] = {}
        for name in employees_to_add:
            cur.execute(
                "INSERT INTO T_Contacts ([Contact Type], Company, [First Name], Active) "
                "VALUES (?, ?, ?, ?)",
                ("Employee", "Chicago BiFold", name, True),
            )
            cur.execute("SELECT @@IDENTITY")
            new_ids[name] = int(cur.fetchone()[0])

        for job in jobs_to_add:
            cur.execute(
                "INSERT INTO T_Contacts ([Contact Type], Company, Active) VALUES (?, ?, ?)",
                ("Job-Location", job, True),
            )
        conn.commit()
        cur.close()

        for name, cid in new_ids.items():
            print(f"  {name} -> T_Contacts.ID {cid}")

        # Wire the new employee contact ids into the confirmed mapping that
        # resolve_employee_contact_id consults, the same table migration 003
        # writes to. Without this the new contacts exist but the queue still
        # cannot connect "Chris" to contact id N.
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
            print(f"\nUpdated {ts_path} employees.contact_id for: "
                  f"{', '.join(new_ids)}")

        print("\nDone. Retry the parked queue rows (or Sync now) to file them.")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
