import json
import sys
import time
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
    write_timesheet_transaction,
    write_clock_transaction,
)


def parse_payload(payload_raw: Union[str, dict]) -> dict:
    """Parses raw JSON string or dict into a dictionary."""
    if isinstance(payload_raw, dict):
        return payload_raw
    if not payload_raw:
        return {}
    try:
        # Only a JSON object is a payload. json.loads happily returns a str,
        # list or number for valid JSON that is not an object, and every
        # caller below indexes the result like a dict — that surfaced as
        # "'str' object has no attribute 'get'" reported to the owner as a
        # connection error, blaming Access for a malformed row.
        val = json.loads(payload_raw)
        if isinstance(val, dict):
            return val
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


# What each failure reason means to the person reading the dashboard, rather
# than to the code that raised it.
_REASON_TEXT = {
    "unresolved_fields": "Could not be filed in Access",
    "unknown_type": "Unrecognised transaction type",
    "invalid_payload": "The submitted data was incomplete",
    "write_error": "Access rejected the write",
    "locked": "The Access database was in use",
}


def _summarize_failure(res: Dict[str, Any]) -> str:
    """
    A one-line explanation an owner can act on.

    This lands verbatim in the dashboard's queue table, so it used to read
    `unresolved_fields: ["entry 1: project 'Overhead' not found", "entry 1:
    service item 'Shop Work' not found"]` — a JSON array with escaped quotes,
    in a column a non-programmer is meant to scan. The underlying detail is
    kept (it is the actionable part) but unwrapped into plain sentences.
    """
    detail = res.get("detail", {}) or {}
    reason = detail.get("reason", "unknown")
    label = _REASON_TEXT.get(reason, reason.replace("_", " ").capitalize())

    err = detail.get("error")
    if not err:
        d = detail.get("details")
        if isinstance(d, list) and d:
            parts = [x if isinstance(x, str) else json.dumps(x) for x in d]
            err = "; ".join(parts)
        elif d is not None:
            err = json.dumps(d)
    if not err:
        return label
    return f"{label} — {str(err)[:400]}"


