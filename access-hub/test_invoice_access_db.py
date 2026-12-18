# access-hub/test_invoice_access_db.py
"""The tables tool and AccessBackend against a COPY of the scratch Access database made inside the test (never the live share,
never the scratch file itself). Skipped when the scratch file is not there."""
import shutil
import sys
from decimal import Decimal
from pathlib import Path

import pytest

import invoice_access as ia
import invoice_rules as rules

sys.path.insert(0, str(Path(__file__).parent / "tools"))
import add_invoice_tables_to_access as tool  # noqa: E402

SCRATCH = Path(r"D:\HubDev\e2e\DBMS_be.e2e.accdb")
pytestmark = pytest.mark.skipif(not SCRATCH.is_file(), reason="scratch Access database not available")


def _factory(path):
    import pyodbc

    def make():
        # autocommit like the Hub's real connection (access_bridge_test.get_connection): proves the save transaction switches it off
        return pyodbc.connect(f"DRIVER={{Microsoft Access Driver (*.mdb, *.accdb)}};DBQ={path};", autocommit=True)
    return make


def _invoice_tables(conn):
    return {r.table_name for r in conn.cursor().tables(tableType="TABLE")} & {"T_Invoices", "T_InvoiceLines", "T_InvoicePayments"}


@pytest.fixture(scope="module")
def copy(tmp_path_factory):
    dst = tmp_path_factory.mktemp("inv") / "scratch.accdb"
    shutil.copy2(SCRATCH, dst)
    return dst


@pytest.fixture(scope="module")
def ready(copy):
    assert tool.main(["--be", str(copy)]) == 0
    return copy


@pytest.fixture()
def be(ready, monkeypatch):
    import mirror.store as ms
    monkeypatch.setattr(ms, "mirror_store", lambda: (_ for _ in ()).throw(RuntimeError("no mirror")))   # Access alone
    return ia.AccessBackend(conn_factory=_factory(ready))


@pytest.fixture()
def look(be):
    conn = be._conn()
    try:
        return ia.read_lookups(conn.cursor(), {})
    finally:
        conn.close()


def test_before_the_tool_every_call_says_the_tables_are_missing(tmp_path):
    raw = tmp_path / "raw.accdb"
    shutil.copy2(SCRATCH, raw)
    with pytest.raises(ia.TablesMissing) as e:
        ia.AccessBackend(conn_factory=_factory(raw)).numbers()
    assert e.value.missing == ["T_Invoices", "T_InvoiceLines", "T_InvoicePayments"]


def test_tool_made_a_backup_the_tables_the_folder_row_and_the_settings(ready, capsys):
    backups = list(ready.parent.glob("scratch.backup-*-invoices.accdb"))
    assert backups
    old = _factory(backups[0])()                                                     # the backup predates the DDL: no invoice tables in it
    try:
        assert _invoice_tables(old) == set()
    finally:
        old.close()
    conn = _factory(ready)()
    try:
        assert _invoice_tables(conn) == {"T_Invoices", "T_InvoiceLines", "T_InvoicePayments"}
        cur = conn.cursor()
        cols = {c.column_name: c.type_name for c in cur.columns(table="T_Invoices")}
        assert cols["ID"] == "COUNTER" and cols["TotalDue"] == "CURRENCY" and cols["CCPercent"] == "CURRENCY" and cols["Notes"] == "LONGCHAR"
        assert {c.column_name for c in cur.columns(table="T_InvoiceLines")} == {"ID", "Invoice_ID", "Item_No", "Qty", "Description",
                                                                                "Unit_Price", "Amount", "Notes"}
        assert cur.execute("SELECT [Path] FROM [T_Directory] WHERE [Purpose] = ?", ("Invoice Documents",)).fetchone()[0] == r"Z:\Database\Invoice"
        got = dict(cur.execute("SELECT [SettingName], [SettingValue] FROM [T_Hub_Settings] WHERE [SettingName] LIKE 'invoice%'").fetchall())
    finally:
        conn.close()
    assert got["invoice_cc_percent"] == "3.4" and got["invoice_cc_fixed"] == "0.30" and got["invoice_freight_markup"] == "15"
    assert rules.settings(got)["company_header"].splitlines()[0] == "Chicago BiFold"
    capsys.readouterr()
    assert tool.main(["--be", str(ready), "--no-backup"]) == 0                       # second run: nothing to do
    assert "everything was already in place" in capsys.readouterr().out


