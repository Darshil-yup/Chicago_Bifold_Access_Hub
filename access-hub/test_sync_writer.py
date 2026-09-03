import sys
from access_bridge_test import get_connection
from sync_writer import (
    write_mto_transaction,
    write_receiving_transaction,
    write_inventory_transaction,
    simulate_crash_after_header,
    delete_mto_transaction,
    delete_purchasing_transaction,
    delete_inventory_transaction,
)

GOOD_MTO_PAYLOAD = {
    "employee": "Sunil",
    "project": "1",
    "items": [
        {"part": "CBF-101GL-DB", "qty": 5},
        {"part": "CBF-101GR-BL", "qty": 3}
    ],
    "notes": "TEST_SYNC_WRITER_MULTI_MTO"
}

BAD_PAYLOAD = {
    "employee": "Nobody_Special",
    "project": "999999",
    "items": [
        {"part": "NONEXISTENT_PART_99999", "qty": 5}
    ]
}

GOOD_RECEIVING_PAYLOAD = {
    "employee": "Sunil",
    "project": "1",
    "doc_type_id": 6,
    "items": [
        {"part": "CBF-101GL-DB", "qty": 10, "unit_price": 5.00},
        {"part": "CBF-101GR-BL", "qty": 4, "unit_price": 7.50}
    ],
    "notes": "TEST_RECEIVING_MULTI_RUN"
}

GOOD_INVENTORY_PAYLOAD = {
    "part": "CBF-101GL-DB",
    "employee": "Darshil",      # distinct from MTO/receiving payloads to catch hardcoding bugs
    "rack": "A",
    "level": 1,
    "bin": "-",
    "quantity": 6,
    # no 'status' key — exercises the NULL default path
    "recording_date": "2025-11-15",  # fixed date to assert Inventory_Date is date-only and matches
}

BAD_INVENTORY_PAYLOAD = {
    "part": "NONEXISTENT_PART_99999",
    "employee": "Nobody_Special",
    "rack": "ZZZ",
    "level": 99,
    "bin": "X"
}

def verify_mto_record_counts(mto_doc_id: int):
    """Returns (header_count, detail_count) for a given MTO doc ID."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM T_MTODocs WHERE ID = ?", (mto_doc_id,))
        h_cnt = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM T_MTODocDetails WHERE MTODoc_ID = ?", (mto_doc_id,))
        d_cnt = cur.fetchone()[0]
        return h_cnt, d_cnt
    finally:
        conn.close()

def verify_purchasing_record_counts(purchdoc_id: int):
    """Returns (header_count, detail_count) for a given Purchasing doc ID."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM T_PurchasingDocs WHERE ID = ?", (purchdoc_id,))
        h_cnt = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM T_PurchaseDocDetails WHERE PurchDoc_ID = ?", (purchdoc_id,))
        d_cnt = cur.fetchone()[0]
        return h_cnt, d_cnt
    finally:
        conn.close()

