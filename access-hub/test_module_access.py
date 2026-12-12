"""
Employees on the module pages (module_access.py): the owner is unrestricted; an employee who signs in with name + PIN gets in only
where the client's access levels (Timesheet/access.py) say View, may change things only where they say Create, and never reaches
the owner's own endpoints.

Defaults used: Employee = Contacts, Parts, Purchasing view-only. Data Entry = Contacts/Parts/Purchasing create, Quotes view, no Invoice.
"""
import pytest
import module_access
from fastapi.testclient import TestClient

import config
from main import app, OWNER_USERNAME
from database import init_db
from Timesheet import auth as ts_auth, db as tdb

OPEN = (401, 403)


@pytest.fixture()
def env(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "owner-pass")
    init_db()
    tdb.init_db()
    conn = tdb.get_connection()
    with conn:
        conn.execute("DELETE FROM employees WHERE emp_id IN ('ZE','ZD')")
        for emp, name, role in (("ZE", "Mod Employee", "employee"), ("ZD", "Mod DataEntry", "data entry")):
            conn.execute("INSERT INTO employees (emp_id, name, role, active, contact_id, pin_hash) VALUES (?, ?, ?, 1, 9990, ?)",
                         (emp, name, role, ts_auth.hash_secret("4242")))
    conn.close()
    yield


def _signed_in(name):
    c = TestClient(app)
    r = c.post("/login", data={"username": name, "password": "4242", "next": "/dashboard"}, follow_redirects=False)
    assert r.status_code == 303 and "cbf_hub_emp" in c.cookies
    return c


def test_nobody_signed_in_is_refused(env):
    assert TestClient(app).get("/api/dashboard/contacts").status_code == 401


def test_employee_reads_where_the_level_says_view_and_nowhere_else(env):
    c = _signed_in("Mod Employee")
    assert c.get("/api/dashboard/contacts").status_code not in OPEN
    assert c.get("/api/dashboard/parts").status_code not in OPEN
    assert c.get("/api/dashboard/purchasing").status_code not in OPEN
    assert c.get("/api/dashboard/invoices").status_code == 403          # Invoice: no View for an Employee
    assert c.get("/api/inquiries").status_code == 403


def test_employee_cannot_change_what_they_may_only_view(env):
    c = _signed_in("Mod Employee")
    assert c.post("/api/dashboard/contacts", json={"values": {}}).status_code == 403
    assert c.post("/api/dashboard/purchasing", json={}).status_code == 403


def test_create_level_lets_the_change_through_to_the_page_logic(env):
    c = _signed_in("Mod DataEntry")
    assert c.post("/api/dashboard/contacts", json={"values": {}}).status_code not in OPEN


def test_quotes_stay_read_only_and_reminders_stay_with_the_owner(env):
    c = _signed_in("Mod DataEntry")
    assert c.get("/api/inquiries").status_code not in OPEN
    assert c.get("/api/inquiries/reminders/summary").status_code == 403
    assert c.get("/api/inquiries/do-not-contact").status_code == 403
    assert c.post("/api/inquiries/refresh").status_code == 403
    assert c.post("/api/inquiries/Q1/reminder/send-now").status_code == 403


def test_owner_endpoints_are_closed_to_employees(env):
    c = _signed_in("Mod DataEntry")
    assert c.get("/api/employees").status_code == 401
    assert c.get("/api/dashboard/handbook").status_code == 401


def test_employee_dashboard_shows_only_their_pages(env):
    c = _signed_in("Mod Employee")
    r = c.get("/dashboard")
    assert r.status_code == 200
    menu = r.text.split('class="hubnav-items"', 1)[1].split("hubnav-spacer", 1)[0]
    assert "#contacts" in menu and "#parts" in menu and "#purchasing" in menu
    assert "#invoices" not in menu and "#appusers" not in menu and "#email" not in menu and 'href="/dashboard"' not in menu
    assert "window.fetch = function" in r.text
    assert 'var readOnly = ["contacts", "parts", "purchasing"]' in r.text          # view-only on all three: their add / edit buttons are hidden
    assert 'var readOnly = ["contacts", "parts", "purchasing"]' not in _signed_in("Mod DataEntry").get("/dashboard").text     # Data Entry can create


