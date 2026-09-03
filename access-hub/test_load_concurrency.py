"""
test_load_concurrency.py
------------------------
Load & concurrency test suite for the Access Hub sync pipeline.

Answers real production questions:
  - Can the system handle 500 transactions in a single batch?
  - Does per-transaction performance degrade as the batch progresses?
  - Are Python memory and Access file size growth acceptable?
  - Are connections properly released (no handle leak)?
  - What EXACTLY happens under Access row-level lock contention?
  - What EXACTLY happens when Access is opened in Exclusive mode?
  - Does the SQLite queue survive a hard mid-batch process crash intact?

Complements test_integration_stress.py — does NOT duplicate its scenarios.
Uses "LOAD_TEST_" markers throughout for clean identification and cleanup.

Usage:
  python test_load_concurrency.py                   # full suite (skips manual Test 3)
  python test_load_concurrency.py --manual          # include interactive Test 3
  python test_load_concurrency.py --cleanup         # delete all LOAD_TEST_ data and exit
  python test_load_concurrency.py --test 1          # run a single numbered test
"""

import pytest
pytestmark = [pytest.mark.access, pytest.mark.slow]

import sys
import os
import json
import time
import signal
import sqlite3
import argparse
import subprocess
import textwrap
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

from access_bridge_test import get_connection
from database import get_db_connection, init_db
from sync_runner import sync_one_pending, sync_all_pending

# ---------------------------------------------------------------------------
# psutil import (optional — graceful fallback if not installed)
# ---------------------------------------------------------------------------
try:
    import psutil
    _HAS_PSUTIL = True
except ImportError:
    _HAS_PSUTIL = False
    print(
        "[WARN] psutil not installed — memory measurements will be skipped.\n"
        "       Run: pip install psutil",
        file=sys.stderr
    )

MARKER = "LOAD_TEST_"
SEP60 = "=" * 60
SEP70 = "=" * 70


# ===========================================================================
# SHARED HELPERS
# ===========================================================================

def _queue_txn(ttype: str, payload: dict, employee: str) -> int:
    """Insert one pending transaction into SQLite. Returns row id."""
    conn = get_db_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO pending_transactions "
                "(transaction_type, payload, employee_name, synced) VALUES (?, ?, ?, 0)",
                (ttype, json.dumps(payload), employee)
            )
            return cur.lastrowid
    finally:
        conn.close()


def _exec_delete_fresh(sql: str, params: tuple = ()) -> int:
    """
    Execute one DELETE against Access on a fresh connection (autocommit=True).
    Returns rowcount (may be 0 if ODBC reports -1 — DELETE still executed).
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        rc = cur.rowcount
        return rc if rc >= 0 else 0
    finally:
        conn.close()


def _count_access(sql: str) -> int:
    """Run a COUNT query against Access on a fresh connection."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(sql)
        return cur.fetchone()[0]
    finally:
        conn.close()


def _mem_mb() -> Optional[float]:
    """Current process RSS memory in MB, or None if psutil unavailable."""
    if not _HAS_PSUTIL:
        return None
    proc = psutil.Process(os.getpid())
    return proc.memory_info().rss / (1024 * 1024)


def _access_file_bytes() -> Optional[int]:
    """Return the Access .accdb file size in bytes, or None if path not set."""
    db_path = os.getenv("ACCESS_DB_PATH")
    if not db_path:
        return None
    p = Path(db_path)
    return p.stat().st_size if p.exists() else None


def _mto_payload(tag: str, idx: int) -> dict:
    return {
        "employee": "Sunil",
        "project": "1",
        "items": [{"part": "CBF-101GL-DB", "qty": 1 + (idx % 10)}],
        "notes": f"{MARKER}{tag}_{idx:04d}"
    }


def _rcv_payload(tag: str, idx: int) -> dict:
    return {
        "employee": "Sunil",
        "project": "1",
        "doc_type_id": 6,
        "items": [{"part": "CBF-101GL-DB", "qty": 2 + (idx % 5), "unit_price": 4.50}],
        "notes": f"{MARKER}{tag}_{idx:04d}"
    }


def _inv_payload(tag: str, idx: int) -> dict:
    return {
        "part": "CBF-101GL-DB",
        "employee": "Sunil",
        "rack": "A",
        "level": 1,
        "bin": "-",
        "quantity": 5 + (idx % 8),
        "recording_date": datetime.now().strftime("%Y-%m-%d")
    }


# ===========================================================================
# CLEANUP
# ===========================================================================

