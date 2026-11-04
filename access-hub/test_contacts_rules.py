import pytest

import contacts_rules as r


def test_clean_strips_blanks_and_ignores_unknown_keys():
    out = r.clean({"company": "  Acme  ", "city": "", "bogus": "x", "payment_terms": "3", "credit_limit": "1500.5"})
    assert out == {"company": "Acme", "city": None, "payment_terms": 3, "credit_limit": 1500.5}


@pytest.mark.parametrize("key,value", [("company", "x" * 51), ("zip", "1" * 16), ("business_phone", "1" * 26)])
def test_clean_rejects_too_long(key, value):
    with pytest.raises(r.ContactError) as e:
        r.clean({key: value})
    assert key in e.value.fields


@pytest.mark.parametrize("bad", ["not-an-email", "a@b", "a b@c.com"])
def test_clean_rejects_bad_email(bad):
    with pytest.raises(r.ContactError) as e:
        r.clean({"email": bad})
    assert "email" in e.value.fields


@pytest.mark.parametrize("good", ["312-555-0100", "(312) 555 0100 x12", "+1 312.555.0100"])
def test_clean_accepts_mixed_phone_shapes(good):
    assert r.clean({"business_phone": good})["business_phone"] == good


def test_clean_rejects_phone_without_enough_digits():
    with pytest.raises(r.ContactError) as e:
        r.clean({"mobile_phone_1": "call me"})
    assert "mobile_phone_1" in e.value.fields


def test_clean_rejects_negative_or_non_numeric_credit_limit():
    for bad in ("-1", "abc"):
        with pytest.raises(r.ContactError):
            r.clean({"credit_limit": bad})


def test_required_company_for_business_types_and_name_for_people():
    assert r.check_required({"contact_type": "Customer-Architect"}, True) == {"company": "Enter the company name"}
    assert r.check_required({"contact_type": "Vendor", "company": "V"}, True) == {}
    assert r.check_required({"contact_type": "Employee-Designer"}, True) == {"first_name": "Enter a first or last name"}
    assert r.check_required({"contact_type": "Employee-Designer", "last_name": "Lee"}, True) == {}


def test_required_type_only_when_creating():
    assert r.check_required({"company": "A"}, True) == {"contact_type": "Choose a contact type"}
    assert r.check_required({"company": "A"}, False) == {}
    assert r.check_required({}, False) == {"company": "Enter a company or a name"}


def test_job_location_only_needs_a_company():
    assert r.check_required({"contact_type": "Job-Location", "company": "Midway Tower"}, True) == {}


ROWS = [
    {"id": 1, "company": "Acme Glazing", "contact_type": "Customer-Glazing Contractor", "email": "a@acme.com"},
    {"id": 2, "company": "Acme Glazing", "contact_type": "Vendor", "email": ""},
    {"id": 3, "company": "Other", "contact_type": "Vendor", "email": "SALES@x.com"},
]


def test_duplicates_same_company_and_type():
    d = r.find_duplicates({"company": " acme glazing ", "contact_type": "Vendor"}, ROWS)
    assert [x["id"] for x in d] == [2]


def test_duplicates_same_email_ignoring_case():
    d = r.find_duplicates({"company": "New", "contact_type": "Vendor", "email": "sales@X.com"}, ROWS)
    assert [x["id"] for x in d] == [3]


def test_duplicates_exclude_self_and_ignore_blank_email():
    assert r.find_duplicates({"company": "Acme Glazing", "contact_type": "Vendor", "email": ""}, ROWS, exclude_id=2) == []
    assert r.find_duplicates({"company": "Zed", "contact_type": "Vendor", "email": ""}, ROWS) == []


def test_clean_silently_drops_read_only_keys():
    assert r.READ_ONLY_KEYS == ("tax_status",)
    assert r.clean({"company": "A", "tax_status": "Exempt"}) == {"company": "A"}
    assert "tax_status" in r.KEYS


@pytest.mark.parametrize("bad", ["nan", "inf", "-inf", "Infinity", float("nan"), float("inf")])
def test_clean_rejects_non_finite_credit_limit(bad):
    with pytest.raises(r.ContactError) as e:
        r.clean({"credit_limit": bad})
    assert e.value.fields["credit_limit"] == "Must be a number"
