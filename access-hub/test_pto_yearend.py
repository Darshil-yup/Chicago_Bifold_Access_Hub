"""Year-end: closing balance, next year's beginning balance (written to Access), January confirmation, approver reminders."""
import datetime as dt
import sys
from datetime import date

import pytest
from fastapi.testclient import TestClient

import timeoff_access
import timeoff_requests
import timeoff_testkit as kit
from mailer import email_store, reminder_scheduler
from main import app
from Timesheet import auth, db as tdb, pto

client = TestClient(app)

INSERT_ENTRY = (
    "INSERT INTO entries (id,employee,job,service_item,notes,sun,mon,tue,wed,thu,fri,sat,total,week_start,week_no,year,"
    "status,created_at,updated_at) VALUES (?,?,?,?,'',?,?,?,?,?,?,?,?,?,?,?,'','x','x')")


@pytest.fixture(autouse=True)
def access():
    kit.use_tracker_backend()
    yield
    kit.release()


def _backend():
    return timeoff_access.get_backend()


def _roll(today):
    """What the Hub does on the first refresh of a new year: write the rollover to Access, read it back."""
    assert pto.ensure_rollover(_backend(), today) > 0
    timeoff_access.sync_cache(today)


def test_the_year_end_section_projects_the_closing_and_next_beginning_balance():
    b = pto.balances("James Doyle", date(2026, 10, 13))
    assert b["year_end"]["closing_balance"] == pytest.approx(8.36, abs=0.01)
    assert b["year_end"]["next_year_beginning"] == pytest.approx(8.36, abs=0.01)
    assert b["year_end"]["next_year"] == 2027 and b["year_end"]["will_not_carry"] == 0


def test_the_rollover_is_written_to_access_not_kept_in_the_hub():
    _roll(date(2027, 1, 5))
    rows = {(x["contact_id"], x["year"]): x for x in _backend().balances}
    assert rows[(kit.JAMES, 2026)]["ending"] == pytest.approx(8.36, abs=0.01)
    assert rows[(kit.JAMES, 2027)]["beginning"] == pytest.approx(8.36, abs=0.01)
    assert rows[(kit.JAMES, 2027)]["worked_before"] == 0
    assert pto.ensure_rollover(_backend(), date(2027, 1, 6)) == 0                        # once only


def test_2027_starts_from_the_2026_ending_balance_and_counts_only_2027_time():
    _roll(date(2027, 2, 1))
    _backend().logs.append({"access_id": 900, "contact_id": kit.JAMES, "absence": "Approved", "type": "PTO", "day": "2027-01-08",
                            "hours": 10.0, "notes": "", "status": "approved", "request_id": None, "approved_by": "", "approval_date": None})
    timeoff_access.sync_cache(date(2027, 2, 1))
    c = tdb.get_connection()
    with c:
        c.execute(INSERT_ENTRY, ("b", "James Doyle", "Some Job", "Fab", 0, 8, 8, 8, 8, 0, 0, 32, "2027-01-10", 3, 2027))
    c.close()
    b = pto.balances("James Doyle", date(2027, 2, 1))
    assert b["year"] == 2027
    assert b["pto"]["carry_over"] == pytest.approx(8.36, abs=0.01)
    assert b["pto"]["hours_worked"] == 32 and b["pto"]["used"] == 10
    assert b["pto"]["yearly_entitlement"] == 40 and b["pto"]["accrued"] == pytest.approx(0.64, abs=0.01)
    assert b["pto"]["remaining"] == pytest.approx(8.36 + 0.64 - 10, abs=0.02)


def test_a_carry_forward_cap_in_the_policy_table_limits_the_beginning_balance_and_says_what_is_lost():
    _backend().policy["Carry_Forward_Cap_Hours"] = {"value": 5.0, "text": None}
    timeoff_access.sync_cache()
    b = pto.balances("James Doyle", date(2026, 10, 13))
    assert b["year_end"]["next_year_beginning"] == 5 and b["year_end"]["will_not_carry"] == pytest.approx(3.36, abs=0.01)
    _roll(date(2027, 1, 5))
    assert pto.balances("James Doyle", date(2027, 1, 5))["pto"]["carry_over"] == 5
    assert [x for x in _backend().balances if x["contact_id"] == kit.JAMES and x["year"] == 2027][0]["beginning"] == 5


def test_the_year_the_tracker_was_loaded_has_no_confirmation_banner():
    c = pto.balances("James Doyle", date(2026, 10, 13))["confirmation"]
    assert c["applies"] is False and c["open"] is False and c["overdue"] is False
    assert pto.balances("James Doyle", date(2026, 1, 5))["confirmation"]["open"] is False


