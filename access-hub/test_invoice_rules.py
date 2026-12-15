# access-hub/test_invoice_rules.py
"""The workbook's own numbers (Invoice_Temp NEW.xlsx formulas; cached values of the Thomas Door and Cuba City School job files)."""
from datetime import date, datetime
from decimal import Decimal as D
from pathlib import Path

import pytest

import invoice_rules as rules

# Thomas Door (2026-1126-02): 2 x 29.58 (29 + 2 %) and 2 x 47.94 (47 + 2 %), freight 24 with no mark-up, final invoice 50720
THOMAS = [{"qty": 2, "description": "Bifold Lever Handle in C2 Finish", "unit_price": 29.58},
          {"qty": 2, "description": "Bifold Twinbolt Lock Mechanism", "unit_price": 47.94}]
# Cuba City School (2026-0715-04 Rev 2): three door lines without a price and one lump-sum line (qty '-') of 61,692.42;
# deposit invoice 50714 received 31,034.21
CUBA = [{"qty": 1, "description": "6-Panel BiFold Opening; Elev. 1"}, {"qty": 1, "description": "6-Panel BiFold Opening; Elev. 2"},
        {"qty": 1, "description": "6-Panel BiFold Opening; Elev. 3"}, {"qty": None, "description": "Lump sum", "unit_price": "61692.42"}]


def test_thomas_door_final_and_card_invoice_match_the_workbook():
    t = rules.totals(rules.FINAL, {"freight_cost": 24, "freight_markup": 0}, THOMAS)
    assert (t["subtotal"], t["freight_billed"], t["before_tax"], t["after_tax"], t["total_due"]) == \
        (D("155.04"), D("24.00"), D("179.04"), D("179.04"), D("179.04"))
    c = rules.totals("Final", {"used_payment_method": "Credit Card", "freight_cost": 24, "freight_markup": 0, "cc_percent": 3.4, "cc_fixed": 0.30}, THOMAS)
    assert (c["cc_charge"], c["total_due"]) == (D("6.62"), D("185.66"))          # Basics R8 185.66, R9 6.62
    assert rules.deposit_due(t["subtotal"]) == D("77.52")                       # Basics C12


def test_cuba_city_school_deposit_final_and_card_match_the_workbook():
    dep = rules.totals(rules.DEPOSIT, {}, CUBA)
    assert (dep["subtotal"], dep["total_due"]) == (D("61692.42"), D("30846.21"))   # Deposit Inv H25, H28
    fin = rules.totals(rules.FINAL, {"previous_payments": "31034.21", "freight_markup": 15}, CUBA)
    assert (fin["freight_billed"], fin["total_due"]) == (D("0.00"), D("30658.21"))  # no freight cost; Final Inv H30
    card = rules.totals("Final", {"used_payment_method": "Credit Card", "previous_payments": "31034.21", "cc_percent": "3.4", "cc_fixed": "0.30"}, CUBA)
    # Basics R8/R9 work the fee on the amount due (30,658.21). The workbook's Invoice (CC) sheet then forgets the deposit
    # (total due 62,771.80); the Hub keeps the previous payments: 30,658.21 + 1,079.38.
    assert (card["cc_charge"], card["total_due"]) == (D("1079.38"), D("31737.59"))


def test_freight_mark_up_and_the_typed_tax_flow_into_the_totals():
    assert rules.freight_billed(100, 15) == D("115.00") and rules.freight_billed("10.01", 15) == D("11.51")
    assert rules.freight_billed(None, 15) == D("0.00")
    t = rules.totals(rules.FINAL, {"freight_cost": 100, "freight_markup": 15, "tax_amount": "12.345", "tax_state": 6.25,
                                   "previous_payments": 50}, [{"qty": 1, "unit_price": 100}])
    assert (t["before_tax"], t["tax_amount"], t["after_tax"], t["total_due"]) == (D("215.00"), D("12.35"), D("227.35"), D("177.35"))
    assert rules.tax_amount({"tax_state": 6.25, "tax_county": 0.75, "tax_district": 0.5}) == D("0.00")   # percentages calculate nothing


