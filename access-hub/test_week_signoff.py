"""Weekly timesheet: save through the week, submit on Friday (final - nobody approves), submitting locks the sheet, a manager can reopen it."""
import datetime as dt
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import timeoff_testkit as kit
import weeks_access
from mailer import email_store, reminder_scheduler
from main import app
from Timesheet import auth, db as tdb, weeks, weekstatus

client = TestClient(app)
JOB = "ZZ Test Job"
ITEM = "ZZ Item"


class FakeDate(date):
    """date.today() frozen, so the Friday rule can be tested on any day of the week."""
    _today = date(2026, 10, 14)            # a Wednesday

    @classmethod
    def today(cls):
        return cls._today


def _freeze(monkeypatch, day: date):
    FakeDate._today = day
    monkeypatch.setattr(weekstatus, "date", FakeDate)
    import Timesheet.routes as r
    monkeypatch.setattr(r, "date", FakeDate)


WED = date(2026, 10, 14)                   # week of Sun 11 Oct
FRI = date(2026, 10, 16)
SAT = date(2026, 10, 17)
WEEK = weeks.week_start(WED)


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    kit.use_tracker_backend()
    weeks_access.set_backend(None)
    for i, (name, role) in enumerate((("James Dick", "employee"), ("Joyce Mielcarek", "supervisor"), ("Frank Trevino", "employee"),
                                      ("Sunil Admin", "admin"), ("Pat Payroll", "payroll"))):
        kit.add_login(name, role=role, emp_id=f"WS{i}")
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM week_status")
        c.execute("DELETE FROM jobs WHERE job_name = ?", (JOB,))
        c.execute("INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) VALUES (9000, 'ZZ', ?, 'ZZ - Test', 'FAB', 1)", (JOB,))
        c.execute("INSERT OR IGNORE INTO service_items (type, item) VALUES ('FAB', ?)", (ITEM,))
    c.close()
    email_store.init_email_db()
    email_store.set_setting("enabled", "1")
    email_store.set_setting("dev_redirect", "approver@example.com")
    q = email_store.get_connection()
    with q:
        q.execute("DELETE FROM email_outbox")
    q.close()
    _freeze(monkeypatch, WED)
    yield
    kit.release()
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM employees WHERE emp_id LIKE 'WS%'")
        c.execute("DELETE FROM week_status")
        c.execute("DELETE FROM jobs WHERE job_name = ?", (JOB,))
        c.execute("DELETE FROM service_items WHERE item = ?", (ITEM,))
    c.close()
    weeks_access.set_backend(None)


def _hdr(name):
    role = {"Sunil Admin": "admin"}.get(name, "employee")
    return {"Authorization": "Bearer " + auth.make_token(name, role)}


def _save(who="James Dick", hours=8, week=WEEK, day="mon", as_user=None):
    row = {"id": "", "job": JOB, "service_item": ITEM, "notes": "", day: hours}
    return client.put("/api/timesheet/week", headers=_hdr(as_user or who),
                      json={"employee": who, "week_start": week.isoformat(), "rows": [row]})


def _post(path, who="James Dick", as_user=None, **extra):
    return client.post(f"/api/timesheet/week/{path}", headers=_hdr(as_user or who),
                       json={"employee": who, "week_start": WEEK.isoformat(), **extra})


def _sheet(who="James Dick", as_user=None, week=WEEK):
    r = client.get(f"/api/timesheet/week?employee={who}&week_start={week.isoformat()}", headers=_hdr(as_user or who))
    assert r.status_code == 200, r.text
    return r.json()["sheet"]


def _rule(event, recipients="owner@example.com"):
    email_store.set_rule(event, True, recipients)


def _mail(event_word):
    return [r for r in email_store.get_outbox() if event_word in r["subject"]]


# ── submitting ──────────────────────────────────────────────────────────────