def test_tool_refuses_a_file_that_is_open_or_missing(tmp_path, capsys):
    raw = tmp_path / "open.accdb"
    shutil.copy2(SCRATCH, raw)
    held = _factory(raw)()                                                           # someone has the database open
    try:
        assert tool.main(["--be", str(raw)]) == 1
    finally:
        held.close()
    chk = _factory(raw)()
    try:
        assert _invoice_tables(chk) == set()                                         # refusal left the file untouched
    finally:
        chk.close()
    assert "Close Access" in capsys.readouterr().out and not list(tmp_path.glob("*.backup-*"))
    assert tool.main(["--be", str(tmp_path / "nope.accdb")]) == 1


def test_lookups_jobs_contacts_and_tax_statuses_read_from_the_real_tables(look):
    assert len(look["jobs"]) > 1000 and {"id", "name", "customer", "customer_id", "inquiry_no"} == set(look["jobs"][0])
    assert len(look["contacts"]) > 1000 and set(look["contacts"][0]) == {"id", "name", "contact", "place"}   # never the Password column
    assert look["tax_statuses"][0] == {"id": 1, "name": "Non Excempt"}


def test_create_save_and_delete_round_trip_with_exact_money(be, look):
    job = look["jobs"][0]
    head = {"inquiry_id": job["id"], "invoice_type": "Final", "used_payment_method": "Credit Card", "invoice_no": "ZZPLAN-50720", "invoice_date": "2026-11-16",
            "bill_to_id": look["contacts"][0]["id"], "freight_cost": 24, "freight_markup": 0, "cc_percent": 3.4, "cc_fixed": 0.3,
            "notes": "n" * 3000}
    row, lines = ia.create_invoice(head, [{"qty": 2, "description": "Bifold Lever Handle in C2 Finish", "unit_price": 29.58},
                                          {"qty": 2, "description": "Bifold Twinbolt Lock Mechanism", "unit_price": 47.94}], backend=be)
    assert (row["subtotal"], row["freight_billed"], row["cc_charge"], row["total_due"]) == (155.04, 24.0, 6.62, 185.66)
    assert row["created_by"] == ia.USER and row["invoice_date"].startswith("2026-11-16") and len(row["notes"]) == 3000
    assert [(ln["item_no"], ln["amount"]) for ln in lines] == [(1, 59.16), (2, 95.88)]
    a, b = lines
    row, lines = ia.save_invoice(row["id"], {"tax_amount": "1.005"}, [{"id": b["id"], "qty": "1.5"}, {"description": "Lump sum", "unit_price": "0.0049"}],
                                 removed=[a["id"]], expected_modified=row["date_modified"], backend=be)
    assert [(ln["item_no"], ln["qty"], ln["amount"]) for ln in lines] == [(2, 1.5, 71.91), (3, None, 0.0)]
    assert (row["subtotal"], row["tax_amount"]) == (71.91, 1.005)      # Currency keeps four decimals; the totals use cents
    conn = be._conn()
    try:
        assert conn.cursor().execute("SELECT [TotalDue] FROM [T_Invoices] WHERE [ID] = ?", (row["id"],)).fetchone()[0] == Decimal("100.6500")   # (71.91 + 24 + 1.01 + 0.30) / 0.966, up
    finally:
        conn.close()
    ia.delete_invoice(row["id"], backend=be)
    assert be.read_invoice(row["id"]) is None and be.list_lines(row["id"]) == []


