# access-hub/test_parts_duplicates.py
"""Duplicate parts: grouping, the API (count, comparison, switch) and the real switch against a COPY of the scratch Access database."""
import shutil
from pathlib import Path

import pyodbc
import pytest
from fastapi.testclient import TestClient

import config
import dashboard_auth
import part_routes
import parts_duplicates as pd
from main import app
from mirror.store import MirrorStore

SCRATCH = Path(r"D:\HubDev\e2e\DBMS_be.e2e.accdb")
BASE = "/api/dashboard/parts"


@pytest.fixture(autouse=True)
def _owner(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_SECRET", "fixed-test-secret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])


def _authed() -> TestClient:
    cookie, _ = dashboard_auth.make_cookie_value()
    c = TestClient(app)
    c.cookies.set(dashboard_auth.COOKIE_NAME, cookie)
    return c


def _row(i, cbf, **kw):
    return {"id": i, "cbf_part_no": cbf, "part_type_id": 4, "vendor_id": 1, "part_description": kw.get("d", "x"), "discontinued": 0}


def test_grouping_uses_the_part_number_ignoring_case_and_edge_spaces_and_the_oldest_row_is_the_original():
    rows = [_row(9, "cbf-1 "), _row(3, "CBF-1"), _row(5, "CBF-2"), _row(7, "CBF-1"), _row(8, ""), _row(10, None)]
    g = pd.group_rows(rows)
    assert len(g) == 1 and g[0]["cbf"] == "CBF-1" and g[0]["original"]["id"] == 3 and [d["id"] for d in g[0]["duplicates"]] == [7, 9]
    assert pd.count(rows) == 2 and pd.count([_row(1, "A"), _row(2, "B")]) == 0


@pytest.fixture()
def mirror(tmp_path, monkeypatch):
    store = MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")
    monkeypatch.setattr(part_routes, "mirror_store", lambda: store)
    for r in (_row(1, "CBF-1", d="old"), _row(2, "CBF-1", d="new"), _row(3, "CBF-2")):
        store.upsert_part_card(r)
    return store


def test_the_endpoints_need_the_owner_session():
    c = TestClient(app)
    for method, url in (("get", "/duplicates"), ("get", "/duplicates/count"), ("post", "/duplicates/switch"), ("post", "/duplicates/switch-all")):
        assert getattr(c, method)(BASE + url).status_code == 401, url


def test_count_and_comparison(mirror, monkeypatch):
    monkeypatch.setattr(part_routes, "_usage", lambda ids: {1: {"T_PurchaseDocDetails": 4}, 2: {"T_MTODocDetails": 1, "T_InventoryLog": 2}})
    c = _authed()
    assert c.get(BASE + "/duplicates/count").json() == {"count": 1}
    body = c.get(BASE + "/duplicates").json()
    g = body["groups"][0]
    assert body["count"] == 1 and g["cbf"] == "CBF-1" and g["original"]["id"] == 1 and g["duplicates"][0]["id"] == 2
    assert g["original"]["uses"] == {"purchase lines": 4} and g["duplicates"][0]["uses"] == {"MTO lines": 1, "inventory counts": 2}
    assert g["duplicates"][0]["used_total"] == 3 and "invoice" in body["note"].lower()


def test_switch_endpoints_pass_through_and_refusals_are_409(mirror, monkeypatch):
    seen = []
    monkeypatch.setattr(pd, "switch", lambda d, o: seen.append((d, o)) or {"total": 3, "moved": {}})
    monkeypatch.setattr(pd, "switch_all", lambda: {"switched": 1, "total": 0, "moved": {}})
    c = _authed()
    assert c.post(BASE + "/duplicates/switch", json={"duplicate_id": 2, "original_id": 1}).json()["total"] == 3 and seen == [(2, 1)]
    assert c.post(BASE + "/duplicates/switch-all").json()["switched"] == 1

    def refuse(d, o):
        raise pd.SwitchError("not the same number")
    monkeypatch.setattr(pd, "switch", refuse)
    r = c.post(BASE + "/duplicates/switch", json={"duplicate_id": 2, "original_id": 1})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_duplicates"
    assert c.post(BASE + "/duplicates/switch", json={"duplicate_id": 2}).status_code == 422


# ── against a copy of the scratch Access database ──────────────────────────────