def test_a_week_cannot_be_submitted_before_friday_and_the_grid_says_when_it_opens():
    first = _save()
    assert first.status_code == 200, first.text
    r = _post("submit")
    assert r.status_code == 422 and "from Friday" in r.json()["detail"]
    s = _sheet()
    assert s["can_submit"] is False and "Friday" in s["submit_hint"] and s["status"] == "open" and s["can_edit"] is True


def test_on_friday_the_worker_submits_and_the_sheet_is_locked(monkeypatch):
    _save()
    _freeze(monkeypatch, FRI)
    assert _sheet()["can_submit"] is True
    r = _post("submit")
    assert r.status_code == 200 and r.json()["sheet"]["status"] == "submitted" and r.json()["sheet"]["can_edit"] is False
    locked = _save(hours=4)
    assert locked.status_code == 403 and "submitted" in locked.json()["detail"]["message"]
    assert _post("submit").status_code == 409                                    # not twice


def test_a_week_with_no_hours_cannot_be_submitted(monkeypatch):
    _freeze(monkeypatch, FRI)
    r = _post("submit")
    assert r.status_code == 422 and "no hours" in r.json()["detail"]


def test_submitting_is_final_there_is_no_withdraw_approve_or_return(monkeypatch):
    _save(); _freeze(monkeypatch, FRI)
    _post("submit")
    for path in ("withdraw", "approve", "return"):
        assert _post(path, as_user="Sunil Admin").status_code in (404, 405), path
    s = _sheet()
    assert s["status"] == "submitted" and s["can_edit"] is False and "locked" in s["locked_reason"]
    assert _save(hours=6).status_code == 403


def test_a_manager_can_reopen_a_submitted_week_and_it_is_submitted_again(monkeypatch):
    _save(); _freeze(monkeypatch, FRI)
    _post("submit")
    assert _post("unlock", as_user="Joyce Mielcarek").status_code == 403         # a supervisor cannot reopen
    r = _post("unlock", as_user="Sunil Admin")
    s = r.json()["sheet"]
    assert s["status"] == "returned" and s["can_edit"] is True and s["unlocked"] is True and "Reopened" in (s["note"] or "")
    assert _save(hours=7).status_code == 200
    assert _post("submit").json()["sheet"]["status"] == "submitted"
    assert _sheet()["unlocked"] is False and _save(hours=5).status_code == 403


def test_a_supervisor_can_submit_on_the_workers_behalf(monkeypatch):
    _save("Frank Trevino", week=WEEK); _freeze(monkeypatch, FRI)
    r = _post("submit", who="Frank Trevino", as_user="Joyce Mielcarek")
    assert r.status_code == 200 and r.json()["sheet"]["submitted_by"] == "Joyce Mielcarek" and r.json()["sheet"]["status"] == "submitted"
    assert _post("submit", who="Frank Trevino", as_user="James Dick").status_code == 403       # an employee cannot, for someone else


# ── a holiday on Friday ─────────────────────────────────────────────────────

def test_when_friday_is_a_holiday_the_week_opens_on_the_last_working_day():
    from Timesheet import holidays
    assert holidays.submit_opens(date(2026, 10, 11)) == date(2026, 10, 16)       # a normal Friday
    assert holidays.submit_opens(date(2025, 6, 29)) == date(2025, 7, 3)          # Friday 4 July 2025
    assert holidays.submit_opens(date(2027, 12, 19)) == date(2027, 12, 23)       # Christmas on a Saturday is taken on Friday 24 Dec
    assert holidays.submit_opens(date(2024, 11, 24)) == date(2024, 11, 29)       # the day after Thanksgiving is a normal day unless the company adds it
    assert holidays.holiday_name(date(2025, 7, 4)) == "Independence Day"


