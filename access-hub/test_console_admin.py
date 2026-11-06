"""
Console filters, CSV exports, and admin PATCH endpoints for clock + timesheet
entries. Uses the real Timesheet SQLite DB via `Timesheet.db.get_connection`,
which the app already routes through a temp path in the conftest fixtures.
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import config
import dashboard_auth
import database
from main import app
from Timesheet import db as tdb
from Timesheet import weeks


def _pending_timesheet_rows(employee: str) -> list:
    """Timesheet transactions sitting on the Hub queue for one employee."""
    conn = database.get_db_connection()
    try:
        return conn.execute(
            "SELECT payload FROM pending_transactions "
            "WHERE transaction_type = 'timesheet' AND employee_name = ? AND status = 'pending'",
            (employee,),
        ).fetchall()
    finally:
        conn.close()


@pytest.fixture(autouse=True)
def _seed(monkeypatch):
    """Preseed the timesheet DB with two employees, a punch, and a timesheet line."""
    tdb.init_db()
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_SECRET", "fixed-test-secret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])

    # The Hub queue lives in a separate SQLite file; clear any timesheet rows a
    # prior test's re-sync left so the enqueue assertions start from zero.
    database.init_db()
    qconn = database.get_db_connection()
    try:
        with qconn:
            qconn.execute("DELETE FROM pending_transactions WHERE transaction_type = 'timesheet'")
    finally:
        qconn.close()

    conn = tdb.get_connection()
    try:
        with conn:
            conn.execute("DELETE FROM entries")
            conn.execute("DELETE FROM clock_events")
            conn.execute("DELETE FROM change_requests")
            conn.execute("DELETE FROM employees WHERE emp_id LIKE 'T%'")
            conn.execute(
                "INSERT INTO employees (emp_id, name, role, active, contact_id, pin) "
                "VALUES (?,?,?,?,?,?)",
                ("TA", "Alpha", "employee", 1, 101, "1111"),
            )
            conn.execute(
                "INSERT INTO employees (emp_id, name, role, active, contact_id, pin) "
                "VALUES (?,?,?,?,?,?)",
                ("TB", "Bravo", "employee", 1, 102, "2222"),
            )
            wk = weeks.week_start(date.today()).isoformat()
            today = date.today().isoformat()
            # Clock: one closed punch for Alpha, one open for Bravo -- seeded on
            # today so the "from/to = yesterday..today" test covers them.
            conn.execute(
                "INSERT INTO clock_events (id, employee, work_date, clock_in, "
                "clock_out, no_lunch, duration, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (9001, "Alpha", today, f"{today}T08:00:00", f"{today}T16:30:00", 0, 8.0, "2026-09-17T00:00:00"),
            )
            conn.execute(
                "INSERT INTO clock_events (id, employee, work_date, clock_in, "
                "clock_out, no_lunch, duration, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (9002, "Bravo", today, f"{today}T08:00:00", None, 0, None, "2026-09-17T00:00:00"),
            )
            # Timesheet: one Alpha line with 8 hours across the week.
            conn.execute(
                "INSERT INTO entries (id, employee, job, service_item, notes, "
                "sun, mon, tue, wed, thu, fri, sat, total, week_start, week_no, "
                "year, status, created_at, updated_at) VALUES "
                "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("T-ENTRY-1", "Alpha", "TestJob", "FAB", "",
                 0, 8, 0, 0, 0, 0, 0, 8, wk, weeks.week_number(date.today()),
                 date.today().year, "", "2026-09-17T00:00:00", "2026-09-17T00:00:00"),
            )
    finally:
        conn.close()
    yield


def _authed() -> TestClient:
    cookie, _ = dashboard_auth.make_cookie_value()
    c = TestClient(app)
    c.cookies.set(dashboard_auth.COOKIE_NAME, cookie)
    return c


# ── auth ──────────────────────────────────────────────────────────────────
NEW_URLS = (
    "/api/dashboard/employees",
    "/api/dashboard/clock.csv",
    "/api/dashboard/inventory.csv",
    "/api/dashboard/timesheets/entries",
    "/api/admin/users.csv",
)


def test_new_endpoints_require_dashboard_auth():
    c = TestClient(app)
    for url in NEW_URLS:
        assert c.get(url).status_code == 401, url


# ── employee filter ───────────────────────────────────────────────────────
def test_timesheet_overview_filters_by_employee():
    body = _authed().get("/api/dashboard/timesheets?employee=Alpha").json()
    names = [r["employee"] for r in body["rows"]]
    assert names == ["Alpha"]


def test_the_week_view_opens_on_the_latest_week_that_has_happened_not_on_booked_future_time_off():
    this_week = weeks.week_start(date.today())
    last_week, future = this_week - timedelta(days=7), this_week + timedelta(days=14)
    conn = tdb.get_connection()
    try:
        with conn:
            conn.execute("DELETE FROM entries")
            conn.execute("DELETE FROM clock_events")
            for eid, start, job in (("W-PAST", last_week, "Some Job"), ("W-FUTURE", future, "Time Off")):
                conn.execute(
                    "INSERT INTO entries (id,employee,job,service_item,notes,sun,mon,tue,wed,thu,fri,sat,total,week_start,week_no,year,status,created_at,updated_at) "
                    "VALUES (?,?,?,'Fab','',0,8,0,0,0,0,0,8,?,1,?, '','x','x')", (eid, "Alpha", job, start.isoformat(), start.year))
    finally:
        conn.close()
    body = _authed().get("/api/dashboard/timesheets").json()
    assert body["week_start"] == last_week.isoformat()
    # a week the caller asks for is still honoured, future or not
    assert _authed().get(f"/api/dashboard/timesheets?week={future.isoformat()}").json()["week_start"] == future.isoformat()


def test_clock_filters_by_employee_case_insensitive():
    body = _authed().get("/api/dashboard/clock?employee=alpha").json()
    assert [r["employee"] for r in body["rows"]] == ["Alpha"]


def test_clock_accepts_from_to_range():
    today = date.today().isoformat()
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    body = _authed().get(f"/api/dashboard/clock?from={yesterday}&to={today}").json()
    assert body["range"] is True
    # Both seeded punches sit inside today, so they must appear regardless of week.
    assert len(body["rows"]) == 2


def test_clock_from_to_swaps_when_order_reversed():
    today = date.today().isoformat()
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    body = _authed().get(f"/api/dashboard/clock?from={today}&to={yesterday}").json()
    assert body["week_start"] == yesterday and body["week_end"] == today


def test_clock_invalid_date_is_422():
    r = _authed().get("/api/dashboard/clock?from=not-a-date")
    assert r.status_code == 422


# ── clock PATCH ───────────────────────────────────────────────────────────
def test_clock_patch_updates_and_recomputes_duration():
    r = _authed().patch("/api/dashboard/clock/9001",
                        json={"clock_out": f"{date.today().isoformat()}T17:00:00"})
    assert r.status_code == 200
    body = r.json()
    # 8:00 -> 17:00 with a 0.5 lunch = 8.5, then shift-grace leaves that alone.
    assert body["duration"] == 8.5


def test_clock_patch_closes_an_open_punch():
    today = date.today().isoformat()
    r = _authed().patch("/api/dashboard/clock/9002",
                        json={"clock_out": f"{today}T16:30:00"})
    assert r.status_code == 200
    assert r.json()["duration"] is not None


def test_clock_patch_can_reopen_a_punch_by_clearing_clock_out():
    """Blanking clock_out ('') must reopen the punch, not 422 on validation."""
    r = _authed().patch("/api/dashboard/clock/9001", json={"clock_out": ""})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["clock_out"] is None      # cleared
    assert body["duration"] is None       # open punch has no duration


def test_clock_patch_refuses_negative_span():
    today = date.today().isoformat()
    r = _authed().patch("/api/dashboard/clock/9001",
                        json={"clock_out": f"{today}T07:00:00"})  # before clock_in
    assert r.status_code == 422


def test_clock_patch_rejects_bad_iso():
    assert _authed().patch("/api/dashboard/clock/9001",
                           json={"clock_out": "yesterday afternoon"}).status_code == 422


def test_clock_patch_unknown_id_is_404():
    assert _authed().patch("/api/dashboard/clock/999999",
                           json={"no_lunch": True}).status_code == 404


def test_clock_patch_empty_body_is_400():
    assert _authed().patch("/api/dashboard/clock/9001", json={}).status_code == 400


# ── entries PATCH ─────────────────────────────────────────────────────────
def test_entry_patch_recomputes_total():
    r = _authed().patch("/api/dashboard/timesheets/entries/T-ENTRY-1",
                        json={"tue": 4, "wed": 2})
    assert r.status_code == 200
    body = r.json()
    # sun=0, mon=8 (unchanged), tue=4, wed=2, thu=0, fri=0, sat=0 → 14
    assert body["total"] == 14.0


def test_entry_patch_resyncs_the_week_to_access():
    """An admin edit must reach Access, not just the Hub's local mirror."""
    assert not _pending_timesheet_rows("Alpha")   # nothing queued yet
    r = _authed().patch("/api/dashboard/timesheets/entries/T-ENTRY-1",
                        json={"tue": 4})
    assert r.status_code == 200 and r.json()["queued"] is True
    queued = _pending_timesheet_rows("Alpha")
    assert len(queued) == 1  # exactly one timesheet row for the week


