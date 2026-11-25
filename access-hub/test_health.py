"""Hermetic tests for the /health endpoint (Phase 5)."""
import pytest
from fastapi.testclient import TestClient

from main import app
from database import get_db_connection, init_db

client = TestClient(app)


@pytest.fixture(autouse=True)
def _fresh():
    init_db()
    conn = get_db_connection()
    with conn:
        conn.execute("DELETE FROM pending_transactions")
        conn.execute("DELETE FROM sync_log")
    conn.close()
    yield


def test_health_shape_and_no_auth():
    r = client.get("/health")
    assert r.status_code == 200
    b = r.json()
    assert b["status"] in ("ok", "attention", "degraded")
    assert set(b["queue"]) == {"pending", "oldest_pending_minutes", "needs_review", "synced", "discarded"}
    assert "reachable" in b["access"] and "locked" in b["access"]
    assert "auto_sync" in b and "uptime_seconds" in b
    # no PII
    assert "users" not in b["access"]


def test_health_attention_when_needs_review():
    conn = get_db_connection()
    with conn:
        conn.execute(
            "INSERT INTO pending_transactions "
            "(transaction_type, payload, employee_name, created_at, synced, status) "
            "VALUES ('mto','{}','A',datetime('now'),0,'needs_review')"
        )
    conn.close()
    b = client.get("/health").json()
    assert b["queue"]["needs_review"] == 1
    # 'attention' unless Access is also unreachable (then 'degraded' wins)
    assert b["status"] in ("attention", "degraded")


def test_health_reports_last_sync():
    from sync_runner import _write_sync_log
    _write_sync_log(5, 4, 1, "auto")
    b = client.get("/health").json()
    assert b["last_sync"]["processed"] == 5
    assert b["last_sync"]["trigger"] == "auto"
