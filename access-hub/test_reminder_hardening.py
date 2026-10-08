"""
Regression tests for the follow-up reminder engine's failure modes:

  1. no catch-up burst after downtime
  2. "Send now" never creates or revives a series
  3. nothing advances while email is switched off
  4. the first reminder waits one interval (at the start of the sending window)
  5. the chosen mailbox is never silently swapped for the default one
  6. due dates are Chicago wall-clock times stored as UTC
  7. a missing mirror row never stops a series
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

import config
import mirror.store
from mailer import email_store, reminder_scheduler, reminder_store, sender
from mailer.fake_provider import FakeEmailProvider
from mailer.provider import EmailMessage
from mailer.sender import set_test_provider
from mirror.store import MirrorStore

UTC = dt.timezone.utc
# Monday 10:00 in Chicago (CDT): inside the default 8-17 Mon-Fri window.
MONDAY_10AM_CHICAGO = dt.datetime(2026, 10, 5, 15, 0, tzinfo=UTC)
INQUIRY_NUMBER = "2026-1002-01"


def _inquiry(**over):
    row = {
        "inquiry_id": 201,
        "inquiry_number": INQUIRY_NUMBER,
        "customer_id": 901,
        "customer_name": "Metro Glass Contractors",
        "customer_company": "Metro Glass LLC",
        "customer_email": "purchasing@metroglass.com",
        "customer_phone": "312-555-1234",
        "job_site_name": "Downtown Hotel",
        "job_site_address": "100 Michigan Ave",
        "role_name": "Glazing Contractor",
        "project_type_name": "Commercial",
        "project_info": "2 BiFold Doors 144x96",
        "inquiry_status": 5,
        "status_name": "Quote Submitted",
        "source_name": "Chicago BiFold Web",
        "inquiry_date": "2026-10-01",
        "recorded_by": "Sunil",
        "documents": "",
    }
    row.update(over)
    return row


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = str(tmp_path / "hardening.db")
    reminder_store.init_reminder_db(db_path=db_path)
    email_store.set_setting("enabled", "1", db_path=db_path)

    m_store = MirrorStore(f"sqlite:///{(tmp_path / 'mirror.db').as_posix()}")
    monkeypatch.setattr(mirror.store, "_singleton", m_store)
    m_store.replace_inquiries([_inquiry()])

    fake = FakeEmailProvider()
    set_test_provider(fake)
    yield {"db": db_path, "mirror": m_store, "fake": fake}
    set_test_provider(None)


def _enable(db, first_due=None, frequency="weekly", max_count=0, **extra):
    data = {
        "inquiry_number": INQUIRY_NUMBER,
        "customer_id": 901,
        "customer_name": "Metro Glass Contractors",
        "recipient_email": "purchasing@metroglass.com",
        "frequency": frequency,
        "max_count": max_count,
        "first_due": first_due,
    }
    data.update(extra)
    return reminder_store.save_followup_series(inquiry_id=201, data=data, db_path=db)


def _outbox(db):
    return email_store.get_outbox(db_path=db)


def _parse(ts: str) -> dt.datetime:
    return dt.datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)


# ── 1. no catch-up burst ────────────────────────────────────────────────────

def test_long_downtime_sends_one_reminder_not_a_burst(env):
    db = env["db"]
    _enable(db, first_due=MONDAY_10AM_CHICAGO - dt.timedelta(days=21))  # missed 3 weekly slots

    first = reminder_scheduler.dispatch_due_reminders(db_path=db, now_dt=MONDAY_10AM_CHICAGO)
    assert first["dispatched"] == 1

    series = reminder_store.get_followup_series(201, db_path=db)
    assert _parse(series["next_due"]) > MONDAY_10AM_CHICAGO  # jumped to the next FUTURE slot

    later = MONDAY_10AM_CHICAGO + dt.timedelta(minutes=2)
    again = reminder_scheduler.dispatch_due_reminders(db_path=db, now_dt=later)
    assert again["dispatched"] == 0
    assert len(_outbox(db)) == 1


def test_next_due_after_skips_every_missed_slot():
    cur = dt.datetime(2026, 9, 1, 13, 0, tzinfo=UTC)
    now = dt.datetime(2026, 10, 5, 15, 0, tzinfo=UTC)
    nxt = reminder_store.next_due_after(cur, "weekly", now)
    assert nxt > now
    assert nxt - now <= dt.timedelta(days=7)
    assert (nxt - cur).days % 7 == 0  # still on the original weekly rhythm


# ── 2. "Send now" never creates or revives a series ─────────────────────────

def test_send_now_without_a_series_is_a_one_off(env):
    db = env["db"]
    res = reminder_scheduler.send_now_reminder(INQUIRY_NUMBER, db_path=db)

    assert res["success"] is True
    assert reminder_store.get_followup_series_by_ref(INQUIRY_NUMBER, db_path=db) is None
    assert len(_outbox(db)) == 1
    assert len(env["fake"].sent_messages) == 1


@pytest.mark.parametrize("state", ["paused", "stopped"])
def test_send_now_does_not_revive_a_paused_or_stopped_series(env, state):
    db = env["db"]
    _enable(db, first_due=MONDAY_10AM_CHICAGO + dt.timedelta(days=3))
    if state == "paused":
        reminder_store.pause_followup_series(INQUIRY_NUMBER, db_path=db)
    else:
        reminder_store.stop_followup_series(INQUIRY_NUMBER, reason="Disabled by admin", db_path=db)
    before = reminder_store.get_followup_series(201, db_path=db)

    reminder_scheduler.send_now_reminder(INQUIRY_NUMBER, db_path=db)

    after = reminder_store.get_followup_series(201, db_path=db)
    assert after["status"] == state
    assert after["sent_count"] == before["sent_count"]
    assert after["next_due"] == before["next_due"]
    assert len(_outbox(db)) == 1


def test_send_now_on_an_active_series_counts_and_reschedules(env):
    db = env["db"]
    _enable(db, first_due=MONDAY_10AM_CHICAGO + dt.timedelta(days=3))

    reminder_scheduler.send_now_reminder(INQUIRY_NUMBER, db_path=db)

    series = reminder_store.get_followup_series(201, db_path=db)
    assert series["status"] == "active"
    assert series["sent_count"] == 1
    assert series["next_due"]


# ── 3. nothing advances while email is off ──────────────────────────────────

def test_dispatch_does_nothing_while_email_is_switched_off(env, monkeypatch):
    db = env["db"]
    monkeypatch.setattr(config, "EMAIL_ENABLED", False)
    email_store.set_setting("enabled", "0", db_path=db)
    _enable(db, first_due=MONDAY_10AM_CHICAGO - dt.timedelta(days=1), max_count=2)
    before = reminder_store.get_followup_series(201, db_path=db)

    res = reminder_scheduler.dispatch_due_reminders(db_path=db, now_dt=MONDAY_10AM_CHICAGO)

    assert res["dispatched"] == 0
    assert "off" in res["reason"].lower()
    assert _outbox(db) == []
    after = reminder_store.get_followup_series(201, db_path=db)
    assert (after["sent_count"], after["next_due"], after["status"]) == (
        before["sent_count"], before["next_due"], before["status"])

    email_store.set_setting("enabled", "1", db_path=db)  # switched back on: it resumes normally
    assert reminder_scheduler.dispatch_due_reminders(db_path=db, now_dt=MONDAY_10AM_CHICAGO)["dispatched"] == 1


def test_send_now_refuses_while_email_is_switched_off(env, monkeypatch):
    db = env["db"]
    monkeypatch.setattr(config, "EMAIL_ENABLED", False)
    email_store.set_setting("enabled", "0", db_path=db)

    with pytest.raises(ValueError, match="switched off"):
        reminder_scheduler.send_now_reminder(INQUIRY_NUMBER, db_path=db)
    assert _outbox(db) == []


# ── 4. the first reminder waits one interval ────────────────────────────────

@pytest.mark.parametrize("frequency,days", [("weekly", 7), ("bi-weekly", 14), ("monthly", 30), ("quarterly", 90)])
def test_default_first_due_is_one_interval_away_at_window_start(env, frequency, days):
    db = env["db"]
    series = _enable(db, frequency=frequency)  # no first_due given

    due = _parse(series["next_due"])
    now = dt.datetime.now(UTC)
    assert dt.timedelta(days=days - 1) <= due - now <= dt.timedelta(days=days + 2)
    # 08:00 Chicago is 13:00 UTC in daylight time and 14:00 UTC in standard time.
    assert due.hour in (13, 14) and due.minute == 0


def test_enabling_does_not_send_straight_away(env):
    db = env["db"]
    _enable(db)
    res = reminder_scheduler.dispatch_due_reminders(db_path=db, now_dt=MONDAY_10AM_CHICAGO, force=True)
    assert res["dispatched"] == 0
    assert _outbox(db) == []


# ── 5. the chosen mailbox is never silently swapped ─────────────────────────

class _Row(dict):
    """The bits of sqlite3.Row that the sender uses."""


def _profile(db, **over):
    data = {
        "label": "Quotes", "display_name": "Quotes Desk", "from_address": "quotes@chicagobifold.com",
        "smtp_host": "smtp.example.com", "smtp_port": 465, "smtp_security": "ssl",
        "smtp_username": "quotes@chicagobifold.com", "enabled": True,
    }
    data.update(over)
    return reminder_store.save_sender_profile(data, password="pw-123", db_path=db)


def _message():
    return EmailMessage(to=["a@example.com"], subject="s", body_text="b")


def test_disabled_mailbox_is_not_replaced_by_the_default(env):
    db = env["db"]
    pid = _profile(db, enabled=False)
    default = FakeEmailProvider()

    provider = sender._resolve_row_provider(_Row(sender_profile_id=pid), default, db_path=db)
    result = provider.send(_message())

    assert result.success is False and "disabled" in result.error.lower()
    assert default.sent_messages == []


def test_missing_mailbox_is_not_replaced_by_the_default(env):
    default = FakeEmailProvider()
    provider = sender._resolve_row_provider(_Row(sender_profile_id=9999), default, db_path=env["db"])
    result = provider.send(_message())

    assert result.success is False
    assert default.sent_messages == []


def test_unreadable_mailbox_password_fails_loudly_instead_of_using_default(env):
    import sqlite3
    db = env["db"]
    pid = _profile(db)
    conn = sqlite3.connect(db)
    with conn:
        conn.execute("UPDATE email_secrets SET value_encrypted = 'dpapi:AAAA' WHERE key = ?",
                     (f"sender_profile_{pid}_password",))
    conn.close()
    default = FakeEmailProvider()

    provider = sender._resolve_row_provider(_Row(sender_profile_id=pid), default, db_path=db)
    result = provider.send(_message())

    assert result.success is False and "re-enter" in result.error.lower()
    assert default.sent_messages == []


def test_rows_with_no_profile_still_use_the_default_provider(env):
    default = FakeEmailProvider()
    provider = sender._resolve_row_provider(_Row(sender_profile_id=None), default, db_path=env["db"])
    assert provider is default


def test_scheduler_pauses_a_series_whose_mailbox_was_disabled(env):
    db = env["db"]
    default_id = _profile(db, label="Default", is_default=True)
    chosen = _profile(db, label="Sunil", from_address="sunil@chicagobifold.com")
    _enable(db, first_due=MONDAY_10AM_CHICAGO - dt.timedelta(days=1), sender_profile_id=chosen)
    reminder_store.save_sender_profile({"id": chosen, "label": "Sunil", "from_address": "sunil@chicagobifold.com",
                                        "smtp_host": "smtp.example.com", "smtp_port": 465,
                                        "smtp_security": "ssl", "enabled": False}, db_path=db)
    assert default_id != chosen

    res = reminder_scheduler.dispatch_due_reminders(db_path=db, now_dt=MONDAY_10AM_CHICAGO)

    assert res["dispatched"] == 0
    series = reminder_store.get_followup_series(201, db_path=db)
    assert series["status"] == "paused"
    assert "mailbox" in (series["stop_reason"] or "").lower()
    assert _outbox(db) == []


# ── 6. due dates are Chicago wall-clock times stored as UTC ─────────────────

@pytest.mark.parametrize("raw,expected", [
    ("2026-10-12", dt.datetime(2026, 10, 12, 13, 0, tzinfo=UTC)),               # CDT: 08:00 -> 13:00Z
    ("2026-01-12", dt.datetime(2026, 1, 12, 14, 0, tzinfo=UTC)),                # CST: 08:00 -> 14:00Z
    ("2026-10-12T09:30", dt.datetime(2026, 10, 12, 14, 30, tzinfo=UTC)),        # local time, no offset
    ("2026-10-12T09:30:00+00:00", dt.datetime(2026, 10, 12, 9, 30, tzinfo=UTC)),  # explicit offset wins
    ("2026-10-12T09:30:00Z", dt.datetime(2026, 10, 12, 9, 30, tzinfo=UTC)),
])
def test_parse_first_due(raw, expected):
    assert reminder_store.parse_first_due(raw, start_hour=8) == expected


def test_parse_first_due_handles_blank_and_datetimes():
    assert reminder_store.parse_first_due(None) is None
    assert reminder_store.parse_first_due("  ") is None
    aware = dt.datetime(2026, 10, 12, 9, 0, tzinfo=UTC)
    assert reminder_store.parse_first_due(aware) == aware
    assert reminder_store.parse_first_due(dt.datetime(2026, 10, 12, 9, 0)) == aware  # internal naive = UTC


def test_parse_first_due_rejects_garbage():
    with pytest.raises(ValueError):
        reminder_store.parse_first_due("next tuesday")


def test_a_chosen_date_is_stored_as_utc_at_window_start(env):
    series = _enable(env["db"], first_due="2026-10-12")
    assert series["next_due"] == "2026-10-12 13:00:00"


def test_invalid_date_is_rejected_not_silently_replaced_by_now(env):
    with pytest.raises(ValueError):
        _enable(env["db"], first_due="not-a-date")


def test_saving_again_with_the_same_date_keeps_the_schedule(env):
    db = env["db"]
    first = _enable(db, first_due="2026-10-12")
    again = _enable(db, first_due="2026-10-12", frequency="monthly")  # the dashboard echoes the date back
    assert again["next_due"] == first["next_due"]
    assert again["frequency"] == "monthly"


def test_saving_with_a_different_date_moves_the_schedule(env):
    db = env["db"]
    _enable(db, first_due="2026-10-12")
    moved = _enable(db, first_due="2026-10-19")
    assert moved["next_due"] == "2026-10-19 13:00:00"


# ── 7. a missing mirror row never stops a series ────────────────────────────

def test_missing_inquiry_in_mirror_skips_instead_of_stopping(env):
    db = env["db"]
    _enable(db, first_due=MONDAY_10AM_CHICAGO - dt.timedelta(days=1))
    env["mirror"].replace_inquiries([])  # mirror empty or mid-rebuild

    res = reminder_scheduler.dispatch_due_reminders(db_path=db, now_dt=MONDAY_10AM_CHICAGO)

    assert res["dispatched"] == 0 and res["stopped"] == 0 and res["skipped"] == 1
    series = reminder_store.get_followup_series(201, db_path=db)
    assert series["status"] == "active"
    assert series["sent_count"] == 0
    assert _outbox(db) == []

    env["mirror"].replace_inquiries([_inquiry()])  # mirror is back: the reminder goes out
    res = reminder_scheduler.dispatch_due_reminders(db_path=db, now_dt=MONDAY_10AM_CHICAGO)
    assert res["dispatched"] == 1
    assert reminder_store.get_followup_series(201, db_path=db)["stop_reason"] in (None, "")


def test_a_real_status_change_still_stops_the_series(env):
    db = env["db"]
    _enable(db, first_due=MONDAY_10AM_CHICAGO - dt.timedelta(days=1))
    env["mirror"].replace_inquiries([_inquiry(inquiry_status=6, status_name="Deposit Received")])

    res = reminder_scheduler.dispatch_due_reminders(db_path=db, now_dt=MONDAY_10AM_CHICAGO)

    assert res["stopped"] == 1
    assert reminder_store.get_followup_series(201, db_path=db)["status"] == "stopped"
