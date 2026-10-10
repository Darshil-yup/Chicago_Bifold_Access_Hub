"""
Tests for reminder and multi-mailbox API endpoints:
- /api/email/profiles/*
- /api/email/message-templates/*
- /api/inquiries/reminders/settings
- /api/inquiries/reminders/summary
- /api/inquiries/reminders/bulk
- /api/inquiries/do-not-contact/*
- /api/inquiries/{ref}/reminder/*
"""
from __future__ import annotations

from pathlib import Path
import pytest
from fastapi.testclient import TestClient

import dashboard_auth
from main import app
from mailer import email_store, reminder_store
from mailer.fake_provider import FakeEmailProvider
from mailer.sender import set_test_provider
import mirror.store
from mirror.store import MirrorStore

client = TestClient(app)


@pytest.fixture
def test_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Set up temp databases
    q_file = tmp_path / "test_queue.db"
    monkeypatch.setattr("config.QUEUE_DB_PATH", str(q_file))
    reminder_store.init_reminder_db(str(q_file))
    email_store.set_setting("enabled", "1")  # send-now and the scheduler need email switched on

    m_file = tmp_path / "test_mirror.db"
    m_store = MirrorStore(f"sqlite:///{m_file.as_posix()}")
    monkeypatch.setattr(mirror.store, "_singleton", m_store)

    # Seed inquiries
    m_store.replace_inquiries(
        [
            {
                "inquiry_id": 301,
                "inquiry_number": "2026-1003-01",
                "customer_id": 1001,
                "customer_name": "Apex Windows",
                "customer_company": "Apex Windows Corp",
                "customer_email": "bids@apexwindows.com",
                "status_id": 5,
                "status_name": "Quote Submitted",
                "job_site_name": "Skyline Tower",
                "project_info": "1 Bifold Door 240x120",
                "inquiry_date": "2026-10-01",
            },
            {
                "inquiry_id": 302,
                "inquiry_number": "2026-1003-02",
                "customer_id": 1002,
                "customer_name": "Beacon Glazing",
                "customer_company": "Beacon Glazing",
                "customer_email": "",  # Missing email
                "status_id": 5,
                "status_name": "Quote Submitted",
                "job_site_name": "Harbor View",
            },
            {
                "inquiry_id": 303,
                "inquiry_number": "2026-1003-03",
                "customer_id": 1003,
                "customer_name": "Crest Builders",
                "customer_company": "Crest Builders",
                "customer_email": "office@crest.com",
                "status_id": 4,  # Not quote submitted
                "status_name": "Quote Progressing",
            },
        ]
    )

    fake_provider = FakeEmailProvider()
    set_test_provider(fake_provider)

    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"user": "admin"}
    yield {"db_path": str(q_file), "mirror_store": m_store, "fake_provider": fake_provider}
    app.dependency_overrides.clear()
    set_test_provider(None)


def test_sender_profiles_api(test_setup: dict):
    # 1. List profiles (seeded default)
    r = client.get("/api/email/profiles")
    assert r.status_code == 200
    profiles = r.json()
    assert len(profiles) >= 1

    # 2. Create new profile
    r = client.post(
        "/api/email/profiles",
        json={
            "label": "Sunil Quotes",
            "display_name": "Sunil - Chicago BiFold",
            "from_address": "sunil@chicagobifold.com",
            "reply_to": "quotes@chicagobifold.com",
            "smtp_host": "mail.chicagobifold.com",
            "smtp_port": 465,
            "smtp_security": "ssl",
            "smtp_username": "sunil@chicagobifold.com",
            "password": "SecretPassword123",
            "daily_cap": 50,
            "is_default": False,
            "enabled": True,
        },
    )
    assert r.status_code == 200
    new_pid = r.json()["id"]

    # 3. Get profile detail
    r = client.get(f"/api/email/profiles/{new_pid}")
    assert r.status_code == 200
    detail = r.json()
    assert detail["label"] == "Sunil Quotes"
    assert detail["password_set"] is True
    assert "password" not in detail

    # 4. Set default profile
    r = client.post(f"/api/email/profiles/{new_pid}/default")
    assert r.status_code == 200

    # 5. Test send from profile
    r = client.post(f"/api/email/profiles/{new_pid}/test", json={"to": "test@example.com"})
    assert r.status_code == 200

    # 6. Delete profile
    r = client.delete(f"/api/email/profiles/{new_pid}")
    assert r.status_code == 200


def test_message_templates_api(test_setup: dict):
    # List templates
    r = client.get("/api/email/message-templates")
    assert r.status_code == 200
    tmpls = r.json()
    assert len(tmpls) >= 1

    # Create new template
    r = client.post(
        "/api/email/message-templates",
        json={
            "kind": "quote_followup",
            "name": "Friendly Check-in",
            "subject": "Checking in: Quote #{inquiry_number} for {project_name}",
            "body_text": "Hi {customer_name},\nJust checking in on quote #{inquiry_number}.\nThanks,\n{sender_name}",
            "is_default": False,
        },
    )
    assert r.status_code == 200
    tid = r.json()["id"]

    # Live preview
    r = client.post(
        "/api/email/message-templates/preview",
        json={"template_id": tid, "inquiry_ref": "2026-1003-01"},
    )
    assert r.status_code == 200
    prev = r.json()
    assert "2026-1003-01" in prev["subject"]
    assert "Skyline Tower" in prev["subject"]
    assert "Apex Windows" in prev["body_text"]


