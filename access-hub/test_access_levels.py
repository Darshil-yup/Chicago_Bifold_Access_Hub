"""Timesheet access levels: the client's Access Permission Level workbook as role defaults, and per-worker changes by the admin."""
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import access_perms
import dashboard_auth
import timeoff_testkit as kit
from main import app
from Timesheet import access, auth, db as tdb, weeks

client = TestClient(app)
ROOT = Path(__file__).resolve().parent.parent
JOB, ITEM = "ZZ Access Job", "ZZ Item"
THIS = weeks.week_start(date.today())
LAST = THIS - timedelta(days=7)


@pytest.fixture(autouse=True)
def setup():
    kit.use_tracker_backend()
    access_perms.set_backend(None)
    people = (("Emp Employee", "employee"), ("Sup Supervisor", "supervisor"), ("Acc Accountant", "accountant"), ("Sal Sales", "sales"),
              ("Dat Entry", "dataentry"), ("Adm Admin", "admin"), ("Man Manager", "manager"), ("Pay Payroll", "payroll"))
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM access_roles"); c.execute("DELETE FROM access_overrides")
        c.execute("DELETE FROM jobs WHERE job_name = ?", (JOB,))
        c.execute("INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) VALUES (9100, 'ZZ', ?, 'ZZ - A', 'FAB', 1)", (JOB,))
        c.execute("INSERT OR IGNORE INTO service_items (type, item) VALUES ('FAB', ?)", (ITEM,))
    c.close()
    for i, (n, r) in enumerate(people):
        kit.add_login(n, role=r, emp_id=f"AC{i}")
    yield
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM employees WHERE emp_id LIKE 'AC%'")
        c.execute("DELETE FROM access_roles"); c.execute("DELETE FROM access_overrides")
        c.execute("DELETE FROM jobs WHERE job_name = ?", (JOB,))
        c.execute("DELETE FROM service_items WHERE item = ?", (ITEM,))
        c.execute("DELETE FROM entries WHERE job = ?", (JOB,))
        c.execute("DELETE FROM clock_events WHERE employee LIKE 'Emp %'")
        c.execute("DELETE FROM week_status")
    c.close()
    access_perms.set_backend(None)
    kit.release()


def _h(name):
    c = tdb.get_connection()
    role = c.execute("SELECT role FROM employees WHERE name = ?", (name,)).fetchone()["role"]
    c.close()
    return {"Authorization": "Bearer " + auth.make_token(name, role)}


def _save(who, week=THIS, hours=4, as_user=None, **kw):
    row = {"id": "", "job": JOB, "service_item": ITEM, "notes": "", "tue": hours}
    return client.put("/api/timesheet/week" + ("?direct=true" if kw.get("direct") else ""), headers=_h(as_user or who),
                      json={"employee": who, "week_start": week.isoformat(), "rows": [row]})


def _get_week(who, as_user, week=THIS):
    return client.get(f"/api/timesheet/week?employee={who}&week_start={week.isoformat()}", headers=_h(as_user))


def _eff(role, res, perm):
    return access.role_defaults(None, role)[(res, perm)]


# ── the workbook is the default ─────────────────────────────────────────────