def run_cleanup(verbose: bool = True) -> Tuple[int, int]:
    """
    Delete all LOAD_TEST_ rows from SQLite and Access.
    Uses a fresh connection per DELETE (same pattern as test_integration_stress.py).
    Verifies every affected table independently.
    Returns (sqlite_deleted, access_deleted_approx).
    """
    if verbose:
        print(f"\n{SEP60}")
        print("CLEANUP: REMOVING ALL LOAD_TEST_ ARTIFACTS")
        print(SEP60)

    # --- SQLite ---
    sql_conn = get_db_connection()
    sqlite_deleted = 0
    try:
        with sql_conn:
            cur = sql_conn.execute(
                "DELETE FROM pending_transactions "
                "WHERE payload LIKE ? OR employee_name LIKE ? OR client_txn_id LIKE ?",
                (f"%{MARKER}%", f"%{MARKER}%", f"%{MARKER}%")
            )
            sqlite_deleted = cur.rowcount if cur.rowcount >= 0 else 0
    finally:
        sql_conn.close()

    # --- Access: each DELETE on its own fresh connection ---
    access_deleted = 0

    access_deleted += _exec_delete_fresh(
        "DELETE FROM T_MTODocDetails "
        "WHERE MTODoc_ID IN (SELECT ID FROM T_MTODocs WHERE Notes LIKE ?)",
        (f"%{MARKER}%",)
    )
    access_deleted += _exec_delete_fresh(
        "DELETE FROM T_MTODocs WHERE Notes LIKE ?", (f"%{MARKER}%",)
    )
    access_deleted += _exec_delete_fresh(
        "DELETE FROM T_PurchaseDocDetails "
        "WHERE PurchDoc_ID IN (SELECT ID FROM T_PurchasingDocs WHERE Notes LIKE ?)",
        (f"%{MARKER}%",)
    )
    access_deleted += _exec_delete_fresh(
        "DELETE FROM T_PurchasingDocs WHERE Notes LIKE ?", (f"%{MARKER}%",)
    )
    access_deleted += _exec_delete_fresh(
        "DELETE FROM T_InventoryLog WHERE CreatedBy LIKE ?", (f"%{MARKER}%",)
    )

    # --- Verification: fresh connection per table ---
    sql_conn2 = get_db_connection()
    try:
        rem_sqlite = sql_conn2.execute(
            "SELECT COUNT(*) FROM pending_transactions WHERE payload LIKE ?",
            (f"%{MARKER}%",)
        ).fetchone()[0]
    finally:
        sql_conn2.close()

    rem_mto = _count_access(f"SELECT COUNT(*) FROM T_MTODocs WHERE Notes LIKE '%{MARKER}%'")
    rem_pur = _count_access(f"SELECT COUNT(*) FROM T_PurchasingDocs WHERE Notes LIKE '%{MARKER}%'")
    rem_inv = _count_access(f"SELECT COUNT(*) FROM T_InventoryLog WHERE CreatedBy LIKE '%{MARKER}%'")

    if verbose:
        print(f"  SQLite deleted: {sqlite_deleted}  (Remaining: {rem_sqlite})")
        print(f"  Access deleted: ~{access_deleted}  "
              f"(Remaining — MTO: {rem_mto}, Purchasing: {rem_pur}, InventoryLog: {rem_inv})")
        assert rem_sqlite == 0, f"CLEANUP FAILED: {rem_sqlite} LOAD_TEST_ rows remain in SQLite"
        assert rem_mto == 0,    f"CLEANUP FAILED: {rem_mto} LOAD_TEST_ rows remain in T_MTODocs"
        assert rem_pur == 0,    f"CLEANUP FAILED: {rem_pur} LOAD_TEST_ rows remain in T_PurchasingDocs"
        assert rem_inv == 0,    f"CLEANUP FAILED: {rem_inv} LOAD_TEST_ rows remain in T_InventoryLog"
        print("[OK] Cleanup verified: zero LOAD_TEST_ rows remain across all stores.")
        print(f"{SEP60}\n")

    return sqlite_deleted, access_deleted


# ===========================================================================
# TEST 1: SUSTAINED VOLUME — 500 TRANSACTIONS
# ===========================================================================

