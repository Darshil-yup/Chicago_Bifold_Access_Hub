# access-hub/test_invoice_routes.py
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

import invoice_access as ia
import invoice_routes
from main import app
from mirror.store import MirrorStore

client = TestClient(app)
BASE = "/api/dashboard/invoices"
LOOK = {"jobs": [{"id": 7, "name": "Cuba City School", "customer": "Epic Glass", "customer_id": 70, "inquiry_no": "2026-0715-04"},
                 {"id": 8, "name": "Parts", "customer": "Thomas Door", "customer_id": 71, "inquiry_no": "2026-1126-02"}],
        "contacts": [{"id": 70, "name": "Epic Glass", "contact": "Karl, Phillips", "place": "Kieler, WI"},
                     {"id": 71, "name": "Thomas Door", "contact": "Brian, Bolyard", "place": "Columbus, OH"}],
        "tax_statuses": [{"id": 1, "name": "Non Excempt"}, {"id": 2, "name": "Illinois Tax Excempt"}]}
HEAD = {"inquiry_id": 8, "invoice_type": "Final", "invoice_no": "50720", "invoice_date": "2026-11-16", "bill_to_id": 71, "freight_cost": 24,
        "freight_markup": 0, "project_line1": "Parts"}
THOMAS = [{"qty": 2, "description": "Bifold Lever Handle in C2 Finish", "unit_price": 29.58},
          {"qty": 2, "description": "Bifold Twinbolt Lock Mechanism", "unit_price": 47.94}]


@pytest.fixture()
def env(tmp_path, monkeypatch):
    import mirror.store as ms
    store = MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")
    mem = ia.MemoryBackend()
    ia.set_backend(mem)
    inv = tmp_path / "Invoice"
    inv.mkdir()
    monkeypatch.setenv("INVOICE_DOC_DIR_OVERRIDE", str(inv))
    monkeypatch.setattr(invoice_routes, "mirror_store", lambda: store)
    monkeypatch.setattr(ms, "mirror_store", lambda: store)
    store.set_meta("invoice_lookups", LOOK)
    store.set_meta("invoice_settings", {})
    store.replace_contacts([{"id": 71, "company": "Thomas Door", "first_name": "Brian", "last_name": "Bolyard", "address_1": "4196 Indianola Avenue",
                             "city": "Columbus", "state": "OH", "zip": "43214", "tax_status": "2"}])
    yield store, mem, inv
    ia.set_backend(None)


def _make(lines=THOMAS, **kw):
    return client.post(BASE, json={"values": {**HEAD, **kw}, "lines": lines})


def test_create_returns_names_totals_and_the_tax_notice_and_the_invoice_is_listed(env):
    r = _make()
    assert r.status_code == 200, r.text
    c = r.json()
    assert (c["id"], c["customer"], c["job"], c["job_no"], c["total_due"], c["balance"], c["locked"]) == \
        (1, "Thomas Door", "Parts", "2026-1126-02", 179.04, 179.04, False)
    assert c["totals"]["before_tax"] == 179.04 and [ln["amount"] for ln in c["lines"]] == [59.16, 95.88]
    assert c["tax_notice"] == "Tax exempt: Illinois Tax Excempt"
    lst = client.get(BASE).json()
    assert lst["total"] == 1 and lst["items"][0]["invoice_no"] == "50720" and lst["missing"] == []
    assert lst["counts"] == [{"invoice_type": "Deposit", "count": 0}, {"invoice_type": "Final", "count": 1}, {"invoice_type": "Invoice", "count": 0},
                            {"invoice_type": "Quote", "count": 0}]


def test_validation_and_duplicate_number(env):
    r = client.post(BASE, json={"values": {"invoice_no": "1"}, "lines": [{"qty": 1}]})
    assert r.status_code == 422 and {"inquiry_id", "bill_to_id", "lines.0.description"} <= set(r.json()["detail"]["fields"])
    _make()
    r = _make()
    assert r.status_code == 409 and r.json()["detail"]["code"] == "duplicate_invoice_number" and r.json()["detail"]["matches"][0]["id"] == 1
    assert client.post(BASE, json={"values": HEAD, "force": True}).status_code == 422      # no override: a duplicate is refused


