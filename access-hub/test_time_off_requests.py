"""
Time-off requests live in Access (T_Timeoff_logs). A worker asks from the timesheet grid, the approvers get an
Approve/Decline email, and the decision is written back to Access; approving also books the hours on the sheet.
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


def _this_week(offset=1):
    """A day in the current week (Monday by default): sick leave and authorized absence cannot be planned for a later week."""
    return weeks.week_start(date.today()) + timedelta(days=offset)


@pytest.fixture(autouse=True)
def setup():
    kit.use_tracker_backend()
    kit.add_login("James Dick", contact_id=kit.JAMES)
    kit.add_login("Frank Trevino", contact_id=kit.FRANK)
    kit.add_login("Jordon", contact_id=kit.JORDAN)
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


def _hdr(name="James Dick"):
    return {"Authorization": "Bearer " + auth.make_token(name, "employee")}


def _ask(item, days, reason="Family trip", who="James Dick"):
    return client.post("/api/timesheet/time-off-requests", headers=_hdr(who),
                       json={"item": item, "days": [{"date": d.isoformat(), "hours": h} for d, h in days], "reason": reason})


def _outbox():
    rows = [r for r in email_store.get_outbox() if "Time off request" in r["subject"]]
    return sorted(rows, key=lambda r: r["id"], reverse=True)


def _logs():
    return timeoff_access.get_backend().logs


def test_a_request_is_written_to_access_as_pending_and_the_approvers_are_emailed():
    d = _next_weekday()
    r = _ask("pto", [(d, 6)])
    assert r.status_code == 201 and r.json()["requested_hours"] == 6
    rid = r.json()["requests"][0]["id"]
    rows = [l for l in _logs() if l["request_id"] == rid]
    assert len(rows) == 1 and rows[0]["status"] == "pending" and rows[0]["contact_id"] == kit.JAMES
    assert rows[0]["type"] == "PTO" and rows[0]["hours"] == 6 and rows[0]["day"] == d.isoformat() and rows[0]["requested_by"] == "James Dick"
    c = tdb.get_connection()
    assert c.execute("SELECT COUNT(*) FROM change_requests").fetchone()[0] == 0          # nothing is kept in the Hub's own tables
    c.close()
    mail = _outbox()[0]
    assert "notifications/time-off?id=%d&action=approve" % rid in mail["body_html"]
    assert "notifications/time-off?id=%d&action=decline" % rid in mail["body_html"]
    assert "8.36" in mail["body_html"] and "PTO available now" in mail["body_html"]


def test_a_request_for_several_days_is_one_request_with_a_row_per_day():
    mon = _next_weekday(20)
    mon -= timedelta(days=mon.weekday())
    r = _ask("unpaid", [(mon + timedelta(days=4), 8), (mon + timedelta(days=7), 8)])
    assert r.status_code == 201
    rid = r.json()["requests"][0]["id"]
    assert {l["request_id"] for l in _logs() if l["status"] == "pending"} == {rid}
    assert len([l for l in _logs() if l["request_id"] == rid]) == 2 and len(_outbox()) == 1


def test_pto_beyond_the_balance_is_refused_and_nothing_is_written():
    d = _next_weekday()
    days = [(d + timedelta(days=i), 8) for i in range(0, 4) if (d + timedelta(days=i)).weekday() < 5]
    r = _ask("pto", days)
    assert r.status_code == 422 and "only 8.36 h" in r.json()["detail"]
    assert not [l for l in _logs() if l["request_id"]] and not _outbox()


def test_hours_already_waiting_reserve_the_balance():
    assert _ask("pto", [(_next_weekday(), 8)]).status_code == 201                  # 8.36 -> 0.36 left
    r = _ask("pto", [(_next_weekday(30), 4)])
    assert r.status_code == 422 and "already waiting" in r.json()["detail"]
    assert _ask("unpaid", [(_next_weekday(30), 4)]).status_code == 201             # other types are not limited by PTO


def test_pto_for_someone_not_eligible_or_not_in_access_is_refused():
    d = _next_weekday()
    r = _ask("pto", [(d, 4)], who="Jordon")                                          # hired May 2026
    assert r.status_code == 422 and "not yet eligible" in r.json()["detail"]
    kit.add_login("Nobody Tracked")
    assert _ask("pto", [(d, 4)], who="Nobody Tracked").status_code == 422


def test_rules():
    d = _next_weekday()
    assert _ask("holiday", [(d, 8)]).status_code == 422                              # unknown type
    assert _ask("pto", [(date.today() - timedelta(days=14), 8)]).status_code == 422  # an earlier week
    sat = d + timedelta(days=(5 - d.weekday()) % 7 or 7)
    assert _ask("pto", [(sat, 8)]).status_code == 422                                # weekend PTO
    assert _ask("sick", [(_this_week(6), 8)]).status_code == 201                               # sick may fall on a weekend
    assert _ask("pto", [(d, 8), (d, 4)]).status_code == 422                          # same day twice
    assert _ask("pto", [(d, 0)]).status_code == 422
    assert client.post("/api/timesheet/time-off-requests", json={"item": "pto", "days": []}).status_code in (401, 422)


def test_short_notice_is_flagged_not_blocked():
    r = _ask("pto", [(date.today(), 4)]) if date.today().weekday() < 5 else _ask("sick", [(date.today(), 4)])
    assert r.status_code == 201 and any("48 hours" in w for w in r.json()["warnings"]) == (date.today().weekday() < 5)


def test_a_request_may_cover_a_day_earlier_this_week():
    assert _ask("sick", [(weeks.week_start(date.today()), 8)]).status_code == 201


def test_without_access_nothing_can_be_requested():
    timeoff_access.set_backend(None)
    import config
    old = config.ACCESS_DB_PATH
    config.ACCESS_DB_PATH = ""
    try:
        assert _ask("unpaid", [(_next_weekday(), 4)]).status_code == 503
    finally:
        config.ACCESS_DB_PATH = old


# ── deciding ────────────────────────────────────────────────────────────────

def _request(item="pto", hours=6, d=None):
    return _ask(item, [(d or (_this_week() if item in ("sick", "auth") else _next_weekday()), hours)]).json()["requests"][0]["id"]


def test_approving_writes_status_date_and_approver_to_access_and_books_the_hours():
    day = _next_weekday()                              # may fall in next year (late December): read the balance of the year the request is in
    rid = _request("pto", 6, day)
    before = pto.balances("James Dick", today=day)["pto"]["used"]
    res = timeoff_requests.decide(rid, "approved", by="Sunil")
    assert res["status"] == "approved" and res["approved_by"] == "Sunil"
    rows = [l for l in _logs() if l["request_id"] == rid]
    assert all(l["status"] == "approved" and l["approved_by"] == "Sunil" and l["approval_date"] and l["absence"] == "Partial Day" for l in rows)
    c = tdb.get_connection()
    e = c.execute("SELECT * FROM entries WHERE employee='James Dick'").fetchone(); c.close()
    assert e["job"] == "Time Off" and e["service_item"] == "P.T.O." and e["total"] == 6
    assert pto.balances("James Dick", today=day)["pto"]["used"] == pytest.approx(before + 6)


def test_the_approver_name_comes_from_the_policy_table_in_access():
    timeoff_access.get_backend().policy["Approver_Name"] = {"value": None, "text": "Sunil Singnapure"}
    timeoff_access.sync_cache()
    rid = _request("sick", 2)
    assert timeoff_requests.decide(rid, "approved")["approved_by"] == "Sunil Singnapure"
    assert timeoff_requests.decide(_request("sick", 1), "declined")["approved_by"] == "Sunil Singnapure"


def test_a_full_day_is_recorded_as_approved_not_partial():
    rid = _request("sick", 8)
    timeoff_requests.decide(rid, "approved", by="Sunil")
    assert [l["absence"] for l in _logs() if l["request_id"] == rid] == ["Approved"]


def test_a_second_approval_in_the_same_week_adds_to_the_existing_line():
    mon = _next_weekday(21)
    mon -= timedelta(days=mon.weekday())
    a = _ask("pto", [(mon + timedelta(days=1), 4)]).json()["requests"][0]["id"]
    b = _ask("pto", [(mon + timedelta(days=2), 2)]).json()["requests"][0]["id"]
    timeoff_requests.decide(a, "approved"); timeoff_requests.decide(b, "approved")
    c = tdb.get_connection()
    rows = c.execute("SELECT * FROM entries WHERE employee='James Dick'").fetchall(); c.close()
    assert len(rows) == 1 and rows[0]["total"] == 6          # one line, not a flagged duplicate


def test_declining_books_nothing_and_does_not_count():
    rid = _request("sick", 8)
    before = pto.balances("James Dick")["sick"]["used"]
    timeoff_requests.decide(rid, "declined", by="Sunil")
    assert [l["status"] for l in _logs() if l["request_id"] == rid] == ["declined"]
    c = tdb.get_connection()
    assert c.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0; c.close()
    assert pto.balances("James Dick")["sick"]["used"] == before


def test_a_request_can_only_be_decided_once():
    rid = _request("sick", 2)
    timeoff_requests.decide(rid, "approved")
    with pytest.raises(timeoff_requests.RequestError) as e:
        timeoff_requests.decide(rid, "declined")
    assert e.value.status_code == 409
    with pytest.raises(timeoff_requests.RequestError) as e:
        timeoff_requests.decide(99999, "approved")
    assert e.value.status_code == 410 and "expired" in str(e.value)


def test_deciding_needs_access():
    rid = _request("sick", 2)
    timeoff_access.set_backend(None)
    import config
    old = config.ACCESS_DB_PATH
    config.ACCESS_DB_PATH = ""
    try:
        with pytest.raises(timeoff_requests.RequestError) as e:
            timeoff_requests.decide(rid, "approved")
        assert e.value.status_code == 503
    finally:
        config.ACCESS_DB_PATH = old


# ── the emailed page ────────────────────────────────────────────────────────

def _page(rid, action="approve"):
    return client.get(f"/notifications/time-off?id={rid}&action={action}&token={generate_action_token(rid, purpose='time-off')}")


def test_approval_page_shows_every_field_with_readable_colours():
    d = _next_weekday()
    rid = _ask("pto", [(d, 6)], reason="Family trip").json()["requests"][0]["id"]
    page = _page(rid).text
    for needle in ("Time Off Request", "James Dick", "Type of time off", "P.T.O.", "Hours requested", "6.00 h", "PTO available",
                   "8.36 h", "Sick leave left", "Family trip", f"{d.strftime('%A')}, {d.strftime('%b')} {d.day}"):
        assert needle in page, needle
    assert "color:#0f172a" not in page.split("Proposed")[1]          # no dark-on-dark
    assert "/api/notifications/time-off" in page                     # the buttons post to the time-off endpoint


def test_the_emailed_link_decides_the_request_in_access():
    rid = _request("sick", 4)
    tok = generate_action_token(rid, purpose="time-off")
    r = client.post("/api/notifications/time-off", json={"id": rid, "action": "approve", "token": tok})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert [l["status"] for l in _logs() if l["request_id"] == rid] == ["approved"]
    assert _page(rid).text.count("Already Approved") >= 1


def test_a_link_for_another_purpose_or_request_is_refused(monkeypatch):
    import config
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "x-secret")      # without a dashboard login the token is the only way in
    rid, other = _request("sick", 2), _request("sick", 3)
    for tok in (generate_action_token(rid), generate_action_token(other, purpose="time-off"), "junk"):
        r = client.post("/api/notifications/time-off", json={"id": rid, "action": "approve", "token": tok})
        assert r.status_code == 401
    assert "Access Denied" in client.get(f"/notifications/time-off?id={rid}&action=approve&token=junk").text


def test_over_balance_warning_is_on_the_approval_page():
    rid = _request("pto", 8)
    for b in timeoff_access.get_backend().balances:
        if b["contact_id"] == kit.JAMES:
            b["beginning"] = 0.0
    timeoff_access.sync_cache()
    page = _page(rid).text
    assert "Warning" in page and "More than the" in page


def test_the_dashboard_lists_waiting_requests_and_decides_them(monkeypatch):
    import dashboard_auth
    monkeypatch.setattr(dashboard_auth, "auth_state", lambda request: {"allowed": True, "unprotected": False})
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"allowed": True}
    try:
        rid = _request("sick", 3)
        waiting = client.get("/api/dashboard/pto").json()["waiting"]
        assert waiting and waiting[0]["id"] == rid and waiting[0]["employee"] == "James Dick" and waiting[0]["hours"] == 3
        assert client.post(f"/api/dashboard/pto/requests/{rid}/decline", json={}).json()["status"] == "declined"
        assert client.get("/api/dashboard/pto").json()["waiting"] == []
        assert client.post(f"/api/dashboard/pto/requests/{rid}/approve", json={}).status_code == 409
    finally:
        app.dependency_overrides.pop(dashboard_auth.require_dashboard, None)


# ── what the worker's grid shows, and when it clears ────────────────────────

def _grid(d, who="James Dick"):
    return client.get(f"/api/timesheet/week?employee={who}&week_start={weeks.week_start(d).isoformat()}",
                      headers=_hdr(who)).json()["time_off_requests"]


def _login():
    c = tdb.get_connection()
    with c:
        c.execute("UPDATE employees SET pin_hash = ? WHERE name = 'James Dick'", (auth.hash_secret("4321"),))
    c.close()
    assert client.post("/api/timesheet/auth/login", json={"name": "James Dick", "pin": "4321"}).status_code == 200


def test_pending_request_shows_on_the_grid_without_counting():
    d = _next_weekday()
    _ask("pto", [(d, 6)])
    g = _grid(d)
    assert len(g) == 1 and g[0]["status"] == "pending" and g[0]["total"] == 6 and g[0]["service_item"] == "P.T.O."
    w = client.get(f"/api/timesheet/week?employee=James Dick&week_start={weeks.week_start(d).isoformat()}", headers=_hdr()).json()
    assert w["paid_total"] == 0 and w["logged_total"] == 0            # not paid until approved
    assert _grid(d, who="Frank Trevino") == []


def test_approved_stays_until_the_next_sign_in_then_goes():
    d = _next_weekday()
    rid = _ask("pto", [(d, 6)]).json()["requests"][0]["id"]
    timeoff_requests.decide(rid, "approved")
    assert _grid(d)[0]["status"] == "approved"                        # first view: shown (green)
    assert _grid(d)[0]["status"] == "approved"                        # still there on a reload in the same session
    _login()
    assert _grid(d) == []


def test_declined_is_struck_through_until_the_next_sign_in():
    d = _next_weekday()
    rid = _ask("unpaid", [(d, 8)]).json()["requests"][0]["id"]
    timeoff_requests.decide(rid, "declined")
    assert _grid(d)[0]["status"] == "declined"
    _login()
    assert _grid(d) == []


def test_a_decision_made_while_signed_out_is_still_shown_once():
    d = _next_weekday()
    rid = _ask("pto", [(d, 4)]).json()["requests"][0]["id"]
    timeoff_requests.decide(rid, "approved")
    _login()                                                          # signs in BEFORE seeing it: must not clear it
    assert _grid(d)[0]["status"] == "approved"
    _login()
    assert _grid(d) == []


def test_a_refresh_from_access_does_not_bring_cleared_decisions_back():
    d = _next_weekday()
    rid = _ask("unpaid", [(d, 8)]).json()["requests"][0]["id"]
    timeoff_requests.decide(rid, "declined")
    _grid(d); _login()
    timeoff_access.sync_cache()
    assert _grid(d) == []


def test_pending_never_clears_on_sign_in():
    d = _next_weekday()
    _ask("pto", [(d, 4)])
    _login(); _login()
    assert _grid(d)[0]["status"] == "pending"


def test_worker_sees_own_requests_from_access():
    d = _next_weekday()
    _ask("pto", [(d, 4)])
    rows = client.get("/api/timesheet/time-off-requests", headers=_hdr()).json()["rows"]
    assert rows and rows[0]["status"] == "pending" and rows[0]["type"] == "P.T.O." and rows[0]["hours"] == 4
    assert client.get("/api/timesheet/time-off-requests", headers=_hdr("Frank Trevino")).json()["rows"] == []


# ── time off comes only through a request, never by typing it into the saved grid ──

def _put(rows, who="James Dick", week=None):
    week = week or weeks.week_start(date.today())
    return client.put("/api/timesheet/week", headers=_hdr(who),
                      json={"employee": who, "week_start": week.isoformat(), "rows": rows})


def _row(item, **days):
    return {"id": "", "job": "Time Off", "service_item": item, "notes": "", **days}


def test_saving_the_grid_cannot_add_time_off():
    r = _put([_row("P.T.O.", mon=8)])
    assert r.status_code == 422 and "requested" in r.json()["detail"]["message"]
    c = tdb.get_connection()
    assert c.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0; c.close()


# ── a week that has not started: only PTO or Unpaid ─────────────────────────

def test_a_future_week_accepts_only_pto_and_unpaid():
    d = _next_weekday(21)
    assert _ask("sick", [(d, 4)]).status_code == 422
    r = _ask("auth", [(d, 4)])
    assert r.status_code == 422 and "PTO or Unpaid" in r.json()["detail"]
    assert not _logs() or not [l for l in _logs() if l["request_id"]]
    assert _ask("unpaid", [(d, 4)]).status_code == 201
    assert _ask("pto", [(_next_weekday(35), 4)]).status_code == 201


def test_this_week_still_takes_sick_leave_and_authorized_absence():
    assert _ask("sick", [(_this_week(), 4)]).status_code == 201
    assert _ask("auth", [(_this_week(2), 4)]).status_code == 201


def test_a_future_sheet_explains_why_it_is_not_editable_for_every_role():
    from Timesheet import weekstatus
    c = tdb.get_connection()
    try:
        ok, why = weekstatus.can_edit(c, "James Dick", weeks.week_start(date.today()) + timedelta(days=14))
        assert ok is False and "not started" in why and "Past weeks" not in why
        ok, why = weekstatus.can_edit(c, "James Dick", weeks.week_start(date.today()) - timedelta(days=14))
        assert "Past weeks" in why
    finally:
        c.close()
