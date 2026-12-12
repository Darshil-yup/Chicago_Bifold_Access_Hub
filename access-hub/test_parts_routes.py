import pytest
from fastapi.testclient import TestClient

import parts_access as pa
import part_routes
from main import app
from mirror.store import MirrorStore

client = TestClient(app)
BASE = "/api/dashboard/parts"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    store = MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")
    mem = pa.MemoryBackend()
    pa.set_backend(mem)
    base = tmp_path / "Part"
    base.mkdir()
    monkeypatch.setenv("PART_DOC_DIR_OVERRIDE", str(base))
    monkeypatch.setattr(part_routes, "mirror_store", lambda: store)
    store.set_meta("part_lookups", {"types": [{"id": 4, "name": "Hardware"}, {"id": 2, "name": "Extrusion"}],
                                    "vendors": [{"id": 93, "name": "Acme Supply"}, {"id": 153, "name": "Tubelite, Inc"}],
                                    "uoms": [{"id": 3, "name": "EA"}]})
    store.replace_finishes([{"id": 2, "code": "C2", "color": "CLASS II CLEAR", "description": "C2 - CLASS II CLEAR"}])
    yield store, mem, base
    pa.set_backend(None)


def _make(**kw):
    values = {"cbf_part_no": "CBF-1101", "part_type_id": 4, "vendor_id": 93, "part_description": "Lever handle"}
    values.update(kw)
    return client.post(BASE, json={"values": values})


def test_create_returns_the_row_with_names_and_it_is_listed(env):
    r = _make()
    assert r.status_code == 200, r.text
    row = r.json()
    assert (row["id"], row["part_type"], row["vendor"], row["created_by"]) == (1, "Hardware", "Acme Supply", "Hub (owner)")
    lst = client.get(BASE).json()
    assert lst["total"] == 1 and lst["items"][0]["cbf_part_no"] == "CBF-1101" and lst["counts"][0]["count"] == 1


def test_create_validation_and_duplicate_errors(env):
    r = client.post(BASE, json={"values": {"part_description": "x"}})
    assert r.status_code == 422 and set(r.json()["detail"]["fields"]) == {"part_type_id", "vendor_id", "cbf_part_no"}
    _make()
    r = _make()
    assert r.status_code == 409 and r.json()["detail"]["code"] == "duplicate_part_number"
    assert client.post(BASE, json={"values": {"cbf_part_no": "CBF-1101", "part_type_id": 4, "vendor_id": 93}, "force": True}).status_code == 200


def test_edit_resolves_finish_name_and_conflicts(env):
    row = _make().json()
    r = client.put(f"{BASE}/1", json={"values": {"finish_id": 2, "sales_price": 9.5}, "expected_modified": row["date_modified"]})
    assert r.status_code == 200 and r.json()["finish"] == "CLASS II CLEAR" and r.json()["finish_code"] == "C2"
    r = client.put(f"{BASE}/1", json={"values": {"sales_price": 1}, "expected_modified": row["date_modified"]})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "conflict"


def test_conflict_with_a_stale_access_copy_does_not_roll_the_cache_back(env):
    store, mem, _ = env
    row = _make().json()
    newer = store.get_part_card(1)["date_modified"]
    mem.rows[1]["date_modified"] = "2000-01-01T00:00:00"   # ACE serving a copy older than what we just saved
    r = client.put(f"{BASE}/1", json={"values": {"sales_price": 1}, "expected_modified": row["date_modified"]})
    assert r.status_code == 409 and store.get_part_card(1)["date_modified"] == newer


def test_discontinue_restore_and_the_list_filter(env):
    _make()
    assert client.post(f"{BASE}/1/discontinue").json()["discontinued"] is True
    assert client.get(BASE).json()["total"] == 0 and client.get(BASE, params={"discontinued": "yes"}).json()["total"] == 1
    assert client.post(f"{BASE}/1/restore").json()["discontinued"] is False


def test_delete_guard_and_delete(env):
    store, mem, _ = env
    _make()
    mem.refs[1] = [{"where": "T_PurchaseDocDetails.Part_ID", "count": 2}]
    r = client.delete(f"{BASE}/1")
    assert r.status_code == 409 and r.json()["detail"]["refs"][0]["count"] == 2
    mem.refs.clear()
    assert client.delete(f"{BASE}/1").json() == {"deleted": 1}
    assert client.get(f"{BASE}/1").status_code == 404