class _FailOnLineInsert:
    """Wraps a pyodbc connection: every INSERT into T_InvoiceLines fails, as a locked table or a bad value would."""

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

    def tables(self, **kw):
        return self._cur.tables(**kw)

    def columns(self, **kw):
        return self._cur.columns(**kw)

    def execute(self, sql, *args):
        if sql.startswith("INSERT INTO [T_InvoiceLines]"):
            raise RuntimeError("simulated failure")
        self._cur.execute(sql, *args)
        return self

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()


def test_a_failed_save_rolls_back_the_header_and_every_line(be, look, ready):
    head = {"inquiry_id": look["jobs"][0]["id"], "invoice_type": "Final", "invoice_no": "ZZPLAN-2", "invoice_date": "2026-11-16",
            "bill_to_id": look["contacts"][0]["id"]}
    row, lines = ia.create_invoice(head, [{"qty": 1, "description": "a", "unit_price": 5}], backend=be)
    bad = ia.AccessBackend(conn_factory=lambda: _FailOnLineInsert(_factory(ready)()))
    with pytest.raises(RuntimeError):
        ia.save_invoice(row["id"], {"tax_amount": 9}, [{"id": lines[0]["id"], "qty": 9}, {"description": "b"}], expected_modified=row["date_modified"],
                        backend=bad)
    assert [(ln["id"], ln["qty"]) for ln in ia.list_lines(row["id"], backend=be)] == [(lines[0]["id"], 1.0)]
    again = be.read_invoice(row["id"])
    assert again["tax_amount"] is None and again["date_modified"] == row["date_modified"]
    with pytest.raises(RuntimeError):                                                  # a failed create leaves no header behind
        ia.create_invoice({**head, "invoice_no": "ZZPLAN-3"}, [{"description": "x"}], backend=bad)
    assert not any(r["invoice_no"] == "ZZPLAN-3" for r in be.numbers())
    ia.delete_invoice(row["id"], backend=be)


def test_lines_added_in_access_meanwhile_survive(be, look):
    head = {"inquiry_id": look["jobs"][0]["id"], "invoice_type": "Deposit", "invoice_no": "ZZPLAN-4", "invoice_date": "2026-11-16",
            "bill_to_id": look["contacts"][0]["id"]}
    row, (a, b) = ia.create_invoice(head, [{"description": "a", "qty": 1, "unit_price": 10}, {"description": "b", "qty": 1, "unit_price": 20}], backend=be)
    other, lines = be.save_invoice(row["id"], {}, [], {}, [{"description": "added in Access", "qty": 1, "unit_price": 3, "item_no": 3, "amount": 3}], "Access user")
    extra = lines[-1]
    row, lines = ia.save_invoice(row["id"], {}, [{"id": b["id"], "qty": 2}], removed=[a["id"], 987654321], expected_modified=other["date_modified"], backend=be)
    assert [ln["id"] for ln in lines] == [b["id"], extra["id"]] and (row["subtotal"], row["total_due"]) == (43.0, 21.5)
    ia.delete_invoice(row["id"], backend=be)


def test_numbers_duplicates_payments_and_settings_on_the_real_tables(be, look):
    job = look["jobs"][0]["id"]
    head = {"inquiry_id": job, "invoice_type": "Final", "invoice_no": "50714", "invoice_date": "2026-11-02", "bill_to_id": look["contacts"][0]["id"]}
    row, _ = ia.create_invoice(head, [], backend=be)
    assert ia.next_number(backend=be) == "50715"
    with pytest.raises(ia.DuplicateNumber):
        ia.create_invoice({**head, "invoice_no": "50714 "}, [], backend=be)
    p = ia.add_payment({"inquiry_id": job, "invoice_id": row["id"], "pay_date": "2026-11-02", "amount": "31034.21", "reference": "check 1001"}, backend=be)
    assert (p["amount"], p["reference"], p["pay_date"][:10], p["created_by"]) == (31034.21, "check 1001", "2026-11-02", ia.USER)
    assert ia.received_for(job, backend=be) == Decimal("31034.21")
    assert [x["id"] for x in ia.list_payments_many([job, 999999], backend=be)] == [p["id"]]          # one read for several jobs
    r2, _ = ia.create_invoice({**head, "invoice_no": "50790"}, [{"qty": 1, "description": "Part", "unit_price": 5}], backend=be)
    many = ia.list_lines_many([row["id"], r2["id"]], backend=be)
    assert [(x["invoice_id"], x["description"]) for x in many] == [(r2["id"], "Part")] and ia.list_lines_many([], backend=be) == []
    ia.delete_invoice(r2["id"], backend=be)
    with pytest.raises(ia.ReferencedError):
        ia.delete_invoice(row["id"], backend=be)
    conn = be._conn()
    try:
        assert ia.read_payment_totals(conn.cursor())[job] == Decimal("31034.21")
    finally:
        conn.close()
    ia.delete_payment(p["id"], backend=be)
    ia.delete_invoice(row["id"], backend=be)
    assert str(ia.load_settings(backend=be)["cc_percent"]) == "3.4"


