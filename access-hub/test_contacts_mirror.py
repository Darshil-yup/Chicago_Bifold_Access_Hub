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


# ── per-field search (Company / Name / Email / Phone / City) ────────────────

def _field_rows(store):
    store.replace_contacts([
        _row(1, company="Acme Glazing", first_name="John", middle_name="Quincy", last_name="Smith", email="John.Smith@Acme.com",
             business_phone="(312) 555-0142", mobile_phone_1="773-555-9000", city="Chicago", state="IL"),
        _row(2, company="Bravo Doors", first_name="Ann", last_name="Smithers", email="ann@bravo.net",
             direct_phone_2="312.555.7777", city="Joliet", state="IL", contact_type="Customer-Glazing Contractor"),
        _row(3, company=None, first_name="Pia", last_name="Lee", contact_type="Employee-Designer", city="Chicago Heights",
             mobile_phone_2="+1 847 555 1212", email="pia@x.org", state="IL"),
        _row(4, company="100% Pure_Glass", city="Austin", state="TX", fax="9999999999"),
    ])


def _ids(res):
    return sorted(x["id"] for x in res["items"])


def test_company_filter_matches_words_in_any_order_and_ignores_case(store):
    _field_rows(store)
    assert _ids(store.list_contacts(company="ACME")) == [1]
    assert _ids(store.list_contacts(company="doors bravo")) == [2]
    assert _ids(store.list_contacts(company="zzz")) == []


def test_name_filter_matches_first_middle_last_and_first_last(store):
    _field_rows(store)
    assert _ids(store.list_contacts(name="john")) == [1]
    assert _ids(store.list_contacts(name="quincy")) == [1]
    assert _ids(store.list_contacts(name="Smith")) == [1, 2]            # Smith and Smithers
    assert _ids(store.list_contacts(name="john smith")) == [1]
    assert _ids(store.list_contacts(name="smith, john")) == [1]
    assert _ids(store.list_contacts(name="pia lee")) == [3]
    assert _ids(store.list_contacts(name="acme")) == []                 # company is not a name


def test_email_filter_is_a_substring_of_the_email_only(store):
    _field_rows(store)
    assert _ids(store.list_contacts(email="john.smith@acme")) == [1]
    assert _ids(store.list_contacts(email="bravo.net")) == [2]
    assert _ids(store.list_contacts(email="acme glazing")) == []


def test_phone_filter_ignores_punctuation_and_matches_every_phone_column(store):
    _field_rows(store)
    assert _ids(store.list_contacts(phone="312 555 0142")) == [1]
    assert _ids(store.list_contacts(phone="(312)555-0142")) == [1]
    assert _ids(store.list_contacts(phone="3125550142")) == [1]
    assert _ids(store.list_contacts(phone="773-555-9000")) == [1]        # mobile 1
    assert _ids(store.list_contacts(phone="555-7777")) == [2]            # direct 2, stored with dots
    assert _ids(store.list_contacts(phone="847")) == [3]                 # mobile 2, stored with +1 and spaces
    assert _ids(store.list_contacts(phone="555")) == [1, 2, 3]
    assert _ids(store.list_contacts(phone="9999999999")) == []           # fax is not searched
    assert _ids(store.list_contacts(phone="no digits here")) == []       # nothing numeric to match


def test_phone_search_does_not_straddle_two_numbers(store):
    store.replace_contacts([_row(1, business_phone="312-555-0001", direct_phone_1="999-888-7777")])
    assert _ids(store.list_contacts(phone="0001999")) == []


def test_city_filter(store):
    _field_rows(store)
    assert _ids(store.list_contacts(city="chicago")) == [1, 3]
    assert _ids(store.list_contacts(city="heights")) == [3]


def test_like_wildcards_in_field_input_are_literal(store):
    _field_rows(store)
    assert _ids(store.list_contacts(company="%")) == [4]                 # only the row that really has a percent sign
    assert _ids(store.list_contacts(company="pure_glass")) == [4]
    assert _ids(store.list_contacts(company="pure.glass")) == []         # '_' is not a wildcard
    assert _ids(store.list_contacts(city="'; DROP TABLE contacts; --")) == []
    assert store.list_contacts()["total"] == 4


def test_field_filters_combine_with_and_with_each_other_and_with_the_rest(store):
    _field_rows(store)
    assert _ids(store.list_contacts(company="acme", city="chicago")) == [1]
    assert _ids(store.list_contacts(company="acme", city="joliet")) == []
    assert _ids(store.list_contacts(name="smith", email="ann@")) == [2]
    assert _ids(store.list_contacts(name="smith", phone="312")) == [1, 2]
    assert _ids(store.list_contacts(q="glazing", name="smith")) == [1, 2]          # general search AND name
    assert _ids(store.list_contacts(q="glazing", contact_type="Vendor", name="smith")) == [1]
    assert _ids(store.list_contacts(city="chicago", state="IL", active="all")) == [1, 3]
    r = store.list_contacts(name="smith", sort="company", desc=True, page=2, page_size=1)
    assert r["total"] == 2 and [x["id"] for x in r["items"]] == [1]


def test_blank_field_filters_change_nothing(store):
    _field_rows(store)
    assert store.list_contacts(company="  ", name="", email=" ", phone="", city="")["total"] == 4


