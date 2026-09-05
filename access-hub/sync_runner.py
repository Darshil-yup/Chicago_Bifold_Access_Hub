import json
import sys
import argparse
from datetime import datetime, timezone
from typing import Dict, Any, Union, List, Optional

import config
from database import get_db_connection, get_setting, set_setting
from access_bridge_test import get_connection as get_access_connection

AUTO_SYNC_MIN_SECONDS = 5
AUTO_SYNC_MAX_SECONDS = 3600


def get_auto_sync_settings() -> tuple[bool, int]:
    """(enabled, interval_seconds) — runtime-editable, defaults from config/env."""
    enabled = get_setting("auto_sync_enabled")
    interval = get_setting("auto_sync_seconds")
    enabled_bool = (str(enabled).strip() == "1") if enabled is not None else config.AUTO_SYNC_ENABLED
    try:
        interval_int = int(interval) if interval is not None else config.AUTO_SYNC_SECONDS
    except (TypeError, ValueError):
        interval_int = config.AUTO_SYNC_SECONDS
    interval_int = max(AUTO_SYNC_MIN_SECONDS, min(AUTO_SYNC_MAX_SECONDS, interval_int))
    return enabled_bool, interval_int


def set_auto_sync_settings(enabled: bool, interval_seconds: int) -> tuple[bool, int]:
    interval_seconds = max(AUTO_SYNC_MIN_SECONDS, min(AUTO_SYNC_MAX_SECONDS, int(interval_seconds)))
    set_setting("auto_sync_enabled", "1" if enabled else "0")
    set_setting("auto_sync_seconds", interval_seconds)
    return enabled, interval_seconds

# Failure reasons that will never succeed on retry — park the row for a human.
PERMANENT_REASONS = {"unresolved_fields", "unknown_type"}
from sync_writer import (
    write_mto_transaction,
    write_receiving_transaction,
    write_inventory_transaction,
)


def parse_payload(payload_raw: Union[str, dict]) -> dict:
    """Parses raw JSON string or dict into a dictionary."""
    if isinstance(payload_raw, dict):
        return payload_raw
    if not payload_raw:
        return {}
    try:
        return json.loads(payload_raw)
    except Exception:
        import ast
        try:
            val = ast.literal_eval(payload_raw)
            if isinstance(val, dict):
                return val
        except Exception:
            pass
    return {"raw_payload": payload_raw}


def mark_row_synced_in_sqlite(
    queue_id: int,
    sync_run_id: Optional[int] = None,
    access_doc_id: Optional[str] = None,
) -> bool:
    """Mark a queue row synced: status='synced', synced=1, synced_at/last_attempt_at=now.
    Also stamps the sync_log run that processed it and the Access-side id it got."""
    ts = datetime.now(timezone.utc).isoformat()
    conn = get_db_connection()
    try:
        with conn:
            cursor = conn.execute(
                """
                UPDATE pending_transactions
                SET synced = 1, synced_at = ?, status = 'synced',
                    last_error = NULL, last_attempt_at = ?, attempts = attempts + 1,
                    sync_run_id = COALESCE(?, sync_run_id),
                    access_doc_id = COALESCE(?, access_doc_id)
                WHERE id = ?
                """,
                (ts, ts, sync_run_id, access_doc_id, queue_id),
            )
            return cursor.rowcount > 0
    finally:
        conn.close()


def _summarize_failure(res: Dict[str, Any]) -> str:
    detail = res.get("detail", {}) or {}
    reason = detail.get("reason", "unknown")
    err = detail.get("error")
    if not err:
        d = detail.get("details")
        err = json.dumps(d)[:300] if d is not None else ""
    return f"{reason}: {err}" if err else reason


