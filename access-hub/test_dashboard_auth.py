"""
Hermetic tests for the Phase 4 dashboard auth (HMAC session cookie) and
the sync-history endpoint.
"""
import pytest
from fastapi.testclient import TestClient

import config
import dashboard_auth
from main import app
from database import get_db_connection, init_db

client = TestClient(app)


@pytest.fixture()
def with_password(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_SECRET", "fixed-test-secret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])
    yield


@pytest.fixture(autouse=True)
def _fresh():
    init_db()
    yield


# ── open when no password configured ───────────────────────────────────────
def test_open_when_no_password():
    # default config in tests has no DASHBOARD_PASSWORD
    assert client.get("/api/dashboard-data").status_code == 200
    assert client.get("/dashboard").status_code == 200


# ── locked down when password set ─────────────────────────────────────────
def test_dashboard_data_401_without_session(with_password):
    r = client.get("/api/dashboard-data")
    assert r.status_code == 401


def test_dashboard_html_redirects_to_login(with_password):
    r = client.get("/dashboard", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"].startswith("/login")


def test_admin_endpoints_require_auth(with_password):
    conn = get_db_connection()
    with conn:
        cur = conn.execute(
            "INSERT INTO pending_transactions "
            "(transaction_type, payload, employee_name, created_at, synced, status) "
            "VALUES ('mto','{}','A',datetime('now'),0,'needs_review')"
        )
        qid = cur.lastrowid
    conn.close()
    assert client.post(f"/api/queue/{qid}/retry").status_code == 401
    assert client.post(f"/api/queue/{qid}/discard").status_code == 401
    assert client.patch(f"/api/queue/{qid}", json={"employee_name": "B"}).status_code == 401


# ── login flow ───────────────────────────────────────────────────────────
# The Hub owner (Sunil) and Timesheet workers now share one login screen at
# /login: typing "sunil" as the username checks DASHBOARD_PASSWORD, anything
# else is looked up as a Timesheet employee name + PIN.
def test_login_wrong_password(with_password):
    r = client.post("/login", data={"username": "sunil", "password": "nope", "next": "/dashboard"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert "error=" in r.headers["location"]


def test_login_then_access(with_password):
    r = client.post("/login", data={"username": "sunil", "password": "s3cret", "next": "/dashboard"},
                    follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/dashboard"
    cookie = r.cookies.get(dashboard_auth.COOKIE_NAME)
    assert cookie and dashboard_auth.cookie_valid(cookie)

    c2 = TestClient(app)
    c2.cookies.set(dashboard_auth.COOKIE_NAME, cookie)
    assert c2.get("/api/dashboard-data").status_code == 200
    assert c2.get("/dashboard").status_code == 200


def test_login_owner_username_is_case_insensitive(with_password):
    r = client.post("/login", data={"username": "Sunil", "password": "s3cret", "next": "/dashboard"},
                    follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/dashboard"
    cookie = r.cookies.get(dashboard_auth.COOKIE_NAME)
    assert cookie and dashboard_auth.cookie_valid(cookie)


def test_logout_clears_cookie(with_password):
    r = client.get("/dashboard/logout", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


# ── IP allowlist bypasses the cookie ─────────────────────────────────────
def test_ip_allowlist(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", ["testclient"])  # TestClient host
    assert client.get("/api/dashboard-data").status_code == 200


# ── auto-sync settings ────────────────────────────────────────────────────
def test_auto_sync_settings_requires_auth(with_password):
    assert client.get("/api/settings/auto-sync").status_code == 401
    assert client.put("/api/settings/auto-sync", json={"enabled": True, "interval_seconds": 30}).status_code == 401


def test_auto_sync_settings_get_and_put():
    r = client.put("/api/settings/auto-sync", json={"enabled": True, "interval_seconds": 20})
    assert r.status_code == 200
    assert r.json() == {"enabled": True, "interval_seconds": 20}

    r2 = client.get("/api/settings/auto-sync")
    assert r2.json() == {"enabled": True, "interval_seconds": 20}


def test_auto_sync_settings_rejects_out_of_range_interval():
    r = client.put("/api/settings/auto-sync", json={"enabled": True, "interval_seconds": 2})
    assert r.status_code == 422  # below the 5s floor


# ── sync history ─────────────────────────────────────────────────────────
def test_sync_history_records_and_lists():
    from sync_runner import _write_sync_log
    _write_sync_log(3, 2, 1, "cli")
    r = client.get("/api/sync-history", params={"limit": 5})
    assert r.status_code == 200
    body = r.json()
    assert body and body[0]["processed"] == 3
    assert body[0]["succeeded"] == 2 and body[0]["failed"] == 1
    assert body[0]["trigger"] == "cli"