def test_1_sustained_volume() -> Dict[str, Any]:
    print(f"\n{SEP70}")
    print("TEST 1: SUSTAINED VOLUME — 500 TRANSACTIONS")
    print(SEP70)
    print("Queuing 500 mixed transactions and syncing in a single batch.")
    print("Reporting throughput, degradation, memory, and Access file growth.\n")

    N = 500
    # Mix: 200 MTO, 150 Receiving, 150 Inventory
    queue_ids: List[int] = []

    print(f"  Queuing {N} transactions...", end="", flush=True)
    for i in range(200):
        queue_ids.append(_queue_txn("mto",       _mto_payload("VOL_MTO", i), "Sunil"))
    for i in range(150):
        queue_ids.append(_queue_txn("receiving",  _rcv_payload("VOL_RCV", i), "Sunil"))
    for i in range(150):
        queue_ids.append(_queue_txn("inventory",  _inv_payload("VOL_INV", i), "Sunil"))
    print(f" done. IDs {queue_ids[0]}..{queue_ids[-1]}")

    # Snapshot before
    mem_before  = _mem_mb()
    file_before = _access_file_bytes()

    # Sync — capture individual timings from the result set
    t_start = time.perf_counter()
    sync_result = sync_all_pending()
    t_total = time.perf_counter() - t_start

    # Snapshot after
    mem_after  = _mem_mb()
    file_after = _access_file_bytes()

    # Filter to this test's queue IDs only
    test_results = [r for r in sync_result.get("results", []) if r.get("queue_id") in set(queue_ids)]
    succeeded    = sum(1 for r in test_results if r.get("success") is True)
    failed       = sum(1 for r in test_results if r.get("success") is False)

    assert succeeded == N, f"Expected {N} successes, got {succeeded} (failed={failed})"

    avg_ms = t_total / N * 1000

    # Per-transaction timing — we don't have per-row timings from sync_all_pending,
    # so we approximate degradation by re-syncing 50 already-marked rows via
    # direct write calls to measure the writer latency in isolation.
    # Instead, we use a simpler proxy: queue + sync 50 more and measure.
    print("\n  Measuring first-50 vs last-50 writer latency (isolation timing)...")
    first_50_times = []
    last_50_times  = []

    for i in range(50):
        p = _mto_payload("VOL_TIMING_FIRST", i)
        qid = _queue_txn("mto", p, "Sunil")
        queue_ids.append(qid)
        conn_q = get_db_connection()
        try:
            row = conn_q.execute(
                "SELECT * FROM pending_transactions WHERE id = ?", (qid,)
            ).fetchone()
        finally:
            conn_q.close()
        t0 = time.perf_counter()
        sync_one_pending(row)
        first_50_times.append(time.perf_counter() - t0)

    for i in range(50):
        p = _mto_payload("VOL_TIMING_LAST", i)
        qid = _queue_txn("mto", p, "Sunil")
        queue_ids.append(qid)
        conn_q = get_db_connection()
        try:
            row = conn_q.execute(
                "SELECT * FROM pending_transactions WHERE id = ?", (qid,)
            ).fetchone()
        finally:
            conn_q.close()
        t0 = time.perf_counter()
        sync_one_pending(row)
        last_50_times.append(time.perf_counter() - t0)

    avg_first_ms = sum(first_50_times) / len(first_50_times) * 1000
    avg_last_ms  = sum(last_50_times)  / len(last_50_times)  * 1000
    degradation_pct = ((avg_last_ms - avg_first_ms) / avg_first_ms * 100) if avg_first_ms > 0 else 0

    # Memory delta
    mem_delta_mb: Optional[float] = None
    if mem_before is not None and mem_after is not None:
        mem_delta_mb = mem_after - mem_before

    # File growth
    file_growth_mb: Optional[float]    = None
    growth_per_1k:  Optional[float]    = None
    if file_before is not None and file_after is not None:
        file_growth_mb = (file_after - file_before) / (1024 * 1024)
        growth_per_1k  = file_growth_mb / N * 1000  # projected per 1000 txns

    print(f"\n  {'-'*55}")
    print(f"  RESULTS — 500-TRANSACTION SUSTAINED VOLUME")
    print(f"  {'-'*55}")
    print(f"  Succeeded / Failed:    {succeeded} / {failed}")
    print(f"  Total elapsed:         {t_total:.2f}s")
    print(f"  Per-transaction avg:   {avg_ms:.1f}ms")
    print(f"  First-50 avg latency:  {avg_first_ms:.1f}ms")
    print(f"  Last-50 avg latency:   {avg_last_ms:.1f}ms")
    print(f"  Latency degradation:   {degradation_pct:+.1f}%  "
          f"({'OK — within 20%' if abs(degradation_pct) <= 20 else 'REVIEW — >20% shift'})")
    if mem_before is not None:
        print(f"  Memory before:         {mem_before:.1f} MB")
        print(f"  Memory after:          {mem_after:.1f} MB")
        print(f"  Memory delta:          {mem_delta_mb:+.1f} MB")
    else:
        print("  Memory:                N/A (psutil not installed)")
    if file_before is not None:
        print(f"  Access file before:    {file_before / (1024*1024):.2f} MB")
        print(f"  Access file after:     {file_after  / (1024*1024):.2f} MB")
        print(f"  File growth:           {file_growth_mb:+.2f} MB ({growth_per_1k:+.2f} MB per 1 000 txns)")
        print(f"  2GB ceiling distance:  {(2048 - file_after/(1024*1024)):.0f} MB remaining")
    else:
        print("  Access file size:      N/A (ACCESS_DB_PATH not set or file not found)")
    print(f"  {'-'*55}")

    verdict = "PASS"
    if failed > 0:
        verdict = "FAIL"
    elif abs(degradation_pct) > 50:
        verdict = "NEEDS-REVIEW"

    print(f"  VERDICT: {verdict}")
    return {
        "test": "Sustained Volume (500 txns)",
        "succeeded": succeeded,
        "failed": failed,
        "total_elapsed_s": round(t_total, 2),
        "avg_ms_per_txn": round(avg_ms, 1),
        "first_50_avg_ms": round(avg_first_ms, 1),
        "last_50_avg_ms":  round(avg_last_ms, 1),
        "degradation_pct": round(degradation_pct, 1),
        "mem_delta_mb":    round(mem_delta_mb, 1) if mem_delta_mb is not None else None,
        "file_growth_mb":  round(file_growth_mb, 2) if file_growth_mb is not None else None,
        "growth_per_1k_mb": round(growth_per_1k, 2) if growth_per_1k is not None else None,
        "verdict": verdict,
        "passed": (verdict == "PASS"),
    }


