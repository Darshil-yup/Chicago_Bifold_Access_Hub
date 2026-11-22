# access-hub/test_purchasing_access_db.py
"""AccessBackend against a COPY of the scratch Access database made inside the test (never the live share, never the scratch file
itself). Skipped when the scratch file is not there."""
import shutil
from datetime import date
from pathlib import Path

import pytest

import purchasing_access as pa
import purchasing_rules as rules

SCRATCH = Path(r"D:\HubDev\e2e\DBMS_be.e2e.accdb")
pytestmark = pytest.mark.skipif(not SCRATCH.is_file(), reason="scratch Access database not available")


def _factory(path):
    import pyodbc

    def make():
        # autocommit like the Hub's real connection (access_bridge_test.get_connection): proves the line transaction switches it off
        return pyodbc.connect(f"DRIVER={{Microsoft Access Driver (*.mdb, *.accdb)}};DBQ={path};", autocommit=True)
    return make


@pytest.fixture()
def copy(tmp_path):
    dst = tmp_path / "scratch.accdb"
    shutil.copy2(SCRATCH, dst)
    return dst


@pytest.fixture()
def be(copy):
    return pa.AccessBackend(conn_factory=_factory(copy))


@pytest.fixture()
def look(be):
    conn = be._conn()
    try:
        return pa.read_lookups(conn.cursor(), {})
    finally:
        conn.close()


def _head(look, **kw):
    v = {"doc_type_id": 3, "doc_no": "ZZPLAN-1", "doc_date": "2026-11-22", "project_id": look["jobs"][0]["id"],
         "billing_id": look["billing"][0]["id"], "shipping_id": look["shipping"][0]["id"], "vendor_id": look["vendors"][0]["id"],
         "status": "Open"}
    v.update(kw)
    return v


def test_readers_see_the_real_tables(be, look):
    conn = be._conn()
    try:
        cur = conn.cursor()
        rows = pa.read_all_docs(cur)
        totals = pa.read_totals(cur)
    finally:
        conn.close()
    assert len(rows) > 5000 and all("documents" not in r for r in rows)
    assert sum(1 for r in rows if rules.is_receiving(r)) > 1000
    assert all(isinstance(n, int) and isinstance(t, float) for n, t in totals.values())
    assert {t["code"] for t in look["types"]} == {"QR", "QT", "PO", "AK", "SO", "PL", "IN", "CM"}
    assert look["billing"] and look["shipping"] and look["employees"] and look["vendors"] and len(look["jobs"]) > 1000
    assert all(set(e) == {"id", "name"} for e in look["employees"])          # never the Password column


def test_create_edit_lines_and_delete_round_trip(be, look):
    row = pa.create_doc(_head(look), backend=be)
    assert row["ref_po"] == "ZZPLAN-1" and row["created_by"] == "Hub (owner)" and row["doc_date"].startswith("2026-11-22")
    row = pa.update_doc(row["id"], {"notes": "plan test"}, expected_modified=row["date_modified"], backend=be)
    assert row["notes"] == "plan test"
    doc, lines = pa.save_lines(row["id"], [{"part_id": 2, "qty": 6, "unit_price": 4.5},
                                           {"part_id": 2, "qty": -1, "unit_price": 3.25, "size": "36x80"}],
                               expected_modified=row["date_modified"], backend=be)
    assert [(ln["item_no"], ln["qty"], ln["ext_price"], ln["part_status"]) for ln in lines] == [(1, 6, 27.0, "Open"), (2, -1, -3.25, "Open")]
    a, b = lines
    doc, lines = pa.save_lines(row["id"], [{"id": b["id"], "qty": 2}, {"part_id": 2, "qty": 1, "unit_price": 1}],
                               expected_modified=doc["date_modified"], removed=[a["id"]], backend=be)
    assert [(ln["id"] == b["id"], ln["item_no"], ln["ext_price"]) for ln in lines] == [(True, 2, 6.5), (False, 3, 1.0)]
    with pytest.raises(pa.ReferencedError):
        pa.delete_doc(row["id"], backend=be)
    doc, lines = pa.save_lines(row["id"], [], expected_modified=doc["date_modified"], removed=[ln["id"] for ln in lines], backend=be)
    assert lines == []
    pa.delete_doc(row["id"], backend=be)
    assert be.read_doc(row["id"]) is None


class _FailOnLineInsert:
    """Wraps a pyodbc connection: every INSERT into T_PurchaseDocDetails fails, as a locked table or a bad value would."""

    def __init__(self, conn):
        self._c = conn

    @property
    def autocommit(self):
        return self._c.autocommit

    @autocommit.setter
    def autocommit(self, value):
        self._c.autocommit = value

    def cursor(self):
        return _FailingCursor(self._c.cursor())

    def commit(self):
        self._c.commit()

    def rollback(self):
        self._c.rollback()

    def close(self):
        self._c.close()


class _FailingCursor:
    def __init__(self, cur):
        self._cur = cur

    def execute(self, sql, *args):
        if sql.startswith("INSERT INTO T_PurchaseDocDetails"):
            raise RuntimeError("simulated failure")
        self._cur.execute(sql, *args)
        return self

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()


