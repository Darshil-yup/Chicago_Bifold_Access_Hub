# access-hub/test_invoice_access.py
"""The gateway's service rules against MemoryBackend (the real ODBC backend is test_invoice_access_db.py)."""
import pytest

import invoice_access as ia
import invoice_rules as rules

HEAD = {"inquiry_id": 7, "invoice_type": "Final", "invoice_no": "50720", "invoice_date": "2026-11-16", "bill_to_id": 70,
        "freight_cost": 24, "freight_markup": 0}
THOMAS = [{"qty": 2, "description": "Bifold Lever Handle in C2 Finish", "unit_price": 29.58},
          {"qty": 2, "description": "Bifold Twinbolt Lock Mechanism", "unit_price": 47.94}]


@pytest.fixture()
def be(monkeypatch):
    import mirror.store as ms
    monkeypatch.setattr(ms, "mirror_store", lambda: (_ for _ in ()).throw(RuntimeError("no mirror")))   # Access alone
    return ia.MemoryBackend()


def _make(be, lines=THOMAS, **kw):
    return ia.create_invoice({**HEAD, **kw}, lines, backend=be)


def test_create_stores_the_lines_and_the_worked_out_amounts(be):
    row, lines = _make(be)
    assert (row["subtotal"], row["freight_billed"], row["cc_charge"], row["total_due"], row["status"]) == (155.04, 24.0, 0.0, 179.04, "Pending")
    assert [(ln["item_no"], ln["amount"]) for ln in lines] == [(1, 59.16), (2, 95.88)] and row["created_by"] == ia.USER


def test_create_ignores_amounts_sent_by_the_browser_and_fills_the_settings(be):
    cfg = rules.settings({"invoice_cc_percent": "3.5", "invoice_freight_markup": "20"})
    row, _ = ia.create_invoice({**HEAD, "invoice_type": "Final", "used_payment_method": "Credit Card", "freight_markup": None, "total_due": 1, "subtotal": 1},
                               THOMAS, cfg=cfg, backend=be)
    assert (row["cc_percent"], row["cc_fixed"], row["freight_markup"]) == (3.5, 0.3, 20.0)
    assert row["freight_billed"] == 28.8 and row["total_due"] == 190.82     # (155.04 + 28.80 + 0.30) / 0.965 = 190.818..., rounded up


def test_create_reports_header_and_line_errors_together(be):
    with pytest.raises(rules.InvoiceError) as e:
        ia.create_invoice({"tax_amount": "x"}, [{"qty": 1}, {"description": "ok", "unit_price": "y"}], backend=be)
    assert set(e.value.fields) == {"tax_amount", "lines.0.description", "lines.1.unit_price"}
    with pytest.raises(rules.InvoiceError) as e:
        ia.create_invoice({}, [], backend=be)
    assert set(e.value.fields) == set(rules.REQUIRED)


def test_duplicate_numbers_are_refused_on_create_and_edit(be):
    _make(be)
    with pytest.raises(ia.DuplicateNumber) as e:
        _make(be, invoice_no=" 50720")
    assert e.value.matches[0]["id"] == 1
    row, _ = _make(be, invoice_no="50721")
    with pytest.raises(ia.DuplicateNumber):
        ia.save_invoice(row["id"], {"invoice_no": "50720"}, [], expected_modified=row["date_modified"], backend=be)


def test_a_number_saved_a_moment_ago_is_refused_even_when_access_and_the_mirror_do_not_show_it_yet(be, monkeypatch):
    monkeypatch.setattr(be, "numbers", lambda: [])        # ACE read lag: the fresh commit is not visible
    row, _ = _make(be)
    with pytest.raises(ia.DuplicateNumber):
        _make(be)
    assert ia.next_number(backend=be) == "50721"
    ia.save_invoice(row["id"], {"invoice_no": "50999"}, [], expected_modified=row["date_modified"], backend=be)
    _make(be, invoice_no="50720")                          # the old number is free again once the edit is saved
    with pytest.raises(ia.DuplicateNumber):
        _make(be, invoice_no="50999")


