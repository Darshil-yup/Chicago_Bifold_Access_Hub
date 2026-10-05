"""
API tests for Hub-owned mobile-app auth. app_users is stubbed so none of this
touches an .accdb.
"""
import hashlib
import hmac as _hmac

import pytest
from fastapi.testclient import TestClient

import app_users
import auth_routes
import config
import hub_auth
from database import get_db_connection, init_db
from main import app

client = TestClient(app)

USER = {"user_id": 7, "username": "Darshil", "role": "Admin", "modern_column": True}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    init_db()
    conn = get_db_connection()
    try:
        with conn:
            conn.execute("DELETE FROM login_attempts")
    finally:
        conn.close()
    monkeypatch.setattr(config, "LOGIN_MAX_ATTEMPTS", 3)
    monkeypatch.setattr(config, "LOGIN_LOCKOUT_MINUTES", 15)
    monkeypatch.setattr(config, "OFFLINE_LOGIN_DAYS", 14)
    yield


_UNSET = object()  # so stored=None can mean "this user has no PIN", not "use the default"


def stub_user(monkeypatch, *, pin="1234", stored=_UNSET, modern=True, missing=False):
    """Install a fake T_AppUsers containing exactly one user."""
    written = {}
    record = None if missing else {
        **USER,
        "stored_pin": hub_auth.hash_pin(pin) if stored is _UNSET else stored,
        "modern_column": modern,
    }

    monkeypatch.setattr(app_users, "get_user",
                        lambda name: record if record and name.strip().lower() == "darshil" else None)
    monkeypatch.setattr(app_users, "list_usernames",
                        lambda: [{"name": "Darshil", "role": "Admin"}])

    def _set(uid, h, pin=None, clear_must_change=False):
        written["user_id"], written["hash"] = uid, h
        written["clear_must_change"] = clear_must_change
        if pin is not None:
            written["pin"] = pin
        return modern
    monkeypatch.setattr(app_users, "set_pin_hash", _set)
    return written


# ── login ─────────────────────────────────────────────────────────────────
def test_login_success(monkeypatch):
    stub_user(monkeypatch, pin="1234")
    r = client.post("/api/auth/login", json={"name": "Darshil", "pin": "1234"})
    assert r.status_code == 200
    body = r.json()
    assert body["success"] is True
    assert body["name"] == "Darshil" and body["role"] == "Admin"


def test_login_wrong_pin(monkeypatch):
    stub_user(monkeypatch, pin="1234")
    r = client.post("/api/auth/login", json={"name": "Darshil", "pin": "9999"})
    assert r.status_code == 401


def test_login_is_case_insensitive_on_name(monkeypatch):
    stub_user(monkeypatch, pin="1234")
    assert client.post("/api/auth/login", json={"name": "darshil", "pin": "1234"}).status_code == 200


def test_unknown_user_is_indistinguishable_from_a_wrong_pin(monkeypatch):
    """The old server returned 404 vs 401, which enumerated the employee list."""
    stub_user(monkeypatch, pin="1234")
    unknown = client.post("/api/auth/login", json={"name": "Mallory", "pin": "1234"})
    wrong = client.post("/api/auth/login", json={"name": "Darshil", "pin": "0000"})
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json()["detail"] == wrong.json()["detail"]


def test_user_with_no_pin_set_cannot_log_in(monkeypatch):
    stub_user(monkeypatch, stored=None)
    assert client.post("/api/auth/login", json={"name": "Darshil", "pin": "1234"}).status_code == 401
    assert client.post("/api/auth/login", json={"name": "Darshil", "pin": ""}).status_code == 422


# ── legacy migration ──────────────────────────────────────────────────────
def _legacy(pin):
    return _hmac.new(config.LEGACY_PIN_SECRET.encode(), pin.encode(), hashlib.sha256).hexdigest()


def test_legacy_hmac_user_logs_in_and_is_upgraded(monkeypatch):
    written = stub_user(monkeypatch, stored=_legacy("1234"))
    assert client.post("/api/auth/login", json={"name": "Darshil", "pin": "1234"}).status_code == 200
    assert written["user_id"] == 7
    assert hub_auth.is_modern_hash(written["hash"])


def test_legacy_plaintext_user_logs_in_and_is_upgraded(monkeypatch):
    written = stub_user(monkeypatch, stored="1234")
    assert client.post("/api/auth/login", json={"name": "Darshil", "pin": "1234"}).status_code == 200
    assert hub_auth.is_modern_hash(written["hash"])


def test_login_still_succeeds_when_the_upgrade_write_fails(monkeypatch):
    """Access locked mid-login must not cost the user their session."""
    stub_user(monkeypatch, stored=_legacy("1234"))
    monkeypatch.setattr(app_users, "set_pin_hash", lambda *a, **k: False)
    assert client.post("/api/auth/login", json={"name": "Darshil", "pin": "1234"}).status_code == 200


def test_no_upgrade_attempted_before_the_schema_migration(monkeypatch):
    written = stub_user(monkeypatch, stored=_legacy("1234"), modern=False)
    assert client.post("/api/auth/login", json={"name": "Darshil", "pin": "1234"}).status_code == 200
    assert written == {}, "must not try to write PinHash when the column is absent"


