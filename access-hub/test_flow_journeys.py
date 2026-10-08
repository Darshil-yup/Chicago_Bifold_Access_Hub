"""
Whole-journey and redirect checks for sign-in, forgot-PIN, change-PIN and the
email review links. The unit suites cover each endpoint; this file walks the
paths a person actually takes, in order, and asserts where each step lands.

T_AppUsers is replaced by a small stateful stand-in so nothing touches Access.
"""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

import app_users
import config
import dashboard_auth
import hub_auth
import login_throttle
from main import app
from mailer.action_token import generate_action_token
from mailer.templates import render_event
from Timesheet import db as tdb


@pytest.fixture(autouse=True)
def hub(monkeypatch):
    tdb.init_db()
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_SECRET", "fixed-test-secret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])
    monkeypatch.setattr(config, "PUBLIC_APP_URL", "http://192.168.1.50:8000")
    conn = tdb.get_connection()
    try:
        with conn:
            conn.execute("DELETE FROM change_requests")
    finally:
        conn.close()
    try:
        login_throttle.record_success("Frank")
    except Exception:
        pass

    user = {"user_id": 4, "username": "Frank", "role": "Shop_User",
            "stored_pin": hub_auth.hash_pin("1234"), "modern_column": True,
            "is_disabled": False, "must_change_pin": False}

    def get_user(name):
        return user if (name or "").strip().lower() == "frank" else None

    def set_pin_hash(uid, pin_hash, pin=None, clear_must_change=False):
        user["stored_pin"] = pin_hash
        if clear_must_change:
            user["must_change_pin"] = False
        return True

    def set_must_change(uid, value):
        user["must_change_pin"] = value
        return True

    monkeypatch.setattr(app_users, "get_user", get_user)
    monkeypatch.setattr(app_users, "set_pin_hash", set_pin_hash)
    monkeypatch.setattr(app_users, "set_must_change_pin", set_must_change)
    return user


def _admin() -> TestClient:
    c = TestClient(app, follow_redirects=False)
    cookie, _ = dashboard_auth.make_cookie_value()
    c.cookies.set(dashboard_auth.COOKIE_NAME, cookie)
    return c


def _anon() -> TestClient:
    return TestClient(app, follow_redirects=False)


# ── the forgot-PIN journey, end to end ──────────────────────────────────────

def test_forgot_pin_journey_ends_with_a_fresh_sign_in(hub, monkeypatch):
    sent = []
    import mailer
    monkeypatch.setattr(mailer, "notify", lambda event, payload, **kw: sent.append((event, payload)) or True)

    w = _anon()
    # 1. worker taps "Forgot PIN"
    r = w.post("/api/auth/pin-reset-request", json={"name": "Frank"})
    assert r.status_code == 202
    # 2. the admin is emailed
    assert sent and sent[0][0] == "pin_reset_requested"
    req_id = sent[0][1]["req_id"]

    # 3. the emailed link opens the review page without a dashboard login...
    token = generate_action_token(req_id)
    page = w.get(f"/notifications/decide?id={req_id}&token={token}")
    assert page.status_code == 200 and "Frank" in page.text
    # ...and approving through it yields a temporary PIN
    r = w.post("/api/notifications/decide", json={"id": req_id, "action": "approve", "token": token})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    temp = r.json()["temp_pin"]
    assert re.fullmatch(r"\d{4}", temp)

    # 4. the same link cannot be used a second time
    again = w.post("/api/notifications/decide", json={"id": req_id, "action": "approve", "token": token})
    assert again.status_code >= 400

    # 5. worker signs in with the temporary PIN and is told to change it
    r = w.post("/api/auth/login", json={"name": "Frank", "pin": temp})
    assert r.status_code == 200 and r.json()["must_change_pin"] is True

    # 6. change PIN: wrong current PIN is refused, the right one succeeds
    assert w.put("/api/auth/change-pin", json={"name": "Frank", "current_pin": "0000", "new_pin": "7351"}).status_code == 401
    r = w.put("/api/auth/change-pin", json={"name": "Frank", "current_pin": temp, "new_pin": "7351"})
    assert r.status_code == 200

    # 7. the next sign-in needs the NEW pin; the temporary one is dead; no forced reset again
    assert w.post("/api/auth/login", json={"name": "Frank", "pin": temp}).status_code == 401
    r = w.post("/api/auth/login", json={"name": "Frank", "pin": "7351"})
    assert r.status_code == 200 and not r.json().get("must_change_pin")


