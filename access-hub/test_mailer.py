"""
Unit and integration tests for the Access Hub email notification engine.
Covers store operations, deduplication, retry backoffs, security/DPAPI,
templates, providers, fail-soft notify() dispatcher, and the sender worker.
"""
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import config
from mailer import email_store, security
from mailer.console_provider import ConsoleEmailProvider
from mailer.fake_provider import FakeEmailProvider
from mailer.notify import is_email_globally_enabled, notify
from mailer.provider import EmailMessage, SendResult
from mailer.sender import MAX_ATTEMPTS, get_active_provider, send_pending_emails, set_test_provider
from mailer.smtp_provider import SMTPEmailProvider
from mailer.templates import render_event, wrap_html_email


@pytest.fixture
def mail_db(tmp_path):
    """Hermetic SQLite database for email tests."""
    db_file = str(tmp_path / "test_email.db")
    email_store.init_email_db(db_path=db_file)
    return db_file


# ── 1. Security & Sanitization ───────────────────────────────────────────────

def test_sanitize_header_strips_crlf():
    raw = "Alert: Critical Update!\r\nBcc: attacker@example.com\r\nSubject: Injected"
    clean = security.sanitize_header(raw)
    assert "\r" not in clean and "\n" not in clean
    assert clean == "Alert: Critical Update! Bcc: attacker@example.com Subject: Injected"


def test_is_valid_email():
    assert security.is_valid_email("admin@chicagobifold.com")
    assert security.is_valid_email("user.name+tag@sub.example.co.uk")
    assert not security.is_valid_email("not-an-email")
    assert not security.is_valid_email("missing@domain")
    assert not security.is_valid_email("@no-user.com")
    assert not security.is_valid_email("spaces in@email.com")
    assert not security.is_valid_email("")


def test_parse_recipients():
    raw = "admin@example.com, boss@example.com; INVALID-EMAIL , admin@example.com"
    recipients = security.parse_recipients(raw)
    assert recipients == ["admin@example.com", "boss@example.com"]


def test_encrypt_decrypt_secret_roundtrip(monkeypatch):
    secret = "SuperSecretSMTPPassword123!@#"
    encrypted = security.encrypt_secret(secret)
    assert encrypted != secret
    decrypted = security.decrypt_secret(encrypted)
    assert decrypted == secret


def test_fallback_encryption_without_dpapi(monkeypatch):
    monkeypatch.setattr(security, "_dpapi_encrypt", lambda text: None)
    monkeypatch.setattr(security, "_dpapi_decrypt", lambda blob: None)
    monkeypatch.setenv("DASHBOARD_SECRET", "a-private-test-key")          # without a private key the fallback refuses (see test_mailer_security_keys.py)

    secret = "FallbackSecretPass"
    enc = security.encrypt_secret(secret)
    assert enc.startswith("enc:")
    dec = security.decrypt_secret(enc)
    assert dec == secret


# ── 2. Email Store, Settings & Secrets ──────────────────────────────────────

def test_init_email_db_seeds_default_rules(mail_db):
    rules = email_store.get_rules(db_path=mail_db)
    events = [r["event"] for r in rules]
    assert "pin_reset_requested" in events
    assert "change_request_submitted" in events
    assert "queue_needs_review" in events
    assert "hub_degraded" in events
    assert "hub_recovered" in events


def test_settings_get_set(mail_db):
    assert email_store.get_setting("smtp_host", db_path=mail_db) is None
    email_store.set_setting("smtp_host", "smtp.office365.com", db_path=mail_db)
    assert email_store.get_setting("smtp_host", db_path=mail_db) == "smtp.office365.com"


def test_secrets_store_write_only(mail_db):
    assert not email_store.has_secret("smtp_password", db_path=mail_db)
    email_store.set_secret("smtp_password", "my-pw-456", db_path=mail_db)
    assert email_store.has_secret("smtp_password", db_path=mail_db)
    # Recover secret
    assert email_store.get_secret("smtp_password", db_path=mail_db) == "my-pw-456"


def test_rules_update(mail_db):
    email_store.set_rule(
        "pin_reset_requested",
        enabled=True,
        recipients="supervisor@example.com, admin@example.com",
        mode="instant",
        db_path=mail_db,
    )
    rule = email_store.get_rule("pin_reset_requested", db_path=mail_db)
    assert rule["enabled"] == 1
    assert "supervisor@example.com" in rule["recipients"]
    assert "admin@example.com" in rule["recipients"]


