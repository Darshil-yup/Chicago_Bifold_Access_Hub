"""Clocked (exact), time-off and paid hours on the timesheet week."""
from datetime import date

import pytest

from Timesheet import db as tdb, timesheets

WEEK = date(2026, 10, 4)  # a Sunday; Mon 5 Oct is the worked day


@pytest.fixture
def worker():
    tdb.init_db()
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM clock_events"); c.execute("DELETE FROM entries")
        c.execute("DELETE FROM employees WHERE emp_id = 'PH'")
        c.execute("INSERT INTO employees (emp_id, name, role, active, contact_id) VALUES ('PH','Paid Tester','employee',1,1)")
    c.close()
    yield "Paid Tester"


def _punch(name, day, cin, cout, no_lunch=0, duration=None):
    c = tdb.get_connection()
    with c:
        c.execute("INSERT INTO clock_events (employee, work_date, clock_in, clock_out, no_lunch, duration, updated_at) "
                  "VALUES (?,?,?,?,?,?,'x')", (name, day, cin, cout, no_lunch, duration))
    c.close()


def _line(name, job, item, **days):
    c = tdb.get_connection()
    cols = {d: 0.0 for d in tdb.DAY_COLUMNS}; cols.update(days)
    with c:
        c.execute("INSERT INTO entries (id, employee, job, service_item, notes, sun, mon, tue, wed, thu, fri, sat, total, "
                  "week_start, week_no, year, status, created_at, updated_at) VALUES (?,?,?,?, '', ?,?,?,?,?,?,?, ?, ?, 41, 2026, '', 'x','x')",
                  (f"{name}{job}{item}", name, job, item, *[cols[d] for d in tdb.DAY_COLUMNS], sum(cols.values()), WEEK.isoformat()))
    c.close()


def test_clocked_is_exact_and_paid_uses_the_grace(worker):
    # 07:02 -> 15:24 less lunch = 7:52, inside the 7:46-7:52 grace -> pay counts 7.75 (the worker logged a full 8.00)
    _punch(worker, "2026-10-05", "2026-10-05T07:02:00", "2026-10-05T15:24:00", duration=7.75)
    _line(worker, "Overhead", "Shop Work", mon=8)
    w = timesheets.load_week(worker, WEEK)
    assert w["clocked_daily"]["mon"] == 7.87        # exact, not 7.75
    assert w["paid_daily"]["mon"] == 7.75


def test_paid_time_off_adds_to_paid_and_unpaid_does_not(worker):
    _punch(worker, "2026-10-05", "2026-10-05T07:00:00", "2026-10-05T11:30:00", no_lunch=1, duration=4.5)
    _line(worker, "Overhead", "Shop Work", mon=4.5)
    _line(worker, "Time Off", "P.T.O.", mon=2)
    _line(worker, "Time Off", "Sick", mon=1)
    _line(worker, "Time Off", "Auth. T.O.", mon=0.5)
    _line(worker, "Time Off", "Unpaid", mon=3)
    w = timesheets.load_week(worker, WEEK)
    assert w["paid_time_off_daily"]["mon"] == 3.5
    assert w["unpaid_daily"]["mon"] == 3
    assert w["paid_daily"]["mon"] == 8.0            # 4.5 clocked + 3.5 paid time off
    assert w["paid_total"] == 8.0


def test_other_jobs_named_like_time_off_items_do_not_count(worker):
    _line(worker, "Some Project", "Sick", mon=5)
    w = timesheets.load_week(worker, WEEK)
    assert w["paid_time_off_daily"]["mon"] == 0 and w["unpaid_daily"]["mon"] == 0


def test_multi_worker_view_has_per_worker_paid_hours(worker):
    _punch(worker, "2026-10-05", "2026-10-05T07:00:00", "2026-10-05T15:30:00", duration=8.0)
    _line(worker, "Overhead", "Shop Work", mon=8)
    _line(worker, "Time Off", "Unpaid", tue=2)
    w = timesheets.load_week("__all__", WEEK)
    me = w["by_employee"][worker]
    assert me["paid_daily"]["mon"] == 8.0 and me["unpaid_daily"]["tue"] == 2 and me["paid_total"] == 8.0


def test_paid_is_the_lesser_of_logged_and_clocked(worker):
    # Wed 7 Oct: logged 8.00, clocked 8.05 -> paid 8.00 (the client's example)
    _punch(worker, "2026-10-07", "2026-10-07T06:56:00", "2026-10-07T15:29:00", duration=8.05)
    _line(worker, "Overhead", "Shop Work", wed=8)
    w = timesheets.load_week(worker, WEEK)
    assert w["clocked_daily"]["wed"] == 8.05 and w["logged_daily"]["wed"] == 8 and w["paid_daily"]["wed"] == 8.0
    # Thu 8 Oct: logged 8.00, clocked 7.5 -> paid 7.5
    _punch(worker, "2026-10-08", "2026-10-08T07:00:00", "2026-10-08T14:30:00", no_lunch=1, duration=7.5)
    _line(worker, "Overhead", "Inventory", thu=8)
    w = timesheets.load_week(worker, WEEK)
    assert w["paid_daily"]["thu"] == 7.5
    assert w["paid_total"] == 15.5


def test_a_day_with_only_a_punch_or_only_logged_hours_pays_no_work_hours(worker):
    _punch(worker, "2026-10-05", "2026-10-05T07:00:00", "2026-10-05T15:30:00", duration=8.0)       # clocked, nothing logged
    _line(worker, "Overhead", "Shop Work", tue=8)                                                    # logged, no punch
    w = timesheets.load_week(worker, WEEK)
    assert w["paid_daily"]["mon"] == 0 and w["paid_daily"]["tue"] == 0


