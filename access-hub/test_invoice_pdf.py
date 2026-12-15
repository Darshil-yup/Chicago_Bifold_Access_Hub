# access-hub/test_invoice_pdf.py
import re

import invoice_pdf
import invoice_rules as rules

CFG = rules.settings({})
BILL = {"company": "Epic Glass", "first_name": "Karl", "last_name": "Phillips", "address_1": "3749 Killian Lane", "city": "Kieler",
        "state": "WI", "zip": "53812", "business_phone": "(608) 568-7577", "email": "karl@egcmail.com"}
CUBA = {"invoice_type": "Final", "invoice_no": "50720", "invoice_date": "2026-11-23T00:00:00", "customer": "Epic Glass", "job": "Cuba City School",
        "job_no": "2026-0715-04", "project_line1": "Cuba City School", "customer_po": "EG-160", "ship_via": "Common Carrier",
        "freight_terms": "Customer Prepaid and Add", "previous_payments": 31034.21, "tax_state": 6.25, "tax_amount": 0, "notes": "Thank you & <goodbye>"}
LINES = [{"qty": 1, "description": "6-Panel BiFold Opening; Elev. 1"}, {"qty": None, "description": "Lump sum", "unit_price": 61692.42}]


def _text(inv, lines=LINES, parties=None):
    data = invoice_pdf.build_pdf(inv, lines, parties if parties is not None else {"bill_to": BILL}, CFG, compress=False)
    assert data[:4] == b"%PDF"
    return data


def _has(data: bytes, s: bytes) -> bool:
    """reportlab writes ( and ) inside page text with a backslash before them."""
    return s.replace(b"(", b"\\(").replace(b")", b"\\)") in data


def _pages(data: bytes) -> int:
    return len(re.findall(rb"/Type /Page\b", data))


def test_final_invoice_prints_the_workbook_totals_and_the_ach_page():
    data = _text(CUBA)
    for s in (b"FINAL INVOICE", b"50720", b"CBF-2026-0715-04", b"EG-160", b"Epic Glass", b"Kieler, WI 53812", b"Karl Phillips",
              b"$61,692.42", b"-$31,034.21", b"$30,658.21", b"SALES TAX (state 6.25%)", b"ACH PAYMENT AUTHORIZATION FORM",
              b"Routing Number", b"goodbye", b"Chicago BiFold"):
        assert _has(data, s), s
    assert b"CREDIT CARD PAYMENT AUTHORIZATION FORM" not in data and _pages(data) == 2


def test_deposit_invoice_asks_for_half_and_prints_freight_and_tax_as_tbd():
    data = _text({**CUBA, "invoice_type": "Deposit", "invoice_no": "50714", "previous_payments": None})
    assert b"DEPOSIT INVOICE" in data and b"$30,846.21" in data and b"TBD" in data and b"LESS PREVIOUS PAYMENTS" not in data


def test_card_invoice_adds_the_charge_line_and_a_blank_card_form_with_the_rate_used():
    data = _text({**CUBA, "invoice_type": "Final", "used_payment_method": "Credit Card", "cc_percent": 3.4, "cc_fixed": 0.3})
    for s in (b"CREDIT CARD CHARGE (3.40% + $0.30)", b"$1,079.38", b"$31,737.59", b"CREDIT CARD PAYMENT AUTHORIZATION FORM",
              b"$1,079.38 on this invoice", b"Card Number", b"CVV2 Number"):
        assert _has(data, s), s
    assert _pages(data) == 3 and b"3.50%" not in data


def test_the_printed_rate_follows_the_invoice_not_a_fixed_text():
    data = _text({**CUBA, "invoice_type": "Final", "used_payment_method": "Credit Card", "cc_percent": 3.5, "cc_fixed": 0})
    assert _has(data, b"CREDIT CARD CHARGE (3.50% + $0.00)") and b"$31,770.17" in data      # 30,658.21 / 0.965 = 31,770.166..., rounded up


def test_thomas_door_lines_print_qty_price_and_amount():
    inv = {"invoice_type": "Final", "invoice_no": "50720", "freight_cost": 24, "freight_markup": 0, "customer": "Thomas Door"}
    lines = [{"qty": 2, "description": "Bifold Lever Handle in C2 Finish", "unit_price": 29.58},
             {"qty": 1.5, "description": "Bifold Twinbolt Lock Mechanism", "unit_price": 47.94}]
    data = _text({**inv, "attention": "Brian Bolyard"}, lines, {})
    for s in (b"$59.16", b"1.5", b"$71.91", b"$24.00", b"$155.07", b"Thomas Door", b"Attn: Brian Bolyard"):
        assert s in data, s