# ── 3. Outbox Operations & Deduplication ─────────────────────────────────────

def test_enqueue_email_basic(mail_db):
    res = email_store.enqueue_email(
        event="test_message",
        to_recipients="tech@example.com",
        subject="Test Alert",
        body_text="Hello World",
        db_path=mail_db,
    )
    assert res["enqueued"] is True
    assert res["id"] > 0

    rows = email_store.get_outbox(db_path=mail_db)
    assert len(rows) == 1
    assert rows[0]["subject"] == "Test Alert"
    assert rows[0]["status"] == "queued"


def test_enqueue_email_rejects_empty_recipients(mail_db):
    res = email_store.enqueue_email(
        event="test_message",
        to_recipients="invalid-address",
        subject="Test",
        body_text="Hello",
        db_path=mail_db,
    )
    assert res["enqueued"] is False
    assert res["reason"] == "no_valid_recipients"


def test_enqueue_email_deduplication(mail_db):
    key = "pin_reset:worker_bob"

    # First enqueue
    r1 = email_store.enqueue_email(
        event="pin_reset_requested",
        to_recipients="admin@example.com",
        subject="PIN reset 1",
        body_text="Reset Bob",
        dedupe_key=key,
        dedupe_window_seconds=600,
        db_path=mail_db,
    )
    assert r1["enqueued"] is True

    # Immediate second enqueue with same dedupe_key should be suppressed
    r2 = email_store.enqueue_email(
        event="pin_reset_requested",
        to_recipients="admin@example.com",
        subject="PIN reset 2",
        body_text="Reset Bob Again",
        dedupe_key=key,
        dedupe_window_seconds=600,
        db_path=mail_db,
    )
    assert r2["enqueued"] is False
    assert r2["suppressed"] is True
    assert r2["existing_id"] == r1["id"]

    # Different dedupe key should enqueue
    r3 = email_store.enqueue_email(
        event="pin_reset_requested",
        to_recipients="admin@example.com",
        subject="PIN reset 3",
        body_text="Reset Alice",
        dedupe_key="pin_reset:worker_alice",
        dedupe_window_seconds=600,
        db_path=mail_db,
    )
    assert r3["enqueued"] is True


def test_claim_batch_and_mark_sent(mail_db):
    email_store.enqueue_email(
        event="test_message",
        to_recipients="admin@example.com",
        subject="Subject A",
        body_text="Text A",
        db_path=mail_db,
    )
    batch = email_store.claim_next_batch(limit=5, db_path=mail_db)
    assert len(batch) == 1
    item = batch[0]
    assert item["subject"] == "Subject A"

    # Status should now be 'sending'
    st = email_store.get_outbox(db_path=mail_db)[0]
    assert st["status"] == "sending"

    # Mark sent
    email_store.mark_sent(item["id"], db_path=mail_db)
    st = email_store.get_outbox(db_path=mail_db)[0]
    assert st["status"] == "sent"
    assert st["sent_at"] is not None


def test_retry_and_terminal_failed(mail_db):
    res = email_store.enqueue_email(
        event="test_message",
        to_recipients="admin@example.com",
        subject="Retry Test",
        body_text="Text",
        db_path=mail_db,
    )
    outbox_id = res["id"]

    # Mark retry
    email_store.mark_retry(outbox_id, "Connection refused", next_attempt_in_seconds=60, db_path=mail_db)
    row = email_store.get_outbox(db_path=mail_db)[0]
    assert row["status"] == "queued"
    assert row["attempts"] == 1
    assert "Connection refused" in row["last_error"]
    assert row["next_attempt_at"] is not None

    # Mark terminal failure
    email_store.mark_failed(outbox_id, "Permanent 550 error", db_path=mail_db)
    row = email_store.get_outbox(db_path=mail_db)[0]
    assert row["status"] == "failed"
    assert row["attempts"] == 2
    assert "Permanent 550" in row["last_error"]

    # Requeue
    ok = email_store.requeue_message(outbox_id, db_path=mail_db)
    assert ok is True
    row = email_store.get_outbox(db_path=mail_db)[0]
    assert row["status"] == "queued"
    assert row["next_attempt_at"] is None


