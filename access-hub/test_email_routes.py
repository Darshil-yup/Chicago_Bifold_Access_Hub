"""
Tests for email administration endpoints (/api/email/*).
Ensures auth enforcement, write-only secret safety, address validation,
rules management, template preview, and outbox operations.
"""
import pytest
from fastapi.testclient import TestClient

import config
import dashboard_auth
import database
from main import app
from mailer import email_store
from mailer.fake_provider import FakeEmailProvider
from mailer.sender import set_test_provider

client = TestClient(app)


@pytest.fixture(autouse=True)
def setup_routes_db(tmp_path, monkeypatch):
    test_db = str(tmp_path / "routes_test.db")
    monkeypatch.setattr(config, "QUEUE_DB_PATH", test_db)
    monkeypatch.setattr(config, "EMAIL_ENABLED", False)
    monkeypatch.setattr(database, "DB_PATH", test_db)
    database.init_db()
    email_store.init_email_db(db_path=test_db)
    yield test_db


@pytest.fixture
def auth_override():
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"user": "admin"}
    yield
    app.dependency_overrides.clear()


# ── Auth Enforcement ────────────────────────────────────────────────────────

def test_routes_require_authentication(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "secret123")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])

    r_status = client.get("/api/email/status")
    assert r_status.status_code in (401, 303)

    r_settings = client.get("/api/email/settings")
    assert r_settings.status_code in (401, 303)

    r_put = client.put("/api/email/settings", json={"enabled": True})
    assert r_put.status_code in (401, 303)


# ── Status & Settings ────────────────────────────────────────────────────────

def test_get_email_status(auth_override):
    r = client.get("/api/email/status")
    assert r.status_code == 200
    data = r.json()
    assert "enabled" in data
    assert "provider" in data
    assert "queued" in data
    assert "sent" in data
    assert "failed" in data


def test_get_email_settings_hides_password(auth_override, setup_routes_db):
    email_store.set_secret("smtp_password", "PlaintextSecret", db_path=setup_routes_db)

    r = client.get("/api/email/settings")
    assert r.status_code == 200
    data = r.json()
    assert "password" not in data  # NEVER returned
    assert data["password_set"] is True
    assert "host" in data
    assert "port" in data


def test_save_email_settings_and_preserve_password(auth_override, setup_routes_db):
    email_store.set_secret("smtp_password", "OriginalSecret", db_path=setup_routes_db)

    # Save new settings without providing password (None/omitted)
    payload = {
        "enabled": True,
        "provider": "smtp",
        "host": "smtp.gmail.com",
        "port": 587,
        "tls": True,
        "user": "alerts@chicagobifold.com",
        "from_address": "alerts@chicagobifold.com",
        "reply_to": "info@chicagobifold.com",
        "dev_redirect": "",
    }
    r = client.put("/api/email/settings", json=payload)
    assert r.status_code == 200

    # Assert settings were saved
    s = email_store.get_all_settings(db_path=setup_routes_db)
    assert s["smtp_host"] == "smtp.gmail.com"
    assert s["enabled"] == "1"

    # Password should still be preserved
    assert email_store.get_secret("smtp_password", db_path=setup_routes_db) == "OriginalSecret"

    # Now update password explicitly
    payload["password"] = "BrandNewSecretPassword"
    r2 = client.put("/api/email/settings", json=payload)
    assert r2.status_code == 200
    assert email_store.get_secret("smtp_password", db_path=setup_routes_db) == "BrandNewSecretPassword"


def test_save_email_settings_rejects_invalid_email(auth_override):
    payload = {
        "enabled": True,
        "provider": "smtp",
        "host": "smtp.example.com",
        "port": 587,
        "tls": True,
        "user": "admin",
        "from_address": "invalid-from-email",
        "reply_to": "",
    }
    r = client.put("/api/email/settings", json=payload)
    assert r.status_code == 422


# ── Test Email Dispatch ──────────────────────────────────────────────────────

def test_send_test_email(auth_override, setup_routes_db):
    fake = FakeEmailProvider()
    set_test_provider(fake)
    try:
        r = client.post("/api/email/test", json={"to": "verifier@example.com"})
        assert r.status_code == 200
        data = r.json()
        assert data["success"] is True
        assert len(fake.sent_messages) == 1
        assert "verifier@example.com" in fake.sent_messages[0].to
    finally:
        set_test_provider(None)


