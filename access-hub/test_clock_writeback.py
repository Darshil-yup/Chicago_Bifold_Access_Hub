"""
Tests for the Access-is-the-record path for clock punches and timesheet weeks:
the clock writer's validation, the queue helpers, write-through behaviour when
Access is unavailable, and the timesheet.db <-> Access comparison helpers.

All hermetic: nothing here opens a real .accdb (the conftest clears
ACCESS_DB_PATH), so Access is faked where a connection would be needed.
"""
import json
from datetime import date

import pytest

import database
import sync_runner
import ts_queue
from sync_writer import write_clock_transaction
from Timesheet import db as tdb
import timesheet_reconcile as rec


@pytest.fixture(autouse=True)
def _clean_state():
    sync_runner._drop_idem_connection()
    database.init_db()
    tdb.init_db()
    qc = database.get_db_connection()
    with qc:
        qc.execute("DELETE FROM pending_transactions")
    qc.close()
    tc = tdb.get_connection()
    with tc:
        tc.execute("DELETE FROM clock_events")
        tc.execute("DELETE FROM entries")
        tc.execute("DELETE FROM employees WHERE emp_id = 'ZZ'")
        tc.execute("INSERT INTO employees (emp_id, name, role, active, contact_id) "
                   "VALUES ('ZZ', 'Clock Tester', 'employee', 1, 4242)")
    tc.close()
    yield


def _queue_rows():
    c = database.get_db_connection()
    try:
        return [dict(r) for r in c.execute("SELECT * FROM pending_transactions ORDER BY id")]
    finally:
        c.close()


def _punch_row(day="2026-09-30", cin="2026-09-30T07:00:00", cout="2026-09-30T15:30:00", dur=8.0):
    c = tdb.get_connection()
    with c:
        c.execute("INSERT INTO clock_events (employee, work_date, clock_in, clock_out, no_lunch, "
                  "duration, updated_at) VALUES ('Clock Tester', ?, ?, ?, 0, ?, ?)",
                  (day, cin, cout, dur, cout or cin))
    c.close()


# ── writer validation (rejected before any connection) ──────────────────────

def test_clock_writer_needs_an_employee():
    res = write_clock_transaction({"work_date": "2026-09-30", "clock_in": "2026-09-30T07:00:00"})
    assert res["success"] is False and res["reason"] == "unresolved_fields"


@pytest.mark.parametrize("bad", [None, "", "yesterday", "30/09/2026"])
def test_clock_writer_rejects_an_unreadable_work_date(bad):
    res = write_clock_transaction({"employee": "X", "work_date": bad, "clock_in": "2026-09-30T07:00:00"})
    assert res["success"] is False and res["reason"] == "invalid_payload"


def test_clock_writer_needs_at_least_one_time():
    res = write_clock_transaction({"employee": "X", "work_date": "2026-09-30"})
    assert res["success"] is False and res["reason"] == "invalid_payload"


def test_clock_writer_rejects_a_garbled_time_and_a_non_numeric_duration():
    r1 = write_clock_transaction({"employee": "X", "work_date": "2026-09-30", "clock_in": "not a time"})
    r2 = write_clock_transaction({"employee": "X", "work_date": "2026-09-30",
                                  "clock_in": "2026-09-30T07:00:00", "duration": "lots"})
    assert r1["reason"] == "invalid_payload" and r2["reason"] == "invalid_payload"


# ── queue helpers ───────────────────────────────────────────────────────────

def test_queue_clock_day_carries_the_current_punch_and_the_mapped_contact():
    _punch_row()
    assert ts_queue.queue_clock_day("Clock Tester", "2026-09-30") is True
    (row,) = _queue_rows()
    assert row["transaction_type"] == "clock" and row["status"] == "pending"
    p = json.loads(row["payload"])
    assert p["employee_contact_id"] == 4242
    assert p["work_date"] == "2026-09-30" and p["clock_out"] == "2026-09-30T15:30:00"
    assert p["duration"] == 8.0 and p["no_lunch"] is False


