"""
test_batch_isolation.py
------------------------
Batch Failure Isolation Test Suite for MS Access Shared Connection.

Tests the shared Access connection lifecycle in sync_all_pending():
Proves that when a transaction in a batch fails during the write phase (or resolver phase)
and triggers a rollback, the shared connection remains healthy and valid for all subsequent
transactions in the batch.

Scenarios tested:
  1. Mid-batch failure:   Transaction #5 fails in a batch of 10 (#1-4, #6-10 must succeed).
  2. First-in-batch fail: Transaction #1 fails in a batch of 10 (#2-10 must succeed).
  3. Last-in-batch fail:  Transaction #10 fails in a batch of 10 (#1-9 must succeed).

Verification per transaction:
  - Valid transactions:   synced=1 in SQLite, 1 header + exact detail rows exist in Access.
  - Corrupt transactions: synced=0 in SQLite, exactly 0 header and 0 detail rows in Access.
  - Connection reuse:     Proves the transaction immediately following a failure commits cleanly.

All test rows use the 'ISOLATION_TEST_' marker for clean identification and cleanup.

Usage:
  python test_batch_isolation.py              # run full test suite
  python test_batch_isolation.py --cleanup    # remove all test rows and exit
"""

import pytest
pytestmark = [pytest.mark.access, pytest.mark.slow]

import sys
import time
import json
import argparse
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple

from database import get_db_connection, init_db
from access_bridge_test import get_connection
from sync_runner import sync_all_pending
from sync_writer import (
    delete_mto_transaction,
    delete_purchasing_transaction,
    delete_inventory_transaction,
)

SEP70 = "=" * 70
SEP60 = "-" * 60


def queue_test_transaction(ttype: str, payload: dict, employee_name: str) -> int:
    """Inserts a pending transaction directly into SQLite queue."""
    conn = get_db_connection()
    try:
        with conn:
            cur = conn.execute(
                """
                INSERT INTO pending_transactions (transaction_type, payload, employee_name, created_at, synced)
                VALUES (?, ?, ?, ?, 0)
                """,
                (ttype, json.dumps(payload), employee_name, datetime.now(timezone.utc).isoformat())
            )
            return cur.lastrowid
    finally:
        conn.close()


def get_sqlite_row(queue_id: int) -> Optional[dict]:
    """Fetches a single queue row from SQLite by ID."""
    conn = get_db_connection()
    try:
        cur = conn.execute("SELECT * FROM pending_transactions WHERE id = ?", (queue_id,))
        return cur.fetchone()
    finally:
        conn.close()


def run_cleanup(verbose: bool = True) -> Tuple[int, int]:
    """
    Removes all rows created by this isolation test suite from SQLite and Access tables.
    Returns (sqlite_deleted_count, access_deleted_count).
    """
    if verbose:
        print(f"\n{SEP60}")
        print("CLEANUP: REMOVING ALL ISOLATION_TEST_ ARTIFACTS")
        print(SEP60)

    # 1. Clean SQLite
    sqlite_conn = get_db_connection()
    sqlite_deleted = 0
    try:
        with sqlite_conn:
            cur = sqlite_conn.execute(
                """
                DELETE FROM pending_transactions
                WHERE payload LIKE '%ISOLATION_TEST_%'
                   OR employee_name LIKE '%ISOLATION_TEST_%'
                """
            )
            sqlite_deleted = cur.rowcount if cur.rowcount >= 0 else 0
    finally:
        sqlite_conn.close()

    # 2. Clean Access tables
    access_deleted = 0

    def _exec_delete(sql: str, params=()) -> int:
        _conn = get_connection()
        try:
            _cur = _conn.cursor()
            _cur.execute(sql, params)
            rc = _cur.rowcount
            return rc if rc >= 0 else 0
        finally:
            _conn.close()

    try:
        # Details first (FK constraint safety)
        d_cnt = _exec_delete("DELETE FROM T_MTODocDetails WHERE Notes LIKE '%ISOLATION_TEST_%'")
        h_cnt = _exec_delete("DELETE FROM T_MTODocs WHERE Notes LIKE '%ISOLATION_TEST_%'")
        access_deleted = d_cnt + h_cnt
    except Exception as e:
        print(f"  [WARN] Access cleanup error: {e}", file=sys.stderr)

    # 3. Verification: ensure 0 remain
    rem_sqlite = 0
    s_conn = get_db_connection()
    try:
        cur = s_conn.execute("SELECT COUNT(*) FROM pending_transactions WHERE payload LIKE '%ISOLATION_TEST_%'")
        rem_sqlite = cur.fetchone()[0]
    finally:
        s_conn.close()

    rem_mto_h = 0
    rem_mto_d = 0
    a_conn = get_connection()
    try:
        acur = a_conn.cursor()
        acur.execute("SELECT COUNT(*) FROM T_MTODocs WHERE Notes LIKE '%ISOLATION_TEST_%'")
        rem_mto_h = acur.fetchone()[0]
        acur.execute("SELECT COUNT(*) FROM T_MTODocDetails WHERE Notes LIKE '%ISOLATION_TEST_%'")
        rem_mto_d = acur.fetchone()[0]
    finally:
        a_conn.close()

    if verbose:
        print(f"  SQLite deleted: {sqlite_deleted}  (Remaining: {rem_sqlite})")
        print(f"  Access deleted: ~{access_deleted}  (Remaining Headers: {rem_mto_h}, Details: {rem_mto_d})")
        assert rem_sqlite == 0, f"CLEANUP FAILED: {rem_sqlite} ISOLATION_TEST_ rows remain in SQLite"
        assert rem_mto_h == 0, f"CLEANUP FAILED: {rem_mto_h} ISOLATION_TEST_ headers remain in T_MTODocs"
        assert rem_mto_d == 0, f"CLEANUP FAILED: {rem_mto_d} ISOLATION_TEST_ details remain in T_MTODocDetails"
        print("[OK] Cleanup verified: zero ISOLATION_TEST_ rows remain in any database.")
        print(f"{SEP60}\n")

    return sqlite_deleted, access_deleted