def test_confirmation_is_open_only_in_january_and_only_once_and_is_written_to_access():
    _roll(date(2027, 1, 5))
    assert pto.balances("James Doyle", date(2027, 1, 5))["confirmation"]["open"] is True
    assert pto.balances("James Doyle", date(2027, 3, 1))["confirmation"]["open"] is False
    with pytest.raises(ValueError):
        pto.confirm_balance("James Doyle", date(2027, 3, 1))
    done = pto.confirm_balance("James Doyle", date(2027, 1, 6))
    assert done["confirmed_at"] and done["open"] is False
    row = [x for x in _backend().balances if x["contact_id"] == kit.JAMES and x["year"] == 2027][0]
    assert row["confirmed_date"] and row["beginning"] == pytest.approx(8.36, abs=0.01)
    with pytest.raises(ValueError):
        pto.confirm_balance("James Doyle", date(2027, 1, 7))
    assert pto.balances("James Doyle", date(2027, 1, 8))["confirmation"]["confirmed_balance"] == pytest.approx(8.36, abs=0.01)
    assert pto.balances("Joan", date(2027, 1, 20))["confirmation"]["overdue"] is True


def test_confirming_needs_access():
    _roll(date(2027, 1, 5))
    timeoff_access.set_backend(None)
    import config
    old = config.ACCESS_DB_PATH
    config.ACCESS_DB_PATH = ""
    try:
        with pytest.raises(ValueError):
            pto.confirm_balance("James Doyle", date(2027, 1, 6))
    finally:
        config.ACCESS_DB_PATH = old


def test_worker_endpoint_confirmation_needs_sign_in_and_the_january_window():
    kit.add_login("James Doyle", contact_id=kit.JAMES)
    h = {"Authorization": "Bearer " + auth.make_token("James Doyle", "employee")}
    today = date.today()
    expect = 200 if (today.month == 1 and today.day <= 15) else 422
    assert client.post("/api/timesheet/pto/confirm", headers=h).status_code == expect
    assert client.post("/api/timesheet/pto/confirm").status_code == 401


# ── approvers are reminded once a day about requests nobody has decided ──

def _pending(created: str, hours=4):
    rid = _backend().create_request(kit.JAMES, "pto", [("2026-10-20", hours)], "Dentist", "James Doyle")
    for l in _backend().logs:
        if l["request_id"] == rid:
            l["created_at"] = created
    timeoff_access.sync_cache()
    return rid


@pytest.fixture
def mail(monkeypatch):
    email_store.init_email_db()
    email_store.set_setting("enabled", "1")
    email_store.set_setting("dev_redirect", "approver@example.com")
    q = email_store.get_connection()
    with q:
        q.execute("DELETE FROM email_outbox")
    q.close()
    monkeypatch.setattr(sys.modules["mailer.notify"], "email_base_url", lambda: "https://hub.example.com")


def _outbox():
    return [r for r in email_store.get_outbox() if "waiting for a decision" in r["subject"]]


def test_a_request_waiting_over_a_day_triggers_one_digest_with_approve_links(mail):
    now = dt.datetime(2026, 10, 20, 9, 0)
    _pending("2026-10-18T07:00:00")
    assert reminder_scheduler.remind_pending_time_off(now) == 1
    row = _outbox()[0]
    assert "James" in row["body_html"] and "4.00 h" in row["body_html"] and "action=approve" in row["body_html"]
    assert reminder_scheduler.remind_pending_time_off(now + dt.timedelta(hours=3)) == 0
    assert len(_outbox()) == 1
    assert reminder_scheduler.remind_pending_time_off(now + dt.timedelta(days=1)) == 1


def test_a_fresh_request_is_not_nagged_about(mail):
    _pending("2026-10-20T08:30:00")
    assert reminder_scheduler.remind_pending_time_off(dt.datetime(2026, 10, 20, 9, 0)) == 0
    assert not _outbox()


def test_a_decided_request_is_no_longer_reminded(mail):
    rid = _pending("2026-10-18T07:00:00")
    timeoff_requests.decide(rid, "declined")
    assert reminder_scheduler.remind_pending_time_off(dt.datetime(2026, 10, 20, 9, 0)) == 0


# ── the real Access layer is only used when it is configured ──

def test_the_access_layer_is_not_used_without_a_database_or_write_through(monkeypatch):
    import config
    timeoff_access.set_backend(None)
    monkeypatch.setattr(config, "ACCESS_DB_PATH", "")
    assert timeoff_access.get_backend() is None
    monkeypatch.setattr(config, "ACCESS_DB_PATH", "x.accdb")
    monkeypatch.setattr(config, "TS_WRITE_THROUGH", False)
    assert timeoff_access.get_backend(for_write=True) is None
    assert timeoff_access.get_backend() is not None
