"""
Rigorous per-column fill verification for Hub-written Access rows.

Why this exists
---------------
"Many of the column rows I have seen were empty in Hub-recorded transactions."

That is partly true and partly expected, and this test makes the line explicit
and enforced. For every transaction type it:

  1. pushes a fully-populated payload through the REAL sync path
     (sync_one_pending -> write_*_transaction) into the live Access DB,
  2. reads the inserted row(s) back by their returned id,
  3. asserts every column the writer is supposed to fill holds the EXACT value
     that was submitted (right FK, right qty, right string — not just "not null"),
  4. asserts the columns that came back blank are ONLY the ones on a reviewed
     "blank on create" allow-list — so a regression that drops a real field,
     or a schema change that adds a column we should be filling, fails here,
  5. prints a readable fill table per Access table, and a list of columns the
     mobile app does not currently send (product gaps, not bugs),
  6. deletes everything it created (Access rows + queue row).

Marked `access` (needs the live .accdb). Run it on its own with output:

    pytest -m access test_access_column_fill.py -s
"""
import json
from datetime import datetime

import pytest

from access_bridge_test import get_connection
from database import get_db_connection, init_db
from resolvers import resolve_part_id, resolve_user_id, resolve_project_id, resolve_location_id
from sync_runner import sync_one_pending
from sync_writer import (
    delete_mto_transaction,
    delete_purchasing_transaction,
    delete_inventory_transaction,
)

pytestmark = pytest.mark.access

# Known-resolvable reference data on the dev Access DB (same as test_sync_writer.py).
EMP = "Darshil"
PROJECT = "1"
PART_A = "CBF-101GL-DB"
PART_B = "CBF-101GR-BL"
INV_RACK, INV_LEVEL, INV_BIN = "A", 1, "-"

_FILLED = "filled"      # writer must set this, and to the exact value we assert
_BLANK = "blank"        # allowed to be NULL right after a Hub create — reason given
_AUTO = "auto"          # DB-assigned (identity / not our concern)


# ─────────────────────────── helpers ───────────────────────────