def test_get_email_status(mail_db):
    email_store.enqueue_email("evt1", "a@b.com", "S1", "B1", db_path=mail_db)
    res2 = email_store.enqueue_email("evt2", "a@b.com", "S2", "B2", db_path=mail_db)
    email_store.mark_sent(res2["id"], db_path=mail_db)

    status = email_store.get_email_status(db_path=mail_db)
    assert status["queued"] == 1
    assert status["sent"] == 1
    assert status["total"] == 2
    assert status["last_sent_at"] is not None


# ── 4. Providers & Delivery ──────────────────────────────────────────────────

def test_fake_provider():
    provider = FakeEmailProvider()
    msg = EmailMessage(to=["test@example.com"], subject="Hello", body_text="World")

    res = provider.send(msg)
    assert res.success is True
    assert len(provider.sent_messages) == 1
    assert provider.sent_messages[0].subject == "Hello"

    # Simulate failure
    provider.fail_next = True
    provider.failure_error = "Server unavailable"
    res_fail = provider.send(msg)
    assert res_fail.success is False
    assert res_fail.error == "Server unavailable"


def test_console_provider():
    provider = ConsoleEmailProvider()
    msg = EmailMessage(to=["test@example.com"], subject="Dev Subject", body_text="Dev Body")
    res = provider.send(msg)
    assert res.success is True


def test_smtp_provider_validation():
    provider = SMTPEmailProvider(host="invalid.host.local", port=587, timeout=1.0)
    msg_empty = EmailMessage(to=[], subject="Test", body_text="Test")
    res = provider.send(msg_empty)
    assert res.success is False
    assert "No recipient" in res.error

    # Connecting to non-routable port should fail gracefully
    msg_valid = EmailMessage(to=["user@example.com"], subject="Test", body_text="Test")
    res_fail = provider.send(msg_valid)
    assert res_fail.success is False
    assert res_fail.error is not None


# ── 5. Templates & Rendering ─────────────────────────────────────────────────

def test_template_rendering_pin_reset():
    subj, text, html_content = render_event(
        "pin_reset_requested",
        {"name": "John Doe", "note": "Locked out after 3 tries"},
        app_url="http://hub.local",
    )
    assert "John Doe" in subj
    assert "John Doe" in text
    assert "Locked out after 3 tries" in text
    assert "<html" in html_content
    assert "http://hub.local" in html_content


def test_template_rendering_queue_needs_review():
    subj, text, html_content = render_event(
        "queue_needs_review",
        {"row_id": 142, "transaction_type": "receiving", "employee_name": "Bob", "error": "Part not found"},
    )
    assert "#142" in subj
    assert "receiving" in text
    assert "Part not found" in text
    assert "CHICAGO" in html_content


def test_template_rendering_hub_degraded_and_recovered():
    s_deg, t_deg, h_deg = render_event("hub_degraded", {"reason": "MS Access locked"})
    assert "DEGRADED" in s_deg
    assert "MS Access locked" in t_deg

    s_rec, t_rec, h_rec = render_event("hub_recovered", {})
    assert "Recovered" in s_rec
    assert "OK" in t_rec


# ── 6. notify() Dispatcher (Fail-Soft Guarantee) ────────────────────────────

def test_notify_disabled_does_nothing(mail_db, monkeypatch):
    monkeypatch.setattr(config, "EMAIL_ENABLED", False)
    email_store.set_setting("enabled", "0", db_path=mail_db)

    ok = notify("pin_reset_requested", {"name": "Bob"}, db_path=mail_db)
    assert ok is False
    rows = email_store.get_outbox(db_path=mail_db)
    assert len(rows) == 0


def test_notify_rule_disabled_does_nothing(mail_db, monkeypatch):
    monkeypatch.setattr(config, "EMAIL_ENABLED", True)
    email_store.set_setting("enabled", "1", db_path=mail_db)
    email_store.set_rule("pin_reset_requested", enabled=False, recipients="boss@example.com", db_path=mail_db)

    ok = notify("pin_reset_requested", {"name": "Bob"}, db_path=mail_db)
    assert ok is False
    rows = email_store.get_outbox(db_path=mail_db)
    assert len(rows) == 0