def test_fields_stay_searchable_after_an_edit(store):
    _field_rows(store)
    store.upsert_contact(_row(2, company="Bravo Doors", first_name="Ann", last_name="Jones", mobile_phone_1="224 555 0000",
                              email="ann@bravo.net", city="Joliet", state="IL", contact_type="Customer-Glazing Contractor"))
    assert _ids(store.list_contacts(name="jones")) == [2]
    assert _ids(store.list_contacts(phone="224-555-0000")) == [2]
    assert _ids(store.list_contacts(phone="555-7777")) == []


def test_an_older_mirror_gets_the_search_columns_and_backfills_them(tmp_path):
    path = tmp_path / "old.db"
    s = MirrorStore(f"sqlite:///{path}")
    s.replace_contacts([_row(1, first_name="Old", last_name="Timer", business_phone="312-555-1111", company="Legacy Co",
                             email="o@l.com", city="Gary")])
    for col in ("name_text", "phone_digits", "company_lc", "email_lc", "city_lc"):
        s._conn.execute(f"ALTER TABLE contacts DROP COLUMN {col}")
    s._conn.commit()
    s._conn.close()
    again = MirrorStore(f"sqlite:///{path}")
    assert _ids(again.list_contacts(name="old timer")) == [1]
    assert _ids(again.list_contacts(phone="5551111")) == [1]
    assert _ids(again.list_contacts(company="legacy", email="o@l", city="gary")) == [1]


def test_field_search_is_fast_on_thousands_of_rows(store):
    import time
    rows = [_row(i, company=f"Company {i}", first_name=f"F{i}", last_name=f"L{i}", email=f"u{i}@mail.com",
                 business_phone=f"312-555-{i:04d}", city=f"City{i % 40}") for i in range(1, 3501)]
    store.replace_contacts(rows)
    t = time.perf_counter()
    res = store.list_contacts(company="company 12", name="f1", email="mail", phone="555-01", city="city")
    assert res["total"] > 0
    assert time.perf_counter() - t < 0.5


# ── summary by contact type ─────────────────────────────────────────────────

def test_type_counts_are_ordered_by_count_with_job_location_last(store):
    rows = [_row(i, contact_type="Vendor", company=f"V{i}") for i in range(1, 4)]
    rows += [_row(10 + i, contact_type="Job-Location", company=f"J{i}") for i in range(6)]
    rows += [_row(20 + i, contact_type="Customer-Glazing Contractor", company=f"C{i}", state="TX") for i in range(2)]
    rows += [_row(30, contact_type=None, company="Typeless")]
    rows += [_row(31, contact_type="Vendor", company="Dormant", active=False)]
    store.replace_contacts(rows)
    got = store.contact_type_counts()
    assert got == [{"contact_type": "Vendor", "count": 3}, {"contact_type": "Customer-Glazing Contractor", "count": 2},
                   {"contact_type": None, "count": 1}, {"contact_type": "Job-Location", "count": 6}]
    assert sum(g["count"] for g in got) == store.list_contacts()["total"]
    assert store.contact_type_counts(active="all")[0] == {"contact_type": "Vendor", "count": 4}
    assert store.contact_type_counts(state="TX") == [{"contact_type": "Customer-Glazing Contractor", "count": 2}]
    assert store.contact_type_counts(company="V1") == [{"contact_type": "Vendor", "count": 1}]
    assert store.contact_type_counts(q="zzz") == []


def test_a_typeless_contact_can_be_listed_with_the_none_marker(store):
    store.replace_contacts([_row(1, contact_type=None, company="Typeless"), _row(2, contact_type="", company="Blank"),
                            _row(3, contact_type="Vendor")])
    assert _ids(store.list_contacts(contact_type="__none__")) == [1, 2]
    assert store.contact_type_counts(contact_type="Vendor") == [{"contact_type": "Vendor", "count": 1}]


def test_every_datasheet_column_can_be_sorted_both_ways(store):
    store.replace_contacts([
        _row(1, company="B", job_title="Zed", business_phone="2", mobile_phone_1="9", email="b@x.com", address_1="2 St", zip="2", country="US",
             credit_limit=5.0, modified_by="Zoe", date_modified="2026-02-01T00:00:00"),
        _row(2, company="A", job_title="Abe", business_phone="1", mobile_phone_1="8", email="a@x.com", address_1="1 St", zip="1", country="CA",
             credit_limit=50.0, modified_by="Al", date_modified="2026-03-01T00:00:00", active=False),
    ])
    order = lambda sort, desc=False: [x["id"] for x in store.list_contacts(sort=sort, desc=desc, active="all")["items"]]
    for key, asc in (("company", [2, 1]), ("job_title", [2, 1]), ("business_phone", [2, 1]), ("mobile_phone_1", [2, 1]),
                     ("email", [2, 1]), ("address_1", [2, 1]), ("zip", [2, 1]), ("country", [2, 1]), ("credit_limit", [1, 2]),
                     ("modified_by", [2, 1]), ("date_modified", [1, 2]), ("active", [2, 1])):
        assert order(key) == asc, key
        assert order(key, True) == asc[::-1], key
    assert order("not a column; DROP TABLE contacts") == [2, 1]            # unknown sort falls back to company
