from datetime import date, datetime, timedelta

import pytest

import purchasing_access as pa
from mirror.store import MirrorStore


@pytest.fixture()
def st(tmp_path):
    return MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")


def _doc(i, no, **kw):
    r = {"id": i, "doc_type_id": 3, "doc_type": "Purchase Order", "doc_no": no, "vendor_id": 93, "vendor": "Acme Supply",
         "project_id": 1164, "job": "Stock", "status": "Open", "doc_date": "2026-11-02T00:00:00", "line_count": 2, "total": 27.5,
         "notes": None, "date_created": "2026-01-01T00:00:00", "date_modified": "2026-01-01T00:00:00"}
    r.update(kw)
    return r


def test_round_trip_keeps_every_field(st):
    assert st.replace_purchase_docs([_doc(1, "PO260001", notes="Rush", billing_id=1816)]) == 1
    got = st.get_purchase_doc(1)
    assert (got["doc_no"], got["notes"], got["billing_id"], got["total"], got["line_count"], got["received"]) == \
        ("PO260001", "Rush", 1816, 27.5, 2, False)


def test_receiving_records_are_hidden_unless_asked_for(st):
    st.replace_purchase_docs([_doc(1, "PO260001"), _doc(2, "RCV-20261010222657", doc_type_id=6, doc_type="Vendor Packing List"),
                              _doc(3, "641318", doc_type_id=6, doc_type="Vendor Packing List")])
    assert {r["id"] for r in st.list_purchase_docs()["items"]} == {1, 3}
    assert st.list_purchase_docs(received=True)["total"] == 3 and st.get_purchase_doc(2)["received"] is True


def test_filters_search_sort_and_paging(st):
    st.replace_purchase_docs([
        _doc(1, "PO260001", doc_date="2026-10-01T00:00:00", total=5),
        _doc(2, "QR260002", doc_type_id=1, doc_type="Quote Request", vendor_id=7, vendor="Zed Glass", doc_date="2026-11-01T00:00:00", total=50),
        _doc(3, "1036717", doc_type_id=7, doc_type="Vendor Invoice", status="Close", job="Lincoln Park", project_id=2,
             doc_date="2026-11-15T00:00:00", total=500)])
    assert [r["id"] for r in st.list_purchase_docs()["items"]] == [3, 2, 1]                  # newest first by default
    assert [r["id"] for r in st.list_purchase_docs(doc_type_id=1)["items"]] == [2]
    assert [r["id"] for r in st.list_purchase_docs(vendor_id=7)["items"]] == [2]
    assert [r["id"] for r in st.list_purchase_docs(project_id=2)["items"]] == [3]
    assert [r["id"] for r in st.list_purchase_docs(status="Close")["items"]] == [3]
    assert [r["id"] for r in st.list_purchase_docs(q="park lincoln")["items"]] == [3]           # every word, any order
    assert [r["id"] for r in st.list_purchase_docs(q="100%")["items"]] == []                    # LIKE characters are literal
    assert [r["id"] for r in st.list_purchase_docs(date_from="2026-11-01", date_to="2026-11-14")["items"]] == [2]
    assert [r["id"] for r in st.list_purchase_docs(sort="total", desc=False)["items"]] == [1, 2, 3]
    res = st.list_purchase_docs(page=2, page_size=2)
    assert res["total"] == 3 and [r["id"] for r in res["items"]] == [1]


def test_type_counts_ignore_the_type_filter_and_follow_the_rest(st):
    st.replace_purchase_docs([_doc(1, "PO1"), _doc(2, "PO2"), _doc(3, "QR3", doc_type_id=1, doc_type="Quote Request"),
                              _doc(4, "RCV-1", doc_type_id=6, doc_type="Vendor Packing List")])
    assert st.purchase_type_counts(doc_type_id=3) == [{"doc_type_id": 1, "doc_type": "Quote Request", "count": 1},
                                                      {"doc_type_id": 3, "doc_type": "Purchase Order", "count": 2}]
    assert len(st.purchase_type_counts(received=True)) == 3