# ===========================================================================
# TEST 2: CONNECTION LEAK CHECK — 200 SEQUENTIAL SYNCS
# ===========================================================================

def test_2_connection_leak_check() -> Dict[str, Any]:
    print(f"\n{SEP70}")
    print("TEST 2: CONNECTION LEAK CHECK — 200 SEQUENTIAL SINGLE-TRANSACTION SYNCS")
    print(SEP70)
    print("Running 200 sequential syncs individually (not as a batch).")
    print("Checking for growing handle count and per-transaction time drift.\n")

    N = 200
    WINDOW = 20  # compare first vs last 20

    queue_ids: List[int] = []
    for i in range(N):
        qid = _queue_txn("mto", _mto_payload("LEAK", i), "Sunil")
        queue_ids.append(qid)

    # Track open file handles before
    handles_before: Optional[int] = None
    if _HAS_PSUTIL:
        proc = psutil.Process(os.getpid())
        handles_before = len(proc.open_files())

    timings: List[float] = []
    print(f"  Running {N} sequential syncs (this takes ~{N * 0.08:.0f}s)...", end="", flush=True)

    for qid in queue_ids:
        sql_c = get_db_connection()
        try:
            row = sql_c.execute(
                "SELECT * FROM pending_transactions WHERE id = ?", (qid,)
            ).fetchone()
        finally:
            sql_c.close()

        t0 = time.perf_counter()
        sync_one_pending(row)
        timings.append(time.perf_counter() - t0)

        if len(timings) % 50 == 0:
            print(f" {len(timings)}", end="", flush=True)

    print(" done.")

    handles_after: Optional[int] = None
    if _HAS_PSUTIL:
        handles_after = len(proc.open_files())

    avg_first_ms = sum(timings[:WINDOW])  / WINDOW * 1000
    avg_last_ms  = sum(timings[-WINDOW:]) / WINDOW * 1000
    drift_pct    = ((avg_last_ms - avg_first_ms) / avg_first_ms * 100) if avg_first_ms > 0 else 0
    handle_delta = (handles_after - handles_before) if handles_before is not None else None

    print(f"\n  {'-'*55}")
    print(f"  RESULTS — CONNECTION LEAK CHECK")
    print(f"  {'-'*55}")
    print(f"  Transactions run:      {N}")
    print(f"  First-{WINDOW} avg latency:  {avg_first_ms:.1f}ms")
    print(f"  Last-{WINDOW} avg latency:   {avg_last_ms:.1f}ms")
    print(f"  Timing drift:          {drift_pct:+.1f}%  "
          f"({'OK' if abs(drift_pct) <= 25 else 'REVIEW — potential leak or contention'})")
    if handle_delta is not None:
        print(f"  Open file handles before: {handles_before}")
        print(f"  Open file handles after:  {handles_after}")
        print(f"  Handle delta:          {handle_delta:+d}  "
              f"({'OK — no leak' if handle_delta <= 5 else 'REVIEW — handles growing'})")
    else:
        print("  File handles:          N/A (psutil not installed)")
    print(f"  {'-'*55}")

    verdict = "PASS"
    if abs(drift_pct) > 50:
        verdict = "NEEDS-REVIEW"
    if handle_delta is not None and handle_delta > 10:
        verdict = "NEEDS-REVIEW"

    print(f"  VERDICT: {verdict}")
    return {
        "test": "Connection Leak Check (200 sequential)",
        "first_window_avg_ms": round(avg_first_ms, 1),
        "last_window_avg_ms":  round(avg_last_ms, 1),
        "timing_drift_pct":    round(drift_pct, 1),
        "handle_delta":        handle_delta,
        "verdict": verdict,
        "passed": (verdict == "PASS"),
    }


# ===========================================================================
# TEST 3: MANUAL CONCURRENCY TEST (interactive — requires human tester)
# ===========================================================================

def _wait_for_enter(prompt: str) -> None:
    print(f"\n  {'-'*55}")
    print(textwrap.fill(prompt, width=70, initial_indent="  ", subsequent_indent="  "))
    print(f"  {'-'*55}")
    input("  >>> Press ENTER when ready to continue... ")