def test_save_header_and_lines_with_removed_ids_and_conflict(env):
    c = _make().json()
    a, b = c["lines"]
    r = client.put(f"{BASE}/1", json={"values": {"tax_amount": 10}, "lines": [{"id": b["id"], "qty": 1}, {"description": "Extra", "unit_price": 5}],
                                      "removed": [a["id"]], "expected_modified": c["date_modified"]})
    assert r.status_code == 200, r.text
    s = r.json()
    assert [ln["id"] for ln in s["lines"]][0] == b["id"] and (s["subtotal"], s["total_due"]) == (52.94, 86.94)
    assert client.get(BASE).json()["items"][0]["total_due"] == 86.94
    r = client.put(f"{BASE}/1", json={"values": {"notes": "x"}, "expected_modified": c["date_modified"]})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "conflict"


def test_conflict_with_a_stale_access_copy_does_not_roll_the_cache_back(env):
    store, mem, _ = env
    c = _make().json()
    newer = store.get_invoice(1)["date_modified"]
    mem.invoices[1]["date_modified"] = "2000-01-01T00:00:00"     # ACE serving a copy older than what we just saved
    r = client.put(f"{BASE}/1", json={"values": {"notes": "x"}, "expected_modified": c["date_modified"]})
    assert r.status_code == 409 and store.get_invoice(1)["date_modified"] == newer


def test_paid_invoice_is_locked_and_the_card_says_so(env):
    c = _make().json()
    c = client.put(f"{BASE}/1", json={"values": {"status": "Paid Partial"}, "expected_modified": c["date_modified"]}).json()
    assert c["locked"] is True and client.get(f"{BASE}/1").json()["locked"] is True
    r = client.put(f"{BASE}/1", json={"values": {"tax_amount": 3}, "expected_modified": c["date_modified"]})
    assert r.status_code == 422 and "status" in r.json()["detail"]["fields"]
    assert client.delete(f"{BASE}/1").status_code == 422