def test_missing_part_is_404_and_drops_the_stale_mirror_row(env):
    store, mem, _ = env
    _make()
    mem.rows.clear()
    assert client.post(f"{BASE}/1/discontinue").status_code == 404
    assert store.get_part_card(1) is None


def test_lookups_and_next_number(env):
    lk = client.get(f"{BASE}/lookups").json()
    assert {t["name"] for t in lk["types"]} == {"Hardware", "Extrusion"}
    assert {v["name"] for v in lk["vendors"]} == {"Acme Supply", "Tubelite, Inc"} and lk["finishes"][0]["code"] == "C2"
    _make(cbf_part_no="CBF-1188")
    assert client.get(f"{BASE}/next-number", params={"part_type_id": 4}).json() == {"cbf_part_no": "CBF-1189"}
    r = client.get(f"{BASE}/next-number", params={"part_type_id": 2, "vendor_id": 153, "vendor_part": "E1", "finish_id": 2})
    assert r.json() == {"cbf_part_no": "E1-C2"}
    assert client.get(f"{BASE}/next-number", params={"part_type_id": 2, "vendor_id": 153}).status_code == 422


def test_documents_upload_list_download_delete(env):
    store, mem, base = env
    _make()
    r = client.post(f"{BASE}/1/documents", files={"file": ("spec.pdf", b"hello", "application/pdf")})
    assert r.status_code == 200, r.text
    item = r.json()
    assert item["name"] == "spec.pdf" and item["size"] == 5
    assert (base / "CBF-1101" / "spec.pdf").read_bytes() == b"hello"
    assert client.get(f"{BASE}/1/documents").json()["items"][0]["id"] == item["id"]
    dl = client.get(f"{BASE}/1/documents/{item['id']}/download")
    assert dl.status_code == 200 and dl.content == b"hello"
    assert client.get(f"{BASE}/1").json()["documents_count"] == 1
    assert client.delete(f"{BASE}/1/documents/{item['id']}").status_code == 200
    assert not (base / "CBF-1101" / "spec.pdf").exists() and client.get(f"{BASE}/1/documents").json()["items"] == []


def test_document_rules(env):
    store, mem, _ = env
    _make()
    assert client.post(f"{BASE}/1/documents", files={"file": ("bad.exe", b"MZ", "application/octet-stream")}).status_code == 415
    assert client.post(f"{BASE}/1/documents", files={"file": ("empty.pdf", b"", "application/pdf")}).status_code == 422
    _make(cbf_part_no="CBF-1102")
    mem.rows[2]["cbf_part_no"] = None
    assert client.post(f"{BASE}/2/documents", files={"file": ("a.pdf", b"x", "application/pdf")}).status_code == 422


def test_access_down_is_503(env):
    store, mem, _ = env
    mem.down = True
    r = _make()
    assert r.status_code == 503 and r.json()["detail"]["code"] == "access_down"


def _seed_prices(store):
    store.replace_part_cards([
        {"id": 1, "cbf_part_no": "CBF-1101", "part_type_id": 4, "part_type": "Hardware", "vendor_id": 93, "vendor": "Acme",
         "finish": "CLASS II CLEAR", "finish_code": "C2", "part_description": "Lever", "purchase_price": 15.6, "sales_price": 20.0,
         "discontinued": False, "date_created": "2026-01-01T00:00:00", "date_modified": "2026-01-01T00:00:00"},
        {"id": 2, "cbf_part_no": "GLS-3001", "part_type_id": 3, "part_type": "Glass", "vendor_id": 7, "vendor": "Zed",
         "part_description": "Glass", "purchase_price": None, "sales_price": None, "discontinued": False,
         "date_created": "2026-01-01T00:00:00", "date_modified": "2026-01-01T00:00:00"}])


def test_price_list_rows_and_filters(env):
    store, _, _ = env
    _seed_prices(store)
    res = client.get(f"{BASE}/price-list").json()
    assert res["total"] == 2
    first = res["items"][0]
    assert first["cbf_part_no"] == "CBF-1101" and first["purchase_price"] == 15.6 and first["sales_price"] == 20.0 and first["finish"] == "CLASS II CLEAR"
    assert [i["cbf_part_no"] for i in client.get(f"{BASE}/price-list", params={"part_type_id": 3}).json()["items"]] == ["GLS-3001"]