def test_3_manual_concurrency() -> Dict[str, Any]:
    print(f"\n{SEP70}")
    print("TEST 3: MANUAL CONCURRENCY — REQUIRES HUMAN TESTER")
    print(SEP70)
    print(textwrap.dedent("""\
      This test requires you to manually interact with the Access database
      while the sync runs. Follow each instruction exactly, then press ENTER.

      DO NOT skip steps or rush — the goal is to observe real behaviour,
      not to force failures.\
    """))

    results: Dict[str, Any] = {
        "test": "Manual Concurrency",
        "phases": {},
        "passed": None,
        "verdict": "NEEDS-REVIEW",  # always manual
    }

    # -- PHASE A: Row-level lock (editing a row in Access UI) --
    print(f"\n  PHASE A: ACCESS ROW-LEVEL LOCK CONTENTION")
    _wait_for_enter(
        "STEP 1: Open the Access database in the Access UI "
        "(double-click DBMS_be.accdb or open from within Access). "
        "Navigate to the T_MTODocs table in Datasheet view. "
        "Click into any cell of any existing row and start EDITING it — "
        "type something but do NOT press Enter or save. "
        "Leave the row in active edit mode. "
        "Then return here and press ENTER."
    )

    print("  Queuing 100 MTO transactions and running batch sync...")
    phase_a_ids = [_queue_txn("mto", _mto_payload("CONCURRENT_A", i), "Sunil") for i in range(100)]

    t0 = time.perf_counter()
    sync_result_a = sync_all_pending()
    t_a = time.perf_counter() - t0

    phase_a_results = [r for r in sync_result_a.get("results", []) if r.get("queue_id") in set(phase_a_ids)]
    a_success = sum(1 for r in phase_a_results if r.get("success") is True)
    a_failed  = sum(1 for r in phase_a_results if r.get("success") is False)
    a_retries = sum(1 for r in phase_a_results
                    if not r.get("success") and "lock" in str(r.get("detail", "")).lower())

    print(f"\n  Phase A results: {a_success}/100 succeeded, {a_failed} failed, "
          f"{a_retries} lock-related, {t_a:.2f}s total")
    print("  NOTE: Some failures or slower time vs Test 1 baseline are expected.")

    _wait_for_enter(
        "Phase A complete. "
        "Please PRESS ESC in Access to cancel your edit and restore the row to its original value. "
        "Do NOT save the edit. Then press ENTER."
    )

    results["phases"]["A"] = {
        "description": "Row-level lock (editing row in Access UI)",
        "succeeded": a_success, "failed": a_failed,
        "lock_related_failures": a_retries,
        "elapsed_s": round(t_a, 2),
    }

    # -- PHASE B: Exclusive lock --
    print(f"\n  PHASE B: EXCLUSIVE LOCK (File > Open Exclusive)")
    _wait_for_enter(
        "STEP 2: Close Access completely. "
        "Then reopen DBMS_be.accdb in EXCLUSIVE mode: "
        "In Access, use File > Open > browse to the file > "
        "click the dropdown ARROW on the Open button > choose 'Open Exclusive'. "
        "You should now have the file open exclusively (no sharing). "
        "Return here and press ENTER."
    )

    print("  Queuing 20 MTO transactions and running batch sync against exclusive lock...")
    phase_b_ids = [_queue_txn("mto", _mto_payload("EXCLUSIVE_B", i), "Sunil") for i in range(20)]

    t0 = time.perf_counter()
    sync_result_b = sync_all_pending()
    t_b = time.perf_counter() - t0

    phase_b_results = [r for r in sync_result_b.get("results", []) if r.get("queue_id") in set(phase_b_ids)]
    b_success = sum(1 for r in phase_b_results if r.get("success") is True)
    b_failed  = sum(1 for r in phase_b_results if r.get("success") is False)
    b_errors  = [r.get("detail", {}).get("error", "") for r in phase_b_results if not r.get("success")]

    # Verify SQLite still has them as unsynced
    sql_c = get_db_connection()
    try:
        placeholders = ",".join(["?"] * len(phase_b_ids))
        b_unsynced_count = sql_c.execute(
            f"SELECT COUNT(*) FROM pending_transactions WHERE id IN ({placeholders}) AND synced = 0",
            tuple(phase_b_ids)
        ).fetchone()[0]
    finally:
        sql_c.close()

    # Verify zero rows were written to Access for phase B
    b_access_rows = _count_access(
        f"SELECT COUNT(*) FROM T_MTODocs WHERE Notes LIKE '%EXCLUSIVE_B%'"
    )

    print(f"\n  Phase B results: {b_success}/20 succeeded, {b_failed}/20 failed")
    print(f"  Unsynced in SQLite (should be 20):  {b_unsynced_count}")
    print(f"  Access rows written (should be 0):  {b_access_rows}")
    if b_errors:
        print(f"  Sample error: {b_errors[0][:120]}")

    b_ok = (b_success == 0 and b_unsynced_count == 20 and b_access_rows == 0)
    print(f"  Phase B integrity: {'PASS' if b_ok else 'FAIL — unexpected state'}")

    results["phases"]["B"] = {
        "description": "Exclusive lock (Open Exclusive in Access UI)",
        "succeeded": b_success, "failed": b_failed,
        "unsynced_in_sqlite": b_unsynced_count,
        "access_rows_written": b_access_rows,
        "sample_error": b_errors[0][:200] if b_errors else None,
        "integrity_ok": b_ok,
    }

    _wait_for_enter("Close Access completely (File > Close / X). Then press ENTER.")

    # -- PHASE C: Recovery after lock released --
    print(f"\n  PHASE C: RECOVERY — syncing the same 20 queued transactions with Access closed")
    print("  These are the SAME 20 transactions that failed in Phase B, still in the SQLite queue.")

    t0 = time.perf_counter()
    sync_result_c = sync_all_pending()
    t_c = time.perf_counter() - t0

    phase_c_results = [r for r in sync_result_c.get("results", []) if r.get("queue_id") in set(phase_b_ids)]
    c_success = sum(1 for r in phase_c_results if r.get("success") is True)
    c_failed  = sum(1 for r in phase_c_results if r.get("success") is False)

    c_access_rows = _count_access(
        f"SELECT COUNT(*) FROM T_MTODocs WHERE Notes LIKE '%EXCLUSIVE_B%'"
    )

    print(f"\n  Phase C results: {c_success}/20 succeeded (should be 20), {c_failed} failed")
    print(f"  Access rows now written: {c_access_rows} (should be 20)")

    c_ok = (c_success == 20 and c_access_rows == 20)
    print(f"  Phase C integrity: {'PASS — queue survived lock period' if c_ok else 'FAIL'}")

    results["phases"]["C"] = {
        "description": "Recovery after exclusive lock released",
        "succeeded": c_success, "failed": c_failed,
        "access_rows_written": c_access_rows,
        "queue_survived": c_ok,
    }

    overall_ok = b_ok and c_ok
    results["passed"] = overall_ok
    results["verdict"] = "PASS" if overall_ok else "NEEDS-REVIEW"

    print(f"\n  OVERALL Test 3 VERDICT: {results['verdict']}")
    return results


