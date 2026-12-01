# access-hub/test_parts_refresh.py
import pytest

import parts_access as pa
from mirror import refresh
from mirror.store import MirrorStore


@pytest.fixture()
def st(tmp_path):
    return MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")


class FakeCur:
    """Answers each SQL by substring with canned rows; rows for T_Parts come in parts_access.SELECT_COLUMNS order."""

    def __init__(self, answers):
        self.answers, self._rows = answers, []

    def execute(self, sql, *params):
        for key, rows in self.answers.items():
            if key in sql:
                self._rows = rows
                return self
        raise AssertionError("unexpected SQL: " + sql)

    def fetchall(self):
        return list(self._rows)


class FakeConn:
    def __init__(self, answers):
        self.cur = FakeCur(answers)

    def cursor(self):
        return self.cur

    def close(self):
        pass


def _part_row(pid, cbf, ptype="\x04\x00\x00\x00", vendor="]\x00\x00\x00", finish=2, discontinued="No", pic=""):
    cols = pa.SELECT_COLUMNS
    row = [None] * len(cols)
    for name, val in (("ID", pid), ("CBFPartNumber", cbf), ("PartType_ID", ptype), ("Vendor_ID", vendor), ("Finish_ID", finish),
                      ("Discontinued", discontinued), ("PartPicture", pic), ("PartDescription", "Handle"),
                      ("EffectivePurchasePrice", 4.0), ("DateModified", None)):
        row[cols.index(name)] = val
    return tuple(row)


def _answers():
    return {
        "FROM T_Parts": [_part_row(1, "CBF-1101"), _part_row(2, "CBF-1102", pic="x.jpg", discontinued="Yes")],
        "FROM T_PurchaseDocDetails": [(1, 10.4), (1, 12.6)],
        "FROM T_PartType": [(4, "Hardware")],
        "WHERE [Contact Type] = 'Vendor'": [(93, "Acme Supply")],
        "SELECT ID, Company FROM T_Contacts": [(93, "Acme Supply")],
        "FROM T_UOM": [(3, "EA")],
    }


def test_refresh_part_cards_decodes_names_prices_and_lookups(st, monkeypatch):
    monkeypatch.setattr(refresh, "_scan_image_folder", lambda: None)    # the pictures folder cannot be listed: PartPicture alone decides
    st.replace_finishes([{"id": 2, "code": "C2", "color": "CLASS II CLEAR", "description": "C2 - CLASS II CLEAR"}])
    out = refresh.refresh_part_cards(store=st, conn_factory=lambda: FakeConn(_answers()))
    assert out == {"part_cards": 2}
    one = st.get_part_card(1)
    assert (one["part_type"], one["vendor"], one["finish"], one["finish_code"]) == ("Hardware", "Acme Supply", "CLASS II CLEAR", "C2")
    assert one["purchase_price"] == 15.6 and one["effective_purchase_price"] == 4.0          # 1.2 x ROUND(12.6)
    two = st.get_part_card(2)
    assert two["discontinued"] is True and two["has_image"] is True and two["purchase_price"] == 4.0      # no invoice: effective price
    meta = st.get_meta("part_lookups")
    assert meta["types"] == [{"id": 4, "name": "Hardware"}] and meta["vendors"] == [{"id": 93, "name": "Acme Supply"}]
    assert st.get_meta("parts_synced_at")


def test_refresh_finishes_keeps_the_last_list_when_dnm_is_unreachable(st):
    rows = [{"id": 1, "code": "OR", "color": "MILL", "description": "OR - MILL"}]
    assert refresh.refresh_finishes(store=st, reader=lambda: rows) == {"finishes": 1}

    def boom():
        raise OSError("file is busy")
    assert refresh.refresh_finishes(store=st, reader=boom) is None
    assert len(st.get_finishes()) == 1 and "busy" in st.get_meta("finishes_error")
    refresh.refresh_finishes(store=st, reader=lambda: rows)
    assert st.get_meta("finishes_error") in (None, "")


def test_refresh_all_registers_the_new_stages():
    import inspect
    src = inspect.getsource(refresh.refresh_all)
    assert '"finishes", refresh_finishes' in src and '"part_cards", refresh_part_cards' in src


def test_refresh_keeps_every_contact_name_for_the_save_path(st):
    refresh.refresh_part_cards(st, lambda: FakeConn(_answers()))
    assert st.get_meta("part_contact_names") == {"93": "Acme Supply"}