def record_failure_in_sqlite(
    queue_id: int, res: Dict[str, Any], sync_run_id: Optional[int] = None
) -> str:
    """
    Update a queue row after a failed sync attempt. Returns the new status.

      permanent reason (bad data / unknown type) -> needs_review immediately
      transient reason  -> stays 'pending' until attempts >= SYNC_MAX_ATTEMPTS,
                           then escalates to needs_review
    """
    ts = datetime.now(timezone.utc).isoformat()
    reason = (res.get("detail", {}) or {}).get("reason", "unknown")
    summary = _summarize_failure(res)
    conn = get_db_connection()
    try:
        with conn:
            row = conn.execute(
                "SELECT attempts FROM pending_transactions WHERE id = ?", (queue_id,)
            ).fetchone()
            attempts = (row["attempts"] if row else 0) + 1

            if reason in PERMANENT_REASONS or attempts >= config.SYNC_MAX_ATTEMPTS:
                new_status = "needs_review"
            else:
                new_status = "pending"

            conn.execute(
                """
                UPDATE pending_transactions
                SET status = ?, attempts = ?, last_error = ?, last_attempt_at = ?,
                    sync_run_id = COALESCE(?, sync_run_id)
                WHERE id = ?
                """,
                (new_status, attempts, summary[:1000], ts, sync_run_id, queue_id),
            )
        return new_status
    finally:
        conn.close()


def sync_one_pending(
    row: Union[dict, Any], shared_conn=None, sync_run_id: Optional[int] = None
) -> Dict[str, Any]:
    """
    Synchronizes a single pending transaction from the SQLite queue into MS Access.

    shared_conn: optional caller-owned pyodbc connection.
      - If provided: passed directly to the writer, which borrows it for its
        resolver SELECTs and write.  The writer restores autocommit=True
        after each transaction so the connection is clean for the next call.
        The caller (sync_all_pending) owns the connection lifecycle.
      - If None (default): the writer opens and closes its own connection —
        the original per-call behaviour.  Dashboard-triggered single syncs
        always call this function without shared_conn.

    1. Parses payload JSON.
    2. Routes based on transaction_type:
       - 'mto' or 'requisition': calls write_mto_transaction()
       - 'receiving'            : calls write_receiving_transaction()
       - 'inventory'            : calls write_inventory_transaction()
    3. On success: marks the row synced in SQLite.
    4. On failure: records attempts + last_error and sets status to 'needs_review'
       (permanent reason, or too many transient failures) or leaves it 'pending'
       for the next pass.
    """
    row_id    = row["id"]
    ttype     = (row["transaction_type"] or "").lower().strip()
    emp_name  = row["employee_name"] if "employee_name" in row.keys() else None
    payload_raw = row["payload"]

    payload = parse_payload(payload_raw)

    # Ensure employee name is available in payload if missing
    if emp_name and not payload.get("employee") and not payload.get("employee_name"):
        payload["employee"] = emp_name

    # Route based on transaction_type
    if ttype in ("mto", "requisition"):
        # Tell the writer which kind this is so a requisition is recorded as
        # fully pulled / Closed rather than an open MTO requirement.
        payload.setdefault("doc_kind", ttype)
        writer_res = write_mto_transaction(payload, shared_conn=shared_conn)
    elif ttype == "receiving":
        writer_res = write_receiving_transaction(payload, shared_conn=shared_conn)
    elif ttype == "inventory":
        writer_res = write_inventory_transaction(payload, shared_conn=shared_conn)
    else:
        writer_res = {
            "success": False,
            "reason": "unknown_type",
            "error": f"Unknown transaction type: '{ttype}'",
        }

    # Access-side identity assigned by the writer on success — the key differs
    # by transaction type (mto/requisition -> mto_doc_id, receiving ->
    # purchdoc_id, inventory -> inventory_log_id).
    access_doc_id = None
    if writer_res.get("success") is True:
        raw_doc_id = (
            writer_res.get("mto_doc_id")
            or writer_res.get("purchdoc_id")
            or writer_res.get("inventory_log_id")
        )
        if raw_doc_id is not None:
            access_doc_id = str(raw_doc_id)

    result: Dict[str, Any] = {
        "queue_id": row_id,
        "transaction_type": ttype,
        "success": writer_res.get("success") is True,
        "access_doc_id": access_doc_id,
        "detail": writer_res,
    }

    if result["success"]:
        result["sqlite_updated"] = mark_row_synced_in_sqlite(row_id, sync_run_id, access_doc_id)
    else:
        # Records status (needs_review vs pending), attempts, last_error.
        result["new_status"] = record_failure_in_sqlite(row_id, result, sync_run_id)

    return result


