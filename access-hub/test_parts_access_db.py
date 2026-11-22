# access-hub/test_parts_access_db.py
"""AccessBackend against a COPY of the scratch Access database (never the live share). Skipped when the scratch file is not there."""
import shutil
from pathlib import Path

import pytest

import parts_access as pa

SCRATCH = Path(r"D:\HubDev\e2e\DBMS_be.e2e.accdb")
pytestmark = pytest.mark.skipif(not SCRATCH.is_file(), reason="scratch Access database not available")


@pytest.fixture()
def be(tmp_path):
    import pyodbc
    copy = tmp_path / "scratch.accdb"
    shutil.copy2(SCRATCH, copy)

    def factory():
        return pyodbc.connect(f"DRIVER={{Microsoft Access Driver (*.mdb, *.accdb)}};DBQ={copy};")
    return pa.AccessBackend(conn_factory=factory)


def test_read_all_decodes_the_lookup_columns(be):
    conn = be._conn()
    try:
        rows = pa.read_all_rows(conn.cursor())
    finally:
        conn.close()
    assert len(rows) > 1000
    typed = [r for r in rows if r["part_type_id"]]
    assert typed and all(isinstance(r["part_type_id"], int) and 1 <= r["part_type_id"] <= 11 for r in typed)
    assert any(r["vendor_id"] and r["vendor_id"] > 1 for r in rows)


def test_read_all_part_picture_is_str_or_none(be):
    conn = be._conn()
    try:
        rows = pa.read_all_rows(conn.cursor())
    finally:
        conn.close()
    assert all(r["part_picture"] is None or isinstance(r["part_picture"], str) for r in rows)


def test_insert_update_discontinue_delete_round_trip(be):
    row = pa.create_part({"cbf_part_no": "ZZ-PLAN-1", "part_type_id": 4, "vendor_id": 93, "part_description": "plan test",
                          "sales_price": "9.5", "lead_time_days": 3, "thermal_performance": "x"}, backend=be)
    assert row["part_type_id"] == 4 and row["vendor_id"] == 93 and row["sales_price"] == 9.5 and row["lead_time_days"] == 3
    out = pa.update_part(row["id"], {"part_description": "changed", "part_type_id": 2}, expected_modified=row["date_modified"], backend=be)
    assert out["part_description"] == "changed" and out["part_type_id"] == 2
    assert pa.discontinue(row["id"], backend=be)["discontinued"] is True
    assert pa.restore(row["id"], backend=be)["discontinued"] is False
    assert pa.list_references(row["id"], backend=be) == []
    pa.delete_part(row["id"], backend=be)
    assert be.read_row(row["id"]) is None


def test_back_to_back_creates_return_their_own_rows(be):
    """Each create re-reads the row it just wrote, not a neighbour's (same user, near-identical timestamp)."""
    made = []
    try:
        a = pa.create_part({"cbf_part_no": "ZZ-PLAN-A", "part_type_id": 4, "vendor_id": 93}, backend=be)
        made.append(a["id"])
        b = pa.create_part({"cbf_part_no": "ZZ-PLAN-B", "part_type_id": 4, "vendor_id": 93}, backend=be)
        made.append(b["id"])
        assert a["id"] != b["id"] and a["cbf_part_no"] == "ZZ-PLAN-A" and b["cbf_part_no"] == "ZZ-PLAN-B"
    finally:
        for pid in made:
            pa.delete_part(pid, backend=be)


def test_duplicate_numbers_are_found_in_access(be):
    first = pa.create_part({"cbf_part_no": "ZZ-PLAN-2", "part_type_id": 4, "vendor_id": 93}, backend=be)
    with pytest.raises(pa.DuplicateNumber):
        pa.create_part({"cbf_part_no": "zz-plan-2", "part_type_id": 4, "vendor_id": 93}, backend=be)
    pa.delete_part(first["id"], backend=be)


def test_documents_rows_round_trip(be):
    pa.add_document("ZZ-PLAN-3", "a.pdf", r"C:\x\ZZ-PLAN-3\a.pdf", backend=be)
    (d,) = pa.list_documents("ZZ-PLAN-3", backend=be)
    assert d["name"] == "a.pdf" and pa.count_documents("ZZ-PLAN-3", backend=be) == 1
    be.rename_documents("ZZ-PLAN-3", "ZZ-PLAN-4")
    assert pa.get_document("ZZ-PLAN-4", d["id"], backend=be)["path"].endswith("a.pdf")
    pa.remove_document("ZZ-PLAN-4", d["id"], backend=be)
    assert pa.list_documents("ZZ-PLAN-4", backend=be) == []


def test_invoice_prices_follow_the_access_rule(be):
    from datetime import datetime
    conn = be._conn()
    try:
        assert isinstance(pa.invoice_prices(conn.cursor()), dict)
    finally:
        conn.close()
    part = pa.create_part({"cbf_part_no": "ZZ-PLAN-PRICE", "part_type_id": 4, "vendor_id": 93}, backend=be)
    conn = be._conn()
    doc_id = None
    try:
        cur = conn.cursor()
        vendor = cur.execute("SELECT MIN([ID]) FROM T_Contacts").fetchone()[0]
        cur.execute("INSERT INTO T_PurchasingDocs ([DocType_ID], [Created_Date], [Vendor_ID]) VALUES (?, ?, ?)",
                    (7, datetime.now().replace(microsecond=0), vendor))
        doc_id = int(cur.execute("SELECT @@IDENTITY").fetchone()[0])
        cur.execute("INSERT INTO T_PurchaseDocDetails ([PurchDoc_ID], [Part_ID], [Unit_Price]) VALUES (?, ?, ?)", (doc_id, part["id"], 12.6))
        conn.commit()
        prices = pa.invoice_prices(conn.cursor())
        assert prices[part["id"]] == 13.0 and all(isinstance(k, int) and v == int(v) for k, v in prices.items())
    finally:
        try:
            if doc_id is not None:
                cur.execute("DELETE FROM T_PurchaseDocDetails WHERE [PurchDoc_ID] = ?", (doc_id,))
                cur.execute("DELETE FROM T_PurchasingDocs WHERE [ID] = ?", (doc_id,))
                conn.commit()
        finally:
            conn.close()
    pa.delete_part(part["id"], backend=be)


def test_numbers_lists_every_part(be):
    assert len(be.numbers()) > 1000