def test_rounding_is_half_up_per_line_then_summed():
    lines = [{"qty": 3, "unit_price": "0.335"}, {"qty": 3, "unit_price": "0.335"}, {"qty": "-1.5", "unit_price": "0.5"}]
    assert [rules.line_amount(ln["qty"], ln["unit_price"]) for ln in lines] == [D("1.01"), D("1.01"), D("-0.75")]
    assert rules.subtotal(lines) == D("1.27")                          # the unrounded products would give 1.26
    assert rules.deposit_due(D("0.05")) == D("0.03") and rules.money("2.675") == D("2.68")
    assert rules.line_amount(2, None) is None and rules.line_amount(None, "61692.42") == D("61692.42")


def test_card_fee_rounds_up_and_charges_nothing_when_nothing_is_due():
    assert rules.card_fee(D("100.00"), 3.4, 0.30) == (D("103.84"), D("3.84"))   # 100.30 / 0.966 = 103.8302 -> up to 103.84
    assert rules.card_fee(D("0"), 3.4, 0.30) == (D("0.00"), D("0.00"))
    assert rules.card_fee(D("-5"), 3.4, 0.30) == (D("-5.00"), D("0.00"))
    assert rules.card_fee(D("100"), 0, 0) == (D("100.00"), D("0.00"))


def test_card_invoice_without_its_own_rate_uses_the_default_rate():
    c = rules.totals("Final", {"used_payment_method": "Credit Card"}, THOMAS)
    assert c["cc_charge"] == D("5.77") and c["total_due"] == D("160.81")       # (155.04 + 0.30) / 0.966 rounded up


def test_money_never_passes_through_float():
    assert rules.dec(0.1) + rules.dec(0.2) == D("0.3")
    for bad in ("abc", True, float("nan"), "inf"):
        with pytest.raises(ValueError):
            rules.dec(bad)


def test_clean_types_every_field_and_lists_every_problem():
    v = rules.clean({"inquiry_id": "12", "invoice_type": "final", "used_payment_method": "Credit Card", "invoice_no": " 50721 ", "invoice_date": "2026-11-23",
                     "tax_amount": 12.5, "cc_percent": "3.4", "status": "issued", "notes": "  ", "subtotal": 999, "bogus": 1})
    assert v == {"inquiry_id": 12, "invoice_type": "Final", "used_payment_method": "Credit Card", "invoice_no": "50721", "invoice_date": datetime(2026, 11, 23),
                 "tax_amount": D("12.5000"), "cc_percent": D("3.4000"), "status": "Pending", "notes": None}      # the old word "issued" reads as Pending
    with pytest.raises(rules.InvoiceError) as e:
        rules.clean({"inquiry_id": 0, "invoice_type": "Receipt", "invoice_date": "23/11/2026", "tax_amount": "x", "tax_state": -1,
                     "status": "Open", "invoice_no": "x" * 51})
    assert set(e.value.fields) == {"inquiry_id", "invoice_type", "invoice_date", "tax_amount", "tax_state", "status", "invoice_no"}


def test_required_lines_payments_and_card_percent():
    assert set(rules.check_required({})) == set(rules.REQUIRED)
    assert rules.check_required({"notes": "x"}, partial=True) == {}
    assert rules.check_required({"invoice_no": None}, partial=True) == {"invoice_no": "Enter the invoice number"}
    assert "cc_percent" in rules.check_required({"cc_percent": D("100")}, partial=True)
    assert rules.check_line({"qty": 1}, new=True) == {"description": "Enter the description"}
    assert rules.check_line({"qty": 1}, new=False) == {} and rules.check_line({"description": None}, new=False)
    assert set(rules.check_payment({})) == {"inquiry_id", "invoice_id", "pay_date", "amount"}
    assert rules.check_payment({"inquiry_id": 1, "invoice_id": 2, "pay_date": datetime(2026, 11, 2), "amount": D("0")}) == {"amount": "Enter an amount other than 0"}


