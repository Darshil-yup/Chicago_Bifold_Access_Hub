"""A quote can be copied for another recipient: same details, the number with -01 (then -02 ...) on the end, filed in Access first."""
import pytest
from fastapi.testclient import TestClient

import config
import dashboard_auth
from main import app
from mirror.store import mirror_store
from inquiry_routes import next_duplicate_number

client = TestClient(app)

ORIGINAL = {
    "inquiry_id": 101, "inquiry_number": "2026-0929-02", "inquiry_date": "2026-09-24", "customer_id": 500,
    "customer_name": "Acme Glazing LLC", "customer_company": "Acme Glazing LLC", "customer_email": "quote@acme.com",
    "customer_phone": "555-0199", "project_id": 600, "job_site_name": "Midway Tower", "job_site_address": "123 Main St",
    "status_id": 5, "status_name": "Quote Submitted", "source_id": 4, "source_name": "Email", "role_id": 4, "role_name": "Glazing",
    "project_type_id": 3, "project_type_name": "Commercial", "project_info": "1 Bifold Door", "project_details": "Bronze",
    "recorded_by": "Brian", "is_broken_link": False,
}


class _Col:
    def __init__(self, name): self.column_name = name


class FakeAccess:
    """Just enough of pyodbc for the copy: T_Inquiry with its columns, the original row, the numbers already used."""

    def __init__(self, with_new_columns=True, existing=("2026-0929-02",), original_dup_of=None, root_number="2026-0929-02"):
        self.cols = ["Inquiry_ID", "Inquiry_Number", "Customer_ID", "Project_ID", "Shipping_Address_Same", "Shipping_ID", "Source",
                     "Inquiry_Date", "Contact_Persons_Role", "Project_Type", "Project_Info", "Project_Details", "Inquiry_Status",
                     "Recorded_By", "ProductType"] + (["Recipient_Email", "Duplicate_Of"] if with_new_columns else [])
        self.existing = list(existing)
        self.original_dup_of = original_dup_of
        self.root_number = root_number
        self.statements = []
        self.committed = False
        self.new_id = 777

    def cursor(self): return self
    def close(self): pass
    def commit(self): self.committed = True
    def columns(self, table): return [_Col(c) for c in self.cols]

    def execute(self, sql, params=()):
        self.statements.append((sql, params))
        self._last = sql
        return self

    def fetchone(self):
        s = self._last
        if s.startswith("SELECT Customer_ID"):
            return (500, 600, True, None, 4, "2026-09-24", 4, 3, "1 Bifold Door", "Bronze", 5, "Brian", None, "2026-0929-02", self.original_dup_of)
        if s.startswith("SELECT Inquiry_Number FROM T_Inquiry WHERE Inquiry_ID"):
            return (self.root_number,)
        if "@@IDENTITY" in s:
            return (self.new_id,)
        return None

    def fetchall(self):
        return [(n,) for n in self.existing]


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"user": "admin"}
    monkeypatch.setattr(config, "MIRROR_DB_URL", f"sqlite:///{(tmp_path / 'mirror.db').as_posix()}")
    monkeypatch.setattr(config, "ACCESS_DB_PATH", "x.accdb")
    monkeypatch.setattr(config, "TS_WRITE_THROUGH", True)
    import mirror.store as ms
    ms._singleton = None
    store = mirror_store()
    store.replace_inquiries([ORIGINAL])
    yield store
    store.close()
    ms._singleton = None
    app.dependency_overrides.clear()


def _use(monkeypatch, fake):
    import access_bridge_test
    monkeypatch.setattr(access_bridge_test, "get_connection", lambda: fake)


def test_numbering_counts_up_from_the_original():
    assert next_duplicate_number("2026-0929-02", []) == "2026-0929-02-01"
    assert next_duplicate_number("2026-0929-02", ["2026-0929-02", "2026-0929-02-01"]) == "2026-0929-02-02"
    assert next_duplicate_number("2026-0929-02", ["2026-0929-02-01", "2026-0929-02-09"]) == "2026-0929-02-10"
    assert next_duplicate_number("2026-0929-02", ["2026-0929-02-xx", "2026-0929-020-04", "other-01"]) == "2026-0929-02-01"
    assert next_duplicate_number("A", ["A-99"]) == "A-100"


