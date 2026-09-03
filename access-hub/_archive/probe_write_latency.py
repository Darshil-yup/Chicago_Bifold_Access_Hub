"""
probe_write_latency.py
----------------------
Timing instrumentation probe for the Access Hub write path.
Runs ONE MTO and ONE Receiving transaction through a stage-by-stage
timed path and prints a breakdown of where the latency is going.

Usage:
    python probe_write_latency.py

Does NOT modify any production files. Cleans up inserted rows after probing.
Toggle TIMING_ENABLED = False to silence the stage printouts (no other effect).
"""

import sys
import time
import os
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------------------
# Toggle: set False to run write without probe prints (no logic change)
# ---------------------------------------------------------------------------
TIMING_ENABLED = True

# ---------------------------------------------------------------------------
# Bootstrap: same env loading as access_bridge_test.py
# ---------------------------------------------------------------------------
try:
    from dotenv import load_dotenv
    env_path = Path(__file__).parent / ".env"
    if env_path.exists():
        load_dotenv(dotenv_path=env_path)
    else:
        load_dotenv()
except ImportError:
    pass

import pyodbc

DRIVER_NAME = "Microsoft Access Driver (*.mdb, *.accdb)"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _t(label: str, ms: float):
    if TIMING_ENABLED:
        print(f"    {label:<45} {ms:>8.1f} ms")


def _open_connection() -> pyodbc.Connection:
    """Mirrors get_connection() from access_bridge_test.py exactly."""
    db_path = os.getenv("ACCESS_DB_PATH")
    if not db_path:
        print("[ERROR] ACCESS_DB_PATH not set.", file=sys.stderr)
        sys.exit(1)
    conn_str = f"Driver={{{DRIVER_NAME}}};DBQ={Path(db_path).resolve()};"
    return pyodbc.connect(conn_str, autocommit=True)


# ---------------------------------------------------------------------------
# Stage-by-stage resolver wrappers (each opens its own connection,
# mirroring the CURRENT production behaviour in resolvers.py)
# ---------------------------------------------------------------------------

def timed_resolve_user_id(username: str):
    t0 = time.perf_counter()
    conn = _open_connection()
    t_conn = time.perf_counter()
    cursor = conn.cursor()
    cursor.execute("SELECT TOP 1 UserID FROM T_AppUsers WHERE UserName = ?", (username.strip(),))
    row = cursor.fetchone()
    t_query = time.perf_counter()
    conn.close()
    t_close = time.perf_counter()

    _t("resolve_user_id -- conn open", (t_conn - t0) * 1000)
    _t("resolve_user_id -- SELECT query + fetch", (t_query - t_conn) * 1000)
    _t("resolve_user_id -- conn close", (t_close - t_query) * 1000)
    _t("resolve_user_id -- TOTAL", (t_close - t0) * 1000)

    return int(row[0]) if row and row[0] is not None else None, (t_close - t0) * 1000


def timed_resolve_project_id(project_identifier):
    t0 = time.perf_counter()
    conn = _open_connection()
    t_conn = time.perf_counter()
    cursor = conn.cursor()
    val_str = str(project_identifier).strip()

    result = None
    if "-" in val_str:
        cursor.execute(
            "SELECT TOP 1 Project_ID FROM T_Inquiry WHERE Inquiry_Number = ?",
            (val_str,)
        )
        row = cursor.fetchone()
        if row and row[0] is not None:
            result = int(row[0])

    if result is None and val_str.isdigit():
        pid = int(val_str)
        cursor.execute(
            "SELECT TOP 1 ID FROM T_ProjectManagement WHERE ID = ? OR Inquiry_ID = ?",
            (pid, pid)
        )
        row = cursor.fetchone()
        if row and row[0] is not None:
            result = int(row[0])

    if result is None:
        cursor.execute("SELECT TOP 1 ID FROM T_ProjectManagement WHERE ID = ?", (val_str,))
        row = cursor.fetchone()
        if row and row[0] is not None:
            result = int(row[0])

    t_query = time.perf_counter()
    conn.close()
    t_close = time.perf_counter()

    _t("resolve_project_id -- conn open", (t_conn - t0) * 1000)
    _t("resolve_project_id -- SELECT query + fetch", (t_query - t_conn) * 1000)
    _t("resolve_project_id -- conn close", (t_close - t_query) * 1000)
    _t("resolve_project_id -- TOTAL", (t_close - t0) * 1000)

    return result, (t_close - t0) * 1000