def test_status_changes_and_the_lock_on_paid_invoices():
    rules.check_status("Pending", "Paid Partial")
    rules.check_status(None, "Pending")
    rules.check_status("Paid Partial", "Paid in Full")
    rules.check_status("Draft", "Paid in Full")                # the older words still read: Draft and Issued are Pending
    for old, new in (("Void", "Pending"), ("Paid in Full", "Void")):
        with pytest.raises(rules.InvoiceError):
            rules.check_status(old, new)
    assert [rules.norm_status(s) for s in ("Draft", "issued", "Paid", "Paid Partial", "", None)] == ["Pending", "Pending", "Paid in Full", "Paid Partial", "Pending", "Pending"]
    rules.check_locked({"status": "Pending"}, {"tax_amount": 1}, True)
    rules.check_locked({"status": "Paid Partial"}, {"status": "Paid in Full", "notes": "x"}, False)
    with pytest.raises(rules.InvoiceError):
        rules.check_locked({"status": "Paid Partial"}, {"tax_amount": 1}, False)
    with pytest.raises(rules.InvoiceError):
        rules.check_locked({"status": "Paid in Full"}, {}, True)


def test_number_suggestion_is_highest_plain_number_plus_one_and_can_be_switched_off():
    assert rules.suggest_invoice_no(["50714", "50720", "CBF-9", None, " 50719 "]) == "50721"
    assert rules.suggest_invoice_no(["A-1"]) == "" and rules.suggest_invoice_no([]) == ""
    assert rules.suggest_invoice_no(["50720"], enabled=False) == ""
    rows = [{"id": 1, "invoice_no": "50720"}, {"id": 2, "invoice_no": "50721 "}]
    assert [r["id"] for r in rules.find_duplicates(" 50721", rows)] == [2] and rules.find_duplicates("50721", rows, exclude_id=2) == []
    assert rules.find_duplicates("", rows) == []


def test_job_balance_counts_the_job_once_and_skips_void_invoices():
    deposit = {"total_due": 30846.21, "previous_payments": None, "status": "Paid"}
    final = {"total_due": 30658.21, "previous_payments": 31034.21, "status": "Issued"}
    card = {"total_due": 31737.59, "previous_payments": 31034.21, "status": "Void"}
    assert rules.job_balance([deposit, final, card], D("31034.21")) == \
        {"invoiced": D("61692.42"), "received": D("31034.21"), "outstanding": D("30658.21")}
    assert rules.job_balance([], 0) == {"invoiced": D("0.00"), "received": D("0.00"), "outstanding": D("0.00")}


def test_settings_defaults_and_overrides():
    s = rules.settings({})
    assert (s["cc_percent"], s["cc_fixed"], s["freight_markup"], s["suggest_number"]) == (D("3.4"), D("0.30"), D("15"), True)
    s = rules.settings({"invoice_cc_percent": "3.5", "invoice_cc_fixed": "abc", "invoice_suggest_number": "off",
                        "invoice_freight_markup": "-1", "invoice_company_header": "CBF\\nHighland"})
    assert (s["cc_percent"], s["cc_fixed"], s["freight_markup"], s["suggest_number"], s["company_header"]) == \
        (D("3.5"), D("0.30"), D("15"), False, "CBF\nHighland")
    assert rules.settings({"invoice_cc_percent": "100"})["cc_percent"] == D("3.4")


def test_names_and_tax_notice():
    maps = rules.name_maps({"jobs": [{"id": 7, "name": "Cuba City School", "customer": "Epic Glass", "customer_id": 70, "inquiry_no": "2026-0715-04"}],
                            "contacts": [{"id": 70, "name": "Epic Glass"}, {"id": 71, "name": "Site"}]})
    row = rules.with_names({"id": 1, "inquiry_id": 7, "bill_to_id": 70, "ship_to_id": None}, maps)
    assert (row["job"], row["job_no"], row["customer"], row["ship_to"]) == ("Cuba City School", "2026-0715-04", "Epic Glass", "Epic Glass")
    assert rules.with_names({"id": 2, "inquiry_id": 99, "bill_to_id": 5}, maps)["customer"] == ""
    st = [{"id": 1, "name": "Non Excempt"}, {"id": 2, "name": "Illinois Tax Excempt"}]
    assert rules.tax_notice(2, st) == "Tax exempt: Illinois Tax Excempt"
    assert rules.tax_notice("1;2", st) == "Tax exempt: Illinois Tax Excempt" and rules.tax_notice(1, st) == "" and rules.tax_notice(None, st) == ""