def test_a_copy_is_filed_in_access_and_shown_at_once(monkeypatch, setup):
    fake = FakeAccess()
    _use(monkeypatch, fake)
    r = client.post("/api/inquiries/2026-0929-02/duplicate", json={"recipient_email": "Second@Other.com"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["inquiry_number"] == "2026-0929-02-01" and body["recipient_email"] == "second@other.com" and body["inquiry_id"] == 777
    insert = [s for s in fake.statements if s[0].startswith("INSERT INTO T_Inquiry")][0]
    assert "Recipient_Email" in insert[0] and "Duplicate_Of" in insert[0]
    assert insert[1][0] == "2026-0929-02-01" and "second@other.com" in insert[1] and 101 in insert[1]        # number, recipient, copied-from id
    assert fake.committed
    shown = setup.get_inquiry("2026-0929-02-01")
    assert shown["customer_email"] == "second@other.com" and shown["duplicate_of"] == 101 and shown["project_info"] == "1 Bifold Door"
    assert shown["status_id"] == 5 and shown["has_customer_email"] == 1 and shown["do_not_contact"] == 0
    assert setup.get_inquiry("2026-0929-02")["customer_email"] == "quote@acme.com"                          # the original is untouched


def test_the_second_copy_is_numbered_02(monkeypatch):
    _use(monkeypatch, FakeAccess(existing=["2026-0929-02", "2026-0929-02-01"]))
    r = client.post("/api/inquiries/2026-0929-02/duplicate", json={"recipient_email": "third@other.com"})
    assert r.json()["inquiry_number"] == "2026-0929-02-02"


def test_a_copy_of_a_copy_is_numbered_from_the_original(monkeypatch, setup):
    fake = FakeAccess(existing=["2026-0929-02", "2026-0929-02-01"], original_dup_of=101)
    _use(monkeypatch, fake)
    r = client.post("/api/inquiries/2026-0929-02/duplicate", json={"recipient_email": "fourth@other.com"})
    assert r.status_code == 201 and r.json()["inquiry_number"] == "2026-0929-02-02" and r.json()["copied_from"] == "2026-0929-02"


def test_several_addresses_are_kept(monkeypatch):
    _use(monkeypatch, FakeAccess())
    r = client.post("/api/inquiries/2026-0929-02/duplicate", json={"recipient_email": "a@x.com; b@x.com, a@x.com"})
    assert r.json()["recipient_email"] == "a@x.com, b@x.com"


def test_a_bad_address_is_refused_and_nothing_is_written(monkeypatch):
    fake = FakeAccess()
    _use(monkeypatch, fake)
    r = client.post("/api/inquiries/2026-0929-02/duplicate", json={"recipient_email": "not an email"})
    assert r.status_code == 422 and not fake.statements


def test_an_old_database_is_told_to_run_the_upgrade(monkeypatch):
    fake = FakeAccess(with_new_columns=False)
    _use(monkeypatch, fake)
    r = client.post("/api/inquiries/2026-0929-02/duplicate", json={"recipient_email": "a@x.com"})
    assert r.status_code == 409 and "Database Changes" in r.json()["detail"]
    assert not any(s[0].startswith("INSERT") for s in fake.statements)


def test_an_unknown_quote_is_404():
    assert client.post("/api/inquiries/NOPE/duplicate", json={"recipient_email": "a@x.com"}).status_code == 404


def test_it_will_not_write_when_writing_to_access_is_off(monkeypatch):
    monkeypatch.setattr(config, "TS_WRITE_THROUGH", False)
    assert client.post("/api/inquiries/2026-0929-02/duplicate", json={"recipient_email": "a@x.com"}).status_code == 503


def test_an_access_failure_changes_nothing_on_screen(monkeypatch, setup):
    import access_bridge_test

    def boom():
        raise RuntimeError("database is locked")
    monkeypatch.setattr(access_bridge_test, "get_connection", boom)
    r = client.post("/api/inquiries/2026-0929-02/duplicate", json={"recipient_email": "a@x.com"})
    assert r.status_code == 502 and setup.get_inquiry("2026-0929-02-01") is None


# ── possible duplicates: the same job going to the same address more than once ──

def _q(i, email, info, dnc=False, number=None):
    d = dict(ORIGINAL)
    d.update(inquiry_id=i, inquiry_number=number or f"2026-1000-{i:02d}", customer_email=email, project_info=info, do_not_contact=dnc)
    return d


def test_the_same_email_and_job_is_flagged_and_can_be_filtered(setup):
    setup.replace_inquiries([
        _q(1, "a@x.com", "Tower doors"), _q(2, "A@x.com", "tower doors"),      # same address and job (any capitals)
        _q(3, "b@x.com", "Tower doors"),                                      # same job, another recipient: a legitimate copy
        _q(4, "a@x.com", "Other job"),                                        # same address, another job
        _q(5, "c@x.com", "Lobby", dnc=True), _q(6, "c@x.com", "Lobby"),       # the other one is off the working list
    ])
    items = client.get("/api/inquiries", params={"limit": 0}).json()["items"]
    flags = {it["inquiry_id"]: it["dup_count"] for it in items}
    assert flags == {1: 1, 2: 1, 3: 0, 4: 0, 6: 0}
    only = client.get("/api/inquiries", params={"has_email": "dup", "limit": 0}).json()
    assert {it["inquiry_id"] for it in only["items"]} == {1, 2} and only["total"] == 2


def test_a_copy_for_another_recipient_is_not_a_duplicate(setup):
    setup.replace_inquiries([_q(1, "a@x.com", "Tower doors"), _q(2, "second@y.com", "Tower doors")])
    assert [it["dup_count"] for it in client.get("/api/inquiries", params={"limit": 0}).json()["items"]] == [0, 0]


def test_quotes_with_no_job_text_are_never_called_duplicates(setup):
    setup.replace_inquiries([_q(1, "a@x.com", ""), _q(2, "a@x.com", "")])
    assert [it["dup_count"] for it in client.get("/api/inquiries", params={"limit": 0}).json()["items"]] == [0, 0]
    assert client.get("/api/inquiries", params={"has_email": "dup", "limit": 0}).json()["total"] == 0
