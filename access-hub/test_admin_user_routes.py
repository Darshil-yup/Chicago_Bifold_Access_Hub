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
                        "has_pin": True, "pin_set_at": "2026-09-01T00:00:00",
                        "is_disabled": False, "must_change_pin": False}],
             "created": [], "pins": {}, "disabled": {}, "must_change": {}}

    def _create(name, role, pin_hash, pin=None):
        if any(u["name"].lower() == name.strip().lower() for u in state["users"]):
            raise ValueError(f"A user named '{name}' already exists.")
        new = {"user_id": len(state["users"]) + 1, "name": name.strip(), "role": role.strip()}
        state["users"].append({**new, "has_pin": True, "pin_set_at": None,
                               "is_disabled": False, "must_change_pin": False, "has_password": bool(pin)})
        state["created"].append({**new, "pin_hash": pin_hash, "pin": pin})
        return new

    def _set_pin(uid, h, pin=None, clear_must_change=False):
        state["pins"][uid] = h
        for u in state["users"]:
            if u["user_id"] == uid:
                if pin:
                    u["has_password"] = True
                if clear_must_change:
                    u["must_change_pin"] = False
        return True

    def _update(uid, name=None, role=None):
        target = next((u for u in state["users"] if u["user_id"] == uid), None)
        if target is None:
            raise ValueError(f"No user with ID {uid}.")
        if name is not None:
            name = name.strip()
            if not name:
                raise ValueError("A user name is required.")
            if len(name) > 10 and any(u["name"].lower() == name.lower()
                                       and u["user_id"] != uid for u in state["users"]):
                raise ValueError(f"A user named '{name}' already exists.")
            if any(u["user_id"] != uid and u["name"].lower() == name.lower()
                   for u in state["users"]):
                raise ValueError(f"A user named '{name}' already exists.")
            target["name"] = name
        if role is not None:
            role = role.strip()
            if len(role) > 10:
                raise ValueError("Role is too long (max 10 characters).")
            target["role"] = role
        return {"user_id": uid, "name": target["name"], "role": target["role"]}

    def _set_disabled(uid, disabled):
        target = next((u for u in state["users"] if u["user_id"] == uid), None)
        if target is None:
            return False
        target["is_disabled"] = disabled
        state["disabled"][uid] = disabled
        return True

    def _set_must_change(uid, must_change):
        target = next((u for u in state["users"] if u["user_id"] == uid), None)
        if target is None:
            return False
        target["must_change_pin"] = must_change
        state["must_change"][uid] = must_change
        return True

    monkeypatch.setattr(app_users, "list_users_admin", lambda: state["users"])
    monkeypatch.setattr(app_users, "create_user", _create)
    monkeypatch.setattr(app_users, "set_pin_hash", _set_pin)
    monkeypatch.setattr(app_users, "update_user", _update)
    monkeypatch.setattr(app_users, "set_disabled", _set_disabled)
    monkeypatch.setattr(app_users, "set_must_change_pin", _set_must_change)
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


def test_role_longer_than_the_access_column_is_rejected(fake_dir, monkeypatch):
    """
    The Pydantic cap is a generous outer bound. The real limit is the width of
    T_AppUsers.[Access], introspected at write time -- so an oversized role
    surfaces from the write helper as 409, the same bucket as duplicate names.
    """
    # Simulate the ODBC-side length check: the fake `create_user` used by the
    # rest of this suite does not model it, so bolt it on for this one test.
    import app_users
    orig = fake_dir["users"]
    def _create(name, role, pin_hash, pin=None):
        if len(role) > 10:
            raise ValueError("Role is too long (max 10 characters).")
        # Fall through to a minimal insert so subsequent assertions can still work.
        new = {"user_id": len(orig) + 1, "name": name.strip(), "role": role.strip()}
        orig.append({**new, "has_pin": True, "pin_set_at": None,
                     "is_disabled": False, "must_change_pin": False})
        return new
    monkeypatch.setattr(app_users, "create_user", _create)
    r = client.post("/api/admin/users",
                    json={"name": "Nina", "role": "SuperAdministrator", "pin": "4821"})
    assert r.status_code == 409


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
    monkeypatch.setattr(app_users, "set_pin_hash", lambda *a, **kw: False)
    assert client.put("/api/admin/users/1/pin", json={"pin": "9137"}).status_code == 503


# ── listing ───────────────────────────────────────────────────────────────
def test_list_never_returns_hash_material(fake_dir):
    body = client.get("/api/admin/users").json()
    assert body[0]["has_pin"] is True
    blob = str(body).lower()
    assert "pinhash" not in blob and "pbkdf2" not in blob and "password" not in blob


