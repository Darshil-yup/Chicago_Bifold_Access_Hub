"""
Time off can be revoked in any state (waiting, approved, declined) and edited, by the worker and by a manager.

* Worker revoke: Access keeps the days as Revoked; an approved one also comes off the timesheet and back into the balance; the managers are emailed.
* Worker edit: the edited request goes back for approval as a NEW waiting request; the old approval is revoked (its hours come off the sheet),
  a waiting one is withdrawn, a declined one stays on record; the managers get a "changed from" email.
* Manager revoke / edit: applied at once, the decision stays, the timesheet follows, the worker is told.
"""
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import timeoff_access
import timeoff_requests
import timeoff_testkit as kit
from mailer import email_store
from main import app
from Timesheet import auth, db as tdb, pto, weeks, weekstatus

client = TestClient(app)


def _weekday(n=21):
    d = date.today() + timedelta(days=n)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def _remaining(day):
    """James's PTO remaining in the year of `day`: the hours come off the year they fall in, so late in December a date three weeks out is next year's balance."""
    return pto.balances("James Dick", today=day)["pto"]["remaining"]


def _next_day(d):
    d += timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


@pytest.fixture(autouse=True)
def setup():
    backend = kit.use_tracker_backend()
    backend.emails[kit.JAMES] = "james@example.com"
    kit.add_login("James Dick", contact_id=kit.JAMES, role="employee", emp_id="TM1")
    kit.add_login("Frank Trevino", contact_id=kit.FRANK, role="employee", emp_id="TM2")
    kit.add_login("Mona Admin", role="admin", emp_id="TM3")
    kit.add_login("Sam Supervisor", role="supervisor", emp_id="TM4")
    email_store.init_email_db()
    email_store.set_setting("enabled", "1")
    email_store.set_setting("dev_redirect", "approver@example.com")
    email_store.set_setting("public_app_url", "https://hub.example.com")
    q = email_store.get_connection()
    with q:
        q.execute("DELETE FROM email_outbox")
    q.close()
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM week_status")
    c.close()
    yield
    kit.release()
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM employees WHERE emp_id LIKE 'TM%'")
        c.execute("DELETE FROM week_status")
    c.close()


ROLE = {"Mona Admin": "Admin", "Sam Supervisor": "Supervisor"}


def _hdr(name):
    return {"Authorization": "Bearer " + auth.make_token(name, ROLE.get(name, "Employee"))}


def _ask(item, days, who="James Dick", replaces=None, reason="Trip"):
    body = {"item": item, "days": [{"date": d.isoformat(), "hours": h} for d, h in days], "reason": reason}
    if replaces is not None:
        body["replaces"] = replaces
    return client.post("/api/timesheet/time-off-requests", headers=_hdr(who), json=body)


def _request(item="unpaid", days=None, state="pending", who="James Dick"):
    days = days or [(_weekday(21), 4)]
    r = _ask(item, days, who=who)
    assert r.status_code == 201, r.text
    rid = r.json()["requests"][0]["id"]
    if state in ("approved", "declined"):
        timeoff_requests.decide(rid, state, by="Sunil")
    return rid


def _logs(rid):
    return [l for l in timeoff_access.get_backend().logs if l["request_id"] == rid]


def _status(rid):
    return {l["status"] for l in _logs(rid)}


def _lines(who="James Dick"):
    c = tdb.get_connection()
    rows = c.execute("SELECT * FROM entries WHERE employee = ? AND job = 'Time Off'", (who,)).fetchall()
    c.close()
    return rows


def _mail(word):
    return sorted([r for r in email_store.get_outbox() if word in r["subject"]], key=lambda r: r["id"])


def _revoke(rid, who="James Dick", reason="Plans changed"):
    return client.post(f"/api/timesheet/time-off-requests/{rid}/revoke", headers=_hdr(who), json={"reason": reason})


def _edit(rid, item, days, who="Mona Admin", reason=""):
    return client.post(f"/api/timesheet/time-off-requests/{rid}/edit", headers=_hdr(who),
                       json={"item": item, "days": [{"date": d.isoformat(), "hours": h} for d, h in days], "reason": reason})


def _rows(who="James Dick"):
    return client.get("/api/timesheet/time-off-requests", headers=_hdr(who)).json()["rows"]


