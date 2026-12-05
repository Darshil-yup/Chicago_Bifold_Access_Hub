# access-hub/test_purchasing_routes.py
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

import purchasing_access as pa
import purchasing_routes
import purchasing_rules as rules
from main import app
from mirror.store import MirrorStore

client = TestClient(app)
BASE = "/api/dashboard/purchasing"
LOOK = {"types": [{"id": 1, "name": "Quote Request", "code": "QR", "owner": "CBF", "folder": "A - Quote Request"},
                  {"id": 3, "name": "Purchase Order", "code": "PO", "owner": "CBF", "folder": "C - Purchase Order"},
                  {"id": 7, "name": "Vendor Invoice", "code": "IN", "owner": "Vendor", "folder": "G - Vendor Invoice"}],
        "vendors": [{"id": 93, "name": "Acme Supply", "contact": "", "email": ""}],
        "jobs": [{"id": 1164, "name": "Stock", "customer": "", "inquiry_no": ""}],
        "billing": [{"id": 1816, "name": "D&M Fabrications, Inc.", "contact": "Sunil, Singnapure"}],
        "shipping": [{"id": 1817, "name": "D&M Fabrications, Inc.", "contact": "Brian"}],
        "employees": [{"id": 36, "name": "Sunil, Singnapure"}], "uoms": [{"id": 3, "name": "EA", "description": "Each"}],
        "freight": [{"id": 1, "name": "EXW", "description": "Ex Works"}], "payment_terms": [{"id": 4, "name": "Net 30", "description": ""}]}
HEAD = {"doc_type_id": 3, "doc_no": "PO260001", "doc_date": "2026-11-22", "project_id": 1164, "billing_id": 1816, "shipping_id": 1817,
        "vendor_id": 93, "status": "Open", "payment_terms_id": 4}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    import mirror.store as ms
    store = MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")
    mem = pa.MemoryBackend()
    pa.set_backend(mem)
    att, ven = tmp_path / "Purchase", tmp_path / "Vendor"
    att.mkdir()
    ven.mkdir()
    monkeypatch.setenv("PURCHASE_DOC_DIR_OVERRIDE", str(att))
    monkeypatch.setenv("VENDOR_DOC_DIR_OVERRIDE", str(ven))
    monkeypatch.setattr(purchasing_routes, "mirror_store", lambda: store)
    monkeypatch.setattr(ms, "mirror_store", lambda: store)
    store.set_meta("purchasing_lookups", LOOK)
    store.set_meta("purchasing_contact_names", {"93": "Acme Supply", "1816": "D&M Fabrications, Inc.", "1817": "D&M Fabrications, Inc."})
    yield store, mem, att, ven
    pa.set_backend(None)


def _make(**kw):
    return client.post(BASE, json={"values": {**HEAD, **kw}})


def _rcv(mem, doc_id):
    row = {k: None for k in rules.KEYS}
    row.update(id=doc_id, doc_type_id=6, doc_no="RCV-20261010222657", date_created=None, date_modified=None, created_by="Sunil",
               modified_by=None)
    mem.docs[doc_id] = row
    return row


def test_create_returns_the_names_and_the_document_is_listed(env):
    r = _make()
    assert r.status_code == 200, r.text
    row = r.json()
    assert (row["id"], row["doc_type"], row["vendor"], row["job"], row["ref_po"], row["lines"], row["read_only"]) == \
        (1, "Purchase Order", "Acme Supply", "Stock", "PO260001", [], False)
    lst = client.get(BASE).json()
    assert lst["total"] == 1 and lst["items"][0]["doc_no"] == "PO260001"
    assert lst["counts"] == [{"doc_type_id": 3, "doc_type": "Purchase Order", "count": 1}]


def test_create_validation_duplicate_number_and_force(env):
    r = client.post(BASE, json={"values": {"doc_no": "PO260009"}})
    assert r.status_code == 422 and {"vendor_id", "project_id", "billing_id"} <= set(r.json()["detail"]["fields"])
    _make()
    r = _make()
    assert r.status_code == 409 and r.json()["detail"]["code"] == "duplicate_doc_number" and r.json()["detail"]["matches"][0]["id"] == 1
    assert client.post(BASE, json={"values": HEAD, "force": True}).status_code == 200