def test_next_number_and_the_switch(be):
    assert ia.next_number(backend=be) == ""
    _make(be, invoice_no="50714")
    _make(be, invoice_no="CBF-1")
    assert ia.next_number(backend=be) == "50715" and ia.next_number(enabled=False, backend=be) == ""


def test_save_header_and_lines_in_one_go_and_amounts_follow(be):
    row, (a, b) = _make(be)
    row, lines = ia.save_invoice(row["id"], {"tax_amount": 10}, [{"id": a["id"], "qty": 3}, {"id": b["id"]}, {"description": "Freight extra", "unit_price": 5}],
                                 expected_modified=row["date_modified"], backend=be)
    assert [(ln["item_no"], ln["amount"]) for ln in lines] == [(1, 88.74), (2, 95.88), (3, 5.0)]
    assert (row["subtotal"], row["tax_amount"], row["total_due"]) == (189.62, 10.0, 223.62)


def test_only_removed_ids_are_deleted_and_lines_added_elsewhere_survive(be):
    row, (a, b) = _make(be)
    be._put_line(row["id"], {"description": "added in Access", "qty": 1, "unit_price": 1, "item_no": 3, "amount": 1})
    extra = be.list_lines(row["id"])[-1]
    row, lines = ia.save_invoice(row["id"], {}, [{"id": b["id"], "qty": 1}], removed=[a["id"], 987654], expected_modified=row["date_modified"], backend=be)
    assert [ln["id"] for ln in lines] == [b["id"], extra["id"]] and row["subtotal"] == 48.94


def test_reordering_swaps_item_numbers_and_stale_screens_conflict(be):
    row, (a, b) = _make(be)
    row, lines = ia.save_invoice(row["id"], {}, [{"id": b["id"]}, {"id": a["id"]}], expected_modified=row["date_modified"], backend=be)
    assert [(ln["id"], ln["item_no"]) for ln in lines] == [(b["id"], 1), (a["id"], 2)]
    with pytest.raises(ia.ConflictError):
        ia.save_invoice(row["id"], {"notes": "x"}, [], expected_modified="2000-01-01T00:00:00", backend=be)
    with pytest.raises(ia.ConflictError):
        ia.save_invoice(row["id"], {}, [{"id": a["id"]}], removed=[a["id"]], expected_modified=row["date_modified"], backend=be)


def test_untouched_values_are_not_rewritten_and_nothing_changed_writes_nothing(be):
    row, lines = _make(be)
    same, _ = ia.save_invoice(row["id"], {"invoice_no": "50720", "freight_cost": "24.00", "invoice_date": "2026-11-16T00:00:00"},
                              [{"id": ln["id"], "qty": 2.0} for ln in lines], expected_modified=row["date_modified"], backend=be)
    assert same["date_modified"] == row["date_modified"]


def test_paid_invoices_take_status_and_notes_only(be):
    row, lines = _make(be)
    row, _ = ia.save_invoice(row["id"], {"status": "Paid Partial"}, [], expected_modified=row["date_modified"], backend=be)
    with pytest.raises(rules.InvoiceError) as e:
        ia.save_invoice(row["id"], {"tax_amount": 5}, [], expected_modified=row["date_modified"], backend=be)
    assert "status" in e.value.fields
    with pytest.raises(rules.InvoiceError):
        ia.save_invoice(row["id"], {}, [], removed=[lines[0]["id"]], expected_modified=row["date_modified"], backend=be)
    row, _ = ia.save_invoice(row["id"], {"notes": "sent by mail", "status": "Paid in Full"}, [], expected_modified=row["date_modified"], backend=be)
    assert (row["status"], row["notes"]) == ("Paid in Full", "sent by mail")
    with pytest.raises(rules.InvoiceError):
        ia.save_invoice(row["id"], {"status": "Void"}, [], expected_modified=row["date_modified"], backend=be)


