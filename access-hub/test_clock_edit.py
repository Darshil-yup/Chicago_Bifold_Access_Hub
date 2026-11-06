"""An admin can correct, add and clear clock-in / clock-out for themself and for others, this week and earlier weeks; others cannot."""
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import timeoff_testkit as kit
from main import app
from Timesheet import auth, db as tdb

client = TestClient(app)
ADMIN, WORKER, SUPER = "Ada Admin", "Wes Worker", "Sue Super"
TODAY = date.today()
LAST_MONTH = TODAY - timedelta(days=40)


def _hdr(name):
    c = tdb.get_connection()
    try:
        role = c.execute("SELECT role FROM employees WHERE name = ?", (name,)).fetchone()["role"]
    finally:
        c.close()
    return {"Authorization": "Bearer " + auth.make_token(name, role)}


def _put(as_user, day, **body):
    return client.put("/api/timesheet/clock/day", headers=_hdr(as_user), json={"work_date": day.isoformat(), **body})


def _punch(employee, day):
    c = tdb.get_connection()
    try:
        r = c.execute("SELECT * FROM clock_events WHERE employee = ? AND work_date = ?", (employee, day.isoformat())).fetchone()
        return dict(r) if r else None
    finally:
        c.close()


@pytest.fixture(autouse=True)
def setup():
    kit.add_login(ADMIN, role="admin", emp_id="CE1")
    kit.add_login(WORKER, role="employee", emp_id="CE2")
    kit.add_login(SUPER, role="supervisor", emp_id="CE3")
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM clock_events WHERE employee IN (?,?,?)", (ADMIN, WORKER, SUPER))
    c.close()
    yield
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM clock_events WHERE employee IN (?,?,?)", (ADMIN, WORKER, SUPER))
        c.execute("DELETE FROM employees WHERE emp_id IN ('CE1','CE2','CE3')")
    c.close()


def test_the_admin_adds_a_punch_for_someone_else_this_week():
    r = _put(ADMIN, TODAY, employee=WORKER, clock_in="07:00", clock_out="15:30")
    assert r.status_code == 200, r.text
    assert r.json()["hours"] == 8.0
    row = _punch(WORKER, TODAY)
    assert row["clock_in"].endswith("07:00:00") and row["clock_out"].endswith("15:30:00") and row["no_lunch"] == 0


def test_the_admin_corrects_a_punch_in_an_earlier_week_and_it_is_worked_out_again():
    assert _put(ADMIN, LAST_MONTH, employee=WORKER, clock_in="07:00", clock_out="15:30").status_code == 200
    r = _put(ADMIN, LAST_MONTH, employee=WORKER, clock_out="16:00", no_lunch=True)
    assert r.status_code == 200 and r.json()["hours"] == 9.0
    assert _punch(WORKER, LAST_MONTH)["clock_in"].endswith("07:00:00")                 # what was not sent is kept


def test_the_admin_edits_their_own_punch_too():
    assert _put(ADMIN, LAST_MONTH, clock_in="08:00", clock_out="12:00", no_lunch=True).status_code == 200
    assert _punch(ADMIN, LAST_MONTH)["duration"] == 4.0


def test_a_time_can_be_cleared_to_reopen_a_punch():
    _put(ADMIN, TODAY, employee=WORKER, clock_in="07:00", clock_out="15:30")
    r = _put(ADMIN, TODAY, employee=WORKER, clock_out="")
    assert r.status_code == 200 and r.json()["clock_out"] is None and r.json()["hours"] is None


def test_a_plain_worker_cannot_change_clock_times_even_their_own():
    assert _put(WORKER, TODAY, clock_in="07:00", clock_out="15:30").status_code == 403
    assert _put(WORKER, TODAY, employee=ADMIN, clock_in="07:00").status_code == 403
    assert _punch(WORKER, TODAY) is None


def test_a_supervisor_can_see_but_not_edit_unless_the_admin_grants_it():
    assert _put(SUPER, TODAY, employee=WORKER, clock_in="07:00", clock_out="15:00").status_code == 403
    c = tdb.get_connection()
    with c:        # the admin grants this one supervisor the right to edit others' clock, current week only
        c.execute("INSERT OR REPLACE INTO access_overrides (employee, resource, permission, allow_self, allow_others) VALUES (?, 'ClockLog', 'EditCurrent', 0, 1)", (SUPER,))
    c.close()
    try:
        assert _put(SUPER, TODAY, employee=WORKER, clock_in="07:00", clock_out="15:00").status_code == 200
        assert _put(SUPER, LAST_MONTH, employee=WORKER, clock_in="07:00", clock_out="15:00").status_code == 403       # earlier weeks need the other box
    finally:
        c = tdb.get_connection()
        with c:
            c.execute("DELETE FROM access_overrides WHERE employee = ?", (SUPER,))
        c.close()


def test_bad_input_is_refused_cleanly():
    assert _put(ADMIN, TODAY, employee=WORKER, clock_in="25:99", clock_out="07:00").status_code == 422
    assert _put(ADMIN, TODAY, employee=WORKER, clock_in="15:00", clock_out="07:00").status_code == 422            # out before in
    assert _put(ADMIN, TODAY, employee=WORKER, clock_in="", clock_out="").status_code == 422                       # nothing at all
    assert _put(ADMIN, TODAY, employee="Nobody Here", clock_in="07:00").status_code == 404
    assert client.put("/api/timesheet/clock/day", headers=_hdr(ADMIN), json={"work_date": "nope"}).status_code in (422,)


def test_the_page_gets_the_new_caps():
    me = client.get("/api/timesheet/auth/me", headers=_hdr(ADMIN)).json()
    assert me["caps"]["edit_self_clock"] is True and me["caps"]["edit_others_clock"] is True
    me = client.get("/api/timesheet/auth/me", headers=_hdr(WORKER)).json()
    assert me["caps"]["edit_self_clock"] is False and me["caps"]["edit_others_clock"] is False
