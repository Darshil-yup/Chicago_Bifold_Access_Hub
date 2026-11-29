"""The worker timesheet's lock-out rule, the shared admin unlock password, and releasing someone who is locked out - all from the dashboard."""
import pytest
from fastapi.testclient import TestClient

import database
import email_access
import timeoff_testkit as kit
from main import app
from Timesheet import auth, db as tdb

client = TestClient(app)
KEYS = ("ts_lock_max_failures", "ts_lock_minutes", "ts_admin_password_hash")
WORKER = "Lola Lockout"


def _hdr(role="employee"):
    return {"Authorization": "Bearer " + auth.make_token(WORKER, role)}


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setattr(email_access, "push_hub_setting", lambda *a, **k: None)         # no Access in this test
    saved = {k: database.get_setting(k) for k in KEYS}
    old_hash = tdb.get_setting("admin_password_hash")
    for k in KEYS:
        database._write_setting(k, "")
    tdb.set_setting("admin_password_hash", auth.hash_secret("OldAdmin#1"))
    kit.add_login(WORKER, emp_id="LL1")
    c = tdb.get_connection()
    with c:
        auth._ensure_table(c)
        c.execute("DELETE FROM login_attempts")
    c.close()
    yield
    for k, v in saved.items():
        database._write_setting(k, v or "")
    tdb.set_setting("admin_password_hash", old_hash)
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM login_attempts")
        c.execute("DELETE FROM employees WHERE emp_id = 'LL1'")
    c.close()


def test_the_defaults_are_five_tries_and_ten_minutes():
    d = client.get("/api/dashboard/admin-unlock").json()
    assert (d["max_failures"], d["lock_minutes"], d["password_set"]) == (5, 10, True) and d["locked"] == []


def test_the_owner_sets_how_strict_the_lock_is_and_it_applies_straight_away():
    assert client.put("/api/dashboard/admin-unlock/limits", json={"max_failures": 2, "lock_minutes": 3}).json()["max_failures"] == 2
    auth.record_failure("Some Worker")
    assert auth.lock_state("Some Worker")["locked"] is False
    auth.record_failure("Some Worker")
    state = auth.lock_state("Some Worker")
    assert state["locked"] is True and 0 < state["seconds_remaining"] <= 3 * 60 + 1


def test_silly_limits_are_refused():
    for body in ({"max_failures": 0, "lock_minutes": 5}, {"max_failures": 5, "lock_minutes": 0}, {"max_failures": 99, "lock_minutes": 5}, {"max_failures": 3, "lock_minutes": 5000}):
        assert client.put("/api/dashboard/admin-unlock/limits", json=body).status_code == 422


def test_a_new_admin_password_replaces_the_old_one_and_is_never_stored_in_the_open():
    r = client.put("/api/dashboard/admin-unlock/password", json={"password": "NewAdmin#2"})
    assert r.status_code == 200
    stored = database.get_setting("ts_admin_password_hash")
    assert stored and "NewAdmin#2" not in stored and stored.startswith("pbkdf2_sha256$")
    assert client.post("/api/timesheet/auth/admin", headers=_hdr(), json={"password": "OldAdmin#1"}).status_code == 401
    ok = client.post("/api/timesheet/auth/admin", headers=_hdr(), json={"password": "NewAdmin#2"})
    assert ok.status_code == 200 and ok.json()["role"] == "admin"


def test_a_short_password_is_refused():
    assert client.put("/api/dashboard/admin-unlock/password", json={"password": "abc"}).status_code == 422


def test_wrong_admin_passwords_lock_the_unlock_box_and_the_owner_can_release_it():
    client.put("/api/dashboard/admin-unlock/limits", json={"max_failures": 2, "lock_minutes": 10})
    for _ in range(2):
        assert client.post("/api/timesheet/auth/admin", headers=_hdr(), json={"password": "wrong"}).status_code in (401, 429)
    assert client.post("/api/timesheet/auth/admin", headers=_hdr(), json={"password": "OldAdmin#1"}).status_code == 429          # locked, even with the right one
    d = client.get("/api/dashboard/admin-unlock").json()
    lock = [x for x in d["locked"] if x["who"] == WORKER]
    assert lock and lock[0]["kind"] == "the admin unlock box" and lock[0]["seconds_remaining"] > 0
    assert client.post("/api/dashboard/admin-unlock/release", json={"name": lock[0]["key"]}).json()["released"] == 1
    assert client.post("/api/timesheet/auth/admin", headers=_hdr(), json={"password": "OldAdmin#1"}).status_code == 200


def test_release_everyone_and_the_two_calls_are_dashboard_only():
    auth.record_failure("A Worker")
    assert client.post("/api/dashboard/admin-unlock/release", json={"all": True}).json()["released"] >= 1
    assert client.post("/api/dashboard/admin-unlock/release", json={}).status_code == 422


def test_the_new_settings_are_kept_in_access_like_the_other_hub_settings():
    assert set(KEYS) <= set(email_access.HUB_KEYS)


def test_the_page_has_the_card(tmp_path):
    from pathlib import Path
    page = (Path(__file__).parent / "templates" / "dashboard.html").read_text(encoding="utf-8")
    assert 'id="adminlock-panel"' in page and "/api/dashboard/admin-unlock" in page and 'id="al-save-pw"' in page