def test_a_rerun_of_the_tool_retries_a_missing_index(tmp_path, capsys):
    path = tmp_path / "idx.accdb"
    shutil.copy2(SCRATCH, path)
    assert tool.main(["--be", str(path), "--no-backup"]) == 0
    conn = _factory(path)()
    try:
        conn.cursor().execute("DROP INDEX [uq_T_Invoices_no] ON [T_Invoices]")
    finally:
        conn.close()
    capsys.readouterr()
    assert tool.main(["--be", str(path), "--no-backup"]) == 0
    assert "INDEX   uq_T_Invoices_no" in capsys.readouterr().out
    conn = _factory(path)()
    try:
        assert "uq_T_Invoices_no" in {r.index_name for r in conn.cursor().statistics("T_Invoices")}
    finally:
        conn.close()


def test_the_delete_transaction_refuses_when_a_payment_exists(be, look):
    job = look["jobs"][0]
    row, _ = ia.create_invoice({"inquiry_id": job["id"], "invoice_type": "Final", "invoice_no": "ZZPLAN-DEL1", "invoice_date": "2026-11-16",
                                "bill_to_id": look["contacts"][0]["id"]}, [{"qty": 1, "description": "x", "unit_price": 5}], backend=be)
    p = ia.add_payment({"inquiry_id": job["id"], "invoice_id": row["id"], "pay_date": "2026-11-20", "amount": 1}, backend=be)
    try:
        with pytest.raises(ia.ReferencedError):
            be.delete_invoice(row["id"])                       # straight to the backend: only its own re-check stands in the way
        assert be.read_invoice(row["id"]) is not None and be.list_lines(row["id"])
    finally:
        ia.delete_payment(p["id"], backend=be)
        ia.delete_invoice(row["id"], backend=be)


def test_ship_via_and_ship_terms_lists_are_seeded_and_read_into_the_lookups(look):
    assert [o["name"] for o in look["ship_vias"]][:2] == ["Common Carrier", "FedEx Freight"] and len(look["ship_vias"]) == 8
    assert [o["name"] for o in look["ship_terms"]] == ["Prepaid and Add", "Collect", "N/A"]


def test_the_upgrade_tool_step_previews_without_changes_then_builds_the_same_tables(tmp_path):
    sys.path.insert(0, str(Path(__file__).parent.parent / "deploy" / "database-changes"))
    import upgrade_database as up
    path = tmp_path / "up.accdb"
    shutil.copy2(SCRATCH, path)
    conn = _factory(path)()
    try:
        assert up.step_invoice_tables(conn, False, None) > 0 and _invoice_tables(conn) == set()     # a preview writes nothing
        assert up.step_invoice_tables(conn, True, None) > 0 and _invoice_tables(conn) == {"T_Invoices", "T_InvoiceLines", "T_InvoicePayments"}
        assert up.step_invoice_tables(conn, False, None) == 0                                         # nothing left: the verify pass is clean
    finally:
        conn.close()
    assert tool.main(["--be", str(path), "--no-backup"]) == 0


