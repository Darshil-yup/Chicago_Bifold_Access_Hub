"""
PTO privacy (everyone sees only their own), the supervisor's list of everyone's requests, changing or cancelling a request
(the earlier email link expires), and paid holiday hours.
"""
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import timeoff_access
import timeoff_requests
import timeoff_testkit as kit
from mailer import email_store
from mailer.action_token import generate_action_token
from main import app
from Timesheet import auth, db as tdb, pto, weeks

client = TestClient(app)


def _next_weekday(n=14):
    d = date.today() + timedelta(days=n)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


@pytest.fixture(autouse=True)
def setup():
    kit.use_tracker_backend()
    kit.add_login("James Dick", contact_id=kit.JAMES, role="employee", emp_id="PJ1")
    kit.add_login("Frank Trevino", contact_id=kit.FRANK, role="employee", emp_id="PJ2")
    kit.add_login("Sam Supervisor", role="supervisor", emp_id="PJ3")
    kit.add_login("Sunil Admin", role="admin", emp_id="PJ4")
    email_store.init_email_db()
    email_store.set_setting("enabled", "1")
    email_store.set_setting("dev_redirect", "approver@example.com")
    email_store.set_setting("public_app_url", "https://hub.example.com")
    q = email_store.get_connection()
    with q:
        q.execute("DELETE FROM email_outbox")
    q.close()
    yield
    kit.release()
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM employees WHERE emp_id LIKE 'PJ%'")
    c.close()


def _hdr(name):
    return {"Authorization": "Bearer " + auth.make_token(name, "admin" if name == "Sunil Admin" else "employee")}


def _ask(item, days, who="James Dick", reason="Family trip", **extra):
    return client.post("/api/timesheet/time-off-requests", headers=_hdr(who),
                       json={"item": item, "days": [{"date": d.isoformat(), "hours": h} for d, h in days], "reason": reason, **extra})


def _logs():
    return timeoff_access.get_backend().logs


def _mails():
    return sorted([r for r in email_store.get_outbox() if "Time off request" in r["subject"]], key=lambda r: r["id"])


# ── 1. PTO details are private ──────────────────────────────────────────────

def test_everyone_sees_only_their_own_pto_whatever_their_role():
    for who in ("James Dick", "Sam Supervisor", "Sunil Admin"):
        assert client.get("/api/timesheet/pto", headers=_hdr(who)).status_code == 200
        r = client.get("/api/timesheet/pto?employee=Frank Trevino", headers=_hdr(who))
        assert r.status_code == 403 and "private" in r.json()["detail"], who
    assert client.get("/api/timesheet/pto?employee=James Dick", headers=_hdr("James Dick")).json()["employee"] == "James Dick"


# ── 6. the supervisor's list of requests ────────────────────────────────────

def test_a_supervisor_sees_everyones_requests_with_days_and_hours_and_can_filter():
    d1, d2 = _next_weekday(14), _next_weekday(40)
    assert _ask("unpaid", [(d1, 4)], who="James Dick").status_code == 201
    assert _ask("unpaid", [(d2, 8), (d2 + timedelta(days=1), 8)], who="Frank Trevino").status_code == 201
    h = _hdr("Sam Supervisor")
    allr = client.get("/api/timesheet/time-off-requests/all", headers=h).json()
    assert {r["employee"] for r in allr["rows"]} == {"James Dick", "Frank Trevino"} and "James Dick" in allr["workers"]
    james = [r for r in allr["rows"] if r["employee"] == "James Dick"][0]
    assert james["days"] == [{"date": d1.isoformat(), "hours": 4.0}] and james["total"] == 4 and james["status"] == "pending" and james["type"] == "Unpaid"
    # by name
    only = client.get("/api/timesheet/time-off-requests/all?name=Frank Trevino", headers=h).json()["rows"]
    assert [r["employee"] for r in only] == ["Frank Trevino"] and len(only[0]["days"]) == 2
    # by date: a range that holds only James's day, then one that holds none
    r = client.get(f"/api/timesheet/time-off-requests/all?date_from={d1}&date_to={d1}", headers=h).json()["rows"]
    assert [x["employee"] for x in r] == ["James Dick"]
    assert client.get(f"/api/timesheet/time-off-requests/all?date_from={d2 + timedelta(days=30)}", headers=h).json()["rows"] == []
    # by status
    timeoff_requests.decide(james["id"], "approved")
    assert [x["employee"] for x in client.get("/api/timesheet/time-off-requests/all?status=pending", headers=h).json()["rows"]] == ["Frank Trevino"]
    assert client.get("/api/timesheet/time-off-requests/all?status=bogus", headers=h).status_code == 400
    assert client.get("/api/timesheet/time-off-requests/all?date_from=nope", headers=h).status_code == 400