def timed_resolve_part_id(cbf_part_number: str):
    t0 = time.perf_counter()
    conn = _open_connection()
    t_conn = time.perf_counter()
    cursor = conn.cursor()
    cursor.execute("SELECT TOP 1 ID FROM T_Parts WHERE CBFPartNumber = ?", (cbf_part_number.strip(),))
    row = cursor.fetchone()
    t_query = time.perf_counter()
    conn.close()
    t_close = time.perf_counter()

    _t("resolve_part_id -- conn open", (t_conn - t0) * 1000)
    _t("resolve_part_id -- SELECT query + fetch", (t_query - t_conn) * 1000)
    _t("resolve_part_id -- conn close", (t_close - t_query) * 1000)
    _t("resolve_part_id -- TOTAL", (t_close - t0) * 1000)

    return int(row[0]) if row and row[0] is not None else None, (t_close - t0) * 1000


# ---------------------------------------------------------------------------
# is_access_file_locked() cost (called per-dashboard, confirm it's not
# being called in the sync path)
# ---------------------------------------------------------------------------

def timed_lock_check():
    from access_bridge_test import is_access_file_locked
    t0 = time.perf_counter()
    result = is_access_file_locked()
    t1 = time.perf_counter()
    elapsed = (t1 - t0) * 1000
    _t("is_access_file_locked() -- TOTAL", elapsed)
    return elapsed, result.get("locked", False)


# ---------------------------------------------------------------------------
# Idempotency / SQLite queue check (mirrors main.py's enqueue_transaction)
# ---------------------------------------------------------------------------

def timed_sqlite_idempotency_check(client_txn_id: str):
    """
    Mirrors the SELECT in main.py enqueue_transaction() for client_txn_id dedup.
    Uses the production SQLite DB path.
    """
    import sqlite3
    db_path = Path(__file__).parent / "pending_transactions.db"

    t0 = time.perf_counter()
    conn = sqlite3.connect(str(db_path))
    t_conn = time.perf_counter()
    cursor = conn.execute(
        "SELECT id FROM pending_transactions WHERE client_txn_id = ? LIMIT 1",
        (client_txn_id,)
    )
    cursor.fetchone()
    t_query = time.perf_counter()
    conn.close()
    t_close = time.perf_counter()

    _t("sqlite idempotency SELECT -- conn open", (t_conn - t0) * 1000)
    _t("sqlite idempotency SELECT -- query+fetch", (t_query - t_conn) * 1000)
    _t("sqlite idempotency SELECT -- conn close", (t_close - t_query) * 1000)
    _t("sqlite idempotency SELECT -- TOTAL", (t_close - t0) * 1000)

    return (t_close - t0) * 1000


# ---------------------------------------------------------------------------
# PROBE: Bare pyodbc connect/close cost in isolation
# ---------------------------------------------------------------------------

def probe_bare_connection_cost(n: int = 5):
    print()
    print("=" * 65)
    print(f"PROBE: Bare pyodbc.connect() + close() cost  (x{n} samples)")
    print("=" * 65)
    times = []
    for i in range(n):
        t0 = time.perf_counter()
        conn = _open_connection()
        t1 = time.perf_counter()
        conn.close()
        t2 = time.perf_counter()
        open_ms  = (t1 - t0) * 1000
        close_ms = (t2 - t1) * 1000
        total_ms = (t2 - t0) * 1000
        times.append(total_ms)
        print(f"  Sample {i+1}: open={open_ms:.1f}ms  close={close_ms:.1f}ms  total={total_ms:.1f}ms")

    avg = sum(times) / len(times)
    print(f"\n  Average connect+close cost: {avg:.1f} ms  (x{n} samples)")
    print(f"  At 4 connections per MTO txn, connection overhead alone: {avg*4:.1f} ms")
    print("=" * 65)
    return avg


# ---------------------------------------------------------------------------
# PROBE: Single MTO transaction
# ---------------------------------------------------------------------------

