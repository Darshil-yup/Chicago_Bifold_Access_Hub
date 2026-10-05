"""
Hermetic tests for the Phase 3 queue lifecycle (status / attempts / last_error).

No MS Access: the writer functions in sync_runner are monkeypatched, so
sync_one_pending() / sync_all_pending() exercise only the SQLite state machine.
"""
import json
import sqlite3
from datetime import datetime, timezone

import pytest

import config
import sync_runner
from database import get_db_connection, init_db


@pytest.fixture(autouse=True)
def _fresh_queue():
    init_db()
    conn = get_db_connection()
    with conn:
        conn.execute("DELETE FROM pending_transactions")
    conn.close()
    yield


def _insert(ttype="mto", payload=None, emp="Sunil", status="pending"):
    conn = get_db_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO pending_transactions "
                "(transaction_type, payload, employee_name, created_at, synced, status) "
                "VALUES (?, ?, ?, ?, 0, ?)",
                (ttype, json.dumps(payload or {"part": "X", "qty": 1}),
                 emp, datetime.now(timezone.utc).isoformat(), status),
            )
            return cur.lastrowid
    finally:
        conn.close()


def _row(qid):
    conn = get_db_connection()
    try:
        return conn.execute(
            "SELECT * FROM pending_transactions WHERE id = ?", (qid,)
        ).fetchone()
    finally:
        conn.close()


def _patch_writer(monkeypatch, result):
    fn = lambda payload, **kw: result  # noqa: E731
    monkeypatch.setattr(sync_runner, "write_mto_transaction", fn)
    monkeypatch.setattr(sync_runner, "write_receiving_transaction", fn)
    monkeypatch.setattr(sync_runner, "write_inventory_transaction", fn)


# ── success ────────────────────────────────────────────────────────────────
def test_success_marks_synced(monkeypatch):
    _patch_writer(monkeypatch, {"success": True, "mto_doc_id": 42, "detail_ids": []})
    qid = _insert()
    res = sync_runner.sync_one_pending(_row(qid))
    assert res["success"] is True
    row = _row(qid)
    assert row["status"] == "synced"
    assert row["synced"] == 1 and row["synced_at"]
    assert row["attempts"] == 1 and row["last_error"] is None


# ── permanent failure ─────────────────────────────────────────────────────
def test_unresolved_fields_go_straight_to_needs_review(monkeypatch):
    _patch_writer(monkeypatch, {
        "success": False, "reason": "unresolved_fields",
        "details": [{"field": "part_id", "input": "BAD"}],
    })
    qid = _insert()
    res = sync_runner.sync_one_pending(_row(qid))
    assert res["success"] is False
    row = _row(qid)
    assert row["status"] == "needs_review"
    assert row["attempts"] == 1
    # last_error is shown verbatim in the dashboard's queue table, so it is
    # written for the owner, not for the code: a plain sentence plus the field
    # that actually failed. The machine-readable reason still drives the
    # routing above (status == needs_review), which is what this test is for.
    assert "Could not be filed in Access" in row["last_error"]
    assert "part_id" in row["last_error"], "the failing field must survive into the message"
    assert row["synced"] == 0


def test_unknown_type_goes_to_needs_review():
    qid = _insert(ttype="wat")
    res = sync_runner.sync_one_pending(_row(qid))
    assert res["detail"]["reason"] == "unknown_type"
    assert _row(qid)["status"] == "needs_review"


# ── transient failure: retry, then escalate ──────────────────────────────
def test_transient_failure_retries_then_escalates(monkeypatch):
    _patch_writer(monkeypatch, {
        "success": False, "reason": "write_error",
        "error": "file is locked", "rollback_verified": True,
    })
    monkeypatch.setattr(config, "SYNC_MAX_ATTEMPTS", 3)
    qid = _insert()

    sync_runner.sync_one_pending(_row(qid))
    assert _row(qid)["status"] == "pending" and _row(qid)["attempts"] == 1

    sync_runner.sync_one_pending(_row(qid))
    assert _row(qid)["status"] == "pending" and _row(qid)["attempts"] == 2

    sync_runner.sync_one_pending(_row(qid))  # 3rd attempt hits the cap
    assert _row(qid)["status"] == "needs_review" and _row(qid)["attempts"] == 3


# ── sync_all_pending only touches 'pending' ──────────────────────────────
def test_sync_all_skips_non_pending(monkeypatch):
    _patch_writer(monkeypatch, {"success": True, "mto_doc_id": 1, "detail_ids": []})

    class _DummyConn:
        def close(self): pass
    monkeypatch.setattr(sync_runner, "get_access_connection", lambda: _DummyConn())

    p = _insert(status="pending")
    nr = _insert(status="needs_review")
    dc = _insert(status="discarded")

    summary = sync_runner.sync_all_pending()
    assert summary["total_processed"] == 1
    assert _row(p)["status"] == "synced"
    assert _row(nr)["status"] == "needs_review"   # untouched
    assert _row(dc)["status"] == "discarded"      # untouched


# ── empty runs are not logged; settings are runtime-editable ────────────
def test_empty_sync_run_is_not_logged():
    conn = get_db_connection()
    with conn:
        conn.execute("DELETE FROM sync_log")
    conn.close()

    result = sync_runner.sync_all_pending(trigger="auto")
    assert result["total_processed"] == 0

    conn = get_db_connection()
    n = conn.execute("SELECT COUNT(*) FROM sync_log").fetchone()[0]
    conn.close()
    assert n == 0, "a no-op run must not add a sync_log row"


def test_auto_sync_settings_roundtrip_and_clamp():
    enabled, interval = sync_runner.set_auto_sync_settings(True, 42)
    assert (enabled, interval) == (True, 42)
    assert sync_runner.get_auto_sync_settings() == (True, 42)

    # out-of-range values clamp to the min/max, never raise
    _, low = sync_runner.set_auto_sync_settings(False, 0)
    assert low == sync_runner.AUTO_SYNC_MIN_SECONDS
    _, high = sync_runner.set_auto_sync_settings(False, 999999)
    assert high == sync_runner.AUTO_SYNC_MAX_SECONDS


# ── migration ───────────────────────────────────────────────────────────
def test_init_db_migrates_legacy_table(tmp_path, monkeypatch):
    legacy = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy)
    conn.execute(
        "CREATE TABLE pending_transactions ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, transaction_type TEXT NOT NULL, "
        "payload TEXT NOT NULL, employee_name TEXT NOT NULL, "
        "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, synced INTEGER DEFAULT 0, "
        "synced_at TIMESTAMP NULL)"
    )
    conn.execute(
        "INSERT INTO pending_transactions "
        "(transaction_type, payload, employee_name, synced) VALUES ('mto', '{}', 'A', 1)"
    )
    conn.execute(
        "INSERT INTO pending_transactions "
        "(transaction_type, payload, employee_name, synced) VALUES ('mto', '{}', 'B', 0)"
    )
    conn.commit()
    conn.close()

    import database
    monkeypatch.setattr(database, "DB_PATH", str(legacy))
    database.init_db()

    conn = sqlite3.connect(legacy)
    conn.row_factory = sqlite3.Row
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(pending_transactions)")}
    assert {"status", "attempts", "last_error", "last_attempt_at"} <= cols
    rows = conn.execute(
        "SELECT synced, status FROM pending_transactions ORDER BY id"
    ).fetchall()
    assert rows[0]["status"] == "synced"    # backfilled from synced=1
    assert rows[1]["status"] == "pending"
    conn.close()