def test_a_failed_line_write_leaves_every_old_line(be, look, copy):
    row = pa.create_doc(_head(look, doc_no="ZZPLAN-2"), backend=be)
    doc, lines = pa.save_lines(row["id"], [{"part_id": 2, "qty": 1, "unit_price": 5}], expected_modified=row["date_modified"], backend=be)
    real = _factory(copy)
    bad = pa.AccessBackend(conn_factory=lambda: _FailOnLineInsert(real()))
    with pytest.raises(RuntimeError):
        pa.save_lines(row["id"], [{"id": lines[0]["id"], "qty": 9}, {"part_id": 2, "qty": 3}], expected_modified=doc["date_modified"],
                      backend=bad)
    assert [(ln["id"], ln["qty"]) for ln in pa.list_lines(row["id"], backend=be)] == [(lines[0]["id"], 1)]   # the update was rolled back
    assert be.read_doc(row["id"])["date_modified"] == doc["date_modified"]
    pa.save_lines(row["id"], [], expected_modified=doc["date_modified"], removed=[lines[0]["id"]], backend=be)
    pa.delete_doc(row["id"], backend=be)


def test_next_number_and_duplicate_check_use_the_real_numbers(be, look):
    assert pa.next_number(3, today=date(2024, 9, 10), backend=be) == "PO249798"    # the scratch copy's last 2024 PO is PO249797
    with pytest.raises(pa.DuplicateNumber):
        pa.create_doc(_head(look, doc_no="po249797"), backend=be)


def test_receiving_rows_are_refused(be):
    conn = be._conn()
    try:
        rid = conn.cursor().execute("SELECT TOP 1 [ID] FROM T_PurchasingDocs WHERE [DocType_ID] = 6 AND [Doc_No] LIKE 'RCV-%'").fetchone()[0]
    finally:
        conn.close()
    with pytest.raises(pa.ReadOnlyDoc):
        pa.update_doc(rid, {"notes": "x"}, expected_modified=None, backend=be)


def test_attachment_rows_round_trip(be, look):
    row = pa.create_doc(_head(look, doc_no="ZZPLAN-3"), backend=be)
    f = pa.add_file(row["id"], "quote.pdf", rf"C:\x\{row['id']} - quote.pdf", backend=be)
    assert pa.count_files(row["id"], backend=be) == 1 and pa.get_file(row["id"], f["id"], backend=be)["name"] == "quote.pdf"
    with pytest.raises(pa.ReferencedError):
        pa.delete_doc(row["id"], backend=be)
    pa.remove_file(row["id"], f["id"], backend=be)
    pa.delete_doc(row["id"], backend=be)
    assert be.read_doc(row["id"]) is None


def test_same_second_documents_each_get_their_own_row(be, look):
    a = pa.create_doc(_head(look, doc_no="ZZPLAN-4"), backend=be)
    b = pa.create_doc(_head(look, doc_no="ZZPLAN-5"), backend=be)
    assert a["id"] != b["id"] and (a["ref_po"], b["ref_po"]) == ("ZZPLAN-4", "ZZPLAN-5")
    for r in (b, a):
        pa.delete_doc(r["id"], backend=be)


def test_line_created_by_and_modified_by_are_written(be, look):
    row = pa.create_doc(_head(look, doc_no="ZZPLAN-6"), backend=be)
    doc, lines = pa.save_lines(row["id"], [{"part_id": 2, "qty": 1, "unit_price": 2}], expected_modified=row["date_modified"], backend=be)
    conn = be._conn()
    try:
        who = conn.cursor().execute("SELECT [CreatedBy], [ModifiedBy] FROM T_PurchaseDocDetails WHERE [ID] = ?", (lines[0]["id"],)).fetchone()
    finally:
        conn.close()
    assert tuple(who) == (pa.USER, pa.USER)
    pa.save_lines(row["id"], [], expected_modified=doc["date_modified"], removed=[lines[0]["id"]], backend=be)
    pa.delete_doc(row["id"], backend=be)



def test_lines_added_in_access_meanwhile_survive_and_only_removed_ids_are_deleted(be, look):
    row = pa.create_doc(_head(look, doc_no="ZZPLAN-7"), backend=be)
    doc, (a, b) = pa.save_lines(row["id"], [{"part_id": 2, "qty": 1, "unit_price": 1}, {"part_id": 2, "qty": 2, "unit_price": 1}],
                                expected_modified=row["date_modified"], backend=be)
    # another user adds a line in Access (a direct backend write stands in for it) without the card knowing
    other, lines = be.save_lines(row["id"], [], {}, [{"part_id": 2, "qty": 3, "item_no": 3, "ext_price": 3.0}], "Access user")
    extra = lines[-1]
    doc, lines = pa.save_lines(row["id"], [{"id": b["id"], "qty": 5}], expected_modified=other["date_modified"],
                               removed=[a["id"], 987654321], backend=be)
    assert [ln["id"] for ln in lines] == [b["id"], extra["id"]] and lines[0]["qty"] == 5
    pa.save_lines(row["id"], [], expected_modified=doc["date_modified"], removed=[b["id"], extra["id"]], backend=be)
    pa.delete_doc(row["id"], backend=be)