def verify_access_mto(notes_marker: str) -> Dict[str, Any]:
    """
    Directly queries MS Access to verify whether an MTO document and its details exist.
    Returns:
      {
        "header_count": int,
        "header_id": Optional[int],
        "detail_count": int,
        "detail_ids": List[int],
        "doc_status": Optional[str],
      }
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT ID, Doc_Status FROM T_MTODocs WHERE Notes = ?", (notes_marker,))
        header_rows = cur.fetchall()

        if not header_rows:
            # Also check if any orphaned details exist with this note
            cur.execute("SELECT ID FROM T_MTODocDetails WHERE Notes = ?", (notes_marker,))
            orphaned_details = cur.fetchall()
            return {
                "header_count": 0,
                "header_id": None,
                "detail_count": len(orphaned_details),
                "detail_ids": [r[0] for r in orphaned_details],
                "doc_status": None,
            }

        header_id = int(header_rows[0][0])
        doc_status = str(header_rows[0][1])

        cur.execute("SELECT ID FROM T_MTODocDetails WHERE MTODoc_ID = ?", (header_id,))
        detail_rows = cur.fetchall()
        detail_ids = [int(r[0]) for r in detail_rows]

        return {
            "header_count": len(header_rows),
            "header_id": header_id,
            "detail_count": len(detail_rows),
            "detail_ids": detail_ids,
            "doc_status": doc_status,
        }
    finally:
        conn.close()


def run_isolation_scenario(run_title: str, fail_pos: int, total_txns: int = 10) -> Dict[str, Any]:
    """
    Executes a single isolation scenario:
      - Queues `total_txns` MTO transactions in SQLite.
      - Corrupts transaction at `fail_pos` (1-indexed) to trigger a write-phase INSERT failure.
      - Calls sync_all_pending() using the production shared-connection pipeline.
      - Queries SQLite and Access to verify every transaction strictly.
    """
    timestamp = int(time.time() * 1000)
    run_tag = f"RUN_POS{fail_pos}_{timestamp}"

    print(f"\n{SEP70}")
    print(f"SCENARIO: {run_title.upper()} (Failure at Position #{fail_pos} of {total_txns})")
    print(SEP70)
    print("Failure Mode Tested:")
    print("  [WRITE-PHASE INSERT FAILURE & ROLLBACK]")
    print("  All resolvers (employee, project, part) resolve successfully.")
    print("  Header inserts into T_MTODocs, but detail INSERT triggers an ODBC SQL error (integer overflow).")
    print("  The writer rolls back both header and details, leaving 0 Access rows.")
    print("  Testing that the shared connection remains clean and operational for subsequent transactions.\n")

    queue_entries: List[Dict[str, Any]] = []

    # 1. Queue all 10 transactions
    for i in range(1, total_txns + 1):
        note_str = f"ISOLATION_TEST_{run_tag}_TXN_{i}"

        if i == fail_pos:
            # Corrupted payload: resolves cleanly but fails during detail INSERT
            payload = {
                "employee": "Sunil",
                "project": "1",
                "items": [
                    {"part": "CBF-101GL-DB", "qty": 1, "item_no": 1},
                    # 999999999999999999 overflows 4-byte Access INTEGER column
                    {"part": "CBF-101GR-BL", "qty": 999999999999999999, "item_no": 999999999999999999}
                ],
                "notes": note_str,
            }
            qid = queue_test_transaction("mto", payload, "Sunil")
            queue_entries.append({"pos": i, "qid": qid, "note": note_str, "should_succeed": False})
            print(f"  Queueing Txn #{i} [FAIL CANDIDATE (Corrupted Detail)]: QID #{qid}")
        else:
            # Valid payload: 2 items, standard qty
            payload = {
                "employee": "Sunil",
                "project": "1",
                "items": [
                    {"part": "CBF-101GL-DB", "qty": 2, "item_no": 1},
                    {"part": "CBF-101GR-BL", "qty": 3, "item_no": 2}
                ],
                "notes": note_str,
            }
            qid = queue_test_transaction("mto", payload, "Sunil")
            queue_entries.append({"pos": i, "qid": qid, "note": note_str, "should_succeed": True})
            print(f"  Queueing Txn #{i} [VALID]:                           QID #{qid}")

    # 2. Run sync_all_pending() — production shared batch pipeline
    print(f"\n  --> Invoking sync_all_pending() across batch of {total_txns}...")
    t0 = time.perf_counter()
    batch_summary = sync_all_pending()
    elapsed_ms = (time.perf_counter() - t0) * 1000
    print(f"  --> sync_all_pending() completed in {elapsed_ms:.1f}ms.")

    # 3. Explicit Verification of Every Transaction
    print(f"\n  Verifying all {total_txns} transactions against SQLite and MS Access:")
    print(f"  {'Pos':<5} {'QID':<7} {'Expected':<12} {'SQLite synced':<15} {'Access Header':<15} {'Access Details':<15} {'Verdict'}")
    print(f"  {'-'*4} {'-'*6} {'-'*11} {'-'*14} {'-'*14} {'-'*14} {'-'*7}")

    scenario_passed = True
    failure_reasons = []

    for entry in queue_entries:
        pos = entry["pos"]
        qid = entry["qid"]
        note = entry["note"]
        should_succeed = entry["should_succeed"]

        # A. Check SQLite
        row = get_sqlite_row(qid)
        assert row is not None, f"Queue ID #{qid} missing from SQLite"
        synced_flag = row["synced"]
        synced_at = row["synced_at"]

        # B. Check Access
        acc_info = verify_access_mto(note)
        h_cnt = acc_info["header_count"]
        h_id = acc_info["header_id"]
        d_cnt = acc_info["detail_count"]

        # Evaluate correctness
        txn_ok = True
        err_msg = []

        if should_succeed:
            if synced_flag != 1:
                txn_ok = False
                err_msg.append(f"SQLite synced={synced_flag} (expected 1)")
            if synced_at is None:
                txn_ok = False
                err_msg.append("SQLite synced_at is None")
            if h_cnt != 1:
                txn_ok = False
                err_msg.append(f"Access header count={h_cnt} (expected 1)")
            if d_cnt != 2:
                txn_ok = False
                err_msg.append(f"Access detail count={d_cnt} (expected 2)")
        else:
            # Corrupted transaction must fail completely
            if synced_flag != 0:
                txn_ok = False
                err_msg.append(f"SQLite synced={synced_flag} (expected 0 - row was improperly marked synced)")
            if h_cnt != 0:
                txn_ok = False
                err_msg.append(f"Access header count={h_cnt} (expected 0 - header was NOT rolled back!)")
            if d_cnt != 0:
                txn_ok = False
                err_msg.append(f"Access detail count={d_cnt} (expected 0 - orphaned detail rows exist!)")

        if not txn_ok:
            scenario_passed = False
            failure_reasons.append(f"Txn #{pos} (QID #{qid}): {', '.join(err_msg)}")

        expected_str = "SUCCESS" if should_succeed else "FAIL (ABORT)"
        sqlite_str = f"synced={synced_flag}"
        header_str = f"ID={h_id}" if h_cnt == 1 else f"count={h_cnt}"
        detail_str = f"{d_cnt} row(s)"
        verdict_str = "[PASS]" if txn_ok else "[FAIL]"

        print(f"  #{pos:<4} #{qid:<6} {expected_str:<12} {sqlite_str:<15} {header_str:<15} {detail_str:<15} {verdict_str}")

    # 4. Prove Connection Validity After Failure
    if fail_pos < total_txns:
        next_pos = fail_pos + 1
        next_entry = queue_entries[next_pos - 1]
        next_acc = verify_access_mto(next_entry["note"])
        if next_acc["header_count"] == 1 and next_acc["detail_count"] == 2:
            print(f"\n  [OK] PROOF OF CONNECTION HEALTH: Txn #{next_pos} immediately following failed Txn #{fail_pos} "
                  f"committed successfully on the shared connection (Doc ID: {next_acc['header_id']}).")
        else:
            scenario_passed = False
            failure_reasons.append(f"Shared connection corrupted: Txn #{next_pos} failed after Txn #{fail_pos}")
            print(f"\n  [CRITICAL FAILURE] Shared connection was left unusable after Txn #{fail_pos} failed!")

    # 5. Clean up this scenario's test rows
    run_cleanup(verbose=False)

    verdict_text = "PASS" if scenario_passed else "FAIL"
    print(f"\nSCENARIO VERDICT: {verdict_text}")
    if not scenario_passed:
        for r in failure_reasons:
            print(f"  [ERROR] {r}", file=sys.stderr)

    return {
        "scenario": run_title,
        "fail_position": fail_pos,
        "total_txns": total_txns,
        "passed": scenario_passed,
        "failures": failure_reasons,
        "elapsed_ms": elapsed_ms,
    }


def main():
    parser = argparse.ArgumentParser(
        description="Batch Failure Isolation Test Suite for MS Access Shared Connection"
    )
    parser.add_argument(
        "--cleanup",
        action="store_true",
        help="Delete all ISOLATION_TEST_ test artifacts from SQLite and MS Access and exit"
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable verbose output"
    )

    args = parser.parse_args()

    init_db()

    if args.cleanup:
        run_cleanup(verbose=True)
        return

    print(SEP70)
    print("STARTING BATCH FAILURE ISOLATION TEST SUITE")
    print(SEP70)
    print("Testing failure isolation on shared Access connection across 3 scenarios:")
    print("  1. Mid-batch failure    (Txn #5 fails,  #1-4 and #6-10 succeed)")
    print("  2. First-in-batch fail  (Txn #1 fails,  #2-10 succeed)")
    print("  3. Last-in-batch fail   (Txn #10 fails, #1-9 succeed)")
    print(SEP70)

    # Initial cleanup to start with pristine state
    run_cleanup(verbose=False)

    results = []

    try:
        # Scenario 1: Mid-batch failure (position 5 of 10)
        res1 = run_isolation_scenario("Mid-Batch Failure Isolation", fail_pos=5, total_txns=10)
        results.append(res1)

        # Scenario 2: First-in-batch failure (position 1 of 10)
        res2 = run_isolation_scenario("First-in-Batch Failure Isolation", fail_pos=1, total_txns=10)
        results.append(res2)

        # Scenario 3: Last-in-batch failure (position 10 of 10)
        res3 = run_isolation_scenario("Last-in-Batch Failure Isolation", fail_pos=10, total_txns=10)
        results.append(res3)

    finally:
        # Final cleanup
        run_cleanup(verbose=True)

    # Executive Summary Report
    print(f"\n{SEP70}")
    print("BATCH FAILURE ISOLATION — EXECUTIVE SUMMARY")
    print(SEP70)
    all_passed = True

    for idx, r in enumerate(results, 1):
        status = "PASS" if r["passed"] else "FAIL"
        if not r["passed"]:
            all_passed = False
        print(f"  Run #{idx} ({r['scenario']}):".ljust(50) + f"[{status}] ({r['elapsed_ms']:.1f}ms)")
        if r["failures"]:
            for f in r["failures"]:
                print(f"      - {f}")

    print(f"{SEP70}")
    overall_verdict = "PASS" if all_passed else "FAIL"
    print(f"OVERALL VERDICT: [{overall_verdict}]")
    print(SEP70)

    if not all_passed:
        sys.exit(1)


if __name__ == "__main__":
    main()