def test_the_owner_still_sees_everything(env):
    c = TestClient(app)
    c.post("/login", data={"username": OWNER_USERNAME, "password": "owner-pass", "next": "/dashboard"}, follow_redirects=False)
    r = c.get("/dashboard")
    assert r.status_code == 200 and "#appusers" in r.text and "window.fetch = function" not in r.text
    assert c.get("/api/dashboard/invoices").status_code not in OPEN


def test_a_deactivated_employee_loses_the_pages_at_once(env):
    c = _signed_in("Mod Employee")
    conn = tdb.get_connection()
    with conn:
        conn.execute("UPDATE employees SET active = 0 WHERE emp_id = 'ZE'")
    conn.close()
    assert c.get("/api/dashboard/contacts").status_code == 401
    assert c.get("/dashboard", follow_redirects=False).status_code == 303


def test_sign_out_removes_the_cookie(env):
    c = _signed_in("Mod Employee")
    c.get("/dashboard/logout", follow_redirects=False)
    assert "cbf_hub_emp" not in c.cookies


def _token(name):
    from Timesheet import auth as a
    return TestClient(app).post("/api/timesheet/auth/login", json={"name": name, "pin": "4242"}).json()["token"]


def test_timesheet_app_gets_the_pages_and_the_cookie_from_its_own_token(env):
    c = TestClient(app)                                   # a worker signed in before the cookie existed: only the bearer token
    r = c.get("/api/my-pages", headers={"Authorization": "Bearer " + _token("Mod Employee")})
    assert r.status_code == 200 and [p["key"] for p in r.json()["pages"]] == ["contacts", "parts", "purchasing"]
    assert "cbf_hub_emp" in c.cookies and c.get("/api/dashboard/contacts").status_code not in OPEN


def test_my_pages_needs_a_signed_in_worker(env):
    assert TestClient(app).get("/api/my-pages").status_code == 401


def test_employee_menu_leads_back_to_the_timesheet(env):
    menu = _signed_in("Mod Employee").get("/dashboard").text.split('class="hubnav-items"', 1)[1].split("hubnav-spacer", 1)[0]
    assert 'href="/timesheet"' in menu


def test_employee_cookie_is_short_lived(env):
    """A shared PC keeps its browser open: the employee cookie must expire within hours, not outlive the browser for days."""
    r = TestClient(app).post("/login", data={"username": "Mod Employee", "password": "4242", "next": "/dashboard"}, follow_redirects=False)
    assert "max-age=7200" in r.headers["set-cookie"].lower()


def test_uvicorn_access_line_hides_the_login_token():
    """uvicorn formats its access line from args (client, method, path, ...): the filter must clean them and keep the tuple."""
    import logging
    from logging_setup import _HideSecrets
    rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                            ("1.2.3.4", "GET", "/timesheet?login_token=abc.def&x=1", "1.1", 200), None)
    assert _HideSecrets().filter(rec) and "abc.def" not in rec.getMessage() and "login_token=***" in rec.getMessage()
    assert len(rec.args) == 5 and rec.args[4] == 200


# ── prices hidden from Employee / Supervisor / Manager ──────────────────────

def test_scrub_blanks_money_but_keeps_paging_and_dates():
    out = module_access.scrub({"items": [{"unit_price": 3, "Ext_Price": 4, "total": 9, "generated_at": "x", "due_date": "d", "qty": 2}],
                               "total": 5, "page": 1, "page_size": 50})
    assert out["items"] == [{"unit_price": None, "Ext_Price": None, "total": None, "generated_at": "x", "due_date": "d", "qty": 2}]
    assert out["total"] == 5 and out["page"] == 1


def test_a_worker_without_prices_gets_no_pdf_or_export(monkeypatch):
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setattr(module_access, "hidden_prices", lambda request: True)
    c = TestClient(main.app)
    for path in ("/api/dashboard/invoices/1/pdf", "/api/dashboard/invoices/export", "/api/dashboard/purchasing/export"):
        r = c.get(path) if "pdf" not in path else c.post(path)
        assert r.status_code == 403 and "Prices are hidden" in r.json()["detail"]


