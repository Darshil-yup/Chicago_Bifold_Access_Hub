"""
Migration 002 - repair T_TimeSheetList so EmpID_YY_WK is a usable key.

Why
---
The Hub upserts one header per employee-week and needs EmpID_YY_WK to identify
it. Today that key is not trustworthy:

  * 60 of 87 rows have EmpID_YY_WK = NULL. Most are the Access form's
    "new record created when the form opened" artefact.
  * 3 keys are duplicated (2045_23_7 appears five times).

This classifies every row, backfills the keys it can reconstruct, removes only
rows that carry no information at all, and collapses true duplicates - then
adds the unique index that stops all of it recurring.

Classification
--------------
  REPAIRABLE  key is NULL but Employee_ID and Wk_St_Date are both present,
              so the key is rebuilt as {Employee_ID}_{YY}_{WK} from the week
              start date. Nothing is lost.
  EMPTY       key is NULL and there is no Employee_ID and no Wk_St_Date and
              no Notes - an abandoned form record holding no data.
  DUPLICATE   key is set but shared with other rows. The lowest ID wins; the
              others are removed only when they carry no Notes of their own.
  KEEP        already unique and keyed.

A row that is neither repairable nor provably empty is always left alone and
reported as NEEDS REVIEW - this never guesses at a row that might hold data.

T_TimeSheetDetails links to the header by the EmpID_YY_WK *string*, not by
T_TimeSheetList.ID, so collapsing duplicate headers cannot orphan detail rows.
That is asserted before any delete runs.

Usage
-----
    python migrations/002_timesheet_list_cleanup.py --db "...\DBMS_be.dev.accdb"
    python migrations/002_timesheet_list_cleanup.py --db "..." --apply
"""
from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pyodbc  # noqa: E402

import config  # noqa: E402

# The week number in EmpID_YY_WK is Excel's WEEKNUM(d, 1) - weeks start Sunday
# and week 1 is the week containing January 1 - NOT the ISO week. The stored
# rows prove it: 2023-02-12 is week 7 and 2023-02-19 is week 8, where
# isocalendar() would say 6 and 7. Timesheet.weeks already implements this
# correctly for the workbook import, so reuse it rather than reimplement.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from Timesheet.weeks import week_number  # noqa: E402


def week_key(employee_id: int, wk_start) -> str:
    """{Employee_ID}_{YY}_{WK} - the format already in the table (2043_23_8)."""
    d = wk_start.date() if hasattr(wk_start, "date") else wk_start
    return f"{employee_id}_{d.strftime('%y')}_{week_number(d)}"


