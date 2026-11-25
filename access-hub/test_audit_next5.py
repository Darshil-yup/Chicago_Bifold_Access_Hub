# access-hub/test_audit_next5.py
"""Audit fixes, second batch: a busy local database after a good Access write, no empty sync-log rows when Access is down,
the unique PTO balance index on an older table, and finishing a half-seeded pick-list."""
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

import database
import sync_runner
from database import get_db_connection, init_db


def test_a_busy_local_database_after_a_good_access_write_is_retried_not_rewritten(monkeypatch):
    calls = []

    def flaky(queue_id, run_id, doc_id):
        calls.append(queue_id)
        if len(calls) < 3:
            raise sqlite3.OperationalError("database is locked")
        return True
    monkeypatch.setattr(sync_runner, "mark_row_synced_in_sqlite", flaky)
    monkeypatch.setattr(sync_runner.time, "sleep", lambda s: None)
    assert sync_runner._mark_synced_patiently(5, 1, "9") is True and calls == [5, 5, 5]
    monkeypatch.setattr(sync_runner, "mark_row_synced_in_sqlite", lambda *a: (_ for _ in ()).throw(sqlite3.OperationalError("locked")))
    assert sync_runner._mark_synced_patiently(5, 1, "9") is False          # reported, never raised into the batch's retry


def test_every_local_connection_waits_for_a_busy_writer():
    import inspect
    from Timesheet import db as tdb
    assert "timeout=15" in inspect.getsource(database.get_db_connection)
    assert "timeout=15" in inspect.getsource(tdb.get_connection)


def test_access_down_leaves_no_empty_run_in_the_history(monkeypatch):
    init_db()
    conn = get_db_connection()
    with conn:
        qid = conn.execute("INSERT INTO pending_transactions (transaction_type, payload, employee_name, created_at, synced) "
                           "VALUES ('mto', ?, 'ZZ Test', ?, 0)", (json.dumps({}), datetime.now(timezone.utc).isoformat())).lastrowid
    before = conn.execute("SELECT COUNT(*) FROM sync_log").fetchone()[0]
    conn.close()
    monkeypatch.setattr(sync_runner, "get_access_connection", lambda: (_ for _ in ()).throw(RuntimeError("Access is not reachable")))
    try:
        with pytest.raises(RuntimeError):
            sync_runner.sync_all_pending("auto")
        conn = get_db_connection()
        assert conn.execute("SELECT COUNT(*) FROM sync_log").fetchone()[0] == before
        conn.close()
    finally:
        conn = get_db_connection()
        with conn:
            conn.execute("DELETE FROM pending_transactions WHERE id = ?", (qid,))
        conn.close()