def test_time_off_lines_are_not_work_when_the_lesser_is_taken(worker):
    # logged 8.00 in total = 5.50 work + 2.50 paid time off; clocked 5.75 -> work paid min(5.5, 5.75) = 5.5, plus 2.5 time off = 8.0
    _punch(worker, "2026-10-05", "2026-10-05T07:00:00", "2026-10-05T13:15:00", duration=5.75)
    _line(worker, "Overhead", "Shop Work", mon=5.5)
    _line(worker, "Time Off", "P.T.O.", mon=2.5)
    w = timesheets.load_week(worker, WEEK)
    assert w["logged_daily"]["mon"] == 8.0 and w["paid_daily"]["mon"] == 8.0
    # unpaid leave in the logged total must not be counted as work either
    _line(worker, "Time Off", "Unpaid", mon=2)
    w = timesheets.load_week(worker, WEEK)
    assert w["paid_daily"]["mon"] == 8.0 and w["unpaid_daily"]["mon"] == 2


def test_multi_worker_paid_uses_the_same_rule(worker):
    _punch(worker, "2026-10-07", "2026-10-07T06:56:00", "2026-10-07T15:29:00", duration=8.05)
    _line(worker, "Overhead", "Shop Work", wed=8)
    w = timesheets.load_week("__all__", WEEK)
    assert w["by_employee"][worker]["paid_daily"]["wed"] == 8.0 and w["paid_daily"]["wed"] == 8.0


# ── paid hours are rounded to the nearest 15 minutes, per day (meeting of 3 Nov 2026) ──────────────────────────────

@pytest.mark.parametrize("clocked,logged,paid", [
    (7.96, 8.0, 8.0),       # 7:58 worked  -> 8.00
    (7.39, 7.5, 7.5),       # 7:23         -> 7.50
    (7.69, 8.0, 7.75),      # 7:41         -> 7.75
    (7.65, 8.0, 7.75),      # 7:39: below the old 7:46 grace, the rounding still gives 7.75
    (7.88, 8.0, 8.0),       # 7:53 (just over the target) -> 8.00
    (1.06, 6.0, 1.0),       # a short clock day against many logged hours: pays what was clocked, to the quarter hour
    (0.17, 8.0, 0.25),
    (0.1, 8.0, 0.0),        # under 7.5 minutes rounds down to nothing
])
def test_paid_hours_are_rounded_to_the_nearest_quarter_hour(worker, clocked, logged, paid):
    _punch(worker, "2026-10-05", "2026-10-05T07:00:00", "2026-10-05T15:30:00", duration=clocked)
    _line(worker, "Overhead", "Shop Work", mon=logged)
    w = timesheets.load_week(worker, WEEK)
    assert w["paid_daily"]["mon"] == paid
    assert w["clocked_daily"]["mon"] == 8.0         # "Clocked" keeps showing the exact punch-to-punch time, never the rounded pay


def test_the_whole_day_is_rounded_including_paid_time_off(worker):
    # 1.00 worked + 0.39 paid time off = 1.39 -> 1.50 (the figure from the meeting)
    _punch(worker, "2026-10-05", "2026-10-05T07:00:00", "2026-10-05T08:30:00", no_lunch=1, duration=1.0)
    _line(worker, "Overhead", "Shop Work", mon=1.0)
    _line(worker, "Time Off", "P.T.O.", mon=0.39)
    w = timesheets.load_week(worker, WEEK)
    assert w["paid_daily"]["mon"] == 1.5


def test_values_already_on_a_quarter_hour_do_not_move(worker):
    for i, h in enumerate((7.25, 7.5, 7.75, 8.0)):
        day = f"2026-10-0{5 + i}"
        _punch(worker, day, f"{day}T07:00:00", f"{day}T15:30:00", duration=h)
        _line(worker, "Overhead", f"Item {i}", **{tdb.DAY_COLUMNS[1 + i]: 8})
    w = timesheets.load_week(worker, WEEK)
    assert [w["paid_daily"][c] for c in ("mon", "tue", "wed", "thu")] == [7.25, 7.5, 7.75, 8.0]


def test_the_week_total_is_the_sum_of_the_rounded_days(worker):
    for day, h in (("2026-10-05", 7.96), ("2026-10-06", 7.39), ("2026-10-07", 7.69)):
        _punch(worker, day, f"{day}T07:00:00", f"{day}T15:30:00", duration=h)
    _line(worker, "Overhead", "Shop Work", mon=8, tue=7.5, wed=8)
    w = timesheets.load_week(worker, WEEK)
    assert (w["paid_daily"]["mon"], w["paid_daily"]["tue"], w["paid_daily"]["wed"]) == (8.0, 7.5, 7.75)
    assert w["paid_total"] == 23.25                  # not 23.04 (the unrounded sum) and not rounded again as a week


def test_all_workers_view_rounds_each_worker_and_the_shop_total(worker):
    _punch(worker, "2026-10-05", "2026-10-05T07:00:00", "2026-10-05T15:30:00", duration=7.96)
    _line(worker, "Overhead", "Shop Work", mon=8)
    w = timesheets.load_week("__all__", WEEK)
    assert w["by_employee"][worker]["paid_daily"]["mon"] == 8.0 and w["paid_daily"]["mon"] == 8.0
    assert w["by_employee"][worker]["paid_total"] == 8.0


def test_quarter_rounding_helper():
    r = timesheets._round_quarter
    assert [r(v) for v in (0, 0.12, 0.13, 1.39, 7.25, 7.375, 7.62, 7.88, 8.0)] == [0.0, 0.0, 0.25, 1.5, 7.25, 7.5, 7.5, 8.0, 8.0]
    assert r(-0.4) == 0.0 and r(None) == 0.0         # never a negative or missing pay