def test_send_test_email_rejects_invalid_to(auth_override):
    r = client.post("/api/email/test", json={"to": "not-an-email"})
    assert r.status_code == 422


# ── Rules Management ─────────────────────────────────────────────────────────

def test_list_and_update_rules(auth_override, setup_routes_db):
    r = client.get("/api/email/rules")
    assert r.status_code == 200
    rules = r.json()
    assert len(rules) >= 5

    # Update rule
    update_payload = {
        "enabled": True,
        "recipients": "boss@example.com, tech@example.com",
        "mode": "instant",
    }
    r_put = client.put("/api/email/rules/pin_reset_requested", json=update_payload)
    assert r_put.status_code == 200

    saved = email_store.get_rule("pin_reset_requested", db_path=setup_routes_db)
    assert saved["enabled"] == 1
    assert "boss@example.com" in saved["recipients"]


def test_update_rule_rejects_invalid_recipients(auth_override):
    r = client.put(
        "/api/email/rules/pin_reset_requested",
        json={"enabled": True, "recipients": "good@example.com, bad-email", "mode": "instant"},
    )
    assert r.status_code == 422


# ── Templates & Preview ──────────────────────────────────────────────────────

def test_template_preview(auth_override):
    r = client.get("/api/email/templates/pin_reset_requested")
    assert r.status_code == 200
    data = r.json()
    assert "preview" in data
    assert "PIN Reset" in data["preview"]["subject"]

    # Post custom preview
    r_prev = client.post(
        "/api/email/templates/pin_reset_requested/preview",
        json={"payload": {"name": "Alice Tester", "note": "Battery died"}},
    )
    assert r_prev.status_code == 200
    preview = r_prev.json()
    assert "Alice Tester" in preview["subject"]
    assert "Battery died" in preview["body_text"]


# ── Outbox Management ────────────────────────────────────────────────────────

def test_outbox_list_retry_and_discard(auth_override, setup_routes_db):
    email_store.enqueue_email("evt1", "a@b.com", "Subject", "Body", db_path=setup_routes_db)
    rows = email_store.get_outbox(db_path=setup_routes_db)
    msg_id = rows[0]["id"]

    # Mark as failed
    email_store.mark_failed(msg_id, "Temporary network timeout", db_path=setup_routes_db)

    # List outbox
    r_list = client.get("/api/email/outbox")
    assert r_list.status_code == 200
    assert len(r_list.json()) == 1

    # Retry message
    r_retry = client.post(f"/api/email/outbox/{msg_id}/retry")
    assert r_retry.status_code == 200
    row_retried = email_store.get_outbox(db_path=setup_routes_db)[0]
    assert row_retried["status"] == "queued"
    assert row_retried["last_error"] is None

    # Discard message
    r_discard = client.delete(f"/api/email/outbox/{msg_id}")
    assert r_discard.status_code == 200
    row_discarded = email_store.get_outbox(db_path=setup_routes_db)[0]
    assert row_discarded["status"] == "discarded"


# ── Production hardening ─────────────────────────────────────────────────────

def _settings_payload(**over):
    base = {
        "enabled": True, "provider": "smtp", "host": "smtp.example.com", "port": 587, "tls": True,
        "user": "", "from_address": "hub@example.com", "reply_to": "", "dev_redirect": "",
    }
    base.update(over)
    return base


def test_enable_requires_host(auth_override):
    r = client.put("/api/email/settings", json=_settings_payload(host="  "))
    assert r.status_code == 422
    assert "host" in r.json()["detail"].lower()


def test_unknown_provider_rejected(auth_override):
    r = client.put("/api/email/settings", json=_settings_payload(provider="carrier-pigeon"))
    assert r.status_code == 422


def test_invalid_reply_to_rejected(auth_override):
    r = client.put("/api/email/settings", json=_settings_payload(reply_to="not-an-address"))
    assert r.status_code == 422


def test_dev_redirect_round_trips_and_shows_in_status(auth_override):
    r = client.put("/api/email/settings", json=_settings_payload(dev_redirect="tester@example.com"))
    assert r.status_code == 200
    assert client.get("/api/email/settings").json()["dev_redirect"] == "tester@example.com"
    assert client.get("/api/email/status").json()["dev_redirect"] == "tester@example.com"

    client.put("/api/email/settings", json=_settings_payload(dev_redirect=""))
    assert client.get("/api/email/status").json()["dev_redirect"] == ""