def test_entry_patch_rejects_out_of_range_hours():
    assert _authed().patch("/api/dashboard/timesheets/entries/T-ENTRY-1",
                           json={"mon": 25}).status_code == 422


def test_entry_patch_unknown_id_is_404():
    assert _authed().patch("/api/dashboard/timesheets/entries/NOPE",
                           json={"mon": 4}).status_code == 404


# ── CSV exports ───────────────────────────────────────────────────────────
def test_clock_csv_streams_matching_rows():
    r = _authed().get("/api/dashboard/clock.csv?employee=Alpha")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    text = r.text
    # Header row + one Alpha punch = 2 CSV rows.
    assert text.strip().splitlines()[0].startswith("Employee,Work date")
    assert "Alpha" in text and "Bravo" not in text


def test_users_csv_includes_new_admin_columns(monkeypatch):
    # Users CSV pulls from list_users_admin -- monkeypatch a controlled roster.
    import app_users
    monkeypatch.setattr(app_users, "list_users_admin", lambda: [
        {"user_id": 1, "name": "Brian", "role": "Sales", "has_pin": True,
         "pin_set_at": None, "is_disabled": False, "must_change_pin": True},
    ])
    r = _authed().get("/api/admin/users.csv")
    assert r.status_code == 200
    header, row = r.text.strip().splitlines()
    assert "Disabled" in header and "Must change PIN" in header
    # Brian is not disabled but has a forced change flagged.
    assert row.endswith("no,yes")


