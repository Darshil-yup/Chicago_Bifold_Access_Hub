"""
Regression: two people clocking in within the same instant must both succeed.

`punch()` used to pick the next row id as MAX(id)+1 in a deferred transaction.
Two simultaneous first punches read the same MAX, and the loser died with
`UNIQUE constraint failed: clock_events.id`: a 500 on the worker's screen and a
lost punch. Found by firing 14 workers at a running Hub at once.
"""
import threading
from datetime import datetime

import pytest

from Timesheet import auth, db as tdb, timesheets

N = 20


@pytest.fixture()
def many(tmp_path, monkeypatch):
    path = str(tmp_path / "timesheet.db")
    monkeypatch.setattr(tdb, "DB_PATH", path)
    tdb.init_db(path)
    conn = tdb.get_connection(path)
    with conn:
        for i in range(N):
            conn.execute(
                "INSERT INTO employees (emp_id, name, pin_hash, role, active) VALUES (?,?,?,?,1)",
                (f"E{i:02d}", f"Worker {i}", auth.hash_secret("1234"), "employee"),
            )
    conn.close()
    return path


def _run_together(fn):
    errors, start = [], threading.Barrier(N)

    def go(i):
        start.wait()
        try:
            fn(i)
        except Exception as e:  # noqa: BLE001
            errors.append(f"worker {i}: {type(e).__name__}: {e}")

    threads = [threading.Thread(target=go, args=(i,)) for i in range(N)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    return errors


def test_simultaneous_first_punches_all_succeed(many):
    errors = _run_together(lambda i: timesheets.punch(f"Worker {i}", "in"))
    assert errors == []
    conn = tdb.get_connection()
    try:
        rows = conn.execute("SELECT COUNT(*), COUNT(DISTINCT id), COUNT(DISTINCT employee) FROM clock_events").fetchone()
    finally:
        conn.close()
    assert tuple(rows) == (N, N, N)


def test_simultaneous_in_then_out_for_everyone(many):
    def both(i):
        timesheets.punch(f"Worker {i}", "in", when=datetime(2026, 10, 1, 7, 0))
        timesheets.punch(f"Worker {i}", "out", when=datetime(2026, 10, 1, 15, 30))

    assert _run_together(both) == []
    conn = tdb.get_connection()
    try:
        done = conn.execute("SELECT COUNT(*) FROM clock_events WHERE clock_in IS NOT NULL "
                            "AND clock_out IS NOT NULL AND duration = 8.0").fetchone()[0]
    finally:
        conn.close()
    assert done == N


def test_the_same_person_double_tapping_does_not_error_or_duplicate(many):
    errors, gate = [], threading.Barrier(6)

    def tap():
        gate.wait()
        try:
            timesheets.punch("Worker 0", "in")
        except timesheets.PunchExists:
            pass                    # the later taps are asked before replacing (see test_clock_punch_history.py)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{type(e).__name__}: {e}")

    threads = [threading.Thread(target=tap) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == []
    conn = tdb.get_connection()
    try:
        assert conn.execute("SELECT COUNT(*) FROM clock_events WHERE employee = 'Worker 0'").fetchone()[0] == 1
    finally:
        conn.close()