def test_the_role_defaults_are_the_clients_workbook():
    T, C, O, J, S = access.TIME, access.CLOCK, access.TIMEOFF, access.JOBS, access.STATUS
    assert _eff("employee", T, "ViewCurrent") == (1, 0) and _eff("employee", T, "EditCurrent") == (1, 0) and _eff("employee", T, "EditPrevious") == (0, 0)
    assert _eff("supervisor", T, "ViewPrevious") == (1, 1) and _eff("supervisor", T, "EditCurrent") == (1, 0)
    assert _eff("accountant", T, "EditCurrent") == (1, 1) and _eff("accountant", T, "EditPrevious") == (0, 0)
    assert _eff("admin", T, "EditPrevious") == (1, 1) and _eff("admin", O, "EditPrevious") == (1, 1) and _eff("admin", S, "Edit") == (1, 1)
    assert _eff("employee", S, "View") == (1, 1) and _eff("employee", S, "Edit") == (0, 0)
    assert _eff("supervisor", C, "ViewCurrent") == (1, 1) and _eff("employee", C, "ViewCurrent") == (1, 0)
    assert _eff("employee", J, "ViewPrevious") == (1, 0) and _eff("supervisor", J, "ViewCurrent") == (1, 1)
    ts = lambda role: {k: v for k, v in access.role_defaults(None, role).items() if k[0] not in access.SINGLE_RESOURCES}      # the timesheet pages only
    assert ts("sales") == ts("employee") == ts("dataentry")
    # the roles the timesheet had before and the workbook does not list use the nearest row
    drop = lambda role: {k: v for k, v in access.role_defaults(None, role).items() if k != ("Prices", "View")}
    assert drop("manager") == drop("accountant") == drop("payroll")
    # the client's rule: Employee, Supervisor and Manager see no price; the other roles do
    assert [_eff(r, "Prices", "View") for r in ("employee", "supervisor", "manager")] == [(0, 0)] * 3
    assert [_eff(r, "Prices", "View") for r in ("accountant", "sales", "dataentry", "admin")] == [(1, 1)] * 4
    # the Clock Log also has Edit current / previous (admin only by default: the owner asked that the admin can correct anyone's clock times)
    assert _eff("admin", C, "EditPrevious") == (1, 1) and _eff("admin", C, "EditCurrent") == (1, 1)
    assert _eff("supervisor", C, "EditCurrent") == (0, 0) and _eff("employee", C, "EditCurrent") == (0, 0) and _eff("accountant", C, "EditPrevious") == (0, 0)
    assert len(access.default_rows()) == 6 * 40


def test_each_table_and_permission_in_the_workbook_is_in_the_layout():
    assert [(k, [p for p, _ in v[1]]) for k, v in access.RESOURCES.items()] == [
        ("TimeLog", ["ViewCurrent", "ViewPrevious", "EditCurrent", "EditPrevious"]), ("ClockLog", ["ViewCurrent", "ViewPrevious", "EditCurrent", "EditPrevious"]),
        ("TimeOffLog", ["ViewCurrent", "ViewPrevious", "EditCurrent", "EditPrevious"]), ("JobHoursLog", ["ViewCurrent", "ViewPrevious"]),
        ("ProjectStatus", ["View", "Edit"]),
        ("Contacts", ["View", "Create"]), ("Invoice", ["View", "Create"]), ("ProjectManagement", ["View", "Create", "EditSections"]),
        ("InquiryList", ["View", "Create"]), ("PartsList", ["View", "Create"]), ("PurchaseDocuments", ["View", "Create"]),
        ("InventoryLog", ["View", "Create"]), ("InventoryCost", ["View", "Create"]), ("YoutubeVideos", ["View", "Create"]),
        ("Tutorials", ["View", "Create"]), ("Dashboard", ["View", "Create"]), ("Prices", ["View"])]


def test_the_other_pages_of_the_workbook_have_its_role_defaults():
    # one yes/no each (Self and Others alike), read from the client's "Access Permission Level" sheet, Dec 2026
    one = lambda role, res, perm: _eff(role, res, perm)[0]
    assert [one("employee", "Invoice", "View"), one("data entry", "Invoice", "View"), one("sales", "Invoice", "View")] == [0, 0, 1]
    assert [one(r, "Contacts", "Create") for r in ("employee", "accountant", "sales", "data entry", "admin")] == [0, 0, 1, 1, 1]
    assert [one(r, "InquiryList", "Create") for r in ("sales", "data entry")] == [1, 0]
    assert [one(r, "PurchaseDocuments", "Create") for r in ("sales", "data entry", "admin")] == [0, 1, 1]
    assert [one(r, "InventoryCost", "View") for r in ("accountant", "supervisor", "admin")] == [0, 0, 1]
    assert [one(r, "InventoryLog", "Create") for r in ("employee", "sales", "data entry")] == [1, 0, 1]
    assert [one(r, "ProjectManagement", "EditSections") for r in ("employee", "supervisor", "accountant", "admin")] == [1, 1, 0, 1]
    assert all(_eff("admin", res, perm) == (1, 1) for res, (_l, perms) in access.SINGLE_RESOURCES.items() for perm, _x in perms)
    assert _eff("sales", "Contacts", "Create") == (1, 1)            # no Self / Others split on these pages
    # Sales and Data Entry no longer share one dict with Employee: adding the pages above must not change the timesheet rows
    assert access.role_defaults(None, "sales")[("TimeLog", "ViewCurrent")] == (1, 0)


