"""The dashboard Clock page shows the punch history too (action log item 34).

GET /api/dashboard/clock/history is the owner-session view of the same audit trail the Timesheet app shows; a console punch edit and
a change pulled from Access are recorded in it, and the Clock page rows carry the chip flags. The history never feeds the hours.
"""
from __future__ import annotations

from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient

import clock_access
import config
import dashboard_auth
import timeoff_testkit as kit
from main import app
from Timesheet import db as tdb, timesheets

NAME = "Zed Historian"
TODAY = date.today().isoformat()


@pytest.fixture(autouse=True)
def _seed(monkeypatch):
    tdb.init_db()
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_SECRET", "fixed-test-secret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])
    kit.add_login(NAME, contact_id=987055, emp_id="ZH1")
    _wipe()
    yield
    _wipe()
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM employees WHERE emp_id = 'ZH1'")
    c.close()
    clock_access.set_backend(None)


def _wipe():
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM clock_events WHERE employee = ?", (NAME,))
        c.execute("DELETE FROM clock_punch_log WHERE employee = ?", (NAME,))
    c.close()


def _client() -> TestClient:
    cookie, _ = dashboard_auth.make_cookie_value()
    c = TestClient(app)
    c.cookies.set(dashboard_auth.COOKIE_NAME, cookie)
    return c


def _history(**params):
    r = _client().get("/api/dashboard/clock/history", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_history_needs_the_owner_session():
    r = TestClient(app).get("/api/dashboard/clock/history", params={"employee": NAME, "date": TODAY})
    assert r.status_code in (401, 403, 302, 307)


def test_history_lists_the_records_oldest_first_with_the_effective_value():
    t = datetime.now().replace(hour=7, minute=2, second=0, microsecond=0)
    timesheets.punch(NAME, "in", when=t)
    timesheets.punch(NAME, "in", when=t.replace(minute=45), confirm_overwrite=True, source="pin")
    d = _history(employee=NAME.lower(), date=TODAY)            # the name is matched without regard to case
    assert d["employee"] == NAME
    assert [(r["new_value"][11:16], r["replaced"], r["source"]) for r in d["records"]] == [("07:02", True, "self"), ("07:45", False, "pin")]
    assert d["effective"]["clock_in"].endswith("07:45:00")


def test_the_clock_page_rows_carry_the_chip_flags():
    t = datetime.now().replace(hour=7, minute=2, second=0, microsecond=0)
    timesheets.punch(NAME, "in", when=t)
    row = [r for r in _client().get("/api/dashboard/clock", params={"employee": NAME, "preset": "today"}).json()["rows"]][0]
    assert (row["punches"], row["replaced"]) == (1, False)
    timesheets.punch(NAME, "in", when=t.replace(minute=45), confirm_overwrite=True)
    row = [r for r in _client().get("/api/dashboard/clock", params={"employee": NAME, "preset": "today"}).json()["rows"]][0]
    assert (row["punches"], row["replaced"]) == (2, True)


def test_a_console_punch_edit_is_recorded_without_changing_the_rule():
    t = datetime.now().replace(hour=7, minute=2, second=0, microsecond=0)
    timesheets.punch(NAME, "in", when=t)
    c = tdb.get_connection()
    eid = c.execute("SELECT id FROM clock_events WHERE employee = ?", (NAME,)).fetchone()["id"]
    c.close()
    r = _client().patch(f"/api/dashboard/clock/{eid}", json={"clock_in": f"{TODAY}T06:30:00", "clock_out": f"{TODAY}T15:00:00"})
    assert r.status_code == 200, r.text
    d = _history(employee=NAME, date=TODAY)
    assert [(x["action"], x["field"], x["source"], x["actor"], x["replaced"]) for x in d["records"]] == [
        ("in", "in", "self", NAME, True), ("edit", "in", "edit", "Sunil", False), ("edit", "out", "edit", "Sunil", False)]
    assert d["effective"] == {"clock_in": f"{TODAY}T06:30:00", "clock_out": f"{TODAY}T15:00:00"}


def test_a_change_pulled_from_access_is_recorded_as_access_sync():
    day = "2026-10-12"
    base = {"contact_id": 987055, "work_date": day, "clock_in": f"{day}T07:00:00", "clock_out": f"{day}T15:30:00", "no_lunch": 0,
            "duration": 8.0, "source": "T_TimeSheetClocking"}
    clock_access._last_full = 0.0
    clock_access.set_backend(clock_access.MemoryBackend([base]))
    clock_access.sync_cache()
    c = tdb.get_connection()
    with c:
        c.execute("UPDATE clock_events SET updated_at = '2020-01-01T00:00:00' WHERE employee = ?", (NAME,))
    c.close()
    clock_access.set_backend(clock_access.MemoryBackend([{**base, "clock_out": f"{day}T16:30:00", "duration": 9.0}]))
    clock_access.sync_cache()
    d = _history(employee=NAME, date=day)
    assert [(x["field"], x["source"], x["actor"]) for x in d["records"]] == [("out", "access-sync", "Access")]
    assert d["effective"]["clock_out"].startswith(f"{day}T16:30")


def test_page_guard_dashboard_has_the_history_chip_and_panel():
    html = (__import__("pathlib").Path(__file__).parent / "templates" / "dashboard.html").read_text(encoding="utf-8")
    for needle in ('id="punchHistoryModal"', 'id="phList"', 'id="phClose"', "/api/dashboard/clock/history", "openPunchHistory"):
        assert needle in html, needle
    login = (__import__("pathlib").Path(__file__).parent / "templates" / "unified_login.html").read_text(encoding="utf-8")
    for needle in ('id="ckExists"', "punch_exists", "confirm_overwrite", 'id="ckKeep"', 'id="ckReplace"'):
        assert needle in login, needle