# ── update (rename / role) ────────────────────────────────────────────────
def test_all_new_endpoints_require_auth(with_password, fake_dir):
    assert client.patch("/api/admin/users/1", json={"role": "Admin"}).status_code == 401
    assert client.post("/api/admin/users/1/disable").status_code == 401
    assert client.post("/api/admin/users/1/enable").status_code == 401
    assert client.post("/api/admin/users/1/force-pin-reset").status_code == 401


def test_update_name_and_role(fake_dir):
    r = client.patch("/api/admin/users/1", json={"name": "Brian K", "role": "Admin"})
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "Brian K" and body["role"] == "Admin"


def test_update_role_only_leaves_name_untouched(fake_dir):
    r = client.patch("/api/admin/users/1", json={"role": "Admin"})
    assert r.status_code == 200
    assert r.json() == {"user_id": 1, "name": "Brian", "role": "Admin"}


def test_update_empty_body_is_400(fake_dir):
    assert client.patch("/api/admin/users/1", json={}).status_code == 400


def test_update_blank_name_is_422(fake_dir):
    assert client.patch("/api/admin/users/1", json={"name": "   "}).status_code == 422


def test_update_unknown_user_404s(fake_dir):
    assert client.patch("/api/admin/users/999",
                        json={"name": "Ghost"}).status_code == 404


def test_update_duplicate_name_is_409(fake_dir):
    # Seed a second user, then try to rename Brian onto them.
    client.post("/api/admin/users", json={"name": "Nina", "role": "User", "pin": "4821"})
    r = client.patch("/api/admin/users/1", json={"name": "nina"})
    assert r.status_code == 409


def test_update_oversized_role_is_rejected(fake_dir):
    """Oversized roles fail at the write helper -> 409, same bucket as duplicates."""
    r = client.patch("/api/admin/users/1", json={"role": "SuperAdministrator"})
    assert r.status_code == 409


# ── disable / enable ──────────────────────────────────────────────────────
def test_disable_marks_user_disabled(fake_dir):
    r = client.post("/api/admin/users/1/disable")
    assert r.status_code == 200 and r.json()["is_disabled"] is True
    assert fake_dir["users"][0]["is_disabled"] is True


def test_enable_flips_disabled_back(fake_dir):
    client.post("/api/admin/users/1/disable")
    r = client.post("/api/admin/users/1/enable")
    assert r.status_code == 200 and r.json()["is_disabled"] is False
    assert fake_dir["users"][0]["is_disabled"] is False


def test_enable_clears_lockout(fake_dir):
    # Someone locks Brian out, admin re-enables him -- he should be able to try again.
    for _ in range(config.LOGIN_MAX_ATTEMPTS):
        login_throttle.record_failure("Brian")
    assert login_throttle.lock_state("Brian")["locked"] is True
    client.post("/api/admin/users/1/enable")
    assert login_throttle.lock_state("Brian")["locked"] is False


def test_disable_unknown_user_404s(fake_dir):
    assert client.post("/api/admin/users/999/disable").status_code == 404


def test_disable_locked_database_reports_503(fake_dir, monkeypatch):
    monkeypatch.setattr(app_users, "set_disabled", lambda *a: False)
    assert client.post("/api/admin/users/1/disable").status_code == 503


# ── force PIN reset ───────────────────────────────────────────────────────
def test_force_pin_reset_sets_flag(fake_dir):
    r = client.post("/api/admin/users/1/force-pin-reset")
    assert r.status_code == 200 and r.json()["must_change_pin"] is True
    assert fake_dir["users"][0]["must_change_pin"] is True


def test_force_pin_reset_unknown_user_404s(fake_dir):
    assert client.post("/api/admin/users/999/force-pin-reset").status_code == 404


# ── cancelling a forced reset ─────────────────────────────────────────────
# The flag could be set but never cleared: clicking "Force PIN" on the wrong
# person left them stuck at the change-PIN screen with no admin way back.
def test_clear_pin_reset_unsets_flag(fake_dir):
    client.post("/api/admin/users/1/force-pin-reset")
    assert fake_dir["users"][0]["must_change_pin"] is True

    r = client.post("/api/admin/users/1/clear-pin-reset")
    assert r.status_code == 200 and r.json()["must_change_pin"] is False
    assert fake_dir["users"][0]["must_change_pin"] is False


def test_clear_pin_reset_is_idempotent(fake_dir):
    assert client.post("/api/admin/users/1/clear-pin-reset").status_code == 200
    assert client.post("/api/admin/users/1/clear-pin-reset").status_code == 200
    assert fake_dir["users"][0]["must_change_pin"] is False


def test_clear_pin_reset_unknown_user_404s(fake_dir):
    assert client.post("/api/admin/users/999/clear-pin-reset").status_code == 404


def test_clear_pin_reset_requires_auth(with_password, fake_dir):
    assert client.post("/api/admin/users/1/clear-pin-reset").status_code == 401