# ── the defaults are enforced ───────────────────────────────────────────────

def test_an_employee_sees_and_edits_only_their_own_current_week():
    assert _save("Emp Employee").status_code == 200
    assert _get_week("Emp Employee", "Emp Employee").status_code == 200
    assert _get_week("Sup Supervisor", "Emp Employee").status_code == 403                    # no "Others"
    assert _save("Sup Supervisor", as_user="Emp Employee").status_code == 403
    r = _save("Emp Employee", week=LAST)                                                       # Edit previous weeks: no
    assert r.status_code == 403 and r.json()["detail"]["action"] == "change_request"
    for path in ("/reports/job-hours", "/clock/daily", f"/approvals?week_start={THIS.isoformat()}"):
        assert client.get("/api/timesheet" + path, headers=_h("Emp Employee")).status_code == 403, path
    assert client.get("/api/timesheet/reports/project-status", headers=_h("Emp Employee")).status_code == 200      # Project Status: view for everyone


def test_a_supervisor_views_everything_and_edits_only_their_own():
    _save("Emp Employee")
    assert _get_week("Emp Employee", "Sup Supervisor").status_code == 200
    assert _get_week("Emp Employee", "Sup Supervisor", week=LAST).status_code == 200
    assert _save("Emp Employee", as_user="Sup Supervisor").status_code == 403
    assert _save("Sup Supervisor").status_code == 200
    for path in ("/reports/job-hours", "/clock/daily", f"/approvals?week_start={THIS.isoformat()}", "/reports/project-status"):
        assert client.get("/api/timesheet" + path, headers=_h("Sup Supervisor")).status_code == 200, path


def test_an_accountant_edits_other_peoples_current_week_but_not_old_weeks_and_admin_may_edit_old_weeks():
    assert _save("Emp Employee", as_user="Acc Accountant").status_code == 200
    r = _save("Emp Employee", week=LAST, as_user="Acc Accountant")
    assert r.status_code == 403 and r.json()["detail"]["action"] == "change_request"
    assert _save("Emp Employee", week=LAST, as_user="Adm Admin").status_code == 200           # Admin: Edit previous weeks, directly
    assert _save("Emp Employee", as_user="Man Manager").status_code == 200                      # manager and payroll use the accountant row
    assert _save("Emp Employee", as_user="Pay Payroll").status_code == 200


def test_sales_and_data_entry_work_like_an_employee():
    for who in ("Sal Sales", "Dat Entry"):
        assert _save(who).status_code == 200
        assert _get_week("Emp Employee", who).status_code == 403
        assert client.get("/api/timesheet/reports/job-hours", headers=_h(who)).status_code == 403


def test_me_and_login_carry_what_the_page_needs():
    me = client.get("/api/timesheet/auth/me", headers=_h("Sup Supervisor")).json()
    assert me["caps"]["view_others_time"] is True and me["caps"]["edit_others_time"] is False and me["caps"]["view_others_clock"] is True
    emp = client.get("/api/timesheet/auth/me", headers=_h("Emp Employee")).json()["caps"]
    assert emp["view_others_time"] is False and emp["edit_self_time"] is True and emp["view_project_status"] is True


# ── changes for one worker ──────────────────────────────────────────────────

@pytest.fixture
def admin_api():
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"allowed": True}
    yield
    app.dependency_overrides.pop(dashboard_auth.require_dashboard, None)


def _emp_id(name):
    c = tdb.get_connection()
    v = c.execute("SELECT emp_id FROM employees WHERE name = ?", (name,)).fetchone()["emp_id"]
    c.close()
    return v


def _grid(d):
    return {k: tuple(v) for k, v in d.items()}