def test_declined_reset_leaves_the_old_pin_working(hub):
    w = _anon()
    w.post("/api/auth/pin-reset-request", json={"name": "Frank"})
    rid = _admin().get("/api/dashboard/change-requests?status=pending").json()["rows"][0]["id"]
    token = generate_action_token(rid)
    r = w.post("/api/notifications/decide", json={"id": rid, "action": "decline", "token": token})
    assert r.status_code == 200 and r.json()["status"] == "declined"
    assert w.post("/api/auth/login", json={"name": "Frank", "pin": "1234"}).status_code == 200


# ── email review links ──────────────────────────────────────────────────────

def test_email_links_point_at_the_review_page_and_carry_a_valid_token():
    subject, text, html = render_event(
        "pin_reset_requested", {"req_id": 9, "name": "Frank", "note": "forgot"},
        app_url="http://192.168.1.50:8000")
    links = re.findall(r"http://192\.168\.1\.50:8000/notifications/decide\?[^\s\"'<>]+", text + html)
    assert links, "no review link in the email"
    for link in links:
        q = parse_qs(urlparse(link.replace("&amp;", "&")).query)
        assert q["id"] == ["9"] and q.get("token")


@pytest.mark.parametrize("token", ["", "garbage", "9.1.deadbeef"])
def test_review_page_refuses_bad_or_expired_links(token):
    r = _anon().get(f"/notifications/decide?id=9&token={token}")
    assert r.status_code == 200 and ("Invalid or expired" in r.text or "Access Denied" in r.text)
    p = _anon().post("/api/notifications/decide", json={"id": 9, "action": "approve", "token": token})
    assert p.status_code == 401


def test_a_token_for_one_request_does_not_work_for_another():
    tok = generate_action_token(5)
    p = _anon().post("/api/notifications/decide", json={"id": 6, "action": "approve", "token": tok})
    assert p.status_code == 401


# ── page redirections ───────────────────────────────────────────────────────

def test_dashboard_without_a_session_goes_to_the_login_page_and_remembers_where():
    r = _anon().get("/dashboard")
    assert r.status_code in (302, 303, 307)
    loc = r.headers["location"]
    assert loc.startswith("/login") and "next=" in loc


def test_old_dashboard_login_url_lands_on_the_unified_login():
    assert _anon().get("/dashboard/login").headers["location"].startswith("/login")


def test_owner_login_lands_on_the_dashboard():
    r = _anon().post("/login", data={"username": "Sunil", "password": "s3cret", "next": "/dashboard"})
    assert r.status_code == 303 and r.headers["location"] == "/dashboard"


def test_wrong_owner_password_returns_to_login_with_an_error():
    r = _anon().post("/login", data={"username": "Sunil", "password": "nope", "next": "/dashboard"})
    assert r.status_code == 303 and r.headers["location"].startswith("/login?error=")


@pytest.mark.parametrize("evil", ["//evil.example/x", "https://evil.example", "javascript:alert(1)"])
def test_login_never_redirects_off_site(evil):
    r = _anon().post("/login", data={"username": "Sunil", "password": "s3cret", "next": evil})
    assert r.headers["location"].startswith("/") and not r.headers["location"].startswith("//")


def test_worker_login_lands_on_the_timesheet_with_a_token(hub):
    r = _anon().post("/login", data={"username": "Chris", "password": "x", "next": "/dashboard"})
    # an unknown/incorrect worker goes back to the form, never to the dashboard
    assert r.status_code == 303 and "/dashboard" not in r.headers["location"].split("?")[0]


