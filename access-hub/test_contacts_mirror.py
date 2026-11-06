import pytest

import contacts_rules as rules
from mirror import refresh
from mirror.store import MirrorStore


@pytest.fixture()
def store(tmp_path):
    return MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")


def _row(i, **kw):
    base = {k: None for k in rules.KEYS}
    base.update(id=i, contact_type="Vendor", company=f"Co {i}", active=True, date_created="2026-01-01T00:00:00",
               date_modified="2026-01-01T00:00:00", created_by="x", modified_by="x")
    base.update(kw)
    return base


def test_replace_and_get_roundtrip(store):
    assert store.replace_contacts([_row(1, email="A@x.com", credit_limit=10.5), _row(2)]) == 2
    got = store.get_contact(1)
    assert got["email"] == "A@x.com" and got["credit_limit"] == 10.5 and got["active"] is True
    assert store.get_contact(99) is None


def test_mirror_has_no_secret_columns(store):
    cols = {r[1].lower() for r in store._conn.execute("PRAGMA table_info(contacts)")}
    assert not ({"password", "profilepicture", "documents", "profile_picture"} & cols)


def test_replace_drops_rows_gone_from_access(store):
    store.replace_contacts([_row(1), _row(2)])
    store.replace_contacts([_row(1)])
    assert store.get_contact(2) is None
    store.replace_contacts([])
    assert store.get_contact(1) is None


def test_replace_keeps_a_newer_local_row(store):
    store.replace_contacts([_row(1, city="Old")])
    from datetime import datetime, timedelta
    t = lambda s: (datetime.now() + timedelta(seconds=s)).replace(microsecond=0).isoformat()
    store.upsert_contact(_row(1, city="New", date_modified=t(-5)))
    store.replace_contacts([_row(1, city="Old")])            # Access still shows the old value for a few seconds
    assert store.get_contact(1)["city"] == "New"
    store.replace_contacts([_row(1, city="Newer", date_modified=t(60))])
    assert store.get_contact(1)["city"] == "Newer"


def test_list_filters_search_sort_and_paging(store):
    store.replace_contacts([
        _row(1, company="Acme Glazing", city="Chicago", state="IL", contact_type="Customer-Glazing Contractor", email="q@acme.com"),
        _row(2, company="Bravo", city="Joliet", state="IL", contact_type="Vendor"),
        _row(3, company="Cedar", city="Austin", state="TX", contact_type="Vendor", active=False),
        _row(4, contact_type="Employee-Designer", company=None, first_name="Pia", last_name="Lee"),
    ])
    ids = lambda r: [x["id"] for x in r["items"]]
    assert set(ids(store.list_contacts())) == {1, 2, 4}                 # inactive hidden by default
    assert store.list_contacts()["total"] == 3
    assert store.list_contacts(active="inactive")["total"] == 1
    assert store.list_contacts(active="all")["total"] == 4
    assert ids(store.list_contacts(q="acme.com")) == [1]
    assert ids(store.list_contacts(q="pia lee")) == [4]
    assert ids(store.list_contacts(contact_type="Vendor")) == [2]
    assert ids(store.list_contacts(state="TX", active="all")) == [3]
    assert ids(store.list_contacts(sort="company", desc=True, active="all"))[0] == 3
    page = store.list_contacts(active="all", page=2, page_size=2)
    assert len(page["items"]) == 2 and page["total"] == 4


def test_list_rejects_unknown_sort_column(store):
    store.replace_contacts([_row(1)])
    assert store.list_contacts(sort="password; drop table contacts")["total"] == 1


def test_filters_list_types_and_states(store):
    store.replace_contacts([_row(1, state="IL"), _row(2, state="TX", contact_type="Customer")])
    assert store.contact_filters() == {"types": ["Customer", "Vendor"], "states": ["IL", "TX"]}


def test_remove_contact(store):
    store.replace_contacts([_row(1)])
    store.remove_contact(1)
    assert store.get_contact(1) is None


class FakeCursor:
    def __init__(self, conn):
        self.conn, self.description, self._rows = conn, None, []

    def execute(self, sql, *a):
        self.conn.sql.append(sql)
        if "FROM T_Contacts" in sql:
            cols = [rules.COLUMN_OF[k] for k in rules.KEYS] + ["ID", "Active", "DateCreated", "DateModified", "CreatedBy", "ModifiedBy"]
            self.description = [(c,) for c in cols]
            row = [None] * len(cols)
            row[cols.index("ID")], row[cols.index("Active")], row[cols.index("Company")] = 7, True, "Zed"
            row[cols.index("Contact Type")] = "Vendor"
            self._rows = [tuple(row)]
        elif "T_ContactType" in sql:
            self.description, self._rows = [("Type",)], [("Vendor",), ("Customer",)]
        elif "T_USStates" in sql:
            self.description, self._rows = [("a",), ("b",)], [("Illinois", "IL")]
        elif "T_PaymentTerms" in sql:
            self.description, self._rows = [("a",), ("b",)], [(1, "Net 30")]
        return self

    def fetchall(self):
        return self._rows


