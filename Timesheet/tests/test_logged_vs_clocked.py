"""A worker cannot log more job hours on a day than the clock shows for that day (meeting of 3 Nov 2026).

The comparison is with the clocked time rounded to the nearest 15 minutes (the figure paid hours use), Time Off lines are not
counted, a save may keep or lower hours that are already stored but never add to them, and `TS_LIMIT_LOGGED_TO_CLOCKED=0`
turns the rule off.
"""
from datetime import date

import pytest

from Timesheet import auth, db as tdb, timesheets

WEEK = date(2026, 9, 27)           # a Sunday; Mon 28 Sep is the worked day
LATER = date(2026, 10, 12)         # "today" when the week is in the past
WED = date(2026, 9, 30)            # "today" when the week is this one
MON = date(2026, 9, 28)


@pytest.fixture()
def seeded(tmp_path, monkeypatch):
    monkeypatch.setenv("TS_LIMIT_LOGGED_TO_CLOCKED", "1")
    path = str(tmp_path / "timesheet.db")
    monkeypatch.setattr(tdb, "DB_PATH", path)
    tdb.init_db(path)
    conn = tdb.get_connection(path)
    with conn:
        conn.execute("INSERT INTO employees (emp_id, name, pin_hash, role, active) VALUES ('CL','Chris',?, 'employee',1)",
                     (auth.hash_secret("8026"),))
        conn.execute("INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) "
                     "VALUES (14,'D&M','Overhead','D&M: Overhead','OVHD',1)")
        conn.execute("INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) "
                     "VALUES (15,'D&M','Time Off','D&M: Time Off','PTO',1)")
        conn.execute("INSERT INTO service_items (type, item, position) VALUES ('OVHD','Shop Work',0)")
        conn.execute("INSERT INTO service_items (type, item, position) VALUES ('OVHD','Inventory',1)")
        conn.execute("INSERT INTO service_items (type, item, position) VALUES ('PTO','P.T.O.',0)")
    conn.close()


def _punch(day, cin="07:00:00", cout="15:30:00", duration=8.0, no_lunch=0):
    conn = tdb.get_connection()
    with conn:
        conn.execute("INSERT INTO clock_events (employee, work_date, clock_in, clock_out, no_lunch, duration, updated_at) "
                     "VALUES ('Chris',?,?,?,?,?,'x')",
                     (day.isoformat(), f"{day.isoformat()}T{cin}" if cin else None, f"{day.isoformat()}T{cout}" if cout else None,
                      no_lunch, duration))
    conn.close()


def _row(**kw):
    return {"id": "", "job": "Overhead", "service_item": "Shop Work", "notes": "", "status": "", "mon": 8, **kw}


@pytest.mark.parametrize("clocked,logged", [(7.96, 8.0), (7.39, 7.5), (8.0, 8.0), (8.05, 8.0), (7.65, 7.75), (4.0, 3.5)])
def test_logging_up_to_the_clocked_time_rounded_to_a_quarter_hour_saves(seeded, clocked, logged):
    _punch(MON, duration=clocked)
    timesheets.save_week("Chris", WEEK, [_row(mon=logged)], today=LATER)
    assert timesheets.load_week("Chris", WEEK)["logged_daily"]["mon"] == logged


@pytest.mark.parametrize("clocked,logged,cap", [(7.39, 8.0, "7.50"), (7.9, 8.25, "8.00"), (1.06, 6.0, "1.00"), (4.0, 4.25, "4.00")])
def test_logging_more_than_the_clock_is_refused_with_the_figures_on_the_row(seeded, clocked, logged, cap):
    _punch(MON, duration=clocked)
    with pytest.raises(timesheets.ValidationError) as e:
        timesheets.save_week("Chris", WEEK, [_row(mon=logged)], today=LATER)
    msg = e.value.rows[0]
    assert "Monday" in msg and f"{logged:.2f}" in msg and f"only {cap} h clocked" in msg
    assert timesheets.load_week("Chris", WEEK)["rows"] == []            # nothing was saved


def test_a_past_day_with_no_punch_is_refused(seeded):
    with pytest.raises(timesheets.ValidationError) as e:
        timesheets.save_week("Chris", WEEK, [_row()], today=LATER)
    assert "no clock record" in e.value.rows[0] and "Monday" in e.value.rows[0]


def test_a_past_day_with_a_clock_in_but_no_clock_out_is_refused(seeded):
    _punch(MON, cout=None, duration=None)
    with pytest.raises(timesheets.ValidationError) as e:
        timesheets.save_week("Chris", WEEK, [_row()], today=LATER)
    assert "clock-out" in e.value.rows[0]


def test_today_is_not_checked_while_the_worker_is_still_clocked_in(seeded):
    _punch(WED, cout=None, duration=None)
    timesheets.save_week("Chris", WEEK, [_row(mon=0, wed=8)], today=WED)
    assert timesheets.load_week("Chris", WEEK)["logged_daily"]["wed"] == 8