def test_notify_enqueues_when_enabled(mail_db, monkeypatch):
    monkeypatch.setattr(config, "EMAIL_ENABLED", True)
    email_store.set_setting("enabled", "1", db_path=mail_db)
    email_store.set_rule("pin_reset_requested", enabled=True, recipients="boss@example.com", db_path=mail_db)

    ok = notify("pin_reset_requested", {"name": "Bob", "note": "Forgot PIN"}, db_path=mail_db)
    assert ok is True
    rows = email_store.get_outbox(db_path=mail_db)
    assert len(rows) == 1
    assert "Bob" in rows[0]["subject"]
    assert rows[0]["to_recipients"] == "boss@example.com"


def test_notify_dev_redirect_override(mail_db, monkeypatch):
    monkeypatch.setattr(config, "EMAIL_ENABLED", True)
    monkeypatch.setattr(config, "EMAIL_DEV_REDIRECT", "developer@example.com")
    email_store.set_setting("enabled", "1", db_path=mail_db)
    email_store.set_rule("pin_reset_requested", enabled=True, recipients="boss@example.com", db_path=mail_db)

    ok = notify("pin_reset_requested", {"name": "Bob"}, db_path=mail_db)
    assert ok is True
    rows = email_store.get_outbox(db_path=mail_db)
    assert len(rows) == 1
    # Recipient must be redirected to developer
    assert rows[0]["to_recipients"] == "developer@example.com"


def test_notify_fail_soft_on_corrupt_db(tmp_path):
    # Pass a path that cannot be accessed or causes an error
    bad_path = str(tmp_path / "nonexistent" / "deep" / "uncreatable.db")
    # Must never raise!
    res = notify("pin_reset_requested", {"name": "Alice"}, db_path=bad_path)
    assert res is False


# ── 7. Sender Worker Batch Drain ─────────────────────────────────────────────

def test_send_pending_emails_drains_outbox(mail_db):
    fake = FakeEmailProvider()
    email_store.enqueue_email("evt1", "a@example.com", "Subj 1", "Body 1", db_path=mail_db)
    email_store.enqueue_email("evt2", "b@example.com", "Subj 2", "Body 2", db_path=mail_db)

    res = send_pending_emails(limit=10, provider=fake, db_path=mail_db)
    assert res["processed"] == 2
    assert res["succeeded"] == 2
    assert res["failed"] == 0
    assert len(fake.sent_messages) == 2

    # Status in outbox should be sent
    rows = email_store.get_outbox(status="sent", db_path=mail_db)
    assert len(rows) == 2


def test_send_pending_emails_handles_provider_failure(mail_db):
    fake = FakeEmailProvider()
    fake.fail_next = True
    fake.failure_error = "Rate limit exceeded"

    email_store.enqueue_email("evt1", "a@example.com", "Subj 1", "Body 1", db_path=mail_db)

    res = send_pending_emails(limit=10, provider=fake, db_path=mail_db)
    assert res["processed"] == 1
    assert res["succeeded"] == 0
    assert res["failed"] == 1

    # Should be scheduled for retry
    rows = email_store.get_outbox(db_path=mail_db)
    assert rows[0]["status"] == "queued"
    assert rows[0]["attempts"] == 1
    assert "Rate limit" in rows[0]["last_error"]


# ── 9. Regression: runtime toggle governs the sender; unreadable secrets fail loudly ──

class _OneTickEvent:
    """Stand-in stop event: lets the sender loop run exactly one iteration."""

    def __init__(self):
        self._ticks = 0

    def is_set(self):
        self._ticks += 1
        return self._ticks > 1

    def wait(self, timeout=None):
        return None


def _run_one_loop_tick(monkeypatch, tmp_path, runtime_enabled):
    from mailer import sender

    db_file = str(tmp_path / "loop.db")
    monkeypatch.setattr(config, "QUEUE_DB_PATH", db_file)
    monkeypatch.setattr(config, "EMAIL_ENABLED", True)
    email_store.init_email_db(db_path=db_file)
    email_store.set_setting("enabled", runtime_enabled, db_path=db_file)

    calls = []
    monkeypatch.setattr(sender, "send_pending_emails", lambda limit=10, **kw: calls.append(1) or {"processed": 0, "succeeded": 0, "failed": 0})
    monkeypatch.setattr(sender, "_sender_stop_event", _OneTickEvent())
    sender.email_sender_loop()
    return calls


