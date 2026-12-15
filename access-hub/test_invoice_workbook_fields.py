# access-hub/test_invoice_workbook_fields.py
"""What the client's invoice workbooks asked for: tax worked out from the rates, the deposit percent, the Invoice type, the workbook's columns."""
from decimal import Decimal

import pytest

import invoice_access as ia
import invoice_rules as rules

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


def test_leaving_draft_freezes_a_tax_worked_out_from_the_rates(be):
    row, _ = ia.create_invoice({**HEAD, "tax_state": 6.25, "freight_markup": 0}, LINE, backend=be)
    assert row["tax_amount"] is None and row["total_due"] == 3718.75                    # a draft keeps working it out
    issued, _ = ia.save_invoice(row["id"], {"status": "Issued"}, None, expected_modified=row["date_modified"], backend=be)
    assert issued["tax_amount"] == 218.75 and issued["total_due"] == 3718.75
    shown = rules.shown_totals("Final", issued, LINE)
    assert shown["tax_amount"] == Decimal("218.75") and shown["total_due"] == Decimal("3718.75")


def test_an_old_issued_invoice_with_rates_but_no_tax_still_shows_no_tax():
    old = {"status": "Issued", "tax_state": 6.25, "subtotal": 3500, "freight_billed": 0, "total_due": 3500, "cc_charge": 0}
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
