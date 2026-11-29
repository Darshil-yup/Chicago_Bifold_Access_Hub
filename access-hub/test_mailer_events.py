"""
Integration tests for Phase 2 event notification triggers:
- PIN reset request
- Timesheet change request submit & decide (approve / decline)
- Queue row parked as needs_review
- Health transition to degraded and back to ok
"""
import os
import sqlite3
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

import config
import database
from main import app
from mailer import email_store
from Timesheet import db as tdb

client = TestClient(app)


@pytest.fixture(autouse=True)
def setup_email(tmp_path, monkeypatch):
    """Enable email with fake provider pointing to isolated db."""
    test_db = str(tmp_path / "events_test.db")
    monkeypatch.setattr(config, "QUEUE_DB_PATH", test_db)
    monkeypatch.setattr(config, "EMAIL_ENABLED", True)
    monkeypatch.setattr(database, "DB_PATH", test_db)
    database.init_db()
    email_store.init_email_db(db_path=test_db)
    email_store.set_setting("enabled", "1", db_path=test_db)

    # Enable all rules with test recipient
    for r in email_store.get_rules(db_path=test_db):
        email_store.set_rule(r["event"], enabled=True, recipients="admin@chicagobifold.com", db_path=test_db)

    yield test_db


def test_pin_reset_triggers_notification(setup_email, monkeypatch):
    import app_users
    # Mock user exists
    monkeypatch.setattr(app_users, "get_user", lambda name: {"username": "Bob", "user_id": 10})

    resp = client.post("/api/auth/pin-reset-request", json={"name": "Bob", "note": "Forgot code"})
    assert resp.status_code == 202

    outbox = email_store.get_outbox(event="pin_reset_requested", db_path=setup_email)
    assert len(outbox) == 1
    assert "Bob" in outbox[0]["subject"]

    # Repeated request within 15 mins should be suppressed by dedupe
    resp2 = client.post("/api/auth/pin-reset-request", json={"name": "Bob", "note": "Forgot again"})
    assert resp2.status_code == 202
    outbox2 = email_store.get_outbox(event="pin_reset_requested", db_path=setup_email)
    assert len(outbox2) == 1  # No duplicate email!


def test_queue_needs_review_triggers_notification(setup_email):
    import sync_runner

    conn = database.get_db_connection()
    with conn:
        cur = conn.execute(
            "INSERT INTO pending_transactions (transaction_type, payload, employee_name, status) "
            "VALUES ('inventory', '{}', 'Worker Jim', 'pending')"
        )
        queue_id = cur.lastrowid
    conn.close()

    # Escalate failure to needs_review with permanent reason
    fail_res = {"success": False, "detail": {"reason": "unresolved_fields", "error": "Invalid part format"}}
    new_status = sync_runner.record_failure_in_sqlite(queue_id, fail_res, count_attempt=True)
    assert new_status == "needs_review"


    outbox = email_store.get_outbox(event="queue_needs_review", db_path=setup_email)
    assert len(outbox) == 1
    assert str(queue_id) in outbox[0]["subject"]
    assert "Worker Jim" in outbox[0]["body_text"]


def test_change_request_decision_triggers_notification(setup_email, monkeypatch):
    import console_routes
    import dashboard_auth

    # Mock dashboard auth dependency
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"user": "admin"}

    conn = tdb.get_connection()
    with conn:
        conn.execute("DELETE FROM change_requests")
        cur = conn.execute(
            "INSERT INTO change_requests (kind, requester, employee, entry_id, week_start, reason, changes, status, created_at) "
            "VALUES ('edit', 'Worker Bob', 'Worker Bob', 1, '2026-09-27', 'Need fix', '{}', 'pending', datetime('now'))"
        )
        req_id = cur.lastrowid
    conn.close()


    # Decline the request
    resp = client.post(f"/api/dashboard/change-requests/{req_id}/decline", json={"admin_note": "Not approved"})
    assert resp.status_code == 200

    outbox = email_store.get_outbox(event="change_request_decided", db_path=setup_email)
    assert len(outbox) == 1
    assert "DECLINED" in outbox[0]["subject"]
    assert "Worker Bob" in outbox[0]["subject"]

    app.dependency_overrides.clear()


def test_health_transition_triggers_notification(setup_email, monkeypatch):
    import main

    # Set last health status to degraded
    monkeypatch.setattr(main, "_last_health_status", "degraded")
    monkeypatch.setattr(config, "ACCESS_DB_PATH", "nonexistent.accdb")
    # Call health - it is degraded, so same status -> no new mail
    client.get("/health")

    # Now simulate recovery by setting _last_health_status to 'degraded' and making it ok
    # Mock reachable
    import pathlib
    monkeypatch.setattr(pathlib.Path, "exists", lambda self: True)
    monkeypatch.setattr(config, "ACCESS_DB_PATH", "fake.accdb")
    monkeypatch.setattr(main, "probe_access_share", lambda: {"can_open": True})
    monkeypatch.setattr(main, "is_access_file_locked", lambda: {"locked": False})

    client.get("/health")
    outbox = email_store.get_outbox(event="hub_recovered", db_path=setup_email)
    assert len(outbox) == 1
    assert "Recovered" in outbox[0]["subject"]

