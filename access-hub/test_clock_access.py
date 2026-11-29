"""Clock punches recorded in Access reach the Hub's clock log, and a punch still waiting to be filed is not overwritten."""
import json
from datetime import date

import pytest

import clock_access
import timeoff_testkit as kit
from database import get_db_connection
from Timesheet import db as tdb

NAME = "Zed Clockman"
CID = 987001
DAY = "2026-10-12"


def _punch(**kw):
    base = {"contact_id": CID, "work_date": DAY, "clock_in": f"{DAY}T07:00:00", "clock_out": f"{DAY}T15:30:00", "no_lunch": 0,
            "duration": 8.0, "source": "T_TimeSheetClocking"}
    base.update(kw)
    return base


def _events():
    c = tdb.get_connection()
    try:
        return [dict(r) for r in c.execute("SELECT * FROM clock_events WHERE employee = ? ORDER BY work_date", (NAME,))]
    finally:
        c.close()


@pytest.fixture(autouse=True)
def setup():
    clock_access._last_full = 0.0
    kit.add_login(NAME, contact_id=CID, emp_id="ZC1")
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM clock_events WHERE employee = ?", (NAME,))
    c.close()
    q = get_db_connection()
    with q:
        q.execute("DELETE FROM pending_transactions WHERE transaction_type = 'clock' AND employee_name = ?", (NAME,))
    q.close()
    yield
    clock_access.set_backend(None)


def test_a_punch_made_in_access_appears_in_the_hub():
    clock_access.set_backend(clock_access.MemoryBackend([_punch()]))
    res = clock_access.sync_cache()
    assert res["added"] == 1 and res["unmapped"] == 0
    ev = _events()
    assert len(ev) == 1 and ev[0]["clock_in"].startswith(f"{DAY}T07:00") and ev[0]["duration"] == 8.0


def test_access_wins_when_the_times_differ_and_a_second_pull_changes_nothing():
    clock_access.set_backend(clock_access.MemoryBackend([_punch()]))
    clock_access.sync_cache()
    c = tdb.get_connection()
    with c:
        c.execute("UPDATE clock_events SET clock_out = ?, duration = 1, updated_at = '2020-01-01T00:00:00' WHERE employee = ?", (f"{DAY}T09:00:00", NAME))
    c.close()
    res = clock_access.sync_cache()
    assert res["updated"] == 1
    assert _events()[0]["clock_out"].startswith(f"{DAY}T15:30") and _events()[0]["duration"] == 8.0
    assert clock_access.sync_cache()["unchanged"] == 1


def test_a_day_waiting_in_the_queue_is_left_alone():
    q = get_db_connection()
    with q:
        q.execute("INSERT INTO pending_transactions (transaction_type, payload, employee_name, synced) VALUES ('clock', ?, ?, 0)",
                  (json.dumps({"work_date": DAY, "employee": NAME}), NAME))
    q.close()
    clock_access.set_backend(clock_access.MemoryBackend([_punch()]))
    res = clock_access.sync_cache()
    assert res["waiting"] == 1 and res["added"] == 0 and _events() == []


def test_someone_with_no_linked_worker_is_counted_not_lost():
    clock_access.set_backend(clock_access.MemoryBackend([_punch(contact_id=111222)]))
    res = clock_access.sync_cache()
    assert res["unmapped"] == 1 and _events() == []


def test_access_down_changes_nothing():
    be = clock_access.MemoryBackend([_punch()])
    be.down = True
    clock_access.set_backend(be)
    assert clock_access.sync_cache() is None and _events() == []


def test_the_since_date_limits_what_is_read():
    clock_access.set_backend(clock_access.MemoryBackend([_punch(), _punch(work_date="2026-01-05", clock_in="2026-01-05T07:00:00", clock_out="2026-01-05T15:00:00")]))
    res = clock_access.sync_cache(since=date(2026, 10, 1))
    assert res["read"] == 1


def test_a_missing_duration_is_worked_out_with_the_lunch_rule():
    clock_access.set_backend(clock_access.MemoryBackend([_punch(duration=None)]))
    clock_access.sync_cache()
    assert _events()[0]["duration"] == 8.0           # 07:00-15:30 less the 30 minute lunch


def test_after_the_first_full_read_only_recent_days_are_looked_at_until_the_daily_full_read():
    old = _punch(work_date="2024-03-04", clock_in="2024-03-04T07:00:00", clock_out="2024-03-04T15:30:00")
    clock_access.set_backend(clock_access.MemoryBackend([old]))
    assert clock_access.sync_cache()["read"] == 1                 # the first read is the whole history
    assert clock_access.sync_cache()["read"] == 0                 # then only the last 120 days
    assert clock_access.sync_cache(full=True)["read"] == 1        # and a full read can always be asked for