# ── employees list ────────────────────────────────────────────────────────
def test_employees_list_returns_seeded_names():
    names = {r["name"] for r in _authed().get("/api/dashboard/employees").json()["rows"]}
    assert {"Alpha", "Bravo"} <= names


# ── change requests (admin side) ─────────────────────────────────────────
def _seed_change_request(**overrides) -> int:
    """Insert a pending change request against the T-ENTRY-1 seed and return its id."""
    import json as _json
    conn = tdb.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO change_requests (requester, employee, entry_id, week_start, reason, "
                "changes, status, created_at) VALUES (?,?,?,?,?,?, 'pending', ?)",
                (
                    overrides.get("requester", "Alpha"),
                    overrides.get("employee", overrides.get("requester", "Alpha")),
                    overrides.get("entry_id", "T-ENTRY-1"),
                    overrides.get("week_start", (date.today() - timedelta(days=14)).isoformat()),
                    overrides.get("reason", "Forgot to log Tuesday afternoon."),
                    _json.dumps(overrides.get("changes", {"tue": 6})),
                    "2026-09-17T09:00:00",
                ),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def test_change_request_endpoints_require_dashboard_auth():
    c = TestClient(app)
    assert c.get("/api/dashboard/change-requests").status_code == 401
    assert c.get("/api/dashboard/change-requests/pending-count").status_code == 401
    assert c.post("/api/dashboard/change-requests/1/approve").status_code == 401
    assert c.post("/api/dashboard/change-requests/1/decline").status_code == 401


def test_pending_count_matches_pending_only():
    _seed_change_request()
    _seed_change_request(requester="Bravo", changes={"mon": 4})
    body = _authed().get("/api/dashboard/change-requests/pending-count").json()
    assert body["pending"] == 2


def test_list_change_requests_enriches_with_the_linked_entry():
    """
    The admin view must carry the timesheet line's context -- job, service item,
    and the CURRENT day values -- so 'before -> after' can be shown, not just
    the bare proposed hours.
    """
    _seed_change_request(changes={"tue": 6})   # T-ENTRY-1 currently has tue=0, mon=8
    rows = _authed().get("/api/dashboard/change-requests").json()["rows"]
    cr = next(r for r in rows if r["entry_id"] == "T-ENTRY-1")
    assert cr["entry"] is not None
    assert cr["entry"]["job"] == "TestJob"
    assert cr["entry"]["service_item"] == "FAB"
    # The 'was' value for the changed day comes from the entry's current cells.
    assert cr["entry"]["current"]["tue"] == 0
    assert cr["entry"]["current"]["mon"] == 8


def test_list_change_requests_handles_a_deleted_line():
    """A request whose entry was deleted still lists, with entry = null."""
    req_id = _seed_change_request(entry_id="GONE-ENTRY", changes={"mon": 4})
    rows = _authed().get("/api/dashboard/change-requests").json()["rows"]
    cr = next(r for r in rows if r["id"] == req_id)
    assert cr["entry"] is None


def test_list_change_requests_puts_pending_first():
    approved_id = _seed_change_request()
    # Mark the first one approved so the second-created pending one sorts above it.
    conn = tdb.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE change_requests SET status='approved', decided_at=? WHERE id=?",
                ("2026-09-17T09:30:00", approved_id),
            )
    finally:
        conn.close()
    _seed_change_request(requester="Bravo", changes={"mon": 5})

    rows = _authed().get("/api/dashboard/change-requests").json()["rows"]
    assert rows[0]["status"] == "pending"


