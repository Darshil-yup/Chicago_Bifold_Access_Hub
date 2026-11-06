"""
The accountant/payroll timesheet export: arbitrary date ranges, one or several
employees, and a default of LAST week when nothing is specified. Covers both
the CSV (/timesheets.csv) and the on-screen totals (/timesheets/summary), which
share the same filter surface and must agree.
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
    """The Sunday of the week `offset_weeks` before the current week."""
    return (weeks.week_start(date.today()) + timedelta(days=7 * offset_weeks)).isoformat()


@pytest.fixture(autouse=True)
def _seed(monkeypatch):
    tdb.init_db()
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_SECRET", "fixed-test-secret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])

    this_wk = _week_iso(0)
    last_wk = _week_iso(-1)
    two_wk = _week_iso(-2)

    conn = tdb.get_connection()
    try:
        with conn:
            conn.execute("DELETE FROM entries")
            conn.execute("DELETE FROM clock_events")
            conn.execute("DELETE FROM employees WHERE emp_id LIKE 'T%'")
            for emp_id, name, cid in (("TA", "Alpha", 101), ("TB", "Bravo", 102)):
                conn.execute(
                    "INSERT INTO employees (emp_id, name, role, active, contact_id) "
                    "VALUES (?,?,?,?,?)",
                    (emp_id, name, "employee", 1, cid),
                )

            def add(eid, emp, wk, hours):
                conn.execute(
                    "INSERT INTO entries (id, employee, job, service_item, notes, "
                    "sun, mon, tue, wed, thu, fri, sat, total, week_start, week_no, "
                    "year, status, created_at, updated_at) VALUES "
                    "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (eid, emp, "TestJob", "FAB", "",
                     0, hours, 0, 0, 0, 0, 0, hours, wk,
                     weeks.week_number(date.fromisoformat(wk)),
                     date.fromisoformat(wk).year, "", "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
                )

            add("R-A-THIS", "Alpha", this_wk, 8)
            add("R-A-LAST", "Alpha", last_wk, 10)
            add("R-A-TWO", "Alpha", two_wk, 6)
            add("R-B-LAST", "Bravo", last_wk, 4)
    finally:
        conn.close()
    yield


def _authed() -> TestClient:
    cookie, _ = dashboard_auth.make_cookie_value()
    c = TestClient(app)
    c.cookies.set(dashboard_auth.COOKIE_NAME, cookie)
    return c


def _rows(csv_text: str) -> list[list[str]]:
    import csv, io
    return list(csv.reader(io.StringIO(csv_text)))


# ── summary endpoint ────────────────────────────────────────────────────────

def test_summary_defaults_to_last_week():
    """No params → last week only. Alpha 10h + Bravo 4h; this week's 8h excluded."""
    body = _authed().get("/api/dashboard/timesheets/summary").json()
    by = {r["employee"]: r["logged_hours"] for r in body["rows"]}
    assert by == {"Alpha": 10.0, "Bravo": 4.0}
    assert body["totals"]["logged"] == 14.0


def test_summary_range_spans_multiple_weeks():
    """from=two weeks ago, to=last week → Alpha 6+10=16, Bravo 4."""
    body = _authed().get(
        f"/api/dashboard/timesheets/summary?from={_week_iso(-2)}&to={_week_iso(-1)}"
    ).json()
    by = {r["employee"]: r["logged_hours"] for r in body["rows"]}
    assert by["Alpha"] == 16.0
    assert by["Bravo"] == 4.0
    assert body["range"] is True


def test_summary_filters_to_multiple_named_employees():
    body = _authed().get(
        f"/api/dashboard/timesheets/summary?from={_week_iso(-2)}&to={_week_iso(0)}&employee=Alpha,Bravo"
    ).json()
    assert {r["employee"] for r in body["rows"]} == {"Alpha", "Bravo"}


def test_summary_single_employee_excludes_the_other():
    body = _authed().get(
        f"/api/dashboard/timesheets/summary?from={_week_iso(-2)}&to={_week_iso(0)}&employee=Alpha"
    ).json()
    assert [r["employee"] for r in body["rows"]] == ["Alpha"]
    assert body["rows"][0]["logged_hours"] == 24.0  # 6 + 10 + 8


# ── overview default lands on the latest week with data ──────────────────────

def test_overview_defaults_to_latest_week_with_data():
    """
    With no ?week=, the weekly overview must land on the most recent week that
    has entries, not today's (usually empty) week -- otherwise a full history
    reads as all zeros the moment the tab opens.
    """
    body = _authed().get("/api/dashboard/timesheets").json()
    assert body["week_start"] == _week_iso(0)  # the newest seeded week
    assert body["totals"]["logged"] > 0