def test_edit_and_conflict(env):
    row = _make().json()
    r = client.put(f"{BASE}/1", json={"values": {"notes": "Rush"}, "expected_modified": row["date_modified"]})
    assert r.status_code == 200 and r.json()["notes"] == "Rush" and r.json()["vendor"] == "Acme Supply"
    r = client.put(f"{BASE}/1", json={"values": {"notes": "Again"}, "expected_modified": row["date_modified"]})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "conflict"


def test_conflict_with_a_stale_access_copy_does_not_roll_the_cache_back(env):
    store, mem, _, _ = env
    row = _make().json()
    newer = store.get_purchase_doc(1)["date_modified"]
    mem.docs[1]["date_modified"] = "2000-01-01T00:00:00"     # ACE serving a copy older than what we just saved
    r = client.put(f"{BASE}/1", json={"values": {"notes": "x"}, "expected_modified": row["date_modified"]})
    assert r.status_code == 409 and store.get_purchase_doc(1)["date_modified"] == newer


def test_lines_save_updates_the_list_total_and_the_card_shows_part_names(env):
    store, mem, _, _ = env
    store.replace_part_cards([{"id": 2, "cbf_part_no": "CBF-1101", "vendor_part_no": "V-9", "part_description": "Lever handle",
                               "part_type_id": 4, "vendor_id": 93}])
    row = _make().json()
    r = client.put(f"{BASE}/1/lines", json={"lines": [{"part_id": 2, "qty": 6, "unit_price": 4.5, "uom_id": 3}],
                                            "expected_modified": row["date_modified"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["doc"]["total"] == 27.0 and body["doc"]["line_count"] == 1
    ln = body["lines"][0]
    assert (ln["cbf_part_no"], ln["part_description"], ln["uom"], ln["ext_price"]) == ("CBF-1101", "Lever handle", "EA", 27.0)
    assert client.get(BASE).json()["items"][0]["total"] == 27.0
    card = client.get(f"{BASE}/1").json()
    assert card["lines"][0]["id"] == ln["id"] and card["date_modified"] == body["doc"]["date_modified"]


def test_line_errors_come_back_per_line(env):
    row = _make().json()
    r = client.put(f"{BASE}/1/lines", json={"lines": [{"size": "x"}], "expected_modified": row["date_modified"]})
    assert r.status_code == 422 and set(r.json()["detail"]["fields"]) == {"lines.0.part_id", "lines.0.qty"}


def test_receiving_records_open_read_only_and_refuse_changes(env):
    store, mem, _, _ = env
    store.replace_purchase_docs([purchasing_routes._enrich(_rcv(mem, 5))])
    assert client.get(BASE).json()["total"] == 0 and client.get(BASE, params={"received": "true"}).json()["total"] == 1
    assert client.get(f"{BASE}/5").json()["read_only"] is True
    r = client.put(f"{BASE}/5", json={"values": {"notes": "x"}, "expected_modified": None})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "read_only"
    assert client.post(f"{BASE}/5/attachments", files={"file": ("a.pdf", b"x", "application/pdf")}).status_code == 409
    assert client.delete(f"{BASE}/5").status_code == 409


def test_delete_guard_delete_and_missing_document(env):
    store, mem, _, _ = env
    row = _make().json()
    doc = client.put(f"{BASE}/1/lines", json={"lines": [{"part_id": 2, "qty": 1}], "expected_modified": row["date_modified"]}).json()["doc"]
    assert client.get(f"{BASE}/1/references").json()["refs"][0]["count"] == 1
    r = client.delete(f"{BASE}/1")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "referenced"
    client.put(f"{BASE}/1/lines", json={"lines": [], "removed": [ln["id"] for ln in mem.lines.values()], "expected_modified": doc["date_modified"]})
    assert client.delete(f"{BASE}/1").json() == {"deleted": 1} and store.get_purchase_doc(1) is None
    _make(doc_no="PO260002")
    mem.docs.clear()
    assert client.put(f"{BASE}/2", json={"values": {"notes": "x"}}).status_code == 404 and store.get_purchase_doc(2) is None


def test_next_number_and_lookups(env):
    from datetime import date
    yy = date.today().strftime("%y")
    _make(doc_no=f"PO{yy}0041")
    assert client.get(f"{BASE}/next-number", params={"type_id": 3}).json() == {"doc_no": f"PO{yy}0042"}
    assert client.get(f"{BASE}/next-number", params={"type_id": 7}).status_code == 422
    lk = client.get(f"{BASE}/lookups").json()
    assert [t["code"] for t in lk["types"]] == ["QR", "PO", "IN"] and lk["jobs"][0]["name"] == "Stock"


def test_attachments_upload_list_download_delete(env):
    store, mem, att, _ = env
    _make()
    r = client.post(f"{BASE}/1/attachments", files={"file": ("quote.pdf", b"hello", "application/pdf")})
    assert r.status_code == 200, r.text
    item = r.json()
    assert item["name"] == "quote.pdf" and item["size"] == 5 and (att / "1 - quote.pdf").read_bytes() == b"hello"
    again = client.post(f"{BASE}/1/attachments", files={"file": ("quote.pdf", b"second", "application/pdf")}).json()
    assert again["name"] == "quote (2).pdf" and (att / "1 - quote (2).pdf").exists()
    assert [i["id"] for i in client.get(f"{BASE}/1/attachments").json()["items"]] == [item["id"], again["id"]]
    dl = client.get(f"{BASE}/1/attachments/{item['id']}/download")
    assert dl.status_code == 200 and dl.content == b"hello"
    assert client.get(f"{BASE}/1").json()["attachments_count"] == 2
    assert client.delete(f"{BASE}/1/attachments/{item['id']}").status_code == 200 and not (att / "1 - quote.pdf").exists()


def test_attachment_rules(env):
    _make()
    assert client.post(f"{BASE}/1/attachments", files={"file": ("bad.exe", b"MZ", "application/octet-stream")}).status_code == 415
    assert client.post(f"{BASE}/1/attachments", files={"file": ("empty.pdf", b"", "application/pdf")}).status_code == 422
    assert client.get(f"{BASE}/1/attachments/99/download").status_code == 404


def test_pdf_is_returned_and_filed_in_the_vendor_folder(env):
    store, mem, _, ven = env
    _make()
    r = client.post(f"{BASE}/1/pdf")
    assert r.status_code == 200 and r.content[:4] == b"%PDF" and r.headers["content-type"] == "application/pdf"
    target = ven / "Acme Supply" / "C - Purchase Order" / "20261122 - PO260001 - Stock.pdf"
    assert target.read_bytes() == r.content and unquote(r.headers["x-saved-to"]) == str(target)


def test_pdf_still_opens_when_the_vendor_folder_cannot_be_written(env, monkeypatch, tmp_path):
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x")
    monkeypatch.setenv("VENDOR_DOC_DIR_OVERRIDE", str(blocker))
    _make()
    r = client.post(f"{BASE}/1/pdf")
    assert r.status_code == 200 and r.content[:4] == b"%PDF" and "x-save-error" in r.headers and "x-saved-to" not in r.headers


def test_pdf_needs_a_vendor(env):
    store, mem, _, _ = env
    _make()
    mem.docs[1]["vendor_id"] = None
    r = client.post(f"{BASE}/1/pdf")
    assert r.status_code == 422 and "vendor_id" in r.json()["detail"]["fields"]


def test_access_down_is_503(env):
    store, mem, _, _ = env
    mem.down = True
    r = _make()
    assert r.status_code == 503 and r.json()["detail"]["code"] == "access_down"


def test_a_not_found_from_the_lines_save_keeps_the_mirror_row(env, monkeypatch):
    store, mem, _, _ = env
    row = _make().json()
    assert store.get_purchase_doc(1) is not None

    def gone(*a, **k):
        raise pa.NotFound(1)
    monkeypatch.setattr(pa, "save_lines", gone)
    r = client.put(f"{BASE}/1/lines", json={"lines": [], "expected_modified": row["date_modified"]})
    assert r.status_code == 404 and store.get_purchase_doc(1) is not None
    mem.docs.clear()
    assert client.put(f"{BASE}/1", json={"values": {"notes": "x"}}).status_code == 404 and store.get_purchase_doc(1) is None   # header paths still drop it


def test_lines_endpoint_takes_removed_ids(env):
    row = _make().json()
    doc = client.put(f"{BASE}/1/lines", json={"lines": [{"part_id": 2, "qty": 1}, {"part_id": 3, "qty": 1}],
                                              "expected_modified": row["date_modified"]}).json()
    a, b = doc["lines"]
    out = client.put(f"{BASE}/1/lines", json={"lines": [{"id": b["id"]}], "removed": [a["id"]],
                                              "expected_modified": doc["doc"]["date_modified"]}).json()
    assert [ln["id"] for ln in out["lines"]] == [b["id"]]


def test_deleting_an_attachment_survives_a_locked_file(env, monkeypatch):
    from pathlib import Path
    _make()
    item = client.post(f"{BASE}/1/attachments", files={"file": ("quote.pdf", b"hello", "application/pdf")}).json()

    def locked(self, *a, **k):
        raise PermissionError("in use")
    monkeypatch.setattr(Path, "unlink", locked)
    r = client.delete(f"{BASE}/1/attachments/{item['id']}")
    assert r.status_code == 200 and client.get(f"{BASE}/1/attachments").json()["items"] == []


def test_pdf_refuses_an_unreachable_vendor_folder(env, monkeypatch, tmp_path):
    monkeypatch.setenv("VENDOR_DOC_DIR_OVERRIDE", str(tmp_path / "no" / "such" / "root"))
    _make()
    r = client.post(f"{BASE}/1/pdf")
    assert r.status_code == 503 and r.json()["detail"]["code"] == "folder_unreachable"


def test_list_takes_the_field_searches_and_carries_the_ref_text(env):
    _make(ref_doc1_type_id=1, ref_doc1_no="21523")
    _make(doc_type_id=7, doc_no="1036717", vendor_id=93, notes="Hold")
    r = client.get(BASE, params={"number": "1036"}).json()
    assert [i["doc_no"] for i in r["items"]] == ["1036717"] and r["counts"] == [{"doc_type_id": 7, "doc_type": "Vendor Invoice", "count": 1}]
    assert [i["doc_no"] for i in client.get(BASE, params={"notes": "hold", "vendor_q": "acme", "job_q": "stock"}).json()["items"]] == ["1036717"]
    assert client.get(BASE, params={"vendor_q": "nobody"}).json()["total"] == 0
    assert client.get(BASE, params={"ref": "QR 21523"}).json()["total"] == 0   # the search sees the stored numbers, not the type code
    got = {i["doc_no"]: i["ref_text"] for i in client.get(BASE).json()["items"]}
    assert got["PO260001"] == "PO260001 QR 21523"


def test_order_chain_from_a_document_and_from_a_typed_number(env):
    store, mem, *_ = env
    po = _make(doc_no="PO250142", ref_po="PO250142").json()
    inv = _make(doc_type_id=7, doc_no="CD1", ref_po="250142").json()
    _make(doc_type_id=7, doc_no="Z9", ref_po="260070")                      # another order
    j = client.get(f"{BASE}/{inv['id']}/chain").json()
    assert j["key"] == "250142" and j["current_id"] == inv["id"] and j["count"] == 2
    assert [s["code"] for s in j["stages"] if s["docs"]] == ["PO", "IN"]
    assert "no packing list" in " ".join(j["notes"])
    k = client.get(f"{BASE}/chain", params={"po": "po 250142"}).json()
    assert k["count"] == 2 and k["key"] == "250142"
    assert client.get(f"{BASE}/chain", params={"po": ""}).status_code == 422
    assert client.get(f"{BASE}/9999/chain").status_code == 404


def test_needs_attention_counts_filter_and_follow_uploads(env):
    store, mem, *_ = env
    store.set_meta("purchase_attach_counts", {})
    _make(doc_no="PO250142", ref_po="PO250142")                                         # order 1: received, not invoiced
    pl = _make(doc_type_id=6, doc_no="181457", ref_po="250142").json()["id"]
    inv = _make(doc_type_id=7, doc_no="Z9", ref_po="260070").json()["id"]               # order 2: open invoice, no packing list
    items = {i["code"]: i for i in client.get(f"{BASE}/attention").json()["items"]}
    assert [i["count"] for i in items.values()] == [1, 1, 1, 0, 2]                      # open invoices, uninvoiced, no packing list, open PO, no attachment
    assert all(i["ready"] for i in items.values())
    r = client.get(BASE, params={"attention": "uninvoiced"}).json()
    assert r["total"] == 1 and r["items"][0]["id"] == pl and r["counts"][0]["doc_type_id"] == 6
    assert client.get(BASE, params={"attention": "no_attachment", "q": "z9"}).json()["total"] == 1
    assert client.get(BASE, params={"attention": "nope"}).status_code == 400
    assert client.get(f"{BASE}/export", params={"attention": "open_invoices", "format": "csv"}).text.count("Z9") == 1
    up = client.post(f"{BASE}/{pl}/attachments", files={"file": ("slip.pdf", b"%PDF-1.4 x", "application/pdf")})
    assert up.status_code == 200, up.text
    assert client.get(BASE, params={"attention": "no_attachment"}).json()["total"] == 1     # the packing list left the list
    fid = client.get(f"{BASE}/{pl}/attachments").json()["items"][0]["id"]
    assert client.delete(f"{BASE}/{pl}/attachments/{fid}").status_code == 200
    assert client.get(BASE, params={"attention": "no_attachment"}).json()["total"] == 2     # and came back
    assert inv


def test_no_attachment_waits_until_the_counts_are_read(env):
    store, *_ = env
    _make(doc_type_id=7, doc_no="Z9", ref_po="1")
    items = {i["code"]: i for i in client.get(f"{BASE}/attention").json()["items"]}
    assert items["no_attachment"]["ready"] is False and items["no_attachment"]["count"] == 0


def test_item_list_follows_saves_header_edits_and_deletes(env):
    store, mem, *_ = env
    store.replace_part_cards([{"id": 2, "cbf_part_no": "CBF-1101", "vendor_part_no": "V-9", "part_description": "Lever handle", "part_type_id": 4, "vendor_id": 93},
                              {"id": 3, "cbf_part_no": "CBF-1102", "vendor_part_no": "V-10", "part_description": "Cover plate", "part_type_id": 4, "vendor_id": 93}])
    row = _make(doc_type_id=7, doc_no="CD1").json()
    client.put(f"{BASE}/{row['id']}/lines", json={"lines": [{"part_id": 2, "qty": 6, "unit_price": 4.5, "uom_id": 3}, {"part_id": 3, "size": "free text", "qty": 1, "unit_price": 10}],
                                                  "expected_modified": row["date_modified"]})
    j = client.get(f"{BASE}/items").json()
    assert j["total"] == 2 and j["sum"] == 37.0 and [c["count"] for c in j["counts"]] == [2]
    first = next(i for i in j["items"] if i["part_id"] == 2)
    assert (first["cbf_part_no"], first["part_description"], first["uom"], first["ext_price"], first["doc_no"], first["vendor"], first["doc_code"]) == \
        ("CBF-1101", "Lever handle", "EA", 27.0, "CD1", "Acme Supply", "IN")
    assert client.get(f"{BASE}/items", params={"part_q": "lever"}).json()["total"] == 1
    assert client.get(f"{BASE}/items", params={"q": "free"}).json()["total"] == 1
    assert client.get(f"{BASE}/items", params={"doc_type_id": 3}).json()["total"] == 0
    assert client.get(f"{BASE}/items", params={"sort": "ext", "desc": "false"}).json()["items"][0]["ext_price"] == 10.0
    assert client.put(f"{BASE}/{row['id']}", json={"values": {"doc_no": "CD2"}, "expected_modified": client.get(f"{BASE}/{row['id']}").json()["date_modified"]}).status_code == 200
    assert client.get(f"{BASE}/items", params={"number": "cd2"}).json()["total"] == 2          # the lines took the new document number
    csv = client.get(f"{BASE}/items/export", params={"format": "csv"}).text
    assert "Lever handle" in csv and "CBF-1101" in csv
    doc = client.get(f"{BASE}/{row['id']}").json()
    client.put(f"{BASE}/{row['id']}/lines", json={"lines": [], "removed": [ln["id"] for ln in doc["lines"]], "expected_modified": doc["date_modified"]})
    assert client.get(f"{BASE}/items").json()["total"] == 0                                    # removing the lines empties the list
    assert client.delete(f"{BASE}/{row['id']}").status_code == 200


def test_item_list_hides_received_goods_unless_asked(env):
    store, mem, *_ = env
    _rcv(mem, 9)
    store.upsert_purchase_doc({"id": 9, "doc_type_id": 6, "doc_code": "PL", "doc_no": "RCV-1", "status": "Close", "received": True, "vendor": "", "job": ""})
    store.replace_items_for_doc(9, [{"id": 90, "doc_id": 9, "doc_no": "RCV-1", "received": True, "qty": 1, "unit_price": 0, "ext_price": 0}])
    assert client.get(f"{BASE}/items").json()["total"] == 0
    assert client.get(f"{BASE}/items", params={"received": "true"}).json()["total"] == 1


def _vendor(store, **kw):
    store.upsert_contact({"id": 93, "company": "Acme Supply", "first_name": "Ann", "last_name": "Lee", "email": "ann@acme.test",
                          "business_phone": "555-0100", "active": True, **kw})


def _draft(doc=1, **body):
    import email
    from email import policy
    r = client.post(f"{BASE}/{doc}/outlook-draft", json=body or None)
    return r, (email.message_from_bytes(r.content, policy=policy.default) if r.status_code == 200 else None)


def test_outlook_draft_is_an_unsent_eml_with_the_pdf_attached(env):
    store, *_ = env
    _make()
    _vendor(store)
    r, m = _draft()
    assert r.status_code == 200 and r.headers["content-type"].startswith("message/rfc822") and r.headers["content-disposition"].endswith('.eml"')
    assert m["To"] == "ann@acme.test" and m["X-Unsent"] == "1" and m["Subject"] == "Purchase Order PO260001 - Acme Supply"
    pdf = next(m.iter_attachments())
    assert pdf.get_filename() == "20261122 - PO260001 - Stock.pdf" and pdf.get_content()[:4] == b"%PDF"


def test_outlook_draft_is_kept_in_the_mail_folder_and_overwritten(env):
    store, _mem, _att, ven = env
    _make()
    _vendor(store)
    r, _ = _draft()
    saved = ven / "Mail" / "20261122 - PO260001 - Stock.eml"        # the Mail folder is created on the first draft
    assert saved.read_bytes() == r.content and "X-Saved-To" in r.headers
    _draft(subject="second")
    assert [p.name for p in (ven / "Mail").iterdir()] == [saved.name] and b"second" in saved.read_bytes()


def test_outlook_draft_still_downloads_when_the_mail_folder_cannot_be_written(env):
    store, _mem, _att, ven = env
    _make()
    _vendor(store)
    (ven / "Mail").write_text("a file, not a folder")
    r, m = _draft()
    assert r.status_code == 200 and m["X-Unsent"] == "1" and "X-Save-Error" in r.headers


def test_outlook_draft_uses_the_edited_subject_and_message(env):
    store, *_ = env
    _make()
    _vendor(store)
    r, m = _draft(subject="PO260001 - rush", body="Call me.")
    assert m["Subject"] == "PO260001 - rush" and "Call me." in m.get_body(("plain",)).get_content()
    assert client.post(f"{BASE}/1/outlook-draft", json={"subject": "x" * 201}).status_code == 422


@pytest.mark.parametrize("email", ["", "nope"])
def test_outlook_draft_refuses_a_contact_without_a_valid_email(env, email):
    store, *_ = env
    _make()
    _vendor(store, email=email)
    r = client.post(f"{BASE}/1/outlook-draft")
    assert r.status_code == 422 and r.json()["detail"]["code"] == "no_email"


def test_outlook_draft_download_name_survives_characters_outside_latin_1(env):
    store, *_ = env
    _make(doc_no="PO26Ł01")
    _vendor(store)
    r = client.post(f"{BASE}/1/outlook-draft")
    assert r.status_code == 200 and r.headers["content-disposition"].endswith(' - Stock.eml"') and "PO26_01" in r.headers["content-disposition"]