def test_payments_balance_and_delete_rules(env):
    store, mem, _ = env
    _make()
    r = client.post(f"{BASE}/payments", json={"values": {"inquiry_id": 8, "invoice_id": 1, "pay_date": "2026-11-20", "amount": 100,
                                                         "reference": "check 1001"}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["payment"]["reference"] == "check 1001" and body["balance"] == {"invoiced": 179.04, "received": 100.0, "outstanding": 79.04}
    assert store.get_invoice(1)["balance"] == 79.04 and client.get(BASE).json()["items"][0]["balance"] == 79.04
    assert client.get(f"{BASE}/1/references").json()["refs"][0]["count"] == 1
    assert client.get(f"{BASE}/1").json()["status"] == "Paid Partial"           # a payment moves the invoice by itself
    assert client.delete(f"{BASE}/1").status_code == 422                          # and a paid invoice cannot be deleted
    pid = body["payment"]["id"]
    out = client.delete(f"{BASE}/payments/{pid}").json()
    assert out["deleted"] == pid and out["balance"]["outstanding"] == 179.04
    assert client.get(f"{BASE}/1").json()["status"] == "Pending"                  # taking the payment away puts it back
    assert client.get(f"{BASE}/jobs/8/payments").json()["items"] == []
    assert client.delete(f"{BASE}/1").json() == {"deleted": 1} and store.get_invoice(1) is None
    assert client.post(f"{BASE}/payments", json={"values": {"inquiry_id": 8}}).status_code == 422
    assert client.delete(f"{BASE}/payments/999").status_code == 404


def test_next_number_follows_the_setting(env):
    store, _, _ = env
    _make(invoice_no="50714")
    assert client.get(f"{BASE}/next-number").json() == {"invoice_no": "50715"}
    store.set_meta("invoice_settings", {"invoice_suggest_number": "off"})
    assert client.get(f"{BASE}/next-number").json() == {"invoice_no": ""}
    lk = client.get(f"{BASE}/lookups").json()
    assert lk["settings"] == {"cc_percent": 3.4, "cc_fixed": 0.3, "freight_markup": 15.0, "suggest_number": False,
                              "deposit_percent": 50.0, "default_ship_via": "Will-Call"} and lk["jobs"][0]["id"] == 7


def test_card_invoice_uses_the_settings_rate(env):
    store, _, _ = env
    store.set_meta("invoice_settings", {"invoice_cc_percent": "3.5", "invoice_cc_fixed": "0"})
    c = _make(invoice_type="Final", used_payment_method="Credit Card").json()
    assert (c["cc_percent"], c["cc_fixed"], c["cc_charge"], c["total_due"]) == (3.5, 0.0, 6.5, 185.54)    # 179.04 / 0.965, rounded up


def test_pdf_is_returned_and_filed_in_the_customer_folder(env):
    _, _, inv = env
    _make()
    r = client.post(f"{BASE}/1/pdf")
    assert r.status_code == 200 and r.content[:4] == b"%PDF" and r.headers["content-type"] == "application/pdf"
    target = inv / "Thomas Door" / "20261116 - 50720 - Parts.pdf"
    assert target.read_bytes() == r.content and unquote(r.headers["x-saved-to"]) == str(target)


def test_pdf_still_opens_when_the_folder_cannot_be_written_and_refuses_an_unreachable_root(env, monkeypatch, tmp_path):
    _make()
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x")
    monkeypatch.setenv("INVOICE_DOC_DIR_OVERRIDE", str(blocker))
    r = client.post(f"{BASE}/1/pdf")
    assert r.status_code == 200 and r.content[:4] == b"%PDF" and "x-save-error" in r.headers and "x-saved-to" not in r.headers
    monkeypatch.setenv("INVOICE_DOC_DIR_OVERRIDE", str(tmp_path / "no" / "such" / "root"))
    r = client.post(f"{BASE}/1/pdf")
    assert r.status_code == 503 and r.json()["detail"]["code"] == "folder_unreachable"


def test_pdf_needs_a_customer(env):
    store, mem, _ = env
    _make()
    mem.invoices[1]["bill_to_id"] = None
    store.remove_invoice(1)
    r = client.post(f"{BASE}/1/pdf")
    assert r.status_code == 422 and "bill_to_id" in r.json()["detail"]["fields"]


def test_missing_tables_access_down_and_missing_invoice(env):
    store, mem, _ = env
    mem.missing = ["T_Invoices"]
    r = _make()
    assert r.status_code == 503 and r.json()["detail"]["code"] == "tables_missing" and "add_invoice_tables_to_access" in r.json()["detail"]["message"]
    mem.missing = []
    mem.down = True
    assert _make().json()["detail"]["code"] == "access_down"
    mem.down = False
    _make()
    mem.invoices.clear()
    assert client.put(f"{BASE}/1", json={"values": {"notes": "x"}}).status_code == 404 and store.get_invoice(1) is not None   # save keeps the row
    assert client.delete(f"{BASE}/1").status_code == 404 and store.get_invoice(1) is None                                 # a header read drops it


def test_the_card_of_a_paid_invoice_shows_the_stored_amounts(env, monkeypatch):
    import invoice_rules as rules
    c = _make(tax_amount=5).json()
    r = client.put(f"{BASE}/{c['id']}", json={"values": {"status": "Paid Partial"}, "expected_modified": c["date_modified"]})
    assert r.status_code == 200, r.text
    stored = r.json()["total_due"]
    monkeypatch.setattr(rules, "tax_amount", lambda values, sub=None: rules.money(999))
    got = client.get(f"{BASE}/{c['id']}").json()
    assert got["totals"]["total_due"] == stored == got["total_due"]


def test_a_stale_read_after_a_save_never_removes_the_mirror_row(env):
    store, mem, _ = env
    c = _make().json()
    del mem.invoices[c["id"]]                                  # Access momentarily hides the row (ACE read cache)
    for call in (lambda: client.post(f"{BASE}/{c['id']}/pdf"), lambda: client.get(f"{BASE}/{c['id']}/references"),
                 lambda: client.get(f"{BASE}/drafts/final", params={"from_id": c["id"]})):
        assert call().status_code == 404
        assert store.get_invoice(c["id"]) is not None


def test_quote_and_packing_slip_are_filed_beside_the_invoice_and_never_replace_it(env):
    _, _, inv = env
    _make()
    first = client.post(f"{BASE}/1/pdf")
    q = client.post(f"{BASE}/1/pdf?kind=quote")
    k = client.post(f"{BASE}/1/pdf?kind=packing")
    assert q.status_code == 200 and k.status_code == 200 and q.content[:4] == b"%PDF" and k.content[:4] == b"%PDF"
    folder = inv / "Thomas Door"
    assert (folder / "20261116 - 50720 - Parts - Quote.pdf").read_bytes() == q.content
    assert (folder / "20261116 - 50720 - Parts - Packing Slip.pdf").read_bytes() == k.content
    assert (folder / "20261116 - 50720 - Parts.pdf").read_bytes() == first.content
    assert client.post(f"{BASE}/1/pdf?kind=receipt").status_code == 422


def test_install_cover_and_crate_labels_are_filed_beside_the_invoice(env):
    _, _, inv = env
    _make()
    c = client.post(f"{BASE}/1/pdf?kind=cover")
    assert c.status_code == 200 and c.content[:4] == b"%PDF"
    assert (inv / "Thomas Door" / "20261116 - 50720 - Parts - Install Cover.pdf").read_bytes() == c.content
    no_count = client.post(f"{BASE}/1/pdf?kind=labels")
    assert no_count.status_code == 422 and "crates" in str(no_count.json())
    assert client.post(f"{BASE}/1/pdf?kind=labels&crates=0").status_code == 422
    assert client.post(f"{BASE}/1/pdf?kind=labels&crates=31").status_code == 422
    k = client.post(f"{BASE}/1/pdf?kind=labels&crates=2")
    assert k.status_code == 200 and (inv / "Thomas Door" / "20261116 - 50720 - Parts - Crate Labels.pdf").read_bytes() == k.content


def test_install_cover_order_date_is_the_jobs_first_payment(env):
    import io
    import pypdf
    _make()
    for day, amount in (("2026-11-20", 50), ("2026-11-09", 100)):
        assert client.post(f"{BASE}/payments", json={"values": {"inquiry_id": 8, "invoice_id": 1, "pay_date": day, "amount": amount,
                                                                 "reference": "chk"}}).status_code == 200
    data = client.post(f"{BASE}/1/pdf?kind=cover").content
    text = " ".join(" ".join(pg.extract_text().split()) for pg in pypdf.PdfReader(io.BytesIO(data)).pages)
    assert "ORDER DATE: 11-09-2026" in text


def test_the_lines_report_has_one_row_per_line_and_asks_for_narrower_filters_when_too_big(env, monkeypatch):
    _make()
    _make(invoice_no="50721", lines=[{"qty": 1, "description": "Sweep 36", "unit_price": 25}])
    r = client.get(f"{BASE}/export-lines", params={"format": "csv"})
    assert r.status_code == 200
    rows = r.text.strip().splitlines()
    assert len(rows) == 1 + 3 and "Bifold Lever Handle in C2 Finish" in r.text and "Sweep 36" in r.text and "Unit price" in rows[0]
    assert len(client.get(f"{BASE}/export-lines", params={"format": "csv", "q": "50721"}).text.strip().splitlines()) == 2
    monkeypatch.setattr(invoice_routes, "MAX_LINE_REPORT_INVOICES", 1)
    big = client.get(f"{BASE}/export-lines")
    assert big.status_code == 400 and "narrow the filters" in big.json()["detail"]["message"]


def test_the_payment_log_has_the_workbook_columns_open_days_and_what_was_paid(env, monkeypatch):
    from datetime import date
    monkeypatch.setattr(invoice_routes, "_today", lambda: date(2026, 11, 30))
    dep = _make(invoice_no="50714", invoice_type="Deposit", inquiry_id=7, invoice_date="2026-11-02", qb_invoice_no="11559",
                shipping_company="FedEx Freight", ship_date="2026-11-20", bol_no="B1").json()
    client.post(f"{BASE}/payments", json={"values": {"inquiry_id": 7, "invoice_id": dep["id"], "pay_date": "2026-11-05", "amount": 100, "method": "ACH"}})
    _make(invoice_no="50715", inquiry_id=7, invoice_date="2026-11-20")
    _make(invoice_no="50716", invoice_type="Quote", inquiry_id=7)
    r = client.get(f"{BASE}/export-payment-log", params={"format": "csv"})
    assert r.status_code == 200
    rows = r.text.strip().splitlines()
    assert rows[0].startswith("Project #,Customer,Job,Invoice type,Invoice amount,Customer invoice no.") and len(rows) == 3      # the quote is not in the log
    first = next(x for x in rows if "50714" in x)
    assert ",100.0," in first and "99999" not in first      # an exact sum, no 0.1 + 0.2 noise
    assert "11559" in first and "ACH" in first and "2026-11-05" in first and "FedEx Freight" in first and "B1" in first and ",CLOSED," in first.replace(" ", "")      # 100 paid on a 77.52 deposit: paid in full by itself
    assert "28" in next(x for x in rows if "50715" in x) or ",10," in next(x for x in rows if "50715" in x)


def test_the_pdf_locks_the_invoice_a_payment_must_name_its_invoice_and_the_log_counts_an_old_untied_payment(env, monkeypatch):
    from datetime import date
    monkeypatch.setattr(invoice_routes, "_today", lambda: date(2026, 12, 16))
    c = _make(invoice_no="50730", inquiry_id=7).json()
    assert c["locked"] is False
    assert client.post(f"{BASE}/{c['id']}/pdf").status_code == 200
    got = client.get(f"{BASE}/{c['id']}").json()
    assert got["locked"] is True and got["issued_on"].startswith("2026-12-16") and got["status"] == "Pending"
    r = client.put(f"{BASE}/{c['id']}", json={"values": {"freight_cost": 5}, "expected_modified": got["date_modified"]})
    assert r.status_code == 422 and "Reopen" in r.json()["detail"]["fields"]["status"]
    assert client.put(f"{BASE}/{c['id']}", json={"values": {"issued_on": ""}, "expected_modified": got["date_modified"]}).json()["locked"] is False
    bad = client.post(f"{BASE}/payments", json={"values": {"inquiry_id": 7, "pay_date": "2026-12-01", "amount": 10}})
    assert bad.status_code == 422 and "invoice_id" in bad.json()["detail"]["fields"]
    env[1].add_payment({"inquiry_id": 7, "pay_date": "2026-12-01", "amount": 10, "method": "Check"}, "x")        # saved before the invoice was required
    log = client.get(f"{BASE}/export-payment-log", params={"format": "csv"}).text
    assert "Check" in log and "2026-12-01" in log


def test_the_status_follows_the_payments_and_a_void_invoice_stays_void(env):
    a = _make(invoice_no="50760", inquiry_id=7).json()
    due = a["total_due"]
    pay = lambda amt: client.post(f"{BASE}/payments", json={"values": {"inquiry_id": 7, "invoice_id": a["id"], "pay_date": "2026-12-01", "amount": amt}}).json()["payment"]["id"]
    status = lambda: client.get(f"{BASE}/{a['id']}").json()["status"]
    p1 = pay(10)
    assert status() == "Paid Partial"
    p2 = pay(round(due - 10, 2))
    assert status() == "Paid in Full"
    client.delete(f"{BASE}/payments/{p2}")
    assert status() == "Paid Partial"
    client.delete(f"{BASE}/payments/{p1}")
    assert status() == "Pending"
    v = _make(invoice_no="50761", inquiry_id=7).json()
    got = client.get(f"{BASE}/{v['id']}").json()
    client.put(f"{BASE}/{v['id']}", json={"values": {"status": "Void"}, "expected_modified": got["date_modified"]})
    client.post(f"{BASE}/payments", json={"values": {"inquiry_id": 7, "invoice_id": v["id"], "pay_date": "2026-12-01", "amount": 5}})
    assert client.get(f"{BASE}/{v['id']}").json()["status"] == "Void"


def test_the_payment_log_adds_payments_exactly(env, monkeypatch):
    c = _make(invoice_no="50770", inquiry_id=7).json()
    for amt in (0.1, 0.2):
        client.post(f"{BASE}/payments", json={"values": {"inquiry_id": 7, "invoice_id": c["id"], "pay_date": "2026-12-01", "amount": amt}})
    row = next(x for x in client.get(f"{BASE}/export-payment-log", params={"format": "csv"}).text.splitlines() if "50770" in x)
    assert ",0.3," in row and "0.30000000000000004" not in row


def test_a_bill_already_paid_by_earlier_payments_is_paid_in_full_and_a_printed_quote_stays_open(env, monkeypatch):
    from datetime import date
    monkeypatch.setattr(invoice_routes, "_today", lambda: date(2026, 12, 16))
    c = _make(lines=[{"qty": 1, "description": "Balance", "unit_price": 100}], invoice_no="50780", inquiry_id=7, invoice_type="Final", previous_payments=179.04).json()
    assert c["total_due"] <= 0 and c["status"] == "Paid in Full"
    open_ = _make(invoice_no="50781", inquiry_id=7).json()
    assert open_["status"] == "Pending"                                                  # an invoice that still owes money is not touched
    q = _make(invoice_no="50782", inquiry_id=7, invoice_type="Quote").json()
    assert client.post(f"{BASE}/{q['id']}/pdf").status_code == 200
    assert client.get(f"{BASE}/{q['id']}").json()["locked"] is False                       # a quote can still be revised after it is printed


def test_a_payment_is_kept_and_the_screen_told_when_the_status_could_not_be_moved(env, monkeypatch):
    a = _make(invoice_no="50790", inquiry_id=7).json()
    real = invoice_routes.ia.save_invoice
    monkeypatch.setattr(invoice_routes.ia, "save_invoice", lambda *a_, **k: (_ for _ in ()).throw(RuntimeError("Access busy")))
    r = client.post(f"{BASE}/payments", json={"values": {"inquiry_id": 7, "invoice_id": a["id"], "pay_date": "2026-12-01", "amount": 10}})
    assert r.status_code == 200 and r.json()["status_updated"] is False and r.json()["balance"]["received"] == 10      # the payment stands
    monkeypatch.setattr(invoice_routes.ia, "save_invoice", real)
    ok = client.post(f"{BASE}/payments", json={"values": {"inquiry_id": 7, "invoice_id": a["id"], "pay_date": "2026-12-01", "amount": 1}})
    assert ok.json()["status_updated"] is True and client.get(f"{BASE}/{a['id']}").json()["status"] == "Paid Partial"


def test_the_owner_can_change_a_paid_invoice_as_a_new_revision(env):
    c = _make(invoice_no="50740", inquiry_id=7).json()
    client.post(f"{BASE}/payments", json={"values": {"inquiry_id": 7, "invoice_id": c["id"], "pay_date": "2026-12-01", "amount": 500, "method": "ACH"}})
    got = client.get(f"{BASE}/{c['id']}").json()
    assert got["status"] == "Paid in Full" and got["locked"] is True and not got.get("revision")
    plain = client.put(f"{BASE}/{c['id']}", json={"values": {"freight_cost": 99}, "expected_modified": got["date_modified"]})
    assert plain.status_code == 422 and "revision" in plain.json()["detail"]["fields"]["status"]
    r = client.put(f"{BASE}/{c['id']}", json={"values": {"freight_cost": 99, "attention": "Dana"}, "expected_modified": got["date_modified"], "revise": True})
    assert r.status_code == 200, r.text
    rev = r.json()
    assert rev["revision"] == 2 and rev["freight_cost"] == 99 and rev["attention"] == "Dana" and rev["status"] == "Paid in Full"
    assert rev["total_due"] != got["total_due"]                                    # the amounts were worked out again
    again = client.put(f"{BASE}/{c['id']}", json={"values": {"notes": "note only"}, "expected_modified": rev["date_modified"], "revise": True}).json()
    assert again["revision"] == 2                                                   # a notes-only save is not a new revision
    third = client.put(f"{BASE}/{c['id']}", json={"values": {"freight_cost": 1}, "expected_modified": again["date_modified"], "revise": True}).json()
    assert third["revision"] == 3


def test_a_revised_invoice_is_filed_beside_the_earlier_pdf(env):
    _, _, inv = env
    c = _make(invoice_no="50741", inquiry_id=7).json()
    client.post(f"{BASE}/{c['id']}/pdf")
    got = client.get(f"{BASE}/{c['id']}").json()
    client.put(f"{BASE}/{c['id']}", json={"values": {"freight_cost": 7}, "expected_modified": got["date_modified"], "revise": True})
    r = client.post(f"{BASE}/{c['id']}/pdf")
    assert r.status_code == 200
    names = sorted(p.name for p in inv.glob("*/*.pdf"))
    assert len(names) == 2 and any(n.endswith(" - Rev 2.pdf") for n in names)


def test_the_payments_log_and_the_filed_documents_are_tables_on_the_screen(env):
    c = _make(invoice_no="50742", inquiry_id=7).json()
    client.post(f"{BASE}/payments", json={"values": {"inquiry_id": 7, "invoice_id": c["id"], "pay_date": "2026-12-02", "amount": 100, "method": "Check"}})
    log = client.get(f"{BASE}/payments-log").json()
    row = next(x for x in log["items"] if x["invoice_no"] == "50742")
    assert row["paid"] == 100.0 and row["method"] == "Check" and row["paid_on"] == "2026-12-02" and row["log_status"] == "Open"
    assert client.get(f"{BASE}/payments-log", params={"status": "Void"}).json()["total"] == 0
    client.post(f"{BASE}/{c['id']}/pdf")
    docs = client.get(f"{BASE}/documents").json()
    d = next(x for x in docs["items"] if x["invoice_no"] == "50742")
    assert d["kind"] == "Invoice" and d["customer"] and d["file"].endswith(".pdf")
    assert client.get(f"{BASE}/documents", params={"q": "zzzz"}).json()["total"] == 0
    opened = client.get(f"{BASE}/documents/file", params={"path": d["path"]})
    assert opened.status_code == 200 and opened.content.startswith(b"%PDF")
    for bad in ("../secret.pdf", "x/../../y.pdf", "notes.txt", "nope/none.pdf"):
        assert client.get(f"{BASE}/documents/file", params={"path": bad}).status_code == 404


def test_the_documents_folder_is_read_once_not_per_search_and_again_after_a_new_pdf(env, monkeypatch):
    c = _make(invoice_no="50760", inquiry_id=7).json()
    client.post(f"{BASE}/{c['id']}/pdf")
    reads = []
    real = invoice_routes._scan_documents
    monkeypatch.setattr(invoice_routes, "_scan_documents", lambda root: reads.append(1) or real(root))
    invoice_routes._DOCS["at"] = -1e9
    for q in ("", "5", "50", "5076", "50760"):          # a search box typed in
        assert client.get(f"{BASE}/documents", params={"q": q}).status_code == 200
    assert len(reads) == 1
    assert client.get(f"{BASE}/documents", params={"q": "50760"}).json()["total"] >= 1
    client.post(f"{BASE}/{c['id']}/pdf", params={"kind": "quote"})         # a new PDF is filed: the list is read again
    client.get(f"{BASE}/documents")
    assert len(reads) == 2


def test_only_the_owner_can_save_a_revision_and_an_employee_is_told_so(env, monkeypatch):
    import module_access
    c = _make(invoice_no="50770", inquiry_id=7).json()
    client.post(f"{BASE}/payments", json={"values": {"inquiry_id": 7, "invoice_id": c["id"], "pay_date": "2026-12-01", "amount": 500, "method": "ACH"}})
    got = client.get(f"{BASE}/{c['id']}").json()
    assert client.get(f"{BASE}/lookups").json()["is_owner"] is True
    monkeypatch.setattr(module_access, "worker", lambda request: {"name": "Joyce"})          # an employee with the Invoice module
    monkeypatch.setattr(module_access, "_can", lambda user, resource, level: True)
    assert client.get(f"{BASE}/lookups").json()["is_owner"] is False
    body = {"values": {"freight_cost": 400}, "expected_modified": got["date_modified"], "revise": True}
    r = client.put(f"{BASE}/{c['id']}", json=body)
    assert r.status_code == 403 and "owner" in r.text.lower()
    assert client.get(f"{BASE}/{c['id']}").json()["revision"] in (None, 1)                 # nothing was changed
    ok = client.put(f"{BASE}/{c['id']}", json={"values": {"notes": "called"}, "expected_modified": got["date_modified"]})
    assert ok.status_code == 200                                                          # an employee still saves status and notes of a paid invoice


def test_the_payments_tab_shows_the_newest_invoices_instead_of_failing_when_too_many_match(env, monkeypatch):
    monkeypatch.setattr(invoice_routes, "MAX_LINE_REPORT_INVOICES", 2)
    for n in range(4):
        _make(invoice_no=f"5078{n}", inquiry_id=7, invoice_date=f"2026-12-0{n + 1}")
    log = client.get(f"{BASE}/payments-log").json()
    assert log["total"] == 2 and log["matched"] == 4
    assert {x["invoice_no"] for x in log["items"]} == {"50783", "50782"}                   # the newest two
    assert client.get(f"{BASE}/export-payment-log").status_code == 400                      # a download still asks for narrower filters


def test_a_revision_that_raises_a_paid_invoice_above_what_was_paid_makes_it_paid_partial(env):
    c = _make(invoice_no="50750", inquiry_id=7).json()
    client.post(f"{BASE}/payments", json={"values": {"inquiry_id": 7, "invoice_id": c["id"], "pay_date": "2026-12-01", "amount": 500, "method": "ACH"}})
    got = client.get(f"{BASE}/{c['id']}").json()
    assert got["status"] == "Paid in Full"
    rev = client.put(f"{BASE}/{c['id']}", json={"values": {"freight_cost": 400}, "expected_modified": got["date_modified"], "revise": True}).json()
    assert rev["revision"] == 2 and rev["status"] == "Paid Partial"


def test_the_lookups_name_saved_invoices_that_use_a_name_the_access_lists_lack(env):
    _make(invoice_no="50751", inquiry_id=7, invoice_type="Deposit")
    env[0].set_meta("invoice_lookups", {**LOOK, "types": [{"name": "Down Payment", "behaves_as": "Deposit", "title": "DOWN PAYMENT"}, {"name": "Final", "behaves_as": "Final", "title": "F"}]})
    try:
        u = client.get(f"{BASE}/lookups").json()["unknown_names"]
        assert u["types"] == ["Deposit"] and u["statuses"] == []
    finally:
        invoice_routes.rules.use(None)
