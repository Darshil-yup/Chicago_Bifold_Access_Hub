import json
import sys
from datetime import datetime, timezone

from database import get_db_connection, init_db
from sync_runner import sync_one_pending, sync_all_pending
from sync_writer import (
    delete_mto_transaction,
    delete_purchasing_transaction,
    delete_inventory_transaction,
)

def setup_module(module):
    init_db()


def insert_test_queue_item(ttype: str, payload: dict, emp_name: str) -> int:
    """Inserts a test row directly into SQLite pending_transactions table."""
    conn = get_db_connection()
    try:
        with conn:
            cur = conn.execute(
                """
                INSERT INTO pending_transactions (transaction_type, payload, employee_name, created_at, synced)
                VALUES (?, ?, ?, ?, 0)
                """,
                (ttype, json.dumps(payload), emp_name, datetime.now(timezone.utc).isoformat())
            )
            return cur.lastrowid
    finally:
        conn.close()

def get_queue_row(queue_id: int):
    conn = get_db_connection()
    try:
        cur = conn.execute("SELECT * FROM pending_transactions WHERE id = ?", (queue_id,))
        return cur.fetchone()
    finally:
        conn.close()

def delete_queue_row(queue_id: int):
    conn = get_db_connection()
    try:
        with conn:
            conn.execute("DELETE FROM pending_transactions WHERE id = ?", (queue_id,))
    finally:
        conn.close()

def test_sync_runner_happy_path():
    print("\n--- Test 1: Sync Runner MTO Happy Path ---")
    payload = {
        "part": "CBF-101GL-DB",
        "employee": "Sunil",
        "project": "1",
        "qty": 3,
        "notes": "TEST_SYNC_RUNNER_RUN"
    }
    queue_id = insert_test_queue_item("mto", payload, "Sunil")
    row = get_queue_row(queue_id)
    assert row["synced"] == 0, "Row should initially be unsynced"

    result = sync_one_pending(row)
    print("Sync Result:", result)
    assert result["success"] is True
    assert result["queue_id"] == queue_id
    mto_doc_id = result["detail"]["mto_doc_id"]

    # Verify SQLite row was marked synced
    updated_row = get_queue_row(queue_id)
    assert updated_row["synced"] == 1, "SQLite row was not marked synced"
    assert updated_row["synced_at"] is not None, "SQLite synced_at timestamp was not set"

    # Clean up Access and SQLite test entries
    delete_mto_transaction(mto_doc_id)
    delete_queue_row(queue_id)
    print("[OK] Test 1 Passed & Cleaned Up Successfully!")

def test_sync_runner_receiving_happy_path():
    print("\n--- Test 2: Sync Runner Receiving Happy Path ---")
    payload = {
        "part": "CBF-101GL-DB",
        "employee": "Sunil",
        "project": "1",
        "doc_type_id": 6,
        "qty": 8,
        "unit_price": 7.50,
        "notes": "TEST_SYNC_RUNNER_RECEIVING"
    }
    queue_id = insert_test_queue_item("receiving", payload, "Sunil")
    row = get_queue_row(queue_id)
    assert row["synced"] == 0, "Row should initially be unsynced"

    result = sync_one_pending(row)
    print("Sync Result:", result)
    assert result["success"] is True
    assert result["queue_id"] == queue_id
    purchdoc_id = result["detail"]["purchdoc_id"]

    # Verify SQLite row was marked synced
    updated_row = get_queue_row(queue_id)
    assert updated_row["synced"] == 1, "SQLite row was not marked synced"
    assert updated_row["synced_at"] is not None, "SQLite synced_at timestamp was not set"

    # Clean up Access and SQLite test entries
    delete_purchasing_transaction(purchdoc_id)
    delete_queue_row(queue_id)
    print("[OK] Test 2 Passed & Cleaned Up Successfully!")

def test_sync_runner_inventory_happy_path():
    print("\n--- Test 3: Sync Runner Inventory Happy Path ---")
    payload = {
        "part": "CBF-101GL-DB",
        "employee": "Sunil",
        "rack": "A",
        "level": 1,
        "bin": "-",
        "quantity": 12,
        "status": "A"
    }
    queue_id = insert_test_queue_item("inventory", payload, "Sunil")
    row = get_queue_row(queue_id)
    assert row["synced"] == 0, "Row should initially be unsynced"

    result = sync_one_pending(row)
    print("Sync Result:", result)
    assert result["success"] is True
    assert result["queue_id"] == queue_id
    inv_id = result["detail"]["inventory_log_id"]

    # Verify SQLite row was marked synced
    updated_row = get_queue_row(queue_id)
    assert updated_row["synced"] == 1, "SQLite row was not marked synced"
    assert updated_row["synced_at"] is not None, "SQLite synced_at timestamp was not set"

    # Clean up Access and SQLite test entries
    delete_inventory_transaction(inv_id)
    delete_queue_row(queue_id)
    print("[OK] Test 3 Passed & Cleaned Up Successfully!")

def test_sync_runner_unresolved_failure():
    print("\n--- Test 4: Sync Runner Unresolved Fields Safety ---")
    payload = {
        "part": "INVALID_PART_9999",
        "employee": "Nobody",
        "project": "999999"
    }
    queue_id = insert_test_queue_item("mto", payload, "Nobody")
    row = get_queue_row(queue_id)

    result = sync_one_pending(row)
    print("Sync Result:", result)
    assert result["success"] is False
    assert result["detail"]["reason"] == "unresolved_fields"

    # Verify SQLite row remains unsynced
    row_after = get_queue_row(queue_id)
    assert row_after["synced"] == 0, "SQLite row was improperly marked synced"
    assert row_after["synced_at"] is None

    # Clean up SQLite test entry
    delete_queue_row(queue_id)
    print("[OK] Test 4 Passed (Unsynced status retained in SQLite)!")