def test_access_itself_refuses_a_second_invoice_with_the_same_number(be):
    """The unique index is the last line of defence when two saves race past the Hub's own check."""
    head = {"inquiry_id": 7, "invoice_type": "Final", "invoice_no": "UQ-1", "invoice_date": "2026-11-16", "bill_to_id": 70}
    line = [{"qty": 1, "description": "x", "unit_price": 1}]
    row, _ = ia.create_invoice(head, line, backend=be)
    try:
        with pytest.raises(ia.DuplicateNumber):
            be.insert_invoice({"inquiry_id": 7, "invoice_type": "Final", "invoice_no": "UQ-1", "invoice_date": "2026-11-16", "bill_to_id": 70,
                               "status": "Draft"}, [], "test")      # straight to the backend: skips the Hub's own check
    finally:
        be.delete_invoice(row["id"])


def test_a_half_seeded_list_is_finished_but_an_edited_one_is_left_alone(tmp_path, capsys):
    path = tmp_path / "seed.accdb"
    shutil.copy2(SCRATCH, path)
    assert tool.main(["--be", str(path), "--no-backup"]) == 0
    conn = _factory(path)()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM [T_Invoice_ShipTerms] WHERE [Name] = 'Collect'")                    # a run cut off part-way
        cur.execute("DELETE FROM [T_Invoice_ShipVia]")
        cur.execute("INSERT INTO [T_Invoice_ShipVia] ([Name]) VALUES ('Our own truck')")             # the client's own list
    finally:
        conn.close()
    capsys.readouterr()
    assert tool.main(["--be", str(path), "--no-backup"]) == 0
    conn = _factory(path)()
    try:
        cur = conn.cursor()
        assert {r[0] for r in cur.execute("SELECT [Name] FROM [T_Invoice_ShipTerms]").fetchall()} == {"Prepaid and Add", "Collect", "N/A"}
        assert [r[0] for r in cur.execute("SELECT [Name] FROM [T_Invoice_ShipVia]").fetchall()] == ["Our own truck"]
    finally:
        conn.close()


def test_the_upgrade_adds_a_missing_balance_index_and_link_to_an_older_table(tmp_path):
    sys.path.insert(0, str(Path(__file__).parent.parent / "deploy" / "database-changes"))
    import upgrade_database as up
    path = tmp_path / "bal.accdb"
    shutil.copy2(SCRATCH, path)
    conn = _factory(path)()
    try:
        if not up.table_exists(conn, up.TIMEOFF_LOG):
            pytest.skip("scratch database has no time-off table")
        assert up.step_timeoff_balances(conn, True, {"manual": 0}) >= 0
        cur = conn.cursor()
        cur.execute(f"DROP INDEX idx_{up.TIMEOFF_BALANCES}_emp_year ON [{up.TIMEOFF_BALANCES}]")
        assert up.step_timeoff_balances(conn, False, {"manual": 0}) == 1                                      # the preview sees the missing index
        assert up.step_timeoff_balances(conn, True, {"manual": 0}) == 1
        assert up.step_timeoff_balances(conn, False, {"manual": 0}) == 0                                      # and it is back
    finally:
        conn.close()


def test_a_line_or_payment_cannot_point_at_an_invoice_that_does_not_exist(ready):
    conn = _factory(ready)()
    try:
        cur = conn.cursor()
        with pytest.raises(Exception) as e:
            cur.execute("INSERT INTO [T_InvoiceLines] ([Invoice_ID], [Item_No]) VALUES (987654, 1)")
        assert type(e.value).__name__ == "IntegrityError"
        with pytest.raises(Exception) as e:
            cur.execute("INSERT INTO [T_InvoicePayments] ([Inquiry_ID], [Invoice_ID], [Amount]) VALUES (1, 987654, 5)")
        assert type(e.value).__name__ == "IntegrityError"
    finally:
        conn.close()


# ── the client's "Invoice Table Format" workbook ───────────────────────────────

