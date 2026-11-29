from datetime import date, datetime

import pytest

import purchasing_rules as rules


def test_clean_types_every_kind_and_blanks_become_none():
    out = rules.clean({"doc_type_id": "3", "doc_no": "  PO260001 ", "vendor_id": 93, "doc_date": "2026-11-22", "status": "open",
                       "notes": "   ", "required_date": "2026-12-01T00:00:00", "unknown_key": "x"})
    assert out == {"doc_type_id": 3, "doc_no": "PO260001", "vendor_id": 93, "doc_date": datetime(2026, 11, 22), "status": "Open",
                   "notes": None, "required_date": datetime(2026, 12, 1)}


def test_clean_reports_every_bad_field():
    with pytest.raises(rules.PurchaseError) as e:
        rules.clean({"doc_type_id": "x", "vendor_id": 0, "doc_date": "22/11/2026", "status": "Pending", "doc_no": "P" * 256})
    assert set(e.value.fields) == {"doc_type_id", "vendor_id", "doc_date", "status", "doc_no"}


def test_clean_line_allows_negative_quantity_and_price_for_credit_memos():
    assert rules.clean_line({"qty": "-2", "unit_price": "-4.5", "part_id": 7, "part_status": "close"}) == \
        {"qty": -2, "unit_price": -4.5, "part_id": 7, "part_status": "Close"}
    with pytest.raises(rules.PurchaseError) as e:
        rules.clean_line({"qty": "1.5", "unit_price": "abc", "expected_date": "soon"})
    assert set(e.value.fields) == {"qty", "unit_price", "expected_date"}


def test_required_on_create_and_only_cleared_fields_on_edit():
    assert set(rules.check_required({})) == {"doc_type_id", "doc_no", "doc_date", "project_id", "billing_id", "shipping_id",
                                             "vendor_id", "status"}
    assert rules.check_required({"notes": "x"}, partial=True) == {}
    assert set(rules.check_required({"billing_id": None, "notes": "x"}, partial=True)) == {"billing_id"}


def test_line_requirements():
    assert set(rules.check_line({}, new=True)) == {"part_id", "qty"}
    assert rules.check_line({"size": "36x80"}, new=False) == {}
    assert set(rules.check_line({"qty": None}, new=False)) == {"qty"}


def test_next_number_takes_the_highest_po_or_qr_of_the_year():
    existing = ["PO260007", "QR260009", "po260003", "PO250120", "IN-77", None, "PO 260500"]
    assert rules.next_doc_number("PO", existing, date(2026, 11, 22)) == "PO260010"
    assert rules.next_doc_number("qr", existing, date(2026, 11, 22)) == "QR260010"
    assert rules.next_doc_number("PO", [], date(2027, 1, 2)) == "PO270001"


def test_next_number_never_falls_behind_the_access_counter():
    # Access numbers by counting every document whose number ends in <yy>NNNN; the Hub must not hand out a number below that
    existing = ["V26" + f"{i:04d}" for i in range(1, 13)]
    assert rules.next_doc_number("PO", existing, date(2026, 3, 1)) == "PO260013"


def test_only_po_and_qr_are_numbered():
    with pytest.raises(rules.PurchaseError) as e:
        rules.next_doc_number("IN", [], date(2026, 1, 1))
    assert set(e.value.fields) == {"doc_type_id"}


def test_duplicates_ignore_case_and_spaces_and_skip_the_document_itself():
    rows = [{"id": 1, "doc_type_id": 3, "doc_no": "PO260001"}, {"id": 2, "doc_type_id": 7, "doc_no": " po260001 "},
            {"id": 3, "doc_type_id": 7, "doc_no": None}]
    assert [r["id"] for r in rules.find_duplicates("PO260001", rows, exclude_id=1)] == [2]
    assert rules.find_duplicates("", rows) == []


def test_receiving_records_are_type_6_with_an_rcv_number():
    assert rules.is_receiving({"doc_type_id": 6, "doc_no": "RCV-20261010222657"})
    assert not rules.is_receiving({"doc_type_id": 6, "doc_no": "641318"})          # a real vendor packing list
    assert not rules.is_receiving({"doc_type_id": 3, "doc_no": "RCV-1"})


def test_a_purchase_order_refers_to_itself():
    v = {"doc_type_id": 3, "doc_no": "PO260001"}
    rules.apply_ref_po(v, {})
    assert v["ref_po"] == "PO260001"
    q = {"doc_no": "QR260002"}
    rules.apply_ref_po(q, {"doc_type_id": 1})
    assert "ref_po" not in q
    keep = {"doc_no": "PO260003", "ref_po": "PO250001"}
    rules.apply_ref_po(keep, {"doc_type_id": 3})
    assert keep["ref_po"] == "PO250001"


def test_totals_and_extended_price():
    assert rules.doc_total([{"qty": 6, "unit_price": 4.5}, {"qty": 2, "unit_price": None}, {"qty": -1, "unit_price": 3.25}]) == 23.75
    assert rules.ext_price(4.5, 6) == 27.0 and rules.ext_price(None, 6) is None


def test_names_come_from_the_lookups_and_unknown_ids_stay_blank():
    look = {"types": [{"id": 3, "name": "Purchase Order", "code": "PO", "folder": "C - Purchase Order"}],
            "jobs": [{"id": 1164, "name": "Stock"}]}
    maps = rules.name_maps(look, {"93": "Acme Supply", "1816": "D&M Fabrications, Inc."})
    row = rules.with_names({"id": 1, "doc_type_id": 3, "doc_no": "PO260001", "vendor_id": 93, "project_id": 999, "billing_id": 1816,
                            "shipping_id": None}, maps)
    assert (row["doc_type"], row["doc_code"], row["vendor"], row["job"], row["billing"], row["shipping"], row["received"]) == \
        ("Purchase Order", "PO", "Acme Supply", "", "D&M Fabrications, Inc.", "", False)


def test_pdf_path_follows_the_filing_rule(tmp_path):
    p = rules.pdf_path(tmp_path, "Acme Supply", "C - Purchase Order", "2026-11-22T00:00:00", "PO260001", "Stock")
    assert p == tmp_path / "Acme Supply" / "C - Purchase Order" / "20261122 - PO260001 - Stock.pdf"
    odd = rules.pdf_path(tmp_path, 'A/B "Co"', "C - Purchase Order", None, "PO 22/03", "")
    assert odd.parent.parent.parent == tmp_path and odd.parent.parent.name == "A-B Co" and odd.name.endswith(" - PO 22-03.pdf")
    with pytest.raises(rules.PurchaseError) as e:
        rules.pdf_path(tmp_path, "", "", "2026-11-22", "", "Stock")
    assert set(e.value.fields) == {"vendor_id", "doc_type_id", "doc_no"}
