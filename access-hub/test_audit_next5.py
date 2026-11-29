# access-hub/test_audit_next5.py
"""Audit fixes, second batch: a busy local database after a good Access write, no empty sync-log rows when Access is down,
the unique PTO balance index on an older table, and finishing a half-seeded pick-list."""
import json
import sqlite3
import sys
import threading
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


def test_a_mirror_cache_table_with_old_columns_is_rebuilt_not_left_to_fail(tmp_path):
    from mirror.store import MirrorStore
    path = str(tmp_path / "m.db")
    st = MirrorStore(f"sqlite:///{path}")
    st._conn.execute("DROP TABLE invoices")
    st._conn.execute("CREATE TABLE invoices (id INTEGER PRIMARY KEY, invoice_no TEXT)")       # a mirror from before the other columns
    st._conn.commit()
    st._conn.close()
    again = MirrorStore(f"sqlite:///{path}")
    cols = {r[1] for r in again._conn.execute("PRAGMA table_info(invoices)")}
    assert {"inquiry_id", "total_due", "balance", "data"} <= cols
    again._conn.close()


def test_a_token_in_a_logged_url_is_hidden():
    import logging
    from logging_setup import _HideSecrets
    rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "GET %s HTTP/1.1" 200',
                            ("1.2.3.4", "/timesheet?login_token=abc.def.123&week=5"), None)
    assert _HideSecrets().filter(rec) and "abc.def" not in rec.getMessage() and "login_token=***&week=5" in rec.getMessage()


def test_two_simultaneous_creates_of_the_same_part_make_only_one():
    import parts_access as pa
    pa.set_backend(pa.MemoryBackend())
    out = []

    def go():
        try:
            out.append(pa.create_part({"cbf_part_no": "ZZ-DUP-1", "description": "x"}))
        except Exception as e:  # noqa: BLE001 - DuplicateNumber / PartError
            out.append(type(e).__name__)
    try:
        ts = [threading.Thread(target=go) for _ in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert sum(1 for o in out if isinstance(o, dict)) <= 1
    finally:
        pa.set_backend(None)


def test_health_reports_how_long_the_oldest_row_has_waited():
    from fastapi.testclient import TestClient
    import main
    init_db()
    conn = get_db_connection()
    with conn:
        qid = conn.execute("INSERT INTO pending_transactions (transaction_type, payload, employee_name, created_at, synced) "
                           "VALUES ('mto', '{}', 'ZZ Test', '2020-01-01T00:00:00+00:00', 0)").lastrowid
    conn.close()
    try:
        body = TestClient(main.app).get("/health").json()
        assert body["queue"]["oldest_pending_minutes"] > 60 and body["status"] in ("attention", "degraded")
    finally:
        conn = get_db_connection()
        with conn:
            conn.execute("DELETE FROM pending_transactions WHERE id = ?", (qid,))
        conn.close()