def _cols(path, table):
    conn = _factory(path)()
    try:
        return {r.column_name for r in conn.cursor().columns(table=table)}
    finally:
        conn.close()


def test_tables_carry_the_workbooks_columns_package_table_and_lists(ready):
    assert {c for c, _t in tool.INVOICE_EXTRA} <= _cols(ready, "T_Invoices")
    assert {"Inquiry_ID", "PackageType", "FreightClass", "NMFC", "LengthOver96", "RoundedClass"} <= _cols(ready, "T_ShippingPackages")
    conn = _factory(ready)()
    try:
        cur = conn.cursor()
        names = lambda t: {r[0] for r in cur.execute(f"SELECT [Name] FROM [{t}]").fetchall()}
        assert names("T_Invoice_PaymentMethod") == {"ACH", "Check", "Cash", "Credit Card", "Debit Card", "Website"}
        assert names("T_Invoice_ProductType") == {"Parts", "Service"}
        assert names("T_Shipping_PackageType") == {"Panel", "Framing", "Glass", "Hardware"}
    finally:
        conn.close()


def test_an_older_t_invoices_gets_the_new_columns_and_keeps_its_rows(tmp_path):
    db = tmp_path / "old.accdb"
    shutil.copy2(SCRATCH, db)
    assert tool.main(["--be", str(db), "--no-backup"]) == 0
    conn = _factory(db)()
    try:                                                       # make it look like a T_Invoices made before the workbook: drop two columns, keep a row
        cur = conn.cursor()
        cur.execute("INSERT INTO [T_Invoices] ([Invoice_No], [InvoiceType], [Status]) VALUES ('OLD-1', 'Final', 'Draft')")
        cur.execute("ALTER TABLE [T_Invoices] DROP COLUMN [BOL_No]")
        cur.execute("ALTER TABLE [T_Invoices] DROP COLUMN [Send_Auto_Reminder]")
        assert not {"BOL_No", "Send_Auto_Reminder"} & _cols(db, "T_Invoices")
    finally:
        conn.close()
    assert tool.main(["--be", str(db), "--no-backup"]) == 0
    assert {"BOL_No", "Send_Auto_Reminder"} <= _cols(db, "T_Invoices")
    conn = _factory(db)()
    try:
        assert conn.cursor().execute("SELECT COUNT(*) FROM [T_Invoices] WHERE [Invoice_No] = 'OLD-1'").fetchone()[0] == 1
    finally:
        conn.close()


def test_freight_terms_the_workbook_lists_are_added_once_and_nothing_else_changes(tmp_path):
    db = tmp_path / "ft.accdb"
    shutil.copy2(SCRATCH, db)
    conn = _factory(db)()
    try:
        cur = conn.cursor()
        if not any(True for _ in cur.tables(table="T_Freight_Terms", tableType="TABLE")):
            pytest.skip("the scratch database has no T_Freight_Terms")
        before = {r[0] for r in cur.execute("SELECT [IncoTerms] FROM [T_Freight_Terms]").fetchall()}
    finally:
        conn.close()
    assert tool.main(["--be", str(db), "--no-backup"]) == 0 and tool.main(["--be", str(db), "--no-backup"]) == 0
    conn = _factory(db)()
    try:
        rows = [r[0] for r in conn.cursor().execute("SELECT [IncoTerms] FROM [T_Freight_Terms]").fetchall()]
    finally:
        conn.close()
    assert before <= set(rows) and {"FOBO", "FOBD", "FP", "FC", "TPB"} <= set(rows)
    assert len(rows) == len(set(rows))                         # a second run added nothing again