def test_today_with_no_punch_at_all_is_refused(seeded):
    with pytest.raises(timesheets.ValidationError) as e:
        timesheets.save_week("Chris", WEEK, [_row(mon=0, wed=8)], today=WED)
    assert "Wednesday" in e.value.rows[0] and "no clock record" in e.value.rows[0]


def test_time_off_lines_are_not_counted_against_the_clock(seeded):
    _punch(MON, duration=4.0)
    rows = [_row(mon=4), _row(job="Time Off", service_item="P.T.O.", mon=4)]
    timesheets.save_week("Chris", WEEK, rows, today=LATER)
    assert timesheets.load_week("Chris", WEEK)["logged_daily"]["mon"] == 8


def test_two_lines_on_one_day_are_added_together_and_both_are_flagged(seeded):
    _punch(MON, duration=6.0)
    rows = [_row(mon=4), _row(service_item="Inventory", mon=4)]
    with pytest.raises(timesheets.ValidationError) as e:
        timesheets.save_week("Chris", WEEK, rows, today=LATER)
    assert sorted(e.value.rows) == [0, 1] and "8.00" in e.value.rows[0] and "only 6.00 h clocked" in e.value.rows[0]


def test_other_days_with_nothing_logged_are_not_checked(seeded):
    _punch(MON, duration=8.0)
    timesheets.save_week("Chris", WEEK, [_row()], today=LATER)           # Tuesday to Saturday have no punches and no hours


def test_a_week_already_over_the_clock_can_be_resaved_kept_or_lowered_but_not_raised(seeded, monkeypatch):
    _punch(MON, duration=1.06)
    monkeypatch.setenv("TS_LIMIT_LOGGED_TO_CLOCKED", "0")
    timesheets.save_week("Chris", WEEK, [_row(mon=6)], today=LATER)       # history from before the rule
    monkeypatch.setenv("TS_LIMIT_LOGGED_TO_CLOCKED", "1")
    saved = timesheets.load_week("Chris", WEEK)["rows"][0]
    timesheets.save_week("Chris", WEEK, [saved], today=LATER)             # unchanged: fine
    timesheets.save_week("Chris", WEEK, [dict(saved, mon=5)], today=LATER)  # lowered: fine
    with pytest.raises(timesheets.ValidationError):
        timesheets.save_week("Chris", WEEK, [dict(saved, mon=5.5)], today=LATER)   # raised: refused


def test_the_rule_can_be_switched_off(seeded, monkeypatch):
    monkeypatch.setenv("TS_LIMIT_LOGGED_TO_CLOCKED", "0")
    timesheets.save_week("Chris", WEEK, [_row()], today=LATER)
    assert timesheets.load_week("Chris", WEEK)["logged_daily"]["mon"] == 8


def test_an_administrative_save_can_skip_the_rule(seeded):
    timesheets.save_week("Chris", WEEK, [_row()], today=LATER, limit_to_clock=False)
    assert timesheets.load_week("Chris", WEEK)["logged_daily"]["mon"] == 8


def _route_client():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from Timesheet.routes import router

    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def _today_body(hours=8):
    from Timesheet import weeks
    today = date.today()
    col = tdb.DAY_COLUMNS[(today - weeks.week_start(today)).days]
    return {"employee": "Chris", "week_start": weeks.week_start(today).isoformat(),
            "rows": [_row(**{"mon": 0, col: hours})]}, col  # col is "mon" on a Monday, so merge instead of passing mon twice


def test_through_the_save_route_a_worker_gets_a_422_with_the_row_messages_and_nothing_is_saved(seeded):
    client = _route_client()
    token = client.post("/api/timesheet/auth/login", json={"name": "Chris", "pin": "8026"}).json()["token"]
    body, col = _today_body()
    r = client.put("/api/timesheet/week", headers={"Authorization": f"Bearer {token}"}, json=body)
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["message"] == "Fix the highlighted rows before saving." and "no clock record" in detail["rows"]["0"]
    from Timesheet import timesheets as ts, weeks
    assert ts.load_week("Chris", weeks.week_start(date.today()))["rows"] == []


def test_through_the_save_route_an_administrative_direct_save_skips_the_rule(seeded):
    tdb.set_setting("admin_password_hash", auth.hash_secret("CBF@2021"))
    client = _route_client()
    token = client.post("/api/timesheet/auth/login", json={"name": "Chris", "pin": "8026"}).json()["token"]
    admin = client.post("/api/timesheet/auth/admin", json={"password": "CBF@2021"},
                        headers={"Authorization": f"Bearer {token}"}).json()["token"]
    body, col = _today_body()
    r = client.put("/api/timesheet/week?direct=true", headers={"Authorization": f"Bearer {admin}"}, json=body)
    assert r.status_code == 200, r.text


def test_other_validation_messages_win_over_the_clock_message(seeded):
    _punch(MON, duration=2.0)
    with pytest.raises(timesheets.ValidationError) as e:
        timesheets.save_week("Chris", WEEK, [_row(service_item="")], today=LATER)
    assert e.value.rows[0] == "Select a service item"