def test_sync_runner_unknown_type():
    print("\n--- Test 5: Sync Runner Unknown Type Safety ---")
    payload = {"part": "CBF-101GL-DB", "qty": 10}
    queue_id = insert_test_queue_item("unknown_custom_type", payload, "Sunil")
    row = get_queue_row(queue_id)

    result = sync_one_pending(row)
    print("Sync Result:", result)
    assert result["success"] is False
    assert result["detail"]["reason"] == "unknown_type"

    # Verify SQLite row remains unsynced
    row_after = get_queue_row(queue_id)
    assert row_after["synced"] == 0

    # Clean up SQLite test entry
    delete_queue_row(queue_id)
    print("[OK] Test 5 Passed (Unknown type handled cleanly)!")


def test_batch_shared_conn_failure_isolation():
    """
    Test 6: Failure isolation with a shared Access connection.

    Creates 10 MTO transactions.  Transaction #5 deliberately raises a write
    error (force_detail_fail) so its header INSERT is rolled back.
    Asserts:
      - Transactions #1–4 and #6–10 all commit successfully on the SAME connection.
      - Transaction #5 returns success=False with rollback_verified=True.
      - The connection remains in a valid, autocommit=True state after the failure
        (subsequent transactions prove this implicitly).
    """
    print("\n--- Test 6: Batch Shared-Connection Failure Isolation ---")
    from sync_writer import write_mto_transaction, delete_mto_transaction
    from access_bridge_test import get_connection

    GOOD_PAYLOAD = {
        "employee": "Brian",
        "project": "1",
        "items": [{"part": "CBF-101GL-DB", "qty": 1}],
        "notes": "TEST_ISOLATION_DELETE_ME",
    }

    # Open ONE shared connection — simulates exactly what sync_all_pending() does
    conn = get_connection()
    committed_ids = []

    try:
        for txn_num in range(1, 11):
            force_fail = (txn_num == 5)
            result = write_mto_transaction(GOOD_PAYLOAD, force_detail_fail=force_fail, shared_conn=conn)

            if txn_num == 5:
                # Transaction #5 must fail and roll back cleanly
                assert result["success"] is False, f"Txn #5 should have failed, got {result}"
                assert result["reason"] == "write_error", f"Unexpected reason: {result.get('reason')}"
                assert result["rollback_verified"] is True, "Rollback was not verified for txn #5"
                print(f"  Txn #5: FAILED as expected, rollback_verified={result['rollback_verified']} [OK]")
            else:
                # All others must commit successfully on the same shared connection
                assert result["success"] is True, \
                    f"Txn #{txn_num} should have succeeded but got: {result}"
                committed_ids.append(result["mto_doc_id"])
                print(f"  Txn #{txn_num}: mto_doc_id={result['mto_doc_id']} [OK]")

        # The connection must still be healthy after the failure — verify with a final SELECT
        try:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM T_MTODocs WHERE Notes = 'TEST_ISOLATION_DELETE_ME'")
            count_in_access = cur.fetchone()[0]
        except Exception as e:
            raise AssertionError(f"Shared connection is no longer usable after failure: {e}")

        assert count_in_access == 9, (
            f"Expected 9 committed rows in Access (txns 1-4 and 6-10), found {count_in_access}"
        )
        print(f"\n  Access row count (should be 9): {count_in_access} [OK]")
        print("  Shared connection remains healthy after txn #5 failure [OK]")

    finally:
        conn.close()
        # Clean up all committed test rows
        for doc_id in committed_ids:
            delete_mto_transaction(doc_id)
        if committed_ids:
            print(f"  Cleaned up {len(committed_ids)} Access test rows.")

    print("[OK] Test 6 Passed (Failure isolation confirmed — 9/10 succeeded, #5 rolled back cleanly)!")


def test_sync_runner_single_call_unaffected():
    """
    Test 7: sync_one_pending() with no shared_conn still uses its own
    per-call connection (original behaviour unchanged).
    """
    print("\n--- Test 7: sync_one_pending() per-call behaviour unchanged ---")
    payload = {
        "part": "CBF-101GL-DB",
        "employee": "Sunil",
        "project": "1",
        "qty": 2,
        "notes": "TEST_SINGLE_CALL_UNCHANGED"
    }
    queue_id = insert_test_queue_item("mto", payload, "Sunil")
    row = get_queue_row(queue_id)

    # Call WITHOUT shared_conn — must open/close its own connection
    result = sync_one_pending(row)
    print("Sync Result:", result)
    assert result["success"] is True, f"Expected success, got {result}"
    mto_doc_id = result["detail"]["mto_doc_id"]

    updated_row = get_queue_row(queue_id)
    assert updated_row["synced"] == 1

    delete_mto_transaction(mto_doc_id)
    delete_queue_row(queue_id)
    print("[OK] Test 7 Passed (sync_one_pending() per-call path unchanged)!")


def main():
    print("==================================================")
    print("RUNNING SYNC RUNNER INTEGRATION TEST SUITE")
    print("==================================================")
    init_db()
    try:
        test_sync_runner_happy_path()
        test_sync_runner_receiving_happy_path()
        test_sync_runner_inventory_happy_path()
        test_sync_runner_unresolved_failure()
        test_sync_runner_unknown_type()
        test_batch_shared_conn_failure_isolation()
        test_sync_runner_single_call_unaffected()
        print("\n==================================================")
        print("ALL 7 SYNC RUNNER INTEGRATION TESTS PASSED CLEANLY!")
        print("==================================================")
    except Exception as e:
        print(f"\n[TEST FAILURE] {e}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()