def _enqueue(ttype: str, payload: dict) -> int:
    """Insert a real pending_transactions row the way /api/queue does; return its id."""
    init_db()
    conn = get_db_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO pending_transactions (transaction_type, payload, employee_name, "
                "created_at, synced, status) VALUES (?, ?, ?, ?, 0, 'pending')",
                (ttype, json.dumps(payload), EMP, datetime.utcnow().isoformat()),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def _queue_row(qid: int):
    conn = get_db_connection()
    try:
        return conn.execute("SELECT * FROM pending_transactions WHERE id = ?", (qid,)).fetchone()
    finally:
        conn.close()


def _delete_queue_row(qid: int) -> None:
    conn = get_db_connection()
    try:
        with conn:
            conn.execute("DELETE FROM pending_transactions WHERE id = ?", (qid,))
    finally:
        conn.close()


def _row_as_dict(table: str, where_col: str, where_val) -> dict:
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(f"SELECT * FROM {table} WHERE {where_col} = ?", (where_val,))
        names = [d[0] for d in cur.description]
        row = cur.fetchone()
        assert row is not None, f"No row in {table} where {where_col} = {where_val!r}"
        return dict(zip(names, row))
    finally:
        conn.close()


def _rows_as_dicts(table: str, where_col: str, where_val, order_by: str) -> list[dict]:
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(f"SELECT * FROM {table} WHERE {where_col} = ? ORDER BY {order_by}", (where_val,))
        names = [d[0] for d in cur.description]
        return [dict(zip(names, r)) for r in cur.fetchall()]
    finally:
        conn.close()


def _norm(v):
    """Compare loosely across the int/float/Decimal drift the ACE driver introduces."""
    if isinstance(v, (int, float)):
        return float(v)
    try:
        from decimal import Decimal
        if isinstance(v, Decimal):
            return float(v)
    except Exception:
        pass
    return v


def _is_blankish(v) -> bool:
    """
    "Not meaningfully populated by the Hub write." Access fills some columns with
    its own defaults instead of NULL: 0 for unselected numeric/combo-box FKs,
    '' for empty memo/attachment fields. All of those count as blank here.
    """
    if v is None:
        return True
    if isinstance(v, str):
        return v.strip() == ""
    if isinstance(v, (int, float)):
        return float(v) == 0.0
    try:
        from decimal import Decimal
        if isinstance(v, Decimal):
            return float(v) == 0.0
    except Exception:
        pass
    return False


def assert_date_only(row: dict, col: str, table: str) -> list[str]:
    """Business/document date columns must carry no time component — a time
    breaks the date filters on the client's Access list forms."""
    v = row[col]
    if not isinstance(v, datetime):
        return [f"{table}.{col} is not a datetime: {v!r}"]
    if (v.hour, v.minute, v.second, v.microsecond) != (0, 0, 0, 0):
        return [
            f"{table}.{col} = {v!r} carries a time component — must be date-only "
            f"or Access date filters on this column will not match"
        ]
    return []


def audit_table(table: str, row: dict, spec: dict[str, tuple]) -> list[str]:
    """
    spec maps EVERY column of `table` to one of:
        (_FILLED, expected)   -> must be non-null and == expected  (expected None -> only non-null)
        (_BLANK, "reason")    -> must be NULL (documented blank-on-create)
        (_AUTO, None)         -> ignored (identity etc.)
    Returns a list of failure strings (empty = pass). Also prints a fill table.
    """
    failures: list[str] = []
    schema_cols = set(row.keys())
    spec_cols = set(spec.keys())

    missing_from_spec = schema_cols - spec_cols
    if missing_from_spec:
        failures.append(
            f"{table}: columns exist in Access but are not classified in this test "
            f"(add them to the spec as _FILLED or _BLANK): {sorted(missing_from_spec)}"
        )
    missing_from_schema = spec_cols - schema_cols
    if missing_from_schema:
        failures.append(
            f"{table}: spec names columns that no longer exist in Access "
            f"(schema changed): {sorted(missing_from_schema)}"
        )

    print(f"\n  {table} — column fill after a Hub write")
    for col in row.keys():
        val = row[col]
        kind, arg = spec.get(col, (None, None))
        tag = ""
        if kind == _AUTO:
            tag = "auto"
        elif kind == _BLANK:
            if _is_blankish(val):
                tag = f"blank ({arg})" + ("" if val is None else f" [Access default {val!r}]")
            else:
                failures.append(
                    f"{table}.{col} was expected BLANK on create ({arg}) but came back {val!r}"
                )
                tag = f"UNEXPECTED VALUE {val!r}  <-- FAIL"
        elif kind == _FILLED:
            if val is None:
                failures.append(
                    f"{table}.{col} is EMPTY — the writer is supposed to fill it "
                    f"(expected {arg!r})"
                )
                tag = "EMPTY  <-- FAIL"
            elif arg is not None and _norm(val) != _norm(arg):
                failures.append(
                    f"{table}.{col} = {val!r} but the submitted value was {arg!r}"
                )
                tag = f"WRONG (got {val!r}, want {arg!r})  <-- FAIL"
            else:
                tag = "OK"
        shown = "-" if val is None else (val if not isinstance(val, str) else f'"{val}"')
        print(f"    {col:<20} {str(shown):<24} {tag}")
    return failures


# ─────────────────────────── MTO (T_MTODocs + T_MTODocDetails) ───────────────────────────

def test_mto_fills_every_expected_column():
    """Payload shaped exactly like app/transactions/mto.tsx sends, plus notes."""
    uid = resolve_user_id(EMP)
    pid = resolve_project_id(PROJECT)
    part_a, part_b = resolve_part_id(PART_A), resolve_part_id(PART_B)
    assert uid and pid and part_a and part_b, "reference data did not resolve"

    payload = {
        "employee": EMP,
        "project": PROJECT,
        "items": [
            {"part": PART_A, "qty": 5, "pulled_qty": 2},
            {"part": PART_B, "qty": 3, "pulled_qty": 0},
        ],
        "notes": "TEST_COLFILL_MTO",
    }
    qid = _enqueue("mto", payload)
    res = sync_one_pending(_queue_row(qid))
    assert res["success"] is True, res
    doc_id = res["detail"]["mto_doc_id"]

    try:
        hdr = _row_as_dict("T_MTODocs", "ID", doc_id)
        header_spec = {
            "ID": (_AUTO, None),
            "Project_ID": (_FILLED, pid),
            "RequestedBy_ID": (_FILLED, uid),
            "PulledBy_ID": (_FILLED, uid),
            "Request_Date": (_FILLED, None),
            "DateCreated": (_FILLED, None),
            "CreatedBy": (_FILLED, EMP),
            "Notes": (_FILLED, "TEST_COLFILL_MTO"),
            "Doc_Status": (_FILLED, "Open"),          # plain MTO stays Open
            "Pulled_Date": (_BLANK, "set when the doc is actually pulled/closed"),
            "Documents": (_BLANK, "attachment blob, added later in Access"),
            "DateModified": (_BLANK, "only set on edit"),
            "ModifiedBy": (_BLANK, "only set on edit"),
        }
        fails = audit_table("T_MTODocs", hdr, header_spec)
        fails += assert_date_only(hdr, "Request_Date", "T_MTODocs")
        # DateCreated is the audit trail and must KEEP its full timestamp.
        assert abs((datetime.now() - hdr["DateCreated"]).total_seconds()) < 600, (
            f"DateCreated should be an audit timestamp near now, got {hdr['DateCreated']!r}"
        )

        details = _rows_as_dicts("T_MTODocDetails", "MTODoc_ID", doc_id, "Item_No")
        assert len(details) == 2, f"expected 2 detail rows, got {len(details)}"
        expect = [
            {"Item_No": 1, "Part_ID": part_a, "Requested_Qty": 5, "Pulled_Qty": 2},
            {"Item_No": 2, "Part_ID": part_b, "Requested_Qty": 3, "Pulled_Qty": 0},
        ]
        for d, e in zip(details, expect):
            detail_spec = {
                "ID": (_AUTO, None),
                "MTODoc_ID": (_FILLED, doc_id),
                "Item_No": (_FILLED, e["Item_No"]),
                "Part_ID": (_FILLED, e["Part_ID"]),
                "Requested_Qty": (_FILLED, e["Requested_Qty"]),
                "Pulled_Qty": (_FILLED, e["Pulled_Qty"]),
                "RequestedBy_ID": (_FILLED, uid),
                "PulledBy_ID": (_FILLED, uid),
                "Request_Date": (_FILLED, None),
                "DateCreated": (_FILLED, None),
                "CreatedBy": (_FILLED, EMP),
                "Notes": (_FILLED, "TEST_COLFILL_MTO"),
                "Size": (_BLANK, "app has no size field; part carries its own"),
                "UOM_ID": (_BLANK, "app does not capture unit of measure"),
                "Expected_Date": (_BLANK, "app does not capture an expected date"),
                "Pulled_Date": (_BLANK, "set when the line is pulled"),
                "DateModified": (_BLANK, "only set on edit"),
                "ModifiedBy": (_BLANK, "only set on edit"),
            }
            fails += audit_table(f"T_MTODocDetails[item {e['Item_No']}]", d, detail_spec)
            fails += assert_date_only(d, "Request_Date", "T_MTODocDetails")

        assert not fails, "\n - " + "\n - ".join(fails)
    finally:
        delete_mto_transaction(doc_id)
        _delete_queue_row(qid)


def test_requisition_sets_pulled_and_closed_columns():
    """A requisition must land Pulled_Qty == Requested_Qty, Doc_Status Closed,
    and a date-only Pulled_Date on both header and detail — a doc we mark fully
    pulled and closed should not leave the client's Pulled Date column blank."""
    payload = {
        "employee": EMP,
        "project": PROJECT,
        "items": [{"part": PART_A, "qty": 4}],
    }
    qid = _enqueue("requisition", payload)   # sync_one_pending injects doc_kind='requisition'
    res = sync_one_pending(_queue_row(qid))
    assert res["success"] is True, res
    doc_id = res["detail"]["mto_doc_id"]
    try:
        hdr = _row_as_dict("T_MTODocs", "ID", doc_id)
        assert hdr["Doc_Status"] == "Closed", f"requisition Doc_Status = {hdr['Doc_Status']!r}"
        d = _rows_as_dicts("T_MTODocDetails", "MTODoc_ID", doc_id, "Item_No")[0]
        assert _norm(d["Requested_Qty"]) == 4.0
        assert _norm(d["Pulled_Qty"]) == 4.0, (
            f"requisition Pulled_Qty should equal Requested_Qty, got {d['Pulled_Qty']!r}"
        )

        fails = []
        for row, table in ((hdr, "T_MTODocs"), (d, "T_MTODocDetails")):
            for col in ("Request_Date", "Pulled_Date"):
                if row[col] is None:
                    fails.append(f"{table}.{col} is blank on a Closed / fully-pulled requisition")
                else:
                    fails += assert_date_only(row, col, table)
        assert hdr["Request_Date"] == hdr["Pulled_Date"], (
            "a requisition is pulled the same day it is requested"
        )
        assert not fails, "\n - " + "\n - ".join(fails)
        print(
            f"\n  requisition #{doc_id}: Doc_Status=Closed, Requested_Qty=4, Pulled_Qty=4, "
            f"Request_Date=Pulled_Date={hdr['Request_Date'].date()} (date-only)  OK"
        )
    finally:
        delete_mto_transaction(doc_id)
        _delete_queue_row(qid)


# ─────────────────────────── Receiving (T_PurchasingDocs + T_PurchaseDocDetails) ───────────────────────────

def test_receiving_fills_every_expected_column():
    """Payload richer than the app (adds po_no, unit_price, notes) so the full set
    of writer-supported columns is verified to round-trip."""
    uid = resolve_user_id(EMP)
    pid = resolve_project_id(PROJECT)
    part_a = resolve_part_id(PART_A)
    assert uid and pid and part_a

    payload = {
        "employee": EMP,
        "project": PROJECT,
        "doc_type_id": 6,
        "po_no": "TEST-PO-COLFILL",
        "notes": "TEST_COLFILL_RECEIVING",
        "items": [{"part": PART_A, "qty": 10, "unit_price": 5.25}],
    }
    qid = _enqueue("receiving", payload)
    res = sync_one_pending(_queue_row(qid))
    assert res["success"] is True, res
    doc_id = res["detail"]["purchdoc_id"]

    try:
        hdr = _row_as_dict("T_PurchasingDocs", "ID", doc_id)
        header_spec = {
            "ID": (_AUTO, None),
            "DocType_ID": (_FILLED, 6),
            "Doc_No": (_FILLED, "TEST-PO-COLFILL"),
            "RefPO": (_FILLED, "TEST-PO-COLFILL"),
            "Project_ID": (_FILLED, pid),
            "CreatedBy_ID": (_FILLED, uid),
            "Created_Date": (_FILLED, None),
            "DateCreated": (_FILLED, None),
            "CreatedBy": (_FILLED, EMP),
            "Notes": (_FILLED, "TEST_COLFILL_RECEIVING"),
            "DocStatus": (_FILLED, "Open"),
            # documented blank-on-create — Access approval workflow / optional refs
            "Vendor_ID": (_BLANK, "app does not capture the vendor"),
            "BillingAddrs_ID": (_BLANK, "approval workflow, set in Access"),
            "ShippingAddrs_ID": (_BLANK, "approval workflow, set in Access"),
            "SubmittedBy_ID": (_BLANK, "approval workflow"),
            "ApprovedBy_ID": (_BLANK, "approval workflow"),
            "Submitted_Date": (_BLANK, "approval workflow"),
            "Approved_Date": (_BLANK, "approval workflow"),
            "FreightTerms_ID": (_BLANK, "PO terms, set in Access"),
            "PaymentTerms_ID": (_BLANK, "PO terms, set in Access"),
            "Required_Date": (_BLANK, "app does not capture a required date"),
            "Notes_Admin": (_BLANK, "internal note, added in Access"),
            "Documents": (_BLANK, "attachment blob"),
            "RefDoc1Type_ID": (_BLANK, "optional linked document"),
            "RefDoc1_No": (_BLANK, "optional linked document"),
            "RefDoc2Type_ID": (_BLANK, "optional linked document"),
            "RefDoc2_No": (_BLANK, "optional linked document"),
            "RefDoc3Type_ID": (_BLANK, "optional linked document"),
            "RefDoc3_No": (_BLANK, "optional linked document"),
            "DateModified": (_BLANK, "only set on edit"),
            "ModifiedBy": (_BLANK, "only set on edit"),
        }
        fails = audit_table("T_PurchasingDocs", hdr, header_spec)
        fails += assert_date_only(hdr, "Created_Date", "T_PurchasingDocs")
        assert abs((datetime.now() - hdr["DateCreated"]).total_seconds()) < 600, (
            f"DateCreated should stay an audit timestamp, got {hdr['DateCreated']!r}"
        )

        d = _rows_as_dicts("T_PurchaseDocDetails", "PurchDoc_ID", doc_id, "Item_No")[0]
        detail_spec = {
            "ID": (_AUTO, None),
            "PurchDoc_ID": (_FILLED, doc_id),
            "Item_No": (_FILLED, 1),
            "Part_ID": (_FILLED, part_a),
            "Qty": (_FILLED, 10),
            "Unit_Price": (_FILLED, 5.25),
            "Ext_Price": (_FILLED, 52.5),      # qty * unit_price
            "PartStatus": (_FILLED, "Open"),
            "DateCreated": (_FILLED, None),
            "CreatedBy": (_FILLED, EMP),
            "Size": (_BLANK, "app has no size field"),
            "UOM_ID": (_BLANK, "app does not capture unit of measure"),
            "Expected_Date": (_BLANK, "app does not capture an expected date"),
            "Notes_Part": (_BLANK, "line note, added in Access"),
            "Notes_Admin": (_BLANK, "internal note, added in Access"),
            "DateModified": (_BLANK, "only set on edit"),
            "ModifiedBy": (_BLANK, "only set on edit"),
        }
        fails += audit_table("T_PurchaseDocDetails", d, detail_spec)

        assert not fails, "\n - " + "\n - ".join(fails)
    finally:
        delete_purchasing_transaction(doc_id)
        _delete_queue_row(qid)


# ─────────────────────────── Inventory (T_InventoryLog) ───────────────────────────

def test_inventory_fills_every_expected_column():
    uid = resolve_user_id(EMP)
    part_a = resolve_part_id(PART_A)
    loc = resolve_location_id(INV_RACK, INV_LEVEL, INV_BIN)
    assert uid and part_a and loc, f"reference data: uid={uid} part={part_a} loc={loc}"

    payload = {
        "part": PART_A,
        "employee": EMP,
        "quantity": 7,
        "rack": INV_RACK,
        "level": INV_LEVEL,
        "bin": INV_BIN,
        "length": 12,
        "status": "Counted",
        "recording_date": "2025-11-15",
    }
    qid = _enqueue("inventory", payload)
    res = sync_one_pending(_queue_row(qid))
    assert res["success"] is True, res
    inv_id = res["detail"]["inventory_log_id"]

    try:
        row = _row_as_dict("T_InventoryLog", "ID", inv_id)
        assert isinstance(row["Inventory_Date"], datetime)
        assert row["Inventory_Date"].strftime("%Y-%m-%d") == "2025-11-15"
        assert (row["Inventory_Date"].hour, row["Inventory_Date"].minute, row["Inventory_Date"].second) == (0, 0, 0)
        spec = {
            "ID": (_AUTO, None),
            "Inventory_Date": (_FILLED, None),   # exact date checked above
            "Part_ID": (_FILLED, part_a),
            "Location_ID": (_FILLED, loc),
            "Quantity": (_FILLED, 7),
            "Length": (_FILLED, 12),
            "Location_Status": (_FILLED, "Active"),
            "Status": (_FILLED, "Counted"),
            "DateCreated": (_FILLED, None),
            "CreatedBy": (_FILLED, EMP),
            "DateModified": (_BLANK, "only set on edit"),
            "ModifiedBy": (_BLANK, "only set on edit"),
        }
        fails = audit_table("T_InventoryLog", row, spec)
        assert not fails, "\n - " + "\n - ".join(fails)
    finally:
        delete_inventory_transaction(inv_id)
        _delete_queue_row(qid)


def test_inventory_frontend_shape_leaves_status_and_length_blankish():
    """Exact app payload (no status, no length). Documents what the app does NOT
    send so 'empty column' observations have a reference: Status -> NULL,
    Length -> 0. Everything else must still be filled correctly."""
    payload = {
        "part": PART_A,
        "employee": EMP,
        "quantity": 9,
        "rack": INV_RACK,
        "level": INV_LEVEL,
        "bin": INV_BIN,
        "recording_date": "16/11/2025",   # DD/MM/YYYY, exactly as the app sends
    }
    qid = _enqueue("inventory", payload)
    res = sync_one_pending(_queue_row(qid))
    assert res["success"] is True, res
    inv_id = res["detail"]["inventory_log_id"]
    try:
        row = _row_as_dict("T_InventoryLog", "ID", inv_id)
        assert row["Inventory_Date"].strftime("%Y-%m-%d") == "2025-11-16", (
            f"DD/MM/YYYY not parsed: Inventory_Date = {row['Inventory_Date']!r}"
        )
        assert _norm(row["Quantity"]) == 9.0
        assert row["CreatedBy"] == EMP
        assert row["Location_Status"] == "Active"
        assert row["Status"] is None, f"app sends no status; expected NULL, got {row['Status']!r}"
        assert _norm(row["Length"]) == 0.0, f"app sends no length; expected 0, got {row['Length']!r}"
        print(
            f"\n  inventory (app shape) #{inv_id}: core columns filled; "
            f"Status=NULL and Length=0 are app gaps, not write bugs"
        )
    finally:
        delete_inventory_transaction(inv_id)
        _delete_queue_row(qid)


if __name__ == "__main__":
    import sys
    rc = pytest.main([__file__, "-s", "-m", "access", "-v"])
    sys.exit(rc)