def test_a_worker_without_prices_gets_gzipped_json_blanked(monkeypatch):
    import main
    def _probe():
        return {"unit_price": 3, "name": "x" * 3000, "page": 1, "total": 7}
    main.app.router.add_api_route("/api/dashboard/parts/zz/_price_probe/x", _probe, methods=["GET"])
    main.app.router.routes.insert(0, main.app.router.routes.pop())      # ahead of any catch-all
    monkeypatch.setattr(module_access, "hidden_prices", lambda request: True)
    r = TestClient(main.app).get("/api/dashboard/parts/zz/_price_probe/x", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200 and r.json()["unit_price"] is None and r.json()["total"] == 7 and r.json()["name"].startswith("xxx")
    monkeypatch.setattr(module_access, "hidden_prices", lambda request: False)
    assert TestClient(main.app).get("/api/dashboard/parts/zz/_price_probe/x").json()["unit_price"] == 3


# ── a worker on a browser that holds the owner's session is still only a worker ─────────────────────────────

def _owner_login(c):
    r = c.post("/login", data={"username": OWNER_USERNAME, "password": "owner-pass", "next": "/dashboard"}, follow_redirects=False)
    assert r.status_code == 303 and "cbf_hub_dash" in c.cookies


def test_worker_signing_in_on_the_owners_browser_does_not_inherit_the_owner_dashboard(env):
    c = TestClient(app)
    _owner_login(c)
    assert c.get("/api/dashboard/invoices").status_code == 200 or c.get("/api/dashboard/invoices").status_code not in OPEN   # owner: everything
    r = c.post("/login", data={"username": "Mod Employee", "password": "4242", "next": "/dashboard"}, follow_redirects=False)
    assert r.status_code == 303
    assert "cbf_hub_dash" not in c.cookies and "cbf_hub_emp" in c.cookies          # the worker's sign-in ended the owner session
    assert c.get("/api/dashboard/invoices").status_code == 403                    # an Employee has no Invoice access
    assert c.get("/api/employees").status_code == 401


def test_a_stale_owner_cookie_cannot_override_a_worker_cookie(env):
    """Even when both cookies are sent (copied, or an allowed address), the worker's limits apply on the pages and APIs."""
    owner = TestClient(app)
    _owner_login(owner)
    worker = _signed_in("Mod Employee")
    both = TestClient(app)
    both.cookies.set("cbf_hub_dash", owner.cookies["cbf_hub_dash"])
    both.cookies.set("cbf_hub_emp", worker.cookies["cbf_hub_emp"])
    assert both.get("/api/dashboard/invoices").status_code == 403
    assert both.get("/api/inquiries").status_code == 403
    page = both.get("/dashboard")
    assert page.status_code == 200 and "hub_no_price" not in page.text and "var readOnly" in page.text      # the worker's page, not the owner console


def test_owner_signing_in_ends_a_worker_session_in_that_browser(env):
    c = _signed_in("Mod Employee")
    _owner_login(c)
    assert "cbf_hub_emp" not in c.cookies
    assert c.get("/api/dashboard/invoices").status_code not in OPEN


def test_the_owners_embedded_timesheet_token_is_not_a_worker(env):
    c = TestClient(app)
    _owner_login(c)
    c.cookies.set("cbf_hub_emp", ts_auth.make_token(ts_auth.OWNER_NAME, "admin", hours=8))
    assert c.get("/api/dashboard/invoices").status_code not in OPEN                # still the owner


def test_duplicates_tool_is_the_owners_not_a_workers(env):
    c = _signed_in("Mod DataEntry")
    assert c.get("/api/dashboard/parts").status_code not in OPEN                 # the Parts list itself is theirs
    for method, url in (("get", "/duplicates"), ("get", "/duplicates/count"), ("get", "/duplicates/1/documents"),
                        ("post", "/duplicates/switch"), ("post", "/duplicates/switch-all")):
        assert getattr(c, method)("/api/dashboard/parts" + url).status_code == 403, url
    assert 'id="pt-dups"' not in c.get("/dashboard").text