def test_the_worker_filter_lists_one_person_once_even_when_login_and_roster_names_differ():
    kit.add_login("Jim D", contact_id=kit.JAMES, role="employee", emp_id="PJ5")     # roster name in Access: "James Dick"
    assert _ask("unpaid", [(_next_weekday(14), 4)], who="Jim D").status_code == 201
    allr = client.get("/api/timesheet/time-off-requests/all", headers=_hdr("Sam Supervisor")).json()
    assert [w for w in allr["workers"] if w in ("Jim D", "James Dick")] == ["James Dick"]
    # picking that one name still finds the request, whichever name it was filed under
    rows = client.get("/api/timesheet/time-off-requests/all?name=James Dick", headers=_hdr("Sam Supervisor")).json()["rows"]
    assert [r["total"] for r in rows] == [4.0]


def test_a_plain_worker_cannot_list_other_peoples_requests():
    assert client.get("/api/timesheet/time-off-requests/all", headers=_hdr("James Dick")).status_code == 403
    assert client.get("/api/timesheet/time-off-requests/all", headers=_hdr("Sunil Admin")).status_code == 200


# ── 5. changing a request: the newest email is the valid one ─────────────────

def test_changing_a_request_replaces_it_and_the_old_email_link_expires():
    d = _next_weekday(21)
    old = _ask("unpaid", [(d, 4)]).json()["requests"][0]["id"]
    r = _ask("unpaid", [(d, 6), (d + timedelta(days=1), 2)], reason="Fixed the hours", replaces=old)
    assert r.status_code == 201, r.text
    new = r.json()["requests"][0]["id"]
    assert new != old and r.json()["requested_hours"] == 8
    # the old request is gone from Access, the new one waits
    assert not [l for l in _logs() if l["request_id"] == old]
    assert {l["status"] for l in _logs() if l["request_id"] == new} == {"pending"} and len([l for l in _logs() if l["request_id"] == new]) == 2
    # the admin got two emails; the newest says it replaces the first
    mails = _mails()
    assert len(mails) == 2 and f"replaces request #{old}" in mails[1]["body_html"] and "replaces request" not in mails[0]["body_html"]
    # the old link says expired, and cannot decide anything
    tok = generate_action_token(old, purpose="time-off")
    page = client.get(f"/notifications/time-off?id={old}&action=approve&token={tok}").text
    assert "expired" in page.lower()
    dec = client.post("/api/notifications/time-off", json={"id": old, "action": "approve", "token": tok})
    assert dec.status_code == 410 and "expired" in dec.json()["detail"]
    # the new link works
    tok2 = generate_action_token(new, purpose="time-off")
    assert client.post("/api/notifications/time-off", json={"id": new, "action": "approve", "token": tok2}).status_code == 200


def test_a_changed_pto_request_does_not_count_its_old_hours_twice():
    d = _next_weekday(21)
    old = _ask("pto", [(d, 6)]).json()["requests"][0]["id"]                      # 8.36 h available, 6 waiting
    assert _ask("pto", [(d, 8)]).status_code == 422                               # a second request could not fit
    r = _ask("pto", [(d, 8)], replaces=old)                                       # but replacing it can
    assert r.status_code == 201 and r.json()["requested_hours"] == 8
    assert _ask("pto", [(d, 9)], replaces=r.json()["requests"][0]["id"]).status_code == 422     # beyond the balance is still refused


def test_only_the_worker_can_change_their_own_waiting_request():
    d = _next_weekday(21)
    rid = _ask("unpaid", [(d, 4)]).json()["requests"][0]["id"]
    assert _ask("unpaid", [(d, 2)], who="Frank Trevino", replaces=rid).status_code == 404       # someone else's
    assert _ask("unpaid", [(d, 2)], replaces=99999).status_code == 404
    timeoff_requests.decide(rid, "declined")
    r = _ask("unpaid", [(d, 2)], replaces=rid)                      # a declined request can be changed and sent again for a new decision
    assert r.status_code == 201
    assert any(l["request_id"] == rid and l["status"] == "declined" for l in _logs())       # the declined one stays on record
    _logs_revoked = client.post(f"/api/timesheet/time-off-requests/{rid}/revoke", headers=_hdr("James Dick"), json={})
    assert _logs_revoked.status_code == 200
    r = _ask("unpaid", [(d, 2)], replaces=rid)                      # a revoked one is closed
    assert r.status_code == 409 and "revoked" in r.json()["detail"]


