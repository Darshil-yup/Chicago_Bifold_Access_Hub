"""Upload a mail template made elsewhere (Outlook .oft, .html, .txt), view it, keep the original."""
import base64
import os

import pytest
from fastapi.testclient import TestClient

import config
import dashboard_auth
import database
import oft_import
from main import app
from Timesheet import db as tdb
from mailer import email_store, reminder_store

client = TestClient(app)
SAMPLE_OFT = r"D:\Happy Halloween.oft"


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    test_db = str(tmp_path / "t.db")
    monkeypatch.setattr(config, "QUEUE_DB_PATH", test_db)
    monkeypatch.setattr(config, "EMAIL_ENABLED", False)
    monkeypatch.setattr(database, "DB_PATH", test_db)
    monkeypatch.setattr(tdb, "DB_PATH", tmp_path / "timesheet.db")
    database.init_db()
    email_store.init_email_db(db_path=test_db)
    reminder_store.init_reminder_db(test_db)
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"user": "admin"}
    yield
    app.dependency_overrides.clear()


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def test_an_html_file_is_read_with_its_title_as_the_subject():
    html = b"<html><head><title>Happy Diwali {customer_name}</title></head><body><p>Dear {customer_name},</p><p>Best wishes</p></body></html>"
    r = client.post("/api/email/message-templates/import", json={"filename": "diwali.html", "data": _b64(html)})
    assert r.status_code == 200
    d = r.json()
    assert d["subject"] == "Happy Diwali {customer_name}" and "Dear {customer_name}" in d["body_text"] and "<p>Best wishes</p>" in d["body_html"]


def test_a_text_file_with_a_subject_line_becomes_html_too():
    r = client.post("/api/email/message-templates/import", json={"filename": "t.txt", "data": _b64(b"Subject: Hello\n\nLine one\n\nLine two")})
    d = r.json()
    assert d["subject"] == "Hello" and "<p>Line one</p>" in d["body_html"]


def test_a_file_that_is_not_a_template_is_refused_cleanly():
    r = client.post("/api/email/message-templates/import", json={"filename": "x.oft", "data": _b64(b"not an outlook file")})
    assert r.status_code == 422


def test_saving_keeps_the_original_and_view_shows_it():
    html = b"<html><body><p>Hi {customer_name}</p></body></html>"
    r = client.post("/api/email/message-templates/import", json={"filename": "greet.html", "data": _b64(html), "save": True, "name": "Greeting"})
    assert r.status_code == 200 and r.json()["saved"]
    tid = r.json()["id"]
    t = client.get(f"/api/email/message-templates/{tid}").json()
    assert t["name"] == "Greeting" and "Hi {customer_name}" in t["body_text"]
    assert "Hi {customer_name}" in client.get(f"/api/email/message-templates/{tid}/view").text
    assert client.get(f"/api/email/message-templates/{tid}/original").content == html
    assert client.delete(f"/api/email/message-templates/{tid}").status_code == 200
    assert client.get(f"/api/email/message-templates/{tid}/original").status_code == 404


@pytest.mark.skipif(not os.path.exists(SAMPLE_OFT), reason="the sample Outlook template is not on this PC")
def test_an_outlook_template_gives_its_subject_html_and_picture():
    got = oft_import.parse_template_file("Happy Halloween.oft", open(SAMPLE_OFT, "rb").read())
    assert got["subject"] == "Happy Halloween" and got["html"] and got["images"][0]["mime"] == "image/png"
    assert "data:image/png;base64," in oft_import.inline_images(got["html"], got["images"])
    assert "cid:" not in oft_import.clean_html(got["html"]) and "<img" not in oft_import.clean_html(got["html"]).lower()


@pytest.mark.skipif(not os.path.exists(SAMPLE_OFT), reason="the sample Outlook template is not on this PC")
def test_the_picture_of_a_saved_outlook_template_is_attached_when_the_mail_is_sent(monkeypatch):
    raw = open(SAMPLE_OFT, "rb").read()
    r = client.post("/api/email/message-templates/import", json={"filename": "h.oft", "data": _b64(raw), "save": True, "name": "Halloween"})
    d = r.json()
    tid = d["id"]
    assert f"cid:tplimg-{tid}-1" in d["body_html"] and "image001.png@" not in d["body_html"]
    assert oft_import.find_image(tid, 1) is not None

    import smtplib
    from mailer.provider import EmailMessage
    from mailer.smtp_provider import SMTPEmailProvider
    sent = {}

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def ehlo(self): pass
        def starttls(self): pass
        def login(self, *a): pass
        def send_message(self, msg, *a, **k): sent["msg"] = msg
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    res = SMTPEmailProvider("smtp.test", 587, use_tls=False).send(EmailMessage(to=["a@b.com"], subject="s", body_text="t", body_html=d["body_html"]))
    assert res.success
    parts = [p for p in sent["msg"].walk() if p.get_content_type() == "image/png"]
    assert parts and parts[0]["Content-ID"] == f"<tplimg-{tid}-1>"
    client.delete(f"/api/email/message-templates/{tid}")
    assert oft_import.find_image(tid, 1) is None
