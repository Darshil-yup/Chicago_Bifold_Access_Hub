"""
Tests for notification decision routes, signed action tokens, and email review links.
"""
from __future__ import annotations

import json
import time
import pytest
from fastapi.testclient import TestClient

import config
import hub_auth
from main import app
from mailer.action_token import generate_action_token, verify_action_token
from mailer.templates import render_event
from Timesheet import db as tdb


@pytest.fixture(autouse=True)
def _seed(monkeypatch):
    tdb.init_db()
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_SECRET", "fixed-test-secret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])

    conn = tdb.get_connection()
    try:
        with conn:
            conn.execute("DELETE FROM change_requests")
            conn.execute("DELETE FROM entries")
    finally:
        conn.close()

    # Stub T_AppUsers so PIN reset approvals don't touch Access
    state = {
        "users": [{"user_id": 42, "username": "John Doe", "role": "Shop_User",
                   "stored_pin": hub_auth.hash_pin("1234"), "modern_column": True,
                   "is_disabled": False, "must_change_pin": False}],
        "pins": {},
    }

    import app_users
    monkeypatch.setattr(app_users, "get_user", lambda name: next((u for u in state["users"] if u["username"].lower() == (name or "").strip().lower()), None))
    monkeypatch.setattr(app_users, "set_pin_hash", lambda uid, h, pin=None: True)
    monkeypatch.setattr(app_users, "set_must_change_pin", lambda uid, v: True)


def test_action_token_lifecycle():
    token = generate_action_token(123, hours=24)
    assert verify_action_token(token) == 123

    # Tampered ID
    tampered = "999" + token[3:]
    assert verify_action_token(tampered) is None

    # Tampered MAC
    parts = token.split(".")
    tampered_mac = f"{parts[0]}.{parts[1]}.badmac"
    assert verify_action_token(tampered_mac) is None

    # Expired token
    expired = generate_action_token(123, hours=-1)
    assert verify_action_token(expired) is None

    # Malformed strings
    assert verify_action_token("") is None
    assert verify_action_token("not-a-token") is None
    assert verify_action_token("1.2") is None


def test_change_request_email_template_renders_diff_and_buttons():
    changes = {
        "action": "edit",
        "job": "2024-001",
        "service_item": "Assembly",
        "wed": 10.0,
        "notes": "Added 2 hours overtime",
    }
    current = {
        "job": "2024-001",
        "service_item": "Assembly",
        "mon": 8.0,
        "tue": 8.0,
        "wed": 8.0,
        "thu": 8.0,
        "fri": 8.0,
        "notes": "regular",
    }
    subj, text, html_out = render_event(
        "change_request_submitted",
        {
            "req_id": 55,
            "worker": "Alice Walker",
            "requester": "Alice Walker",
            "week_start": "2026-09-28",
            "reason": "Forgot Wednesday overtime",
            "changes": changes,
            "current": current,
        },
        app_url="http://testhub:8000",
    )

    assert "[Chicago BiFold] Timesheet Change Request: Alice Walker" == subj
    # Action links in HTML
    assert "Accept Request" in html_out
    assert "Decline Request" in html_out
    assert "notifications/decide?id=55&amp;action=approve" in html_out or "notifications/decide?id=55&action=approve" in html_out
    assert "notifications/decide?id=55&amp;action=decline" in html_out or "notifications/decide?id=55&action=decline" in html_out
    # Diff present
    assert "+2.00 h" in html_out
    assert "Wednesday" in html_out
    # Text version
    assert "ACTIONS (Accept/Decline):" in text
    assert "notifications/decide?id=55&action=approve" in text


def test_pin_reset_email_template_renders_buttons():
    subj, text, html_out = render_event(
        "pin_reset_requested",
        {
            "req_id": 99,
            "name": "Bob Builder",
            "note": "Forgot PIN on kiosk",
        },
        app_url="http://testhub:8000",
    )

    assert "[Chicago BiFold] PIN Reset Requested: Bob Builder" == subj
    assert "Reset PIN" in html_out
    assert "Decline Request" in html_out
    assert "notifications/decide?id=99&amp;action=approve" in html_out or "notifications/decide?id=99&action=approve" in html_out
    assert "notifications/decide?id=99&action=approve" in text


def test_get_notifications_decide_unauthorized():
    client = TestClient(app)
    # No token and no login
    resp = client.get("/notifications/decide?id=1")
    assert resp.status_code == 200
    assert "Invalid or expired action link" in resp.text