@pytest.fixture()
def acc(tmp_path):
    if not SCRATCH.is_file():
        pytest.skip("scratch Access database not available")
    db = tmp_path / "scratch.accdb"
    shutil.copy2(SCRATCH, db)

    def factory():
        return pyodbc.connect(f"DRIVER={{Microsoft Access Driver (*.mdb, *.accdb)}};DBQ={db};", autocommit=True)
    conn = factory()
    cur = conn.cursor()
    ids = {}
    for name, cbf in (("orig", "ZZDUP-1"), ("dup", "ZZDUP-1"), ("dup2", " zzdup-1"), ("other", "ZZDUP-2")):
        cur.execute("INSERT INTO T_Parts (CBFPartNumber, PartDescription) VALUES (?, ?)", (cbf, name))
        ids[name] = cur.execute("SELECT MAX(ID) FROM T_Parts WHERE PartDescription = ?", (name,)).fetchone()[0]
    cur.execute("INSERT INTO T_InventoryLog (Part_ID, Quantity, Inventory_Date) VALUES (?, 5, ?)", (ids["dup"], "2026-01-01"))
    cur.execute("INSERT INTO T_InventoryLog (Part_ID, Quantity, Inventory_Date) VALUES (?, 7, ?)", (ids["dup2"], "2026-01-01"))
    cur.execute("INSERT INTO T_InventoryLog (Part_ID, Quantity, Inventory_Date) VALUES (?, 9, ?)", (ids["other"], "2026-01-01"))
    mto = cur.execute("SELECT MIN(ID) FROM T_MTODocs").fetchone()[0]
    po = cur.execute("SELECT MIN(ID) FROM T_PurchasingDocs").fetchone()[0]
    cur.execute("INSERT INTO T_MTODocDetails (MTODoc_ID, Part_ID, Requested_Qty) VALUES (?, ?, 2)", (mto, ids["dup"]))
    cur.execute("INSERT INTO T_PurchaseDocDetails (PurchDoc_ID, Part_ID, Qty) VALUES (?, ?, 3)", (po, ids["dup"]))
    conn.close()
    return factory, ids


def _uses(factory, pid):
    conn = factory()
    try:
        return pd.usage(conn, [pid])[pid]
    finally:
        conn.close()


def test_switch_moves_every_use_to_the_original_and_leaves_the_rest(acc):
    factory, ids = acc
    r = pd.switch(ids["dup"], ids["orig"], factory=factory)
    assert r["total"] == 3 and r["moved"] == {"T_PurchaseDocDetails": 1, "T_MTODocDetails": 1, "T_InventoryLog": 1}
    assert _uses(factory, ids["dup"]) == {}
    assert _uses(factory, ids["orig"]) == {"T_PurchaseDocDetails": 1, "T_MTODocDetails": 1, "T_InventoryLog": 1}
    assert _uses(factory, ids["dup2"]) == {"T_InventoryLog": 1} and _uses(factory, ids["other"]) == {"T_InventoryLog": 1}


def test_switch_refuses_parts_that_are_not_duplicates(acc):
    factory, ids = acc
    for a, b in ((ids["dup"], ids["other"]), (ids["dup"], ids["dup"]), (ids["dup"], 99999999)):
        with pytest.raises(pd.SwitchError):
            pd.switch(a, b, factory=factory)
    assert _uses(factory, ids["dup"])["T_InventoryLog"] == 1                      # nothing moved


def test_switch_all_points_every_duplicate_at_the_oldest_row(acc):
    factory, ids = acc
    r = pd.switch_all(factory=factory)
    assert r["switched"] >= 2 and r["total"] >= 4
    assert _uses(factory, ids["dup"]) == {} and _uses(factory, ids["dup2"]) == {}
    assert _uses(factory, ids["orig"])["T_InventoryLog"] == 2 and _uses(factory, ids["other"]) == {"T_InventoryLog": 1}
    assert pd.switch_all(factory=factory)["total"] == 0                           # nothing left to do


def test_documents_endpoint_is_owner_only_and_returns_the_three_lists(monkeypatch):
    assert TestClient(app).get(BASE + "/duplicates/1/documents").status_code == 401
    import access_bridge_test
    monkeypatch.setattr(access_bridge_test, "get_connection", lambda: type("C", (), {"close": lambda self: None})())
    monkeypatch.setattr(pd, "documents", lambda conn, pid: {"purchasing": {"total": 1, "items": [{"doc_id": 5}]}, "mto": {"total": 0, "items": []}, "inventory": {"total": 0, "items": []}})
    body = _authed().get(BASE + "/duplicates/7/documents").json()
    assert body["purchasing"]["items"][0]["doc_id"] == 5 and set(body) == {"purchasing", "mto", "inventory"}


def test_documents_lists_every_document_that_uses_the_part_newest_first(acc):
    factory, ids = acc
    conn = factory()
    try:
        got = pd.documents(conn, ids["dup"])
        assert got["mto"]["total"] == 1 and got["mto"]["items"][0]["requested"] == 2
        assert got["inventory"]["items"][0]["qty"] == 5 and got["inventory"]["total"] == 1
        assert got["purchasing"]["total"] == 1 and got["purchasing"]["items"][0]["qty"] == 3
        assert pd.documents(conn, ids["other"])["mto"]["total"] == 0
    finally:
        conn.close()
