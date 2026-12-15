# access-hub/test_invoice_workbook_fields.py
"""What the client's invoice workbooks asked for: tax worked out from the rates, the deposit percent, the Invoice type, the workbook's columns."""
from decimal import Decimal

import pytest

import invoice_access as ia
import invoice_pdf
import invoice_rules as rules
from test_invoice_pdf import BILL, CFG, CUBA, LINES as PDF_LINES

HEAD = {"inquiry_id": 7, "invoice_type": "Final", "invoice_no": "50720", "invoice_date": "2026-11-16", "bill_to_id": 70}
LINE = [{"qty": 1, "description": "Material", "unit_price": 3500}]


@pytest.fixture()
def be(monkeypatch):
    import mirror.store as ms
    monkeypatch.setattr(ms, "mirror_store", lambda: (_ for _ in ()).throw(RuntimeError("no mirror")))
    return ia.MemoryBackend()


def test_tax_is_worked_out_from_the_three_rates_on_the_taxable_part():
    assert rules.totals("Final", {"tax_state": 6.25, "tax_county": 0.75, "tax_district": 0.5}, LINE)["tax_amount"] == Decimal("262.50")   # the workbook's 7.5%
    assert rules.totals("Final", {"tax_state": 6.25, "non_taxable": 500}, LINE)["tax_amount"] == Decimal("187.50")                         # 3000 x 6.25%
    assert rules.totals("Final", {}, LINE)["tax_amount"] == 0                                                                               # no rates, no tax


def test_a_typed_tax_amount_wins_even_when_it_is_zero():
    assert rules.totals("Final", {"tax_state": 7, "tax_amount": 10}, LINE)["tax_amount"] == 10
    assert rules.totals("Final", {"tax_state": 7, "tax_amount": 0}, LINE)["tax_amount"] == 0


def test_the_deposit_is_half_unless_the_invoice_has_its_own_percent():
    assert rules.totals("Deposit", {}, LINE)["total_due"] == Decimal("1750.00")
    assert rules.totals("Deposit", {"deposit_percent": 30}, LINE)["total_due"] == Decimal("1050.00")
    assert rules.totals("Deposit", {"deposit_percent": 0}, LINE)["total_due"] == 0


def test_a_plain_invoice_is_worked_out_like_a_final_and_has_its_own_title():
    import invoice_pdf
    assert rules.totals("Invoice", {"freight_cost": 24, "freight_markup": 0}, LINE) == rules.totals("Final", {"freight_cost": 24, "freight_markup": 0}, LINE)
    assert rules.clean({"invoice_type": "invoice"})["invoice_type"] == "Invoice" and invoice_pdf.TITLES["Invoice"] == "INVOICE"


def test_leaving_pending_freezes_a_tax_worked_out_from_the_rates(be):
    row, _ = ia.create_invoice({**HEAD, "tax_state": 6.25, "freight_markup": 0}, LINE, backend=be)
    assert row["tax_amount"] is None and row["total_due"] == 3718.75                    # a pending invoice keeps working it out
    issued, _ = ia.save_invoice(row["id"], {"status": "Paid Partial"}, None, expected_modified=row["date_modified"], backend=be)
    assert issued["tax_amount"] == 218.75 and issued["total_due"] == 3718.75
    shown = rules.shown_totals("Final", issued, LINE)
    assert shown["tax_amount"] == Decimal("218.75") and shown["total_due"] == Decimal("3718.75")


def test_a_paid_invoice_with_rates_but_no_tax_still_shows_no_tax():
    old = {"status": "Paid in Full", "tax_state": 6.25, "subtotal": 3500, "freight_billed": 0, "total_due": 3500, "cc_charge": 0}
    t = rules.shown_totals("Final", old, LINE)
    assert t["tax_amount"] == 0 and t["total_due"] == 3500 and t["after_tax"] == 3500


def test_the_workbook_columns_round_trip(be):
    extra = {"product_type": "Parts", "deposit_percent": 50, "validity": "15 Days", "expiry_date": "2026-12-01", "allowed_payment_methods": "ACH; Check",
             "used_payment_method": "ACH", "qb_invoice_no": "11559", "qb_invoice_date": "2026-11-17", "shipping_agent": "Pat", "shipping_company": "FedEx Freight",
             "shipping_quote": 410.5, "ship_date": "2026-11-20", "bol_no": "B1", "tracking_no": "T9", "auto_reminder": True,
             "spec_configuration": "4-panel", "spec_finish": "Black", "spec_frame": "Thermal", "spec_panel": "Narrow", "spec_sill": "Low", "spec_glass": "1 inch",
             "installed_by": "Crew A"}
    row, _ = ia.create_invoice({**HEAD, **extra}, LINE, backend=be)
    for k, v in extra.items():
        if k in ("expiry_date", "qb_invoice_date", "ship_date"):
            assert str(row[k]).startswith(v), k            # dates come back as ISO date-times
        else:
            assert row[k] == v, k
    assert row["auto_reminder"] is True and row["allowed_payment_methods"] == "ACH; Check" and row["shipping_quote"] == 410.5
    with pytest.raises(rules.InvoiceError):
        rules.clean({"tracking_no": "x" * 101})


