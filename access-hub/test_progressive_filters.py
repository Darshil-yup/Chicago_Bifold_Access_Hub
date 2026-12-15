"""Dropdowns offer only what the search and the other filters still leave (each list ignores its own choice)."""
import pytest

import contacts_rules as crules
from mirror.store import MirrorStore
from Timesheet import db as tdb, reports


@pytest.fixture()
def st(tmp_path):
    return MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")


def _doc(i, no, **kw):
    r = {"id": i, "doc_type_id": 3, "doc_type": "Purchase Order", "doc_no": no, "vendor_id": 93, "vendor": "Acme Supply",
         "project_id": 1164, "job": "Stock", "status": "Open", "doc_date": "2026-11-02T00:00:00", "line_count": 2, "total": 1,
         "notes": None, "date_created": "2026-01-01T00:00:00", "date_modified": "2026-01-01T00:00:00"}
    r.update(kw)
    return r


def test_purchasing_vendor_and_status_lists_follow_the_other_filters(st):
    st.replace_purchase_docs([_doc(1, "PO1"), _doc(2, "PO2", vendor_id=7, vendor="Zed Glass", status="Close"),
                              _doc(3, "QR3", doc_type_id=1, doc_type="Quote Request", vendor_id=8, vendor="Only Quotes")])
    assert st.purchase_facets()["vendor_ids"] == [7, 8, 93]
    assert st.purchase_facets(doc_type_id=3)["vendor_ids"] == [7, 93]                      # a type chip drops the vendor with only quotes
    assert st.purchase_facets(q="zed")["vendor_ids"] == [7]                                # typing narrows the vendors
    assert st.purchase_facets(vendor_id=93)["statuses"] == ["Open"]                        # a vendor narrows the statuses...
    assert st.purchase_facets(status="Close")["vendor_ids"] == [7]                         # ...and the status narrows the vendors
    assert st.purchase_facets(vendor_id=93, status="Open")["statuses"] == ["Open"]         # a list ignores its own choice


def test_contact_type_and_state_lists_follow_the_other_filters(st):
    def row(i, **kw):
        base = {k: None for k in crules.KEYS}
        base.update(id=i, contact_type="Vendor", company=f"Co {i}", state="IL", active=True, date_created="2026-01-01T00:00:00",
                    date_modified="2026-01-01T00:00:00", created_by="x", modified_by="x")
        base.update(kw)
        return base
    st.replace_contacts([row(1), row(2, contact_type="Customer", state="WI"), row(3, contact_type="Customer", state="IL", company="Zed")])
    assert st.contact_facets() == {"types": ["Customer", "Vendor"], "states": ["IL", "WI"]}
    assert st.contact_facets(state="WI") == {"types": ["Customer"], "states": ["IL", "WI"]}
    assert st.contact_facets(contact_type="Vendor")["states"] == ["IL"]
    assert st.contact_facets(q="zed") == {"types": ["Customer"], "states": ["IL"]}


def test_history_lists_follow_the_other_filters_and_the_search(tmp_path):
    path = str(tmp_path / "t.db")
    tdb.init_db(path)
    conn = tdb.get_connection(path)
    for emp, job, item in (("Ann", "Lincoln", "Install"), ("Ann", "Stock", "Cut"), ("Bob", "Stock", "Cut")):
        conn.execute("INSERT INTO entries (employee, week_start, week_no, year, job, service_item, notes, status, sun, mon, tue, wed, thu, fri, sat, total, "
                     "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,0,1,0,0,0,0,0,1,?,?)",
                     (emp, "2026-10-04", 40, 2026, job, item, "", "draft", "2026-10-05T00:00:00", "2026-10-05T00:00:00"))
    conn.commit()
    h = reports.history(conn=conn)
    assert h["employee_list"] == ["Ann", "Bob"] and h["job_list"] == ["Lincoln", "Stock"]
    h = reports.history(employee="Bob", conn=conn)
    assert h["job_list"] == ["Stock"] and h["employee_list"] == ["Ann", "Bob"]             # the employee list ignores its own choice
    h = reports.history(q="install", conn=conn)
    assert h["employee_list"] == ["Ann"] and h["service_item_list"] == ["Install"]


def _q(i, **kw):
    r = {"inquiry_id": i, "inquiry_number": f"2026-1000-{i:02d}", "inquiry_date": "2026-09-24", "customer_id": 500, "customer_name": "Acme",
         "customer_company": "Acme", "customer_email": "q@acme.com", "customer_phone": "", "project_id": 600, "job_site_name": "Tower",
         "job_site_address": "", "status_id": 5, "status_name": "Quote Submitted", "source_id": 4, "source_name": "Email", "role_id": 4,
         "role_name": "Glazing", "project_type_id": 3, "project_type_name": "Commercial", "project_info": "Doors", "project_details": "",
         "recorded_by": "Brian", "is_broken_link": False}
    r.update(kw)
    return r


def test_quotes_status_source_and_year_lists_follow_the_search_and_other_filters(st):
    st.replace_inquiries([_q(1), _q(2, status_id=7, status_name="Won", source_id=9, source_name="Phone", inquiry_date="2025-03-01",
                              customer_name="Zed Glass", customer_company="Zed Glass")])
    full = st.get_inquiry_filters()
    assert {s["status_id"] for s in full["statuses"]} == {5, 7} and [y["year"] for y in full["years"]] == ["2026", "2025"]
    zed = st.get_inquiry_filters(q="zed")                                                  # typing narrows every list
    assert [s["status_id"] for s in zed["statuses"]] == [7] and [s["source_id"] for s in zed["sources"]] == [9]
    assert [y["year"] for y in zed["years"]] == ["2025"]
    won = st.get_inquiry_filters(status="7")                                               # a status narrows sources and years, not itself
    assert {s["status_id"] for s in won["statuses"]} == {5, 7} and [s["source_id"] for s in won["sources"]] == [9]
    assert [y["year"] for y in won["years"]] == ["2025"]
    assert st.get_inquiry_filters(q="nomatch", status="7")["statuses"][0]["status_id"] == 7  # the chosen value always stays


def test_invoice_status_list_follows_the_other_filters(st):
    def inv(i, no, **kw):
        r = {"id": i, "inquiry_id": 7, "invoice_type": "Final", "invoice_no": no, "invoice_date": "2026-11-16T00:00:00", "bill_to_id": 70,
             "customer": "Epic Glass", "job": "School", "job_no": "1", "status": "Draft", "total_due": 100.0, "balance": 0.0, "notes": None,
             "date_created": "2026-01-01T00:00:00", "date_modified": "2026-01-01T00:00:00"}
        r.update(kw)
        return r
    st.replace_invoices([inv(1, "50720"), inv(2, "50721", status="Paid", customer="Zed Glass"), inv(3, "50722", status="Void", invoice_type="Deposit")])
    assert st.invoice_facets()["statuses"] == ["Paid in Full", "Pending", "Void"]      # the old words Draft / Paid read as the workbook's
    assert st.invoice_facets(q="zed")["statuses"] == ["Paid in Full"]
    assert st.invoice_facets(invoice_type="Deposit", status="Pending")["statuses"] == ["Void"]    # its own choice is ignored