def test_a_days_several_punches_collapse_to_one_queued_row():
    _punch_row(cout=None, dur=None)
    ts_queue.queue_clock_day("Clock Tester", "2026-09-30")
    c = tdb.get_connection()
    with c:
        c.execute("UPDATE clock_events SET clock_out='2026-09-30T15:30:00', duration=8.0")
    c.close()
    ts_queue.queue_clock_day("Clock Tester", "2026-09-30")
    rows = _queue_rows()
    assert len(rows) == 1
    assert json.loads(rows[0]["payload"])["clock_out"] == "2026-09-30T15:30:00"


def test_queue_clock_day_for_a_day_with_no_punch_queues_nothing():
    assert ts_queue.queue_clock_day("Clock Tester", "2026-01-01") is False
    assert _queue_rows() == []


def test_a_cleared_week_is_queued_as_a_deliberate_clear_not_a_malformed_payload():
    assert ts_queue.queue_week("Clock Tester", "2026-09-27") is True
    p = json.loads(_queue_rows()[0]["payload"])
    assert p["entries"] == [] and p["clear_week"] is True


def test_clock_delete_is_queued_for_the_day_a_punch_left():
    ts_queue.queue_clock_delete("Clock Tester", "2026-09-29")
    p = json.loads(_queue_rows()[0]["payload"])
    assert p["delete"] is True and p["work_date"] == "2026-09-29"


def test_supersede_field_is_restricted():
    with pytest.raises(ValueError):
        database.enqueue_transaction("clock", {}, "x", supersede_week="1", supersede_field="id) OR 1=1 --")


# ── write-through never harms the queue ─────────────────────────────────────

def test_flush_is_a_noop_without_an_access_path(monkeypatch):
    monkeypatch.setattr(sync_runner.config, "ACCESS_DB_PATH", None)
    started = []
    monkeypatch.setattr(sync_runner._threading, "Thread", lambda *a, **k: started.append(1))
    sync_runner.flush_async()
    assert started == []


def test_access_being_unreachable_leaves_rows_queued_and_burns_no_attempts(monkeypatch):
    _punch_row()
    ts_queue.queue_clock_day("Clock Tester", "2026-09-30")

    def down():
        raise RuntimeError("Access database not found")

    monkeypatch.setattr(sync_runner, "get_access_connection", down)
    out = sync_runner.sync_pending_types()
    assert out == {"synced": 0, "left_pending": 1}
    (row,) = _queue_rows()
    assert row["status"] == "pending" and row["attempts"] == 0


def test_a_busy_access_write_does_not_count_against_the_retry_budget(monkeypatch):
    _punch_row()
    ts_queue.queue_clock_day("Clock Tester", "2026-09-30")
    monkeypatch.setattr(sync_runner, "get_access_connection", lambda: object())
    monkeypatch.setattr(sync_runner, "write_clock_transaction",
                        lambda payload, shared_conn=None: {"success": False, "reason": "write_error",
                                                           "error": "file already in use"})
    for _ in range(3):
        sync_runner.sync_pending_types()
    (row,) = _queue_rows()
    assert row["status"] == "pending" and row["attempts"] == 0


def test_bad_data_still_goes_to_review_immediately(monkeypatch):
    _punch_row()
    ts_queue.queue_clock_day("Clock Tester", "2026-09-30")
    monkeypatch.setattr(sync_runner, "get_access_connection", lambda: object())
    monkeypatch.setattr(sync_runner, "write_clock_transaction",
                        lambda payload, shared_conn=None: {"success": False, "reason": "unresolved_fields",
                                                           "details": ["not linked"]})
    sync_runner.sync_pending_types()
    (row,) = _queue_rows()
    assert row["status"] == "needs_review" and row["attempts"] == 1


def test_a_successful_clock_row_is_marked_synced_with_its_access_id(monkeypatch):
    _punch_row()
    ts_queue.queue_clock_day("Clock Tester", "2026-09-30")
    monkeypatch.setattr(sync_runner, "get_access_connection", lambda: type("C", (), {"close": lambda s: None})())
    monkeypatch.setattr(sync_runner, "write_clock_transaction",
                        lambda payload, shared_conn=None: {"success": True, "clock_id": 77, "employee_id": 4242})
    monkeypatch.setattr(sync_runner, "_verify_after_write", lambda *a, **k: None)
    assert sync_runner.sync_pending_types() == {"synced": 1, "left_pending": 0}
    (row,) = _queue_rows()
    assert row["status"] == "synced" and row["access_doc_id"] == "77"