def test_delete_only_a_pending_invoice_without_payments_and_its_lines_go_too(be):
    row, _ = _make(be)
    p = ia.add_payment({"inquiry_id": 7, "invoice_id": row["id"], "pay_date": "2026-11-20", "amount": 100}, backend=be)
    assert ia.list_references(row["id"], backend=be) == [{"where": "1 payment recorded against it", "count": 1}]
    with pytest.raises(ia.ReferencedError):
        ia.delete_invoice(row["id"], backend=be)
    ia.delete_payment(p["id"], backend=be)
    ia.delete_invoice(row["id"], backend=be)
    assert be.invoices == {} and be.lines == {}
    row, _ = _make(be, invoice_no="2")
    row, _ = ia.save_invoice(row["id"], {"status": "Paid Partial"}, [], expected_modified=row["date_modified"], backend=be)
    with pytest.raises(rules.InvoiceError):
        ia.delete_invoice(row["id"], backend=be)


def test_payments_need_date_amount_job_and_a_matching_invoice(be):
    row, _ = _make(be)
    with pytest.raises(rules.InvoiceError) as e:
        ia.add_payment({"inquiry_id": 7}, backend=be)
    assert set(e.value.fields) == {"invoice_id", "pay_date", "amount"}
    with pytest.raises(rules.InvoiceError) as e:
        ia.add_payment({"inquiry_id": 8, "invoice_id": row["id"], "pay_date": "2026-11-20", "amount": 5}, backend=be)
    assert "invoice_id" in e.value.fields
    ia.add_payment({"inquiry_id": 7, "invoice_id": row["id"], "pay_date": "2026-11-02", "amount": "31034.21", "reference": "check 1001"}, backend=be)
    ia.add_payment({"inquiry_id": 7, "invoice_id": row["id"], "pay_date": "2026-11-20", "amount": -34.21}, backend=be)
    assert str(ia.received_for(7, backend=be)) == "31000.00" and [p["amount"] for p in ia.list_payments(7, backend=be)] == [31034.21, -34.21]
    with pytest.raises(ia.NotFound):
        ia.delete_payment(999, backend=be)


def test_reference_check_fails_safe_and_missing_tables_are_reported(be, monkeypatch):
    row, _ = _make(be)
    monkeypatch.setattr(be, "count_payments", lambda i: (_ for _ in ()).throw(RuntimeError("locked")))
    assert ia.list_references(row["id"], backend=be)[0]["count"] == 1
    be.missing = ["T_Invoices"]
    with pytest.raises(ia.TablesMissing) as e:
        ia.require_invoice(1, backend=be)
    assert "T_Invoices" in str(e.value)


def test_a_failed_save_changes_nothing(be):
    row, lines = _make(be)
    be.fail_save = True
    with pytest.raises(RuntimeError):
        ia.save_invoice(row["id"], {"tax_amount": 1}, [{"description": "new"}], removed=[lines[0]["id"]], expected_modified=row["date_modified"], backend=be)
    assert len(be.list_lines(row["id"])) == 2 and be.read_invoice(row["id"])["tax_amount"] is None


def test_settings_come_from_t_hub_settings_with_defaults(be):
    be.settings = {"invoice_cc_percent": "3.5"}
    s = ia.load_settings(backend=be)
    assert str(s["cc_percent"]) == "3.5" and str(s["cc_fixed"]) == "0.30"