def test_an_empty_invoice_still_prints_and_the_header_comes_from_the_setting():
    cfg = rules.settings({"invoice_company_header": "Acme Doors\\nSomewhere 1"})
    data = invoice_pdf.build_pdf({"invoice_no": "X1"}, [], {}, cfg, compress=False)
    assert data[:4] == b"%PDF" and b"Acme Doors" in data and b"Somewhere 1" in data


def test_money_and_quantity_text():
    assert invoice_pdf._money(-3.25) == "-$3.25" and invoice_pdf._money("1234.5") == "$1,234.50" and invoice_pdf._money(None) == "$0.00"
    assert invoice_pdf._num(None) == "-" and invoice_pdf._num(2.0) == "2" and invoice_pdf._num("1.50") == "1.5"


def test_card_rate_prints_with_up_to_four_decimals():
    data = _text({**CUBA, "invoice_type": "Final", "used_payment_method": "Credit Card", "cc_percent": 3.425, "cc_fixed": 0.305})
    assert _has(data, b"CREDIT CARD CHARGE (3.425% + $0.305)") and _has(data, b"a card charge of 3.425% + $0.305 (")
    data = _text({**CUBA, "invoice_type": "Final", "used_payment_method": "Credit Card", "cc_percent": 3.4, "cc_fixed": 0.3})
    assert _has(data, b"(3.40% + $0.30)") and _has(data, b"a card charge of 3.40% + $0.30 (")


def test_a_paid_invoice_prints_its_stored_total_not_a_new_one():
    inv = {**CUBA, "status": "Paid Partial", "subtotal": 1000, "freight_billed": 0, "tax_amount": 0, "previous_payments": 100, "total_due": 1234.56}
    data = _text(inv)
    assert _has(data, b"$1,234.56") and not _has(data, b"$61,592.42")
    assert _has(_text({**inv, "status": "Pending"}), b"$61,592.42")


def test_the_invoice_follows_the_workbook_layout_texts_and_date_style():
    data = _text({**CUBA, "invoice_type": "Deposit", "invoice_date": "2026-11-02T00:00:00"})
    for s in (b"Unfolding Opportunities", b"INVOICE NUMBER:", b"11-02-2026", b"FREIGHT TERMS:", b"PRICE (EA)", b"SUBTOTAL", b"Invoice validity 15 days",
              b"FOB Highland, IN", b"Voice: (708) 532-4365", b"Fax: (219) 315-0196", b"Email: info@chicagobifold.com", b"ATTACH COPY OF VOIDED CHECK HERE"):
        assert _has(data, s), s
    assert invoice_pdf._date("2026-11-02T00:00:00") == "11-02-2026" and invoice_pdf._date("") == ""
    assert _pages(data) == 2


def test_the_logo_is_in_the_pdf_and_a_missing_logo_file_still_prints(monkeypatch):
    assert b"/Subtype /Image" in _text(CUBA)
    monkeypatch.setattr(invoice_pdf, "_logo_file", lambda: None)
    data = _text(CUBA)
    assert b"/Subtype /Image" not in data and _has(data, b"Unfolding Opportunities") and _pages(data) == 2


def test_a_long_invoice_points_at_the_form_that_follows_not_page_2():
    short = _text(CUBA)
    assert _has(short, b"Authorization Form on page 2 of invoice") and _pages(short) == 2
    many = [{"qty": 1, "description": f"Line {i}; a door opening with its finish, framing and hardware listed in full", "unit_price": 10} for i in range(45)]
    long = _text(CUBA, many)
    assert _pages(long) > 2 and _has(long, b"Authorization Form that follows this invoice")
    assert b"page 2 of invoice" not in long and _has(long, b"ACH PAYMENT AUTHORIZATION FORM") and _has(long, b"Line 44;")


def test_quote_sheet_prints_the_job_number_the_subtotal_and_tbd_freight_and_tax_then_the_ach_page():
    data = invoice_pdf.build_pdf(CUBA, LINES, {"bill_to": BILL}, CFG, compress=False, kind="quote")
    for s in (b"QUOTE", b"QUOTE NUMBER", b"QUOTE DATE", b"2026-0715-04", b"Quote validity 15 days", b"$61,692.42", b"TBD", b"ACH PAYMENT AUTHORIZATION FORM"):
        assert _has(data, s), s
    for s in (b"INVOICE NUMBER", b"LESS PREVIOUS PAYMENTS", b"31,034.21", b"30,658.21", b"Invoice validity"):
        assert not _has(data, s), s
    assert _pages(data) == 2