# ── revoke: any state ────────────────────────────────────────────────────────

def test_a_waiting_request_can_be_revoked_and_its_email_link_stops_working():
    rid = _request("unpaid", state="pending")
    r = _revoke(rid)
    assert r.status_code == 200 and r.json()["was"] == "pending" and r.json()["hours"] == 4
    assert _status(rid) == {"revoked"} and "revoked by James Dick: Plans changed" in _logs(rid)[0]["notes"]
    assert _rows()[0]["status"] == "revoked" and _rows()[0]["revocable"] is False and _rows()[0]["editable"] is False
    with pytest.raises(timeoff_requests.RequestError) as e:
        timeoff_requests.decide(rid, "approved", by="Sunil")                      # the emailed Approve button no longer decides it
    assert e.value.status_code == 409
    mail = _mail("Time off revoked")
    assert len(mail) == 1 and "still waiting" in mail[0]["body_html"] and "taken off their timesheet" not in mail[0]["body_html"]


def test_a_declined_request_can_be_revoked_and_nothing_changes_on_the_timesheet():
    rid = _request("unpaid", state="declined")
    assert _lines() == []
    r = _revoke(rid)
    assert r.status_code == 200 and r.json()["was"] == "declined" and _status(rid) == {"revoked"} and _lines() == []
    assert "declined time-off request" in _mail("Time off revoked")[0]["body_html"]


def test_an_approved_request_still_comes_off_the_timesheet_and_back_into_the_balance():
    day = _weekday(21)
    before = _remaining(day)
    rid = _request("pto", [(day, 6)], state="approved")
    assert len(_lines()) == 1 and _remaining(day) == pytest.approx(before - 6)
    assert _revoke(rid).status_code == 200
    assert _lines() == [] and _remaining(day) == pytest.approx(before)
    assert "taken off their timesheet" in _mail("Time off revoked")[0]["body_html"]


def test_a_revoked_request_cannot_be_revoked_again_and_an_unknown_one_is_not_found():
    rid = _request("unpaid")
    assert _revoke(rid).status_code == 200
    assert _revoke(rid).status_code == 409 and len(_mail("Time off revoked")) == 1
    assert _revoke(99999).status_code == 404


def test_a_manager_can_revoke_anyones_request_and_the_worker_is_emailed():
    email_store.set_setting("dev_redirect", "")                                    # real recipients, so the worker's copy is visible
    d = _weekday(21)
    rid = _request("unpaid", [(d, 4)], state="approved")
    assert len(_lines()) == 1
    r = _revoke(rid, who="Mona Admin", reason="Shop is busy")
    assert r.status_code == 200 and r.json()["was"] == "approved" and _status(rid) == {"revoked"} and _lines() == []
    assert "revoked by Mona Admin: Shop is busy" in _logs(rid)[0]["notes"]
    mail = _mail("Time off revoked by Mona Admin")
    assert len(mail) == 1 and "james@example.com" in mail[0]["to_recipients"]
    assert "Shop is busy" in mail[0]["body_html"] and d.isoformat() in mail[0]["body_html"]
    assert not _mail("Time off revoked: James")                                    # the managers' worker-revoke email is not sent for this


def test_someone_without_edit_others_cannot_revoke_another_workers_request():
    rid = _request("unpaid")
    assert _revoke(rid, who="Frank Trevino").status_code == 404
    assert _revoke(rid, who="Sam Supervisor").status_code == 404                  # a supervisor sees requests but does not change them
    assert _status(rid) == {"pending"}


def test_a_submitted_week_blocks_revoking_an_approved_request_until_reopened():
    d = _weekday(21)
    rid = _request("unpaid", [(d, 4)], state="approved")
    c = tdb.get_connection()
    weekstatus._save(c, "James Dick", weeks.week_start(d), status=weekstatus.SUBMITTED)
    c.close()
    for who in ("James Dick", "Mona Admin"):
        r = _revoke(rid, who=who)
        assert r.status_code == 409 and "locked" in r.json()["detail"]
    assert _status(rid) == {"approved"} and len(_lines()) == 1


# ── worker edit: back for approval ───────────────────────────────────────────

