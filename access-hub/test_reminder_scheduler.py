"""
Unit tests for reminder_scheduler.py:
Sending window, stop rules, exactly-once guarantee, max count limit, and send now.
"""
from __future__ import annotations

import datetime
from pathlib import Path
import pytest

from mailer import email_store, reminder_scheduler, reminder_store
from mailer.fake_provider import FakeEmailProvider
from mailer.sender import set_test_provider
import mirror.store
from mirror.store import MirrorStore


@pytest.fixture
def test_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_scheduler.db"
    db_path = str(db_file)
    reminder_store.init_reminder_db(db_path=db_path)
    email_store.set_setting("enabled", "1", db_path=db_path)  # reminders only run while email is on

    # Initialize mirror store in tmp and patch singleton
    m_file = tmp_path / "test_mirror.db"
    m_store = MirrorStore(f"sqlite:///{m_file.as_posix()}")
    monkeypatch.setattr(mirror.store, "_singleton", m_store)

    # Seed sample inquiry in mirror
    m_store.replace_inquiries(
        [
            {
                "inquiry_id": 201,
                "inquiry_number": "2026-1002-01",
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
                "documents": "quote_201.pdf",
            }
        ]
    )

    fake_provider = FakeEmailProvider()
    set_test_provider(fake_provider)

    yield {"db_path": db_path, "mirror_store": m_store, "fake_provider": fake_provider}

    set_test_provider(None)


def test_is_sending_window_open(test_env: dict):
    db_path = test_env["db_path"]

    # Monday at 10:00 AM UTC (5:00 AM Chicago - CDT) -> Before 8 AM -> False
    dt_early = datetime.datetime(2026, 10, 5, 10, 0, tzinfo=datetime.timezone.utc)
    assert reminder_scheduler.is_sending_window_open(db_path=db_path, test_dt=dt_early) is False

    # Monday at 3:00 PM UTC (10:00 AM Chicago - CDT) -> Within 8-17 -> True
    dt_open = datetime.datetime(2026, 10, 5, 15, 0, tzinfo=datetime.timezone.utc)
    assert reminder_scheduler.is_sending_window_open(db_path=db_path, test_dt=dt_open) is True

    # Saturday at 3:00 PM UTC (10:00 AM Chicago) -> Weekend -> False
    dt_sat = datetime.datetime(2026, 10, 10, 15, 0, tzinfo=datetime.timezone.utc)
    assert reminder_scheduler.is_sending_window_open(db_path=db_path, test_dt=dt_sat) is False

    # Master switch turned off -> False even within business hours
    reminder_store.set_reminder_setting("master_enabled", "0", db_path=db_path)
    assert reminder_scheduler.is_sending_window_open(db_path=db_path, test_dt=dt_open) is False


def test_dispatch_due_reminders_and_advance_schedule(test_env: dict):
    db_path = test_env["db_path"]

    # Configure active series due now
    due_dt = datetime.datetime(2026, 10, 2, 12, 0, tzinfo=datetime.timezone.utc)
    reminder_store.save_followup_series(
        inquiry_id=201,
        data={
            "inquiry_number": "2026-1002-01",
            "customer_id": 901,
            "customer_name": "Metro Glass Contractors",
            "recipient_email": "purchasing@metroglass.com",
            "frequency": "weekly",
            "max_count": 3,
            "first_due": due_dt,
            "enabled": True,
        },
        db_path=db_path,
    )

    # Dispatch with force=True (bypassing window check)
    dispatch_now = datetime.datetime(2026, 10, 2, 13, 0, tzinfo=datetime.timezone.utc)
    res = reminder_scheduler.dispatch_due_reminders(db_path=db_path, force=True, now_dt=dispatch_now)
    assert res["dispatched"] == 1
    assert res["stopped"] == 0

    # Verify email enqueued in outbox
    outbox = email_store.get_outbox(event="quote_followup", db_path=db_path)
    assert len(outbox) == 1
    msg = outbox[0]
    assert msg["to_recipients"] == "purchasing@metroglass.com"
    assert "2026-1002-01" in msg["subject"]
    assert "Metro Glass Contractors" in msg["body_text"]

    # Verify series schedule advanced
    series = reminder_store.get_followup_series(201, db_path=db_path)
    assert series["sent_count"] == 1
    assert series["status"] == "active"
    assert series["next_due"] == "2026-10-09 12:00:00"  # +7 days

    # Exactly-once check: Running dispatch again right away should NOT dispatch anything
    res2 = reminder_scheduler.dispatch_due_reminders(db_path=db_path, force=True, now_dt=dispatch_now)
    assert res2["dispatched"] == 0
    assert len(email_store.get_outbox(event="quote_followup", db_path=db_path)) == 1