def _create_sync_log(trigger: str) -> Optional[int]:
    """Open a sync_log row (counts zeroed) and return its id so each processed
    transaction can be stamped with it as the batch runs. Only called once we
    know there's at least one row to process, so no-op ticks never get logged."""
    conn = get_db_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO sync_log (ran_at, trigger, processed, succeeded, failed) "
                "VALUES (?, ?, 0, 0, 0)",
                (datetime.now(timezone.utc).isoformat(), trigger),
            )
            return int(cur.lastrowid)
    except Exception as e:  # noqa: BLE001 - logging must never break a sync
        print(f"[SYNC LOG] could not open run: {e}", file=sys.stderr)
        return None
    finally:
        conn.close()


def _finalize_sync_log(run_id: Optional[int], processed: int, succeeded: int, failed: int) -> None:
    if run_id is None:
        return
    conn = get_db_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE sync_log SET processed = ?, succeeded = ?, failed = ? WHERE id = ?",
                (processed, succeeded, failed, run_id),
            )
    except Exception as e:  # noqa: BLE001 - logging must never break a sync
        print(f"[SYNC LOG] could not finalize run {run_id}: {e}", file=sys.stderr)
    finally:
        conn.close()


def _write_sync_log(processed: int, succeeded: int, failed: int, trigger: str) -> Optional[int]:
    """Insert one already-finished sync_log row in a single call. Kept for CLI
    and tests that just need a completed run in the table; the live batch path
    uses _create_sync_log() + _finalize_sync_log() so it can stamp rows mid-run."""
    run_id = _create_sync_log(trigger)
    _finalize_sync_log(run_id, processed, succeeded, failed)
    return run_id