def test_the_company_can_add_its_own_holiday_and_the_grid_says_so(monkeypatch):
    email_store.set_setting("company_holidays", "2026-10-16, not-a-date")
    try:
        c = tdb.get_connection()
        s = weekstatus.summary(c, "James Dick", WEEK, today=WED)
        c.close()
        assert s["submit_opens"] == "2026-10-15" and "Thursday" in s["submit_hint"] and "holiday" in s["submit_hint"].lower()
        _save(); _freeze(monkeypatch, date(2026, 10, 15))
        assert _post("submit").status_code == 200                                # the day before the holiday
    finally:
        email_store.set_setting("company_holidays", "")


# ── no hours in a week that has not started ──────────────────────────────────

def test_a_worker_cannot_type_hours_into_a_future_week():
    future = WEEK + timedelta(days=14)
    r = _save(week=future)
    assert r.status_code == 422 and "not started" in r.json()["detail"]["message"]
    blank = client.put("/api/timesheet/week", headers=_hdr("James Dick"), json={"employee": "James Dick", "week_start": future.isoformat(), "rows": []})
    assert blank.status_code == 200


# ── locking and unlocking past weeks ────────────────────────────────────────

def test_a_past_week_is_locked_until_a_manager_unlocks_it_and_can_be_locked_again(monkeypatch):
    _save()
    _freeze(monkeypatch, date(2026, 10, 21))                                     # the next week
    assert _save().status_code == 403 and _sheet()["can_edit"] is False
    assert _post("unlock", as_user="Joyce Mielcarek").status_code == 403         # a supervisor cannot unlock
    r = _post("unlock", as_user="Sunil Admin")
    assert r.status_code == 200 and r.json()["sheet"]["unlocked"] is True and r.json()["sheet"]["can_edit"] is True
    assert _save(hours=5).status_code == 200
    _post("lock", as_user="Sunil Admin")
    assert _save().status_code == 403


# ── supervisor: everyone's hours, nobody else's edits ───────────────────────

def test_a_supervisor_sees_every_workers_sheet_and_the_job_hours_but_cannot_edit_theirs():
    _save("James Dick")
    jh = client.get("/api/timesheet/reports/job-hours", headers=_hdr("Joyce Mielcarek"))
    assert jh.status_code == 200
    assert client.get(f"/api/timesheet/week?employee=James Dick&week_start={WEEK.isoformat()}", headers=_hdr("Joyce Mielcarek")).status_code == 200
    assert client.put("/api/timesheet/week", headers=_hdr("Joyce Mielcarek"), json={
        "employee": "James Dick", "week_start": WEEK.isoformat(),
        "rows": [{"id": "", "job": JOB, "service_item": ITEM, "notes": "", "tue": 2}]}).status_code == 403
    assert client.get("/api/timesheet/reports/job-hours", headers=_hdr("Frank Trevino")).status_code == 403
    emp = client.get("/api/timesheet/reports/employee-hours?weeks_back=4", headers=_hdr("Joyce Mielcarek")).json()["rows"]
    assert {r["employee"] for r in emp} >= {"James Dick"}


def test_a_worker_only_ever_sees_their_own_sheet():
    assert client.get(f"/api/timesheet/week?employee=Frank Trevino&week_start={WEEK.isoformat()}", headers=_hdr("James Dick")).status_code == 403


def test_the_approvals_list_shows_every_worker_with_hours_and_state(monkeypatch):
    _save("James Dick"); _save("Frank Trevino", hours=4)
    _freeze(monkeypatch, FRI)
    _post("submit")
    rows = {r["employee"]: r for r in client.get(f"/api/timesheet/approvals?week_start={WEEK.isoformat()}", headers=_hdr("Joyce Mielcarek")).json()["rows"]}
    assert rows["James Dick"]["status"] == "submitted" and rows["James Dick"]["total_hours"] == 8
    assert rows["Frank Trevino"]["status"] == "open" and rows["Frank Trevino"]["total_hours"] == 4
    assert client.get("/api/timesheet/approvals", headers=_hdr("Frank Trevino")).status_code == 403


# ── email ───────────────────────────────────────────────────────────────────