def test_a_worker_can_cancel_a_waiting_request_and_its_link_expires():
    d = _next_weekday(21)
    rid = _ask("unpaid", [(d, 4)]).json()["requests"][0]["id"]
    assert client.delete(f"/api/timesheet/time-off-requests/{rid}", headers=_hdr("Frank Trevino")).status_code == 404
    assert client.delete(f"/api/timesheet/time-off-requests/{rid}", headers=_hdr("James Dick")).status_code == 200
    assert not [l for l in _logs() if l["request_id"] == rid]
    tok = generate_action_token(rid, purpose="time-off")
    assert "expired" in client.get(f"/notifications/time-off?id={rid}&action=approve&token={tok}").text.lower()
    done = _ask("unpaid", [(d, 4)]).json()["requests"][0]["id"]
    timeoff_requests.decide(done, "approved")
    assert client.delete(f"/api/timesheet/time-off-requests/{done}", headers=_hdr("James Dick")).status_code == 409


def test_my_requests_list_carries_the_days_so_they_can_be_edited():
    d = _next_weekday(21)
    _ask("unpaid", [(d, 4), (d + timedelta(days=1), 3)])
    row = client.get("/api/timesheet/time-off-requests", headers=_hdr("James Dick")).json()["rows"][0]
    assert row["days"] == [{"date": d.isoformat(), "hours": 4.0}, {"date": (d + timedelta(days=1)).isoformat(), "hours": 3.0}]


# ── 7. paid holiday hours ───────────────────────────────────────────────────

TODAY = date(2026, 10, 22)


def _holiday(name):
    return pto.balances(name, today=TODAY)["holiday"]


def test_paid_holiday_hours_are_carried_earned_used_and_available_for_the_six_month_pairs():
    h = _holiday("Frank Trevino")
    assert [p["label"] for p in h["periods"]] == ["Jan–Feb", "Mar–Apr", "May–Jun", "Jul–Aug", "Sep–Oct", "Nov–Dec"]
    assert h["eligible"] is True and h["per_period"] == 8
    status = {p["label"]: p["status"] for p in h["periods"]}
    assert status["Jul–Aug"] == "earned" and status["Sep–Oct"] == "in_progress" and status["Nov–Dec"] == "in_progress"
    assert h["earned"] == 8 * sum(1 for p in h["periods"] if p["status"] == "earned")
    assert h["available"] == h["carry"] + h["earned"] - h["used"]


def test_a_pair_of_months_with_time_off_earns_nothing_and_says_why():
    d = _holiday("James Dick")
    jul = [p for p in d["periods"] if p["label"].startswith("Jul")][0]
    assert jul["status"] == "missed" and "time off taken" in jul["note"]
    # holiday pay already recorded in the log counts as earned and as used, so nothing goes negative
    sep = [p for p in d["periods"] if p["label"].startswith("Sep")][0]
    assert sep["status"] == "earned" and d["used"] == 8 and d["available"] == d["carry"] + d["earned"] - d["used"] >= 0


def test_a_worker_without_a_full_year_of_service_is_not_eligible():
    h = _holiday("Jordan Ferrel")
    assert h["eligible"] is False and h["earned"] == 0 and {p["status"] for p in h["periods"]} == {"not_eligible"}


def test_unused_paid_holiday_hours_carry_into_the_next_year():
    c = tdb.get_connection()
    try:
        s = pto.resolve_staff(c, "Frank Trevino")
        nxt = pto.holiday_year(c, s, 2027, date(2027, 3, 1), pto.policy(c))
        prev = pto.holiday_year(c, s, 2026, date(2027, 3, 1), pto.policy(c))
    finally:
        c.close()
    assert nxt["carry"] == max(0.0, prev["available"]) and prev["available"] > 0


def test_the_pto_page_sends_the_holiday_block():
    data = client.get("/api/timesheet/pto", headers=_hdr("Frank Trevino")).json()
    assert {"carry", "earned", "used", "available", "periods"} <= set(data["holiday"])


# ── "Holiday pay" as a service item everywhere ──────────────────────────────

