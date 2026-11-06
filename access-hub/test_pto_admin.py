"""The dashboard's PTO tab: everyone's balances, plus requests waiting."""
import pytest
from fastapi.testclient import TestClient

import dashboard_auth
from main import app
import timeoff_access
import timeoff_testkit as kit
from Timesheet import db as tdb, pto

client = TestClient(app)


@pytest.fixture(autouse=True)
def seeded(monkeypatch):
    kit.use_tracker_backend()
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"allowed": True}
    yield
    app.dependency_overrides.pop(dashboard_auth.require_dashboard, None)
    kit.release()


def test_overview_lists_everyone_in_the_tracker_with_the_workbook_figures():
    d = client.get("/api/dashboard/pto").json()
    by = {w["employee"]: w for w in d["workers"]}
    assert set(by) >= {"Frank Trevino", "Joyce Mielcarek", "James Dick", "Emanuel H Ivy", "Jordan Ferrel", "Christopher Lentowski"}
    assert by["James Dick"]["available"] == pytest.approx(8.36, abs=0.01)
    assert by["Joyce Mielcarek"]["sick_left"] == 5
    assert by["Jordan Ferrel"]["pto_eligible"] is False and by["Jordan Ferrel"]["pto_from"] == "2028-01-01"
    assert d["as_of"] == "2026-10-13"


def test_waiting_requests_are_listed_with_hours():
    timeoff_access.get_backend().create_request(kit.JAMES, "pto", [("2026-10-19", 4), ("2026-10-20", 2)], "Dentist", "James Dick")
    timeoff_access.sync_cache()
    d = client.get("/api/dashboard/pto").json()
    assert d["waiting"] and d["waiting"][0]["hours"] == 6 and d["waiting"][0]["type"] == "P.T.O."
    james = next(w for w in d["workers"] if w["employee"] == "James Dick")
    assert james["waiting"] == 6


def test_overview_needs_the_dashboard_login(monkeypatch):
    app.dependency_overrides.pop(dashboard_auth.require_dashboard, None)
    monkeypatch.setattr(dashboard_auth, "auth_state", lambda request: {"allowed": False, "unprotected": False})
    assert client.get("/api/dashboard/pto").status_code in (401, 403)


def test_dashboard_page_has_the_pto_tab():
    from unittest import mock
    with mock.patch.object(dashboard_auth, "auth_state", lambda request: {"allowed": True, "unprotected": False}):
        page = client.get("/dashboard").text
    assert 'data-ts-view="pto"' in page and 'id="ts-view-pto"' in page and "loadPtoOverview" in page


def test_worker_detail_matches_what_the_worker_sees_and_lists_their_requests():
    timeoff_access.get_backend().create_request(kit.JAMES, "pto", [("2026-10-20", 4)], "Dentist", "James")
    timeoff_access.sync_cache()
    d = client.get("/api/dashboard/pto/worker", params={"name": "James Dick"}).json()
    assert d["tracked"] and d["employee"] == "James Dick" and d["pto"]["pending"] == 4
    assert d["pto"]["remaining"] == pytest.approx(8.36, abs=0.01) and "eligibility" in d and d["history"]
    r = d["requests"][0]
    assert (r["date"], r["type"], r["hours"], r["status"], r["reason"]) == ("2026-10-20", "P.T.O.", 4.0, "pending", "Dentist")
    assert client.get("/api/dashboard/pto/worker", params={"name": "Nobody"}).json()["tracked"] is False
    assert client.get("/api/dashboard/pto").json()["waiting"][0]["date"] == "2026-10-20"


def test_dashboard_has_picker_inventory_pictures_and_no_email_dnc_tab():
    from unittest import mock
    with mock.patch.object(dashboard_auth, "auth_state", lambda request: {"allowed": True, "unprotected": False}):
        page = client.get("/dashboard").text
    assert 'id="pto-worker"' in page and "loadPtoWorker" in page                 # pick a worker, same layout as theirs
    assert "inv-row" in page and "/api/parts/" in page and "inv-detail" in page    # a part opens its picture
    assert 'data-em-tab="dnc"' not in page                                         # no Do Not Contact on the Email page
    assert "function hm(" in page                                                  # hours are shown as H:MM


def test_quote_list_tells_each_quotes_reminder_state():
    import mirror.store
    from mailer import reminder_store
    from mirror.store import MirrorStore
    import tempfile, pathlib
    reminder_store.init_reminder_db()
    c0 = reminder_store.get_connection()
    with c0:
        c0.execute("DELETE FROM followup_series")
    c0.close()
    tmp = pathlib.Path(tempfile.mkdtemp())
    m = MirrorStore(f"sqlite:///{(tmp / 'm.db').as_posix()}")
    base = {"customer_name": "X", "status_id": 5, "status_name": "Quote Submitted", "inquiry_date": "2026-10-01"}
    m.replace_inquiries([{**base, "inquiry_id": 1, "inquiry_number": "A-1"}, {**base, "inquiry_id": 2, "inquiry_number": "A-2"},
                         {**base, "inquiry_id": 3, "inquiry_number": "A-3"}, {**base, "inquiry_id": 4, "inquiry_number": "A-4"}])
    old = mirror.store._singleton
    mirror.store._singleton = m
    try:
        for iid, status in ((1, "active"), (2, "paused"), (3, "stopped")):
            reminder_store.save_followup_series(inquiry_id=iid, data={"inquiry_number": f"A-{iid}", "customer_id": 1,
                "customer_name": "X", "recipient_email": "a@b.com", "frequency": "weekly", "max_count": 0})
            if status == "paused":
                reminder_store.pause_followup_series(f"A-{iid}")
            if status == "stopped":
                reminder_store.stop_followup_series(f"A-{iid}")
        items = {i["inquiry_number"]: i["reminder"] for i in client.get("/api/inquiries?limit=50").json()["items"]}
    finally:
        mirror.store._singleton = old
        c = tdb.get_connection(); c.close()
    assert items == {"A-1": "on", "A-2": "paused", "A-3": "off", "A-4": "off"}


def test_dashboard_has_uniform_enable_button_glow_legend_and_shift_select():
    from unittest import mock
    with mock.patch.object(dashboard_auth, "auth_state", lambda request: {"allowed": True, "unprotected": False}):
        page = client.get("/dashboard").text
    assert 'id="inq-sel-enable"' in page and "btn sm enable" in page and ".btn.enable:hover" in page
    assert "rem-on" in page and "rem-off" in page and "rem-paused" in page and "rem-legend" in page
    assert "e.shiftKey" in page and "function onSelClick" in page


def test_shift_wheel_still_scrolls_the_quote_list():
    from unittest import mock
    with mock.patch.object(dashboard_auth, "auth_state", lambda request: {"allowed": True, "unprotected": False}):
        page = client.get("/dashboard").text
    assert 'addEventListener("wheel"' in page and "e.shiftKey" in page and "passive: false" in page


def test_customer_reply_alert_row_explains_both_recipient_boxes():
    from unittest import mock
    with mock.patch.object(dashboard_auth, "auth_state", lambda request: {"allowed": True, "unprotected": False}):
        page = client.get("/dashboard").text
    assert "<b>Full copy</b>" in page and "<b>View-only copy</b>" in page and "Open this quote</b> button" in page
