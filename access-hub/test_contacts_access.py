import pytest

import contacts_access as ca
from email_access import EmailConfigUnavailable


@pytest.fixture()
def mem():
    m = ca.MemoryBackend()
    ca.set_backend(m)
    yield m
    ca.set_backend(None)


def _new(**kw):
    base = {"contact_type": "Vendor", "company": "Acme Supply"}
    base.update(kw)
    return ca.create_contact(base)


def test_create_stamps_owner_and_returns_the_saved_row(mem):
    row = _new(email="a@acme.com")
    assert row["id"] and row["active"] is True
    assert row["created_by"] == "Hub (owner)" == row["modified_by"]
    assert row["date_created"] and row["date_modified"]
    assert mem.read_row(row["id"])["company"] == "Acme Supply"


def test_create_refuses_missing_required_fields(mem):
    with pytest.raises(ca.ContactError) as e:
        ca.create_contact({"contact_type": "Vendor"})
    assert e.value.fields == {"company": "Enter the company name"}
    assert mem.rows == {}


def test_create_warns_on_duplicate_unless_forced(mem):
    first = _new()
    with pytest.raises(ca.DuplicateError) as e:
        _new()
    assert [m["id"] for m in e.value.matches] == [first["id"]]
    second = ca.create_contact({"contact_type": "Vendor", "company": "Acme Supply"}, force=True)
    assert second["id"] != first["id"]


def test_update_changes_only_sent_fields_and_restamps(mem):
    row = _new(city="Chicago")
    out = ca.update_contact(row["id"], {"city": "Joliet"}, expected_modified=row["date_modified"])
    assert out["city"] == "Joliet" and out["company"] == "Acme Supply"
    assert out["date_modified"] != row["date_modified"]


def test_update_refuses_when_someone_else_changed_it(mem):
    row = _new()
    mem.rows[row["id"]]["date_modified"] = "2030-01-01T10:00:00"
    mem.rows[row["id"]]["modified_by"] = "Brian"
    with pytest.raises(ca.ConflictError) as e:
        ca.update_contact(row["id"], {"city": "X"}, expected_modified=row["date_modified"])
    assert e.value.modified_by == "Brian"


def test_update_unknown_id_is_not_found(mem):
    with pytest.raises(ca.NotFound):
        ca.update_contact(999, {"city": "X"}, expected_modified=None)


def test_update_does_not_flag_the_contact_itself_as_duplicate(mem):
    row = _new()
    ca.update_contact(row["id"], {"company": "Acme Supply"}, expected_modified=row["date_modified"])


def test_update_that_leaves_a_business_contact_without_company_is_refused(mem):
    row = _new()
    with pytest.raises(ca.ContactError):
        ca.update_contact(row["id"], {"company": ""}, expected_modified=row["date_modified"])


def test_deactivate_and_restore(mem):
    row = _new()
    assert ca.deactivate(row["id"])["active"] is False
    assert ca.restore(row["id"])["active"] is True


def test_delete_refused_when_referenced(mem):
    row = _new()
    mem.refs[row["id"]] = [{"where": "T_Inquiry.Customer_ID", "count": 3}]
    with pytest.raises(ca.ReferencedError) as e:
        ca.delete_contact(row["id"])
    assert e.value.refs[0]["count"] == 3
    assert row["id"] in mem.rows


def test_delete_refused_when_the_reference_check_fails(mem):
    row = _new()
    mem.refs_fail = True
    with pytest.raises(ca.ReferencedError):
        ca.delete_contact(row["id"])
    assert row["id"] in mem.rows


def test_delete_refused_for_employee_contacts(mem):
    row = ca.create_contact({"contact_type": "Employee-Designer", "last_name": "Lee"})
    with pytest.raises(ca.ReferencedError):
        ca.delete_contact(row["id"])


def test_delete_unreferenced(mem):
    row = _new()
    ca.delete_contact(row["id"])
    assert row["id"] not in mem.rows


def test_access_down_surfaces_as_unavailable(mem):
    mem.down = True
    with pytest.raises(EmailConfigUnavailable):
        _new()


def test_zip_lookup(mem):
    mem.zips["60601"] = {"city": "Chicago", "state": "IL"}
    assert ca.lookup_zip("60601") == {"city": "Chicago", "state": "IL"}
    assert ca.lookup_zip("00000") is None
    assert ca.lookup_zip("abc") is None


def test_tax_status_is_never_written_on_create_or_update(mem):
    row = _new(tax_status="Exempt")
    assert mem.read_row(row["id"])["tax_status"] is None
    mem.rows[row["id"]]["tax_status"] = "Taxable"
    out = ca.update_contact(row["id"], {"city": "Joliet", "tax_status": "Exempt"}, expected_modified=row["date_modified"])
    assert out["city"] == "Joliet"
    assert mem.read_row(row["id"])["tax_status"] == "Taxable"


# ── fix wave B ─────────────────────────────────────────────────────────────

def test_unchanged_legacy_bad_email_does_not_block_editing_another_field(mem):
    row = _new(city="Chicago")
    mem.rows[row["id"]]["email"] = "legacy-not-an-email"
    out = ca.update_contact(row["id"], {"email": "legacy-not-an-email", "city": "Joliet"}, expected_modified=row["date_modified"])
    assert out["city"] == "Joliet" and out["email"] == "legacy-not-an-email"


