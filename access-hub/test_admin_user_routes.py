"""
Hermetic tests for admin user management. app_users is stubbed; the real
Access round-trip is covered in test_auth_access_e2e.py.
"""
import pytest
from fastapi.testclient import TestClient

import app_users
import config
import dashboard_auth
import hub_auth
import login_throttle
from database import get_db_connection, init_db
from main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _clean():
    init_db()
    conn = get_db_connection()
    try:
        with conn:
            conn.execute("DELETE FROM login_attempts")
    finally:
        conn.close()
    yield


@pytest.fixture()
def fake_dir(monkeypatch):
    """An in-memory T_AppUsers."""
    state = {"users": [{"user_id": 1, "name": "Brian", "role": "Sales",
                        "has_pin": True, "pin_set_at": "2026-09-01T00:00:00"}],
             "created": [], "pins": {}}

    def _create(name, role, pin_hash):
        if any(u["name"].lower() == name.strip().lower() for u in state["users"]):
            raise ValueError(f"A user named '{name}' already exists.")
        new = {"user_id": len(state["users"]) + 1, "name": name.strip(), "role": role.strip()}
        state["users"].append({**new, "has_pin": True, "pin_set_at": None})
        state["created"].append({**new, "pin_hash": pin_hash})
        return new

    def _set_pin(uid, h):
        state["pins"][uid] = h
        return True

    monkeypatch.setattr(app_users, "list_users_admin", lambda: state["users"])
    monkeypatch.setattr(app_users, "create_user", _create)
    monkeypatch.setattr(app_users, "set_pin_hash", _set_pin)
    return state


@pytest.fixture()
def with_password(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_SECRET", "fixed-test-secret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])


def _authed() -> TestClient:
    cookie, _ = dashboard_auth.make_cookie_value()
    c = TestClient(app)
    c.cookies.set(dashboard_auth.COOKIE_NAME, cookie)
    return c


# ── auth: this is the endpoint the old server left wide open ──────────────
def test_all_admin_user_endpoints_require_auth(with_password, fake_dir):
    assert client.get("/api/admin/users").status_code == 401
    assert client.post("/api/admin/users",
                       json={"name": "M", "role": "User", "pin": "1234"}).status_code == 401
    assert client.put("/api/admin/users/1/pin", json={"pin": "1234"}).status_code == 401


def test_authenticated_admin_can_create(with_password, fake_dir):
    r = _authed().post("/api/admin/users",
                       json={"name": "Nina", "role": "User", "pin": "4821"})
    assert r.status_code == 201
    assert r.json()["name"] == "Nina"


# ── create ────────────────────────────────────────────────────────────────
def test_create_stores_a_hash_not_the_pin(fake_dir):
    r = client.post("/api/admin/users", json={"name": "Nina", "role": "User", "pin": "4821"})
    assert r.status_code == 201
    stored = fake_dir["created"][0]["pin_hash"]
    assert "4821" not in stored
    assert hub_auth.is_modern_hash(stored)
    assert hub_auth.verify_pin("4821", stored) == (True, None)


def test_created_user_can_actually_log_in(fake_dir, monkeypatch):
    """End of the loop: admin creates -> that person signs in on the app."""
    client.post("/api/admin/users", json={"name": "Nina", "role": "User", "pin": "4821"})
    stored = fake_dir["created"][0]["pin_hash"]

    monkeypatch.setattr(app_users, "get_user", lambda n: {
        "user_id": 2, "username": "Nina", "role": "User",
        "stored_pin": stored, "modern_column": True,
    } if n.strip().lower() == "nina" else None)

    ok = client.post("/api/auth/login", json={"name": "Nina", "pin": "4821"})
    assert ok.status_code == 200 and ok.json()["name"] == "Nina"
    assert client.post("/api/auth/login",
                       json={"name": "Nina", "pin": "0000"}).status_code == 401


def test_duplicate_name_is_rejected(fake_dir):
    r = client.post("/api/admin/users", json={"name": "Brian", "role": "User", "pin": "4821"})
    assert r.status_code == 409


def test_duplicate_name_is_rejected_case_insensitively(fake_dir):
    """Login matches on name, so 'brian' and 'Brian' would be ambiguous."""
    r = client.post("/api/admin/users", json={"name": "  brian ", "role": "User", "pin": "4821"})
    assert r.status_code == 409


def test_role_longer_than_the_access_column_is_rejected(fake_dir):
    r = client.post("/api/admin/users",
                    json={"name": "Nina", "role": "SuperAdministrator", "pin": "4821"})
    assert r.status_code == 422  # Access column is 10 chars; would truncate silently


@pytest.mark.parametrize("pin", ["12", "abcd", "12a4", ""])
def test_bad_pins_rejected(fake_dir, pin):
    r = client.post("/api/admin/users", json={"name": "Nina", "role": "User", "pin": pin})
    assert r.status_code == 422


@pytest.mark.parametrize("name", ["", "   "])
def test_blank_names_rejected(fake_dir, name):
    r = client.post("/api/admin/users", json={"name": name, "role": "User", "pin": "4821"})
    assert r.status_code == 422


def test_name_and_role_are_trimmed(fake_dir):
    client.post("/api/admin/users", json={"name": "  Nina  ", "role": " User ", "pin": "4821"})
    assert fake_dir["created"][0]["name"] == "Nina"
    assert fake_dir["created"][0]["role"] == "User"


def test_locked_database_reports_503(fake_dir, monkeypatch):
    def _boom(*a):
        raise RuntimeError("locked")
    monkeypatch.setattr(app_users, "create_user", _boom)
    r = client.post("/api/admin/users", json={"name": "Nina", "role": "User", "pin": "4821"})
    assert r.status_code == 503


# ── reset PIN ─────────────────────────────────────────────────────────────
def test_reset_pin_sets_a_new_hash(fake_dir):
    r = client.put("/api/admin/users/1/pin", json={"pin": "9137"})
    assert r.status_code == 200
    assert hub_auth.verify_pin("9137", fake_dir["pins"][1]) == (True, None)


def test_reset_pin_clears_an_existing_lockout(fake_dir):
    """A reset is useless if the user is still locked out afterwards."""
    for _ in range(config.LOGIN_MAX_ATTEMPTS):
        login_throttle.record_failure("Brian")
    assert login_throttle.lock_state("Brian")["locked"] is True

    assert client.put("/api/admin/users/1/pin", json={"pin": "9137"}).status_code == 200
    assert login_throttle.lock_state("Brian")["locked"] is False


def test_reset_pin_unknown_user_404s(fake_dir):
    assert client.put("/api/admin/users/999/pin", json={"pin": "9137"}).status_code == 404


def test_reset_pin_reports_a_locked_database(fake_dir, monkeypatch):
    monkeypatch.setattr(app_users, "set_pin_hash", lambda *a: False)
    assert client.put("/api/admin/users/1/pin", json={"pin": "9137"}).status_code == 503


# ── listing ───────────────────────────────────────────────────────────────
def test_list_never_returns_hash_material(fake_dir):
    body = client.get("/api/admin/users").json()
    assert body[0]["has_pin"] is True
    blob = str(body).lower()
    assert "pinhash" not in blob and "pbkdf2" not in blob and "password" not in blob
