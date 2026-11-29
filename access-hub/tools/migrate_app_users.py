"""
Prepare T_AppUsers to own mobile-app PINs, and report who is missing from it.

Two jobs, both safe to run repeatedly:

  1. SCHEMA -- add `PinHash` (TEXT 255) and `PinSetAt` (DATETIME) to T_AppUsers.
     The existing `Password` column is left completely alone: it is 16
     characters, cannot hold a PBKDF2 hash, and belongs to the desktop Access
     application. Reusing it would make a 4-digit shop-floor PIN equal to a
     desktop database password.

  2. RECONCILIATION -- list the people the mobile app has actually been used by
     (distinct employee_name on the Hub queue) against T_AppUsers.UserName.
     Anyone who can log in today but is absent from T_AppUsers already produces
     `needs_review` rows on every submit, because sync resolves submissions via
     resolvers.resolve_user_id -> T_AppUsers. Those are the accounts that must
     be created before cutover.

     The old Google Sheet is the third list, and this tool cannot read it
     (no service_account.json in the repo). Check the report against the Sheet
     by hand before cutting over.

Dry run by default -- it prints the plan and changes nothing.

    python tools/migrate_app_users.py                # report only
    python tools/migrate_app_users.py --apply        # add the columns

ALTER TABLE against the live .accdb needs the file writable and no exclusive
lock. Take a backup first (deploy/backup.ps1 covers the Hub's own DBs, not the
Access file -- copy that separately).
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from access_bridge_test import get_connection  # noqa: E402
from database import get_db_connection  # noqa: E402

NEW_COLUMNS = {
    "PinHash": "TEXT(255)",
    "PinSetAt": "DATETIME",
    # Admin-panel additions. Both are absent-means-off: a Hub built after this
    # migration but running against a pre-migration .accdb treats everyone as
    # enabled and never-forced, which is the safe default (see app_users.py).
    "IsDisabled": "BIT",
    "MustChangePin": "BIT",
}


def existing_columns(conn, table: str) -> set[str]:
    return {row.column_name for row in conn.cursor().columns(table=table)}


def queue_usernames() -> set[str]:
    """Distinct employee_name the mobile app has submitted under."""
    conn = get_db_connection()
    try:
        return {
            (r["employee_name"] or "").strip()
            for r in conn.execute(
                "SELECT DISTINCT employee_name FROM pending_transactions "
                "WHERE employee_name IS NOT NULL AND TRIM(employee_name) <> ''"
            )
        }
    finally:
        conn.close()


def access_usernames(conn) -> set[str]:
    cur = conn.cursor()
    cur.execute("SELECT UserName FROM T_AppUsers WHERE UserName IS NOT NULL")
    return {(r[0] or "").strip() for r in cur.fetchall()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Prepare T_AppUsers for Hub-owned PINs.")
    ap.add_argument("--apply", action="store_true", help="actually ALTER TABLE (default: report only)")
    args = ap.parse_args(argv)

    conn = get_connection()
    try:
        # ── 1. schema ──────────────────────────────────────────────────────
        present = existing_columns(conn, "T_AppUsers")
        missing = {c: d for c, d in NEW_COLUMNS.items() if c not in present}

        print("== T_AppUsers schema ==")
        print(f"   existing columns: {', '.join(sorted(present))}")
        if not missing:
            print("   PinHash / PinSetAt already present - nothing to do.")
        else:
            for col, decl in missing.items():
                print(f"   {'ADDING' if args.apply else 'would add'}: {col} {decl}")
            if args.apply:
                cur = conn.cursor()
                for col, decl in missing.items():
                    cur.execute(f"ALTER TABLE T_AppUsers ADD COLUMN [{col}] {decl}")
                conn.commit()
                print("   done.")

        # ── 2. reconciliation ─────────────────────────────────────────────
        in_access = access_usernames(conn)
        in_queue = queue_usernames()
        lower_access = {u.lower() for u in in_access}

        unmatched = sorted(u for u in in_queue if u.lower() not in lower_access)
        unused = sorted(u for u in in_access if u.lower() not in {q.lower() for q in in_queue})

        print()
        print("== User directory ==")
        print(f"   T_AppUsers.UserName          : {len(in_access)}")
        print(f"   distinct submitters on queue : {len(in_queue)}")
        print()
        if unmatched:
            print(f"   !! {len(unmatched)} submitter(s) NOT in T_AppUsers - these break sync today:")
            for u in unmatched:
                print(f"        {u}")
            print("      Create these before cutover, or their submissions keep landing")
            print("      in needs_review (resolve_user_id returns None).")
        else:
            print("   OK: every app submitter resolves to a T_AppUsers row.")
        if unused:
            print()
            print(f"   FYI {len(unused)} T_AppUsers row(s) have never submitted from the app:")
            for u in unused:
                print(f"        {u}")

        print()
        print("   NOTE: the old Google Sheet employee list is a third directory and")
        print("         is not readable from here. Diff it by hand before cutover.")

        if not args.apply and missing:
            print()
            print("Dry run - nothing was changed. Re-run with --apply to add the columns.")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