def verify_inventory_record_count(inventory_log_id: int) -> int:
    """Returns row count for a given Inventory Log ID."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM T_InventoryLog WHERE ID = ?", (inventory_log_id,))
        return cur.fetchone()[0]
    finally:
        conn.close()

def test_a_happy_path():
    print("\n--- Test A: Happy Path Multi-Item MTO Write ---")
    result = write_mto_transaction(GOOD_MTO_PAYLOAD)
    print("Result:", result)
    assert result["success"] is True, f"Expected success, got {result}"
    mto_doc_id = result["mto_doc_id"]
    detail_ids = result["detail_ids"]
    assert mto_doc_id > 0, "Invalid mto_doc_id"
    assert len(detail_ids) == 2, f"Expected 2 detail_ids, got {len(detail_ids)}"

    # Verify rows exist in Access
    h_cnt, d_cnt = verify_mto_record_counts(mto_doc_id)
    print(f"Verified in Access: {h_cnt} header row, {d_cnt} detail row(s).")
    assert h_cnt == 1, "Header row missing in T_MTODocs"
    assert d_cnt == 2, "Detail rows count mismatch in T_MTODocDetails"

    # Clean up test rows
    cleaned = delete_mto_transaction(mto_doc_id)
    assert cleaned is True, "Failed to clean up test rows"
    h_cnt_after, d_cnt_after = verify_mto_record_counts(mto_doc_id)
    assert h_cnt_after == 0 and d_cnt_after == 0, "Test rows still present after cleanup"
    print("[OK] Test A Passed & Cleaned Up Successfully!")

def test_a2_multi_item_mto_verification():
    print("\n--- Test A2: Explicit 2-Item MTO Verification ---")
    payload = {
        "employee": "Sunil",
        "project": "1",
        "items": [
            {"part": "CBF-101GL-DB", "qty": 4, "item_no": 1},
            {"part": "CBF-101GR-BL", "qty": 7, "item_no": 2}
        ],
        "notes": "TEST_A2_EXPLICIT_MULTI"
    }
    result = write_mto_transaction(payload)
    print("Result:", result)
    assert result["success"] is True
    mto_doc_id = result["mto_doc_id"]
    detail_ids = result["detail_ids"]
    assert len(detail_ids) == 2

    # Query details directly from Access
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT Item_No, Part_ID, Requested_Qty FROM T_MTODocDetails WHERE MTODoc_ID = ? ORDER BY Item_No", (mto_doc_id,))
        rows = cur.fetchall()
        assert len(rows) == 2
        assert rows[0][0] == 1 and rows[0][1] == 2 and rows[0][2] == 4
        assert rows[1][0] == 2 and rows[1][1] == 1191 and rows[1][2] == 7
        print(f"Verified Detail Rows in Access: Row 1 (Part {rows[0][1]}, Qty {rows[0][2]}), Row 2 (Part {rows[1][1]}, Qty {rows[1][2]})")
    finally:
        conn.close()

    # Clean up
    delete_mto_transaction(mto_doc_id)
    h_cnt, d_cnt = verify_mto_record_counts(mto_doc_id)
    assert h_cnt == 0 and d_cnt == 0
    print("[OK] Test A2 Passed & Cleaned Up Successfully!")

def test_a3_requisition_is_fully_pulled_and_closed():
    """A requisition (doc_kind='requisition') -> Pulled_Qty == Requested_Qty, Doc_Status 'Closed'."""
    print("\n--- Test A3: Requisition doc_kind ---")
    payload = {
        "employee": "Sunil",
        "project": "1",
        "doc_kind": "requisition",
        "items": [
            {"part": "CBF-101GL-DB", "qty": 6, "item_no": 1},
            {"part": "CBF-101GR-BL", "qty": 2, "item_no": 2},
        ],
        "notes": "TEST_A3_REQUISITION",
    }
    result = write_mto_transaction(payload)
    print("Result:", result)
    assert result["success"] is True
    mto_doc_id = result["mto_doc_id"]

    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT Doc_Status FROM T_MTODocs WHERE ID = ?", (mto_doc_id,))
        assert cur.fetchone()[0] == "Closed", "Requisition header should be Closed"
        cur.execute(
            "SELECT Requested_Qty, Pulled_Qty FROM T_MTODocDetails "
            "WHERE MTODoc_ID = ? ORDER BY Item_No",
            (mto_doc_id,),
        )
        rows = [tuple(r) for r in cur.fetchall()]
        assert rows == [(6, 6), (2, 2)], f"Pulled_Qty should equal Requested_Qty, got {rows}"
        print("Verified: Doc_Status=Closed, Pulled_Qty == Requested_Qty for both lines")
    finally:
        conn.close()

    delete_mto_transaction(mto_doc_id)
    h_cnt, d_cnt = verify_mto_record_counts(mto_doc_id)
    assert h_cnt == 0 and d_cnt == 0
    print("[OK] Test A3 Passed & Cleaned Up Successfully!")


def test_a4_mto_still_defaults_to_open_zero_pulled():
    """Regression: a plain MTO (no doc_kind) keeps Pulled_Qty 0 and Doc_Status 'Open'."""
    print("\n--- Test A4: MTO default unchanged ---")
    result = write_mto_transaction({
        "employee": "Sunil",
        "project": "1",
        "items": [{"part": "CBF-101GL-DB", "qty": 5, "item_no": 1}],
        "notes": "TEST_A4_MTO_DEFAULT",
    })
    assert result["success"] is True
    mto_doc_id = result["mto_doc_id"]
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT Doc_Status FROM T_MTODocs WHERE ID = ?", (mto_doc_id,))
        assert cur.fetchone()[0] == "Open"
        cur.execute("SELECT Requested_Qty, Pulled_Qty FROM T_MTODocDetails WHERE MTODoc_ID = ?", (mto_doc_id,))
        assert tuple(cur.fetchone()) == (5, 0)
    finally:
        conn.close()
    delete_mto_transaction(mto_doc_id)
    print("[OK] Test A4 Passed & Cleaned Up Successfully!")


def test_b_unresolved_fields_abort():
    print("\n--- Test B: Unresolved Fields Safety Check ---")
    result = write_mto_transaction(BAD_PAYLOAD)
    print("Result:", result)
    assert result["success"] is False
    assert result["reason"] == "unresolved_fields"
    assert len(result["details"]) == 3
    print("[OK] Test B Passed (Aborted without touching Access)!")

def test_c_rollback_on_failure():
    print("\n--- Test C: Transaction Rollback on Failure ---")
    result = write_mto_transaction(GOOD_MTO_PAYLOAD, force_detail_fail=True)
    print("Result:", result)
    assert result["success"] is False
    assert result["reason"] == "write_error"
    assert result["rollback_verified"] is True
    print("[OK] Test C Passed (Rollback verified; no partial rows committed)!")

def test_d_simulate_crash_and_cleanup():
    print("\n--- Test D: Orphaned Header Simulation & Cleanup ---")
    result = simulate_crash_after_header(GOOD_MTO_PAYLOAD)
    print("Result:", result)
    assert result["success"] is True
    orphaned_id = result["orphaned_header_id"]

    h_cnt, d_cnt = verify_mto_record_counts(orphaned_id)
    print(f"Verified Orphaned State in Access: {h_cnt} header row, {d_cnt} detail rows.")
    assert h_cnt == 1, "Header was not created"
    assert d_cnt == 0, "Details unexpectedly exist"

    # Clean up
    delete_mto_transaction(orphaned_id)
    h_cnt_after, _ = verify_mto_record_counts(orphaned_id)
    assert h_cnt_after == 0
    print("[OK] Test D Passed & Cleaned Up Successfully!")

def test_e_receiving_happy_path():
    print("\n--- Test E: Happy Path Receiving Write (Multi-Item) ---")
    result = write_receiving_transaction(GOOD_RECEIVING_PAYLOAD)
    print("Result:", result)
    assert result["success"] is True, f"Expected success, got {result}"
    purchdoc_id = result["purchdoc_id"]
    detail_ids = result["detail_ids"]
    assert purchdoc_id > 0, "Invalid purchdoc_id"
    assert len(detail_ids) == 2, f"Expected 2 detail_ids, got {len(detail_ids)}"

    # Verify rows exist in Access
    h_cnt, d_cnt = verify_purchasing_record_counts(purchdoc_id)
    print(f"Verified in Access: {h_cnt} header row, {d_cnt} detail row(s).")
    assert h_cnt == 1, "Header row missing in T_PurchasingDocs"
    assert d_cnt == 2, "Expected 2 detail rows in T_PurchaseDocDetails"

    # Clean up test rows
    cleaned = delete_purchasing_transaction(purchdoc_id)
    assert cleaned is True, "Failed to clean up test purchasing rows"
    h_cnt_after, d_cnt_after = verify_purchasing_record_counts(purchdoc_id)
    assert h_cnt_after == 0 and d_cnt_after == 0, "Purchasing test rows still present after cleanup"
    print("[OK] Test E Passed & Cleaned Up Successfully!")

def test_f_receiving_default_doctype_success():
    print("\n--- Test F: Receiving Default DocType_ID (6) Verification ---")
    no_doctype_payload = {
        "part": "CBF-101GL-DB",
        "employee": "Sunil",
        "project": "1",
        "qty": 10
    }
    result = write_receiving_transaction(no_doctype_payload)
    print("Result:", result)
    assert result["success"] is True, f"Expected success with default DocType_ID=6, got {result}"
    purchdoc_id = result["purchdoc_id"]

    # Verify in Access that DocType_ID is 6
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT DocType_ID FROM T_PurchasingDocs WHERE ID = ?", (purchdoc_id,))
        row = cur.fetchone()
        assert row is not None and row[0] == 6, f"Expected DocType_ID=6, got {row[0] if row else None}"
    finally:
        conn.close()

    # Clean up
    delete_purchasing_transaction(purchdoc_id)
    print("[OK] Test F Passed (Default DocType_ID=6 applied and verified in Access)!")

def test_g_receiving_rollback_on_failure():
    print("\n--- Test G: Receiving Transaction Rollback on Failure ---")
    result = write_receiving_transaction(GOOD_RECEIVING_PAYLOAD, force_detail_fail=True)
    print("Result:", result)
    assert result["success"] is False
    assert result["reason"] == "write_error"
    assert result["rollback_verified"] is True
    print("[OK] Test G Passed (Rollback verified; no partial rows committed)!")

def test_h_inventory_happy_path():
    print("\n--- Test H: Happy Path Inventory Write (Inventory_Date, CreatedBy, Status, Location_Status) ---")
    result = write_inventory_transaction(GOOD_INVENTORY_PAYLOAD)
    print("Result:", result)
    assert result["success"] is True, f"Expected success, got {result}"
    inv_id = result["inventory_log_id"]
    assert inv_id > 0, "Invalid inventory_log_id returned"

    # Verify row exists in Access and check all four fixed fields
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT Inventory_Date, CreatedBy, Status, Location_Status FROM T_InventoryLog WHERE ID = ?",
            (inv_id,)
        )
        row = cur.fetchone()
        assert row is not None, f"Row ID {inv_id} not found in T_InventoryLog"
        inv_date, created_by, status_val, loc_status_val = row[0], row[1], row[2], row[3]

        # Inventory_Date must have no time component (all zeros)
        assert inv_date.hour == 0 and inv_date.minute == 0 and inv_date.second == 0, (
            f"Inventory_Date has a time component: {inv_date!r} — must be midnight (00:00:00)"
        )
        expected_date = "2025-11-15"
        written_date_str = inv_date.strftime("%Y-%m-%d")
        assert written_date_str == expected_date, (
            f"Inventory_Date mismatch: expected '{expected_date}', got '{written_date_str}'"
        )
        print(f"Verified Inventory_Date: {inv_date!r} (matches recording_date '{expected_date}', midnight-normalized)")

        # CreatedBy must be the employee from the payload, not a hardcoded name
        expected_employee = GOOD_INVENTORY_PAYLOAD["employee"]  # 'Darshil'
        assert created_by == expected_employee, (
            f"CreatedBy mismatch: expected '{expected_employee}', got '{created_by}'"
        )
        print(f"Verified CreatedBy: '{created_by}' (matches payload employee '{expected_employee}')")

        # Status must be NULL when not provided in payload
        assert status_val is None, (
            f"Status should be NULL for a default write, got '{status_val}'"
        )
        print(f"Verified Status: NULL (correct default — client's recent rows have this field blank)")

        # Location_Status must default to 'Active', not 'Obsolete'
        assert loc_status_val == "Active", (
            f"Location_Status should default to 'Active', got '{loc_status_val}'"
        )
        print(f"Verified Location_Status: '{loc_status_val}' (correct default — matches client's predominant live data)")

    finally:
        conn.close()

    # Verify presence then clean up
    cnt = verify_inventory_record_count(inv_id)
    assert cnt == 1, "Inventory row missing in T_InventoryLog"

    cleaned = delete_inventory_transaction(inv_id)
    assert cleaned is True, "Failed to clean up inventory test row"
    cnt_after = verify_inventory_record_count(inv_id)
    assert cnt_after == 0, "Inventory test row still present after cleanup"
    print("[OK] Test H Passed & Cleaned Up Successfully!")


def test_h2_inventory_date_fallback_to_midnight():
    print("\n--- Test H2: Inventory_Date fallback to today at midnight (no recording_date) ---")
    from datetime import date as date_type
    payload_no_date = {
        "part": "CBF-101GL-DB",
        "employee": "Darshil",
        "rack": "A",
        "level": 1,
        "bin": "-",
        "quantity": 3,
        # no 'status' key — NULL default
        # no recording_date key — falls back to today at midnight
    }
    result = write_inventory_transaction(payload_no_date)
    print("Result:", result)
    assert result["success"] is True, f"Expected success, got {result}"
    inv_id = result["inventory_log_id"]

    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT Inventory_Date FROM T_InventoryLog WHERE ID = ?", (inv_id,))
        row = cur.fetchone()
        assert row is not None
        inv_date = row[0]

        # Must have no time component
        assert inv_date.hour == 0 and inv_date.minute == 0 and inv_date.second == 0, (
            f"Fallback Inventory_Date has a time component: {inv_date!r} — must be midnight"
        )

        # Must be today's date
        today_str = date_type.today().strftime("%Y-%m-%d")
        written_str = inv_date.strftime("%Y-%m-%d")
        assert written_str == today_str, (
            f"Fallback Inventory_Date date mismatch: expected today '{today_str}', got '{written_str}'"
        )
        print(f"Verified fallback Inventory_Date: {inv_date!r} = today ({today_str}) at midnight")
    finally:
        conn.close()

    delete_inventory_transaction(inv_id)
    print("[OK] Test H2 Passed & Cleaned Up Successfully!")

def test_i_inventory_unresolved_fields_abort():
    print("\n--- Test I: Inventory Unresolved Fields Safety Check ---")
    result = write_inventory_transaction(BAD_INVENTORY_PAYLOAD)
    print("Result:", result)
    assert result["success"] is False
    assert result["reason"] == "unresolved_fields"
    unresolved_field_names = [d["field"] for d in result["details"]]
    assert "part_id" in unresolved_field_names
    assert "user_id" in unresolved_field_names
    assert "location_id" in unresolved_field_names
    print("[OK] Test I Passed (Aborted without touching Access)!")

def test_j_inventory_rollback_on_failure():
    print("\n--- Test J: Inventory Transaction Rollback on Failure ---")
    result = write_inventory_transaction(GOOD_INVENTORY_PAYLOAD, force_fail=True)
    print("Result:", result)
    assert result["success"] is False
    assert result["reason"] == "write_error"
    assert result["rollback_verified"] is True
    print("[OK] Test J Passed (Rollback verified; no row committed)!")

def test_k_lock_error_signatures():
    print("\n--- TEST K: ACCESS LOCK ERROR SIGNATURE RECOGNITION ---")
    from sync_writer import is_access_lock_error

    lock_samples = [
        Exception("Could not update; currently locked by user 'Admin' on machine 'DESKTOP'."),
        Exception("Table 'T_MTODocs' is locked."),
        Exception("Cannot use 'Z:\\Database\\DBMS_be.accdb'; file already in use. Error 3045."),
        Exception("Couldn't save; currently locked by another user (Error 3186)"),
        Exception("The Microsoft Access database engine stopped the process because you and another user are attempting to change the same data at the same time. Error 3197"),
        Exception("Deadlock detected during transaction lock acquisition.")
    ]

    for exc in lock_samples:
        assert is_access_lock_error(exc) is True, f"Failed to identify lock error: {exc}"

    non_lock_samples = [
        Exception("Syntax error in INSERT INTO statement."),
        Exception("Null pointer reference in parameter 1"),
        Exception("Table 'NonexistentTable' not found.")
    ]

    for exc in non_lock_samples:
        assert is_access_lock_error(exc) is False, f"False positive lock identification on: {exc}"

    print("[OK] Test K Passed (All lock error signatures correctly recognized)!")

def main():
    print("==================================================")
    print("RUNNING SYNC WRITER SAFETY & INTEGRITY TEST SUITE")
    print("==================================================")
    try:
        test_a_happy_path()
        test_a2_multi_item_mto_verification()
        test_b_unresolved_fields_abort()
        test_c_rollback_on_failure()
        test_d_simulate_crash_and_cleanup()
        test_e_receiving_happy_path()
        test_f_receiving_default_doctype_success()
        test_g_receiving_rollback_on_failure()
        test_h_inventory_happy_path()
        test_h2_inventory_date_fallback_to_midnight()
        test_i_inventory_unresolved_fields_abort()
        test_j_inventory_rollback_on_failure()
        test_k_lock_error_signatures()
        print("\n==================================================")
        print("ALL 13 SYNC WRITER TESTS PASSED CLEANLY!")
        print("==================================================")
    except Exception as e:
        print(f"\n[TEST FAILURE] {e}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()
