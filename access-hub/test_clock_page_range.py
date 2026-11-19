"""
The dashboard Clock page: with blank dates it lists THIS week (Sunday through today), says so, offers
Today / This week / Last 30 days, and summarises what it lists. The range is decided by the Hub (the
server's calendar day), never by the viewer's browser or by whichever week the Timesheets tab last showed.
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


@pytest.fixture(autouse=True)
def _seed(monkeypatch):
    tdb.init_db()
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_SECRET", "fixed-test-secret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])
    today = date.today()
    conn = tdb.get_connection()
    try:
        with conn:
            conn.execute("DELETE FROM clock_events")
            rows = [
                ("Alpha", today, 8.0, True),                         # today, closed
                ("Bravo", today, None, False),                       # today, still on the clock
                ("Alpha", weeks.week_start(today) - timedelta(days=3), 7.5, True),   # last week
                ("Alpha", today - timedelta(days=45), 6.0, True),    # outside 30 days
            ]
            for i, (emp, day, dur, closed) in enumerate(rows, 7000):
                d = day.isoformat()
                conn.execute(
                    "INSERT INTO clock_events (id, employee, work_date, clock_in, clock_out, no_lunch, duration, updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (i, emp, d, d + "T08:00:00", d + "T16:00:00" if closed else None, 0, dur, d + "T00:00:00"))
    finally:
        conn.close()
    yield


def _client() -> TestClient:
    cookie, _ = dashboard_auth.make_cookie_value()
    c = TestClient(app)
    c.cookies.set(dashboard_auth.COOKIE_NAME, cookie)
    return c


def _get(qs=""):
    r = _client().get("/api/dashboard/clock" + qs)
    assert r.status_code == 200, r.text
    return r.json()


def _authed_csv(qs):
    return _client().get("/api/dashboard/clock.csv" + qs)


def test_blank_range_is_this_week_sunday_through_today():
    d = _get()
    today = date.today()
    assert d["week_start"] == weeks.week_start(today).isoformat()
    assert d["week_end"] == today.isoformat()
    assert d["today"] == today.isoformat()
    assert {r["employee"] for r in d["rows"]} == {"Alpha", "Bravo"} and len(d["rows"]) == 2   # last week's punch is not in it


def test_explicit_week_still_means_the_whole_week():
    wk = weeks.week_start(date.today())
    d = _get(f"?week={wk.isoformat()}")
    assert d["week_end"] == (wk + timedelta(days=6)).isoformat()


def test_preset_today():
    d = _get("?preset=today")
    assert d["week_start"] == d["week_end"] == date.today().isoformat() and d["range"] is True
    assert len(d["rows"]) == 2


def test_preset_week_and_last30():
    today = date.today()
    assert _get("?preset=week")["week_start"] == weeks.week_start(today).isoformat()
    d = _get("?preset=last30")
    assert d["week_start"] == (today - timedelta(days=29)).isoformat() and d["week_end"] == today.isoformat()
    assert len(d["rows"]) == 3          # the 45-day-old punch stays out


def test_unknown_preset_falls_back_to_this_week_and_explicit_dates_win():
    assert _get("?preset=nonsense")["week_start"] == weeks.week_start(date.today()).isoformat()
    y = (date.today() - timedelta(days=1)).isoformat()
    assert _get(f"?preset=today&from={y}&to={y}")["week_start"] == y


def test_summary_counts_punches_people_hours_and_open():
    s = _get()["summary"]
    assert s == {"punches": 2, "people": 2, "hours": 8.0, "open": 1}
    s = _get("?preset=last30")["summary"]
    assert s["punches"] == 3 and s["people"] == 2 and s["hours"] == 15.5 and s["open"] == 1


def test_summary_of_an_empty_range_is_zeros():
    y = (date.today() - timedelta(days=400)).isoformat()
    d = _get(f"?from={y}&to={y}")
    assert d["rows"] == [] and d["summary"] == {"punches": 0, "people": 0, "hours": 0.0, "open": 0}


def test_csv_follows_the_same_blank_range_and_preset():
    assert len(_authed_csv("").text.strip().splitlines()) == 1 + 2
    assert len(_authed_csv("?preset=last30").text.strip().splitlines()) == 1 + 3
