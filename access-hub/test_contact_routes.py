import pytest
from fastapi.testclient import TestClient

import config
import contact_routes
import contacts_access as ca
from main import app
from mirror.store import MirrorStore

client = TestClient(app)
BASE = "/api/dashboard/contacts"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    store = MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")
    mem = ca.MemoryBackend()
    ca.set_backend(mem)
    monkeypatch.setattr(contact_routes, "mirror_store", lambda: store)
    monkeypatch.setattr(contact_routes, "active_worker_for", lambda cid: None)
    monkeypatch.setattr(contact_routes, "hub_references", lambda cid: [])
    yield store, mem
    ca.set_backend(None)


def _add(**v):
    body = {"values": {"contact_type": "Vendor", "company": "Acme Supply", **v}}
    return client.post(BASE, json=body)


def test_requires_dashboard_session(env, monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "pw")
    assert client.get(BASE).status_code == 401
    assert client.post(BASE, json={"values": {}}).status_code == 401


def test_create_then_list_get_and_edit_roundtrip(env):
    r = _add(email="a@acme.com", city="Chicago")
    assert r.status_code == 200, r.text
    row = r.json()
    assert row["company"] == "Acme Supply" and row["created_by"] == "Hub (owner)"
    assert client.get(BASE).json()["total"] == 1
    got = client.get(f"{BASE}/{row['id']}").json()
    assert got["email"] == "a@acme.com"
    r2 = client.put(f"{BASE}/{row['id']}", json={"expected_modified": row["date_modified"], "values": {"city": "Joliet"}})
    assert r2.status_code == 200 and r2.json()["city"] == "Joliet"
    assert client.get(f"{BASE}/{row['id']}").json()["city"] == "Joliet"     # mirror updated at once


def test_responses_never_carry_secret_fields(env):
    row = _add().json()
    for body in (row, client.get(f"{BASE}/{row['id']}").json(), client.get(BASE).json()["items"][0]):
        assert not ({"password", "Password", "profile_picture", "ProfilePicture", "documents", "Documents"} & set(body))


def test_validation_errors_are_422_with_field_messages(env):
    r = client.post(BASE, json={"values": {"contact_type": "Vendor"}})
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "invalid" and "company" in r.json()["detail"]["fields"]
    r = client.post(BASE, json={"values": {"contact_type": "Vendor", "company": "X", "email": "bad"}})
    assert r.status_code == 422 and "email" in r.json()["detail"]["fields"]


def test_duplicate_is_409_and_force_saves(env):
    _add()
    r = _add()
    assert r.status_code == 409 and r.json()["detail"]["code"] == "duplicate" and r.json()["detail"]["matches"]
    r = client.post(BASE, json={"force": True, "values": {"contact_type": "Vendor", "company": "Acme Supply"}})
    assert r.status_code == 200


def test_edit_conflict_is_409_with_who_changed_it(env):
    store, mem = env
    row = _add().json()
    mem.rows[row["id"]].update(date_modified="2030-01-01T00:00:00", modified_by="Brian")
    r = client.put(f"{BASE}/{row['id']}", json={"expected_modified": row["date_modified"], "values": {"city": "X"}})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "conflict" and r.json()["detail"]["modified_by"] == "Brian"


def test_deactivate_hides_from_default_list_and_restore_brings_back(env):
    row = _add().json()
    assert client.post(f"{BASE}/{row['id']}/deactivate", json={}).json()["active"] is False
    assert client.get(BASE).json()["total"] == 0
    assert client.get(BASE, params={"active": "inactive"}).json()["total"] == 1
    assert client.post(f"{BASE}/{row['id']}/restore").json()["active"] is True
    assert client.get(BASE).json()["total"] == 1


def test_deactivating_an_active_timesheet_worker_needs_confirmation(env, monkeypatch):
    row = client.post(BASE, json={"values": {"contact_type": "Employee-Designer", "last_name": "Lee"}}).json()
    monkeypatch.setattr(contact_routes, "active_worker_for", lambda cid: "Pia Lee")
    r = client.post(f"{BASE}/{row['id']}/deactivate", json={})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "worker_lockout"
    assert client.post(f"{BASE}/{row['id']}/deactivate", json={"confirm_worker": True}).status_code == 200