def test_price_list_export_formats(env):
    store, _, _ = env
    _seed_prices(store)
    r = client.get(f"{BASE}/price-list/export", params={"format": "csv"})
    assert r.status_code == 200 and "CBF-1101" in r.text and "15.6" in r.text and "Purchase price" in r.text
    x = client.get(f"{BASE}/price-list/export", params={"format": "xlsx"})
    assert x.status_code == 200 and x.content[:2] == b"PK"
    assert client.get(f"{BASE}/price-list/export", params={"format": "doc"}).status_code == 400
    ls = client.get(f"{BASE}/price-list/export", params={"format": "csv", "view": "list"})
    assert ls.status_code == 200 and "CBF-1101" in ls.text and "Purchase price" not in ls.text


def test_vendor_name_survives_a_save_when_the_contact_is_not_typed_vendor(env):
    store, mem, base = env
    store.set_meta("part_contact_names", {"500": "Odd Contact Co"})
    r = _make(vendor_id=500)
    assert r.status_code == 200, r.text
    assert r.json()["vendor"] == "Odd Contact Co"


def test_a_blank_mirror_price_is_recomputed_not_kept(env):
    store, mem, base = env
    pid = _make().json()["id"]
    card = store.get_part_card(pid)
    card["purchase_price"] = None
    store.upsert_part_card(card)
    mem.rows[pid]["effective_purchase_price"] = 7.0
    row = part_routes._enrich(mem.rows[pid])
    assert row["purchase_price"] == 7.0


def test_price_history_lists_every_line_and_summarises_invoice_steps(env):
    store, mem, _ = env
    pid = _make().json()["id"]
    inv = lambda i, d, p, **k: {"doc_id": i, "doc_type_id": 7, "doc_code": "IN", "doc_type": "Vendor Invoice", "doc_no": f"I{i}",
                                "doc_date": d, "status": "Close", "qty": 50, "unit_price": p, "vendor_id": 93, **k}
    mem.price_rows[pid] = [
        inv(5, "2026-05-12", 18.41), inv(4, "2025-11-05", 17.91), inv(3, "2025-05-08", 17.91),
        {**inv(2, "2023-03-02", 15.32), "doc_type_id": 8, "doc_code": "CM", "qty": -25},           # credit memo: never a price step
        {**inv(9, "2022-07-08", 0), "doc_type_id": 3, "doc_code": "PO"},                          # unpriced PO
        inv(1, "2022-05-26", 14.16),
    ]
    r = client.get(f"{BASE}/{pid}/price-history")
    assert r.status_code == 200, r.text
    j = r.json()
    assert len(j["rows"]) == 6
    s = j["summary"]
    assert s["invoice_count"] == 4 and s["latest"]["unit_price"] == 18.41 and s["first"]["unit_price"] == 14.16
    assert s["change_pct"] == 30.0
    assert s["first"]["doc_no"] == "I1" and s["latest"]["doc_no"] == "I5" and s["latest"]["qty"] == 50
    assert [x["unit_price"] for x in s["steps"]] == [14.16, 17.91, 18.41]      # 17.91 twice in a row is one step


def test_price_history_empty_missing_part_and_access_down(env):
    store, mem, _ = env
    pid = _make().json()["id"]
    j = client.get(f"{BASE}/{pid}/price-history").json()
    assert j["rows"] == [] and j["summary"]["latest"] is None and j["summary"]["steps"] == []
    assert client.get(f"{BASE}/999/price-history").status_code == 404
    mem.down = True
    assert client.get(f"{BASE}/{pid}/price-history").status_code == 503


def test_priced_filter_and_facets_narrow_with_the_other_filters(env):
    store, _, _ = env
    _seed_prices(store)
    assert client.get(f"{BASE}", params={"priced": "true"}).json()["total"] == 1       # only the part with a price
    assert client.get(f"{BASE}", params={"priced": "false"}).json()["total"] == 2
    assert client.get(f"{BASE}/price-list", params={"priced": "true"}).json()["total"] == 1
    f = client.get(f"{BASE}/facets", params={"q": "CBF-1101"}).json()                   # a part number leaves only its own vendor and type
    assert f["vendors"] == [93] and f["types"] == [4]
    both = client.get(f"{BASE}/facets").json()
    assert both["vendors"] == [7, 93] and both["types"] == [3, 4]
    assert client.get(f"{BASE}/facets", params={"vendor_id": 93}).json()["vendors"] == [7, 93]   # a list ignores its own filter
    assert client.get(f"{BASE}/facets", params={"vendor_id": 93}).json()["types"] == [4]