def test_reminder_settings_and_summary_api(test_setup: dict):
    # Get settings
    r = client.get("/api/inquiries/reminders/settings")
    assert r.status_code == 200
    s = r.json()
    assert s["master_enabled"] == "1"

    # Update settings (master toggle off)
    r = client.put(
        "/api/inquiries/reminders/settings",
        json={"master_enabled": False, "window_start_hour": 9, "default_cc": "records@chicagobifold.com"},
    )
    assert r.status_code == 200
    updated = r.json()["settings"]
    assert updated["master_enabled"] == "0"
    assert updated["window_start_hour"] == "9"
    assert updated["default_cc"] == "records@chicagobifold.com"

    # Summary
    r = client.get("/api/inquiries/reminders/summary")
    assert r.status_code == 200
    sum_data = r.json()
    assert sum_data["master_enabled"] is False
    assert "kpis" in sum_data


def test_do_not_contact_api(test_setup: dict):
    # Add to DNC
    r = client.post(
        "/api/inquiries/do-not-contact",
        json={"email": "spam_optout@customer.com", "reason": "Customer unsubscribed"},
    )
    assert r.status_code == 200

    # List DNC
    r = client.get("/api/inquiries/do-not-contact")
    assert r.status_code == 200
    items = r.json()
    assert any(x["email"] == "spam_optout@customer.com" for x in items)

    # Delete from DNC
    r = client.delete("/api/inquiries/do-not-contact/spam_optout@customer.com")
    assert r.status_code == 200


def test_inquiry_reminder_flow(test_setup: dict):
    # 1. Inspect inquiry reminder detail
    r = client.get("/api/inquiries/2026-1003-01/reminder")
    assert r.status_code == 200
    data = r.json()
    assert data["series"] is None  # Not configured yet
    assert len(data["available_profiles"]) >= 1

    # 2. Cannot enable for inquiry with missing email
    r = client.post(
        "/api/inquiries/2026-1003-02/reminder",
        json={"frequency": "weekly", "max_count": 5},
    )
    assert r.status_code == 422
    assert "email" in r.json()["detail"].lower()

    # 3. Cannot enable for inquiry not in Quote Submitted status
    r = client.post(
        "/api/inquiries/2026-1003-03/reminder",
        json={"frequency": "weekly", "max_count": 5},
    )
    assert r.status_code == 422
    assert "quote submitted" in r.json()["detail"].lower()

    # 4. Enable reminder for 2026-1003-01
    r = client.post(
        "/api/inquiries/2026-1003-01/reminder",
        json={"frequency": "weekly", "max_count": 4},
    )
    assert r.status_code == 200
    series = r.json()["series"]
    assert series["status"] == "active"
    assert series["max_count"] == 4

    # 5. Pause reminder
    r = client.post("/api/inquiries/2026-1003-01/reminder/pause")
    assert r.status_code == 200
    assert r.json()["series"]["status"] == "paused"

    # 6. Resume reminder
    r = client.post("/api/inquiries/2026-1003-01/reminder/resume")
    assert r.status_code == 200
    assert r.json()["series"]["status"] == "active"

    # 7. Send Now (immediate delivery)
    fake_provider = test_setup["fake_provider"]
    r = client.post("/api/inquiries/2026-1003-01/reminder/send-now")
    assert r.status_code == 200
    assert r.json()["success"] is True
    assert len(fake_provider.sent_messages) == 1
    assert fake_provider.sent_messages[0].to == ["bids@apexwindows.com"]

    # 8. Stop reminder
    r = client.post("/api/inquiries/2026-1003-01/reminder/stop")
    assert r.status_code == 200
    assert r.json()["series"]["status"] == "stopped"


def test_bulk_enable_reminders(test_setup: dict):
    # Bulk enable for [301, 302, 303]
    # 301 is eligible, 302 has no email, 303 is not status 5
    r = client.post(
        "/api/inquiries/reminders/bulk",
        json={"inquiry_ids": [301, 302, 303], "frequency": "bi-weekly", "max_count": 3},
    )
    assert r.status_code == 200
    res = r.json()
    assert res["enabled_count"] == 1
    assert res["skipped_count"] == 2
    assert len(res["errors"]) == 2


def test_summary_shape_matches_what_the_quotes_page_reads(test_setup):
    """The page reads counters from `kpis` and the switch from `master_enabled`; a flat shape once made the
    four counters read 0 and the engine look permanently paused."""
    import re
    body = client.get("/api/inquiries/reminders/summary").json()
    assert {"active_series", "paused_series", "stopped_series", "due_soon", "sent_today"} <= set(body["kpis"])
    assert isinstance(body["master_enabled"], bool)
    page = client.get("/dashboard").text
    assert "data.kpis" in page and "data.master_enabled" in page and 'id="inq-rem-kpi-paused"' in page
    assert not re.search(r"=\s*data\.active_series", page)
