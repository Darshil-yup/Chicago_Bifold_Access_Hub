"""
Migration 004 - add the workbook's service items that have no Access row.

Where these come from
----------------------
The workbook's real picklists are Excel Tables named FAB, OVHD, ADM, PTO on
the Reference sheet (Timesheet/CBF Timesheet_20260711_2.xlsm) — not the
"review" guesses service_item_aliases.json carried until now. Read directly:

    FAB  : Drawing Review, Cut list Preparation, Cutting, Layout, CNC, Milling,
           Drilling, Assembly, Vinyl, Glazing, Testing, Packaging, Crating,
           Fabrication, Machining, Loading, Unloading, Material Pull,
           Material Handling
    OVHD : Material Handling, Packaging, Crating, Shop Work, Training,
           Inventory, Miscellaneous
    ADM  : Accounting, Admin, Cold Calling
    PTO  : P.T.O., Sick, Auth. T.O., Unpaid

Diffed against T_TimeSheetServiceItems, every workbook item matches an
existing Access item BY EXACT NAME except seven:

    CNC             FAB   no equivalent at all
    Vinyl           FAB   no equivalent at all
    Shop Work       OHD   previously aliased to "Overhead" (review guess)
    Training        OHD   previously aliased to "Overhead" (review guess)
    Miscellaneous   OHD   previously aliased to "Overhead" (review guess)
    Admin           ADM   previously aliased to "Admin-Office" (review guess)
    Cold Calling    ADM   previously aliased to "Admin-Office" (review guess)

"Inventory" already exists verbatim (ID 22) and needed no alias. The four
PTO items (P.T.O./Sick/Auth. T.O./Unpaid) are genuine synonyms of existing
TOF items and stay handled by the "certain" aliases — renaming those Access
items would risk breaking whatever the Access-side timesheet form itself
expects, for no reporting benefit.

Why add rows instead of keep aliasing
--------------------------------------
An alias sends hours from a real workbook category into a different Access
bucket ("Shop Work" hours get counted as generic "Overhead", forever
indistinguishable from Training or Miscellaneous). Client authorized
modifying the Access database directly (2026-09-15) rather than keep
collapsing categories that reporting might later need to tell apart. Once
these rows exist, resolve_service_item_id's exact-name match uses them
before ever consulting the alias file, so no code change is needed —
existing and future queued hours file under their real name.

This migration ONLY inserts new lookup rows (ID is a COUNTER/autonumber) —
nothing existing is renamed or deleted, so there is no collision risk and
no reason to gate it behind an owner-reviewed proposal file the way
migration 003 gates identity mapping. It still checks first and is
idempotent: re-running it adds nothing if the rows are already there.

Usage
-----
    python migrations/004_add_missing_service_items.py            # dry run
    python migrations/004_add_missing_service_items.py --apply     # write
"""
import argparse
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent.parent))

from access_bridge_test import get_connection

NEW_ITEMS = [
    ("CNC", "FAB"),
    ("Vinyl", "FAB"),
    ("Shop Work", "OHD"),
    ("Training", "OHD"),
    ("Miscellaneous", "OHD"),
    ("Admin", "ADM"),
    ("Cold Calling", "ADM"),
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the missing rows")
    args = parser.parse_args()

    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT ServiceItem FROM T_TimeSheetServiceItems")
        existing = {row[0] for row in cur.fetchall()}

        to_add = [(name, type_) for name, type_ in NEW_ITEMS if name not in existing]
        already_there = [name for name, _ in NEW_ITEMS if name in existing]

        if already_there:
            print(f"Already present, skipping: {', '.join(already_there)}")
        if not to_add:
            print("Nothing to add.")
            return 0

        print(f"{'Adding' if args.apply else 'Would add'} {len(to_add)} service item(s):")
        for name, type_ in to_add:
            print(f"  {name!r:20} type={type_}")

        if not args.apply:
            print("\nDry run only. Re-run with --apply to write these rows.")
            return 0

        for name, type_ in to_add:
            cur.execute(
                "INSERT INTO T_TimeSheetServiceItems (ServiceItem, Type) VALUES (?, ?)",
                (name, type_),
            )
        conn.commit()
        cur.close()
        print("\nDone.")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
