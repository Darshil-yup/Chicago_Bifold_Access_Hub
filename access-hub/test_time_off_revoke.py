"""
A worker revokes approved time off that has not been taken: Access keeps the days as Revoked, the hours come off the timesheet and back
into the balance, a locked (submitted) week blocks it, and the managers are emailed.
"""
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import timeoff_access
import timeoff_requests
import timeoff_testkit as kit
from mailer import email_store
from main import app
from Timesheet import auth, db as tdb, pto, weeks, weekstatus

client = TestClient(app)


def _next_weekday(n=14):
    d = date.today() + timedelta(days=n)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


@pytest.fixture(autouse=True)
def setup():
    kit.use_tracker_backend()
    kit.add_login("James Dick", contact_id=kit.JAMES, role="employee", emp_id="RV1")
    kit.add_login("Frank Trevino", contact_id=kit.FRANK, role="employee", emp_id="RV2")
    kit.add_login("Sam Supervisor", role="supervisor", emp_id="RV3")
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
        c.execute("DELETE FROM employees WHERE emp_id LIKE 'RV%'")
        c.execute("DELETE FROM week_status")
    c.close()


def _hdr(name):
    return {"Authorization": "Bearer " + auth.make_token(name, "employee")}


def _approved(item="unpaid", days=None, who="James Dick"):
    days = days or [(_next_weekday(21), 4)]
    r = client.post("/api/timesheet/time-off-requests", headers=_hdr(who),
                    json={"item": item, "days": [{"date": d.isoformat(), "hours": h} for d, h in days], "reason": "Trip"})
    assert r.status_code == 201, r.text
    rid = r.json()["requests"][0]["id"]
    timeoff_requests.decide(rid, "approved", by="Sunil")
    return rid


def _revoke(rid, who="James Dick", reason="Plans changed"):
    return client.post(f"/api/timesheet/time-off-requests/{rid}/revoke", headers=_hdr(who), json={"reason": reason})


def _logs(rid):
    return [l for l in timeoff_access.get_backend().logs if l["request_id"] == rid]


def _lines(who="James Dick"):
    c = tdb.get_connection()
    rows = c.execute("SELECT * FROM entries WHERE employee = ? AND job = 'Time Off'", (who,)).fetchall()
    c.close()
    return rows


def _mails():
    return [r for r in email_store.get_outbox() if "Time off revoked" in r["subject"]]


def test_revoking_keeps_the_record_in_access_clears_the_timesheet_and_tells_the_admin():
    d = _next_weekday(21)
    rid = _approved("unpaid", [(d, 4)])
    assert len(_lines()) == 1 and _lines()[0]["total"] == 4                      # the approval booked it
    rows = client.get("/api/timesheet/time-off-requests", headers=_hdr("James Dick")).json()["rows"]
    assert rows[0]["status"] == "approved" and rows[0]["revocable"] is True
    r = _revoke(rid)
    assert r.status_code == 200 and r.json()["hours"] == 4 and r.json()["revoked_days"] == [d.isoformat()]
    assert {l["status"] for l in _logs(rid)} == {"revoked"} and "revoked by James Dick: Plans changed" in _logs(rid)[0]["notes"]   # kept for the record
    assert _lines() == []                                                         # the hours are off the timesheet
    after = client.get("/api/timesheet/time-off-requests", headers=_hdr("James Dick")).json()["rows"][0]
    assert after["status"] == "revoked" and after["revocable"] is False
    mail = _mails()
    assert len(mail) == 1 and "James Dick" in mail[0]["subject"] and "Plans changed" in mail[0]["body_html"]
    assert d.isoformat() in mail[0]["body_html"] and "approved by Sunil" in mail[0]["body_html"] and "Nothing needs approving" in mail[0]["body_html"]


def test_a_revoked_request_says_who_revoked_it_not_who_approved_it():
    rid = _approved()                                   # approved by "Sunil"
    assert _revoke(rid).status_code == 200              # revoked by James Dick himself
    mine = [r for r in client.get("/api/timesheet/time-off-requests", headers=_hdr("James Dick")).json()["rows"] if r["id"] == rid][0]
    assert mine["status"] == "revoked" and mine["note"] == "revoked by James Dick"
    import pto_routes                                   # the manager's PTO tab shows the same request
    shown = [r for r in pto_routes.pto_for_worker("James Dick")["requests"] if r["id"] == rid][0]
    assert shown["note"] == "revoked by James Dick"