def record_failure_in_sqlite(
    queue_id: int, res: Dict[str, Any], sync_run_id: Optional[int] = None,
    count_attempt: bool = True,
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
            previous = row["attempts"] if row else 0
            # A write-through push that met a busy/unreachable Access is not a
            # "failed attempt" in the retry budget's sense - the auto-sync will
            # try again shortly - so it must not walk the row towards
            # needs_review. Permanent reasons (bad data) still count in full.
            attempts = previous + (1 if (count_attempt or reason in PERMANENT_REASONS) else 0)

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

            qrow = None
            if new_status == "needs_review":
                r = conn.execute(
                    "SELECT id, transaction_type, employee_name FROM pending_transactions WHERE id = ?",
                    (queue_id,),
                ).fetchone()
                if r:
                    qrow = dict(r)
    finally:
        conn.close()

    if new_status == "needs_review" and qrow:
        try:
            from mailer import notify
            notify(
                "queue_needs_review",
                {
                    "row_id": qrow["id"],
                    "transaction_type": qrow["transaction_type"],
                    "employee_name": qrow["employee_name"],
                    "error": summary,
                },
                dedupe_key=f"queue_parked:{queue_id}",
                dedupe_window_seconds=1800,
            )
        except Exception:
            pass

    return new_status



import threading as _threading_early

# Timesheet weeks and clock punches are written as "find the row, else insert".
# Two threads can legitimately reach the same queued row at the same moment (the
# write-through push and the periodic auto-sync), and with no unique key on the
# Access side both would find nothing and both insert - which is how one clock
# day ended up with two rows. So these writes go through one lock, and the row's
# status is re-read inside it: the second arrival sees "already synced" and does
# nothing. MTO / receiving / inventory are not touched by write-through at all.
IDEMPOTENT_TYPES = ("timesheet", "clock")
_idem_write_lock = _threading_early.RLock()


_idem_conn = None
_idem_conn_used = 0.0
_IDEM_CONN_MAX_IDLE = 30.0


def _drop_idem_connection() -> None:
    global _idem_conn
    if _idem_conn is not None:
        try:
            _idem_conn.close()
        except Exception:  # noqa: BLE001
            pass
        _idem_conn = None


_idem_idle_timer = None


def _close_if_idle() -> None:
    """Timer callback: let go of the database once the writes have stopped.

    An Access file that someone has open cannot be opened exclusively, so
    Compact & Repair, a design change or the upgrade script would be refused for
    as long as the Hub sat on a connection. Closing it 30 s after the last write
    keeps the Hub out of the way; the next write simply reopens it."""
    import time as _t
    if not _idem_write_lock.acquire(blocking=False):
        _arm_idle_timer()                     # a write is in progress; look again later
        return
    try:
        if _idem_conn is not None and (_t.monotonic() - _idem_conn_used) >= _IDEM_CONN_MAX_IDLE:
            _drop_idem_connection()
    finally:
        _idem_write_lock.release()


def _arm_idle_timer() -> None:
    global _idem_idle_timer
    if _idem_idle_timer is not None:
        _idem_idle_timer.cancel()
    _idem_idle_timer = _threading_early.Timer(_IDEM_CONN_MAX_IDLE + 1.0, _close_if_idle)
    _idem_idle_timer.daemon = True
    _idem_idle_timer.start()


def _idem_connection():
    """The single Access connection for timesheet/clock writes (call under the lock)."""
    import time as _t
    global _idem_conn, _idem_conn_used
    if _idem_conn is not None and (_t.monotonic() - _idem_conn_used) > _IDEM_CONN_MAX_IDLE:
        _drop_idem_connection()
    if _idem_conn is None:
        _idem_conn = get_access_connection()
    _idem_conn_used = _t.monotonic()
    _arm_idle_timer()
    return _idem_conn


def _already_done(queue_id) -> bool:
    """True if this queued row must NOT be written now.

    * synced / discarded: someone else already handled it.
    * GONE from the queue: it was superseded. A worker's next save of the same
      week or punch deletes the still-pending row and queues a complete newer
      one. A sync that picked the old row up before that happened is holding a
      stale snapshot; writing it after the newer row would overwrite the newer
      data (found live: a clock-in-only snapshot written last erased the
      clock-out, so a worker's punch-out silently vanished from Access).
    """
    try:
        conn = get_db_connection()
        try:
            r = conn.execute("SELECT status FROM pending_transactions WHERE id = ?", (queue_id,)).fetchone()
        finally:
            conn.close()
        return r is None or r["status"] in ("synced", "discarded")
    except Exception:  # noqa: BLE001 - when in doubt, do the (idempotent) write
        return False


def sync_one_pending(
    row: Union[dict, Any], shared_conn=None, sync_run_id: Optional[int] = None,
    count_attempt: bool = True,
) -> Dict[str, Any]:
    ttype = (row["transaction_type"] or "").lower().strip()
    if ttype not in IDEMPOTENT_TYPES:
        return _sync_one_pending(row, shared_conn, sync_run_id, count_attempt)
    with _idem_write_lock:
        if _already_done(row["id"]):
            return {"queue_id": row["id"], "transaction_type": ttype, "success": True,
                    "access_doc_id": None, "sqlite_updated": False,
                    "detail": {"success": True, "skipped": "already handled, or superseded by a newer save"}}
        # Always the ONE dedicated connection, never the caller's. Access's engine
        # keeps a read cache per connection and, for about 5 seconds after a commit,
        # a DIFFERENT connection does not see the new row (measured here: a second
        # connection polled a committed insert for 5.1 s before it appeared). A
        # find-then-insert on two connections therefore inserts twice. One
        # connection always sees its own commits.
        try:
            res = _sync_one_pending(row, _idem_connection(), sync_run_id, count_attempt)
        except Exception:
            _drop_idem_connection()
            raise
        if not res.get("success"):
            _drop_idem_connection()      # reopen fresh next time rather than trust a doubtful handle
        return res


def _sync_one_pending(
    row: Union[dict, Any], shared_conn=None, sync_run_id: Optional[int] = None,
    count_attempt: bool = True,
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
       - 'timesheet'            : calls write_timesheet_transaction()
       - 'clock'                : calls write_clock_transaction()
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
    elif ttype == "timesheet":
        # A timesheet week is an upsert keyed by EmpID_YY_WK, so re-syncing the
        # same queue row is harmless - it replaces the week rather than adding
        # hours again. That makes a retry after a lock safe.
        writer_res = write_timesheet_transaction(payload, shared_conn=shared_conn)
    elif ttype == "clock":
        # One row per employee per day, upserted - see write_clock_transaction.
        writer_res = write_clock_transaction(payload, shared_conn=shared_conn)
    else:
        writer_res = {
            "success": False,
            "reason": "unknown_type",
            "error": f"Unknown transaction type: '{ttype}'",
        }

    # Access-side identity assigned by the writer on success — the key differs
    # by transaction type (mto/requisition -> mto_doc_id, receiving ->
    # purchdoc_id, inventory -> inventory_log_id, timesheet -> header_id).
    #
    # Only ever set on success, and never generated here: these are Access
    # AUTOINCREMENT (COUNTER) values that Access itself assigns on INSERT and
    # the writer reads back with @@IDENTITY. A failed row has no id because
    # nothing was inserted — inventing one would point at a document that does
    # not exist, and would collide with the number Access later hands out.
    access_doc_id = None
    if writer_res.get("success") is True:
        raw_doc_id = (
            writer_res.get("mto_doc_id")
            or writer_res.get("purchdoc_id")
            or writer_res.get("inventory_log_id")
            # Timesheet was missing here, so a successful timesheet sync
            # recorded no Access id at all and the console showed "no id" on a
            # row that had in fact been filed.
            or writer_res.get("header_id")
            or writer_res.get("clock_id")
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
        result["sqlite_updated"] = _mark_synced_patiently(row_id, sync_run_id, access_doc_id)
    else:
        # Records status (needs_review vs pending), attempts, last_error.
        result["new_status"] = record_failure_in_sqlite(
            row_id, result, sync_run_id, count_attempt=count_attempt
        )

    return result


def _mark_synced_patiently(row_id, sync_run_id, access_doc_id) -> bool:
    """The Access write is already committed, so a busy local database must not turn into "the connection broke, write it again":
    try the mark a few times and, if it still fails, report it instead of raising into the batch's retry."""
    for attempt in range(4):
        try:
            return mark_row_synced_in_sqlite(row_id, sync_run_id, access_doc_id)
        except Exception as e:  # noqa: BLE001 - sqlite3.OperationalError (locked) and the like
            print(f"   [MARK RETRY] Queue ID #{row_id} written to Access but not marked yet ({e}); try {attempt + 1}/4", file=sys.stderr)
            time.sleep(0.5 * (attempt + 1))
    print(f"   [MARK FAILED] Queue ID #{row_id} IS in Access (doc {access_doc_id}) but still shows pending here: check before syncing again", file=sys.stderr)
    return False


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


_SYNC_ALL_LOCK = _threading_early.Lock()   # one batch at a time: two overlapping batches would both write the same MTO / receiving / inventory row


def sync_all_pending(trigger: str = "manual") -> Dict[str, Any]:
    """Run one batch, or return at once (busy=True, nothing processed) when another batch is already running."""
    if not _SYNC_ALL_LOCK.acquire(blocking=False):
        print(f"SYNC RUNNER: a batch is already running; this {trigger} run does nothing.")
        return {"total_processed": 0, "succeeded": 0, "failed": 0, "results": [], "busy": True}
    try:
        return _sync_all_pending(trigger)
    finally:
        _SYNC_ALL_LOCK.release()


def _sync_all_pending(trigger: str = "manual") -> Dict[str, Any]:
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

    # ── Open ONE shared Access connection for the entire batch ───────────────
    # (before the run row: with Access down this raises, and no empty "0/0/0" run is left in the history)
    access_conn = get_access_connection()  # autocommit=True

    # Open the run row now so every transaction below can point back to it.
    run_id = _create_sync_log(trigger)

    results   = []
    succeeded = 0
    failed    = 0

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


# ── write-through for timesheets and clock punches ──────────────────────────
#
# Access is the system of record for hours and punches. Each save is queued
# first (durable: survives a crash, a locked .accdb, an unmounted share) and
# then pushed to Access immediately, off the request thread, so:
#   * the worker's screen never waits on Access and never shows an Access error;
#   * the write lands in Access within a second in the normal case;
#   * anything Access could not take stays 'pending' and is retried by the
#     auto-sync - without burning its retry budget (count_attempt=False).
#
# Only 'timesheet' and 'clock' rows are touched here. MTO / receiving /
# inventory documents are NOT idempotent, so they stay exclusively with the
# batch sync where one runner owns them.

import logging as _logging
import threading as _threading

_wt_log = _logging.getLogger("hub.writethrough")
WRITE_THROUGH_TYPES = ("timesheet", "clock")

_wt_lock = _threading.Lock()
_wt_dirty = _threading.Event()


def sync_pending_types(types=WRITE_THROUGH_TYPES) -> Dict[str, int]:
    """
    Push every pending row of the given (idempotent) types to Access now.
    Never raises. Returns {"synced": n, "left_pending": n}.
    """
    out = {"synced": 0, "left_pending": 0}
    conn = get_db_connection()
    try:
        marks = ",".join("?" * len(types))
        rows = conn.execute(
            f"SELECT * FROM pending_transactions WHERE status = 'pending' "
            f"AND transaction_type IN ({marks}) ORDER BY created_at ASC, id ASC",
            tuple(types),
        ).fetchall()
    finally:
        conn.close()
    if not rows:
        return out

    try:
        access_conn = get_access_connection()
    except Exception as e:  # noqa: BLE001 - Access down/unmounted: leave rows queued
        _wt_log.warning("write-through: Access unreachable (%s); %d row(s) stay queued",
                        e, len(rows))
        out["left_pending"] = len(rows)
        return out

    try:
        for row in rows:
            try:
                res = sync_one_pending(row, shared_conn=access_conn, count_attempt=False)
            except Exception as e:  # noqa: BLE001
                _wt_log.warning("write-through: queue #%s raised %s", row["id"], e)
                try:
                    access_conn.close()
                except Exception:
                    pass
                try:
                    access_conn = get_access_connection()
                except Exception:
                    out["left_pending"] += 1
                    break
                out["left_pending"] += 1
                continue
            if res.get("success"):
                out["synced"] += 1
                _verify_after_write(row, res)
            else:
                out["left_pending"] += 1
    finally:
        try:
            access_conn.close()
        except Exception:
            pass
    return out


def _verify_after_write(row, res) -> None:
    """Read the just-written record back out of Access and compare it with
    timesheet.db. Logged, never raised: the write already succeeded."""
    try:
        from timesheet_reconcile import verify_queue_row
        verify_queue_row(row, res)
    except Exception as e:  # noqa: BLE001
        _wt_log.warning("write-through: verify skipped for queue #%s: %s", row["id"], e)


def _flush_loop() -> None:
    try:
        while _wt_dirty.is_set():
            _wt_dirty.clear()
            try:
                sync_pending_types()
            except Exception:  # noqa: BLE001
                _wt_log.exception("write-through flush failed")
    finally:
        _wt_lock.release()
        # A save that arrived between the last check and the release.
        if _wt_dirty.is_set():
            flush_async()


def flush_async() -> None:
    """Kick a background push of pending timesheet/clock rows. Coalescing: any
    number of saves during one push cost a single extra pass, not a thread each."""
    if not (config.TS_WRITE_THROUGH and config.ACCESS_DB_PATH):
        return
    _wt_dirty.set()
    if _wt_lock.acquire(blocking=False):
        _threading.Thread(target=_flush_loop, name="ts-write-through", daemon=True).start()
