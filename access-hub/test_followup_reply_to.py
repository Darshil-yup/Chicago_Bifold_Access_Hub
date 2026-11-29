"""
Quote follow-up emails: where do customers' replies go?

The follow-ups are sent through a mailbox (sender profile). Its From address can be a person's
own mailbox, so the Quotes page shows, and lets the office change, the Reply-To of that mailbox.
"""
from __future__ import annotations

import smtplib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import dashboard_auth
from main import app
from mailer import email_store, reminder_store, sender
from mailer.provider import EmailMessage
from mailer.smtp_provider import SMTPEmailProvider

client = TestClient(app)
URL = "/api/inquiries/reminders/settings"


@pytest.fixture
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    q_file = tmp_path / "queue.db"
    monkeypatch.setattr("config.QUEUE_DB_PATH", str(q_file))
    monkeypatch.setattr("config.EMAIL_REPLY_TO", "")
    reminder_store.init_reminder_db(str(q_file))
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"user": "admin"}
    yield str(q_file)
    app.dependency_overrides.clear()


def _profile(label="Darshil", from_address="developer@example.com", reply_to="", default=False):
    return reminder_store.save_sender_profile({
        "label": label, "display_name": label, "from_address": from_address, "reply_to": reply_to,
        "smtp_host": "smtp.gmail.com", "smtp_port": 587, "smtp_security": "starttls",
        "smtp_username": from_address, "daily_cap": 7, "is_default": default, "enabled": True,
    })


def test_get_reports_from_address_when_no_reply_to_anywhere(db):
    pid = _profile(default=True)
    s = client.get(URL, params={"sender_profile_id": pid}).json()
    assert s["from_address"] == "developer@example.com"
    assert s["reply_to"] == ""
    assert s["replies_go_to"] == "developer@example.com"
    assert s["replies_go_to_from"] is True
    assert s["master_enabled"] == "1"          # the existing keys are still there


def test_get_uses_profile_reply_to(db):
    pid = _profile(reply_to="quotes@chicagobifold.com", default=True)
    s = client.get(URL, params={"sender_profile_id": pid}).json()
    assert s["reply_to"] == "quotes@chicagobifold.com"
    assert s["replies_go_to"] == "quotes@chicagobifold.com"
    assert s["replies_go_to_from"] is False


def test_get_falls_back_to_system_reply_to(db):
    pid = _profile(default=True)
    email_store.set_setting("reply_to", "office@chicagobifold.com")
    s = client.get(URL, params={"sender_profile_id": pid}).json()
    assert s["reply_to"] == ""
    assert s["replies_go_to"] == "office@chicagobifold.com"
    assert s["replies_go_to_from"] is False


def test_get_without_profile_id_uses_the_default_profile(db):
    for p in reminder_store.get_sender_profiles():
        reminder_store.delete_sender_profile(p["id"])
    _profile(label="Other", from_address="other@x.com")
    _profile(label="Main", from_address="main@x.com", reply_to="r@x.com", default=True)
    s = client.get(URL).json()
    assert s["from_address"] == "main@x.com"
    assert s["replies_go_to"] == "r@x.com"


def test_put_saves_reply_to_on_selected_profile_only(db):
    a = _profile(label="A", from_address="a@x.com", default=True)
    b = _profile(label="B", from_address="b@x.com", reply_to="keep@x.com")
    r = client.put(URL, json={"reply_to": "quotes@chicagobifold.com", "sender_profile_id": a})
    assert r.status_code == 200
    body = r.json()
    assert body["settings"]["replies_go_to"] == "quotes@chicagobifold.com"
    pa, pb = reminder_store.get_sender_profile(a), reminder_store.get_sender_profile(b)
    assert pa["reply_to"] == "quotes@chicagobifold.com"
    assert pb["reply_to"] == "keep@x.com"
    # the rest of the mailbox is unchanged
    assert (pa["from_address"], pa["smtp_host"], pa["smtp_username"], pa["daily_cap"], pa["is_default"]) == \
        ("a@x.com", "smtp.gmail.com", "a@x.com", 7, 1)


def test_put_defaults_to_the_default_profile(db):
    for p in reminder_store.get_sender_profiles():
        reminder_store.delete_sender_profile(p["id"])
    a = _profile(label="A", from_address="a@x.com", default=True)
    b = _profile(label="B", from_address="b@x.com")
    assert client.put(URL, json={"reply_to": "q@x.com"}).status_code == 200
    assert reminder_store.get_sender_profile(a)["reply_to"] == "q@x.com"
    assert reminder_store.get_sender_profile(b)["reply_to"] == ""


def test_put_rejects_invalid_address(db):
    pid = _profile(reply_to="old@x.com", default=True)
    r = client.put(URL, json={"reply_to": "not an address", "sender_profile_id": pid})
    assert 400 <= r.status_code < 500
    assert reminder_store.get_sender_profile(pid)["reply_to"] == "old@x.com"


def test_put_empty_clears_reply_to(db):
    pid = _profile(reply_to="old@x.com", default=True)
    r = client.put(URL, json={"reply_to": "", "sender_profile_id": pid})
    assert r.status_code == 200
    assert reminder_store.get_sender_profile(pid)["reply_to"] == ""
    assert r.json()["settings"]["replies_go_to_from"] is True


def test_put_without_reply_to_leaves_it_alone(db):
    pid = _profile(reply_to="old@x.com", default=True)
    assert client.put(URL, json={"default_cc": "a@x.com"}).status_code == 200
    assert reminder_store.get_sender_profile(pid)["reply_to"] == "old@x.com"


class _FakeSMTP:
    sent = []

    def __init__(self, *a, **k): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def ehlo(self): pass
    def starttls(self): pass
    def login(self, *a): pass
    def send_message(self, msg): _FakeSMTP.sent.append(msg)


def _send_through_mailbox(pid, db_path, monkeypatch):
    _FakeSMTP.sent = []
    monkeypatch.setattr(smtplib, "SMTP", _FakeSMTP)
    row = {"sender_profile_id": pid}
    provider = sender._resolve_row_provider(row, None, db_path=db_path)
    res = provider.send(EmailMessage(to=["cust@example.com"], subject="s", body_text="t",
                                     from_address="developer@example.com"))
    assert res.success, res.error
    return _FakeSMTP.sent[0]


def test_sent_follow_up_carries_the_profile_reply_to_header(db, monkeypatch):
    pid = _profile(reply_to="quotes@chicagobifold.com", default=True)
    msg = _send_through_mailbox(pid, db, monkeypatch)
    assert msg["Reply-To"] == "quotes@chicagobifold.com"


def test_sent_follow_up_uses_system_reply_to_when_profile_has_none(db, monkeypatch):
    pid = _profile(default=True)
    email_store.set_setting("reply_to", "office@chicagobifold.com")
    msg = _send_through_mailbox(pid, db, monkeypatch)
    assert msg["Reply-To"] == "office@chicagobifold.com"


def test_sent_follow_up_without_any_reply_to_has_no_header(db, monkeypatch):
    pid = _profile(default=True)
    msg = _send_through_mailbox(pid, db, monkeypatch)
    assert msg["Reply-To"] is None