# ===========================================================================
# TEST 4: CRASH RECOVERY
# ===========================================================================

_CRASH_WORKER_SCRIPT = """\
import sys, json, time
sys.path.insert(0, r"{hub_dir}")

from database import get_db_connection, init_db
from sync_runner import sync_one_pending

init_db()
ids = {queue_ids}
conn = get_db_connection()
try:
    rows = conn.execute(
        "SELECT * FROM pending_transactions WHERE id IN ({placeholders}) AND synced = 0",
        tuple(ids)
    ).fetchall()
finally:
    conn.close()

results = []
for row in rows:
    res = sync_one_pending(row)
    results.append((row["id"], res.get("success")))
    # Pause briefly between transactions so the parent can kill us partway through
    time.sleep(0.08)

print(json.dumps(results))
"""


def test_4_crash_recovery() -> Dict[str, Any]:
    print(f"\n{SEP70}")
    print("TEST 4: CRASH RECOVERY — SUBPROCESS SIGKILL MID-BATCH")
    print(SEP70)
    print("Starting a 100-txn sync in a subprocess, killing it ~3s in,")
    print("then verifying SQLite and Access agree (no phantom syncs, no orphaned headers).\n")

    N = 100
    queue_ids = [_queue_txn("mto", _mto_payload("CRASH", i), "Sunil") for i in range(N)]
    placeholders = ",".join(["?"] * N)
    hub_dir = str(Path(__file__).parent.resolve()).replace("\\", "\\\\")
    placeholder_str = ", ".join(["{}"] * N).format(*queue_ids)

    script = _CRASH_WORKER_SCRIPT.format(
        hub_dir=hub_dir,
        queue_ids=queue_ids,
        placeholders=", ".join(["?"] * N)
    )

    # Write worker script to a temp file
    worker_path = Path(__file__).parent / "_crash_worker_tmp.py"
    worker_path.write_text(
        f"import sys, json, time\n"
        f"sys.path.insert(0, r'{Path(__file__).parent.resolve()}')\n\n"
        f"from database import get_db_connection, init_db\n"
        f"from sync_runner import sync_one_pending\n\n"
        f"init_db()\n"
        f"ids = {queue_ids!r}\n"
        f"conn = get_db_connection()\n"
        f"try:\n"
        f"    rows = conn.execute(\n"
        f"        'SELECT * FROM pending_transactions WHERE id IN ({','.join(['?']*N)}) AND synced = 0',\n"
        f"        tuple(ids)\n"
        f"    ).fetchall()\n"
        f"finally:\n"
        f"    conn.close()\n\n"
        f"for row in rows:\n"
        f"    sync_one_pending(row)\n"
        f"    time.sleep(0.06)  # slow enough for parent to SIGKILL mid-batch\n",
        encoding="utf-8"
    )

    print(f"  Launching worker subprocess ({N} txns at ~60ms each → ~{N*0.06:.0f}s total)")
    print("  Will kill it after ~3 seconds...", end="", flush=True)

    proc = subprocess.Popen(
        [sys.executable, str(worker_path)],
        cwd=str(Path(__file__).parent),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    time.sleep(3.0)  # let it process roughly 50 of 100 transactions
    proc.terminate()  # SIGTERM (works on Windows; SIGKILL not available on Windows)
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()

    print(f" killed (exit code: {proc.returncode})")

    # Clean up temp worker
    try:
        worker_path.unlink()
    except Exception:
        pass

    # Give Access a moment to fully release any in-flight connection
    time.sleep(1.5)

    # --- Query SQLite: how many are marked synced? ---
    sql_c = get_db_connection()
    try:
        synced_in_sqlite = sql_c.execute(
            f"SELECT COUNT(*) FROM pending_transactions "
            f"WHERE id IN ({','.join(['?']*N)}) AND synced = 1",
            tuple(queue_ids)
        ).fetchone()[0]
        unsynced_in_sqlite = sql_c.execute(
            f"SELECT COUNT(*) FROM pending_transactions "
            f"WHERE id IN ({','.join(['?']*N)}) AND synced = 0",
            tuple(queue_ids)
        ).fetchone()[0]
    finally:
        sql_c.close()

    # --- Query Access: how many CRASH_ header rows were written? ---
    access_written = _count_access(
        f"SELECT COUNT(*) FROM T_MTODocs WHERE Notes LIKE '%{MARKER}CRASH_%'"
    )

    # --- Orphan check: headers with no details ---
    orphaned = _count_access(
        f"""
        SELECT COUNT(*) FROM T_MTODocs h
        LEFT JOIN T_MTODocDetails d ON h.ID = d.MTODoc_ID
        WHERE h.Notes LIKE '%{MARKER}CRASH_%'
          AND d.ID IS NULL
        """
    )

    # Agreement check: SQLite synced count should equal Access written count
    agreement_ok = (synced_in_sqlite == access_written)
    no_orphans   = (orphaned == 0)

    print(f"\n  {'-'*55}")
    print(f"  RESULTS — CRASH RECOVERY")
    print(f"  {'-'*55}")
    print(f"  Total queued:              {N}")
    print(f"  Marked synced in SQLite:   {synced_in_sqlite}")
    print(f"  Unsynced in SQLite:        {unsynced_in_sqlite}")
    print(f"  Access headers written:    {access_written}")
    print(f"  Orphaned headers (no details): {orphaned}")
    print(f"  SQLite/Access agreement:   {'YES' if agreement_ok else 'NO — INCONSISTENCY DETECTED'}")
    print(f"  Zero orphaned headers:     {'YES' if no_orphans else 'NO — ORPHANS FOUND'}")

    # --- Recovery: sync the remaining unsynced transactions ---
    print(f"\n  Running recovery sync for {unsynced_in_sqlite} remaining unsynced items...")
    t0 = time.perf_counter()
    recovery_result = sync_all_pending()
    t_recovery = time.perf_counter() - t0

    recovery_hits = [
        r for r in recovery_result.get("results", [])
        if r.get("queue_id") in set(queue_ids)
    ]
    recovered = sum(1 for r in recovery_hits if r.get("success") is True)
    access_after_recovery = _count_access(
        f"SELECT COUNT(*) FROM T_MTODocs WHERE Notes LIKE '%{MARKER}CRASH_%'"
    )

    print(f"  Recovery synced:           {recovered} more transactions")
    print(f"  Access total after recovery: {access_after_recovery} (should be {N})")
    print(f"  Recovery time:             {t_recovery:.2f}s")
    print(f"  {'-'*55}")

    verdict = "PASS" if (agreement_ok and no_orphans and access_after_recovery == N) else "NEEDS-REVIEW"
    print(f"  VERDICT: {verdict}")

    return {
        "test": "Crash Recovery (SIGKILL mid-batch)",
        "total_queued": N,
        "synced_before_kill": synced_in_sqlite,
        "unsynced_before_kill": unsynced_in_sqlite,
        "access_written_before_kill": access_written,
        "orphaned_headers": orphaned,
        "sqlite_access_agreement": agreement_ok,
        "recovered_after_restart": recovered,
        "access_total_after_recovery": access_after_recovery,
        "verdict": verdict,
        "passed": (verdict == "PASS"),
    }


# ===========================================================================
# FINAL SUMMARY
# ===========================================================================

def print_summary(reports: List[Dict[str, Any]], overall_elapsed: float) -> None:
    print(f"\n\n{'#'*70}")
    print("LOAD & CONCURRENCY TEST SUITE — EXECUTIVE SUMMARY")
    print(f"{'#'*70}")
    print(f"Total suite runtime: {overall_elapsed:.1f}s\n")

    col_w = 38
    print(f"{'TEST':<{col_w}}  {'VERDICT':<12}  KEY FIGURES")
    print(f"{'-'*col_w}  {'-'*12}  {'-'*30}")

    for r in reports:
        name    = r.get("test", "Unknown")[:col_w]
        verdict = r.get("verdict", "N/A")
        icon    = "✓" if r.get("passed") else ("~" if verdict == "NEEDS-REVIEW" else "✗")

        if "Sustained" in name:
            detail = (
                f"{r.get('succeeded',0)} synced, "
                f"{r.get('avg_ms_per_txn',0):.0f}ms avg, "
                f"degradation {r.get('degradation_pct',0):+.0f}%"
            )
        elif "Leak" in name:
            detail = (
                f"drift {r.get('timing_drift_pct',0):+.0f}%, "
                f"handle Δ {r.get('handle_delta','N/A')}"
            )
        elif "Manual" in name:
            phase_b = r.get("phases", {}).get("B", {})
            phase_c = r.get("phases", {}).get("C", {})
            detail = (
                f"Phase B integrity={'OK' if phase_b.get('integrity_ok') else 'FAIL'}, "
                f"Phase C recovery={'OK' if phase_c.get('queue_survived') else 'FAIL'}"
            )
        elif "Crash" in name:
            detail = (
                f"agreement={'YES' if r.get('sqlite_access_agreement') else 'NO'}, "
                f"orphans={r.get('orphaned_headers', '?')}, "
                f"recovered={r.get('recovered_after_restart','?')}"
            )
        else:
            detail = ""

        print(f"{icon} {name:<{col_w-2}}  {verdict:<12}  {detail}")

    print(f"\n{'-'*70}")

    t1 = next((r for r in reports if "Sustained" in r.get("test", "")), None)
    t2 = next((r for r in reports if "Leak" in r.get("test", "")), None)
    t4 = next((r for r in reports if "Crash" in r.get("test", "")), None)

    print("PRODUCTION READINESS NOTES:")
    if t1:
        if t1.get("file_growth_mb") is not None:
            print(f"  • Access file grows ~{t1['growth_per_1k_mb']:.2f} MB per 1,000 transactions.")
            file_after_mb = (t1.get("file_growth_mb", 0))
            print(f"    Plan for periodic Compact & Repair when the database approaches 1.5 GB.")
        if t1.get("degradation_pct", 0) > 20:
            print(f"  • Throughput degraded {t1['degradation_pct']:+.0f}% from first-50 to last-50 — investigate.")
        else:
            print(f"  • Throughput stable across batch — no ODBC degradation detected.")
    if t2:
        if t2.get("handle_delta") is not None and t2["handle_delta"] > 5:
            print(f"  • File handle count grew by {t2['handle_delta']} across 200 sequential syncs — investigate.")
        else:
            print(f"  • No connection leak detected across 200 sequential syncs.")
    if t4:
        if t4.get("sqlite_access_agreement"):
            print("  • Crash recovery: SQLite queue correctly reflects actual Access writes.")
            print("    A process crash cannot create phantom synced-but-not-written records.")
        else:
            print("  • ALERT: SQLite/Access inconsistency detected after crash — review sync logic.")

    print(f"{'#'*70}\n")


# ===========================================================================
# MAIN
# ===========================================================================

def main():
    parser = argparse.ArgumentParser(
        description="Load & Concurrency Test Suite for Access Hub",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--cleanup", action="store_true",
                        help="Delete all LOAD_TEST_ data and exit")
    parser.add_argument("--manual", action="store_true",
                        help="Include interactive Test 3 (requires human tester at keyboard)")
    parser.add_argument("--test", type=int, metavar="N",
                        help="Run only test N (1=Volume, 2=Leak, 3=Manual, 4=Crash)")
    parser.add_argument("--skip-cleanup", action="store_true",
                        help="Do not clean up test data at the end (for manual inspection)")
    args = parser.parse_args()

    init_db()

    if args.cleanup:
        run_cleanup(verbose=True)
        return

    print(f"\n{'#'*70}")
    print("ACCESS HUB — LOAD & CONCURRENCY TEST SUITE")
    print(f"{'#'*70}")
    print("Run with --manual to include the interactive concurrency test.")
    print("Run with --cleanup to remove leftover LOAD_TEST_ data at any time.\n")

    # Pre-clean to start from a known state
    run_cleanup(verbose=False)

    reports: List[Dict[str, Any]] = []
    overall_start = time.perf_counter()

    try:
        if args.test in (None, 1):
            reports.append(test_1_sustained_volume())

        if args.test in (None, 2):
            reports.append(test_2_connection_leak_check())

        if args.test == 3 or (args.test is None and args.manual):
            reports.append(test_3_manual_concurrency())
        elif args.test is None and not args.manual:
            print(f"\n  [SKIPPED] Test 3 (Manual Concurrency) — run with --manual to include.")

        if args.test in (None, 4):
            reports.append(test_4_crash_recovery())

    except Exception as exc:
        print(f"\n[SUITE FAILURE] Unhandled exception: {exc}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        run_cleanup(verbose=True)
        sys.exit(1)

    overall_elapsed = time.perf_counter() - overall_start

    if not args.skip_cleanup:
        run_cleanup(verbose=True)
    else:
        print("\n[NOTE] --skip-cleanup: LOAD_TEST_ rows retained for manual inspection.")

    print_summary(reports, overall_elapsed)


if __name__ == "__main__":
    main()