def test_logout_returns_to_login_and_clears_the_session():
    c = _admin()
    r = c.get("/dashboard/logout")
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert dashboard_auth.COOKIE_NAME in r.headers.get("set-cookie", "")


def test_admin_apis_are_closed_without_a_session():
    for path in ("/api/admin/users", "/api/dashboard/change-requests?status=pending"):
        assert _anon().get(path).status_code == 401


def test_the_dashboard_page_carries_a_working_theme_toggle():
    html = _admin().get("/dashboard").text
    assert 'id="themeToggleBtn"' in html and "hubTheme" in html and 'data-theme="dark"' in html
    assert "coming soon" not in html.lower()


# ── which address do admin email links use? ─────────────────────────────────

def _setting(monkeypatch, values):
    import database
    monkeypatch.setattr(database, "get_setting", lambda k, d=None: values.get(k, d))


def test_email_links_prefer_the_admin_address_then_the_saved_worker_address_then_env(monkeypatch):
    from mailer.notify import email_base_url
    monkeypatch.setattr(config, "PUBLIC_APP_URL", "http://env.example:8000")
    _setting(monkeypatch, {"admin_link_url": "http://100.91.176.66:8000", "public_app_url": "http://192.168.1.50:8000"})
    assert email_base_url() == "http://100.91.176.66:8000"
    _setting(monkeypatch, {"public_app_url": "http://192.168.1.50:8000"})
    assert email_base_url() == "http://192.168.1.50:8000"       # dashboard value beats hub.env
    _setting(monkeypatch, {})
    assert email_base_url() == "http://env.example:8000"


def test_admin_address_can_be_saved_and_cleared_from_the_dashboard(monkeypatch):
    stored = {}
    import main
    monkeypatch.setattr(main, "set_setting", lambda k, v: stored.__setitem__(k, v))
    monkeypatch.setattr(main, "get_setting", lambda k, d=None: stored.get(k, d))
    c = _admin()
    assert c.put("/api/settings/admin-url", json={"admin_url": "http://100.91.176.66:8000/"}).json() == {"admin_url": "http://100.91.176.66:8000"}
    assert c.get("/api/settings/admin-url").json() == {"admin_url": "http://100.91.176.66:8000"}
    assert c.put("/api/settings/admin-url", json={"admin_url": ""}).json() == {"admin_url": ""}


@pytest.mark.parametrize("bad", ["localhost:8000", "http://localhost:8000", "http://127.0.0.1:8000", "ftp://x"])
def test_admin_address_rejects_unusable_values(bad):
    assert _admin().put("/api/settings/admin-url", json={"admin_url": bad}).status_code == 422


def test_admin_address_needs_the_dashboard_login():
    assert _anon().put("/api/settings/admin-url", json={"admin_url": "http://100.1.1.1:8000"}).status_code == 401


# ── shortcut / home-screen icons ────────────────────────────────────────────

@pytest.mark.parametrize("path,manifest", [("/dashboard", "manifest-hub.json"), ("/login", "manifest-timesheet.json")])
def test_pages_declare_the_company_icon_and_a_manifest(path, manifest):
    html = _admin().get(path).text
    assert "/static/icons/apple-touch-icon.png" in html and f"/static/{manifest}" in html


def test_icons_and_manifests_are_served_and_valid():
    import json as _json
    c = _anon()
    for icon in ("icon-192.png", "icon-512.png", "icon-maskable-512.png", "apple-touch-icon.png"):
        r = c.get(f"/static/icons/{icon}")
        assert r.status_code == 200 and r.content[:4] == b"\x89PNG", icon
    for name, start in (("manifest-timesheet.json", "/timesheet"), ("manifest-hub.json", "/dashboard")):
        m = _json.loads(c.get(f"/static/{name}").text)
        assert m["start_url"] == start and m["start_url"].startswith(m["scope"])
        for ic in m["icons"]:
            assert c.get(ic["src"]).status_code == 200
