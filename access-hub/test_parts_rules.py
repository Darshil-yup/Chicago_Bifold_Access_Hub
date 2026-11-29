# access-hub/test_parts_rules.py
import pytest

import parts_rules as r


@pytest.mark.parametrize("raw, want", [
    (None, None), ("", None), ("\x02\x00\x00\x00", 2), ("]\x00\x00\x00", 93), ("\x00\x00\x00\x00", None),
    ("…\x00\x00\x00", 0x85), ("\x81\x00\x00\x00", 0x81), ("\xd6\x13\x00\x00", 0x13D6), (7, 7), ("…\x81\x00\x00", 0x8185),
])
def test_decode_lookup(raw, want):
    assert r.decode_lookup(raw) == want


def test_decode_lookup_round_trips_every_byte_value():
    for n in range(1, 256):
        raw = bytes([n, 0, 0, 0]).decode("cp1252", errors="replace")
        if "�" in raw:       # byte undefined in cp1252: the driver gives U+00xx instead
            raw = bytes([n, 0, 0, 0]).decode("latin-1")
        assert r.decode_lookup(raw) == n


def test_clean_types_and_blank_to_none():
    out = r.clean({"cbf_part_no": " CBF-1101 ", "part_type_id": "4", "vendor_id": 93, "sales_price": "12.5",
                   "reorder_level": "3", "notes": "  ", "unknown": "x"})
    assert out == {"cbf_part_no": "CBF-1101", "part_type_id": 4, "vendor_id": 93, "sales_price": 12.5, "reorder_level": 3, "notes": None}


def test_clean_lists_every_bad_field():
    with pytest.raises(r.PartError) as e:
        r.clean({"sales_price": "-1", "reorder_level": "x", "part_type_id": "0", "cbf_part_no": "A" * 300, "weight": "1.5"})
    assert set(e.value.fields) == {"sales_price", "reorder_level", "part_type_id", "cbf_part_no", "weight"}


def test_clean_int_above_max_is_too_large_and_bool_money_is_rejected():
    with pytest.raises(r.PartError) as e:
        r.clean({"reorder_level": 2147483648})
    assert e.value.fields == {"reorder_level": "Too large"}
    with pytest.raises(r.PartError) as e:
        r.clean({"sales_price": True})
    assert e.value.fields == {"sales_price": "Must be a number"}


def test_required_fields():
    assert r.check_required({}) == {"part_type_id": "Choose the part type", "vendor_id": "Choose the vendor",
                                    "cbf_part_no": "Enter the CBF part number"}
    assert r.check_required({"part_type_id": 4, "vendor_id": 9, "cbf_part_no": "CBF-1"}) == {}
    assert "cbf_part_no" in r.check_required({"part_type_id": 4, "vendor_id": 9, "cbf_part_no": "  "})


@pytest.mark.parametrize("ptype, existing, want", [
    ("Hardware", [], "CBF-1101"),
    ("Hardware", ["CBF-1188", "CBF-1103", "CBF-1288", "CBF-9501"], "CBF-1189"),     # 12xx is outside CBF-11??
    ("Hardware", ["OLD-CBF-1188"], "CBF-1101"),          # the whole number must match the pattern: this one is ignored
    ("Hardware", [" CBF-1188 "], "CBF-1189"),            # stripped first, then it counts
    ("Glass", ["GLS-3043", "gls-3040"], "GLS-3044"),
    ("Extrusion", [], "EXT-2001"),
    ("Hinge", ["CGH-4077"], "CGH-4078"),
    ("Crate", [], "CRT-9101"), ("Screen", [], "SCR-9201"), ("Tools", [], "CBF-9301"), ("Miscellaneous", ["CBF-9512"], "CBF-9513"),
    ("Office Supplies", [], "CBF-9701"), ("Msc-Charges", ["CBF-9845"], "CBF-9846"),
    ("Product", [], "CBF-9951"), ("Something New", ["CBF-9960"], "CBF-9961"),
])
def test_next_part_number_by_type(ptype, existing, want):
    assert r.next_part_number(ptype, existing) == want


def test_tubelite_extrusion_uses_vendor_part_and_finish_code():
    got = r.next_part_number("Extrusion", [], vendor="Tubelite, Inc", vendor_part_no=" E0743 ", finish_code="0R")
    assert got == "E0743-0R"
    with pytest.raises(r.PartError):
        r.next_part_number("Extrusion", [], vendor="Tubelite, Inc", vendor_part_no="E0743", finish_code="")
    assert r.next_part_number("Extrusion", [], vendor="Other Co", vendor_part_no="E1", finish_code="C2") == "EXT-2001"


def test_next_part_number_needs_a_type():
    with pytest.raises(r.PartError):
        r.next_part_number("", [])


def test_find_duplicates_is_case_insensitive_and_ignores_blank_and_self():
    rows = [{"id": 1, "cbf_part_no": "CBF-1"}, {"id": 2, "cbf_part_no": "cbf-1"}, {"id": 3, "cbf_part_no": ""}]
    assert [d["id"] for d in r.find_duplicates("CBF-1", rows)] == [1, 2]
    assert [d["id"] for d in r.find_duplicates("CBF-1", rows, exclude_id=1)] == [2]
    assert r.find_duplicates("", rows) == []


def test_price_rule_matches_the_access_query():
    assert r.invoice_unit_price([10.4, 12.6, 9.0]) == 13        # MAX(ROUND(price)): 10, 13, 9
    assert r.invoice_unit_price([]) is None
    assert r.list_price(13, 5.0) == 15.6                         # 1.2 x 13
    assert r.list_price(None, 5.0) == 5.0
    assert r.list_price(None, None) is None