def test_a_draft_switched_to_card_stores_the_settings_rate_and_charges_with_it(be):
    cfg = rules.settings({"invoice_cc_percent": "3.0", "invoice_cc_fixed": "0.25"})
    row, _ = _make(be)
    row, _ = ia.save_invoice(row["id"], {"invoice_type": "Final", "used_payment_method": "Credit Card"}, [], expected_modified=row["date_modified"], cfg=cfg, backend=be)
    assert (row["cc_percent"], row["cc_fixed"]) == (3.0, 0.25)
    billed, charge = rules.card_fee(179.04, "3.0", "0.25")
    assert (row["total_due"], row["cc_charge"]) == (float(billed), float(charge)) and charge != rules.card_fee(179.04, "3.4", "0.30")[1]
    be.settings = {"invoice_cc_percent": "2.0", "invoice_cc_fixed": "0"}          # without cfg the backend's settings are read
    row2, _ = _make(be, invoice_no="2")
    row2, _ = ia.save_invoice(row2["id"], {"invoice_type": "Final", "used_payment_method": "Credit Card"}, [], expected_modified=row2["date_modified"], backend=be)
    assert (row2["cc_percent"], row2["cc_fixed"]) == (2.0, 0.0)


def test_a_paid_invoice_is_never_re_priced_by_a_later_save(be, monkeypatch):
    row, _ = _make(be, tax_amount=5)
    row, _ = ia.save_invoice(row["id"], {"status": "Paid Partial"}, [], expected_modified=row["date_modified"], backend=be)
    stored = row["total_due"]
    monkeypatch.setattr(rules, "tax_amount", lambda values, sub=None: rules.money(999))
    row, _ = ia.save_invoice(row["id"], {"notes": "mailed"}, [], expected_modified=row["date_modified"], backend=be)
    assert (row["total_due"], row["notes"]) == (stored, "mailed") and be.invoices[row["id"]]["total_due"] == stored
    row, _ = ia.save_invoice(row["id"], {"status": "Paid in Full"}, [], expected_modified=row["date_modified"], backend=be)
    assert row["total_due"] == stored


def test_a_pending_invoice_is_still_re_priced_when_it_leaves_pending_in_the_same_save(be):
    row, lines = _make(be)
    row, _ = ia.save_invoice(row["id"], {"status": "Paid Partial"}, [{"id": lines[0]["id"], "qty": 3}], expected_modified=row["date_modified"], backend=be)
    assert row["subtotal"] == round(3 * 29.58 + 95.88, 2) and row["status"] == "Paid Partial"


def test_the_delete_transaction_rechecks_payments(be):
    row, _ = _make(be)
    be.add_payment({"inquiry_id": 7, "invoice_id": row["id"], "amount": 1}, "x")     # a payment lands after the references check
    with pytest.raises(ia.ReferencedError):
        be.delete_invoice(row["id"])
    assert row["id"] in be.invoices and be.lines


def test_payments_and_deletes_take_the_write_lock(be):
    row, _ = _make(be)
    seen = []

    def spy(name):
        orig = getattr(be, name)
        setattr(be, name, lambda *a, **k: (seen.append(ia._WRITE_LOCK.locked()), orig(*a, **k))[1])
    spy("add_payment")
    p = ia.add_payment({"inquiry_id": 7, "invoice_id": row["id"], "pay_date": "2026-11-20", "amount": 5}, backend=be)
    spy("delete_payment")
    ia.delete_payment(p["id"], backend=be)
    spy("delete_invoice")
    ia.delete_invoice(row["id"], backend=be)
    assert seen == [True, True, True]


def test_an_unreadable_lookup_is_logged_once_not_on_every_refresh(caplog):
    class Cur:
        def execute(self, sql, *a):
            if "T_Invoice_Ship" in sql:
                raise RuntimeError("no such table")

        def fetchall(self):
            return []

    ia._SKIPPED.clear()
    with caplog.at_level("DEBUG", logger="hub.invoice_access"):
        for _ in range(3):
            ia.read_lookups(Cur(), {})
    info = [r for r in caplog.records if r.levelname == "INFO" and "skipped" in r.getMessage()]
    assert sorted(r.getMessage().split()[2] for r in info) == ["ship_terms", "ship_vias"]      # one line each, first refresh only
    ia._SKIPPED.clear()