def test_get_notifications_decide_pending_timesheet():
    client = TestClient(app)
    conn = tdb.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO entries (id, employee, week_start, week_no, year, job, service_item, sun, mon, tue, wed, thu, fri, sat, total, notes, status, created_at, updated_at) "
                "VALUES ('e-1', 'Alice', '2026-09-28', 40, 2026, '2024-001', 'Assembly', 0, 8, 8, 8, 8, 8, 0, 40, 'reg', '', '2026-09-28T08:00:00', '2026-09-28T08:00:00')"
            )
            cur = conn.execute(
                "INSERT INTO change_requests (kind, requester, employee, entry_id, week_start, reason, changes, status, created_at) "
                "VALUES ('timesheet_edit', 'Alice', 'Alice', 'e-1', '2026-09-28', 'Overtime', '{\"wed\": 10.0}', 'pending', '2026-09-29T10:00:00')"
            )
            req_id = cur.lastrowid
    finally:
        conn.close()

    token = generate_action_token(req_id)
    resp = client.get(f"/notifications/decide?id={req_id}&token={token}&action=approve")
    assert resp.status_code == 200
    assert f"Timesheet Change Request #{req_id}" in resp.text
    assert "Alice" in resp.text
    assert "Confirm &amp; Accept Request" in resp.text or "Confirm & Accept Request" in resp.text


def test_post_notifications_decide_approve_timesheet():
    client = TestClient(app)
    conn = tdb.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO entries (id, employee, week_start, week_no, year, job, service_item, sun, mon, tue, wed, thu, fri, sat, total, notes, status, created_at, updated_at) "
                "VALUES ('e-2', 'Charlie', '2026-09-28', 40, 2026, '2024-001', 'Assembly', 0, 8, 8, 8, 8, 8, 0, 40, 'reg', '', '2026-09-28T08:00:00', '2026-09-28T08:00:00')"
            )
            cur = conn.execute(
                "INSERT INTO change_requests (kind, requester, employee, entry_id, week_start, reason, changes, status, created_at) "
                "VALUES ('timesheet_edit', 'Charlie', 'Charlie', 'e-2', '2026-09-28', 'Overtime', '{\"wed\": 10.0}', 'pending', '2026-09-29T10:00:00')"
            )
            req_id = cur.lastrowid
    finally:
        conn.close()

    token = generate_action_token(req_id)
    resp = client.post(
        "/api/notifications/decide",
        json={"id": req_id, "action": "approve", "token": token, "admin_note": "Approved by email"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["status"] == "approved"

    # Verify database state
    conn = tdb.get_connection()
    try:
        cr = conn.execute("SELECT status, admin_note FROM change_requests WHERE id = ?", (req_id,)).fetchone()
        assert cr["status"] == "approved"
        assert cr["admin_note"] == "Approved by email"

        entry = conn.execute("SELECT wed, total FROM entries WHERE id = 'e-2'").fetchone()
        assert entry["wed"] == 10.0
        assert entry["total"] == 42.0
    finally:
        conn.close()


def test_post_notifications_decide_decline():
    client = TestClient(app)
    conn = tdb.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO change_requests (kind, requester, employee, entry_id, week_start, reason, changes, status, created_at) "
                "VALUES ('timesheet_edit', 'Dave', 'Dave', 'e-none', '2026-09-28', 'Wrong line', '{\"wed\": 5}', 'pending', '2026-09-29T10:00:00')"
            )
            req_id = cur.lastrowid
    finally:
        conn.close()

    token = generate_action_token(req_id)
    resp = client.post(
        "/api/notifications/decide",
        json={"id": req_id, "action": "decline", "token": token, "admin_note": "No overtime approved"},
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "declined"

    conn = tdb.get_connection()
    try:
        cr = conn.execute("SELECT status, admin_note FROM change_requests WHERE id = ?", (req_id,)).fetchone()
        assert cr["status"] == "declined"
        assert cr["admin_note"] == "No overtime approved"
    finally:
        conn.close()


def test_post_notifications_decide_approve_pin_reset():
    client = TestClient(app)
    conn = tdb.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO change_requests (kind, requester, employee, entry_id, week_start, reason, changes, status, created_at) "
                "VALUES ('pin_reset', 'John Doe', 'John Doe', '', '', 'Forgot PIN', '{}', 'pending', '2026-09-29T10:00:00')"
            )
            req_id = cur.lastrowid
    finally:
        conn.close()

    token = generate_action_token(req_id)
    resp = client.post(
        "/api/notifications/decide",
        json={"id": req_id, "action": "approve", "token": token},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["status"] == "approved"
    assert data["temp_pin"] is not None
    assert len(data["temp_pin"]) == 4

    conn = tdb.get_connection()
    try:
        cr = conn.execute("SELECT status FROM change_requests WHERE id = ?", (req_id,)).fetchone()
        assert cr["status"] == "approved"
    finally:
        conn.close()


# ── Packaged-app template lookup ────────────────────────────────────────────

def test_template_dirs_find_the_packaged_layout(tmp_path, monkeypatch):
    import sys
    import notification_decision_routes as ndr

    packaged = tmp_path / "access-hub" / "templates"
    packaged.mkdir(parents=True)
    (packaged / "notification_decision.html").write_text("x", encoding="utf-8")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.delenv("HUB_RESOURCES_DIR", raising=False)

    assert str(packaged) in ndr._template_dirs()


def test_template_dirs_prefer_the_update_overlay(tmp_path, monkeypatch):
    import notification_decision_routes as ndr

    overlay = tmp_path / "templates"
    overlay.mkdir()
    monkeypatch.setenv("HUB_RESOURCES_DIR", str(tmp_path))

    assert ndr._template_dirs()[0] == str(overlay)
