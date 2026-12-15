from datetime import datetime, timedelta
from decimal import Decimal

import pytest

import invoice_access as ia
from mirror import refresh
from mirror.store import MirrorStore


@pytest.fixture()
def st(tmp_path):
    return MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")


def _inv(i, no, **kw):
    r = {"id": i, "inquiry_id": 7, "invoice_type": "Final", "invoice_no": no, "invoice_date": "2026-11-16T00:00:00", "bill_to_id": 70,
         "customer": "Epic Glass", "job": "Cuba City School", "job_no": "2026-0715-04", "status": "Pending", "total_due": 100.0,
         "balance": 0.0, "notes": None, "date_created": "2026-01-01T00:00:00", "date_modified": "2026-01-01T00:00:00"}
    r.update(kw)
    return r


def test_round_trip_keeps_every_field(st):
    assert st.replace_invoices([_inv(1, "50720", notes="Rush", tax_amount=1.5, balance=30658.21)]) == 1
    got = st.get_invoice(1)
    assert (got["invoice_no"], got["notes"], got["tax_amount"], got["balance"], got["customer"]) == ("50720", "Rush", 1.5, 30658.21, "Epic Glass")


def test_filters_search_sort_paging_and_the_three_type_chips(st):
    st.replace_invoices([
        _inv(1, "50714", invoice_type="Deposit", invoice_date="2026-11-02T00:00:00", total_due=30846.21, status="Paid in Full"),
        _inv(2, "50720", invoice_date="2026-11-16T00:00:00", total_due=30658.21, status="Paid Partial", notes="Ship Friday"),
        _inv(3, "50721", invoice_type="Final", used_payment_method="Credit Card", customer="Thomas Door", job="Parts", job_no="2026-1126-02", inquiry_id=8,
             invoice_date="2026-11-20T00:00:00", total_due=185.66)])
    ids = lambda **kw: [r["id"] for r in st.list_invoices(**kw)["items"]]  # noqa: E731
    assert ids() == [3, 2, 1]                                           # newest first
    assert ids(invoice_type="Deposit") == [1] and ids(status="Paid Partial") == [2] and ids(inquiry_id=8) == [3]
    assert ids(q="thomas parts") == [3] and ids(q="100%") == []
    assert ids(number="5072") == [3, 2] and ids(customer_q="EPIC") == [2, 1] and ids(job_q="1126") == [3] and ids(notes="friday") == [2]
    assert ids(date_from="2026-11-03", date_to="2026-11-16") == [2] and ids(sort="total", desc=False) == [3, 2, 1]
    res = st.list_invoices(page=2, page_size=2)
    assert res["total"] == 3 and [r["id"] for r in res["items"]] == [1]
    assert st.invoice_type_counts(invoice_type="Deposit", customer_q="epic") == [{"invoice_type": "Deposit", "count": 1},
                                                                                  {"invoice_type": "Final", "count": 1},
                                                                                  {"invoice_type": "Invoice", "count": 0},
                                                                                  {"invoice_type": "Quote", "count": 0}]       # the old Credit Card type shows only while an invoice has it


def test_job_rows_and_balance(st):
    st.replace_invoices([_inv(1, "1"), _inv(2, "2"), _inv(3, "3", inquiry_id=8)])
    st.set_job_balance(7, 12.5)
    assert [(r["id"], r["balance"]) for r in st.invoices_for_job(7)] == [(1, 12.5), (2, 12.5)] and st.get_invoice(3)["balance"] == 0.0
    assert st.invoice_numbers() == [{"id": 1, "invoice_no": "1"}, {"id": 2, "invoice_no": "2"}, {"id": 3, "invoice_no": "3"}]


def test_replace_keeps_a_fresh_local_save_and_a_fresh_local_create(st):
    now = datetime(2026, 11, 23, 10, 0, 0)
    st.replace_invoices([_inv(1, "A")])
    st.upsert_invoice(_inv(1, "A", notes="edited", date_modified=(now - timedelta(seconds=10)).isoformat()))
    st.upsert_invoice(_inv(2, "B", date_created=(now - timedelta(seconds=5)).isoformat(), date_modified=(now - timedelta(seconds=5)).isoformat()))
    st.replace_invoices([_inv(1, "A", date_modified="2026-01-01T00:00:00")], now=now)     # Access still shows the old row
    assert st.get_invoice(1)["notes"] == "edited" and st.get_invoice(2) is not None
    st.replace_invoices([_inv(1, "A")], now=now + timedelta(seconds=200))
    assert st.get_invoice(1)["notes"] is None and st.get_invoice(2) is None


def test_replace_honours_the_delete_tombstone(st):
    now = datetime(2026, 11, 23, 10, 0, 0)
    st.replace_invoices([_inv(1, "A"), _inv(2, "B")])
    st.remove_invoice(2, now=now)
    st.replace_invoices([_inv(1, "A"), _inv(2, "B")], now=now + timedelta(seconds=20))      # Access lag: still lists 2
    assert st.get_invoice(2) is None
    st.replace_invoices([_inv(1, "A"), _inv(2, "B")], now=now + timedelta(seconds=200))
    assert st.get_invoice(2) is not None


def test_gateway_numbers_include_the_mirror(st, monkeypatch):
    import mirror.store as ms
    monkeypatch.setattr(ms, "mirror_store", lambda: st)
    be = ia.MemoryBackend()
    st.replace_invoices([_inv(50, "50800")])
    assert ia.next_number(backend=be) == "50801"
    with pytest.raises(ia.DuplicateNumber):
        ia.create_invoice({"inquiry_id": 7, "invoice_type": "Final", "invoice_no": "50800", "invoice_date": "2026-11-23", "bill_to_id": 70},
                          [], backend=be)


