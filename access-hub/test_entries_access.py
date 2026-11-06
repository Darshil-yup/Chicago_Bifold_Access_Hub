"""Hours typed or changed straight into Access reach the Hub's timesheet; a week still on its way to Access is never overwritten."""
import json
from datetime import date, datetime, timedelta

import pytest

import entries_access as ea
import timeoff_testkit as kit
from database import get_db_connection
from Timesheet import db as tdb, weeks

NAME, CID = "Ellie Entries", 987655
WEEK = weeks.week_start(date.today() - timedelta(days=14)).isoformat()
OLD = "2020-01-05"


def _line(job="ZZ Job", item="Cutting", notes="", **days):
    base = {d: 0.0 for d in ea.DAYS}
    base.update(days)
    return {"job": job, "service_item": item, "notes": notes, "status": "", **base}


def _access_week(lines, week=WEEK, cid=CID):
    return {"contact_id": cid, "week_start": week, "key": f"{cid}_26_43", "lines": lines}


def _hub_lines(week=WEEK):
    c = tdb.get_connection()
    try:
        return [dict(r) for r in c.execute("SELECT job, service_item, notes, mon, tue, total FROM entries WHERE employee = ? AND week_start = ? ORDER BY job", (NAME, week))]
    finally:
        c.close()


def _put_hub(lines, week=WEEK, age_seconds=3600):
    c = tdb.get_connection()
    stamp = (datetime.now() - timedelta(seconds=age_seconds)).isoformat(timespec="seconds")
    with c:
        c.execute("DELETE FROM entries WHERE employee = ? AND week_start = ?", (NAME, week))
        for i, x in enumerate(lines):
            c.execute("INSERT INTO entries (id, employee, job, service_item, notes, mon, tue, total, week_start, week_no, year, status, created_at, updated_at) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (f"ZZE{i}{week}", NAME, x["job"], x["service_item"], x["notes"], x["mon"], x["tue"], x["mon"] + x["tue"],
                                                                week, 43, 2026, "", stamp, stamp))
    c.close()


@pytest.fixture(autouse=True)
def setup():
    kit.add_login(NAME, contact_id=CID, emp_id="EE1")
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM entries WHERE employee = ?", (NAME,))
    c.close()
    q = get_db_connection()
    with q:
        q.execute("DELETE FROM pending_transactions WHERE transaction_type = 'timesheet' AND employee_name = ?", (NAME,))
    q.close()
    yield
    ea.set_backend(None)
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM entries WHERE employee = ?", (NAME,))
        c.execute("DELETE FROM employees WHERE emp_id = 'EE1'")
    c.close()


def test_a_week_entered_in_access_appears_in_the_hub():
    ea.set_backend(ea.MemoryBackend([_access_week([_line(mon=8, tue=4, notes="from Access")])]))
    res = ea.sync_cache()
    assert res["adopted"] == 1
    got = _hub_lines()
    assert len(got) == 1 and got[0]["mon"] == 8 and got[0]["tue"] == 4 and got[0]["total"] == 12 and got[0]["notes"] == "from Access"


def test_an_hour_corrected_in_access_replaces_the_hubs_line():
    _put_hub([_line(mon=8)])
    ea.set_backend(ea.MemoryBackend([_access_week([_line(mon=7.5)])]))
    assert ea.sync_cache()["adopted"] == 1 and _hub_lines()[0]["mon"] == 7.5


def test_a_week_that_is_the_same_is_left_alone():
    _put_hub([_line(mon=8)])
    ea.set_backend(ea.MemoryBackend([_access_week([_line(mon=8)])]))
    res = ea.sync_cache()
    assert res["same"] == 1 and res["adopted"] == 0


def test_a_line_removed_in_access_is_removed_in_the_hub():
    _put_hub([_line(job="ZZ A", mon=4), _line(job="ZZ B", mon=4)])
    ea.set_backend(ea.MemoryBackend([_access_week([_line(job="ZZ A", mon=4)])]))
    ea.sync_cache()
    assert [x["job"] for x in _hub_lines()] == ["ZZ A"]


def test_a_week_waiting_to_be_sent_to_access_is_not_overwritten():
    _put_hub([_line(mon=8)])
    q = get_db_connection()
    with q:
        q.execute("INSERT INTO pending_transactions (transaction_type, payload, employee_name, synced) VALUES ('timesheet', ?, ?, 0)",
                  (json.dumps({"week_start": WEEK, "employee": NAME}), NAME))
    q.close()
    ea.set_backend(ea.MemoryBackend([_access_week([_line(mon=1)])]))
    res = ea.sync_cache()
    assert res["waiting"] == 1 and _hub_lines()[0]["mon"] == 8


def test_a_week_the_hub_saved_a_moment_ago_is_not_overwritten():
    _put_hub([_line(mon=8)], age_seconds=5)
    ea.set_backend(ea.MemoryBackend([_access_week([_line(mon=1)])]))
    assert ea.sync_cache()["waiting"] == 1 and _hub_lines()[0]["mon"] == 8


def test_old_weeks_and_unlinked_people_are_not_touched():
    ea.set_backend(ea.MemoryBackend([_access_week([_line(mon=8)], week=OLD), _access_week([_line(mon=8)], cid=111222)]))
    res = ea.sync_cache()
    assert res["read"] == 1 and res["unlinked"] == 1 and _hub_lines(OLD) == [] and _hub_lines() == []


def test_a_hub_week_access_does_not_have_stays():
    _put_hub([_line(mon=8)])
    ea.set_backend(ea.MemoryBackend([]))
    ea.sync_cache()
    assert _hub_lines()[0]["mon"] == 8


def test_access_down_changes_nothing():
    _put_hub([_line(mon=8)])
    be = ea.MemoryBackend([_access_week([_line(mon=1)])]); be.down = True
    ea.set_backend(be)
    assert ea.sync_cache() is None and _hub_lines()[0]["mon"] == 8


def test_an_empty_week_header_in_access_never_wipes_the_hubs_hours():
    _put_hub([_line(mon=8)])
    ea.set_backend(ea.MemoryBackend([_access_week([])]))
    res = ea.sync_cache()
    assert res["skipped"] == 1 and _hub_lines()[0]["mon"] == 8
