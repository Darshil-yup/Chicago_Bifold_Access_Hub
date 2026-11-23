# access-hub/test_purchasing_export.py
from test_purchasing_routes import BASE, _make, client, env  # noqa: F401  (env is the shared fixture)


def test_export_formats_follow_the_filters(env):  # noqa: F811
    _make()
    _make(doc_type_id=7, doc_no="1036717")
    r = client.get(f"{BASE}/export", params={"format": "csv", "doc_type_id": 7})
    assert r.status_code == 200 and "1036717" in r.text and "PO260001" not in r.text and "Vendor" in r.text and "2026-11-22" in r.text
    assert client.get(f"{BASE}/export", params={"format": "xlsx"}).content[:2] == b"PK"
    assert client.get(f"{BASE}/export", params={"format": "pdf"}).content[:4] == b"%PDF"
    assert client.get(f"{BASE}/export", params={"format": "doc"}).status_code == 400


def test_export_and_picker_are_not_taken_for_a_document_id(env):  # noqa: F811
    assert client.get(f"{BASE}/export").status_code == 200 and client.get(f"{BASE}/parts").status_code == 200


def test_part_picker_prefers_the_vendor_and_falls_back_to_every_vendor(env):  # noqa: F811
    store = env[0]
    store.replace_part_cards([
        {"id": 2, "cbf_part_no": "CBF-1101", "vendor_part_no": "V-9", "part_description": "Lever handle", "vendor_id": 93,
         "vendor": "Acme Supply", "price_uom_id": 3, "price_uom": "EA", "purchase_price": 4.5, "part_type_id": 4, "discontinued": False},
        {"id": 3, "cbf_part_no": "GLS-3001", "part_description": "Clear glass", "vendor_id": 7, "vendor": "Zed", "part_type_id": 3, "discontinued": False},
        {"id": 4, "cbf_part_no": "CBF-1102", "part_description": "Old handle", "vendor_id": 93, "discontinued": True, "part_type_id": 4}])
    r = client.get(f"{BASE}/parts", params={"q": "handle", "vendor_id": 93}).json()
    assert r["vendor_match"] is True and [p["id"] for p in r["items"]] == [2]
    p = r["items"][0]
    assert (p["price_uom_id"], p["price_uom"], p["purchase_price"], p["vendor_part_no"]) == (3, "EA", 4.5, "V-9")
    r = client.get(f"{BASE}/parts", params={"q": "glass", "vendor_id": 93}).json()
    assert r["vendor_match"] is False and [p["id"] for p in r["items"]] == [3]


def test_export_honours_the_field_searches_and_has_the_ref_column(env):  # noqa: F811
    _make(ref_doc1_type_id=1, ref_doc1_no="21523")
    _make(doc_type_id=7, doc_no="1036717")
    r = client.get(f"{BASE}/export", params={"format": "csv", "notes": "", "number": "1036"})
    assert "1036717" in r.text and "PO260001" not in r.text
    r = client.get(f"{BASE}/export", params={"format": "csv", "ref": "21523"})
    assert "Ref." in r.text and "PO260001 QR 21523" in r.text and "1036717" not in r.text