def test_drafts_from_a_job_and_from_a_deposit():
    cfg = rules.settings({})
    job = {"id": 7, "name": "Cuba City School", "customer_id": 70, "inquiry_no": "2026-0715-04"}
    d = rules.deposit_draft(job, [{"id": 70, "name": "Epic Glass"}], cfg, "50714", date(2026, 11, 2))
    assert (d["invoice_type"], d["inquiry_id"], d["bill_to_id"], d["invoice_no"], d["invoice_date"], d["project_line1"], d["ship_via"],
            d["freight_markup"], d["lines"]) == ("Deposit", 7, 70, "50714", "2026-11-02", "Cuba City School", "Will-Call", 15.0, [])
    assert rules.deposit_draft(job, [], cfg, "", date(2026, 11, 2))["bill_to_id"] is None      # the customer is not a known contact
    dep = {"id": 3, "inquiry_id": 7, "bill_to_id": 70, "customer_po": "EG-160", "freight_markup": 15.0, "invoice_no": "50714",
           "tax_amount": 9.0}
    f = rules.final_draft(dep, [{"id": 11, "item_no": 1, "qty": None, "description": "Lump sum", "unit_price": 61692.42, "amount": 61692.42}],
                          D("31034.21"), cfg, "50715", date(2026, 11, 23), card=True)
    assert (f["invoice_type"], f["used_payment_method"], f["invoice_no"], f["previous_payments"], f["customer_po"], f["cc_percent"], f["cc_fixed"]) == \
        ("Final", "Credit Card", "50715", 31034.21, "EG-160", 3.4, 0.3)
    assert f["lines"] == [{"qty": None, "description": "Lump sum", "unit_price": 61692.42, "notes": None}] and "tax_amount" not in f


def test_pdf_path_files_by_customer_date_number_and_project():
    p = rules.pdf_path(Path(r"C:\Inv"), "Epic Glass", "2026-11-02T00:00:00", "50714", "Cuba City School")
    assert p == Path(r"C:\Inv") / "Epic Glass" / "20261102 - 50714 - Cuba City School.pdf"
    assert rules.pdf_path(Path("x"), "A/B", None, "1", "").parent.name == "A-B"
    with pytest.raises(rules.InvoiceError) as e:
        rules.pdf_path(Path("x"), "", "2026-11-02", " ", "P")
    assert set(e.value.fields) == {"bill_to_id", "invoice_no"}


def test_suggest_number_ignores_non_ascii_digits():
    assert rules.suggest_invoice_no(["50720", "²", "٣٤", "１２"]) == "50721"


def test_a_bill_to_without_a_company_is_named_by_its_person():
    maps = rules.name_maps({"jobs": [], "contacts": [{"id": 5, "name": "", "contact": "Brian Bolyard"}]})
    row = rules.with_names({"id": 1, "bill_to_id": 5}, maps)
    assert (row["customer"], row["ship_to"]) == ("Brian Bolyard", "Brian Bolyard")


def test_a_negative_card_fee_is_refused_like_a_fee_of_100_or_more():
    assert rules.check_required({"cc_percent": -5}, partial=True) == {"cc_percent": "The card percentage must be from 0 up to below 100"}
    assert rules.check_required({"cc_fixed": -50}, partial=True) == {"cc_fixed": "Cannot be below 0"}
    assert rules.check_required({"cc_percent": 0, "cc_fixed": 0}, partial=True) == {}                    # 0 is a valid "no fee"
    assert "cc_percent" in rules.check_required({"cc_percent": 100}, partial=True)


def test_negative_header_amounts_refused_but_credit_lines_allowed():
    for k in rules.NON_NEGATIVE:
        assert rules.check_required({k: D("-5")}, partial=True) == {k: "Cannot be below 0"}
    assert rules.check_required({"tax_amount": D("0")}, partial=True) == {}
    assert rules.clean_line({"description": "Credit", "qty": 1, "unit_price": "-20"})["unit_price"] == D("-20.0000")


def test_card_fee_refuses_a_percentage_of_100_or_more():
    for pct in (100, 150, -1):
        with pytest.raises(rules.InvoiceError):
            rules.card_fee(100, pct, 0)
    assert rules.card_fee(100, 0, 0) == (D("100.00"), D("0.00"))