def test_per_field_searches_combine_and_the_chips_follow_them(st):
    st.replace_purchase_docs([
        _doc(1, "PO260001", notes="Rush order", ref_po="PO260001"),
        _doc(2, "QR260002", doc_type_id=1, doc_type="Quote Request", vendor="Zed Glass", job="Lincoln Park", ref_po="PO260001",
             ref_doc1_no="SO 21523"),
        _doc(3, "1036717", doc_type_id=7, doc_type="Vendor Invoice", vendor="Zed Glass", job="Lincoln Park", ref_doc3_no="X-77", notes="100% done_")])
    ids = lambda **kw: sorted(r["id"] for r in st.list_purchase_docs(**kw)["items"])  # noqa: E731
    assert ids(number="po26") == [1] and ids(number="260002") == [2]
    assert ids(vendor_q="GLASS") == [2, 3] and ids(job_q="park") == [2, 3]
    assert ids(ref="po260001") == [1, 2] and ids(ref="21523") == [2] and ids(ref="x-77") == [3]
    assert ids(notes="rush") == [1] and ids(notes="100%") == [3] and ids(notes="%") == [3] and ids(notes="e_") == [3]
    assert ids(vendor_q="zed", job_q="lincoln", notes="done") == [3] and ids(vendor_q="zed", number="nope") == []
    assert ids(vendor_q="zed", doc_type_id=1) == [2] and ids(number="  ") == [1, 2, 3]
    assert st.purchase_type_counts(vendor_q="zed", doc_type_id=1) == [{"doc_type_id": 1, "doc_type": "Quote Request", "count": 1},
                                                                       {"doc_type_id": 7, "doc_type": "Vendor Invoice", "count": 1}]


def test_replace_keeps_a_fresh_local_save_and_a_fresh_local_create(st):
    now = datetime(2026, 11, 22, 10, 0, 0)
    st.replace_purchase_docs([_doc(1, "PO1")])
    st.upsert_purchase_doc(_doc(1, "PO1", notes="edited", date_modified=(now - timedelta(seconds=10)).isoformat()))
    st.upsert_purchase_doc(_doc(2, "PO2", date_created=(now - timedelta(seconds=5)).isoformat(), date_modified=(now - timedelta(seconds=5)).isoformat()))
    st.replace_purchase_docs([_doc(1, "PO1", date_modified="2026-01-01T00:00:00")], now=now)       # Access still shows the old row
    assert st.get_purchase_doc(1)["notes"] == "edited" and st.get_purchase_doc(2) is not None


def test_replace_drops_old_rows_and_honours_the_delete_tombstone(st):
    now = datetime(2026, 11, 22, 10, 0, 0)
    st.replace_purchase_docs([_doc(1, "A"), _doc(2, "B")])
    st.remove_purchase_doc(2, now=now)
    st.replace_purchase_docs([_doc(1, "A"), _doc(2, "B")], now=now + timedelta(seconds=20))          # Access lag: still lists 2
    assert st.get_purchase_doc(2) is None
    st.replace_purchase_docs([_doc(1, "A")], now=now + timedelta(seconds=200))
    assert [r["id"] for r in st.list_purchase_docs()["items"]] == [1]


def test_gateway_numbers_include_the_mirror(st, monkeypatch):
    import mirror.store as ms
    monkeypatch.setattr(ms, "mirror_store", lambda: st)
    pa.set_backend(pa.MemoryBackend())
    try:
        st.replace_purchase_docs([_doc(50, "PO260041")])
        assert st.purchase_doc_numbers() == [{"id": 50, "doc_type_id": 3, "doc_no": "PO260041"}]
        assert pa.next_number(3, today=date(2026, 11, 22)) == "PO260042"
        with pytest.raises(pa.DuplicateNumber):
            pa.create_doc({"doc_type_id": 3, "doc_no": "po260041", "doc_date": "2026-11-22", "project_id": 1, "billing_id": 1,
                           "shipping_id": 1, "vendor_id": 1})
    finally:
        pa.set_backend(None)