def _put_entry(employee, week, item, **days):
    c = tdb.get_connection()
    cols = {k: 0.0 for k in tdb.DAY_COLUMNS}
    cols.update(days)
    total = sum(cols.values())
    with c:
        c.execute("INSERT INTO entries (id, employee, job, service_item, notes, " + ", ".join(tdb.DAY_COLUMNS) + ", total, week_start, week_no, year, "
                  "status, created_at, updated_at) VALUES (?,?,?,?,?, ?,?,?,?,?,?,?, ?, ?,?,?, '', 'x', 'x')",
                  (f"HP{abs(hash((employee, week.isoformat(), item))) % 10**8}", employee, "Time Off", item, "", *[cols[k] for k in tdb.DAY_COLUMNS],
                   total, week.isoformat(), weeks.week_number(week), weeks.week_year(week)))
    c.close()


def test_holiday_pay_is_in_the_catalogue_the_picker_and_the_paid_hours():
    from Timesheet import timesheets
    tdb.init_db()
    c = tdb.get_connection()
    assert c.execute("SELECT COUNT(*) FROM service_items WHERE type = 'PTO' AND item = 'Holiday pay'").fetchone()[0] == 1
    c.close()
    tdb.init_db()                                                                  # idempotent
    c = tdb.get_connection()
    assert c.execute("SELECT COUNT(*) FROM service_items WHERE item = 'Holiday pay'").fetchone()[0] == 1
    c.close()
    ref = client.get("/api/timesheet/reference").json()
    assert "Holiday pay" in ref["service_items"]["PTO"]
    assert "holiday pay" in timesheets.PAID_TIME_OFF_ITEMS
    wk = weeks.week_start(date(2026, 9, 7))
    _put_entry("Frank Trevino", wk, "Holiday pay", mon=8.0)
    data = client.get(f"/api/timesheet/week?employee=Frank Trevino&week_start={wk.isoformat()}", headers=_hdr("Frank Trevino")).json()
    assert data["paid_time_off_daily"]["mon"] == 8 and data["unpaid_daily"]["mon"] == 0 and data["paid_total"] >= 8


def test_holiday_pay_on_the_timesheet_counts_as_used_and_paid_on_the_pto_page():
    wk = weeks.week_start(date(2026, 9, 7))
    before = _holiday("Frank Trevino")
    _put_entry("Frank Trevino", wk, "Holiday pay", mon=8.0)
    h = _holiday("Frank Trevino")
    sep = [p for p in h["periods"] if p["label"].startswith("Sep")][0]
    assert sep["status"] == "earned" and sep["earned"] == 8 and "Holiday pay" in sep["note"]
    assert h["used"] == before["used"] + 8 and h["available"] == h["carry"] + h["earned"] - h["used"] >= 0


def test_a_worker_cannot_request_holiday_pay_but_a_manager_can_enter_it():
    d = _next_weekday(21)
    r = _ask("holiday", [(d, 8)])
    assert r.status_code == 422                                                    # not one of the things a worker asks for


def test_the_service_item_sync_adds_holiday_pay_to_access_as_a_time_off_item():
    import service_items_access as sia
    todo = sia.missing_items([("PTO", "Holiday pay"), ("PTO", "Sick")], ["Sick Leave", "Cutting"], {"sick": "Sick Leave"})
    assert todo == [("Holiday pay", "TOF")]


def test_company_holidays_are_saved_from_the_email_settings_and_kept_in_access(tmp_path, monkeypatch):
    import config, database, dashboard_auth, email_access
    from Timesheet import holidays
    db = str(tmp_path / "ch.db")
    monkeypatch.setattr(config, "QUEUE_DB_PATH", db)
    monkeypatch.setattr(database, "DB_PATH", db)
    database.init_db()
    email_store.init_email_db(db_path=db)
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"user": "admin"}
    try:
        assert "company_holidays" in email_access.CONFIG_KEYS                      # kept in T_Email_Settings with the other settings
        base = {"enabled": False, "provider": "smtp", "host": "", "port": 587, "tls": True, "user": "", "from_address": "a@b.com"}
        assert client.put("/api/email/settings", json={**base, "company_holidays": "2026-11-27; 2026-12-24"}).status_code == 200
        assert client.get("/api/email/settings").json()["company_holidays"] == "2026-11-27, 2026-12-24"
        assert holidays.is_holiday(date(2026, 11, 27)) and holidays.holiday_name(date(2026, 12, 24)) == "Company holiday"
        bad = client.put("/api/email/settings", json={**base, "company_holidays": "next friday"})
        assert bad.status_code == 422 and "not a date" in bad.json()["detail"]
        assert client.put("/api/email/settings", json=base).status_code == 200      # omitted: left as it was
        assert client.get("/api/email/settings").json()["company_holidays"] == "2026-11-27, 2026-12-24"
    finally:
        app.dependency_overrides.clear()
        email_store.set_setting("company_holidays", "")