def test_approve_applies_the_diff_and_recomputes_total():
    req_id = _seed_change_request(changes={"tue": 6, "wed": 2})
    r = _authed().post(f"/api/dashboard/change-requests/{req_id}/approve",
                       json={"admin_note": "Ok, confirmed."})
    assert r.status_code == 200
    body = r.json()
    # sun=0, mon=8 (unchanged), tue=6, wed=2 → 16
    assert body["total"] == 16.0
    assert body["status"] == "approved"
    # And the approved correction was queued for Access.
    assert body["queued"] is True
    assert len(_pending_timesheet_rows("Alpha")) == 1

    # And the entry itself was written.
    conn = tdb.get_connection()
    try:
        row = conn.execute("SELECT tue, wed, total FROM entries WHERE id='T-ENTRY-1'").fetchone()
    finally:
        conn.close()
    assert row["tue"] == 6 and row["wed"] == 2 and row["total"] == 16.0


def test_approve_rejects_bad_hours_from_the_worker_payload():
    """The worker's JSON is data, not a promise -- server re-validates."""
    req_id = _seed_change_request(changes={"mon": 999})
    r = _authed().post(f"/api/dashboard/change-requests/{req_id}/approve")
    assert r.status_code == 422


def test_approve_410_when_target_entry_was_deleted():
    req_id = _seed_change_request(entry_id="GONE")
    r = _authed().post(f"/api/dashboard/change-requests/{req_id}/approve")
    assert r.status_code == 410


def test_decline_marks_declined_without_writing_entries():
    req_id = _seed_change_request(changes={"tue": 6})
    r = _authed().post(f"/api/dashboard/change-requests/{req_id}/decline",
                       json={"admin_note": "Already reconciled."})
    assert r.status_code == 200 and r.json()["status"] == "declined"

    # The entry did not move.
    conn = tdb.get_connection()
    try:
        row = conn.execute("SELECT tue FROM entries WHERE id='T-ENTRY-1'").fetchone()
    finally:
        conn.close()
    assert row["tue"] == 0


def test_approve_and_decline_refuse_already_decided_requests():
    req_id = _seed_change_request()
    _authed().post(f"/api/dashboard/change-requests/{req_id}/approve")
    r2 = _authed().post(f"/api/dashboard/change-requests/{req_id}/approve")
    assert r2.status_code == 409
    r3 = _authed().post(f"/api/dashboard/change-requests/{req_id}/decline")
    assert r3.status_code == 409


def test_approve_unknown_request_is_404():
    assert _authed().post("/api/dashboard/change-requests/99999/approve").status_code == 404


def test_list_change_requests_shows_separate_requester_and_worker():
    """When a supervisor/timesheet admin requests changes for a worker, both are surfaced."""
    req_id = _seed_change_request(requester="Joyce", employee="Alpha", changes={"fri": 4})
    rows = _authed().get("/api/dashboard/change-requests").json()["rows"]
    cr = next(r for r in rows if r["id"] == req_id)
    assert cr["requester"] == "Joyce"
    assert cr["employee"] == "Alpha"


def test_approve_add_new_line_creates_entry_and_enqueues_sync():
    """Accepting a new-line change request inserts the entry and enqueues it to Access."""
    past_wk = (date.today() - timedelta(days=14)).isoformat()
    req_id = _seed_change_request(
        requester="Joyce",
        employee="Alpha",
        entry_id="new-12345",
        week_start=past_wk,
        changes={
            "action": "add",
            "job": "TestJob",
            "service_item": "FAB",
            "notes": "Added by shop lead",
            "mon": 5.0,
            "wed": 3.0,
        },
    )
    r = _authed().post(f"/api/dashboard/change-requests/{req_id}/approve",
                       json={"admin_note": "Accepted additional fabrication line."})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "approved"
    assert body["queued"] is True
    assert body["total"] == 8.0

    # Verify line exists in entries table
    conn = tdb.get_connection()
    try:
        new_row = conn.execute(
            "SELECT * FROM entries WHERE employee='Alpha' AND week_start=? AND job='TestJob' AND mon=5.0",
            (past_wk,),
        ).fetchone()
        assert new_row is not None
        assert new_row["wed"] == 3.0
        assert new_row["total"] == 8.0
    finally:
        conn.close()

    # And Access sync queue got an entry
    assert len(_pending_timesheet_rows("Alpha")) >= 1