def sync_all_pending(trigger: str = "manual") -> Dict[str, Any]:
    """
    Fetches all pending transactions from SQLite and processes each in order.
    `trigger` ('manual' | 'auto' | 'cli') is recorded in sync_log.

    BATCH CONNECTION OPTIMISATION
    ─────────────────────────────
    Opens ONE shared pyodbc (Access) connection at the start of the batch and
    passes it to every sync_one_pending() call via shared_conn.  This eliminates
    one full connect+close cycle (~350ms on this machine) per transaction, reducing
    per-transaction cost from ~350ms (one connection per writer call) to ~15-30ms
    (SQL only, no connection overhead).

    FAILURE ISOLATION
    ─────────────────
    A write failure on transaction N (unresolved fields, INSERT error, rollback)
    does NOT affect transaction N+1:
      - The writer always calls conn.rollback() before returning failure, leaving
        the connection in a clean state.
      - The writer's finally block restores conn.autocommit = True, so the
        connection is ready for the next transaction's resolver SELECTs.
      - Subsequent rows are processed normally on the same connection.

    CONNECTION-LEVEL ERROR RECOVERY
    ────────────────────────────────
    If a genuine connection-level error occurs (ODBC driver reports the connection
    itself as broken, not a normal write/rollback failure), the function catches it,
    closes the broken connection, opens a fresh one, and continues the batch.
    A single retry is attempted on the fresh connection; if that also fails the row
    is recorded as failed and processing moves to the next row.

    sync_one_pending() called WITHOUT shared_conn (e.g. from the dashboard or
    CLI sync-one) retains its original per-call connection behaviour.
    """
    # ── Fetch all unsynced rows from SQLite ──────────────────────────────────
    sqlite_conn = get_db_connection()
    try:
        cursor = sqlite_conn.execute(
            "SELECT * FROM pending_transactions WHERE status = 'pending' "
            "ORDER BY created_at ASC, id ASC"
        )
        rows = cursor.fetchall()
    finally:
        sqlite_conn.close()

    print("\n==================================================")
    print(f"SYNC RUNNER: PROCESSING {len(rows)} UNSYNCED TRANSACTIONS")
    print("==================================================")

    if not rows:
        print("No pending unsynced transactions to process.")
        print("==================================================\n")
        # Nothing happened -- don't log a no-op run; the history panel would
        # otherwise fill up with "0/0/0" rows every auto-sync tick.
        return {"total_processed": 0, "succeeded": 0, "failed": 0, "results": []}

    # Open the run row now so every transaction below can point back to it.
    run_id = _create_sync_log(trigger)

    results   = []
    succeeded = 0
    failed    = 0

    # ── Open ONE shared Access connection for the entire batch ───────────────
    access_conn = get_access_connection()  # autocommit=True

    for row in rows:
        row_id = row["id"]
        ttype  = row["transaction_type"]
        print(f"\n-> Processing Queue ID #{row_id} (Type: '{ttype}')...")

        try:
            res = sync_one_pending(row, shared_conn=access_conn, sync_run_id=run_id)

        except Exception as conn_err:
            # ── Connection-level error recovery ──────────────────────────────
            # A normal write failure returns a dict (never raises); an exception
            # here means the pyodbc connection itself is broken.
            print(
                f"   [CONN ERROR] Connection-level failure on Queue ID #{row_id}: {conn_err}. "
                f"Reopening Access connection and retrying...",
                file=sys.stderr
            )
            try:
                access_conn.close()
            except Exception:
                pass

            try:
                access_conn = get_access_connection()
                res = sync_one_pending(row, shared_conn=access_conn, sync_run_id=run_id)
            except Exception as retry_err:
                # Both attempts failed — record as failed and continue the batch
                res = {
                    "queue_id": row_id,
                    "transaction_type": ttype,
                    "success": False,
                    "detail": {"reason": "conn_error", "error": str(retry_err)}
                }

        results.append(res)

        if res["success"]:
            succeeded += 1
            detail  = res.get("detail", {})
            # Header id key differs by transaction type
            doc_id  = detail.get("mto_doc_id") or detail.get("purchdoc_id") or detail.get("inventory_log_id")
            det_ids = detail.get("detail_ids", [])
            print(f"   [SYNC SUCCESS] Access Doc/Log ID: {doc_id}, Detail IDs: {det_ids}")
        else:
            failed += 1
            detail = res.get("detail", {})
            reason = detail.get("reason", "unknown")
            err    = detail.get("error") or detail.get("details")
            print(f"   [SYNC FAILED] Reason: {reason} | Details: {err}")

    # ── Close the shared Access connection at end of batch ───────────────────
    try:
        access_conn.close()
    except Exception:
        pass

    print("\n==================================================")
    print("SYNC RUNNER SUMMARY REPORT")
    print("==================================================")
    print(f"Total Processed: {len(rows)}")
    print(f"Succeeded:       {succeeded}")
    print(f"Failed:          {failed}")
    print("==================================================\n")

    _finalize_sync_log(run_id, len(rows), succeeded, failed)

    return {
        "total_processed": len(rows),
        "succeeded": succeeded,
        "failed": failed,
        "sync_run_id": run_id,
        "results": results
    }


def main():
    parser = argparse.ArgumentParser(
        description="Sync Runner: Integrates SQLite Pending Queue with MS Access Writer"
    )
    parser.add_argument(
        "--sync-all",
        action="store_true",
        help="Process all unsynced transactions from the SQLite queue"
    )
    parser.add_argument(
        "--sync-one",
        type=int,
        metavar="QUEUE_ID",
        help="Process a single pending transaction by its SQLite queue ID"
    )

    args = parser.parse_args()

    if args.sync_one is not None:
        conn = get_db_connection()
        try:
            cur = conn.execute("SELECT * FROM pending_transactions WHERE id = ?", (args.sync_one,))
            row = cur.fetchone()
            if not row:
                print(f"[ERROR] Queue transaction with ID {args.sync_one} not found.")
                sys.exit(1)
            result = sync_one_pending(row)  # No shared_conn — per-call connection
            print(json.dumps(result, indent=2))
        finally:
            conn.close()
        return

    # Default to sync-all if flag set or no args
    sync_all_pending()


if __name__ == "__main__":
    main()
