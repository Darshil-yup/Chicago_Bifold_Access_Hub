"""
Unit tests for reminder_store.py:
Sender profiles, message templates, followup series, logs, DNC, and reminder settings.
"""
from __future__ import annotations

import datetime
from pathlib import Path
import pytest

from mailer import reminder_store, email_store


@pytest.fixture
def test_db(tmp_path: Path):
    db_file = tmp_path / "test_reminder.db"
    db_path = str(db_file)
    reminder_store.init_reminder_db(db_path=db_path)
    return db_path


def test_init_seeds_defaults(test_db: str):
    # Default settings seeded
    settings = reminder_store.get_all_reminder_settings(db_path=test_db)
    assert settings["master_enabled"] == "1"
    assert settings["window_start_hour"] == "8"
    assert settings["window_end_hour"] == "17"

    # Default template seeded
    tmpl = reminder_store.get_default_template("quote_followup", db_path=test_db)
    assert tmpl is not None
    assert "quote" in tmpl["subject"].lower()

    # Default sender profile seeded
    profile = reminder_store.get_default_sender_profile(db_path=test_db)
    assert profile is not None
    assert profile["is_default"] == 1


def test_sender_profiles_crud_and_encryption(test_db: str):
    pid = reminder_store.save_sender_profile(
        {
            "label": "Sunil Quotes",
            "display_name": "Sunil - Chicago BiFold",
            "from_address": "sunil@chicagobifold.com",
            "reply_to": "quotes@chicagobifold.com",
            "smtp_host": "mail.chicagobifold.com",
            "smtp_port": 465,
            "smtp_security": "ssl",
            "smtp_username": "sunil@chicagobifold.com",
            "daily_cap": 100,
            "is_default": True,
        },
        password="SuperSecretPassword123!",
        db_path=test_db,
    )
    assert pid > 0

    p = reminder_store.get_sender_profile(pid, db_path=test_db)
    assert p["label"] == "Sunil Quotes"
    assert p["password_set"] is True
    assert "password" not in p  # Write only!
    assert "secret_key" not in p

    # Verify decrypted password matches
    pwd = reminder_store.get_sender_profile_password(pid, db_path=test_db)
    assert pwd == "SuperSecretPassword123!"

    # Update profile without changing password
    reminder_store.save_sender_profile(
        {
            "id": pid,
            "label": "Sunil Quotes Updated",
            "display_name": "Sunil - Chicago BiFold",
            "from_address": "sunil@chicagobifold.com",
            "smtp_host": "mail.chicagobifold.com",
            "smtp_port": 465,
            "smtp_security": "ssl",
        },
        password=None,
        db_path=test_db,
    )
    p2 = reminder_store.get_sender_profile(pid, db_path=test_db)
    assert p2["label"] == "Sunil Quotes Updated"
    assert p2["password_set"] is True
    assert reminder_store.get_sender_profile_password(pid, db_path=test_db) == "SuperSecretPassword123!"


def test_message_templates_and_token_rendering(test_db: str):
    tid = reminder_store.save_template(
        {
            "kind": "quote_followup",
            "name": "Custom Followup",
            "subject": "Follow up for {inquiry_number} - {project_name}",
            "body_text": "Hi {customer_name}, regarding {inquiry_number} from {sender_name}.",
        },
        db_path=test_db,
    )
    tmpl = reminder_store.get_template(tid, db_path=test_db)
    assert tmpl["name"] == "Custom Followup"

    ctx = {
        "customer_name": "John Doe",
        "inquiry_number": "2026-0929-01",
        "project_name": "Midway Glass",
        "sender_name": "Ryan",
    }
    rendered_subj = reminder_store.render_template_tokens(tmpl["subject"], ctx)
    rendered_body = reminder_store.render_template_tokens(tmpl["body_text"], ctx)

    assert rendered_subj == "Follow up for 2026-0929-01 - Midway Glass"
    assert rendered_body == "Hi John Doe, regarding 2026-0929-01 from Ryan."


def test_followup_series_lifecycle(test_db: str):
    # Enable series
    now = datetime.datetime(2026, 10, 1, 10, 0, tzinfo=datetime.timezone.utc)
    series = reminder_store.save_followup_series(
        inquiry_id=101,
        data={
            "inquiry_number": "2026-1001-01",
            "customer_id": 501,
            "customer_name": "Acme Contractors",
            "recipient_email": "quotes@acme.com",
            "frequency": "bi-weekly",
            "max_count": 3,
            "first_due": now,
        },
        db_path=test_db,
    )
    assert series["status"] == "active"
    assert series["frequency"] == "bi-weekly"
    assert series["sent_count"] == 0

    # Pause
    paused = reminder_store.pause_followup_series("2026-1001-01", reason="Customer asked to wait", db_path=test_db)
    assert paused["status"] == "paused"
    assert paused["stop_reason"] == "Customer asked to wait"

    # Resume
    resumed = reminder_store.resume_followup_series("2026-1001-01", db_path=test_db)
    assert resumed["status"] == "active"
    assert resumed["stop_reason"] is None

    # Stop
    stopped = reminder_store.stop_followup_series("2026-1001-01", reason="Deposit Received", db_path=test_db)
    assert stopped["status"] == "stopped"
    assert stopped["stop_reason"] == "Deposit Received"
    assert stopped["next_due"] is None


def test_do_not_contact(test_db: str):
    reminder_store.add_do_not_contact("optout@example.com", reason="Customer requested no emails", db_path=test_db)
    assert reminder_store.is_do_not_contact("optout@example.com", db_path=test_db) is True
    assert reminder_store.is_do_not_contact("other@example.com", db_path=test_db) is False

    # Attempting to enable reminders for DNC email raises ValueError
    with pytest.raises(ValueError, match="Do Not Contact"):
        reminder_store.save_followup_series(
            inquiry_id=102,
            data={
                "inquiry_number": "2026-1001-02",
                "recipient_email": "optout@example.com",
            },
            db_path=test_db,
        )

    # Remove from DNC
    reminder_store.remove_do_not_contact("optout@example.com", db_path=test_db)
    assert reminder_store.is_do_not_contact("optout@example.com", db_path=test_db) is False