def probe_mto():
    print()
    print("=" * 65)
    print("PROBE: write_mto_transaction  (representative MTO path)")
    print("=" * 65)

    user_input    = "Brian"
    project_input = "1"

    # Stage 0: lock check (dashboard-only, confirming it is NOT in sync path)
    print("\n[STAGE 0] is_access_file_locked() -- dashboard only, not in sync path:")
    lock_ms, locked = timed_lock_check()
    print(f"          locked={locked}")

    # Stage 1: SQLite idempotency check
    print("\n[STAGE 1] SQLite client_txn_id idempotency check:")
    sqlite_ms = timed_sqlite_idempotency_check("PROBE-MTO-DOES-NOT-EXIST-XYZ")

    # Stage 2: resolve_user_id
    print("\n[STAGE 2] resolve_user_id:")
    user_id, user_ms = timed_resolve_user_id(user_input)
    if user_id is None:
        print(f"          [WARN] '{user_input}' not resolved -- resolver timings still valid.")

    # Stage 3: resolve_project_id
    print("\n[STAGE 3] resolve_project_id:")
    project_id, proj_ms = timed_resolve_project_id(project_input)
    if project_id is None:
        print(f"          [WARN] project '{project_input}' not resolved.")

    # Stage 4: resolve_part_id -- find a real part first
    print("\n[STAGE 4] resolve_part_id (finding a real part for INSERT probe):")
    real_part = None
    try:
        conn_tmp = _open_connection()
        cursor_tmp = conn_tmp.cursor()
        cursor_tmp.execute("SELECT TOP 1 CBFPartNumber FROM T_Parts WHERE CBFPartNumber IS NOT NULL")
        row_tmp = cursor_tmp.fetchone()
        conn_tmp.close()
        if row_tmp:
            real_part = row_tmp[0]
    except Exception as e:
        print(f"          [WARN] Could not fetch real part: {e}")

    if real_part:
        part_id, part_ms = timed_resolve_part_id(real_part)
    else:
        part_id = None
        part_ms = 0.0
        print("          [SKIP] No real part found.")

    resolver_total = user_ms + proj_ms + part_ms

    # Stage 5: Access INSERT block
    print("\n[STAGE 5] Access pyodbc INSERT block (autocommit=False, header+detail+commit):")
    write_total = 0.0

    if user_id and project_id and part_id:
        now = datetime.now()
        insert_header_sql = """
            INSERT INTO T_MTODocs (
                Project_ID, RequestedBy_ID, PulledBy_ID, Request_Date,
                Notes, Doc_Status, DateCreated, CreatedBy
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """
        header_params = (project_id, user_id, user_id, now, "PROBE_DELETE_ME", "Open", now, "PROBE")

        insert_detail_sql = """
            INSERT INTO T_MTODocDetails (
                MTODoc_ID, Item_No, Part_ID, Requested_Qty, Pulled_Qty,
                RequestedBy_ID, PulledBy_ID, Request_Date, Notes,
                DateCreated, CreatedBy
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """

        t_w0 = time.perf_counter()
        conn = _open_connection()
        conn.autocommit = False
        t_conn_open = time.perf_counter()

        cursor = conn.cursor()

        t_ins_h0 = time.perf_counter()
        cursor.execute(insert_header_sql, header_params)
        t_ins_h1 = time.perf_counter()

        cursor.execute("SELECT @@IDENTITY")
        header_id = int(cursor.fetchone()[0])
        t_ident_h = time.perf_counter()

        detail_params = (
            header_id, 1, part_id, 1.0, 0,
            user_id, user_id, now, "PROBE_DELETE_ME",
            now, "PROBE"
        )
        t_ins_d0 = time.perf_counter()
        cursor.execute(insert_detail_sql, detail_params)
        t_ins_d1 = time.perf_counter()

        cursor.execute("SELECT @@IDENTITY")
        detail_id = int(cursor.fetchone()[0])
        t_ident_d = time.perf_counter()

        t_commit0 = time.perf_counter()
        conn.commit()
        t_commit1 = time.perf_counter()

        # Cleanup: delete the probe rows
        conn.autocommit = True
        cursor.execute("DELETE FROM T_MTODocDetails WHERE MTODoc_ID = ?", (header_id,))
        cursor.execute("DELETE FROM T_MTODocs WHERE ID = ?", (header_id,))
        conn.close()
        t_done = time.perf_counter()

        timings = {
            "conn_open":       (t_conn_open - t_w0)   * 1000,
            "header_INSERT":   (t_ins_h1 - t_ins_h0)  * 1000,
            "header_@@IDENT":  (t_ident_h - t_ins_h1) * 1000,
            "detail_INSERT":   (t_ins_d1 - t_ins_d0)  * 1000,
            "detail_@@IDENT":  (t_ident_d - t_ins_d1) * 1000,
            "COMMIT":          (t_commit1 - t_commit0) * 1000,
            "cleanup_DELETE":  (t_done - t_commit1)    * 1000,
        }
        write_total = (t_commit1 - t_w0) * 1000

        for label, val in timings.items():
            _t(f"  {label}", val)
        _t("  write block TOTAL (conn->commit)", write_total)
    else:
        print(f"    [SKIP] Cannot run INSERT: user_id={user_id}, project_id={project_id}, part_id={part_id}")

    # Summary
    grand_total = sqlite_ms + resolver_total + write_total
    print()
    print("-" * 65)
    print("MTO TIMING SUMMARY")
    print("-" * 65)
    print(f"  SQLite idempotency check:        {sqlite_ms:>8.1f} ms")
    print(f"  resolve_user_id:                 {user_ms:>8.1f} ms")
    print(f"  resolve_project_id:              {proj_ms:>8.1f} ms")
    print(f"  resolve_part_id (x1 item):       {part_ms:>8.1f} ms")
    print(f"  All resolver calls combined:     {resolver_total:>8.1f} ms")
    print(f"  Access INSERT block (incl conn): {write_total:>8.1f} ms")
    print(f"  -----------------------------------------")
    print(f"  GRAND TOTAL (measured stages):   {grand_total:>8.1f} ms")
    print(f"  Budget vs 1300ms baseline:       {max(0, 1300 - grand_total):>8.1f} ms unaccounted")
    print("-" * 65)

    return grand_total


