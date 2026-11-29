"""
cleanup_legacy_tests.py
-----------------------
One-off script to delete leftover manual test rows from earlier development.

Targets:
  1. T_MTODocs rows where Notes = 'SYNC_TEST_LOCKCHECK'
     (and their linked T_MTODocDetails rows — deleted first for FK safety)
  2. T_MTODocs rows where Notes LIKE 'STRESS_TEST_%'
     (and their linked T_MTODocDetails rows — deleted first for FK safety)

IMPORTANT — rows explicitly EXCLUDED (real verified demo records):
  - Notes = 'Sync from Access Hub'
  - Notes = 'Sync receiving from Access Hub'

Usage:
  python cleanup_legacy_tests.py          # Dry run — prints what WOULD be deleted
  python cleanup_legacy_tests.py --confirm # Actually executes the deletions
"""

import sys
import argparse
from access_bridge_test import get_connection


# ---------------------------------------------------------------------------
# Targets: (label, header-WHERE clause)
# We always exclude the two known-good demo record notes.
# ---------------------------------------------------------------------------
EXCLUDE_NOTES = ["Sync from Access Hub", "Sync receiving from Access Hub"]

TARGETS = [
    {
        "label": "SYNC_TEST_LOCKCHECK",
        "where": "Notes = 'SYNC_TEST_LOCKCHECK'",
    },
    {
        "label": "STRESS_TEST_% (all stress-test rows)",
        "where": "Notes LIKE 'STRESS_TEST_%'",
    },
]


def build_exclusion_clause() -> str:
    """Build a NOT IN (...) exclusion fragment for the two protected notes values."""
    quoted = ", ".join(f"'{n}'" for n in EXCLUDE_NOTES)
    return f"AND Notes NOT IN ({quoted})"


def fetch_candidates(conn) -> list:
    """
    Queries T_MTODocs for all rows matching the target criteria (excluding the
    protected demo notes). Returns a list of dicts with header info + detail count.
    """
    exclusion = build_exclusion_clause()
    candidates = []

    cur = conn.cursor()
    for target in TARGETS:
        sql = (
            "SELECT ID, Notes, CreatedBy, DateCreated "
            "FROM T_MTODocs "
            f"WHERE ({target['where']}) {exclusion}"
        )
        cur.execute(sql)
        rows = cur.fetchall()
        for row in rows:
            header_id = row[0]
            # Count linked detail rows
            cur2 = conn.cursor()
            cur2.execute(
                "SELECT COUNT(*) FROM T_MTODocDetails WHERE MTODoc_ID = ?",
                (header_id,)
            )
            detail_count = cur2.fetchone()[0]
            candidates.append({
                "target_label": target["label"],
                "header_id": header_id,
                "notes": row[1],
                "created_by": row[2],
                "date_created": row[3],
                "detail_count": detail_count,
            })

    return candidates


def print_preview(candidates: list) -> None:
    """Prints a formatted preview table of what will be deleted."""
    if not candidates:
        print("\n[OK] Nothing to delete -- no matching rows found in T_MTODocs.")
        return

    total_headers = len(candidates)
    total_details = sum(c["detail_count"] for c in candidates)

    print(f"\n{'='*70}")
    print(f"ROWS THAT WILL BE DELETED ({total_headers} headers, {total_details} detail rows total):")
    print(f"{'='*70}")
    print(f"{'Target Group':<35}  {'MTODocs.ID':>10}  {'Details':>7}  Notes")
    print(f"{'-'*35}  {'-'*10}  {'-'*7}  {'-'*30}")

    for c in candidates:
        print(
            f"{c['target_label']:<35}  "
            f"{c['header_id']:>10}  "
            f"{c['detail_count']:>7}  "
            f"{repr(c['notes'])}"
        )

    print(f"{'-'*70}")
    print(f"TOTAL: {total_headers} T_MTODocs headers  +  {total_details} T_MTODocDetails rows")
    print(f"{'='*70}")

    # Explicitly confirm the protected rows are not included
    print("\nProtected notes (explicitly NOT in scope above):")
    for note in EXCLUDE_NOTES:
        print(f"  - '{note}'")


