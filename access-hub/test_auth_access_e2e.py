r"""
End-to-end auth against a REAL Access database.

Marked `access`, so it is deselected by default. Point it at a dev copy, never
the live file:

    set ACCESS_DB_PATH=D:\HubDevDB\DBMS_be_dev.accdb
    pytest -m access test_auth_access_e2e.py -v

It proves the things the hermetic suite has to stub: that the migrated
PinHash/PinSetAt columns exist and are wide enough for a real PBKDF2 hash,
that app_users round-trips through ODBC, and that a legacy credential is
actually rewritten in the database on first login.

Every test restores the PinHash it found, so the dev DB is left as it was.
"""
import os

import pytest
from fastapi.testclient import TestClient

import app_users
import config
import hub_auth
from database import get_db_connection, init_db
from main import app

pytestmark = pytest.mark.access

client = TestClient(app)


def _live_file() -> str:
    return (os.getenv("ACCESS_DB_PATH") or getattr(config, "ACCESS_DB_PATH", "") or "").lower()


@pytest.fixture(scope="module", autouse=True)
def _guard_against_the_live_db():
    """Refuse to run against the production .accdb -- these tests write."""
    path = _live_file()
    if not path:
        pytest.skip("ACCESS_DB_PATH not set")
    if path.startswith("z:") or "dbms_be.accdb" in os.path.basename(path):
        pytest.skip(f"Refusing to run write tests against the live database ({path}). "
                    "Point ACCESS_DB_PATH at a copy.")
    app_users.reset_column_cache()


def _raw_pin_hash(user_id: int):
    from access_bridge_test import get_connection
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT PinHash FROM T_AppUsers WHERE UserID = ?", (user_id,))
        row = cur.fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def _restore_pin_hash(user_id: int, value):
    from access_bridge_test import get_connection
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("UPDATE T_AppUsers SET PinHash = ? WHERE UserID = ?", (value, user_id))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def subject():
    """A real T_AppUsers row, with its PinHash saved and restored verbatim."""
    if not app_users.columns_present():
        pytest.skip("PinHash/PinSetAt missing - run tools/migrate_app_users.py --apply on the copy")

    name = app_users.list_usernames()[0]["name"]
    record = app_users.get_user(name)
    original_hash = _raw_pin_hash(record["user_id"])

    init_db()
    conn = get_db_connection()
    try:
        with conn:
            conn.execute("DELETE FROM login_attempts")
    finally:
        conn.close()

    try:
        yield record
    finally:
        _restore_pin_hash(record["user_id"], original_hash)
        app_users.reset_column_cache()


def test_schema_has_the_pin_columns():
    assert app_users.columns_present() is True


def test_a_real_pbkdf2_hash_fits_and_round_trips(subject):
    written = hub_auth.hash_pin("4821")
    assert app_users.set_pin_hash(subject["user_id"], written) is True

    app_users.reset_column_cache()
    back = app_users.get_user(subject["username"])
    assert back["stored_pin"] == written, "TEXT(255) must not truncate the hash"
    assert hub_auth.verify_pin("4821", back["stored_pin"]) == (True, None)


def test_login_endpoint_against_real_access(subject):
    app_users.set_pin_hash(subject["user_id"], hub_auth.hash_pin("4821"))

    ok = client.post("/api/auth/login", json={"name": subject["username"], "pin": "4821"})
    assert ok.status_code == 200
    assert ok.json()["name"] == subject["username"]
    assert hub_auth.verify_pin("4821", ok.json()["offline"]["verifier"])[0] is True

    bad = client.post("/api/auth/login", json={"name": subject["username"], "pin": "0000"})
    assert bad.status_code == 401


def test_legacy_credential_is_rewritten_in_the_database(subject):
    """The migration path that matters: a Sheets-era hash upgrades on first login."""
    import hashlib
    import hmac as _hmac
    legacy = _hmac.new(config.LEGACY_PIN_SECRET.encode(), b"4821", hashlib.sha256).hexdigest()
    app_users.set_pin_hash(subject["user_id"], legacy)

    assert client.post("/api/auth/login",
                       json={"name": subject["username"], "pin": "4821"}).status_code == 200

    app_users.reset_column_cache()
    after = app_users.get_user(subject["username"])["stored_pin"]
    assert hub_auth.is_modern_hash(after), "legacy hash should have been replaced in Access"
    assert hub_auth.verify_pin("4821", after) == (True, None)


def test_change_pin_persists_to_access(subject):
    app_users.set_pin_hash(subject["user_id"], hub_auth.hash_pin("4821"))

    r = client.put("/api/auth/change-pin", json={
        "name": subject["username"], "current_pin": "4821", "new_pin": "9137"})
    assert r.status_code == 200

    app_users.reset_column_cache()
    after = app_users.get_user(subject["username"])["stored_pin"]
    assert hub_auth.verify_pin("9137", after) == (True, None)
    assert hub_auth.verify_pin("4821", after)[0] is False


def test_employees_endpoint_reads_real_rows():
    body = client.get("/api/employees").json()
    assert len(body) >= 1
    assert all(set(e) == {"name", "role"} for e in body), "must not leak credential columns"


# ── admin-created users, against real Access ──────────────────────────────
@pytest.fixture()
def temp_user():
    """Creates nothing; yields a name and deletes that row afterwards."""
    name = "ZZTestUser_E2E"
    yield name
    from access_bridge_test import get_connection
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM T_AppUsers WHERE UserName = ?", (name,))
        conn.commit()
    finally:
        conn.close()


def test_create_user_assigns_an_autonumber_id(temp_user):
    """UserID is a COUNTER -- the insert must not supply it and must read it back."""
    if not app_users.columns_present():
        pytest.skip("migration not applied to this database")

    created = app_users.create_user(temp_user, "User", hub_auth.hash_pin("4821"))
    assert isinstance(created["user_id"], int) and created["user_id"] > 0

    back = app_users.get_user(temp_user)
    assert back is not None
    assert back["user_id"] == created["user_id"], "@@IDENTITY must match the stored row"
    assert back["role"] == "User"


def test_a_newly_created_user_can_log_in(temp_user):
    if not app_users.columns_present():
        pytest.skip("migration not applied to this database")

    app_users.create_user(temp_user, "User", hub_auth.hash_pin("4821"))

    ok = client.post("/api/auth/login", json={"name": temp_user, "pin": "4821"})
    assert ok.status_code == 200 and ok.json()["name"] == temp_user
    assert client.post("/api/auth/login",
                       json={"name": temp_user, "pin": "0000"}).status_code == 401


def test_duplicate_name_rejected_by_real_access(temp_user):
    if not app_users.columns_present():
        pytest.skip("migration not applied to this database")

    app_users.create_user(temp_user, "User", hub_auth.hash_pin("4821"))
    with pytest.raises(ValueError, match="already exists"):
        app_users.create_user(temp_user.lower(), "User", hub_auth.hash_pin("9999"))


def test_created_user_resolves_for_sync(temp_user):
    """
    The whole reason auth moved here: a user who can log in must also resolve
    when their submissions sync, or every row lands in needs_review.
    """
    if not app_users.columns_present():
        pytest.skip("migration not applied to this database")

    created = app_users.create_user(temp_user, "User", hub_auth.hash_pin("4821"))

    from resolvers import resolve_user_id
    assert resolve_user_id(temp_user) == created["user_id"]