def test_delete_refused_when_referenced_and_allowed_when_not(env):
    store, mem = env
    row = _add().json()
    mem.refs[row["id"]] = [{"where": "T_Inquiry.Customer_ID", "count": 2}]
    r = client.delete(f"{BASE}/{row['id']}")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "referenced"
    assert client.get(f"{BASE}/{row['id']}/references").json()["refs"][0]["count"] == 2
    mem.refs.clear()
    assert client.delete(f"{BASE}/{row['id']}").status_code == 200
    assert client.get(f"{BASE}/{row['id']}").status_code == 404


def test_access_down_is_503(env):
    store, mem = env
    mem.down = True
    r = _add()
    assert r.status_code == 503 and r.json()["detail"]["code"] == "access_down"


def test_odbc_error_mid_query_is_503(env, monkeypatch):
    err = type("Error", (Exception,), {"__module__": "pyodbc"})

    def boom(*a, **k):
        raise err("share dropped")

    monkeypatch.setattr(ca, "create_contact", boom)
    r = _add()
    assert r.status_code == 503 and r.json()["detail"]["code"] == "access_down"


def test_unknown_id_is_404(env):
    assert client.get(f"{BASE}/12345").status_code == 404
    assert client.put(f"{BASE}/12345", json={"expected_modified": None, "values": {"city": "X"}}).status_code == 404


def test_zip_lookup_and_meta(env):
    store, mem = env
    mem.zips["60601"] = {"city": "Chicago", "state": "IL"}
    assert client.get(f"{BASE}/lookup/zip/60601").json() == {"city": "Chicago", "state": "IL"}
    assert client.get(f"{BASE}/lookup/zip/00000").json() == {"city": None, "state": None}
    store.set_meta("contacts_lookups", {"types": ["Vendor"], "states": [{"name": "Illinois", "abbr": "IL"}], "payment_terms": []})
    m = client.get(f"{BASE}/meta").json()
    assert m["types"] == ["Vendor"] and m["states"][0]["abbr"] == "IL" and "synced_at" in m


def test_csv_export_has_filtered_rows_and_no_secrets(env):
    _add(city="Chicago")
    client.post(BASE, json={"values": {"contact_type": "Vendor", "company": "=cmd|' /C calc'!A0"}})
    r = client.get(f"{BASE}/export/csv")
    assert r.status_code == 200 and "text/csv" in r.headers["content-type"]
    header = r.text.splitlines()[0].lower()
    assert "company" in header and "password" not in header
    assert "'=cmd" in r.text                              # spreadsheet formula neutralised
    only = client.get(f"{BASE}/export/csv", params={"q": "chicago"}).text
    assert "Acme Supply" in only and "cmd" not in only


def test_put_with_tax_status_succeeds_and_leaves_it_unchanged(env):
    store, mem = env
    row = _add().json()
    mem.rows[row["id"]]["tax_status"] = "Taxable"
    r = client.put(f"{BASE}/{row['id']}", json={"expected_modified": row["date_modified"],
                                                "values": {"city": "Joliet", "tax_status": "Exempt"}})
    assert r.status_code == 200, r.text
    assert mem.read_row(row["id"])["tax_status"] == "Taxable"


# ── fix wave B ─────────────────────────────────────────────────────────────

def test_conflict_refreshes_the_mirror_and_formats_the_time(env):
    store, mem = env
    row = _add(city="Chicago").json()
    mem.rows[row["id"]].update(date_modified="2030-01-01T10:02:03", modified_by="Brian", city="Elsewhere")
    r = client.put(f"{BASE}/{row['id']}", json={"expected_modified": row["date_modified"], "values": {"city": "X"}})
    assert r.status_code == 409
    msg = r.json()["detail"]["message"]
    assert "2030-01-01 10:02:03" in msg and "T10" not in msg
    assert client.get(f"{BASE}/{row['id']}").json()["city"] == "Elsewhere"        # mirror now matches Access