def test_sender_loop_stops_when_runtime_toggle_off_despite_env_on(monkeypatch, tmp_path):
    assert _run_one_loop_tick(monkeypatch, tmp_path, "0") == []


def test_sender_loop_sends_when_runtime_toggle_on(monkeypatch, tmp_path):
    assert _run_one_loop_tick(monkeypatch, tmp_path, "1") == [1]


def _corrupt_stored_password(db_file):
    conn = sqlite3.connect(db_file)
    with conn:
        conn.execute("UPDATE email_secrets SET value_encrypted = 'dpapi:AAAA' WHERE key = 'smtp_password'")
    conn.close()


def test_decrypt_secret_raises_instead_of_returning_ciphertext():
    with pytest.raises(security.SecretDecryptError):
        security.decrypt_secret("dpapi:AAAA")
    with pytest.raises(security.SecretDecryptError):
        security.decrypt_secret("enc:deadbeefdeadbeef:AAAA")
    assert security.decrypt_secret("legacy-plain") == "legacy-plain"


def test_unreadable_password_is_reported_and_send_fails_clearly(mail_db, monkeypatch):
    from mailer import sender

    email_store.set_secret("smtp_password", "real-pw", db_path=mail_db)
    email_store.set_setting("provider", "smtp", db_path=mail_db)
    assert email_store.secret_unreadable("smtp_password", db_path=mail_db) is False

    _corrupt_stored_password(mail_db)
    assert email_store.secret_unreadable("smtp_password", db_path=mail_db) is True

    provider = sender.get_active_provider(db_path=mail_db)
    result = provider.send(EmailMessage(to=["a@example.com"], subject="s", body_text="b"))
    assert result.success is False
    assert "re-enter the password" in result.error.lower()
    assert "dpapi" not in result.error.lower()


def test_unreadable_password_never_used_as_smtp_password(mail_db, monkeypatch):
    from mailer import sender

    monkeypatch.setattr(config, "EMAIL_ENABLED", True)
    email_store.set_setting("enabled", "1", db_path=mail_db)
    email_store.set_rule("hub_degraded", enabled=True, recipients="a@example.com", db_path=mail_db)
    email_store.set_secret("smtp_password", "real-pw", db_path=mail_db)
    _corrupt_stored_password(mail_db)

    assert notify("hub_degraded", {"reason": "x"}, db_path=mail_db) is True
    res = send_pending_emails(limit=5, db_path=mail_db)
    assert res == {"processed": 1, "succeeded": 0, "failed": 1}
    row = email_store.get_outbox(db_path=mail_db)[0]
    assert row["status"] == "queued" and row["attempts"] == 1
    assert "re-enter the password" in row["last_error"].lower()


# ── 10. Dev redirect set on the Email page is honoured ──────────────────────

def test_notify_honours_dashboard_dev_redirect(mail_db, monkeypatch):
    monkeypatch.setattr(config, "EMAIL_ENABLED", True)
    monkeypatch.setattr(config, "EMAIL_DEV_REDIRECT", "")
    email_store.set_setting("enabled", "1", db_path=mail_db)
    email_store.set_setting("dev_redirect", "tester@example.com", db_path=mail_db)
    email_store.set_rule("pin_reset_requested", enabled=True, recipients="boss@example.com", db_path=mail_db)

    assert notify("pin_reset_requested", {"name": "Bob"}, db_path=mail_db) is True
    assert email_store.get_outbox(db_path=mail_db)[0]["to_recipients"] == "tester@example.com"


def test_blank_saved_dev_redirect_turns_env_redirect_off(mail_db, monkeypatch):
    from mailer.notify import active_dev_redirect

    monkeypatch.setattr(config, "EMAIL_DEV_REDIRECT", "developer@example.com")
    assert active_dev_redirect(db_path=mail_db) == "developer@example.com"  # nothing saved: env applies
    email_store.set_setting("dev_redirect", "", db_path=mail_db)
    assert active_dev_redirect(db_path=mail_db) == ""  # admin cleared it on the page