def test_write_through_never_touches_non_idempotent_types(monkeypatch):
    database.enqueue_transaction("mto", {"x": 1}, "someone")
    monkeypatch.setattr(sync_runner, "get_access_connection", lambda: object())
    assert sync_runner.sync_pending_types() == {"synced": 0, "left_pending": 0}
    assert _queue_rows()[0]["status"] == "pending"


# ── comparison helpers ──────────────────────────────────────────────────────

def test_week_diff_agrees_on_equal_weeks_and_names_the_first_difference():
    a = {"lines": 2, "days": [0, 3.5, 7.25, 0, 0, 0, 0]}
    assert rec._week_diff(a, dict(a)) is None
    assert "line count" in rec._week_diff(a, {"lines": 1, "days": a["days"]})
    assert "mon" in rec._week_diff(a, {"lines": 2, "days": [0, 3, 7.25, 0, 0, 0, 0]})
    assert rec._week_diff({"lines": 0, "days": [0] * 7}, {"lines": 0, "days": [0] * 7}) is None


def test_clock_diff_flags_each_kind_of_disagreement():
    sq = {"clock_in": "2026-09-30 07:00", "clock_out": "2026-09-30 15:30", "duration": 8.0}
    ok = {**sq, "rows": 1, "employee_clocking_rows": 1}
    assert rec._clock_diff(sq, ok) is None
    assert "no row in T_TimeSheetClocking" in rec._clock_diff(sq, {**ok, "rows": 0})
    assert "rows in T_TimeSheetClocking" in rec._clock_diff(sq, {**ok, "rows": 2})
    assert "clock_out" in rec._clock_diff(sq, {**ok, "clock_out": "2026-09-30 15:00"})
    assert "duration" in rec._clock_diff(sq, {**ok, "duration": 7.5})
    assert rec._clock_diff(sq, {**ok, "duration": 8.005}) is None
    assert "T_EmployeeClocking" in rec._clock_diff(sq, {**ok, "employee_clocking_rows": 0})


def test_cutover_date_reads_the_timesheet_setting():
    tdb.set_setting("access_cutover", "2026-09-30")
    assert rec.cutover_date() == date(2026, 9, 30)
    tdb.set_setting("access_cutover", "garbage")
    assert rec.cutover_date() is None


# ── the same queued row reached by two syncs at once ────────────────────────

def test_two_syncs_racing_on_one_queued_punch_write_it_exactly_once(monkeypatch):
    """
    Found live: the write-through push and the 5-second auto-sync both picked up
    the same queued punch, both found no row in Access, and both inserted - one
    clock day, two rows. The row's status is now re-read inside a lock.
    """
    import threading
    import time

    _punch_row()
    ts_queue.queue_clock_day("Clock Tester", "2026-09-30")
    c = database.get_db_connection()
    row = c.execute("SELECT * FROM pending_transactions").fetchone()
    c.close()

    writes, gate = [], threading.Barrier(2)

    def slow_writer(payload, shared_conn=None):
        writes.append(1)
        time.sleep(0.3)                       # wide window for the other thread
        return {"success": True, "clock_id": 5, "employee_id": 4242}

    monkeypatch.setattr(sync_runner, "write_clock_transaction", slow_writer)
    monkeypatch.setattr(sync_runner, "get_access_connection", lambda: object())   # never a real Access file
    monkeypatch.setattr(sync_runner, "_verify_after_write", lambda *a, **k: None)

    def go():
        gate.wait()
        sync_runner.sync_one_pending(row, shared_conn=object(), count_attempt=False)

    threads = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]

    assert len(writes) == 1
    assert _queue_rows()[0]["status"] == "synced"