def test_existing_duplicate_edited_on_another_field_gets_no_duplicate_error(mem):
    a = _new()
    b = ca.create_contact({"contact_type": "Vendor", "company": "Acme Supply"}, force=True)
    out = ca.update_contact(b["id"], {"company": "Acme Supply", "contact_type": "Vendor", "city": "Joliet"},
                            expected_modified=b["date_modified"])
    assert out["city"] == "Joliet" and a["id"] != b["id"]


def test_changing_company_into_a_duplicate_is_still_flagged(mem):
    _new()
    other = ca.create_contact({"contact_type": "Vendor", "company": "Other Co"})
    with pytest.raises(ca.DuplicateError):
        ca.update_contact(other["id"], {"company": "Acme Supply"}, expected_modified=other["date_modified"])


def test_update_sends_only_changed_columns(mem):
    row = _new(city="Chicago", payment_terms=2, credit_limit=100.0)
    calls = []
    real = mem.update
    mem.update = lambda cid, values, user: (calls.append(dict(values)), real(cid, values, user))[1]
    ca.update_contact(row["id"], {"company": " Acme Supply ", "city": "Joliet", "payment_terms": "2", "credit_limit": "100",
                                  "notes": ""}, expected_modified=row["date_modified"])
    assert calls == [{"city": "Joliet"}]


def test_update_with_nothing_changed_writes_nothing(mem):
    row = _new(city="Chicago")
    mem.update = lambda *a, **k: pytest.fail("must not write")
    out = ca.update_contact(row["id"], {"city": "Chicago", "notes": None}, expected_modified=row["date_modified"])
    assert out["id"] == row["id"]


def test_conflict_error_carries_the_fresh_row(mem):
    row = _new()
    mem.rows[row["id"]].update(date_modified="2030-01-01T10:00:00", modified_by="Brian", city="Elsewhere")
    with pytest.raises(ca.ConflictError) as e:
        ca.update_contact(row["id"], {"city": "X"}, expected_modified=row["date_modified"])
    assert e.value.current["city"] == "Elsewhere" and e.value.current["id"] == row["id"]


class _Cur:
    def __init__(self, max_id, row):
        self.max_id, self.row = max_id, row

    def execute(self, sql, *a):
        self.sql = sql
        return self

    def fetchone(self):
        if "MAX(ID)" in self.sql:
            return (self.max_id,)
        return self.row


class _Conn:
    def __init__(self, cur):
        self.cur = cur

    def cursor(self):
        return self.cur

    def commit(self):
        pass

    def close(self):
        pass


def _backend(monkeypatch, max_id=None, row=None):
    be = ca.AccessBackend()
    monkeypatch.setattr(be, "_conn", lambda: _Conn(_Cur(max_id, row)))
    return be


def test_insert_whose_new_id_cannot_be_found_raises_saved_not_reread(monkeypatch):
    with pytest.raises(ca.SavedNotReread):
        _backend(monkeypatch, max_id=None).insert({"company": "X", "contact_type": "Vendor"}, "u")


def test_insert_whose_reread_is_empty_raises_saved_not_reread(monkeypatch):
    with pytest.raises(ca.SavedNotReread):
        _backend(monkeypatch, max_id=5, row=None).insert({"company": "X", "contact_type": "Vendor"}, "u")


def test_update_and_set_active_whose_reread_is_empty_raise_not_found(monkeypatch):
    be = _backend(monkeypatch, row=None)
    with pytest.raises(ca.NotFound):
        be.update(3, {"city": "X"}, "u")
    with pytest.raises(ca.NotFound):
        be.set_active(3, False, "u")


def test_purchasing_project_id_is_not_a_contact_reference():
    # T_PurchasingDocs.Project_ID holds T_Inquiry ids, not contact ids
    assert ("T_PurchasingDocs", "Project_ID") not in ca.REFERENCE_COLUMNS


_NEW_REFS = [("T_PurchasingDocs", c) for c in ("Vendor_ID", "BillingAddrs_ID", "ShippingAddrs_ID", "CreatedBy_ID", "SubmittedBy_ID", "ApprovedBy_ID")] + [
    ("T_MTODocDetails", "RequestedBy_ID"), ("T_MTODocDetails", "PulledBy_ID"), ("T_Followup_Schedules", "Customer_ID"),
    ("T_Timeoff_Balances", "Employee_ID"), ("T_Timeoff_logs", "Employee_ID"), ("T_Timesheet_Weeks", "Employee_ID")]


def test_reference_columns_include_purchase_followup_timeoff_and_weekly_links():
    for pair in _NEW_REFS:
        assert pair in ca.REFERENCE_COLUMNS, pair
    norm = [(t, c.strip("[]")) for t, c in ca.REFERENCE_COLUMNS]
    assert len(norm) == len(set(norm))


def test_references_issues_one_count_query_per_pair(monkeypatch):
    sqls = []

    class Cur:
        def execute(self, sql, *a):
            sqls.append(sql)
            return self

        def fetchone(self):
            return (0,)

    be = ca.AccessBackend()
    monkeypatch.setattr(be, "_conn", lambda: _Conn(Cur()))
    assert be.references(5) == []
    assert len(sqls) == len(ca.REFERENCE_COLUMNS)
    for t, c in ca.REFERENCE_COLUMNS:
        assert f"SELECT COUNT(*) FROM {t} WHERE {c} = ?" in sqls


def test_two_simultaneous_creates_of_the_same_contact_make_only_one(mem):
    """A double-click sends two saves at once: the duplicate check and the insert must not interleave."""
    import threading
    out = []

    def go():
        try:
            out.append(_new())
        except ca.DuplicateError:
            out.append("duplicate")
    ts = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(mem.rows) == 1 and out.count("duplicate") == 5