def test_editing_an_approved_request_sends_a_new_waiting_one_and_gives_the_approval_back():
    d1, d2 = _weekday(21), _weekday(28)
    old = _request("pto", [(d1, 8)], state="approved")
    before = _remaining(d1)
    assert len(_lines()) == 1
    r = _ask("pto", [(d2, 4)], replaces=old, reason="Moved a week")
    assert r.status_code == 201, r.text
    new = r.json()["requests"][0]["id"]
    assert new != old and _status(old) == {"revoked"} and _status(new) == {"pending"}
    assert _lines() == []                                                          # the approved hours are off the timesheet until the new one is approved
    assert _remaining(d1) == pytest.approx(before + 8)
    mail = _mail("Time off request edited")
    assert len(mail) == 1 and "Changed from" in mail[0]["body_html"] and f"request #{old}" in mail[0]["body_html"] and "APPROVED" in mail[0]["body_html"]
    assert d1.isoformat() in mail[0]["body_html"] and "Accept Request" in mail[0]["body_html"]
    timeoff_requests.decide(new, "approved", by="Sunil")                           # the manager approves the edited version: booked again
    assert len(_lines()) == 1 and _lines()[0]["total"] == 4
    assert not _mail("Time off revoked")                                           # the edit mail covers it: no separate revoke mail


def test_an_approved_pto_edit_may_use_the_hours_it_gives_back():
    d1, d2 = _weekday(21), _weekday(28)
    remaining = pto.balances("James Dick")["pto"]["remaining"]
    use = min(16.0, remaining)
    old = _request("pto", [(d1, use)], state="approved")
    r = _ask("pto", [(d2, use)], replaces=old)                                     # the whole balance again: possible only because the old approval is given back
    assert r.status_code == 201, r.text


def test_editing_a_declined_request_sends_a_new_one_and_keeps_the_declined_on_record():
    old = _request("unpaid", state="declined")
    r = _ask("unpaid", [(_weekday(28), 2)], replaces=old)
    assert r.status_code == 201
    new = r.json()["requests"][0]["id"]
    assert _status(old) == {"declined"} and _status(new) == {"pending"}
    assert "DECLINED" in _mail("Time off request edited")[0]["body_html"]


def test_editing_a_waiting_request_withdraws_the_old_one_as_before():
    old = _request("unpaid", state="pending")
    r = _ask("unpaid", [(_weekday(28), 2)], replaces=old)
    assert r.status_code == 201 and _logs(old) == []                               # withdrawn
    assert "still waiting" in _mail("Time off request edited")[0]["body_html"]


def test_a_revoked_request_cannot_be_edited_and_nothing_is_created():
    old = _request("unpaid")
    _revoke(old)
    n = len(timeoff_access.get_backend().logs)
    r = _ask("unpaid", [(_weekday(28), 2)], replaces=old)
    assert r.status_code == 409 and "revoked" in r.json()["detail"] and len(timeoff_access.get_backend().logs) == n


def test_a_locked_week_stops_an_approved_edit_before_anything_is_created():
    d = _weekday(21)
    old = _request("unpaid", [(d, 4)], state="approved")
    c = tdb.get_connection()
    weekstatus._save(c, "James Dick", weeks.week_start(d), status=weekstatus.SUBMITTED)
    c.close()
    n = len(timeoff_access.get_backend().logs)
    r = _ask("unpaid", [(_weekday(28), 2)], replaces=old)
    assert r.status_code == 409 and "locked" in r.json()["detail"]
    assert len(timeoff_access.get_backend().logs) == n and _status(old) == {"approved"}


def test_someone_elses_request_cannot_be_replaced_by_a_worker():
    old = _request("unpaid", state="declined")
    assert _ask("unpaid", [(_weekday(28), 2)], who="Frank Trevino", replaces=old).status_code == 404


# ── manager edit: applied at once ────────────────────────────────────────────

