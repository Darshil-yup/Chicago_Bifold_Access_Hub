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
                        lambda q, t, s, a, so, d, page, size: real(q, t, s, a, so, d, page, min(size, 2)))
    r = client.get(f"{BASE}/export/csv")
    assert r.content.startswith(b"\xef\xbb\xbf")
    assert "utf-8" in r.headers["content-type"].lower()
    body = r.content.decode("utf-8-sig")
    assert all(f"Co {i}" in body for i in range(5)) and len(body.strip().splitlines()) == 6