def test_a_payment_can_carry_its_method():
    assert rules.clean_payment({"inquiry_id": 7, "pay_date": "2026-11-17", "amount": 100, "method": "ACH"})["method"] == "ACH"


def test_the_workbook_types_and_statuses_and_the_older_words():
    assert rules.TYPES == ("Deposit", "Final", "Invoice", "Quote") and rules.STATUSES == ("Pending", "Paid Partial", "Paid in Full", "Void")
    assert rules.clean({"status": "paid in full"})["status"] == "Paid in Full" and rules.clean({"status": "Draft"})["status"] == "Pending"
    assert rules.clean({"invoice_type": "credit card"})["invoice_type"] == "Credit Card"          # kept for an invoice saved before
    with pytest.raises(rules.InvoiceError):
        rules.clean({"status": "Open"})


def test_a_quote_is_the_project_total_with_nothing_paid_and_no_card_charge():
    t = rules.totals("Quote", {"freight_cost": 24, "freight_markup": 0, "tax_state": 7, "previous_payments": 100, "used_payment_method": "Credit Card"}, [{"qty": 1, "unit_price": 1000}])
    assert (t["subtotal"], t["tax_amount"], t["cc_charge"], t["total_due"]) == (1000, Decimal("70.00"), 0, Decimal("1094.00"))
    data = invoice_pdf.build_pdf({**CUBA, "invoice_type": "Quote"}, PDF_LINES, {"bill_to": BILL}, CFG, compress=False)
    assert b"QUOTE NUMBER:" in data or b"QUOTE" in data      # a document saved as a Quote prints as the quote


def test_paying_by_card_adds_the_card_charge_and_the_forms_follow_the_allowed_methods():
    inv = {"freight_cost": 24, "freight_markup": 0}
    plain = rules.totals("Invoice", inv, LINE)
    card = rules.totals("Invoice", {**inv, "used_payment_method": "Credit Card"}, LINE)
    assert plain["cc_charge"] == 0 and card["cc_charge"] > 0 and card["total_due"] == plain["total_due"] + card["cc_charge"]
    assert invoice_pdf._forms({}) == (True, False)                                                   # nothing chosen: the ACH form, as before
    assert invoice_pdf._forms({"allowed_payment_methods": "Check; Cash"}) == (False, False)
    assert invoice_pdf._forms({"allowed_payment_methods": "ACH; Credit Card"}) == (True, True)
    assert invoice_pdf._forms({"allowed_payment_methods": "Check", "used_payment_method": "Credit Card"}) == (False, True)
    assert invoice_pdf._forms({"invoice_type": "Credit Card"}) == (True, True)


def test_a_quote_is_not_billed_to_the_job_and_payment_terms_round_trip(be):
    q = {"total_due": 5000, "previous_payments": 0, "status": "Pending", "invoice_type": "Quote"}
    f = {"total_due": 4000, "previous_payments": 0, "status": "Pending", "invoice_type": "Final"}
    assert rules.job_balance([q, f], 1000)["invoiced"] == 4000
    row, _ = ia.create_invoice({**HEAD, "payment_terms": "Net 30 - Payment 30 days after invoice date"}, LINE, backend=be)
    assert ia.require_invoice(row["id"], backend=be)["payment_terms"].startswith("Net 30")


def test_printing_an_invoice_locks_it_and_reopening_lets_it_change_again(be):
    row, lines = ia.create_invoice({**HEAD, "tax_state": 6.25}, LINE, backend=be)
    assert rules.is_editable(row)
    row, _ = ia.save_invoice(row["id"], {"issued_on": "2026-12-16"}, [], expected_modified=row["date_modified"], backend=be)      # what the PDF route does
    assert not rules.is_editable(row) and row["status"] == "Pending" and row["tax_amount"] == 218.75            # the tax printed is frozen
    with pytest.raises(rules.InvoiceError) as e:
        ia.save_invoice(row["id"], {"freight_cost": 99}, [], expected_modified=row["date_modified"], backend=be)
    assert "printed" in e.value.fields["status"] and "Reopen" in e.value.fields["status"]
    with pytest.raises(rules.InvoiceError):
        ia.delete_invoice(row["id"], backend=be)
    row, _ = ia.save_invoice(row["id"], {"issued_on": ""}, [], expected_modified=row["date_modified"], backend=be)           # Reopen
    assert rules.is_editable(row)
    row, _ = ia.save_invoice(row["id"], {"freight_cost": 99}, [], expected_modified=row["date_modified"], backend=be)
    assert row["freight_cost"] == 99


def test_a_package_needs_a_size_and_weight_above_zero():
    import invoice_packages as pk
    for bad in ({"weight": 0}, {"length": 0}, {"height": "-3"}, {"width": 1e9}):
        with pytest.raises(rules.InvoiceError):
            pk.clean({"package_type": "Glass", "length": 96, "width": 48, "height": 12, "weight": 500, **bad})
    assert pk.clean({"weight": 10000})["weight"] == Decimal("10000")