def test_saved_but_not_reread_is_503_saved_unconfirmed(env, monkeypatch):
    def boom(*a, **k):
        raise ca.SavedNotReread(1)

    monkeypatch.setattr(ca, "create_contact", boom)
    r = _add()
    d = r.json()["detail"]
    assert r.status_code == 503 and d["code"] == "saved_unconfirmed"
    assert d["message"] == "Saved in Access but could not be re-read; it will appear within a minute."


def _ghost(store, cid=77):
    store.upsert_contact({**{k: None for k in ca.rules.KEYS}, "id": cid, "contact_type": "Vendor", "company": "Ghost", "active": True,
                          "date_created": "2026-01-01T00:00:00", "date_modified": "2026-01-01T00:00:00",
                          "created_by": "x", "modified_by": "x"})
    return cid


def test_not_found_on_write_removes_the_ghost_from_the_mirror(env):
    store, mem = env
    for call in (lambda c: client.put(f"{BASE}/{c}", json={"expected_modified": None, "values": {"city": "X"}}),
                 lambda c: client.post(f"{BASE}/{c}/deactivate", json={}),
                 lambda c: client.post(f"{BASE}/{c}/restore"),
                 lambda c: client.delete(f"{BASE}/{c}")):
        cid = _ghost(store)
        assert client.get(f"{BASE}/{cid}").status_code == 200
        assert call(cid).status_code == 404
        assert client.get(f"{BASE}/{cid}").status_code == 404


def test_delete_refused_when_a_timesheet_worker_is_linked(env, monkeypatch):
    store, mem = env
    row = _add().json()
    monkeypatch.setattr(contact_routes, "hub_references", lambda cid: [{"where": "Timesheet worker Pia Lee", "count": 1}])
    r = client.delete(f"{BASE}/{row['id']}")
    assert r.status_code == 409 and r.json()["detail"]["refs"][0]["where"] == "Timesheet worker Pia Lee"
    assert row["id"] in mem.rows
    assert {"where": "Timesheet worker Pia Lee", "count": 1} in client.get(f"{BASE}/{row['id']}/references").json()["refs"]


def test_hub_references_finds_linked_worker_and_failure_counts_as_referenced(tmp_path, monkeypatch):
    import sqlite3
    from Timesheet import db as tdb
    path = tmp_path / "ts.db"
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE employees (id INTEGER PRIMARY KEY, name TEXT, active INTEGER, contact_id INTEGER)")
    c.execute("INSERT INTO employees (name, active, contact_id) VALUES ('Pia Lee', 0, 5)")
    c.commit()
    c.close()
    monkeypatch.setattr(tdb, "get_connection", lambda *a, **k: _rowconn(path))
    assert contact_routes.hub_references(5) == [{"where": "Timesheet worker Pia Lee", "count": 1}]
    assert contact_routes.hub_references(6) == []

    def down(*a, **k):
        raise RuntimeError("no timesheet db")

    monkeypatch.setattr(tdb, "get_connection", down)
    assert contact_routes.hub_references(6)[0]["count"] == 1


def _rowconn(path):
    import sqlite3
    c = sqlite3.connect(path)
    c.row_factory = sqlite3.Row
    return c


def test_csv_export_pages_through_every_row_and_starts_with_a_bom(env, monkeypatch):
    store, mem = env
    for i in range(5):
        client.post(BASE, json={"values": {"contact_type": "Vendor", "company": f"Co {i}"}})
    real = store.list_contacts
    monkeypatch.setattr(store, "list_contacts",
                        lambda q, t, s, a, so, d, page, size, **kw: real(q, t, s, a, so, d, page, min(size, 2), **kw))
    r = client.get(f"{BASE}/export/csv")
    assert r.content.startswith(b"\xef\xbb\xbf")
    assert "utf-8" in r.headers["content-type"].lower()
    body = r.content.decode("utf-8-sig")
    assert all(f"Co {i}" in body for i in range(5)) and len(body.strip().splitlines()) == 6


# ── per-field search, summary, CSV ──────────────────────────────────────────