def test_packing_slip_has_no_prices_and_a_crate_column_with_ruled_rows():
    import datetime
    import io
    import pypdf
    data = invoice_pdf.build_pdf(CUBA, LINES, {"bill_to": BILL}, CFG, kind="packing", today=datetime.date(2026, 11, 25))
    reader = pypdf.PdfReader(io.BytesIO(data))
    text = reader.pages[0].extract_text()
    for s in ("PACKING SLIP", "CRATE NO", "SHIP DATE", "11-25-2026", "Common Carrier", "EG-160", "Epic Glass", "6-Panel BiFold Opening", "Highland, IN 46322"):
        assert s in text, s
    for s in ("$", "PRICE", "SUBTOTAL", "ACH", "validity"):
        assert s not in text, s
    assert len(reader.pages) == 1


def test_an_unknown_document_kind_is_refused():
    import pytest
    with pytest.raises(ValueError):
        invoice_pdf.build_pdf(CUBA, LINES, {}, CFG, kind="receipt")


def _extract(data: bytes) -> list:
    import io
    import pypdf
    return [" ".join(pg.extract_text().split()) for pg in pypdf.PdfReader(io.BytesIO(data)).pages]


def test_install_cover_has_who_where_the_openings_and_the_write_in_lines():
    inv = {**CUBA, "project_line2": "100 Main St", "project_line3": "Cuba City, WI 53807", "order_date": "2026-11-02"}
    data = invoice_pdf.build_pdf(inv, LINES, {"bill_to": BILL}, CFG, kind="cover")
    pages = _extract(data)
    assert len(pages) == 1
    for s in ("INSTALLATION INSTRUCTIONS", "CUSTOMER: Epic Glass", "ATTN: Karl Phillips", "karl@egcmail.com", "PROJECT NAME: Cuba City School", "100 Main St",
              "PO NUMBER: EG-160", "ORDER DATE: 11-02-2026", "SHIP DATE", "SPECIFICATIONS", "6-Panel BiFold Opening", "CONFIGURATION", "PANEL TYPE", "INSTALLED BY",
              "Highland, IN 46322"):
        assert s in pages[0], s
    for s in ("PRICE", "$", "ACH", "PANEL TIPE"):
        assert s not in pages[0], s


def test_crate_labels_make_one_page_of_four_identical_labels_per_crate():
    data = invoice_pdf.build_pdf(CUBA, LINES, {"bill_to": BILL}, CFG, kind="labels", crates=3)
    pages = _extract(data)
    assert len(pages) == 3
    for n, text in enumerate(pages, 1):
        assert text.count(f"Crate No. {n} of 3 - Cuba City School") == 4 and text.count("Epic Glass") == 4 and text.count("3749 Killian Lane") == 4
        assert text.count("2640 Condit St.") == 4


def test_crate_labels_need_a_sensible_crate_count():
    import pytest
    for bad in (0, -1, invoice_pdf.MAX_CRATES + 1, None):
        with pytest.raises(ValueError):
            invoice_pdf.build_pdf(CUBA, LINES, {}, CFG, kind="labels", crates=bad)
    assert len(_extract(invoice_pdf.build_pdf(CUBA, LINES, {}, CFG, kind="labels", crates=invoice_pdf.MAX_CRATES))) == invoice_pdf.MAX_CRATES


def test_labels_use_the_ship_to_when_there_is_one():
    ship = {"company": "Cuba City School District", "address_1": "1 School Rd", "city": "Cuba City", "state": "WI", "zip": "53807"}
    text = _extract(invoice_pdf.build_pdf(CUBA, LINES, {"bill_to": BILL, "ship_to": ship}, CFG, kind="labels", crates=1))[0]
    assert text.count("Cuba City School District") == 4 and "Epic Glass" not in text


def test_the_install_cover_prints_the_specification_typed_on_the_invoice():
    inv = {**CUBA, "spec_configuration": "4-panel <left>", "spec_finish": "Black", "installed_by": "Crew A"}
    data = invoice_pdf.build_pdf(inv, LINES, {"bill_to": BILL}, CFG, compress=False, kind="cover")
    assert _has(data, b"4-panel") and _has(data, b"Black") and _has(data, b"Crew A")


def test_a_deposit_percent_and_validity_print_on_the_invoice():
    dep = {**CUBA, "invoice_type": "Deposit", "deposit_percent": 30, "validity": "10 Days", "previous_payments": 0}
    data = _text(dep)
    assert _has(data, b"(30% DEPOSIT)") and _has(data, b"Invoice validity 10 Days")
