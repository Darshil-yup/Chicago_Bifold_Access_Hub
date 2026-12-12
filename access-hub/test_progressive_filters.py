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
