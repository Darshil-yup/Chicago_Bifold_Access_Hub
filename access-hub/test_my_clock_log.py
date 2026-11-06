"""A worker's own clock log: their punches, a day a line, last 90 days by default, never someone else's."""
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import timeoff_testkit as kit
from main import app
from Timesheet import auth, db as tdb, weeks

client = TestClient(app)
ME, OTHER = "Mia Clocklog", "Omar Clocklog"
TODAY = date.today()


def _hdr(name, role="employee"):
    return {"Authorization": "Bearer " + auth.make_token(name, role)}


def _punch(name, day, cin="07:00:00", cout="15:30:00", hours=8.0, no_lunch=0):
    c = tdb.get_connection()
    with c:
        nid = c.execute("SELECT COALESCE(MAX(id),0)+1 FROM clock_events").fetchone()[0]
        c.execute("INSERT INTO clock_events (id, employee, work_date, clock_in, clock_out, no_lunch, duration, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                  (nid, name, day.isoformat(), f"{day.isoformat()}T{cin}" if cin else None, f"{day.isoformat()}T{cout}" if cout else None,
                   no_lunch, hours, "2026-01-01T00:00:00"))
    c.close()


@pytest.fixture(autouse=True)
def setup():
    kit.add_login(ME, emp_id="CL1")
    kit.add_login(OTHER, emp_id="CL2")
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM clock_events WHERE employee IN (?,?)", (ME, OTHER))
    c.close()
    yield
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM clock_events WHERE employee IN (?,?)", (ME, OTHER))
        c.execute("DELETE FROM employees WHERE emp_id IN ('CL1','CL2')")
    c.close()


def test_it_lists_my_punches_newest_first_with_a_week_total():
    d1, d2 = TODAY - timedelta(days=1), TODAY - timedelta(days=2)
    _punch(ME, d1)
    _punch(ME, d2, hours=7.5)
    _punch(OTHER, d1)
    r = client.get("/api/timesheet/clock/mine", headers=_hdr(ME))
    assert r.status_code == 200
    body = r.json()
    assert [x["date"] for x in body["rows"]] == [d1.isoformat(), d2.isoformat()]
    assert all(x["weekday"] for x in body["rows"]) and body["days"] == 2
    assert body["total_hours"] == round(sum(body["week_totals"].values()), 2)
    assert body["to"] == TODAY.isoformat() and body["from"] == (TODAY - timedelta(days=90)).isoformat()


def test_the_default_range_is_ninety_days_and_a_wider_range_can_be_asked_for():
    old = TODAY - timedelta(days=200)
    _punch(ME, old)
    assert client.get("/api/timesheet/clock/mine", headers=_hdr(ME)).json()["days"] == 0
    wide = client.get(f"/api/timesheet/clock/mine?from={old.isoformat()}&to={TODAY.isoformat()}", headers=_hdr(ME)).json()
    assert wide["days"] == 1 and wide["clamped"] is False


def test_a_worker_cannot_read_someone_elses_log():
    _punch(OTHER, TODAY - timedelta(days=1))
    r = client.get(f"/api/timesheet/clock/mine?employee={OTHER}", headers=_hdr(ME))
    assert r.status_code == 403


def test_an_open_punch_is_marked_still_in():
    _punch(ME, TODAY, cout=None, hours=None)
    row = client.get("/api/timesheet/clock/mine", headers=_hdr(ME)).json()["rows"][0]
    assert row["open"] is True and row["clock_out"] is None


def test_reversed_dates_are_put_in_order_and_junk_is_refused():
    ok = client.get(f"/api/timesheet/clock/mine?from={TODAY.isoformat()}&to={(TODAY - timedelta(days=5)).isoformat()}", headers=_hdr(ME))
    assert ok.status_code == 200 and ok.json()["from"] < ok.json()["to"]
    assert client.get("/api/timesheet/clock/mine?from=nope", headers=_hdr(ME)).status_code == 400
