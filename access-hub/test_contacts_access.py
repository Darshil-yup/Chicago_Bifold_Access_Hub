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
