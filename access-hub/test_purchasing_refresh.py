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