# ── offline verifier ──────────────────────────────────────────────────────
def test_login_returns_a_usable_offline_verifier(monkeypatch):
    stub_user(monkeypatch, pin="1234")
    off = client.post("/api/auth/login", json={"name": "Darshil", "pin": "1234"}).json()["offline"]
    assert off["days"] == 14 and off["expires_at"]
    # the device must be able to check the PIN locally with it
    assert hub_auth.verify_pin("1234", off["verifier"])[0] is True
    assert hub_auth.verify_pin("9999", off["verifier"])[0] is False


def test_offline_verifier_is_not_the_stored_hash(monkeypatch):
    """Freshly salted per login, so a stolen device does not reveal the DB value."""
    stored = hub_auth.hash_pin("1234")
    stub_user(monkeypatch, stored=stored)
    off = client.post("/api/auth/login", json={"name": "Darshil", "pin": "1234"}).json()["offline"]
    assert off["verifier"] != stored


def test_offline_can_be_disabled(monkeypatch):
    stub_user(monkeypatch, pin="1234")
    monkeypatch.setattr(config, "OFFLINE_LOGIN_DAYS", 0)
    assert client.post("/api/auth/login", json={"name": "Darshil", "pin": "1234"}).json()["offline"] is None


# ── lockout ───────────────────────────────────────────────────────────────
def test_lockout_after_repeated_failures(monkeypatch):
    stub_user(monkeypatch, pin="1234")
    for _ in range(3):
        client.post("/api/auth/login", json={"name": "Darshil", "pin": "0000"})
    r = client.post("/api/auth/login", json={"name": "Darshil", "pin": "1234"})
    assert r.status_code == 429, "correct PIN must still be refused while locked"
    assert "Retry-After" in r.headers


def test_lockout_also_applies_to_unknown_names(monkeypatch):
    """Otherwise the endpoint is a free 10,000-guess oracle per made-up name."""
    stub_user(monkeypatch, missing=True)
    for _ in range(3):
        client.post("/api/auth/login", json={"name": "Mallory", "pin": "0000"})
    assert client.post("/api/auth/login", json={"name": "Mallory", "pin": "0000"}).status_code == 429


def test_successful_login_clears_the_counter(monkeypatch):
    stub_user(monkeypatch, pin="1234")
    client.post("/api/auth/login", json={"name": "Darshil", "pin": "0000"})
    client.post("/api/auth/login", json={"name": "Darshil", "pin": "1234"})
    for _ in range(2):
        assert client.post("/api/auth/login", json={"name": "Darshil", "pin": "0000"}).status_code == 401


# ── change-pin ────────────────────────────────────────────────────────────
def test_change_pin_success(monkeypatch):
    written = stub_user(monkeypatch, pin="1234")
    r = client.put("/api/auth/change-pin",
                   json={"name": "Darshil", "current_pin": "1234", "new_pin": "5678"})
    assert r.status_code == 200
    assert hub_auth.verify_pin("5678", written["hash"]) == (True, None)


def test_change_pin_rejects_wrong_current(monkeypatch):
    stub_user(monkeypatch, pin="1234")
    r = client.put("/api/auth/change-pin",
                   json={"name": "Darshil", "current_pin": "0000", "new_pin": "5678"})
    assert r.status_code == 401


def test_change_pin_rejects_reusing_the_same_pin(monkeypatch):
    stub_user(monkeypatch, pin="1234")
    r = client.put("/api/auth/change-pin",
                   json={"name": "Darshil", "current_pin": "1234", "new_pin": "1234"})
    assert r.status_code == 400


def test_change_pin_enforces_a_minimum_length(monkeypatch):
    stub_user(monkeypatch, pin="1234")
    r = client.put("/api/auth/change-pin",
                   json={"name": "Darshil", "current_pin": "1234", "new_pin": "12"})
    assert r.status_code == 422


def test_change_pin_refuses_before_the_schema_migration(monkeypatch):
    """Better a clear 503 than silently writing a PIN into the 16-char Password column."""
    stub_user(monkeypatch, pin="1234", modern=False)
    r = client.put("/api/auth/change-pin",
                   json={"name": "Darshil", "current_pin": "1234", "new_pin": "5678"})
    assert r.status_code == 503


def test_change_pin_reports_a_locked_database(monkeypatch):
    stub_user(monkeypatch, pin="1234")
    monkeypatch.setattr(app_users, "set_pin_hash", lambda *a, **k: False)
    r = client.put("/api/auth/change-pin",
                   json={"name": "Darshil", "current_pin": "1234", "new_pin": "5678"})
    assert r.status_code == 503


# ── employees ─────────────────────────────────────────────────────────────
def test_employees_lists_names_without_credentials(monkeypatch):
    stub_user(monkeypatch)
    body = client.get("/api/employees").json()
    assert body == [{"name": "Darshil", "role": "Admin"}]
    assert "pin" not in str(body).lower() and "password" not in str(body).lower()


# ── registration is gone ──────────────────────────────────────────────────
def test_self_registration_is_not_exposed():
    """The old server let anyone append themselves to the employee sheet."""
    r = client.post("/api/auth/register", json={"name": "Mallory", "pin": "1234"})
    assert r.status_code in (404, 405)
