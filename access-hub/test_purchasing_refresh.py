from datetime import datetime
from decimal import Decimal

import pytest

import purchasing_rules as rules
from mirror import refresh
from mirror.store import MirrorStore


@pytest.fixture()
def st(tmp_path):
    return MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")


class FakeCur:
    """Answers each SQL by a substring of the SQL text plus its parameters; an Exception as the answer is raised."""

    def __init__(self, answers):
        self.answers, self._rows = answers, []

    def execute(self, sql, params=()):
        text = sql + " " + repr(tuple(params))
        for key, rows in self.answers.items():
            if key in text:
                if isinstance(rows, Exception):
                    raise rows
                self._rows = rows
                return self
        raise AssertionError("unexpected SQL: " + sql)

    def fetchall(self):
        return list(self._rows)


class FakeConn:
    def __init__(self, answers):
        self.cur = FakeCur(answers)

    def cursor(self):
        return self.cur

    def close(self):
        pass


def _doc_row(**kw):
    """A header row in purchasing_access.SELECT_SQL order."""
    cols = rules.KEYS + ["id", "date_created", "date_modified", "created_by", "modified_by"]
    row = dict.fromkeys(cols)
    row.update(kw)
    return tuple(row[c] for c in cols)


def _answers(**over):
    a = {
        "FROM T_PurchasingDocs": [
            _doc_row(id=1, doc_type_id=3, doc_no="PO260001", vendor_id=93, project_id=1164, billing_id=1816, status="Open",
                     doc_date=datetime(2026, 11, 2)),
            _doc_row(id=2, doc_type_id=6, doc_no="RCV-20261010222657", project_id=1, freight_terms_id=0, created_by="Sunil")],
        "FROM T_PurchaseDocDetails": [(1, 2, Decimal("27.5000")), (None, 68, Decimal("0"))],
        "FROM T_PurchaseDocType": [(3, "Purchase Order", "PO", "CBF", "C - Purchase Order"),
                                   (6, "Vendor Packing List", "PL", "Vendor", "F - Vendor Packing List")],
        "Company-Billing": [(1816, "D&M Fabrications, Inc.", "Sunil", "Singnapure")],
        "Company-Shipping": [(1817, "D&M Fabrications, Inc.", "Brian", None)],
        "Employee": [(36, "Sunil", "Singnapure")],
        "'Vendor'": [(93, "Acme Supply", "Nick", "Shurba", "nick@acme.test")],
        "FROM (T_Inquiry": [(1164, "Stock", "Chicago BiFold", "2020-1-99")],
        "FROM T_UOM": [(3, "EA", "Each")],
        "FROM T_Freight_Terms": [(1, "EXW", "Ex Works")],
        "FROM T_PaymentTerms": [(4, "Net 30", "30 days")],
        "SELECT [ID], [Company] FROM T_Contacts": [(93, "Acme Supply"), (1816, "D&M Fabrications, Inc."), (1817, "D&M Fabrications, Inc.")],
    }
    a.update(over)
    return a


def test_refresh_copies_headers_with_names_totals_and_lookups(st):
    assert refresh.refresh_purchase_docs(store=st, conn_factory=lambda: FakeConn(_answers())) == {"purchase_docs": 2}
    one = st.get_purchase_doc(1)
    assert (one["doc_type"], one["doc_code"], one["vendor"], one["job"], one["billing"], one["line_count"], one["total"]) == \
        ("Purchase Order", "PO", "Acme Supply", "Stock", "D&M Fabrications, Inc.", 2, 27.5)
    assert one["doc_date"] == "2026-11-02T00:00:00" and one["received"] is False
    two = st.get_purchase_doc(2)
    assert two["received"] is True and two["freight_terms_id"] is None and two["line_count"] == 0 and two["created_by"] == "Sunil"
    look = st.get_meta("purchasing_lookups")
    assert look["billing"] == [{"id": 1816, "name": "D&M Fabrications, Inc.", "contact": "Sunil, Singnapure"}]
    assert look["shipping"][0]["contact"] == "Brian" and look["employees"] == [{"id": 36, "name": "Sunil, Singnapure"}]
    assert look["jobs"] == [{"id": 1164, "name": "Stock", "customer": "Chicago BiFold", "inquiry_no": "2020-1-99"}]
    assert look["types"][0] == {"id": 3, "name": "Purchase Order", "code": "PO", "owner": "CBF", "folder": "C - Purchase Order"}
    assert look["vendors"] == [{"id": 93, "name": "Acme Supply", "contact": "Nick, Shurba", "email": "nick@acme.test"}]
    assert st.get_meta("purchasing_contact_names")["1816"] == "D&M Fabrications, Inc." and st.get_meta("purchasing_synced_at")