def test_a_manager_edit_of_an_approved_request_keeps_it_approved_and_moves_the_timesheet_hours():
    email_store.set_setting("dev_redirect", "")
    d1 = _weekday(21)
    d2, d3 = _next_day(d1), _weekday(35)
    rid = _request("unpaid", [(d1, 4), (d2, 4)], state="approved")
    assert sum(l["total"] for l in _lines()) == 8
    r = _edit(rid, "unpaid", [(d1, 6), (d3, 2)], reason="Adjusted by the office")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved" and r.json()["hours"] == 8
    st = {l["day"]: l["status"] for l in _logs(rid)}
    assert st[d1.isoformat()] == "approved" and st[d3.isoformat()] == "approved" and st[d2.isoformat()] == "revoked"       # the dropped day is kept as Revoked
    assert {l["day"]: l["hours"] for l in _logs(rid) if l["status"] == "approved"} == {d1.isoformat(): 6, d3.isoformat(): 2}
    assert sum(l["total"] for l in _lines()) == 8                                  # 6 + 2 on the timesheet, the dropped day's 4 is gone
    row = [x for x in _rows() if x["id"] == rid][0]
    assert row["status"] == "approved" and row["hours"] == 8
    mail = _mail("Time off changed by Mona Admin")
    assert len(mail) == 1 and "james@example.com" in mail[0]["to_recipients"] and "Before" in mail[0]["body_html"]
    assert "unchanged" in mail[0]["body_html"] and "approved" in mail[0]["body_html"]


def test_a_manager_edit_can_change_the_type_and_a_waiting_request_stays_waiting():
    rid = _request("unpaid", state="pending")
    r = _edit(rid, "sick", [(_weekday(21), 3)])
    assert r.status_code == 200 and r.json()["status"] == "pending" and r.json()["type"] == "Sick"
    log = _logs(rid)[0]
    assert log["type"] == "Sick" and log["hours"] == 3 and log["status"] == "pending"
    timeoff_requests.decide(rid, "approved", by="Sunil")                           # still decidable from the same email
    assert _status(rid) == {"approved"} and len(_lines()) == 1


def test_a_manager_can_edit_a_declined_request_and_it_stays_declined():
    rid = _request("unpaid", state="declined")
    assert _edit(rid, "unpaid", [(_weekday(21), 1)]).status_code == 200
    assert _status(rid) == {"declined"} and _lines() == []


def test_manager_edit_rules():
    rid = _request("unpaid", state="pending")
    ok = (_weekday(21), 2)
    assert _edit(rid, "unpaid", [ok], who="James Dick").status_code == 403         # a worker edits through a new request instead
    assert _edit(rid, "unpaid", [ok], who="Sam Supervisor").status_code == 403
    assert _edit(rid, "unpaid", [ok, ok]).status_code == 422                       # a day twice
    assert _edit(rid, "holiday", [ok]).status_code == 422                          # not a type
    sat = _weekday(21)
    while sat.weekday() != 5:
        sat += timedelta(days=1)
    assert _edit(rid, "pto", [(sat, 4)]).status_code == 422                        # PTO on a Saturday
    assert _edit(99999, "unpaid", [ok]).status_code == 404
    assert _logs(rid)[0]["hours"] == 4                                             # nothing changed
    _revoke(rid)
    assert _edit(rid, "unpaid", [ok]).status_code == 409                           # revoked is closed


def test_a_submitted_week_blocks_a_manager_edit_of_an_approved_request():
    d = _weekday(21)
    rid = _request("unpaid", [(d, 4)], state="approved")
    c = tdb.get_connection()
    weekstatus._save(c, "James Dick", weeks.week_start(d), status=weekstatus.SUBMITTED)
    c.close()
    r = _edit(rid, "unpaid", [(d, 6)])
    assert r.status_code == 409 and "locked" in r.json()["detail"] and _logs(rid)[0]["hours"] == 4


# ── what the screens are told ────────────────────────────────────────────────

def test_the_lists_say_what_can_still_be_done_to_each_request():
    d = _weekday(21)
    pending = _request("unpaid", [(d, 1)], state="pending")
    approved = _request("unpaid", [(_weekday(28), 1)], state="approved")
    declined = _request("unpaid", [(_weekday(35), 1)], state="declined")
    revoked = _request("unpaid", [(_weekday(42), 1)], state="pending")
    _revoke(revoked)
    mine = {r["id"]: r for r in _rows()}
    assert [(mine[i]["status"], mine[i]["revocable"], mine[i]["editable"]) for i in (pending, approved, declined, revoked)] == [
        ("pending", True, True), ("approved", True, True), ("declined", True, True), ("revoked", False, False)]
    allr = client.get("/api/timesheet/time-off-requests/all", headers=_hdr("Mona Admin")).json()
    assert allr["can_manage"] is True and {r["id"]: r["editable"] for r in allr["rows"]}[revoked] is False
    assert client.get("/api/timesheet/time-off-requests/all", headers=_hdr("Sam Supervisor")).json()["can_manage"] is False