def test_revoked_pto_goes_back_into_the_balance():
    d = _next_weekday(21)
    remaining = lambda: pto.balances("James Dick", today=d)["pto"]["remaining"]    # the year the day falls in (late December: next year)
    before = remaining()
    rid = _approved("pto", [(d, 6)])
    assert remaining() == pytest.approx(before - 6)
    assert _revoke(rid).status_code == 200
    assert remaining() == pytest.approx(before)
    assert _mails()[0]["body_html"].count("PTO available now") == 1


def test_an_approved_request_gives_back_every_day_past_ones_too():
    d1 = _next_weekday(14)
    d2 = d1 + timedelta(days=7)
    rid = _approved("unpaid", [(d1, 3), (d2, 5)])
    res = timeoff_requests.revoke(rid, "James Dick", "Cancelled both", today=d1 + timedelta(days=1))     # d1 has already passed
    assert res["revoked_days"] == [d1.isoformat(), d2.isoformat()] and res["hours"] == 8
    assert {l["status"] for l in _logs(rid)} == {"revoked"} and _lines() == []                         # both weeks come off the timesheet
    row = client.get("/api/timesheet/time-off-requests", headers=_hdr("James Dick")).json()["rows"][0]
    assert row["status"] == "revoked" and row["revocable"] is False and row["editable"] is False


def test_a_request_whose_days_have_all_passed_can_still_be_revoked():
    d = _next_weekday(14)
    rid = _approved("unpaid", [(d, 4)])
    row = client.get("/api/timesheet/time-off-requests", headers=_hdr("James Dick")).json()["rows"][0]
    assert row["revocable"] is True and row["editable"] is True
    res = timeoff_requests.revoke(rid, "James Dick", today=d + timedelta(days=1))
    assert res["hours"] == 4 and {l["status"] for l in _logs(rid)} == {"revoked"} and _lines() == []
    assert len(_mails()) == 1                                                       # the managers are emailed all the same


def test_only_the_owner_of_an_approved_request_can_revoke_it():
    d = _next_weekday(21)
    rid = _approved("unpaid", [(d, 4)])
    assert _revoke(rid, who="Frank Trevino").status_code == 404                    # someone else's
    assert _revoke(rid, who="Sam Supervisor").status_code == 404                   # a supervisor sees requests but does not revoke for others
    assert _revoke(99999).status_code == 404
    assert _revoke(rid).status_code == 200
    again = _revoke(rid)
    assert again.status_code == 409                                                # already revoked
    assert not _mails()[1:]                                                        # one email only


def test_a_submitted_week_blocks_the_revoke_until_a_manager_reopens_it():
    d = _next_weekday(21)
    rid = _approved("unpaid", [(d, 4)])
    c = tdb.get_connection()
    weekstatus._save(c, "James Dick", weeks.week_start(d), status=weekstatus.SUBMITTED)
    c.close()
    r = _revoke(rid)
    assert r.status_code == 409 and "locked" in r.json()["detail"] and "reopen" in r.json()["detail"].lower()
    assert {l["status"] for l in _logs(rid)} == {"approved"} and len(_lines()) == 1 and not _mails()
    c = tdb.get_connection()
    weekstatus.unlock(c, "James Dick", weeks.week_start(d), "Sunil")
    c.close()
    assert _revoke(rid).status_code == 200


def test_the_supervisor_list_shows_revoked_requests_and_filters_on_them():
    d = _next_weekday(21)
    a = _approved("unpaid", [(d, 4)])
    b = _approved("unpaid", [(d + timedelta(days=7), 2)], who="Frank Trevino")
    _revoke(a)
    rows = client.get("/api/timesheet/time-off-requests/all?status=revoked", headers=_hdr("Sam Supervisor")).json()["rows"]
    assert [(r["employee"], r["status"]) for r in rows] == [("James Dick", "revoked")]
    assert client.get("/api/timesheet/time-off-requests/all?status=approved", headers=_hdr("Sam Supervisor")).json()["rows"][0]["employee"] == "Frank Trevino"


def test_a_revoked_request_does_not_show_on_the_workers_grid_and_the_alert_rule_exists():
    d = _next_weekday(21)
    rid = _approved("unpaid", [(d, 4)])
    _revoke(rid)
    grid = client.get(f"/api/timesheet/week?employee=James Dick&week_start={weeks.week_start(d).isoformat()}", headers=_hdr("James Dick")).json()
    assert grid["time_off_requests"] == []
    assert "time_off_revoked" in {r["event"] for r in email_store.get_rules()}