def test_timesheet_and_clock_writes_all_share_one_access_connection(monkeypatch):
    """
    Access hides a row committed on one connection from every other connection
    for ~5 s, so a find-then-insert from two connections inserts twice (found
    live: one clock day, two rows). All timesheet/clock writes use ONE connection.
    """
    opened, seen = [], []

    class Conn:
        def close(self):
            pass

    monkeypatch.setattr(sync_runner, "get_access_connection", lambda: opened.append(1) or Conn())
    monkeypatch.setattr(sync_runner, "_verify_after_write", lambda *a, **k: None)
    monkeypatch.setattr(sync_runner, "write_clock_transaction",
                        lambda payload, shared_conn=None: seen.append(shared_conn) or {"success": True, "clock_id": 1})
    for day in ("2026-09-28", "2026-09-29", "2026-09-30"):
        _punch_row(day=day, cin=f"{day}T07:00:00", cout=f"{day}T15:30:00")
        ts_queue.queue_clock_day("Clock Tester", day)
    sync_runner.sync_pending_types()
    assert len(seen) == 3 and len({id(c) for c in seen}) == 1
    assert len(opened) == 2          # one for the batch (unused for these types) + the dedicated one


def test_a_failed_write_makes_the_next_one_start_on_a_fresh_connection(monkeypatch):
    seen, outcomes = [], iter([{"success": False, "reason": "write_error", "error": "busy"},
                               {"success": True, "clock_id": 1}])

    class Conn:
        def close(self):
            pass

    monkeypatch.setattr(sync_runner, "get_access_connection", lambda: Conn())
    monkeypatch.setattr(sync_runner, "_verify_after_write", lambda *a, **k: None)
    monkeypatch.setattr(sync_runner, "write_clock_transaction",
                        lambda payload, shared_conn=None: seen.append(shared_conn) or next(outcomes))
    _punch_row()
    ts_queue.queue_clock_day("Clock Tester", "2026-09-30")
    sync_runner.sync_pending_types()          # fails, stays queued
    sync_runner.sync_pending_types()          # retried
    assert len(seen) == 2 and seen[0] is not seen[1]
    assert _queue_rows()[0]["status"] == "synced"


# ── verification must not cry wolf over Access's read cache ─────────────────

def _report(**kw):
    base = {"since": "x", "until": "y", "weeks_checked": 1, "weeks_match": 1, "clock_days_checked": 1,
            "clock_days_match": 1, "mismatches": [], "queued": [], "unmapped": [], "only_in_access": [], "ok": True}
    base.update(kw)
    return base


def test_reconcile_confirms_a_difference_after_the_cache_expires_before_reporting_it(monkeypatch):
    """A stale read right after a write looked like 'clock-out missing in Access'."""
    stale = _report(mismatches=[{"kind": "clock", "employee": "X", "date": "d", "detail": "clock_out ..."}], ok=False)
    passes, slept = iter([stale, _report()]), []
    monkeypatch.setattr(rec, "_reconcile_once", lambda *a, **k: next(passes))
    monkeypatch.setattr(rec.time, "sleep", lambda s: slept.append(s))
    out = rec.reconcile()
    assert out["mismatches"] == [] and out["rechecked"] is True and out["first_pass_differences"] == 1
    assert slept and slept[0] > rec.ACCESS_CACHE_SECONDS


def test_a_difference_that_persists_is_still_reported(monkeypatch):
    bad = _report(mismatches=[{"kind": "timesheet", "employee": "X", "week_start": "w", "detail": "mon hours"}], ok=False)
    monkeypatch.setattr(rec, "_reconcile_once", lambda *a, **k: dict(bad))
    monkeypatch.setattr(rec.time, "sleep", lambda s: None)
    out = rec.reconcile()
    assert len(out["mismatches"]) == 1 and out["rechecked"] is True


def test_a_clean_first_pass_does_not_wait(monkeypatch):
    slept = []
    monkeypatch.setattr(rec, "_reconcile_once", lambda *a, **k: _report())
    monkeypatch.setattr(rec.time, "sleep", lambda s: slept.append(s))
    out = rec.reconcile()
    assert out["rechecked"] is False and slept == []


def test_a_write_check_that_differs_is_only_counted_if_it_still_differs_later(monkeypatch):
    timers, remembered = [], []
    monkeypatch.setattr(rec, "_verify_once", lambda row, res, schedule_recheck=False: "clock_out differs")
    monkeypatch.setattr(rec.threading, "Timer", lambda delay, fn, args=(): timers.append((delay, fn, args)) or type("T", (), {"start": lambda s: None})())
    monkeypatch.setattr(rec, "_remember", lambda ok, note: remembered.append(ok))
    # the first look goes through the real wrapper with the compare stubbed out
    monkeypatch.undo()
    monkeypatch.setattr(rec, "_remember", lambda ok, note: remembered.append(ok))
    monkeypatch.setattr(rec, "_verify_once", lambda row, res, schedule_recheck=False: None)
    rec._recheck({"id": 1}, {}, "X clock d")                # persists? no: now agrees
    assert remembered == [True]


