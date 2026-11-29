"""
Migration 009 - assign a sign-in PIN to every worker migration 007 registered.

Why
---
007 registered 11 workers (contact_id set, so their hours CAN resolve to
Access) but never gave them a `pin_hash` - and Timesheet/auth.verify_secret
fails closed on a missing hash by design ("an employee row with no PIN
cannot be logged into at all"). So all 11 are registered but cannot sign in.

There is no admin screen to set one either - Access Hub's Users tab is
T_AppUsers (the mobile Requisition/Receiving/MTO/Inventory logins), a
separate system; Timesheet/routes.py has no PIN-set endpoint at all. The
only way in right now is the same place the original 8 got theirs: the
workbook's own password column, imported once by import_workbook.py. This
does the equivalent for the 11 who never went through that import.

PINs are 4-digit, matching the existing convention (Chris=8026 etc.) - this
is a shop floor sign-in, not a security credential, so a random 4-digit
value checked for collision against every PIN already in use is enough.
There is still no self-service "change my PIN" screen, so whatever is
assigned here is what each worker uses until someone edits the database
again - worth building if this app is meant to stick around.

Usage
-----
    python migrations/009_assign_pins_to_new_workers.py            # dry run
    python migrations/009_assign_pins_to_new_workers.py --apply     # write
"""
import argparse
import random
import sqlite3
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent.parent.parent))

from Timesheet import auth


def _timesheet_db_path() -> Path:
    return Path(__file__).resolve().parent.parent.parent / "Timesheet" / "timesheet.db"


def _unique_pin(existing_hashes: list[str], used_this_run: set[str]) -> str:
    for _ in range(200):
        candidate = f"{random.randint(0, 9999):04d}"
        if candidate in used_this_run:
            continue
        if any(auth.verify_secret(candidate, h) for h in existing_hashes):
            continue
        return candidate
    raise RuntimeError("could not find a free 4-digit PIN in 200 tries")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the PINs")
    args = parser.parse_args()

    conn = sqlite3.connect(str(_timesheet_db_path()))
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT emp_id, name, pin_hash FROM employees WHERE active = 1 ORDER BY name"
    ).fetchall()

    existing_hashes = [r["pin_hash"] for r in rows if r["pin_hash"]]
    need_pin = [r for r in rows if not r["pin_hash"]]

    if not need_pin:
        print("Nothing to do - every active employee already has a PIN.")
        return 0

    assigned: dict[str, str] = {}
    used_this_run: set[str] = set()
    for r in need_pin:
        pin = _unique_pin(existing_hashes, used_this_run)
        used_this_run.add(pin)
        assigned[r["name"]] = pin

    print(f"{'Assigning' if args.apply else 'Would assign'} {len(assigned)} PIN(s):")
    for name, pin in assigned.items():
        print(f"  {name:14} {pin}")

    if not args.apply:
        print("\nDry run only. Re-run with --apply to write these PINs.")
        return 0

    for r in need_pin:
        pin_hash = auth.hash_secret(assigned[r["name"]])
        conn.execute(
            "UPDATE employees SET pin_hash = ? WHERE emp_id = ?", (pin_hash, r["emp_id"])
        )
    conn.commit()
    conn.close()
    print("\nDone.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