def test_nothing_is_sent_while_the_page_address_is_set_but_the_link_key_is_missing(test_env: dict, monkeypatch):
    """Links signed with the Hub's own key are refused by the hosted page ("link not valid"), so no such email may go out."""
    import config
    from mailer import followup_email
    db_path, fake_provider = test_env["db_path"], test_env["fake_provider"]
    monkeypatch.setattr(followup_email, "hosted_page_url", lambda: "https://page.example.com")
    monkeypatch.setattr(config, "FOLLOWUP_SECRET", "")

    with pytest.raises(ValueError, match="FOLLOWUP_SECRET"):
        reminder_scheduler.send_now_reminder("2026-1002-01", db_path=db_path)
    assert fake_provider.sent_messages == []

    due_dt = datetime.datetime(2026, 10, 2, 12, 0, tzinfo=datetime.timezone.utc)
    reminder_store.save_followup_series(
        inquiry_id=201,
        data={"inquiry_number": "2026-1002-01", "customer_id": 901, "customer_name": "Metro Glass Contractors",
              "recipient_email": "purchasing@metroglass.com", "frequency": "weekly", "max_count": 3,
              "first_due": due_dt, "enabled": True},
        db_path=db_path,
    )
    res = reminder_scheduler.dispatch_due_reminders(
        db_path=db_path, force=True, now_dt=datetime.datetime(2026, 10, 2, 13, 0, tzinfo=datetime.timezone.utc))
    assert res["dispatched"] == 0 and "FOLLOWUP_SECRET" in res["reason"]
    series = reminder_store.get_followup_series(201, db_path=db_path)
    assert series["sent_count"] == 0 and series["next_due"] == "2026-10-02 12:00:00"      # the schedule is untouched
    assert email_store.get_outbox(event="quote_followup", db_path=db_path) == []

    monkeypatch.setattr(config, "FOLLOWUP_SECRET", "link-key")                               # fixed: it goes out again
    assert reminder_scheduler.send_now_reminder("2026-1002-01", db_path=db_path)["success"] is True


def test_stop_rule_when_inquiry_status_changes(test_env: dict):
    db_path = test_env["db_path"]
    m_store = test_env["mirror_store"]

    # Active series
    due_dt = datetime.datetime(2026, 10, 2, 12, 0, tzinfo=datetime.timezone.utc)
    reminder_store.save_followup_series(
        inquiry_id=201,
        data={
            "inquiry_number": "2026-1002-01",
            "customer_id": 901,
            "customer_name": "Metro Glass Contractors",
            "recipient_email": "purchasing@metroglass.com",
            "frequency": "weekly",
            "first_due": due_dt,
            "enabled": True,
        },
        db_path=db_path,
    )

    # In Access, customer pays deposit: Inquiry status changes to 6 ("Deposit Received")
    inq = m_store.get_inquiry("2026-1002-01")
    inq["status_id"] = 6
    inq["inquiry_status"] = 6
    inq["status_name"] = "Deposit Received"
    m_store.replace_inquiries([inq])

    # Run scheduler dispatch
    res = reminder_scheduler.dispatch_due_reminders(db_path=db_path, force=True, now_dt=due_dt)
    assert res["dispatched"] == 0
    assert res["stopped"] == 1

    # Verify series stopped with recorded reason
    series = reminder_store.get_followup_series(201, db_path=db_path)
    assert series["status"] == "stopped"
    assert "Deposit Received" in series["stop_reason"]
    assert series["next_due"] is None

    # Outbox should have 0 emails
    assert len(email_store.get_outbox(event="quote_followup", db_path=db_path)) == 0


def test_send_now_immediate_dispatch(test_env: dict):
    db_path = test_env["db_path"]
    fake_provider = test_env["fake_provider"]

    res = reminder_scheduler.send_now_reminder("2026-1002-01", db_path=db_path)
    assert res["success"] is True
    assert res["one_off"] is True  # no schedule existed, and Send Now does not create one
    assert res["sent_count"] is None
    assert reminder_store.get_followup_series_by_ref("2026-1002-01", db_path=db_path) is None

    # Delivery was attempted immediately via test provider
    assert len(fake_provider.sent_messages) == 1
    sent_msg = fake_provider.sent_messages[0]
    assert sent_msg.to == ["purchasing@metroglass.com"]
    assert "2026-1002-01" in sent_msg.subject