# ---------------------------------------------------------------------------
# PROBE: Single Receiving transaction
# ---------------------------------------------------------------------------

def probe_receiving():
    print()
    print("=" * 65)
    print("PROBE: write_receiving_transaction  (representative Receiving path)")
    print("=" * 65)

    user_input    = "Brian"
    project_input = "1"

    # Stage 1: resolve_user_id
    print("\n[STAGE 1] resolve_user_id:")
    user_id, user_ms = timed_resolve_user_id(user_input)

    # Stage 2: resolve_project_id
    print("\n[STAGE 2] resolve_project_id:")
    project_id, proj_ms = timed_resolve_project_id(project_input)

    # Stage 3: resolve_part_id
    print("\n[STAGE 3] resolve_part_id (finding a real part):")
    real_part = None
    try:
        conn_tmp = _open_connection()
        cursor_tmp = conn_tmp.cursor()
        cursor_tmp.execute("SELECT TOP 1 CBFPartNumber FROM T_Parts WHERE CBFPartNumber IS NOT NULL")
        row_tmp = cursor_tmp.fetchone()
        conn_tmp.close()
        if row_tmp:
            real_part = row_tmp[0]
    except Exception as e:
        print(f"    [WARN] Could not fetch real part: {e}")

    if real_part:
        part_id, part_ms = timed_resolve_part_id(real_part)
    else:
        part_id = None
        part_ms = 0.0

    resolver_total = user_ms + proj_ms + part_ms

    # Stage 4: Access INSERT block
    print("\n[STAGE 4] Access pyodbc INSERT block (T_PurchasingDocs + T_PurchaseDocDetails):")
    write_total = 0.0

    if user_id and project_id and part_id:
        now = datetime.now()
        doc_no = f"PROBE-{now.strftime('%Y%m%d%H%M%S')}"

        insert_header_sql = """
            INSERT INTO T_PurchasingDocs (
                DocType_ID, Doc_No, RefPO, Project_ID, CreatedBy_ID,
                Created_Date, Notes, DocStatus, DateCreated, CreatedBy
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        header_params = (6, doc_no, None, project_id, user_id, now, "PROBE_DELETE_ME", "Open", now, "PROBE")

        insert_detail_sql = """
            INSERT INTO T_PurchaseDocDetails (
                PurchDoc_ID, Item_No, Part_ID, Qty, Unit_Price, Ext_Price,
                PartStatus, DateCreated, CreatedBy
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """

        t_w0 = time.perf_counter()
        conn = _open_connection()
        conn.autocommit = False
        t_conn_open = time.perf_counter()

        cursor = conn.cursor()

        t_ins_h0 = time.perf_counter()
        cursor.execute(insert_header_sql, header_params)
        t_ins_h1 = time.perf_counter()

        cursor.execute("SELECT @@IDENTITY")
        header_id = int(cursor.fetchone()[0])
        t_ident_h = time.perf_counter()

        detail_params = (header_id, 1, part_id, 1.0, 0.0, 0.0, "Open", now, "PROBE")
        t_ins_d0 = time.perf_counter()
        cursor.execute(insert_detail_sql, detail_params)
        t_ins_d1 = time.perf_counter()

        cursor.execute("SELECT @@IDENTITY")
        detail_id = int(cursor.fetchone()[0])
        t_ident_d = time.perf_counter()

        t_commit0 = time.perf_counter()
        conn.commit()
        t_commit1 = time.perf_counter()

        # Cleanup
        conn.autocommit = True
        cursor.execute("DELETE FROM T_PurchaseDocDetails WHERE PurchDoc_ID = ?", (header_id,))
        cursor.execute("DELETE FROM T_PurchasingDocs WHERE ID = ?", (header_id,))
        conn.close()
        t_done = time.perf_counter()

        timings = {
            "conn_open":       (t_conn_open - t_w0)   * 1000,
            "header_INSERT":   (t_ins_h1 - t_ins_h0)  * 1000,
            "header_@@IDENT":  (t_ident_h - t_ins_h1) * 1000,
            "detail_INSERT":   (t_ins_d1 - t_ins_d0)  * 1000,
            "detail_@@IDENT":  (t_ident_d - t_ins_d1) * 1000,
            "COMMIT":          (t_commit1 - t_commit0) * 1000,
            "cleanup_DELETE":  (t_done - t_commit1)    * 1000,
        }
        write_total = (t_commit1 - t_w0) * 1000

        for label, val in timings.items():
            _t(f"  {label}", val)
        _t("  write block TOTAL (conn->commit)", write_total)
    else:
        print(f"    [SKIP] Cannot run INSERT: user_id={user_id}, project_id={project_id}, part_id={part_id}")

    # Summary
    grand_total = resolver_total + write_total
    print()
    print("-" * 65)
    print("RECEIVING TIMING SUMMARY")
    print("-" * 65)
    print(f"  resolve_user_id:                 {user_ms:>8.1f} ms")
    print(f"  resolve_project_id:              {proj_ms:>8.1f} ms")
    print(f"  resolve_part_id (x1 item):       {part_ms:>8.1f} ms")
    print(f"  All resolver calls combined:     {resolver_total:>8.1f} ms")
    print(f"  Access INSERT block (incl conn): {write_total:>8.1f} ms")
    print(f"  -----------------------------------------")
    print(f"  GRAND TOTAL (measured stages):   {grand_total:>8.1f} ms")
    print("-" * 65)

    return grand_total


# ---------------------------------------------------------------------------
# BENCHMARK: End-to-end latency through the NEW shared-connection path
# ---------------------------------------------------------------------------

def probe_shared_connection_benchmark(baseline_conn_ms: float = 0.0):
    """
    Calls the PRODUCTION write_mto_transaction and write_receiving_transaction
    directly, measuring wall-clock latency end-to-end through the new
    shared-connection code path.

    Inserts real rows and immediately deletes them (probe is side-effect-free).
    """
    print()
    print("=" * 65)
    print("BENCHMARK: NEW shared-connection path (production writers)")
    print("=" * 65)

    from sync_writer import (
        write_mto_transaction,
        write_receiving_transaction,
        delete_mto_transaction,
        delete_purchasing_transaction,
    )

    # Find a real part number to use
    real_part = None
    try:
        conn_tmp = _open_connection()
        cursor_tmp = conn_tmp.cursor()
        cursor_tmp.execute("SELECT TOP 1 CBFPartNumber FROM T_Parts WHERE CBFPartNumber IS NOT NULL")
        row_tmp = cursor_tmp.fetchone()
        conn_tmp.close()
        if row_tmp:
            real_part = row_tmp[0]
    except Exception as e:
        print(f"  [WARN] Could not fetch a real part number: {e}")

    if not real_part:
        print("  [SKIP] No real part number available -- skipping benchmark.")
        return

    mto_payload = {
        "employee": "Brian",
        "project": "1",
        "items": [{"part": real_part, "qty": 1}],
        "notes": "PROBE_BENCHMARK_DELETE_ME",
    }

    receiving_payload = {
        "employee": "Brian",
        "project": "1",
        "doc_type_id": 6,
        "items": [{"part": real_part, "qty": 1, "unit_price": 0.0}],
        "notes": "PROBE_BENCHMARK_DELETE_ME",
    }

    # MTO benchmark
    print("\n  [MTO] Running write_mto_transaction through new shared-conn path...")
    samples_mto = []
    for i in range(3):
        t0 = time.perf_counter()
        result = write_mto_transaction(mto_payload)
        t1 = time.perf_counter()
        elapsed = (t1 - t0) * 1000

        if result.get("success"):
            delete_mto_transaction(result["mto_doc_id"])
            samples_mto.append(elapsed)
            print(f"    Run {i+1}: {elapsed:.1f} ms  [OK -- mto_doc_id={result['mto_doc_id']}]")
        else:
            print(f"    Run {i+1}: FAILED -- {result}")

    if samples_mto:
        avg_mto = sum(samples_mto) / len(samples_mto)
        improvement = ((1300 - avg_mto) / 1300 * 100) if avg_mto < 1300 else 0
        print(f"\n  MTO avg (new path):   {avg_mto:.1f} ms")
        print(f"  MTO avg (old path):   ~1300 ms")
        print(f"  Improvement:          {improvement:.1f}%  ({1300 - avg_mto:.0f} ms saved per transaction)")
        if baseline_conn_ms > 0:
            print(f"  Expected (1 conn):    ~{baseline_conn_ms + 10:.0f} ms  (1x connect + ~10ms SQL)")

    # Receiving benchmark
    print("\n  [RECEIVING] Running write_receiving_transaction through new shared-conn path...")
    samples_recv = []
    for i in range(3):
        t0 = time.perf_counter()
        result = write_receiving_transaction(receiving_payload)
        t1 = time.perf_counter()
        elapsed = (t1 - t0) * 1000

        if result.get("success"):
            delete_purchasing_transaction(result["purchdoc_id"])
            samples_recv.append(elapsed)
            print(f"    Run {i+1}: {elapsed:.1f} ms  [OK -- purchdoc_id={result['purchdoc_id']}]")
        else:
            print(f"    Run {i+1}: FAILED -- {result}")

    if samples_recv:
        avg_recv = sum(samples_recv) / len(samples_recv)
        improvement = ((1300 - avg_recv) / 1300 * 100) if avg_recv < 1300 else 0
        print(f"\n  Receiving avg (new path):   {avg_recv:.1f} ms")
        print(f"  Receiving avg (old path):   ~1300 ms")
        print(f"  Improvement:                {improvement:.1f}%  ({1300 - avg_recv:.0f} ms saved per transaction)")

    # Summary
    print()
    print("-" * 65)
    print("BENCHMARK SUMMARY -- NEW vs OLD PATH")
    print("-" * 65)
    if samples_mto:
        print(f"  MTO      old: ~1300ms  new: {sum(samples_mto)/len(samples_mto):.0f}ms")
    if samples_recv:
        print(f"  Receiving old: ~1300ms  new: {sum(samples_recv)/len(samples_recv):.0f}ms")
    print(f"  Connection cycles: 4 -> 1  (resolved {baseline_conn_ms:.0f}ms connection churn)")
    print("-" * 65)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print()
    print("=" * 65)
    print("ACCESS HUB -- WRITE LATENCY PROBE")
    print("Investigating ~1300ms per-transaction regression")
    print("=" * 65)

    # 1. Bare connection cost (the fundamental unit)
    avg_conn_ms = probe_bare_connection_cost(n=5)

    # 2. MTO transaction breakdown (OLD path — kept for before/after comparison)
    mto_total = probe_mto()

    # 3. Receiving transaction breakdown (OLD path)
    recv_total = probe_receiving()

    # 4. Final diagnosis
    print()
    print("=" * 65)
    print("DIAGNOSIS SUMMARY")
    print("=" * 65)
    print(f"""
  Bare pyodbc.connect+close per call:  {avg_conn_ms:.1f} ms

  Per MTO transaction, connection opens:
    resolve_user_id()    -> 1 connect + 1 close
    resolve_project_id() -> 1 connect + 1 close
    resolve_part_id()    -> 1 connect + 1 close  (per item)
    write block itself   -> 1 connect + 1 close
    TOTAL connections (1-item MTO): 4
    Expected conn overhead: {avg_conn_ms * 4:.1f} ms out of ~1300ms total

  Connection overhead fraction of ~1300ms baseline: {(avg_conn_ms * 4 / 1300 * 100):.1f}%

  FIX: resolvers now accept an optional conn= parameter. Writers open ONE
  shared connection before resolver calls and pass it through. The 4
  connection cycles collapse to 1.  Expected new latency: ~{avg_conn_ms:.0f}ms conn
  + <10ms SQL = ~{avg_conn_ms + 10:.0f}ms total (vs ~1300ms before).
""")

    # 5. NEW PATH benchmark -- confirm the fix actually works
    probe_shared_connection_benchmark(avg_conn_ms)