def test_a_failing_lookup_keeps_its_last_good_list(st):
    refresh.refresh_purchase_docs(store=st, conn_factory=lambda: FakeConn(_answers()))
    refresh.refresh_purchase_docs(store=st, conn_factory=lambda: FakeConn(_answers(**{"FROM T_UOM": RuntimeError("locked")})))
    assert st.get_meta("purchasing_lookups")["uoms"] == [{"id": 3, "name": "EA", "description": "Each"}]


def test_refresh_all_runs_purchasing_after_the_parts_cards():
    import inspect
    src = inspect.getsource(refresh.refresh_all)
    assert src.index('("part_cards", refresh_part_cards)') < src.index('("purchasing", refresh_purchase_docs)')
    assert '"purchasing": None' in src


def test_refresh_keeps_attachment_counts_and_the_last_good_ones(st):
    refresh.refresh_purchase_docs(store=st, conn_factory=lambda: FakeConn(_answers(**{"FROM T_PurchaseDocAttachments": [(1, 2), (2, 1)]})))
    assert st.get_meta("purchase_attach_counts") == {"1": 2, "2": 1}
    refresh.refresh_purchase_docs(store=st, conn_factory=lambda: FakeConn(_answers(**{"FROM T_PurchaseDocAttachments": RuntimeError("locked")})))
    assert st.get_meta("purchase_attach_counts") == {"1": 2, "2": 1}


def test_refresh_builds_the_item_list_and_keeps_it_when_lines_cannot_be_read(st):
    line = (11, 1, 1, 27.5, None, None, 5, "10x10", 2, 3, Decimal("13.75"), None, None, "Open", None)
    refresh.refresh_purchase_docs(store=st, conn_factory=lambda: FakeConn({"ORDER BY [PurchDoc_ID]": [line], **_answers()}))
    got = st.list_purchase_items(received=True)
    assert got["total"] == 1
    it = got["items"][0]
    assert (it["doc_no"], it["vendor"], it["uom"], it["qty"], it["unit_price"], it["ext_price"], it["size"], it["job"]) == \
        ("PO260001", "Acme Supply", "EA", 2.0, 13.75, 27.5, "10x10", "Stock")
    refresh.refresh_purchase_docs(store=st, conn_factory=lambda: FakeConn({"ORDER BY [PurchDoc_ID]": RuntimeError("locked"), **_answers()}))
    assert st.list_purchase_items(received=True)["total"] == 1                              # the last good list stays


def test_a_refresh_does_not_undo_lines_the_hub_just_saved(st):
    st.replace_items_for_doc(1, [{"id": 5, "doc_id": 1, "doc_no": "PO1", "qty": 1, "unit_price": 2, "ext_price": 2}])
    st.replace_purchase_items([{"id": 5, "doc_id": 1, "doc_no": "PO1", "qty": 9, "unit_price": 2, "ext_price": 18}], now=datetime.now())     # Access still shows the old line
    assert st.list_purchase_items(received=True)["items"][0]["qty"] == 1
    st.replace_purchase_items([{"id": 5, "doc_id": 1, "doc_no": "PO1", "qty": 9, "unit_price": 2, "ext_price": 18}], now=datetime(2099, 1, 1))  # a minute later
    assert st.list_purchase_items(received=True)["items"][0]["qty"] == 9