# ── refresh ─────────────────────────────────────────────────────────────────────────────────────────────────────────

class FakeCur:
    """Answers each SQL by a substring of the SQL text plus its parameters; an Exception as the answer is raised."""

    def __init__(self, answers, tables):
        self.answers, self.have, self._rows = answers, tables, []

    def tables(self, table=None, tableType=None):
        return [table] if table in self.have else []

    def columns(self, table=None):          # an upgraded database: every column the Hub reads is there
        import types
        import invoice_rules as _r
        return [types.SimpleNamespace(column_name=c) for c in _r.NEW_COLUMNS + _r.NEW_PAYMENT_COLUMNS]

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
    def __init__(self, answers, tables=ia.TABLES):
        self.cur = FakeCur(answers, tables)

    def cursor(self):
        return self.cur

    def close(self):
        pass


def _row(**kw):
    """A header row in invoice_access.SELECT_SQL order."""
    keys = ["id"] + ia._HEAD_KEYS + ["date_created", "date_modified", "created_by", "modified_by"]
    row = dict.fromkeys(keys)
    row.update(kw)
    return tuple(row[k] for k in keys)


def _answers(**over):
    a = {
        "FROM [T_Invoices]": [
            _row(id=1, inquiry_id=7, invoice_type="Deposit", invoice_no="50714", bill_to_id=70, status="Paid in Full", total_due=Decimal("30846.2100"),
                 invoice_date=datetime(2026, 11, 2)),
            _row(id=2, inquiry_id=7, invoice_type="Final", invoice_no="50720", bill_to_id=70, status="Paid Partial", total_due=Decimal("30658.2100"),
                 previous_payments=Decimal("31034.2100")),
            _row(id=3, inquiry_id=8, invoice_type="Final", invoice_no="50721", bill_to_id=99, status="Pending", total_due=Decimal("10"))],
        "FROM [T_InvoicePayments]": [(7, Decimal("31034.2100"))],
        "FROM ([T_Inquiry]": [(7, "Cuba City School", "Epic Glass", 70, "2026-0715-04"), (8, "Parts", "Thomas Door", 71, "2026-1126-02")],
        "FROM [T_Contacts]": [(70, "Epic Glass", "Karl", "Phillips", "Kieler", "WI")],
        "FROM [T_TaxExemptionStatus]": [(1, "Non Excempt"), (2, "Illinois Tax Excempt")],
        "FROM [T_Hub_Settings]": [("invoice_cc_percent", "3.4")],
    }
    a.update(over)
    return a


def test_refresh_copies_headers_with_names_balances_lookups_and_settings(st):
    assert refresh.refresh_invoices(store=st, conn_factory=lambda: FakeConn(_answers())) == {"invoices": 3}
    one, two, three = st.get_invoice(1), st.get_invoice(2), st.get_invoice(3)
    assert (one["customer"], one["job"], one["job_no"], one["total_due"], one["invoice_date"]) == \
        ("Epic Glass", "Cuba City School", "2026-0715-04", 30846.21, "2026-11-02T00:00:00")
    assert one["balance"] == two["balance"] == 30658.21 and three["balance"] == 10.0 and three["customer"] == ""
    look = st.get_meta("invoice_lookups")
    assert look["jobs"][0] == {"id": 7, "name": "Cuba City School", "customer": "Epic Glass", "customer_id": 70, "inquiry_no": "2026-0715-04"}
    assert look["contacts"] == [{"id": 70, "name": "Epic Glass", "contact": "Karl, Phillips", "place": "Kieler, WI"}]
    assert look["tax_statuses"][1] == {"id": 2, "name": "Illinois Tax Excempt"}
    assert st.get_meta("invoice_settings") == {"invoice_cc_percent": "3.4"} and st.get_meta("invoice_tables_missing") == []
    assert st.get_meta("invoice_received") == {"7": "31034.2100"} and st.get_meta("invoices_synced_at")


def test_refresh_before_the_tool_keeps_the_lists_and_names_the_missing_tables(st):
    res = refresh.refresh_invoices(store=st, conn_factory=lambda: FakeConn(_answers(), tables=()))
    assert res == {"invoices": None, "missing": ["T_Invoices", "T_InvoiceLines", "T_InvoicePayments"]}
    assert st.get_meta("invoice_tables_missing") == res["missing"] and st.get_meta("invoice_lookups")["jobs"]


def test_a_failing_lookup_keeps_its_last_good_list(st):
    refresh.refresh_invoices(store=st, conn_factory=lambda: FakeConn(_answers()))
    refresh.refresh_invoices(store=st, conn_factory=lambda: FakeConn(_answers(**{"FROM [T_TaxExemptionStatus]": RuntimeError("locked")})))
    assert len(st.get_meta("invoice_lookups")["tax_statuses"]) == 2


def test_refresh_all_runs_invoices_after_purchasing():
    import inspect
    src = inspect.getsource(refresh.refresh_all)
    assert src.index('("purchasing", refresh_purchase_docs)') < src.index('("invoices", refresh_invoices)') < src.index('("projects", refresh_projects)')
    assert '"invoices": None' in src


def test_a_failed_settings_read_keeps_the_last_settings(st):
    refresh.refresh_invoices(store=st, conn_factory=lambda: FakeConn(_answers()))
    refresh.refresh_invoices(store=st, conn_factory=lambda: FakeConn(_answers(**{"FROM [T_Hub_Settings]": RuntimeError("locked")})))
    assert st.get_meta("invoice_settings") == {"invoice_cc_percent": "3.4"}