def test_a_stale_snapshot_of_a_superseded_row_is_never_written_over_the_newer_one(monkeypatch):
    """
    Found live: the push picked up the clock-IN-only row, the worker punched out
    (which deletes that pending row and queues the complete punch), the complete
    punch was written, and THEN the push wrote its stale snapshot - erasing the
    clock-out. A row that has left the queue must be skipped.
    """
    writes = []
    monkeypatch.setattr(sync_runner, "get_access_connection", lambda: object())
    monkeypatch.setattr(sync_runner, "_verify_after_write", lambda *a, **k: None)
    monkeypatch.setattr(sync_runner, "write_clock_transaction",
                        lambda payload, shared_conn=None: writes.append(payload.get("clock_out")) or
                        {"success": True, "clock_id": 1, "employee_id": 4242})

    _punch_row(cout=None, dur=None)                               # clocked in, not out
    ts_queue.queue_clock_day("Clock Tester", "2026-09-30")
    c = database.get_db_connection()
    stale = c.execute("SELECT * FROM pending_transactions").fetchone()   # what the push is holding
    c.close()

    conn = tdb.get_connection()                                    # worker punches out
    with conn:
        conn.execute("UPDATE clock_events SET clock_out='2026-09-30T15:30:00', duration=8.0")
    conn.close()
    ts_queue.queue_clock_day("Clock Tester", "2026-09-30")         # supersedes (deletes) the stale row

    res = sync_runner.sync_one_pending(stale, shared_conn=object(), count_attempt=False)
    assert res["success"] and res["detail"].get("skipped")
    assert writes == []

    assert sync_runner.sync_pending_types() == {"synced": 1, "left_pending": 0}
    assert writes == ["2026-09-30T15:30:00"]                      # only the complete punch reached Access


def test_a_superseded_week_snapshot_is_skipped_too(monkeypatch):
    writes = []
    monkeypatch.setattr(sync_runner, "get_access_connection", lambda: object())
    monkeypatch.setattr(sync_runner, "write_timesheet_transaction",
                        lambda payload, shared_conn=None: writes.append(payload["entries"]) or {"success": True, "header_id": 1})
    old = database.enqueue_transaction("timesheet", {"employee": "Clock Tester", "week_start": "2026-09-27",
                                                     "entries": [{"job": "Overhead", "service_item": "Shop Work", "mon": 1}]},
                                       "Clock Tester", supersede_week="2026-09-27")
    c = database.get_db_connection()
    stale = c.execute("SELECT * FROM pending_transactions WHERE id = ?", (old,)).fetchone()
    c.close()
    database.enqueue_transaction("timesheet", {"employee": "Clock Tester", "week_start": "2026-09-27",
                                               "entries": [{"job": "Overhead", "service_item": "Shop Work", "mon": 9}]},
                                 "Clock Tester", supersede_week="2026-09-27")
    assert sync_runner.sync_one_pending(stale, shared_conn=object())["detail"].get("skipped")
    assert writes == []


def test_the_write_connection_is_released_when_the_writes_stop(monkeypatch):
    """
    Found live: the Hub kept the Access file open for 60+ s after its last write,
    which blocks anyone who needs exclusive access (Compact & Repair, upgrades).
    """
    closed = []

    class Conn:
        def close(self):
            closed.append(1)

    monkeypatch.setattr(sync_runner, "get_access_connection", lambda: Conn())
    monkeypatch.setattr(sync_runner, "_IDEM_CONN_MAX_IDLE", 0.2)
    with sync_runner._idem_write_lock:
        sync_runner._idem_connection()
    assert sync_runner._idem_conn is not None
    import time as _t
    deadline = _t.time() + 3
    while sync_runner._idem_conn is not None and _t.time() < deadline:
        _t.sleep(0.05)
    assert sync_runner._idem_conn is None and closed == [1]
