"""
Migration 001 - timesheet hours become fractional, and carry Bank/Pay state.

Why
---
The Hub records hours as a real number (7.5 is a normal shift), but the Access
timesheet columns were created as INTEGER, which silently truncates. Same for
`Duration` on the clocking table. Access also had nowhere to record the
workbook's Bank/Pay status, so banked hours could not round-trip and an Access
weekly total would not reconcile with what the employee was actually paid.

What it does (idempotent - safe to re-run)
------------------------------------------
1. T_TimeSheetDetails.Time_Sunday..Time_Saturday  INTEGER -> DOUBLE
2. T_TimeSheetDetails.Activity_Total              INTEGER -> DOUBLE
3. T_TimeSheetClocking.Duration                   INTEGER -> DOUBLE
4. T_TimeSheetDetails += Status     TEXT(10)  ''|Bank|Pay
5. T_TimeSheetDetails += Paid_Hours DOUBLE    set when a Bank row is recalled

Existing whole-hour values are preserved by the widening; DOUBLE is a strict
superset of the INTEGER range in use here, so no row is rewritten.

Usage
-----
    python migrations/001_timesheet_hours_double.py --db "D:\HubDev\DBMS_be.dev.accdb"
    python migrations/001_timesheet_hours_double.py --db "Z:\Database\DBMS_be.accdb" --apply

Without --apply it is a dry run: it reports the current column types and what
it would change, and touches nothing.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pyodbc  # noqa: E402

import config  # noqa: E402

DAY_COLUMNS = (
    "Time_Sunday", "Time_Monday", "Time_Tuesday", "Time_Wednesday",
    "Time_Thursday", "Time_Friday", "Time_Saturday",
)

# (table, column, target Access DDL type)
WIDEN = (
    [("T_TimeSheetDetails", c, "DOUBLE") for c in DAY_COLUMNS]
    + [("T_TimeSheetDetails", "Activity_Total", "DOUBLE")]
    + [("T_TimeSheetClocking", "Duration", "DOUBLE")]
)

# (table, column, DDL type, human note)
ADD = (
    ("T_TimeSheetDetails", "Status", "TEXT(10)", "'' | Bank | Pay"),
    ("T_TimeSheetDetails", "Paid_Hours", "DOUBLE", "hours paid out when a Bank row is recalled"),
)


def column_types(cur, table: str) -> dict[str, str]:
    return {c.column_name: c.type_name for c in cur.columns(table=table)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", help="path to the .accdb (default: ACCESS_DB_PATH)")
    ap.add_argument("--apply", action="store_true", help="actually run the DDL")
    args = ap.parse_args()

    db = args.db or config.ACCESS_DB_PATH
    if not db:
        print("No database path. Pass --db or set ACCESS_DB_PATH.")
        return 2
    if not Path(db).exists():
        print(f"No such file: {db}")
        return 2

    lock = Path(db).with_suffix(".laccdb")
    if lock.exists() and lock.stat().st_size > 0:
        users = lock.stat().st_size // 64
        print(f"WARNING: {lock.name} is {lock.stat().st_size} bytes "
              f"(~{users} user(s) have this database open).")
        if args.apply:
            print("Refusing to ALTER a database that is in use. "
                  "Close all Access sessions and the Hub service, then re-run.")
            return 3

    print(f"{'APPLY' if args.apply else 'DRY RUN'}: {db}\n")
    conn = pyodbc.connect(f"DRIVER={{{config.ACCESS_ODBC_DRIVER}}};DBQ={db};", autocommit=True)
    cur = conn.cursor()
    changed = 0

    for table in ("T_TimeSheetDetails", "T_TimeSheetClocking"):
        types = column_types(cur, table)
        if not types:
            print(f"  [SKIP] {table} not found")
            continue

        for tbl, col, ddl in [w for w in WIDEN if w[0] == table]:
            current = types.get(col)
            if current is None:
                print(f"  [SKIP] {tbl}.{col} does not exist")
            elif current.upper() in ("DOUBLE", "FLOAT", "REAL"):
                print(f"  [ ok ] {tbl}.{col} already {current}")
            else:
                print(f"  [{'CHG' if args.apply else 'would'}] {tbl}.{col} {current} -> DOUBLE")
                if args.apply:
                    cur.execute(f"ALTER TABLE [{tbl}] ALTER COLUMN [{col}] {ddl}")
                changed += 1

        for tbl, col, ddl, note in [a for a in ADD if a[0] == table]:
            if col in types:
                print(f"  [ ok ] {tbl}.{col} already exists ({types[col]})")
            else:
                print(f"  [{'ADD' if args.apply else 'would add'}] {tbl}.{col} {ddl}  -- {note}")
                if args.apply:
                    cur.execute(f"ALTER TABLE [{tbl}] ADD COLUMN [{col}] {ddl}")
                changed += 1

    conn.close()
    print(f"\n{changed} change(s) {'applied' if args.apply else 'pending'}.")
    if changed and not args.apply:
        print("Re-run with --apply to perform them.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