def test_the_dashboard_shows_the_role_defaults_and_saves_only_what_differs(admin_api):
    mem = access_perms.MemoryBackend()
    access_perms.set_backend(mem)
    eid = _emp_id("Emp Employee")
    r = client.get(f"/api/dashboard/access-levels?role=employee&emp_id={eid}").json()
    assert r["role_name"] == "Employee" and r["worker"] == "Emp Employee" and r["overrides"] == {}
    assert [x["key"] for x in r["resources"]] [:5] == ["TimeLog", "ClockLog", "TimeOffLog", "JobHoursLog", "ProjectStatus"]
    assert len(r["resources"]) == 17 and r["resources"][-1]["key"] == "Prices"      # the workbook's other pages follow the timesheet ones
    cells = [{"resource": k.split("|")[0], "permission": k.split("|")[1], "self": bool(v[0]), "others": bool(v[1])} for k, v in r["effective"].items()]
    for c in cells:                                                                            # tick "view others' current week" on the Time Log
        if (c["resource"], c["permission"]) == ("TimeLog", "ViewCurrent"):
            c["others"] = True
    out = client.put(f"/api/dashboard/access-levels/{eid}", json={"cells": cells}).json()
    assert out["success"] and out["changed_cells"] == 1
    assert mem.users == [{"employee": "Emp Employee", "resource": "TimeLog", "permission": "ViewCurrent", "self": 1, "others": 1}]       # written to Access
    again = client.get(f"/api/dashboard/access-levels?role=employee&emp_id={eid}").json()
    assert _grid(again["overrides"]) == {"TimeLog|ViewCurrent": (1, 1)} and again["effective"]["TimeLog|ViewCurrent"] == [1, 1]
    # and it is enforced for that worker only
    _save("Sup Supervisor")
    assert _get_week("Sup Supervisor", "Emp Employee").status_code == 200
    assert _get_week("Sup Supervisor", "Sal Sales").status_code == 403
    assert _get_week("Sup Supervisor", "Emp Employee", week=LAST).status_code == 403          # only the current week was ticked


def test_resetting_to_the_role_defaults_removes_the_changes(admin_api):
    mem = access_perms.MemoryBackend()
    access_perms.set_backend(mem)
    eid = _emp_id("Emp Employee")
    base = client.get(f"/api/dashboard/access-levels?role=employee&emp_id={eid}").json()["defaults"]
    def put(g):
        return client.put(f"/api/dashboard/access-levels/{eid}", json={"cells": [
            {"resource": k.split("|")[0], "permission": k.split("|")[1], "self": bool(v[0]), "others": bool(v[1])} for k, v in g.items()]}).json()
    changed = dict(base); changed["JobHoursLog|ViewCurrent"] = [1, 1]
    assert put(changed)["changed_cells"] == 1 and client.get("/api/timesheet/reports/job-hours", headers=_h("Emp Employee")).status_code == 200
    assert put(base)["changed_cells"] == 0 and mem.users == []
    assert client.get("/api/timesheet/reports/job-hours", headers=_h("Emp Employee")).status_code == 403


def test_taking_the_clock_log_away_hides_the_clock_figures_on_the_sheet(admin_api):
    mem = access_perms.MemoryBackend()
    access_perms.set_backend(mem)
    c = tdb.get_connection()
    with c:
        c.execute("INSERT INTO clock_events (id, employee, work_date, clock_in, clock_out, no_lunch, duration, updated_at) VALUES (9300,'Emp Employee',?,?,?,0,7.5,'x')",
                  (date.today().isoformat(), date.today().isoformat() + "T07:00:00", date.today().isoformat() + "T15:00:00"))
    c.close()
    assert _get_week("Emp Employee", "Emp Employee").json().get("clock_hidden") is None
    eid = _emp_id("Emp Employee")
    base = client.get(f"/api/dashboard/access-levels?role=employee&emp_id={eid}").json()["defaults"]
    off = {k: ([0, 0] if k.startswith("ClockLog") else v) for k, v in base.items()}
    client.put(f"/api/dashboard/access-levels/{eid}", json={"cells": [
        {"resource": k.split("|")[0], "permission": k.split("|")[1], "self": bool(v[0]), "others": bool(v[1])} for k, v in off.items()]})
    w = _get_week("Emp Employee", "Emp Employee").json()
    assert w["clock_hidden"] is True and not w.get("clocked_total")
    assert client.get("/api/timesheet/clock", headers=_h("Emp Employee")).status_code == 403


