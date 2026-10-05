"""
Migration 007 - register the workers found only in historical clock data.

Where this comes from
----------------------
23 names have real punch history in Timesheet/timesheet.db clock_events (up
to 651 punches each) but were never added to the app's own `employees`
table — so they have no login, and their punches are invisible in the
console's Clock tab, which joins on `employees` by name.

Split three ways, by how safe the match is:

1. MATCH_TO_EXISTING_CONTACT - the clock name matches exactly one Employee
   contact already in Access, by first name (the two Davids disambiguated
   by the last-initial the clock data itself carries: "David L" -> Ledesma,
   "David U" -> Unzueta). No new contact created - the app's employees table
   is pointed at the contact that's already there.

2. NEW_CONTACT - meaningful, comparatively recent activity (all three within
   the last 13 months) with NO existing contact at all. Same
   no-ambiguity reasoning as migrations 005/006: a brand-new row cannot
   misattribute anything.

3. Deliberately NOT included (see SKIPPED_REASONS below) - either the
   punch count is too thin to be a real registration (1-8 punches, all from
   2021-2023) or the name collides with an already-registered or another
   unregistered name in a way this script refuses to guess:
     Frank / Frank C.  - "Frank T." (Frank Trevino) is already registered;
                          whether these are the same person or a second
                          Frank is unknown.
     Travor             - likely "Trevor Parks Jr" misspelled, but likely
                          is a guess, not a match.
     Maxwell, Jimmy, Dough, Michael, Diana, Daryl D., Daryl P., Jasica -
                          1-22 punches, none since 2023.

Usage
-----
    python migrations/007_register_historical_clock_workers.py            # dry run
    python migrations/007_register_historical_clock_workers.py --apply     # write
"""
import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent.parent))

from access_bridge_test import get_connection

# clock_events name -> (First Name, Last Name) of the existing Access contact.
MATCH_TO_EXISTING_CONTACT = {
    "Hector": ("Hector", "Hernandez"),
    "Daniel": ("Daniel", "Jessop"),
    "Benjamin G.": ("Benjamin", "Gray"),
    "Jonathan": ("Jonathan", "Barcinski"),
    "Sergio": ("Sergio", "Hernandez"),
    "David L": ("David", "Ledesma"),
    "David U": ("David", "Unzueta"),
    "Jessica": ("Jessica", "Mota"),
}

# clock_events name -> emp_id to use in Timesheet/timesheet.db (workbook-style
# two-letter code, kept consistent with the existing roster's shape).
NEW_CONTACT = {
    "Douglas": "DG",
    "Caleb": "CB",
    "Jesse": "JS",
}

SKIPPED_REASONS = {
    "Frank": "collides with already-registered 'Frank T.' (Frank Trevino) - "
             "same person or a second Frank is unknown; do not guess.",
    "Frank C.": "same collision as 'Frank' above.",
    "Travor": "likely 'Trevor Parks Jr' misspelled, but likely is a guess.",
    "Maxwell": "2 punches, none since 2022.",
    "Jimmy": "6 punches, none since 2022.",
    "Dough": "1 punch, 2021.",
    "Michael": "1 punch, 2022.",
    "Diana": "22 punches, none since 2022.",
    "Daryl D.": "1 punch, 2023.",
    "Daryl P.": "8 punches, none since 2023.",
    "Jasica": "1 punch, 2022 - likely 'Jessica' mistyped.",
}


def _timesheet_db_path() -> Path:
    return Path(__file__).resolve().parent.parent.parent / "Timesheet" / "timesheet.db"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the rows")
    args = parser.parse_args()

    ts_path = _timesheet_db_path()
    tconn = sqlite3.connect(str(ts_path))
    tconn.row_factory = sqlite3.Row
    existing_names = {r["name"] for r in tconn.execute("SELECT name FROM employees")}
    existing_emp_ids = {r["emp_id"] for r in tconn.execute("SELECT emp_id FROM employees")}

    conn = get_connection()
    try:
        cur = conn.cursor()

        print("=== Matched to an existing Access contact ===")
        matches: dict[str, int] = {}
        for name, (first, last) in MATCH_TO_EXISTING_CONTACT.items():
            if name in existing_names:
                print(f"  {name:14} already registered, skipping")
                continue
            cur.execute(
                "SELECT ID FROM T_Contacts WHERE [Contact Type]='Employee' "
                "AND [First Name]=? AND [Last Name]=?",
                (first, last),
            )
            row = cur.fetchone()
            if row is None:
                print(f"  {name:14} !! expected contact {first} {last} not found, skipping")
                continue
            matches[name] = int(row[0])
            print(f"  {name:14} -> contact {row[0]} ({first} {last})")

        print("\n=== New contacts to create ===")
        new_names = [n for n in NEW_CONTACT if n not in existing_names]
        for n in new_names:
            print(f"  {n:14} -> new Employee contact, emp_id={NEW_CONTACT[n]}")
        already = [n for n in NEW_CONTACT if n in existing_names]
        for n in already:
            print(f"  {n:14} already registered, skipping")

        print("\n=== Deliberately not registered ===")
        for name, reason in SKIPPED_REASONS.items():
            print(f"  {name:14} {reason}")

        if not args.apply:
            print("\nDry run only. Re-run with --apply to write these rows.")
            return 0

        # --- apply: matched employees --------------------------------------
        for name, cid in matches.items():
            emp_id = (name[:2] or "XX").upper()
            suffix = 0
            while emp_id in existing_emp_ids:
                suffix += 1
                emp_id = f"{name[:1].upper()}{suffix}"
            existing_emp_ids.add(emp_id)
            tconn.execute(
                "INSERT INTO employees (emp_id, name, role, active, contact_id) "
                "VALUES (?, ?, 'employee', 1, ?)",
                (emp_id, name, cid),
            )

        # --- apply: brand-new contacts + employees --------------------------
        for name in new_names:
            cur.execute(
                "INSERT INTO T_Contacts ([Contact Type], Company, [First Name], Active) "
                "VALUES (?, ?, ?, ?)",
                ("Employee", "Chicago BiFold", name, True),
            )
            cur.execute("SELECT @@IDENTITY")
            cid = int(cur.fetchone()[0])
            emp_id = NEW_CONTACT[name]
            tconn.execute(
                "INSERT INTO employees (emp_id, name, role, active, contact_id) "
                "VALUES (?, ?, 'employee', 1, ?)",
                (emp_id, name, cid),
            )
            print(f"  {name} -> new contact {cid}")

        conn.commit()
        tconn.commit()
        print(f"\nDone. Updated {ts_path} and T_Contacts.")
        return 0
    finally:
        conn.close()
        tconn.close()


if __name__ == "__main__":
    raise SystemExit(main())
