"""
The unified /login screen: one Username+Password form that routes to the Hub
owner's dashboard or a Timesheet worker's session depending on which
credential matched. See main.py's unified_login_form / unified_login_submit.
"""
import pytest
from fastapi.testclient import TestClient

import config
import dashboard_auth
from main import app
from database import init_db
from Timesheet import auth as ts_auth, db as tdb

client = TestClient(app)


@pytest.fixture(autouse=True)
def _fresh():
    init_db()
    tdb.init_db()
    conn = tdb.get_connection()
    with conn:
        conn.execute("DELETE FROM employees WHERE emp_id = 'ZZ'")
        conn.execute(
            "INSERT INTO employees (emp_id, name, role, active, contact_id, pin_hash) "
            "VALUES ('ZZ', 'Login Tester', 'employee', 1, 9999, ?)",
            (ts_auth.hash_secret("4242"),),
        )
        conn.execute("DELETE FROM login_attempts WHERE name = 'Login Tester'")
    conn.close()
    yield


def test_worker_credentials_redirect_to_timesheet_with_token():
    r = client.post(
        "/login", data={"username": "Login Tester", "password": "4242", "next": "/dashboard"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    location = r.headers["location"]
    assert location.startswith("/timesheet?login_token=")
    assert len(location.split("login_token=", 1)[1]) > 10


def test_worker_wrong_pin_shows_generic_error():
    r = client.post(
        "/login", data={"username": "Login Tester", "password": "0000"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"].startswith("/login?error=")
    assert "Incorrect" in r.headers["location"]


def test_unknown_username_same_generic_error_as_wrong_pin():
    """No enumeration: a name that does not exist answers exactly like a bad PIN."""
    r = client.post(
        "/login", data={"username": "Nobody Here", "password": "4242"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"].startswith("/login?error=")
    assert "Incorrect" in r.headers["location"]


def test_owner_username_never_matched_as_employee(monkeypatch):
    """Typing "sunil" always takes the owner-password branch, even with a PIN-shaped password."""
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    r = client.post(
        "/login", data={"username": "sunil", "password": "4242", "next": "/dashboard"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"].startswith("/login?error=")


def test_login_form_renders(monkeypatch):
    # Unprotected Hub (default test config) sends /login straight to /dashboard,
    # same as the old /dashboard/login did -- password it to see the form.
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    r = client.get("/login")
    assert r.status_code == 200
    assert "Username" in r.text and "Password" in r.text


def test_already_signed_in_owner_still_sees_the_form(monkeypatch):
    """
    A shared shop PC: a worker's sign-out never clears Sunil's separate
    dashboard cookie, so it can still be valid in the browser long after he
    walked away. /login must never use that as a reason to skip straight to
    /dashboard -- the form renders regardless, and only a correct submit
    reaches the console (see test_login_then_access).
    """
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    value, max_age = dashboard_auth.make_cookie_value()
    c = TestClient(app)
    c.cookies.set(dashboard_auth.COOKIE_NAME, value)
    r = c.get("/login?next=/dashboard")
    assert r.status_code == 200
    assert "Username" in r.text and "Password" in r.text


def test_old_dashboard_login_url_redirects_to_unified():
    r = client.get("/dashboard/login?next=/dashboard", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"].startswith("/login")