def test_submitting_emails_a_notice_with_nothing_to_approve(monkeypatch):
    _rule("timesheet_week_submitted"); _rule("timesheet_week_decided")
    monkeypatch.setattr(__import__("mailer.notify", fromlist=["x"]), "email_base_url", lambda: "https://hub.example.com")
    _save(); _freeze(monkeypatch, FRI)
    _post("submit")
    m = _mail("Timesheet submitted")
    assert m and "8.00 h" in m[0]["body_html"] and "locks the week" in m[0]["body_html"]
    assert "notifications/week" not in m[0]["body_html"] and "Approve" not in m[0]["body_html"] and "Return to worker" not in m[0]["body_html"]
    _post("unlock", as_user="Sunil Admin")
    c = _mail("Timesheet unlocked")
    assert c and "reopened" in c[0]["body_html"] and "Sunil Admin" in c[0]["body_html"]


def test_the_old_approval_page_is_gone():
    assert client.get("/notifications/week?id=1&action=approve&token=x").status_code == 404
    assert client.post("/api/notifications/week", json={"id": 1, "action": "approve"}).status_code in (404, 405)


def test_the_owner_is_told_who_has_not_submitted_once_a_day_after_saturday_noon():
    _rule("timesheet_missing_submission")
    _save("James Dick"); _save("Frank Trevino", hours=4)
    fri_night = dt.datetime(2026, 10, 17, 3, 0)                                  # Friday 10pm Chicago
    assert reminder_scheduler.remind_missing_timesheets(fri_night) == 0
    sat = dt.datetime(2026, 10, 17, 19, 0)                                       # Saturday 2pm Chicago
    assert reminder_scheduler.remind_missing_timesheets(sat) == 2
    mail = _mail("not submitted")[0]
    assert "James Dick" in mail["body_html"] and "Frank Trevino" in mail["body_html"]
    assert reminder_scheduler.remind_missing_timesheets(sat + dt.timedelta(hours=3)) == 0           # once a day
    c = tdb.get_connection()
    with c:
        c.execute("UPDATE week_status SET status = 'submitted' WHERE 1=0")
    c.close()
    FakeDate._today = FRI
    weekstatus.submit(tdb.get_connection(), "James Dick", WEEK, "James Dick", today=FRI)
    weekstatus.submit(tdb.get_connection(), "Frank Trevino", WEEK, "Sunil Admin", today=FRI)
    assert reminder_scheduler.remind_missing_timesheets(sat + dt.timedelta(days=1)) == 0            # everyone is in


# ── Access ──────────────────────────────────────────────────────────────────

def test_every_change_is_written_to_access_and_changes_in_access_come_back(monkeypatch):
    b = weeks_access.MemoryBackend()
    weeks_access.set_backend(b)
    _save(); _freeze(monkeypatch, FRI)
    _post("submit")
    row = b.rows[0]
    assert row["employee"] == "James Dick" and row["week_start"] == WEEK.isoformat() and row["status"] == "submitted" and row["total_hours"] == 8
    _post("unlock", as_user="Sunil Admin")
    assert b.rows[0]["status"] == "returned" and b.rows[0]["decided_by"] == "Sunil Admin"
    # the owner sets the week back to open in Access
    b.rows[0].update(status="open", unlocked=1, decided_by=None, decided_at=None)
    weeks_access._recent.clear()
    weeks_access.sync_cache()
    s = _sheet()
    assert s["status"] == "open" and s["unlocked"] is True and s["can_edit"] is True


def test_while_access_is_down_the_hub_keeps_the_change_and_writes_it_later(monkeypatch):
    b = weeks_access.MemoryBackend()
    weeks_access.set_backend(b)
    _save(); _freeze(monkeypatch, FRI)
    b.down = True
    assert _post("submit").status_code == 200
    assert b.rows == [] and _sheet()["status"] == "submitted"                    # the Hub already holds it, and locks the sheet
    b.down = False
    weeks_access._recent.clear()
    weeks_access.sync_cache()
    assert b.rows and b.rows[0]["status"] == "submitted" and _sheet()["status"] == "submitted"


