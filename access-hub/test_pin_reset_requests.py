"""
"Forgot my PIN" — from the app's sign-in screen to the console's Notifications
tab and back out as a temporary PIN.

The worker endpoint is deliberately unauthenticated (the whole point is that
the person cannot get in), so most of what is worth testing here is what stops
it being an open channel: unknown names are not recorded, repeat taps do not
stack up, and the answer never reveals who has an account.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import app_users
import config
import dashboard_auth
import hub_auth
import login_throttle
from main import app
from Timesheet import db as tdb

REQUEST_URL = "/api/auth/pin-reset-request"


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
    finally:
        conn.close()

    # A tiny stand-in for T_AppUsers so no test touches Access.
    state = {
        "users": [{"user_id": 4, "username": "Frank", "role": "Shop_User",
                   "stored_pin": hub_auth.hash_pin("1234"), "modern_column": True,
                   "is_disabled": False, "must_change_pin": False}],
        "pins": {},
        "flags": {},
        "hash_writes": 0,
    }

    def _get_user(name):
        return next((u for u in state["users"]
                     if u["username"].lower() == (name or "").strip().lower()), None)

    def _set_pin_hash(uid, pin_hash, pin=None):
        state["hash_writes"] += 1
        state["pins"][uid] = pin
        return True

    def _set_must_change(uid, value):
        state["flags"][uid] = value
        return True

    monkeypatch.setattr(app_users, "get_user", _get_user)
    monkeypatch.setattr(app_users, "set_pin_hash", _set_pin_hash)
    monkeypatch.setattr(app_users, "set_must_change_pin", _set_must_change)
    return state


def _authed() -> TestClient:
    cookie, _ = dashboard_auth.make_cookie_value()
    c = TestClient(app)
    c.cookies.set(dashboard_auth.COOKIE_NAME, cookie)
    return c


def _pending() -> list[dict]:
    rows = _authed().get("/api/dashboard/change-requests?status=pending").json()["rows"]
    return rows


def _count_rows() -> int:
    conn = tdb.get_connection()
    try:
        return conn.execute("SELECT COUNT(*) FROM change_requests").fetchone()[0]
    finally:
        conn.close()


# ── raising a request ───────────────────────────────────────────────────────

class TestRaiseRequest:
    def test_needs_no_credentials(self):
        # A locked-out worker has none to offer.
        r = TestClient(app).post(REQUEST_URL, json={"name": "Frank"})
        assert r.status_code == 202
        assert r.json()["success"] is True

    def test_shows_up_as_a_pending_request(self):
        TestClient(app).post(REQUEST_URL, json={"name": "Frank"})
        rows = _pending()
        assert len(rows) == 1
        assert rows[0]["kind"] == "pin_reset"
        assert rows[0]["requester"] == "Frank"
        assert rows[0]["status"] == "pending"

    def test_drives_the_pending_badge(self):
        before = _authed().get("/api/dashboard/change-requests/pending-count").json()["pending"]
        TestClient(app).post(REQUEST_URL, json={"name": "Frank"})
        after = _authed().get("/api/dashboard/change-requests/pending-count").json()["pending"]
        assert after == before + 1

    def test_unknown_name_is_not_recorded(self):
        r = TestClient(app).post(REQUEST_URL, json={"name": "Nobody At All"})
        assert r.status_code == 202
        assert _count_rows() == 0

    def test_unknown_name_is_indistinguishable_from_a_real_one(self):
        # Otherwise this endpoint becomes a way to enumerate the roster.
        known = TestClient(app).post(REQUEST_URL, json={"name": "Frank"})
        unknown = TestClient(app).post(REQUEST_URL, json={"name": "Nobody At All"})
        assert known.status_code == unknown.status_code
        assert known.json() == unknown.json()

    def test_repeat_taps_do_not_stack_up(self):
        client = TestClient(app)
        for _ in range(5):
            client.post(REQUEST_URL, json={"name": "Frank"})
        assert _count_rows() == 1

    def test_the_request_is_filed_under_the_canonical_name(self):
        # Whatever the worker typed, the row carries the name as T_AppUsers
        # spells it -- that is what the approve path looks the user up by, and
        # what the admin sees in the console.
        TestClient(app).post(REQUEST_URL, json={"name": "  frank  "})
        rows = _pending()
        assert len(rows) == 1
        assert rows[0]["requester"] == "Frank"

    def test_a_blank_name_is_rejected(self):
        assert TestClient(app).post(REQUEST_URL, json={"name": ""}).status_code == 422


# ── approving ───────────────────────────────────────────────────────────────

class TestApprove:
    def _raise_one(self) -> int:
        TestClient(app).post(REQUEST_URL, json={"name": "Frank"})
        return _pending()[0]["id"]

    def test_returns_a_four_digit_temporary_pin(self):
        rid = self._raise_one()
        r = _authed().post(f"/api/dashboard/change-requests/{rid}/approve", json={})
        assert r.status_code == 200
        body = r.json()
        assert body["kind"] == "pin_reset"
        assert body["name"] == "Frank"
        assert len(body["temp_pin"]) == 4 and body["temp_pin"].isdigit()

    def test_writes_the_new_pin(self, _seed):
        rid = self._raise_one()
        pin = _authed().post(f"/api/dashboard/change-requests/{rid}/approve",
                             json={}).json()["temp_pin"]
        assert _seed["hash_writes"] == 1
        assert _seed["pins"][4] == pin

    def test_forces_the_worker_to_choose_their_own(self, _seed):
        rid = self._raise_one()
        _authed().post(f"/api/dashboard/change-requests/{rid}/approve", json={})
        assert _seed["flags"][4] is True

    def test_clears_the_lockout(self):
        # The failed attempts that led them here would otherwise still bar the
        # door after the reset.
        for _ in range(login_throttle.MAX_FAILURES if hasattr(login_throttle, "MAX_FAILURES") else 5):
            login_throttle.record_failure("Frank")
        rid = self._raise_one()
        _authed().post(f"/api/dashboard/change-requests/{rid}/approve", json={})
        assert login_throttle.lock_state("Frank")["locked"] is False

    def test_the_request_is_marked_approved(self):
        rid = self._raise_one()
        _authed().post(f"/api/dashboard/change-requests/{rid}/approve", json={})
        assert _pending() == []
        allrows = _authed().get("/api/dashboard/change-requests").json()["rows"]
        assert [r["status"] for r in allrows if r["id"] == rid] == ["approved"]

    def test_each_approval_mints_a_different_pin(self):
        pins = set()
        for _ in range(6):
            rid = self._raise_one()
            pins.add(_authed().post(f"/api/dashboard/change-requests/{rid}/approve",
                                    json={}).json()["temp_pin"])
        # Six draws from 10,000 colliding every time would mean a constant.
        assert len(pins) > 1

    def test_cannot_be_approved_twice(self):
        rid = self._raise_one()
        _authed().post(f"/api/dashboard/change-requests/{rid}/approve", json={})
        again = _authed().post(f"/api/dashboard/change-requests/{rid}/approve", json={})
        assert again.status_code == 409

    def test_approving_needs_the_dashboard_login(self):
        rid = self._raise_one()
        r = TestClient(app).post(f"/api/dashboard/change-requests/{rid}/approve", json={})
        assert r.status_code == 401

    def test_a_departed_user_fails_cleanly(self, _seed, monkeypatch):
        rid = self._raise_one()
        monkeypatch.setattr(app_users, "get_user", lambda name: None)
        r = _authed().post(f"/api/dashboard/change-requests/{rid}/approve", json={})
        assert r.status_code == 409
        assert "no longer has an app account" in r.json()["detail"]

    def test_an_access_write_failure_does_not_mark_it_done(self, _seed, monkeypatch):
        rid = self._raise_one()
        monkeypatch.setattr(app_users, "set_pin_hash", lambda *a, **k: False)
        r = _authed().post(f"/api/dashboard/change-requests/{rid}/approve", json={})
        assert r.status_code == 503
        # Still pending, so the admin can retry once Access is free.
        assert [x["id"] for x in _pending()] == [rid]


# ── declining ───────────────────────────────────────────────────────────────

class TestDecline:
    def test_declining_leaves_the_pin_alone(self, _seed):
        TestClient(app).post(REQUEST_URL, json={"name": "Frank"})
        rid = _pending()[0]["id"]
        r = _authed().post(f"/api/dashboard/change-requests/{rid}/decline",
                           json={"admin_note": "Spoke to them, they remembered it."})
        assert r.status_code == 200
        assert _seed["hash_writes"] == 0
        assert _pending() == []


# ── the existing timesheet requests still behave ────────────────────────────

class TestTimesheetRequestsUnaffected:
    def test_old_rows_default_to_timesheet_edit(self):
        conn = tdb.get_connection()
        try:
            with conn:
                conn.execute(
                    "INSERT INTO change_requests (requester, entry_id, week_start, reason, "
                    "changes, status, created_at) VALUES "
                    "('Frank', 'E1', '2026-01-04', 'typo', '{\"mon\": 8}', 'pending', '2026-01-05')"
                )
        finally:
            conn.close()
        rows = _pending()
        assert len(rows) == 1
        assert rows[0]["kind"] == "timesheet_edit"