def _seed_people(env):
    store, mem = env
    rows = [
        {"contact_type": "Vendor", "company": "Acme Glazing", "first_name": "John", "last_name": "Smith",
         "email": "john@acme.com", "business_phone": "(312) 555-0142", "city": "Chicago", "state": "IL"},
        {"contact_type": "Customer-Glazing Contractor", "company": "Bravo Doors", "first_name": "Ann", "last_name": "Smithers",
         "email": "ann@bravo.net", "mobile_phone_1": "312.555.7777", "city": "Joliet", "state": "IL"},
        {"contact_type": "Job-Location", "company": "Tower Site", "city": "Chicago", "state": "IL"},
        {"contact_type": "Job-Location", "company": "Annex Site", "city": "Gary", "state": "IN"},
    ]
    for v in rows:
        assert client.post(BASE, json={"values": v}).status_code == 200


def _names(res):
    return sorted(i["company"] for i in res.json()["items"])


def test_list_accepts_the_five_field_filters_and_ands_them(env):
    _seed_people(env)
    assert _names(client.get(BASE, params={"company": "acme"})) == ["Acme Glazing"]
    assert _names(client.get(BASE, params={"name": "john smith"})) == ["Acme Glazing"]
    assert _names(client.get(BASE, params={"name": "smith"})) == ["Acme Glazing", "Bravo Doors"]
    assert _names(client.get(BASE, params={"email": "bravo.net"})) == ["Bravo Doors"]
    assert _names(client.get(BASE, params={"phone": "312-555-0142"})) == ["Acme Glazing"]
    assert _names(client.get(BASE, params={"phone": "(312) 555 7777"})) == ["Bravo Doors"]
    assert _names(client.get(BASE, params={"city": "chicago"})) == ["Acme Glazing", "Tower Site"]
    assert _names(client.get(BASE, params={"city": "chicago", "company": "tower"})) == ["Tower Site"]
    assert _names(client.get(BASE, params={"city": "chicago", "name": "ann"})) == []
    assert _names(client.get(BASE, params={"name": "smith", "q": "glazing", "contact_type": "Vendor", "state": "IL"})) == ["Acme Glazing"]
    r = client.get(BASE, params={"city": "chicago", "page_size": 1, "page": 2})
    assert r.json()["total"] == 2 and len(r.json()["items"]) == 1


def test_summary_counts_types_for_the_current_filters(env):
    _seed_people(env)
    got = client.get(f"{BASE}/summary").json()
    assert got == [{"contact_type": "Customer-Glazing Contractor", "count": 1}, {"contact_type": "Vendor", "count": 1},
                   {"contact_type": "Job-Location", "count": 2}]
    assert client.get(f"{BASE}/summary", params={"city": "chicago"}).json() == [
        {"contact_type": "Vendor", "count": 1}, {"contact_type": "Job-Location", "count": 1}]
    assert client.get(f"{BASE}/summary", params={"state": "IN"}).json() == [{"contact_type": "Job-Location", "count": 1}]
    assert client.get(f"{BASE}/summary", params={"q": "nothing-matches"}).json() == []
    assert client.get(f"{BASE}/summary", params={"active": "inactive"}).json() == []
    assert client.get(f"{BASE}/summary", params={"active": "bogus"}).status_code == 422


def test_summary_is_not_swallowed_by_the_id_route_and_needs_a_session(env, monkeypatch):
    _seed_people(env)
    assert client.get(f"{BASE}/summary").status_code == 200
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "pw")
    assert client.get(f"{BASE}/summary").status_code == 401


def test_pipeline_cards_come_from_the_list_endpoint_by_type_and_page(env):
    _seed_people(env)
    r = client.get(BASE, params={"contact_type": "Job-Location", "page": 2, "page_size": 1, "city": ""})
    assert r.json()["total"] == 2 and len(r.json()["items"]) == 1


def test_csv_export_honours_the_field_filters(env):
    _seed_people(env)
    only = client.get(f"{BASE}/export/csv", params={"name": "smith", "city": "chicago"}).text
    assert "Acme Glazing" in only and "Bravo Doors" not in only and "Tower Site" not in only
    by_phone = client.get(f"{BASE}/export/csv", params={"phone": "3125557777"}).text
    assert "Bravo Doors" in by_phone and "Acme Glazing" not in by_phone
    assert "Annex Site" in client.get(f"{BASE}/export/csv", params={"company": "annex", "email": ""}).text
    none = client.get(f"{BASE}/export/csv", params={"company": "acme", "city": "gary"}).text
    assert len(none.strip().splitlines()) == 1                      # header only