def test_a_stale_access_value_never_unlocks_a_week_the_hub_just_changed(monkeypatch):
    b = weeks_access.MemoryBackend()
    weeks_access.set_backend(b)
    _save(); _freeze(monkeypatch, FRI)
    _post("submit")
    b.rows[0]["status"] = "open"                                                 # what a stale read would show
    weeks_access.sync_cache()                                                     # right after the write: ignored
    assert _sheet()["status"] == "submitted"


def test_without_access_or_the_table_the_hub_keeps_its_own_record(monkeypatch):
    import config
    monkeypatch.setattr(config, "ACCESS_DB_PATH", "")
    assert weeks_access.sync_cache() is None and weeks_access.flush() == 0
    b = weeks_access.MemoryBackend()
    b.no_table = True
    weeks_access.set_backend(b)
    assert weeks_access.sync_cache() is None
    _save(); _freeze(monkeypatch, FRI)
    assert _post("submit").status_code == 200 and _sheet()["status"] == "submitted"


def test_a_supervisor_only_reads_other_peoples_data_and_signs_off_weeks():
    """Everything a supervisor may do to someone else is read it and submit a week for them; nothing else changes."""
    _save("James Dick")
    h = _hdr("Joyce Mielcarek")
    def other(path, **kw):
        return client.request(kw.pop("method", "POST"), f"/api/timesheet{path}", headers=h, **kw)
    # reading is open
    for path in (f"/week?employee=James Dick&week_start={WEEK.isoformat()}", "/reports/job-hours", "/reports/employee-hours?weeks_back=4",
                 "/reports/project-status", f"/approvals?week_start={WEEK.isoformat()}", "/clock/daily"):
        assert other(path, method="GET").status_code == 200, path
    # changing someone else's hours, requests or lock state is refused
    rows = [{"id": "", "job": JOB, "service_item": ITEM, "notes": "", "tue": 3}]
    assert other("/week", method="PUT", json={"employee": "James Dick", "week_start": WEEK.isoformat(), "rows": rows}).status_code == 403
    assert other("/change-requests", json={"entry_id": "new-1", "reason": "x", "employee": "James Dick", "week_start": WEEK.isoformat(), "action": "add",
                                           "job": JOB, "service_item": ITEM, "tue": 2}).status_code == 403
    for path in ("/week/unlock", "/week/lock"):
        assert other(path, json={"employee": "James Dick", "week_start": WEEK.isoformat()}).status_code == 403
    # and the punch route only ever acts for the signed-in person
    c = tdb.get_connection()
    before = c.execute("SELECT COUNT(*) FROM clock_events WHERE employee = 'James Dick'").fetchone()[0]
    c.close()
    other("/clock/self", json={"kind": "in"})
    c = tdb.get_connection()
    assert c.execute("SELECT COUNT(*) FROM clock_events WHERE employee = 'James Dick'").fetchone()[0] == before
    c.execute("DELETE FROM clock_events WHERE employee = 'Joyce Mielcarek'"); c.commit(); c.close()


def test_an_empty_answer_from_access_does_not_wipe_the_signed_off_weeks():
    """A restored backup or a truncated table must not unlock every approved week on the next refresh."""
    weeks_access.set_backend(weeks_access.MemoryBackend())
    c = tdb.get_connection()
    with c:
        c.execute("INSERT INTO week_status (employee, week_start, status, unlocked, access_dirty, updated_at) "
                  "VALUES ('James Dick', ?, 'Submitted', 0, 0, '2000-01-01 00:00:00.000000')", (WEEK.isoformat(),))
    c.close()
    weeks_access.sync_cache()
    c = tdb.get_connection()
    try:
        assert c.execute("SELECT COUNT(*) FROM week_status WHERE employee = 'James Dick'").fetchone()[0] == 1
    finally:
        c.close()
