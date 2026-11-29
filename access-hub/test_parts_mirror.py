from datetime import datetime, timedelta

import pytest

from mirror.store import MirrorStore


@pytest.fixture()
def st(tmp_path):
    return MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")


def _row(pid, cbf, **kw):
    r = {"id": pid, "cbf_part_no": cbf, "part_type_id": 4, "part_type": "Hardware", "vendor_id": 93, "vendor": "Acme",
         "finish_id": 2, "finish": "Clear", "finish_code": "C2", "part_description": "Lever handle", "vendor_part_no": "V-1",
         "discontinued": False, "has_image": False, "purchase_price": None, "sales_price": 5.0,
         "date_created": "2026-01-01T00:00:00", "date_modified": "2026-01-01T00:00:00"}
    r.update(kw)
    return r


def test_replace_and_get_round_trip_with_types(st):
    assert st.replace_part_cards([_row(1, "CBF-1101", width=12, sales_price=5.5, discontinued=True, has_image=True)]) == 1
    got = st.get_part_card(1)
    assert got["cbf_part_no"] == "CBF-1101" and got["width"] == 12 and got["sales_price"] == 5.5
    assert got["discontinued"] is True and got["has_image"] is True and got["duplicate_number"] is False


def test_list_filters_search_sort_and_paging(st):
    st.replace_part_cards([_row(1, "CBF-1101"), _row(2, "GLS-3001", part_type_id=3, part_type="Glass", part_description="Clear glass 1/4"),
                           _row(3, "CBF-1102", discontinued=True), _row(4, "EXT-2001", vendor_id=7, vendor="Zed", vendor_part_no="E9")])
    assert [r["cbf_part_no"] for r in st.list_part_cards()["items"]] == ["CBF-1101", "EXT-2001", "GLS-3001"]      # discontinued hidden
    assert st.list_part_cards(discontinued="all")["total"] == 4 and st.list_part_cards(discontinued="yes")["total"] == 1
    assert [r["id"] for r in st.list_part_cards(part_type_id=3)["items"]] == [2]
    assert [r["id"] for r in st.list_part_cards(vendor_id=7)["items"]] == [4]
    assert [r["id"] for r in st.list_part_cards(q="clear glass")["items"]] == [2]        # every word, any order
    assert [r["id"] for r in st.list_part_cards(vendor_part="e9")["items"]] == [4]
    assert [r["id"] for r in st.list_part_cards(cbf="gls")["items"]] == [2]
    assert [r["id"] for r in st.list_part_cards(description="handle", sort="cbf", desc=True)["items"]] == [4, 1]
    res = st.list_part_cards(page=2, page_size=2)
    assert res["total"] == 3 and len(res["items"]) == 1


def test_counts_per_type_follow_the_filters(st):
    st.replace_part_cards([_row(1, "A"), _row(2, "B"), _row(3, "C", part_type_id=3, part_type="Glass"), _row(4, "D", discontinued=True)])
    assert st.part_type_counts() == [{"part_type_id": 4, "part_type": "Hardware", "count": 2},
                                     {"part_type_id": 3, "part_type": "Glass", "count": 1}]


def test_duplicate_number_flag_ignores_case_and_blank(st):
    st.replace_part_cards([_row(1, "CBF-1"), _row(2, "cbf-1"), _row(3, ""), _row(4, "")])
    flags = {r["id"]: r["duplicate_number"] for r in st.list_part_cards(discontinued="all")["items"]}
    assert flags == {1: True, 2: True, 3: False, 4: False}


def test_replace_keeps_a_fresh_local_save_and_a_fresh_local_create(st):
    now = datetime(2026, 11, 21, 10, 0, 0)
    st.replace_part_cards([_row(1, "CBF-1")])
    st.upsert_part_card(_row(1, "CBF-1", part_description="edited", date_modified=(now - timedelta(seconds=10)).isoformat()))
    st.upsert_part_card(_row(2, "CBF-2", date_created=(now - timedelta(seconds=5)).isoformat(),
                             date_modified=(now - timedelta(seconds=5)).isoformat()))
    st.replace_part_cards([_row(1, "CBF-1", date_modified="2026-01-01T00:00:00")], now=now)      # Access still shows the old row
    assert st.get_part_card(1)["part_description"] == "edited" and st.get_part_card(2) is not None


def test_replace_drops_old_rows_and_honours_the_delete_tombstone(st):
    now = datetime(2026, 11, 21, 10, 0, 0)
    st.replace_part_cards([_row(1, "A"), _row(2, "B")])
    st.remove_part_card(2, now=now)
    st.replace_part_cards([_row(1, "A"), _row(2, "B")], now=now + timedelta(seconds=20))          # Access lag: still lists 2
    assert st.get_part_card(2) is None
    st.replace_part_cards([_row(1, "A")], now=now + timedelta(seconds=200))
    assert [r["id"] for r in st.list_part_cards(discontinued="all")["items"]] == [1]


def test_finishes_round_trip(st):
    assert st.replace_finishes([{"id": 2, "code": "C2", "color": "CLASS II CLEAR", "description": "C2 - CLASS II CLEAR",
                                 "multiplier": 1.0}]) == 1
    assert st.get_finishes()[0]["code"] == "C2"


def test_the_phone_apps_parts_table_is_untouched(st):
    st.replace_part_cards([_row(1, "CBF-1")])
    assert st.get_parts() == []
