"""
The dashboard's QuickBooks .IIF timesheet export, beside /api/dashboard/timesheets.csv.

Same filter surface and same default (LAST week) as the CSV; the file layout is
covered in Timesheet/tests/test_iif_export.py. Runs on a throwaway Timesheet
database so it never touches the developer's.
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import config
import dashboard_auth
from main import app
from Timesheet import db as tdb
from Timesheet import weeks


def _week_iso(offset_weeks: int) -> str:
    return (weeks.week_start(date.today()) + timedelta(days=7 * offset_weeks)).isoformat()


@pytest.fixture(autouse=True)
def _seed(tmp_path, monkeypatch):
    path = str(tmp_path / "timesheet.db")
    monkeypatch.setattr(tdb, "DB_PATH", path)
    tdb.init_db(path)
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_SECRET", "fixed-test-secret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])

    conn = tdb.get_connection(path)
    try:
        with conn:
            for emp_id, name, cid in (("TA", "Alpha", 101), ("TB", "Bravo", 102)):
                conn.execute("INSERT INTO employees (emp_id, name, role, active, contact_id) VALUES (?,?,?,?,?)",
                             (emp_id, name, "employee", 1, cid))
            conn.execute("INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) "
                         "VALUES (1, 'Acme Glass', 'TestJob', 'Acme Glass:TestJob', 'FAB', 1)")

            def add(eid, emp, wk, **hours):
                vals = [hours.get(d, 0) for d in ("sun", "mon", "tue", "wed", "thu", "fri", "sat")]
                ws = date.fromisoformat(wk)
                conn.execute(
                    "INSERT INTO entries (id, employee, job, service_item, notes, sun, mon, tue, wed, thu, fri, sat, "
                    "total, week_start, week_no, year, status, created_at, updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (eid, emp, "TestJob", "FAB", "", *vals, sum(vals), wk, weeks.week_number(ws), ws.year, "",
                     "2026-01-01T00:00:00", "2026-01-01T00:00:00"))

            add("I-A-THIS", "Alpha", _week_iso(0), mon=8)
            add("I-A-LAST", "Alpha", _week_iso(-1), mon=10)
            add("I-B-LAST", "Bravo", _week_iso(-1), tue=4.25)
    finally:
        conn.close()
    yield


def _week_end_iso(offset_weeks: int) -> str:
    return (date.fromisoformat(_week_iso(offset_weeks)) + timedelta(days=6)).isoformat()


def _add_future_row(wk, **hours):
    conn = tdb.get_connection()
    try:
        with conn:
            vals = [hours.get(d, 0) for d in ("sun", "mon", "tue", "wed", "thu", "fri", "sat")]
            ws = date.fromisoformat(wk)
            conn.execute(
                "INSERT INTO entries (id, employee, job, service_item, notes, sun, mon, tue, wed, thu, fri, sat, "
                "total, week_start, week_no, year, status, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("I-FUT", "Alpha", "TestJob", "Unpaid Leave", "", *vals, sum(vals), wk, weeks.week_number(ws), ws.year,
                 "approved", "2026-01-01T00:00:00", "2026-01-01T00:00:00"))
    finally:
        conn.close()


def _authed() -> TestClient:
    cookie, _ = dashboard_auth.make_cookie_value()
    c = TestClient(app)
    c.cookies.set(dashboard_auth.COOKIE_NAME, cookie)
    return c


def _acts(text: str) -> list[list[str]]:
    return [l.split("\t") for l in text.split("\r\n") if l.startswith("TIMEACT\t")]


def test_iif_needs_the_dashboard_login():
    assert TestClient(app).get("/api/dashboard/timesheets.iif", follow_redirects=False).status_code in (401, 303, 307)


def test_iif_default_is_last_week_like_the_csv():
    r = _authed().get("/api/dashboard/timesheets.iif")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    last = date.fromisoformat(_week_iso(-1))
    assert r.headers["content-disposition"] == \
        f'attachment; filename="timesheets-week-{weeks.week_number(last)}-{last.isoformat()}.iif"'
    assert r.text.startswith("!HDR\tPROD\tVER\tREL\t") and "TIMERHDR" not in r.text
    acts = _acts(r.text)
    assert [(a[3], a[2], a[6]) for a in acts] == [("Alpha", "Acme Glass:TestJob", "10"),
                                                  ("Bravo", "Acme Glass:TestJob", "4.25")]


def test_iif_range_and_employee_filters():
    both = _authed().get(f"/api/dashboard/timesheets.iif?from={_week_iso(-1)}&to={_week_end_iso(0)}")
    assert [a[3] for a in _acts(both.text)] == ["Alpha", "Bravo", "Alpha"]
    one = _authed().get(f"/api/dashboard/timesheets.iif?from={_week_iso(-1)}&to={_week_end_iso(0)}&employee=Bravo")
    assert {a[3] for a in _acts(one.text)} == {"Bravo"}
    assert one.headers["content-disposition"].endswith("_Bravo.iif\"")


def test_iif_with_no_rows_is_headers_only():
    r = _authed().get("/api/dashboard/timesheets.iif?week=2001-01-07")
    assert r.status_code == 200
    assert _acts(r.text) == [] and r.text.count("\r\n") == 3


def test_iif_custom_range_does_not_leak_days_after_the_end_date():
    """A week row holds Sun..Sat; a range ending on its Sunday must not write the later days (the 11/17 vs 11/15 bug)."""
    _add_future_row(_week_iso(2), tue=4)
    sunday = _week_iso(2)
    tuesday = date.fromisoformat(sunday) + timedelta(days=2)
    stamp = f"{tuesday.month}/{tuesday.day}/{tuesday.year}"
    r = _authed().get(f"/api/dashboard/timesheets.iif?from={_week_iso(-1)}&to={sunday}")
    assert stamp not in r.text
    r = _authed().get(f"/api/dashboard/timesheets.iif?from={_week_iso(-1)}&to={tuesday.isoformat()}")
    assert stamp in r.text


def test_iif_custom_range_starting_mid_week_drops_earlier_days():
    wed = (date.fromisoformat(_week_iso(-1)) + timedelta(days=3)).isoformat()      # Alpha mon (last wk) and Bravo tue are earlier
    r = _authed().get(f"/api/dashboard/timesheets.iif?from={wed}&to={_week_end_iso(0)}")
    assert [a[3] for a in _acts(r.text)] == ["Alpha"]           # only this week's Monday survives


def test_iif_single_week_export_is_unchanged_by_clipping():
    _add_future_row(_week_iso(2), tue=4)
    r = _authed().get(f"/api/dashboard/timesheets.iif?week={_week_iso(2)}")
    assert len(_acts(r.text)) == 1


def test_iif_names_employees_from_their_contact_and_warns_about_the_rest(monkeypatch):
    """Alpha's contact has First/Middle/Last -> 'Alice B Alpha'; Bravo's has no last name -> written as stored and named in
    the X-IIF-Warnings header. Every line carries the Hourly payroll item."""
    import types
    import mirror.store as ms
    book = {101: {"first_name": "Alice", "middle_name": "B", "last_name": "Alpha"},
            102: {"first_name": "Bravo", "middle_name": None, "last_name": None}}
    monkeypatch.setattr(ms, "mirror_store", lambda: types.SimpleNamespace(get_contact=book.get))
    r = _authed().get("/api/dashboard/timesheets.iif")
    assert r.status_code == 200
    acts = _acts(r.text)
    assert {a[3] for a in acts} == {"Alice B Alpha", "Bravo"}
    assert all(a[5] == "Hourly" for a in acts)
    assert "Bravo" in r.headers["x-iif-warnings"] and "Alice" not in r.headers["x-iif-warnings"]