def test_an_approved_request_whose_days_have_all_passed_still_offers_edit_and_revoke():
    past = date.today() - timedelta(days=3)
    rid = timeoff_access.get_backend().create_request(kit.JAMES, "unpaid", [(past.isoformat(), 4)], "old", "James Dick")
    timeoff_access.get_backend().set_request_status(rid, "approved", "Sunil", datetime.now())
    timeoff_access.sync_cache()
    row = [x for x in _rows() if x["id"] == rid][0]
    assert row["status"] == "approved" and row["revocable"] is True and row["editable"] is True


def test_the_worker_can_edit_an_approved_request_whose_days_have_passed_and_the_admin_is_emailed():
    rid = timeoff_access.get_backend().create_request(kit.JAMES, "unpaid", [((date.today() - timedelta(days=9)).isoformat(), 4)], "old", "James Dick")
    timeoff_access.get_backend().set_request_status(rid, "approved", "Sunil", datetime.now())
    timeoff_access.sync_cache()
    old_day = date.today() - timedelta(days=9)
    r = _ask("unpaid", [(old_day, 2)], replaces=rid, reason="It was two hours, not four")       # the SAME past day, corrected
    assert r.status_code == 201, r.text
    new = r.json()["requests"][0]["id"]
    assert _status(rid) == {"revoked"} and _status(new) == {"pending"}
    mail = _mail("Time off request edited")
    assert len(mail) == 1 and "Changed from" in mail[0]["body_html"] and old_day.isoformat() in mail[0]["body_html"] and "APPROVED" in mail[0]["body_html"]
    assert "Accept Request" in mail[0]["body_html"]
    # a worker cannot use an edit to ask for a day before the request began
    again = _ask("unpaid", [(old_day - timedelta(days=30), 2)], replaces=new)
    assert again.status_code == 422 and "this week or later" in again.json()["detail"]


def test_a_manager_can_revoke_and_edit_a_past_approved_request_and_the_worker_is_emailed():
    email_store.set_setting("dev_redirect", "")
    old_day = date.today() - timedelta(days=9)
    rid = timeoff_access.get_backend().create_request(kit.JAMES, "unpaid", [(old_day.isoformat(), 4)], "old", "James Dick")
    timeoff_access.get_backend().set_request_status(rid, "approved", "Sunil", datetime.now())
    timeoff_access.sync_cache()
    assert _edit(rid, "unpaid", [(old_day, 3)]).status_code == 200
    assert _status(rid) == {"approved"} and _logs(rid)[0]["hours"] == 3
    assert _mail("Time off changed by Mona Admin")
    assert _revoke(rid, who="Mona Admin").status_code == 200 and _status(rid) == {"revoked"}


def test_the_change_event_has_a_rule_and_a_preview():
    assert "time_off_changed" in {r["event"] for r in email_store.get_rules()}
    pv = client.get("/api/email/templates/time_off_changed").json()["preview"]
    assert "changed" in pv["subject"] and "Before" in pv["body_html"]


def test_the_timesheet_screens_offer_edit_and_revoke_to_workers_and_managers():
    root = Path(__file__).resolve().parents[1]
    ts = (root / "Timesheet" / "templates" / "timesheet.html").read_text(encoding="utf-8")
    for needle in ('id="rvTitle"', 'id="rvHint"', 'id="teTitle"', 'id="teHint"',
                   "if (r.editable)", "if (r.revocable)",                                   # the worker's own list: any state that can still change
                   "if (data.can_manage)", "{ manager: true }", '"/edit"',                  # the manager's list and the call that applies an edit at once
                   "openRevoke(r, again, { manager: true })", "openTimeOffEdit(r, again, { manager: true })",
                   "replaces: teState.req.id", "Days already taken stay as they are"):
        assert needle in ts, needle
    assert 'text: "Cancel request"' not in ts                                                # revoking a waiting request replaces the old cancel button
    assert (root / "deploy" / "installer" / "module-src" / "resources" / "templates" / "timesheet.html").read_text(encoding="utf-8") == ts
