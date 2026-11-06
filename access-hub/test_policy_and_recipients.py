"""
(1) Sick leave colours and the clock buttons.
(2) A customer can have several email addresses in the one field: each gets the quote follow-ups, none on Do Not Contact is emailed.
"""
import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import dashboard_auth
import timeoff_access
import timeoff_testkit as kit
from mailer import email_store, reminder_scheduler, reminder_store, security
from main import app
from Timesheet import auth, db as tdb, pto

client = TestClient(app)


# ── sick leave colours ──────────────────────────────────────────────────────

def test_sick_leave_is_red_under_5_yellow_to_12_and_green_from_12():
    root = Path(__file__).resolve().parent.parent
    ts = (root / "Timesheet" / "templates" / "timesheet.html").read_text(encoding="utf-8")
    dash = (root / "access-hub" / "templates" / "dashboard.html").read_text(encoding="utf-8")
    assert '+n < 5 ? "bad" : +n < 12 ? "warn" : "good"' in ts and "sickTone(data.sick.remaining)" in ts
    assert 'n < 5 ? "bad" : n < 12 ? "warn" : "good"' in dash and "sickTone(data.sick.remaining)" in dash
    assert ".pto-tile .v.warn" in ts and ".pto-tile .v.warn" in dash


def test_the_clock_window_buttons_are_green_and_red_like_the_login_page():
    root = Path(__file__).resolve().parent.parent
    ts = (root / "Timesheet" / "templates" / "timesheet.html").read_text(encoding="utf-8")
    login = (root / "access-hub" / "templates" / "unified_login.html").read_text(encoding="utf-8")
    assert "#btnClockModalIn.primary" in ts and "#btnClockModalOut.primary" in ts
    assert "#0B7A4B" in ts and "#0B7A4B" in login and "#BF161B" in ts          # one green, one red, everywhere


# ── several addresses for one customer ──────────────────────────────────────

@pytest.fixture
def db(tmp_path: Path):
    p = str(tmp_path / "multi.db")
    reminder_store.init_reminder_db(db_path=p)
    return p


def test_addresses_are_cleaned_deduplicated_and_joined():
    assert security.normalize_recipients("Buyer@Acme.com; owner@acme.com,, buyer@acme.com, not-an-email") == "buyer@acme.com, owner@acme.com"
    assert security.normalize_recipients("nothing here") == "" and security.normalize_recipients("") == ""


def test_do_not_contact_leaves_out_only_the_blocked_address(db):
    reminder_store.add_do_not_contact("owner@acme.com", reason="asked", db_path=db)
    assert reminder_store.allowed_recipients("buyer@acme.com, owner@acme.com", db_path=db) == ["buyer@acme.com"]
    assert reminder_store.is_do_not_contact("buyer@acme.com, owner@acme.com", db_path=db) is False       # someone can still be emailed
    assert reminder_store.is_do_not_contact("owner@acme.com", db_path=db) is True
    reminder_store.add_do_not_contact("buyer@acme.com", reason="asked", db_path=db)
    assert reminder_store.is_do_not_contact("buyer@acme.com; owner@acme.com", db_path=db) is True         # everyone blocked
    assert reminder_store.allowed_recipients("a@x.com", customer_id=7, db_path=db) == ["a@x.com"]
    reminder_store.add_do_not_contact("whole@customer.com", customer_id=7, reason="whole customer", db_path=db)
    assert reminder_store.allowed_recipients("a@x.com, b@x.com", customer_id=7, db_path=db) == []


def test_a_follow_up_series_keeps_all_the_addresses(db):
    series = reminder_store.save_followup_series(
        inquiry_id=301, db_path=db,
        data={"inquiry_number": "2026-1101-01", "customer_id": 11, "customer_name": "Acme", "recipient_email": "Buyer@Acme.com; owner@acme.com",
              "frequency": "weekly", "max_count": 3, "first_due": datetime.datetime(2026, 11, 1, 10, tzinfo=datetime.timezone.utc)})
    assert series["recipient_email"] == "buyer@acme.com, owner@acme.com"
    with pytest.raises(ValueError):
        reminder_store.save_followup_series(inquiry_id=302, db_path=db, data={"inquiry_number": "x", "recipient_email": "no address at all"})


def test_every_address_gets_the_reminder_and_a_blocked_one_does_not(tmp_path, monkeypatch):
    import mirror.store
    from mirror.store import MirrorStore
    from mailer.fake_provider import FakeEmailProvider
    from mailer.sender import set_test_provider
    db_path = str(tmp_path / "sched.db")
    reminder_store.init_reminder_db(db_path=db_path)
    email_store.set_setting("enabled", "1", db_path=db_path)
    m = MirrorStore(f"sqlite:///{(tmp_path / 'mirror.db').as_posix()}")
    monkeypatch.setattr(mirror.store, "_singleton", m)
    m.replace_inquiries([{"inquiry_id": 401, "inquiry_number": "2026-1102-01", "customer_id": 901, "customer_name": "Metro Glass",
                          "customer_company": "Metro Glass LLC", "customer_email": "purchasing@metroglass.com, boss@metroglass.com, optout@metroglass.com",
                          "customer_phone": "", "job_site_name": "Hotel", "job_site_address": "1 Main", "role_name": "Glazing",
                          "project_type_name": "Commercial", "project_info": "2 doors", "inquiry_status": 5, "status_name": "Quote Submitted",
                          "source_name": "Web", "inquiry_date": "2026-10-01", "recorded_by": "Sunil", "documents": ""}])
    set_test_provider(FakeEmailProvider())
    reminder_store.add_do_not_contact("optout@metroglass.com", reason="asked", db_path=db_path)
    reminder_store.save_followup_series(
        inquiry_id=401, db_path=db_path,
        data={"inquiry_number": "2026-1102-01", "customer_id": 901, "customer_name": "Metro Glass",
              "recipient_email": "purchasing@metroglass.com, boss@metroglass.com, optout@metroglass.com", "frequency": "weekly", "max_count": 3,
              "first_due": datetime.datetime(2026, 10, 2, 12, 0, tzinfo=datetime.timezone.utc), "enabled": True})
    res = reminder_scheduler.dispatch_due_reminders(db_path=db_path, force=True, now_dt=datetime.datetime(2026, 10, 2, 13, 0, tzinfo=datetime.timezone.utc))
    assert res["dispatched"] == 1
    msg = email_store.get_outbox(event="quote_followup", db_path=db_path)[0]
    assert msg["to_recipients"] == "purchasing@metroglass.com, boss@metroglass.com"


def test_the_quote_screen_takes_several_addresses():
    root = Path(__file__).resolve().parent.parent
    dash = (root / "access-hub" / "templates" / "dashboard.html").read_text(encoding="utf-8")
    assert 'id="inq-rem-email" class="u-in" placeholder="customer@example.com, buyer@example.com"' in dash and 'type="email" id="inq-rem-email"' not in dash
    assert "separated by commas" in dash