def test_a_typeless_contact_is_reachable_from_the_pipeline(env):
    store, mem = env
    store.upsert_contact({"id": 9001, "company": "No Type Inc", "active": True})
    assert client.get(f"{BASE}/summary").json() == [{"contact_type": None, "count": 1}]
    got = client.get(BASE, params={"contact_type": "__none__"}).json()
    assert got["total"] == 1 and got["items"][0]["company"] == "No Type Inc"


# ── contacts export in three formats ──────────────────────────────────────
def test_contacts_export_xlsx_and_pdf_use_the_datasheet_columns(env):
    import io
    from openpyxl import load_workbook
    store, _mem = env
    store.set_meta("contacts_lookups", {"types": ["Vendor"], "states": [], "payment_terms": [{"id": 2, "name": "Net 30"}]})
    _add(city="Chicago", payment_terms=2, credit_limit=1500)
    client.post(BASE, json={"values": {"contact_type": "Vendor", "company": "=cmd|' /C calc'!A0"}})
    r = client.get(f"{BASE}/export/csv", params={"format": "xlsx"})
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert r.headers["content-disposition"] == 'attachment; filename="contacts.xlsx"'
    ws = load_workbook(io.BytesIO(r.content)).worksheets[0]
    head = [c.value for c in ws[1]]
    assert head == ["#", "Company", "Name", "Type", "Business phone", "Mobile phone", "Email", "City", "State", "ZIP", "Job title",
                    "Address 1", "Country", "Payment terms", "Credit limit", "Active", "Date modified", "Modified by"]
    by_company = {row[1].value: [x.value for x in row] for row in ws.iter_rows(min_row=2)}
    acme = by_company["Acme Supply"]
    assert acme[0] in (1, 2) and acme[13] == "Net 30" and acme[14] == 1500 and acme[15] == "Yes"
    cmd = next(row[1] for row in ws.iter_rows(min_row=2) if str(row[1].value).startswith("=cmd"))
    assert cmd.data_type == "s"                                        # never a live formula
    pdf = client.get(f"{BASE}/export/csv", params={"format": "pdf"})
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


def test_contacts_export_honours_the_filters_in_every_format(env):
    import io
    from openpyxl import load_workbook
    _add(city="Chicago")
    client.post(BASE, json={"values": {"contact_type": "Vendor", "company": "Other Co", "city": "Gary"}})
    ws = load_workbook(io.BytesIO(client.get(f"{BASE}/export/csv", params={"format": "xlsx", "city": "gary"}).content)).worksheets[0]
    assert [r[1].value for r in ws.iter_rows(min_row=2)] == ["Other Co"]


def test_contacts_csv_keeps_bom_and_formula_guard_with_explicit_format(env):
    client.post(BASE, json={"values": {"contact_type": "Vendor", "company": "=1+1"}})
    plain = client.get(f"{BASE}/export/csv").content
    assert plain == client.get(f"{BASE}/export/csv", params={"format": "csv"}).content
    assert plain.startswith("﻿".encode("utf-8")) and b"'=1+1" in plain


def test_contacts_export_unknown_format_400_and_pdf_limit_413(env, monkeypatch):
    _add()
    assert client.get(f"{BASE}/export/csv", params={"format": "docx"}).status_code == 400
    import export_formats
    monkeypatch.setattr(export_formats, "PDF_MAX_ROWS", 0)
    r = client.get(f"{BASE}/export/csv", params={"format": "pdf"})
    assert r.status_code == 413 and "Too many rows for PDF" in r.json()["detail"]
    assert client.get(f"{BASE}/export/csv", params={"format": "xlsx"}).status_code == 200


def test_contacts_export_needs_login_in_every_format(env, monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "pw")
    for f in ("csv", "xlsx", "pdf"):
        assert client.get(f"{BASE}/export/csv", params={"format": f}).status_code == 401
