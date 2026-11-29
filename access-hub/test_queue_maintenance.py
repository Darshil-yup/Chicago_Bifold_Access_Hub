"""
Hermetic tests for queue retention (queue_maintenance.purge).

The thing under test deletes rows from the durable queue, so the tests lean
hardest on what it must NOT delete: anything still owed to Access.
"""
import json
from datetime import datetime, timedelta, timezone

import pytest

import queue_maintenance
from database import get_db_connection, init_db
from queue_maintenance import PROTECTED, PURGEABLE, purge

NOW = datetime(2026, 9, 5, 12, 0, 0, tzinfo=timezone.utc)


def _insert(status: str, *, age_days: float, use_synced_at: bool = True,
            created_fmt: str = "iso") -> int:
    """Insert one queue row that finished `age_days` ago."""
    finished = NOW - timedelta(days=age_days)
    stamp = finished.isoformat() if created_fmt == "iso" else \
        finished.strftime("%Y-%m-%d %H:%M:%S")  # SQLite datetime('now') shape
    conn = get_db_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO pending_transactions "
                "(transaction_type, payload, employee_name, created_at, synced_at, "
                " synced, status) VALUES (?,?,?,?,?,?,?)",
                ("mto", json.dumps({"x": 1}), "Tester", stamp,
                 stamp if use_synced_at else None,
                 1 if status == "synced" else 0, status),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def _statuses() -> dict:
    conn = get_db_connection()
    try:
        return {r["status"]: r["n"] for r in conn.execute(
            "SELECT status, COUNT(*) AS n FROM pending_transactions GROUP BY status")}
    finally:
        conn.close()


@pytest.fixture(autouse=True)
def _clean_queue():
    init_db()
    conn = get_db_connection()
    try:
        with conn:
            conn.execute("DELETE FROM pending_transactions")
    finally:
        conn.close()
    yield


# ── the safety invariant ──────────────────────────────────────────────────
@pytest.mark.parametrize("status", PROTECTED)
def test_never_deletes_unsynced_work_however_old(status):
    """pending / needs_review are owed to Access — age must not matter."""
    _insert(status, age_days=3650, use_synced_at=False)
    report = purge(synced_days=0, discarded_days=0, apply=True, now=NOW)
    assert report["total"] == 0
    assert _statuses() == {status: 1}


def test_protected_and_purgeable_are_disjoint_and_cover_all_statuses():
    from database import QUEUE_STATUSES
    assert set(PROTECTED) & set(PURGEABLE) == set()
    # a new status must be classified deliberately, not default to purgeable
    assert set(QUEUE_STATUSES) == set(PROTECTED) | set(PURGEABLE)


# ── dry run ───────────────────────────────────────────────────────────────
def test_dry_run_is_the_default_and_changes_nothing():
    _insert("synced", age_days=200)
    _insert("discarded", age_days=200)
    report = purge(now=NOW)  # no apply=
    assert report["applied"] is False
    assert report["total"] == 2
    assert _statuses() == {"synced": 1, "discarded": 1}  # still there


# ── retention windows ─────────────────────────────────────────────────────
def test_deletes_only_rows_past_their_own_window():
    old_synced = _insert("synced", age_days=120)
    new_synced = _insert("synced", age_days=10)
    old_disc = _insert("discarded", age_days=45)
    new_disc = _insert("discarded", age_days=5)

    report = purge(synced_days=90, discarded_days=30, apply=True, now=NOW)

    assert report["synced"] == 1 and report["discarded"] == 1
    assert report["total"] == 2 and report["applied"] is True

    conn = get_db_connection()
    try:
        left = {r["id"] for r in conn.execute("SELECT id FROM pending_transactions")}
    finally:
        conn.close()
    assert left == {new_synced, new_disc}
    assert old_synced not in left and old_disc not in left


def test_windows_are_independent():
    """A discarded row inside the synced window still goes if past its own."""
    _insert("discarded", age_days=40)
    report = purge(synced_days=90, discarded_days=30, apply=True, now=NOW)
    assert report["discarded"] == 1 and report["synced"] == 0


# ── timestamp shapes seen in the live DB ──────────────────────────────────
def test_handles_sqlite_space_separated_timestamps():
    """Older rows carry datetime('now') format, not isoformat."""
    _insert("synced", age_days=200, created_fmt="sqlite")
    report = purge(synced_days=90, apply=True, now=NOW)
    assert report["synced"] == 1


def test_falls_back_to_created_at_when_synced_at_is_null():
    _insert("discarded", age_days=200, use_synced_at=False)
    report = purge(discarded_days=30, apply=True, now=NOW)
    assert report["discarded"] == 1


def test_unparseable_timestamp_is_left_alone():
    _insert("synced", age_days=200)
    conn = get_db_connection()
    try:
        with conn:
            conn.execute("UPDATE pending_transactions SET synced_at='garbage', created_at='nope'")
    finally:
        conn.close()
    report = purge(synced_days=0, apply=True, now=NOW)
    assert report["total"] == 0
    assert _statuses() == {"synced": 1}


# ── reporting ─────────────────────────────────────────────────────────────
def test_report_counts_what_remains():
    _insert("synced", age_days=200)
    _insert("pending", age_days=200, use_synced_at=False)
    _insert("needs_review", age_days=200, use_synced_at=False)
    report = purge(synced_days=90, apply=True, now=NOW)
    assert report["kept"] == {"pending": 1, "needs_review": 1}


def test_bulk_delete_chunks_past_the_sqlite_variable_limit():
    for _ in range(1200):  # > the 500 chunk size, and past SQLITE_MAX_VARIABLE_NUMBER
        _insert("synced", age_days=200)
    report = purge(synced_days=90, apply=True, now=NOW)
    assert report["synced"] == 1200
    assert _statuses() == {}


# ── CLI ───────────────────────────────────────────────────────────────────
def test_cli_dry_run_reports_without_deleting(capsys):
    _insert("synced", age_days=200)
    assert queue_maintenance.main([]) == 0
    out = capsys.readouterr().out
    assert "Would delete 1 row(s)" in out
    assert "Dry run" in out
    assert _statuses() == {"synced": 1}


def test_cli_apply_deletes(capsys):
    _insert("synced", age_days=200)
    assert queue_maintenance.main(["--apply", "--synced-days", "90"]) == 0
    out = capsys.readouterr().out
    assert "Deleted 1 row(s)" in out
    assert _statuses() == {}