class FakeConn:
    def __init__(self):
        self.sql = []

    def cursor(self):
        return FakeCursor(self)

    def close(self):
        pass


def test_refresh_contacts_never_selects_secret_columns_and_stores_lookups(store):
    conn = FakeConn()
    out = refresh.refresh_contacts(store, conn_factory=lambda: conn)
    assert out["contacts"] == 1
    contacts_sql = [s for s in conn.sql if "FROM T_Contacts" in s][0]
    for secret in ("Password", "ProfilePicture", "Documents"):
        assert secret not in contacts_sql
    assert store.get_contact(7)["company"] == "Zed"
    look = store.get_meta("contacts_lookups")
    assert look["types"] == ["Vendor", "Customer"] and look["states"] == [{"name": "Illinois", "abbr": "IL"}]
    assert look["payment_terms"] == [{"id": 1, "name": "Net 30"}]
    assert store.get_meta("contacts_synced_at")


def _ago(seconds):
    from datetime import datetime, timedelta
    return (datetime.now() - timedelta(seconds=seconds)).replace(microsecond=0).isoformat()


def test_just_created_row_absent_from_incoming_survives(store):
    store.replace_contacts([_row(1, date_created=_ago(10))])
    store.replace_contacts([_row(2)])
    assert store.get_contact(1) is not None and store.get_contact(2) is not None


def test_old_row_absent_from_incoming_is_removed(store):
    store.replace_contacts([_row(1, date_created=_ago(300))])
    store.replace_contacts([_row(2)])
    assert store.get_contact(1) is None


def test_empty_refresh_clears_old_rows_but_keeps_a_fresh_one(store):
    store.replace_contacts([_row(1, date_created=_ago(300)), _row(2, date_created=_ago(10)), _row(3, date_created=None)])
    store.replace_contacts([])
    assert store.get_contact(1) is None and store.get_contact(3) is None
    assert store.get_contact(2) is not None


def test_unparseable_date_created_is_not_kept(store):
    store.replace_contacts([_row(1, date_created="garbage")])
    store.replace_contacts([])
    assert store.get_contact(1) is None


def _stamp(seconds_ago):
    from datetime import datetime, timedelta
    return (datetime.now() - timedelta(seconds=seconds_ago)).replace(microsecond=0).isoformat()


def test_locally_newer_row_older_than_a_minute_is_replaced_by_access(store):
    store.replace_contacts([_row(1, city="Old")])
    store.upsert_contact(_row(1, city="Local", date_modified=_stamp(300)))
    store.replace_contacts([_row(1, city="Access")])
    assert store.get_contact(1)["city"] == "Access"


def test_locally_newer_row_saved_seconds_ago_is_kept(store):
    store.replace_contacts([_row(1, city="Old")])
    store.upsert_contact(_row(1, city="Local", date_modified=_stamp(10)))
    store.replace_contacts([_row(1, city="Access")])
    assert store.get_contact(1)["city"] == "Local"


def test_unparseable_local_modified_stamp_does_not_crash_or_stick(store):
    store.replace_contacts([_row(1, city="Old")])
    store.upsert_contact(_row(1, city="Local", date_modified="zzz-garbage"))
    store.replace_contacts([_row(1, city="Access")])
    assert store.get_contact(1)["city"] == "Access"


def test_a_failing_lookup_keeps_the_previous_list(store):
    conn = FakeConn()
    refresh.refresh_contacts(store, conn_factory=lambda: conn)
    first = store.get_meta("contacts_lookups")
    assert first["states"]

    class Boom(FakeCursor):
        def execute(self, sql, *a):
            if "T_USStates" in sql:
                raise RuntimeError("table locked")
            return super().execute(sql, *a)

    class BoomConn(FakeConn):
        def cursor(self):
            return Boom(self)

    refresh.refresh_contacts(store, conn_factory=lambda: BoomConn())
    look = store.get_meta("contacts_lookups")
    assert look["states"] == first["states"]
    assert look["types"] == ["Vendor", "Customer"]


def test_removed_contact_is_not_resurrected_by_a_lagging_refresh(store):
    from datetime import datetime, timedelta
    t0 = datetime(2026, 11, 6, 12, 0, 0)
    store.replace_contacts([_row(1), _row(2)], now=t0)
    store.remove_contact(1, now=t0)
    assert store.get_contact(1) is None
    store.replace_contacts([_row(1), _row(2)], now=t0 + timedelta(seconds=30))
    assert store.get_contact(1) is None
    assert 1 not in [c["id"] for c in store.list_contacts()["items"]] if hasattr(store, "list_contacts") else True
    assert store.get_contact(2) is not None


def test_tombstone_expires_so_an_access_side_recreation_shows_up(store):
    from datetime import datetime, timedelta
    t0 = datetime(2026, 11, 6, 12, 0, 0)
    store.replace_contacts([_row(1)], now=t0)
    store.remove_contact(1, now=t0)
    store.replace_contacts([_row(1)], now=t0 + timedelta(seconds=61))
    assert store.get_contact(1) is not None