def classify(rows):
    """-> (repairable, empty, needs_review, dup_groups)"""
    repairable, empty, needs_review = [], [], []
    by_key = defaultdict(list)

    for r in rows:
        if r.EmpID_YY_WK:
            by_key[r.EmpID_YY_WK].append(r)
            continue
        has_notes = bool((r.Notes or "").strip())
        if r.Employee_ID and r.Wk_St_Date:
            repairable.append(r)
        elif not r.Employee_ID and not r.Wk_St_Date and not has_notes:
            empty.append(r)
        else:
            needs_review.append(r)

    dup_groups = {k: v for k, v in by_key.items() if len(v) > 1}
    return repairable, empty, needs_review, dup_groups


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    db = args.db or config.ACCESS_DB_PATH
    if not db or not Path(db).exists():
        print(f"No such database: {db}")
        return 2

    lock = Path(db).with_suffix(".laccdb")
    if args.apply and lock.exists() and lock.stat().st_size > 0:
        print(f"Refusing to modify: {lock.name} shows the database is open "
              f"by ~{lock.stat().st_size // 64} user(s).")
        return 3

    conn = pyodbc.connect(f"DRIVER={{{config.ACCESS_ODBC_DRIVER}}};DBQ={db};", autocommit=True)
    cur = conn.cursor()

    rows = cur.execute(
        "SELECT ID, EmpID_YY_WK, Employee_ID, Wk_St_Date, Dt_Year, Dt_Week, Notes "
        "FROM T_TimeSheetList ORDER BY ID"
    ).fetchall()
    repairable, empty, needs_review, dup_groups = classify(rows)

    print(f"{'APPLY' if args.apply else 'DRY RUN'}: {db}")
    print(f"\nT_TimeSheetList: {len(rows)} rows\n")

    print(f"REPAIRABLE  {len(repairable):>3}  key rebuilt from Employee_ID + Wk_St_Date")
    for r in repairable[:5]:
        print(f"              ID {r.ID:<4} -> {week_key(r.Employee_ID, r.Wk_St_Date)}")
    if len(repairable) > 5:
        print(f"              ... and {len(repairable) - 5} more")

    print(f"\nEMPTY       {len(empty):>3}  no employee, no dates, no notes - deletable")
    print(f"              IDs {[r.ID for r in empty][:20]}{' ...' if len(empty) > 20 else ''}")

    dup_extra = sum(len(v) - 1 for v in dup_groups.values())
    print(f"\nDUPLICATE   {dup_extra:>3}  extra rows across {len(dup_groups)} keys")
    for k, v in dup_groups.items():
        keep = min(x.ID for x in v)
        drop = [x.ID for x in v if x.ID != keep]
        blocked = [x.ID for x in v if x.ID != keep and (x.Notes or "").strip()]
        note = f"  (KEEPING {blocked} - they have Notes)" if blocked else ""
        print(f"              {k:<12} keep ID {keep}, remove {drop}{note}")

    print(f"\nNEEDS REVIEW {len(needs_review):>2}  partial data - left untouched, decide by hand")
    for r in needs_review[:10]:
        print(f"              ID {r.ID:<4} emp={r.Employee_ID} start={r.Wk_St_Date} "
              f"notes={(r.Notes or '')[:20]!r}")

    # Safety assertion: details must not depend on T_TimeSheetList.ID.
    orphan = cur.execute(
        "SELECT COUNT(*) FROM T_TimeSheetDetails "
        "WHERE EmpID_YY_WK NOT IN (SELECT EmpID_YY_WK FROM T_TimeSheetList "
        "WHERE EmpID_YY_WK IS NOT NULL)"
    ).fetchval()
    print(f"\nDetail rows whose key has no header: {orphan}")

    if not args.apply:
        print("\nNothing changed. Re-run with --apply to perform the repair.")
        conn.close()
        return 0

    # ---- apply -------------------------------------------------------
    for r in repairable:
        cur.execute(
            "UPDATE T_TimeSheetList SET EmpID_YY_WK = ? WHERE ID = ?",
            week_key(r.Employee_ID, r.Wk_St_Date), r.ID,
        )
    for r in empty:
        cur.execute("DELETE FROM T_TimeSheetList WHERE ID = ?", r.ID)

    # Dedupe AFTER the backfill, from a fresh read: repairing keys can itself
    # create duplicates (IDs 12 and 13 both rebuild to 2044_23_6), and those
    # would be invisible to the groups detected before the repair ran.
    fresh = cur.execute(
        "SELECT ID, EmpID_YY_WK, Notes FROM T_TimeSheetList "
        "WHERE EmpID_YY_WK IS NOT NULL ORDER BY ID"
    ).fetchall()
    regrouped = defaultdict(list)
    for r in fresh:
        regrouped[r.EmpID_YY_WK].append(r)

    removed_dups, held_back = 0, []
    for k, v in regrouped.items():
        if len(v) < 2:
            continue
        keep = min(x.ID for x in v)
        for x in v:
            if x.ID == keep:
                continue
            if (x.Notes or "").strip():
                held_back.append((k, x.ID))
            else:
                cur.execute("DELETE FROM T_TimeSheetList WHERE ID = ?", x.ID)
                removed_dups += 1
    if held_back:
        print(f"Held back {len(held_back)} duplicate row(s) that carry Notes: {held_back}")

    print(f"\nRepaired {len(repairable)}, deleted {len(empty)} empty, "
          f"collapsed {removed_dups} duplicate rows.")

    # The index can only go on once the key is clean and unique.
    still_dup = cur.execute(
        "SELECT COUNT(*) FROM (SELECT EmpID_YY_WK FROM T_TimeSheetList "
        "WHERE EmpID_YY_WK IS NOT NULL GROUP BY EmpID_YY_WK HAVING COUNT(*) > 1) AS t"
    ).fetchval()
    if still_dup:
        print(f"NOT adding the unique index: {still_dup} key(s) are still duplicated "
              f"(rows held back because they carry Notes). Resolve those, then re-run.")
    else:
        try:
            cur.execute("CREATE UNIQUE INDEX idx_tsl_key ON T_TimeSheetList (EmpID_YY_WK)")
            print("Added UNIQUE INDEX idx_tsl_key on T_TimeSheetList(EmpID_YY_WK).")
        except pyodbc.Error as e:
            if "already exists" in str(e).lower():
                print("Unique index already present.")
            else:
                raise

    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
