# access-hub/test_invoice_export.py
from datetime import date

import invoice_routes
from test_invoice_routes import BASE, THOMAS, _make, client, env  # noqa: F401  (env is the shared fixture)


def test_export_formats_follow_the_filters(env):  # noqa: F811
    _make()
    _make(invoice_no="50714", invoice_type="Deposit", inquiry_id=7, bill_to_id=70)
    r = client.get(f"{BASE}/export", params={"format": "csv", "invoice_type": "Deposit"})
    assert r.status_code == 200 and "50714" in r.text and "50720" not in r.text and "Customer" in r.text and "Job balance" in r.text
    assert "2026-11-16" in r.text and "Cuba City School" in r.text
    assert client.get(f"{BASE}/export", params={"format": "xlsx"}).content[:2] == b"PK"
    assert client.get(f"{BASE}/export", params={"format": "pdf"}).content[:4] == b"%PDF"
    assert client.get(f"{BASE}/export", params={"format": "doc"}).status_code == 400
    r = client.get(f"{BASE}/export", params={"format": "csv", "customer_q": "thomas", "number": "507"})
    assert "50720" in r.text and "50714" not in r.text


def test_export_and_the_drafts_are_not_taken_for_an_invoice_id(env):  # noqa: F811
    assert client.get(f"{BASE}/export").status_code == 200
    assert client.get(f"{BASE}/drafts/deposit", params={"inquiry_id": 999}).status_code == 404


def test_deposit_draft_from_a_job_proposes_its_customer_and_the_next_number(env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(invoice_routes, "_today", lambda: date(2026, 11, 2))
    _make(invoice_no="50713")
    d = client.get(f"{BASE}/drafts/deposit", params={"inquiry_id": 7}).json()
    assert (d["invoice_type"], d["inquiry_id"], d["bill_to_id"], d["invoice_no"], d["invoice_date"], d["project_line1"], d["ship_via"],
            d["freight_markup"], d["lines"]) == ("Deposit", 7, 70, "50714", "2026-11-02", "Cuba City School", "Will-Call", 15.0, [])
    assert client.get(BASE).json()["total"] == 1                                   # a draft is not saved


def test_final_and_card_drafts_from_a_deposit_take_its_lines_and_the_recorded_payments(env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(invoice_routes, "_today", lambda: date(2026, 11, 23))
    dep = _make(invoice_no="50714", invoice_type="Deposit", inquiry_id=7, bill_to_id=70, customer_po="EG-160", freight_cost=None,
                lines=[{"qty": None, "description": "Lump sum", "unit_price": 61692.42}]).json()
    assert dep["total_due"] == 30846.21
    client.post(f"{BASE}/payments", json={"values": {"inquiry_id": 7, "invoice_id": dep["id"], "pay_date": "2026-11-02", "amount": 31034.21}})
    f = client.get(f"{BASE}/drafts/final", params={"from_id": dep["id"]}).json()
    assert (f["invoice_type"], f["invoice_no"], f["previous_payments"], f["customer_po"], f["invoice_date"]) == \
        ("Final", "50715", 31034.21, "EG-160", "2026-11-23")
    assert f["lines"] == [{"qty": None, "description": "Lump sum", "unit_price": 61692.42, "notes": None}]
    saved = client.post(BASE, json={"values": {k: v for k, v in f.items() if k != "lines"}, "lines": f["lines"]}).json()
    assert saved["total_due"] == 30658.21 and saved["balance"] == 30658.21           # the workbook's final invoice amount
    c = client.get(f"{BASE}/drafts/final", params={"from_id": dep["id"], "card": "true"}).json()
    assert (c["invoice_type"], c["cc_percent"], c["cc_fixed"], c["invoice_no"]) == ("Final", 3.4, 0.3, "50716")      # a final the customer pays by card: Credit Card is the used payment method
    card = client.post(BASE, json={"values": {k: v for k, v in c.items() if k != "lines"}, "lines": c["lines"]}).json()
    assert (card["cc_charge"], card["total_due"]) == (1079.38, 31737.59)
    assert client.get(f"{BASE}/drafts/final", params={"from_id": 999}).status_code == 404