def test_overview_explicit_week_still_wins():
    body = _authed().get(f"/api/dashboard/timesheets?week={_week_iso(-2)}").json()
    assert body["week_start"] == _week_iso(-2)


def test_overview_junk_week_falls_back_to_data_not_today():
    """
    A stale client once sent an unparseable week (the employee roster array,
    URL-serialised). The old code degraded that to today's empty week, so a
    full history rendered as all-zeros and looked like a lost import. An
    unparseable week must degrade to the latest week WITH data instead.
    """
    body = _authed().get("/api/dashboard/timesheets?week=%5Bobject%20Object%5D").json()
    assert body["week_start"] == _week_iso(0)          # newest seeded week
    assert body["totals"]["logged"] > 0                # real hours, not zeros


def test_overview_orders_people_with_hours_first():
    """
    Employees who logged/clocked the shown week must sort above those who did
    not, so a week where only a few worked does not read as all-zeros. Only
    Alpha logged this week; Bravo (no hours this week) must come after.
    """
    body = _authed().get(f"/api/dashboard/timesheets?week={_week_iso(0)}").json()
    names = [r["employee"] for r in body["rows"]]
    assert names.index("Alpha") < names.index("Bravo")
    assert body["rows"][0]["logged_hours"] > 0


# ── CSV export ───────────────────────────────────────────────────────────────

def test_csv_default_is_last_week_only():
    r = _authed().get("/api/dashboard/timesheets.csv")
    assert r.status_code == 200
    rows = _rows(r.text)
    weeks_in_file = {row[0] for row in rows[1:]}  # "Week start" column
    assert weeks_in_file == {_week_iso(-1)}


def test_csv_range_includes_every_week_in_span():
    r = _authed().get(f"/api/dashboard/timesheets.csv?from={_week_iso(-2)}&to={_week_iso(0)}")
    weeks_in_file = {row[0] for row in _rows(r.text)[1:]}
    assert weeks_in_file == {_week_iso(-2), _week_iso(-1), _week_iso(0)}


def test_csv_multi_employee_filter():
    r = _authed().get(
        f"/api/dashboard/timesheets.csv?from={_week_iso(-2)}&to={_week_iso(0)}&employee=Bravo"
    )
    names = {row[3] for row in _rows(r.text)[1:]}  # "Employee" column
    assert names == {"Bravo"}


def test_csv_and_summary_agree_on_logged_total():
    """The number in the file must equal the number on screen for the same range."""
    span = f"from={_week_iso(-2)}&to={_week_iso(-1)}"
    summary = _authed().get(f"/api/dashboard/timesheets/summary?{span}").json()
    rows = _rows(_authed().get(f"/api/dashboard/timesheets.csv?{span}").text)[1:]
    line_total = sum(float(row[16]) for row in rows)  # "Line total" column
    assert round(line_total, 2) == summary["totals"]["logged"]


def test_a_fresh_punch_in_a_newer_week_than_any_entry_is_not_hidden():
    """
    Clocking in creates a clock event but no timesheet entry. The dashboard used to
    open on the latest week with ENTRIES, so today's punch sat in a week the Clock
    tab never showed and looked unrecorded.
    """
    newer = _week_iso(0)  # this week: it has no entries yet, last week does
    punch_day = date.today().isoformat()
    conn = tdb.get_connection()
    try:
        with conn:
            conn.execute("DELETE FROM entries WHERE week_start >= ?", (newer,))
            conn.execute(
                "INSERT INTO clock_events (employee, work_date, clock_in, clock_out, no_lunch, duration, updated_at) "
                "VALUES ('Alpha', ?, ?, NULL, 0, NULL, ?)",
                (punch_day, punch_day + "T08:00:00", punch_day + "T08:00:00"),
            )
    finally:
        conn.close()
    c = _authed()
    assert c.get("/api/dashboard/timesheets").json()["week_start"] == newer
    rows = c.get(f"/api/dashboard/clock?week={newer}").json()["rows"]
    assert any(r["employee"] == "Alpha" and r["open"] for r in rows)


def test_csv_blank_not_zero_and_employee_id_header():
    rows = _rows(_authed().get(f"/api/dashboard/timesheets.csv?from={_week_iso(-2)}&to={_week_iso(0)}").text)
    header = rows[0]
    assert "Employee ID" in header and "Access contact id" not in header
    day_cols = [header.index(d) for d in ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")]
    cells = [row[i] for row in rows[1:] for i in day_cols]
    assert "0" not in cells and "0.0" not in cells        # nothing entered is blank, never 0
    assert any(c for c in cells)                          # real hours are still there