def test_clear_pin_reset_surfaces_an_access_write_failure(fake_dir, monkeypatch):
    monkeypatch.setattr(app_users, "set_must_change_pin", lambda *a: False)
    assert client.post("/api/admin/users/1/clear-pin-reset").status_code == 503


# ── role list ─────────────────────────────────────────────────────────────
def test_canonical_roles_use_the_spelling_the_data_uses(fake_dir):
    """
    T_AppUsers spells it "Shop_Superviser". The canonical list carried a
    truncated "Shop_Supervise", and because the dropdown is the union of the
    two, the admin saw both with nothing to choose between them.
    """
    assert "Shop_Superviser" in app_users.CANONICAL_ROLES
    assert "Shop_Supervise" not in app_users.CANONICAL_ROLES


def test_role_list_has_no_near_duplicate_spellings(fake_dir):
    roles = app_users.CANONICAL_ROLES
    assert len(roles) == len(set(roles))
    # Nothing in the list should be a strict prefix of another entry -- that is
    # the shape a truncation bug takes, and it is invisible in a dropdown.
    for a in roles:
        for b in roles:
            assert not (a != b and b.startswith(a)), f"{b!r} looks like a longer {a!r}"


# ── disabled account cannot log in ────────────────────────────────────────
def test_disabled_user_cannot_login(fake_dir, monkeypatch):
    """A correct PIN on a disabled account returns 403, not 200."""
    from admin_user_routes import router  # noqa: F401 -- ensure module imported
    client.post("/api/admin/users", json={"name": "Nina", "role": "User", "pin": "4821"})
    stored = fake_dir["created"][0]["pin_hash"]
    client.post("/api/admin/users/2/disable")

    monkeypatch.setattr(app_users, "get_user", lambda n: {
        "user_id": 2, "username": "Nina", "role": "User",
        "stored_pin": stored, "modern_column": True,
        "is_disabled": True, "must_change_pin": False,
    } if n.strip().lower() == "nina" else None)

    r = client.post("/api/auth/login", json={"name": "Nina", "pin": "4821"})
    assert r.status_code == 403
    # A wrong PIN still returns 401 -- disable does not become an enumeration oracle.
    r2 = client.post("/api/auth/login", json={"name": "Nina", "pin": "0000"})
    assert r2.status_code == 401


def test_login_response_carries_must_change_pin(fake_dir, monkeypatch):
    """Admin flags a forced reset; the mobile app learns about it via login."""
    client.post("/api/admin/users", json={"name": "Nina", "role": "User", "pin": "4821"})
    stored = fake_dir["created"][0]["pin_hash"]
    client.post("/api/admin/users/2/force-pin-reset")

    monkeypatch.setattr(app_users, "get_user", lambda n: {
        "user_id": 2, "username": "Nina", "role": "User",
        "stored_pin": stored, "modern_column": True,
        "is_disabled": False, "must_change_pin": True,
    } if n.strip().lower() == "nina" else None)

    r = client.post("/api/auth/login", json={"name": "Nina", "pin": "4821"})
    assert r.status_code == 200
    assert r.json()["must_change_pin"] is True


def test_change_pin_clears_must_change_flag(fake_dir, monkeypatch):
    """After a forced reset is honoured, the flag is cleared so it does not fire again."""
    client.post("/api/admin/users", json={"name": "Nina", "role": "User", "pin": "4821"})
    stored = fake_dir["created"][0]["pin_hash"]

    monkeypatch.setattr(app_users, "get_user", lambda n: {
        "user_id": 2, "username": "Nina", "role": "User",
        "stored_pin": stored, "modern_column": True,
        "is_disabled": False, "must_change_pin": True,
    } if n.strip().lower() == "nina" else None)

    r = client.put("/api/auth/change-pin", json={
        "name": "Nina", "current_pin": "4821", "new_pin": "9137"
    })
    assert r.status_code == 200
    # set_pin_hash was invoked with clear_must_change=True -> the fake dir's user has it False.
    assert fake_dir["users"][1]["must_change_pin"] is False


def test_the_real_list_never_carries_the_stored_password(monkeypatch):
    """list_users_admin reads T_AppUsers.Password (the legacy plain-text column) but must only say whether one is set."""
    class Cur:
        def execute(self, *a, **kw):
            return self

        def fetchall(self):
            return [(1, "Brian", "Sales", "hash", None, False, False, "9137"), (2, "Joyce", "Accountant", None, None, False, False, "")]

    class Conn:
        def cursor(self):
            return Cur()

        def close(self):
            pass

    monkeypatch.setattr(app_users, "get_connection", lambda: Conn())
    monkeypatch.setattr(app_users, "columns_present", lambda c: True)
    monkeypatch.setattr(app_users, "admin_columns_present", lambda c: True)
    rows = app_users.list_users_admin()
    assert [r["has_password"] for r in rows] == [True, False]
    assert "9137" not in str(rows) and all("password" not in r for r in rows)