def test_approve_delete_line_removes_entry_and_enqueues_sync():
    """Accepting a line-deletion request removes the entry and enqueues resync to Access."""
    req_id = _seed_change_request(
        requester="Joyce",
        employee="Alpha",
        entry_id="T-ENTRY-1",
        changes={"action": "delete"},
    )
    r = _authed().post(f"/api/dashboard/change-requests/{req_id}/approve",
                       json={"admin_note": "Accepted line deletion."})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "approved"
    assert body["queued"] is True

    # Verify line was removed
    conn = tdb.get_connection()
    try:
        deleted = conn.execute("SELECT * FROM entries WHERE id='T-ENTRY-1'").fetchone()
        assert deleted is None
    finally:
        conn.close()

    # And sync was queued
    assert len(_pending_timesheet_rows("Alpha")) >= 1


# ── worker access level and PIN management ────────────────────────────────

def test_employees_list_includes_pin_and_role():
    r = _authed().get("/api/dashboard/employees")
    assert r.status_code == 200
    rows = r.json()["rows"]
    alpha = next((x for x in rows if x["emp_id"] == "TA"), None)
    assert alpha is not None
    assert alpha["name"] == "Alpha"
    assert alpha["role"] == "employee"
    assert alpha["pin"] == "1111"
    assert alpha["active"] is True


def test_update_worker_role_to_payroll_and_manager():
    # Upgrade to payroll
    r = _authed().patch("/api/dashboard/employees/TA", json={"role": "payroll"})
    assert r.status_code == 200
    assert r.json()["role"] == "payroll"

    # Upgrade to manager
    r2 = _authed().patch("/api/dashboard/employees/TA", json={"role": "manager"})
    assert r2.status_code == 200
    assert r2.json()["role"] == "manager"

    # Reject invalid role
    r3 = _authed().patch("/api/dashboard/employees/TA", json={"role": "godmode"})
    assert r3.status_code == 400


def test_update_worker_pin_with_validation_and_collision():
    # Successfully update PIN
    r = _authed().patch("/api/dashboard/employees/TA", json={"pin": "9876"})
    assert r.status_code == 200
    assert r.json()["pin"] == "9876"

    # Verify invalid PIN lengths/characters
    assert _authed().patch("/api/dashboard/employees/TA", json={"pin": "12"}).status_code == 400
    assert _authed().patch("/api/dashboard/employees/TA", json={"pin": "abcd"}).status_code == 400

    # Collision with Bravo ("2222")
    r_col = _authed().patch("/api/dashboard/employees/TA", json={"pin": "2222"})
    assert r_col.status_code == 409


def test_update_worker_active_toggle():
    r = _authed().patch("/api/dashboard/employees/TA", json={"active": False})
    assert r.status_code == 200
    assert r.json()["active"] is False

    r2 = _authed().patch("/api/dashboard/employees/TA", json={"active": True})
    assert r2.status_code == 200
    assert r2.json()["active"] is True


def test_create_worker_and_collision():
    r = _authed().post("/api/dashboard/employees", json={
        "emp_id": "TC",
        "name": "Charlie",
        "role": "payroll",
        "pin": "3333",
        "contact_id": 103,
    })
    assert r.status_code == 201
    assert r.json()["emp_id"] == "TC"
    assert r.json()["name"] == "Charlie"
    assert r.json()["role"] == "payroll"
    assert r.json()["pin"] == "3333"

    # Collision on emp_id
    r_dup = _authed().post("/api/dashboard/employees", json={
        "emp_id": "TC",
        "name": "Different",
        "role": "employee",
        "pin": "4444",
    })
    assert r_dup.status_code == 409

    # Collision on PIN
    r_pin_col = _authed().post("/api/dashboard/employees", json={
        "emp_id": "TD",
        "name": "Delta",
        "role": "employee",
        "pin": "3333",
    })
    assert r_pin_col.status_code == 409


def test_employees_csv_export():
    r = _authed().get("/api/dashboard/employees.csv")
    assert r.status_code == 200
    assert "text/csv" in r.headers.get("content-type", "")
    lines = r.text.strip().split("\n")
    header = lines[0].split(",")
    assert "Emp ID" in header
    assert "Role / Access Level" in header
    assert "PIN" in header
    assert any("Alpha" in line and "1111" in line for line in lines)