def test_editing_needs_viewing_and_unknown_cells_are_refused(admin_api):
    eid = _emp_id("Emp Employee")
    bad = client.put(f"/api/dashboard/access-levels/{eid}", json={"cells": [{"resource": "Payroll", "permission": "Edit", "self": True, "others": True}]})
    assert bad.status_code == 400
    assert client.put("/api/dashboard/access-levels/NOPE", json={"cells": []}).status_code == 404


# ── Access is the record ────────────────────────────────────────────────────

def test_the_first_sync_loads_the_workbook_into_access_and_edits_in_access_reach_the_hub():
    mem = access_perms.MemoryBackend()
    access_perms.set_backend(mem)
    r = access_perms.sync_cache()
    assert r["seeded"] == 240 and len(mem.roles) == 240
    # the client unticks Supervisor's "view previous weeks of others" for the time log in Access
    for row in mem.roles:
        if (row["role"], row["resource"], row["permission"]) == ("Supervisor", "TimeLog", "ViewPrevious"):
            row["others"] = 0
    access_perms.sync_cache()
    _save("Emp Employee")
    assert _get_week("Emp Employee", "Sup Supervisor").status_code == 200
    assert _get_week("Emp Employee", "Sup Supervisor", week=LAST).status_code == 403
    # a worker's own rows in Access come back too
    mem.users.append({"employee": "Sal Sales", "resource": "JobHoursLog", "permission": "ViewCurrent", "self": 1, "others": 1})
    access_perms.sync_cache()
    assert client.get("/api/timesheet/reports/job-hours", headers=_h("Sal Sales")).status_code == 200


def test_a_stale_access_value_does_not_undo_a_change_just_made_on_the_dashboard(admin_api):
    mem = access_perms.MemoryBackend()
    access_perms.set_backend(mem)
    access_perms.sync_cache()
    eid = _emp_id("Emp Employee")
    base = client.get(f"/api/dashboard/access-levels?role=employee&emp_id={eid}").json()["defaults"]
    base["JobHoursLog|ViewCurrent"] = [1, 1]
    client.put(f"/api/dashboard/access-levels/{eid}", json={"cells": [
        {"resource": k.split("|")[0], "permission": k.split("|")[1], "self": bool(v[0]), "others": bool(v[1])} for k, v in base.items()]})
    mem.users.clear()                                                                           # what a stale read would show
    access_perms.sync_cache()
    assert client.get("/api/timesheet/reports/job-hours", headers=_h("Emp Employee")).status_code == 200


def test_a_change_that_cannot_be_written_to_access_is_refused(admin_api):
    mem = access_perms.MemoryBackend()
    access_perms.set_backend(mem)
    access_perms.sync_cache()
    mem.down = True
    eid = _emp_id("Emp Employee")
    r = client.put(f"/api/dashboard/access-levels/{eid}", json={"cells": [{"resource": "JobHoursLog", "permission": "ViewCurrent", "self": True, "others": True}]})
    assert r.status_code == 503
    c = tdb.get_connection()
    assert c.execute("SELECT COUNT(*) FROM access_overrides").fetchone()[0] == 0; c.close()


def test_without_access_the_workbook_defaults_stand(monkeypatch):
    import config
    monkeypatch.setattr(config, "ACCESS_DB_PATH", "")
    assert access_perms.sync_cache() is None
    assert _get_week("Emp Employee", "Sup Supervisor").status_code == 200


# ── the dashboard card ──────────────────────────────────────────────────────

def test_the_worker_window_has_the_access_card_and_the_new_roles():
    dash = (ROOT / "access-hub" / "templates" / "dashboard.html").read_text(encoding="utf-8")
    for needle in ('id="w-access-toggle"', 'id="w-access-card"', "Customize access: tables and read / write", "Reset to role defaults",
                   "/api/dashboard/access-levels", "function renderAccessCard", 'value="sales"', 'value="dataentry"', 'value="accountant"'):
        assert needle in dash, needle
    ts = (ROOT / "Timesheet" / "templates" / "timesheet.html").read_text(encoding="utf-8")
    assert "capsOf" in ts and "view_others_clock" in ts and "clock_hidden" in ts