def execute_deletions(candidates: list) -> None:
    """
    Executes the actual deletions using per-statement fresh connections
    (to avoid ODBC stale cursor state issues that can silently skip rows).
    autocommit=True means each DELETE auto-commits immediately.
    """
    if not candidates:
        print("\n[OK] Nothing to delete.")
        return

    header_ids = [c["header_id"] for c in candidates]
    expected_details = sum(c["detail_count"] for c in candidates)

    def _delete_with_fresh_conn(sql: str, params=()) -> int:
        """Open a fresh autocommit=True connection, execute one DELETE, return rowcount."""
        _conn = get_connection()  # autocommit=True
        try:
            _cur = _conn.cursor()
            _cur.execute(sql, params)
            rc = _cur.rowcount
            return rc if rc >= 0 else 0
        finally:
            _conn.close()

    placeholders = ",".join(["?"] * len(header_ids))

    print(f"\n[DELETE] Step 1: Deleting T_MTODocDetails rows for {len(header_ids)} headers...")
    details_deleted = _delete_with_fresh_conn(
        f"DELETE FROM T_MTODocDetails WHERE MTODoc_ID IN ({placeholders})",
        tuple(header_ids)
    )
    note = "" if details_deleted == expected_details else "  (ODBC may report -1 for uncertain counts)"
    print(f"         -> rowcount reported: {details_deleted}{note}")

    print(f"\n[DELETE] Step 2: Deleting {len(header_ids)} T_MTODocs rows...")
    headers_deleted = _delete_with_fresh_conn(
        f"DELETE FROM T_MTODocs WHERE ID IN ({placeholders})",
        tuple(header_ids)
    )
    print(f"         -> rowcount reported: {headers_deleted}")

    # Post-deletion verification -- fresh connection for authoritative count
    print("\n[VERIFY] Re-querying to confirm deletions actually happened...")
    conn_verify = get_connection()
    try:
        cur = conn_verify.cursor()
        exclusion = build_exclusion_clause()

        all_clean = True
        for target in TARGETS:
            sql = (
                "SELECT COUNT(*) FROM T_MTODocs "
                f"WHERE ({target['where']}) {exclusion}"
            )
            cur.execute(sql)
            rem = cur.fetchone()[0]
            status = "[OK]  " if rem == 0 else "[FAIL]"
            print(f"  {status} '{target['label']}': {rem} rows remaining in T_MTODocs")
            if rem > 0:
                all_clean = False

        # Also verify no orphaned details remain for those header IDs
        cur.execute(
            f"SELECT COUNT(*) FROM T_MTODocDetails WHERE MTODoc_ID IN ({placeholders})",
            tuple(header_ids)
        )
        orphaned_details = cur.fetchone()[0]
        status = "[OK]  " if orphaned_details == 0 else "[FAIL]"
        print(f"  {status} T_MTODocDetails orphan check: {orphaned_details} rows remaining for deleted headers")
        if orphaned_details > 0:
            all_clean = False

    finally:
        conn_verify.close()

    print()
    if all_clean:
        print("[SUCCESS] All targeted rows deleted and verified gone.")
    else:
        print(
            "[WARNING] Some rows could not be verified as deleted. "
            "Check if the Access database is exclusively locked by another process."
        )
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(
        description="One-off cleanup script for leftover legacy/test rows in T_MTODocs.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python cleanup_legacy_tests.py            # Dry run (safe, no changes)
  python cleanup_legacy_tests.py --confirm  # Execute deletions
        """
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Actually execute the deletions (default is dry-run only)."
    )
    args = parser.parse_args()

    print("=" * 70)
    print("LEGACY TEST ROW CLEANUP -- Access Hub")
    print("=" * 70)
    print(f"Mode: {'LIVE EXECUTION' if args.confirm else 'DRY RUN (no changes will be made)'}")
    print()
    print("Targets:")
    for t in TARGETS:
        print(f"  * T_MTODocs WHERE {t['where']}")
    print()
    print("Excluded (will NOT be touched):")
    for note in EXCLUDE_NOTES:
        print(f"  * Notes = '{note}'")

    # Always open a preview connection to show what would be deleted
    conn_preview = get_connection()
    try:
        candidates = fetch_candidates(conn_preview)
    finally:
        conn_preview.close()

    print_preview(candidates)

    if not candidates:
        return

    if args.confirm:
        print("\n[CONFIRM] --confirm flag set. Proceeding with deletions...")
        execute_deletions(candidates)
    else:
        print(
            "\n[DRY RUN] No changes made. "
            "Re-run with --confirm to execute the deletions shown above."
        )


if __name__ == "__main__":
    main()
