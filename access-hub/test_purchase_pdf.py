# access-hub/test_purchase_pdf.py
import purchase_pdf

DOC = {"doc_type": "Purchase Order", "doc_no": "PO260001", "doc_date": "2026-11-22T00:00:00", "job": "Stock", "vendor": "Acme Supply",
       "required_date": "2026-12-01T00:00:00", "ref_po": "PO260001", "freight_terms": "EXW", "payment_terms": "Net 30",
       "notes": "Deliver to dock 2", "notes_admin": "internal only"}
LINES = [{"item_no": 1, "cbf_part_no": "CBF-1101", "vendor_part_no": "V-9", "finish_code": "SS", "part_description": "Lever handle", "size": "", "qty": 6,
          "uom": "EA", "unit_price": 4.5},
         {"item_no": 2, "cbf_part_no": "GLS-3001", "part_description": "Glass & co <clear>", "qty": 2, "uom": "", "unit_price": None}]
PARTIES = {"vendor": {"company": "Acme Supply", "address_1": "1 Main St", "city": "Chicago", "state": "IL", "zip": "60601"},
           "billing": {"company": "D&M Fabrications, Inc.", "first_name": "Sunil", "last_name": "Singnapure"}, "shipping": {}}


def test_pdf_has_the_heading_parties_lines_total_and_printed_notes_only():
    data = purchase_pdf.build_pdf(DOC, LINES, PARTIES, compress=False)
    assert data[:4] == b"%PDF"
    for s in (b"Purchase Order", b"PO260001", b"Lever handle", b"V-9", b"$27.00", b"Deliver to dock 2", b"Acme Supply", b"Net 30",
              b"Chicago, IL 60601", b"Sunil Singnapure", b"Glass & co <"):     # markup is escaped, not parsed
        assert s in data, s
    assert b"internal only" not in data


def test_an_empty_document_still_prints():
    data = purchase_pdf.build_pdf({"doc_no": "X1"}, [], {})
    assert data[:4] == b"%PDF"


def test_money_and_party_lines():
    assert purchase_pdf._money(-3.25) == "-$3.25" and purchase_pdf._money(1234.5) == "$1,234.50" and purchase_pdf._money(None) == ""
    assert purchase_pdf._party({"company": "Acme", "city": "Chicago", "zip": "60601"}) == ["Acme", "Chicago 60601"]


def test_fractional_and_negative_qty_print_and_the_total_sums_rounded_amounts():
    lines = [{"item_no": 1, "cbf_part_no": "A", "part_description": "x", "qty": 3, "unit_price": 0.335},
             {"item_no": 2, "cbf_part_no": "B", "part_description": "y", "qty": 3, "unit_price": 0.335},
             {"item_no": 3, "cbf_part_no": "C", "part_description": "z", "qty": -1.5, "unit_price": 0.5}]
    data = purchase_pdf.build_pdf({"doc_no": "X1"}, lines, {}, compress=False)
    # 1.01 + 1.01 - 0.75 = 1.27 (the unrounded products would sum to 1.26)
    assert b"$1.27" in data and b"-$0.75" in data and b"$1.26" not in data


def test_it_prints_like_the_clients_own_documents():
    data = purchase_pdf.build_pdf(DOC, LINES, PARTIES, compress=False)
    for s in (b"Doc. No.", b"Doc. Date", b"Fr. Terms", b"Pay. Terms", b"Exp. Date", b"Extended", b"FN.", b"Page 1 of 1"):
        assert s in data, s
    assert b"11/22/2026" in data and b"12/1/2026" in data       # m/d/yyyy, not ISO
    assert b"CBF-1101" not in data                              # Part # is the vendor's number, as on the client's PO
    assert purchase_pdf._day("2025-11-11T00:00:00") == "11/11/2025" and purchase_pdf._day("") == ""
    assert purchase_pdf._num(2000.0) == "2000" and purchase_pdf._num(1.5) == "1.5" and purchase_pdf._num(None) == ""


def test_a_long_document_gets_page_x_of_y_and_repeats_the_grid_heading():
    import io
    import pypdf
    many = [{"vendor_part_no": f"V{i}", "part_description": "x", "qty": 1, "unit_price": 1} for i in range(120)]
    pages = pypdf.PdfReader(io.BytesIO(purchase_pdf.build_pdf({"doc_no": "X1"}, many, {}))).pages
    assert len(pages) > 2
    for n, page in enumerate(pages, 1):
        text = page.extract_text()
        assert f"Page {n} of {len(pages)}" in text and "Extended" in text


def test_the_parts_lines_in_the_route_carry_the_finish_code():
    import inspect
    import purchasing_routes
    assert "finish_code" in inspect.getsource(purchasing_routes._line_out)