def test_the_workbook_columns_packages_and_payment_method_round_trip_in_access(be):
    import invoice_packages as pk
    head = {"inquiry_id": 7, "invoice_type": "Invoice", "invoice_no": "WB-90001", "invoice_date": "2026-12-01", "bill_to_id": 70, "product_type": "Parts",
            "deposit_percent": 40, "validity": "15 Days", "expiry_date": "2026-12-16", "allowed_payment_methods": "ACH; Check", "used_payment_method": "ACH",
            "qb_invoice_no": "11559", "qb_invoice_date": "2026-12-02", "shipping_agent": "Pat", "shipping_company": "FedEx Freight", "shipping_quote": 410.5,
            "ship_date": "2026-12-03", "bol_no": "B1", "tracking_no": "T9", "auto_reminder": True, "spec_configuration": "4-panel", "installed_by": "Crew A",
            "tax_state": 6.25}
    row, _ = ia.create_invoice(head, [{"qty": 2, "description": "Handle", "unit_price": 29.58}], backend=be)
    got = ia.require_invoice(row["id"], backend=be)
    assert got["invoice_type"] == "Invoice" and got["allowed_payment_methods"] == "ACH; Check" and got["auto_reminder"] is True
    assert got["shipping_quote"] == 410.5 and got["expiry_date"].startswith("2026-12-16") and got["spec_configuration"] == "4-panel" and got["tax_amount"] is None
    assert got["total_due"] == 62.86                         # 59.16 + 6.25% (3.70) worked out and not stored while it is a draft
    issued, _ = ia.save_invoice(row["id"], {"status": "Paid Partial"}, None, expected_modified=got["date_modified"], backend=be)
    assert issued["tax_amount"] == 3.7 and issued["total_due"] == 62.86
    pay = ia.add_payment({"inquiry_id": 7, "invoice_id": row["id"], "pay_date": "2026-12-04", "amount": 20, "method": "Check", "reference": "1042"}, backend=be)
    assert pay["method"] == "Check"
    p = pk.save_package(7, {"package_type": "Glass", "length": 96, "width": 48, "height": 12, "weight": 500}, backend=be)
    assert p["nmfc"] == "86700-15 FLAT GLASS CRATED" and p["number"] >= 1 and p["length_over_96"] is False
    assert pk.save_package(7, {"weight": 900}, p["id"], backend=be)["weight"] == 900
    pk.delete_package(7, p["id"], backend=be)
    conn = be._conn()
    try:
        assert ia.missing_tables(conn) == []
    finally:
        conn.close()


def test_a_rule_table_cut_off_part_way_is_finished_but_the_clients_own_rows_are_kept(tmp_path):
    import pyodbc
    mine = tmp_path / "mine.accdb"
    shutil.copy2(SCRATCH, mine)
    assert tool.main(["--be", str(mine), "--no-backup"]) == 0

    def run(sql, *a):
        c = pyodbc.connect(f"DRIVER={{Microsoft Access Driver (*.mdb, *.accdb)}};DBQ={mine};", autocommit=True)
        try:
            cur = c.cursor()
            cur.execute(sql, *a)
            return cur.fetchall() if sql.lstrip().upper().startswith("SELECT") else None
        finally:
            c.close()
    want = run("SELECT COUNT(*) FROM [T_Freight_Class_Rows]")[0][0]
    run("DELETE FROM [T_Freight_Class_Rows] WHERE [Density] > 9")              # a run that stopped at density 9
    assert run("SELECT COUNT(*) FROM [T_Freight_Class_Rows]")[0][0] == 10
    assert tool.main(["--be", str(mine), "--no-backup"]) == 0
    assert run("SELECT COUNT(*) FROM [T_Freight_Class_Rows]")[0][0] == want       # finished
    run("UPDATE [T_Invoice_Types] SET [Pdf_Title] = 'OUR OWN TITLE' WHERE [Name] = 'Quote'")
    run("DELETE FROM [T_Invoice_Types] WHERE [Name] = 'Final'")                   # the client edited and removed: not ours any more
    assert tool.main(["--be", str(mine), "--no-backup"]) == 0
    assert [r[0] for r in run("SELECT [Name] FROM [T_Invoice_Types] ORDER BY [Sort_Order]")] == ["Deposit", "Invoice", "Quote"]
    assert run("SELECT [Pdf_Title] FROM [T_Invoice_Types] WHERE [Name] = 'Quote'")[0][0] == "OUR OWN TITLE"
