"""
Branded follow-up email and the customer's answer page.

Covers: the email carries one signed link per answer plus an unsubscribe link, the logo is
embedded, a link cannot be forged or reused for another purpose, opening a link (GET) never
changes anything, and each answer has the right effect on the reminder schedule.
"""
from __future__ import annotations

import datetime as dt
import re
import sys
from email import message_from_bytes
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import dashboard_auth
import mirror.store
from main import app
from mailer import email_store, followup_email, quote_response, reminder_scheduler, reminder_store
from mailer.action_token import generate_action_token, verify_action_token
from mailer.fake_provider import FakeEmailProvider
from mailer.provider import EmailMessage
from mailer.sender import set_test_provider
from mailer.smtp_provider import SMTPEmailProvider
from mirror.store import MirrorStore

UTC = dt.timezone.utc
MONDAY_10AM_CHICAGO = dt.datetime(2026, 10, 5, 15, 0, tzinfo=UTC)
BASE = "http://hub.test"
EMAIL = "demondense31@gmail.com"

client = TestClient(app)


def _inquiry():
    return {
        "inquiry_id": 3314, "inquiry_number": "2026-1008-01", "customer_id": 5063,
        "customer_name": "Darshil Amalkar", "customer_company": "Darshil Test Glazing (MOCK)",
        "customer_email": EMAIL, "status_id": 5, "inquiry_status": 5, "status_name": "Quote Submitted",
        "job_site_name": "Lakeview Residence", "project_info": "3 Bifold Doors 120x96",
        "inquiry_date": "2026-10-08", "recorded_by": "Darshil",
    }


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db = str(tmp_path / "q.db")
    monkeypatch.setattr("config.QUEUE_DB_PATH", db)
    monkeypatch.setattr(sys.modules["mailer.notify"], "email_base_url", lambda: BASE)
    reminder_store.init_reminder_db(db_path=db)
    email_store.set_setting("enabled", "1", db_path=db)
    m = MirrorStore(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    monkeypatch.setattr(mirror.store, "_singleton", m)
    m.replace_inquiries([_inquiry()])
    fake = FakeEmailProvider()
    set_test_provider(fake)
    yield {"db": db, "fake": fake}
    set_test_provider(None)


def _series(db, **extra):
    data = {
        "inquiry_number": "2026-1008-01", "customer_id": 5063, "customer_name": "Darshil Amalkar",
        "recipient_email": EMAIL, "frequency": "weekly", "max_count": 0, "first_due": None,
    }
    data.update(extra)
    return reminder_store.save_followup_series(inquiry_id=3314, data=data, db_path=db)


def _token():
    return quote_response.make_token(3314)


def _post(option, **fields):
    return client.post(f"/notifications/quote/{_token()}", data={"option": option, **fields})


# ── the email ───────────────────────────────────────────────────────────────

def test_email_has_a_link_per_answer_and_an_unsubscribe(env):
    text, page = followup_email.build(
        "Hi Darshil,\n\nHello.\n\n{response_options}\n\nThanks.", {}, base_url=BASE, inquiry_id=3314
    )
    links = re.findall(r'href="([^"]+/notifications/quote/[^"]+)"', page)
    assert {int(l.rsplit("?o=", 1)[1]) for l in links} == set(range(1, 10))
    assert "Unsubscribe" in page and "?o=7" in page
    assert "cid:cb-logo" in page
    assert "Unsubscribe from these follow-ups: " + BASE in text
    # the text around the marker keeps its order: greeting, options, closing
    assert text.index("Hello.") < text.index("Choose one, it takes a second") < text.index("Thanks.")


def test_email_without_a_public_address_has_no_dead_links(env):
    text, page = followup_email.build("Hi,\n\nHello.", {}, base_url="", inquiry_id=3314)
    assert "/notifications/quote/" not in page and "/notifications/quote/" not in text
    assert "Hello." in page


def test_customer_text_is_escaped_in_the_email(env):
    _, page = followup_email.build("Hi <script>alert(1)</script>", {}, base_url=BASE, inquiry_id=3314)
    assert "<script>" not in page


def test_a_template_with_its_own_html_is_sent_as_written(env):
    _, page = followup_email.build("x", {}, base_url=BASE, inquiry_id=3314, custom_html="<p>mine</p>")
    assert page == "<p>mine</p>"


def test_smtp_message_embeds_the_logo(monkeypatch):
    sent = {}

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def ehlo(self): pass
        def starttls(self): pass
        def login(self, *a): pass
        def send_message(self, msg): sent["raw"] = msg.as_bytes()

    monkeypatch.setattr("smtplib.SMTP", FakeSMTP)
    _, page = followup_email.build("Hi", {}, base_url=BASE, inquiry_id=3314)
    res = SMTPEmailProvider(host="h", port=587, use_tls=False).send(
        EmailMessage(to=["a@b.com"], subject="s", body_text="t", body_html=page)
    )
    assert res.success
    msg = message_from_bytes(sent["raw"])
    types = [p.get_content_type() for p in msg.walk()]
    assert "image/png" in types and "text/html" in types
    img = next(p for p in msg.walk() if p.get_content_type() == "image/png")
    assert img["Content-ID"] == "<cb-logo>"


# ── the link ────────────────────────────────────────────────────────────────

def test_token_is_bound_to_its_purpose():
    t = generate_action_token(3314, purpose="quote-response")
    assert verify_action_token(t, purpose="quote-response") == 3314
    assert verify_action_token(t) is None                       # not valid as an admin action link
    assert verify_action_token(generate_action_token(3314)) == 3314
    assert quote_response.verify_token(generate_action_token(3314)) is None


def test_forged_or_expired_link_is_refused(env):
    assert client.get("/notifications/quote/nonsense").status_code == 400
    forged = _token()[:-3] + "abc"
    assert client.post(f"/notifications/quote/{forged}", data={"option": 7}).status_code == 400
    expired = generate_action_token(3314, hours=-1, purpose="quote-response")
    assert client.get(f"/notifications/quote/{expired}").status_code == 400


def test_opening_a_link_changes_nothing(env):
    db = env["db"]
    _series(db)
    for o in range(1, 10):
        assert client.get(f"/notifications/quote/{_token()}?o={o}").status_code == 200
    assert reminder_store.get_followup_series(3314, db_path=db)["status"] == "active"
    assert quote_response.list_responses(3314, db_path=db) == []
    assert not reminder_store.is_do_not_contact(EMAIL, db_path=db)


def test_page_shows_reason_boxes_for_another_supplier(env):
    page = client.get(f"/notifications/quote/{_token()}?o=5").text
    for reason in quote_response.REASONS_SUPPLIER:
        assert f'value="{reason}"' in page
    assert "Installation" in client.get(f"/notifications/quote/{_token()}?o=6").text


# ── what each answer does ───────────────────────────────────────────────────

def test_unsubscribe_adds_do_not_contact_and_stops_the_series(env):
    db = env["db"]
    _series(db)
    r = _post(7, note="too many emails")
    assert r.status_code == 200 and "unsubscribed" in r.text.lower()
    assert reminder_store.is_do_not_contact(EMAIL, db_path=db)
    s = reminder_store.get_followup_series(3314, db_path=db)
    assert s["status"] == "stopped" and s["next_due"] is None
    saved = quote_response.list_responses(3314, db_path=db)[0]
    assert saved["option_key"] == 7 and saved["note"] == "too many emails"


def test_remind_me_in_a_month_moves_the_next_date(env):
    db = env["db"]
    _series(db)
    quote_response.record_response(
        3314, 2, now=MONDAY_10AM_CHICAGO, inquiry_number="2026-1008-01", db_path=db
    )
    s = reminder_store.get_followup_series(3314, db_path=db)
    due = dt.datetime.strptime(s["next_due"], "%Y-%m-%d %H:%M:%S")
    assert s["status"] == "active"
    assert dt.datetime(2026, 11, 4, 13, 0) <= due <= dt.datetime(2026, 11, 4, 14, 0)  # 8:00 Chicago


def test_remind_me_revives_a_stopped_series(env):
    db = env["db"]
    _series(db)
    reminder_store.stop_followup_series("2026-1008-01", db_path=db)
    quote_response.record_response(3314, 1, now=MONDAY_10AM_CHICAGO, db_path=db)
    assert reminder_store.get_followup_series(3314, db_path=db)["status"] == "active"


@pytest.mark.parametrize("option", [4, 5, 6])
def test_lost_or_on_hold_stops_reminders_and_keeps_the_reason(env, option):
    db = env["db"]
    _series(db)
    _post(option, reason=["Cost", "Lead Time", "Made-up"], note="  went with  X ")
    s = reminder_store.get_followup_series(3314, db_path=db)
    assert s["status"] == "stopped" and "Customer replied" in s["stop_reason"]
    saved = quote_response.list_responses(3314, db_path=db)[0]
    if option == 4:
        assert saved["reasons"] == ""                      # no reason boxes on this one
    else:
        assert saved["reasons"] == "Cost, Lead Time"       # unknown reasons are dropped
    assert saved["note"] == "went with X"
    assert not reminder_store.is_do_not_contact(EMAIL, db_path=db)


def test_revise_request_pauses_for_staff(env):
    db = env["db"]
    _series(db)
    _post(8, note="now 3 panels")
    s = reminder_store.get_followup_series(3314, db_path=db)
    assert s["status"] == "paused" and "revised" in s["stop_reason"]


def test_still_evaluating_keeps_the_schedule(env):
    db = env["db"]
    before = _series(db)
    _post(9)
    after = reminder_store.get_followup_series(3314, db_path=db)
    assert after["status"] == "active" and after["next_due"] == before["next_due"]
    assert len(quote_response.list_responses(3314, db_path=db)) == 1


def test_answer_without_a_schedule_is_still_recorded(env):
    db = env["db"]
    assert _post(2).status_code == 200
    assert quote_response.list_responses(3314, db_path=db)[0]["option_label"] == "Remind me in 1 month"


def test_unknown_option_is_rejected(env):
    assert _post(42).status_code == 400
    assert quote_response.list_responses(3314, db_path=env["db"]) == []


def test_dashboard_reminder_endpoint_lists_the_answers(env, monkeypatch):
    import dashboard_auth
    monkeypatch.setattr(dashboard_auth, "auth_state", lambda request: {"allowed": True})
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: None
    try:
        _post(5, reason=["Cost"])
        data = client.get("/api/inquiries/2026-1008-01/reminder").json()
        assert data["responses"][0]["option_key"] == 5 and data["responses"][0]["reasons"] == "Cost"
    finally:
        app.dependency_overrides.pop(dashboard_auth.require_dashboard, None)


# ── a real send carries the buttons ─────────────────────────────────────────

def test_a_reminder_that_goes_out_carries_the_answer_links(env):
    db = env["db"]
    email_store.set_setting("dev_redirect", "", db_path=db)
    _series(db, first_due="2026-10-05")
    reminder_scheduler.dispatch_due_reminders(db_path=db, now_dt=MONDAY_10AM_CHICAGO)
    row = email_store.get_outbox(db_path=db)[0]
    assert "/notifications/quote/" in row["body_html"] and "cid:cb-logo" in row["body_html"]
    assert "Remind me in 1 week" in row["body_text"]
    assert "{response_options}" not in row["body_text"]


def test_old_default_template_text_is_upgraded_but_edited_ones_are_not(tmp_path):
    db = str(tmp_path / "t.db")
    reminder_store.init_reminder_db(db_path=db)
    conn = reminder_store.get_connection(db)
    with conn:
        conn.execute("UPDATE message_templates SET body_text = ?", (reminder_store._LEGACY_DEFAULT_BODY,))
    conn.close()
    reminder_store.init_reminder_db(db_path=db)
    assert "{response_options}" in reminder_store.get_default_template(db_path=db)["body_text"]

    conn = reminder_store.get_connection(db)
    with conn:
        conn.execute("UPDATE message_templates SET body_text = 'my own words'")
    conn.close()
    reminder_store.init_reminder_db(db_path=db)
    assert reminder_store.get_default_template(db_path=db)["body_text"] == "my own words"


# ── editable layout, follow-up address, standalone page ─────────────────────

def test_layout_file_is_honoured_and_its_comment_is_not_sent(env, tmp_path, monkeypatch):
    f = tmp_path / "email_layout.html"
    f.write_text("<!-- notes {{BEFORE}} --><html>MINE {{BEFORE}} | {{OPTIONS}} | {{UNSUBSCRIBE}}</html>", encoding="utf-8")
    monkeypatch.setattr(followup_email, "layout_path", lambda: f)
    _, page = followup_email.build("Hello there", {}, base_url=BASE, inquiry_id=3314)
    assert page.startswith("<html>MINE") and "Hello there" in page and "notes" not in page
    assert "?o=7" in page


def test_missing_layout_falls_back_to_the_built_in_one(env, monkeypatch):
    monkeypatch.setattr(followup_email, "layout_path", lambda: None)
    _, page = followup_email.build("Hello there", {}, base_url=BASE, inquiry_id=3314)
    assert "Hello there" in page and "cid:cb-logo" in page and "?o=7" in page


def test_the_shipped_layout_has_every_placeholder():
    text = followup_email.layout_path().read_text(encoding="utf-8")
    for key in ("SUBJECT", "BEFORE", "OPTIONS", "AFTER", "UNSUBSCRIBE", "PHONE", "EMAIL", "SITE"):
        assert "{{" + key + "}}" in text
    _, page = followup_email.build("Hi", {}, base_url=BASE, inquiry_id=3314)
    assert "{{" not in page


def test_followup_address_precedence(monkeypatch):
    import config
    import database
    store = {}
    monkeypatch.setattr(database, "get_setting", lambda k: store.get(k))
    monkeypatch.setattr(config, "FOLLOWUP_PUBLIC_URL", "")
    monkeypatch.setattr(sys.modules["mailer.notify"], "email_base_url", lambda: "https://general.example")
    assert followup_email.followup_base_url() == "https://general.example"
    monkeypatch.setattr(config, "FOLLOWUP_PUBLIC_URL", "https://env.example/")
    assert followup_email.followup_base_url() == "https://env.example"
    store["followup_public_url"] = "https://tunnel.example/"
    assert followup_email.followup_base_url() == "https://tunnel.example"


def test_followup_address_setting_endpoint(monkeypatch):
    import dashboard_auth
    import database
    store = {}
    import main
    monkeypatch.setattr(main, "get_setting", lambda k: store.get(k))
    monkeypatch.setattr(main, "set_setting", lambda k, v: store.__setitem__(k, v))
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"allowed": True}
    try:
        assert client.put("/api/settings/followup-url", json={"followup_url": "https://abc.ngrok-free.app/"}).json() \
            == {"followup_url": "https://abc.ngrok-free.app"}
        got = client.get("/api/settings/followup-url").json()
        assert got["followup_url"] == "https://abc.ngrok-free.app"
        assert set(got) == {"followup_url", "pull_configured", "last_pull"}
        assert client.put("/api/settings/followup-url", json={"followup_url": "http://localhost:8300"}).status_code == 422
        assert client.put("/api/settings/followup-url", json={"followup_url": ""}).json() == {"followup_url": ""}
    finally:
        app.dependency_overrides.pop(dashboard_auth.require_dashboard, None)


def _standalone():
    import importlib.util
    path = Path(__file__).resolve().parent.parent / "followup" / "app.py"
    spec = importlib.util.spec_from_file_location("followup_standalone", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return TestClient(mod.app)


def test_standalone_page_serves_only_what_a_customer_needs(env):
    page = _standalone()
    assert page.get("/health").text == "ok"
    assert page.get("/static/logo.png").headers["content-type"] == "image/png"
    assert page.get(f"/notifications/quote/{_token()}?o=2").status_code == 200
    for hidden in ("/dashboard", "/api/inquiries", "/api/settings/followup-url", "/", "/docs", "/openapi.json",
                   "/notifications/decide", "/api/mirror/refresh"):
        assert page.get(hidden).status_code == 404, hidden


def test_standalone_page_records_into_the_same_database(env):
    page = _standalone()
    r = page.post(f"/notifications/quote/{_token()}", data={"option": 5, "reason": ["Cost"], "note": "cheaper"})
    assert r.status_code == 200
    saved = quote_response.list_responses(3314, db_path=env["db"])[0]
    assert saved["option_key"] == 5 and saved["reasons"] == "Cost" and saved["note"] == "cheaper"


# ── staff notification + bulk actions ───────────────────────────────────────

def _staff_mail(db):
    return email_store.get_outbox(event="customer_quote_response", db_path=db)


def test_customer_answer_emails_the_configured_staff_member(env):
    email_store.set_rule("customer_quote_response", True, "sunil@example.com", db_path=env["db"])
    assert _post(5, reason="Cost").status_code == 200
    mails = _staff_mail(env["db"])
    assert len(mails) == 1 and "sunil@example.com" in mails[0]["to_recipients"]
    assert "2026-1008-01" in mails[0]["subject"]


def test_no_staff_email_when_no_recipient_is_set(env):
    assert _post(5).status_code == 200
    assert _staff_mail(env["db"]) == []


def test_bulk_disable_stops_selected_schedules_and_skips_the_rest(env):
    _series(env["db"])
    r = client.post("/api/inquiries/reminders/bulk-action",
                    json={"inquiry_ids": [3314, 999999], "action": "stop"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["done_count"] == 1 and body["skipped_count"] == 1


def test_bulk_enable_pause_resume_disable_roundtrip(env):
    def act(action):
        r = client.post("/api/inquiries/reminders/bulk-action", json={"inquiry_ids": [3314], "action": action})
        assert r.status_code == 200, r.text
        return r.json()

    r = client.post("/api/inquiries/reminders/bulk", json={"inquiry_ids": [3314, 424242], "frequency": "weekly"})
    assert r.status_code == 200 and r.json()["enabled_count"] == 1 and r.json()["skipped_count"] == 1
    assert reminder_store.get_followup_series(3314, db_path=env["db"])["status"] == "active"
    assert act("pause")["done_count"] == 1
    assert reminder_store.get_followup_series(3314, db_path=env["db"])["status"] == "paused"
    assert act("resume")["done_count"] == 1
    assert reminder_store.get_followup_series(3314, db_path=env["db"])["status"] == "active"
    assert act("stop")["done_count"] == 1
    assert reminder_store.get_followup_series(3314, db_path=env["db"])["status"] == "stopped"


def test_bulk_enable_and_resume_can_choose_the_message_template(env):
    db = env["db"]
    t1 = reminder_store.save_template({"kind": "quote_followup", "name": "Short note", "subject": "S", "body_text": "Hi {customer_name}", "is_default": False}, db_path=db)
    t2 = reminder_store.save_template({"kind": "quote_followup", "name": "Long note", "subject": "L", "body_text": "Hello again", "is_default": False}, db_path=db)
    other = reminder_store.save_template({"kind": "invoice_reminder", "name": "Invoice", "subject": "I", "body_text": "Pay", "is_default": False}, db_path=db)

    r = client.post("/api/inquiries/reminders/bulk", json={"inquiry_ids": [3314], "frequency": "weekly", "template_id": t1})
    assert r.status_code == 200 and r.json()["enabled_count"] == 1, r.text
    assert reminder_store.get_followup_series(3314, db_path=db)["template_id"] == t1

    # only quote follow-up templates can be chosen, and a missing one is refused before anything changes
    assert client.post("/api/inquiries/reminders/bulk", json={"inquiry_ids": [3314], "template_id": other}).status_code == 422
    assert client.post("/api/inquiries/reminders/bulk", json={"inquiry_ids": [3314], "template_id": 987654}).status_code == 422
    assert reminder_store.get_followup_series(3314, db_path=db)["template_id"] == t1

    act = lambda **kw: client.post("/api/inquiries/reminders/bulk-action", json={"inquiry_ids": [3314], **kw})  # noqa: E731
    assert act(action="pause").status_code == 200
    r = act(action="resume")                                           # no template field: each quote keeps its own
    assert r.status_code == 200 and reminder_store.get_followup_series(3314, db_path=db)["template_id"] == t1
    assert act(action="pause").status_code == 200
    r = act(action="resume", change_template=True, template_id=t2)
    assert r.status_code == 200 and r.json()["done_count"] == 1
    s = reminder_store.get_followup_series(3314, db_path=db)
    assert s["template_id"] == t2 and s["status"] == "active"
    assert act(action="resume", change_template=True, template_id=None).status_code == 200      # back to the default template
    assert reminder_store.get_followup_series(3314, db_path=db)["template_id"] is None
    assert act(action="pause", change_template=True, template_id=t1).status_code == 422          # only resuming can change it
    assert act(action="resume", change_template=True, template_id=other).status_code == 422


def _more_quotes(env):
    """Three more quotes: 4001 (newer, same customer address as 3314, written in capitals), 4002 (older, same address) and 4003 (another customer)."""
    base = _inquiry()
    mirror.store.mirror_store().replace_inquiries([
        base,
        {**base, "inquiry_id": 4001, "inquiry_number": "2026-1020-01", "inquiry_date": "2026-10-20", "customer_email": EMAIL.upper()},
        {**base, "inquiry_id": 4002, "inquiry_number": "2026-0901-01", "inquiry_date": "2026-09-01"},
        {**base, "inquiry_id": 4003, "inquiry_number": "2026-1015-01", "inquiry_date": "2026-10-15", "customer_email": "other@example.com", "customer_id": 6001},
    ])


def test_bulk_enable_gives_one_reminder_per_customer_address_to_the_latest_quote(env):
    _more_quotes(env)
    r = client.post("/api/inquiries/reminders/bulk", json={"inquiry_ids": [3314, 4001, 4002, 4003], "frequency": "weekly"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["enabled_count"] == 2 and body["duplicate_count"] == 2 and body["skipped_count"] == 2
    assert reminder_store.get_followup_series(4001, db_path=env["db"])["status"] == "active"          # the latest quote of that address
    assert reminder_store.get_followup_series(3314, db_path=env["db"]) is None
    assert reminder_store.get_followup_series(4002, db_path=env["db"]) is None
    assert reminder_store.get_followup_series(4003, db_path=env["db"])["status"] == "active"
    assert any("2026-1020-01" in e for e in body["errors"])                                           # the message names the quote that owns the address


def test_bulk_enable_can_keep_every_quote_when_the_switch_is_off(env):
    _more_quotes(env)
    r = client.post("/api/inquiries/reminders/bulk", json={"inquiry_ids": [3314, 4001, 4002], "skip_duplicate_emails": False})
    assert r.json()["enabled_count"] == 3 and r.json()["duplicate_count"] == 0


def test_bulk_enable_skips_an_address_that_already_has_an_active_schedule_on_another_quote(env):
    _more_quotes(env)
    reminder_store.save_followup_series(inquiry_id=4001, data={"inquiry_number": "2026-1020-01", "customer_id": 5063, "customer_name": "x",
                                                                "recipient_email": EMAIL, "frequency": "weekly", "max_count": 0}, db_path=env["db"])
    r = client.post("/api/inquiries/reminders/bulk", json={"inquiry_ids": [3314, 4002]})              # 4001 is not in the selection but already sends
    assert r.json()["enabled_count"] == 0 and r.json()["duplicate_count"] == 2
    assert reminder_store.get_followup_series(3314, db_path=env["db"]) is None


def test_a_quote_that_already_sends_keeps_its_place_in_a_bulk_enable(env):
    _more_quotes(env)
    reminder_store.save_followup_series(inquiry_id=4002, data={"inquiry_number": "2026-0901-01", "customer_id": 5063, "customer_name": "x",
                                                                "recipient_email": EMAIL, "frequency": "weekly", "max_count": 0}, db_path=env["db"])
    r = client.post("/api/inquiries/reminders/bulk", json={"inquiry_ids": [4001, 4002]})              # the older one already sends: it keeps the address
    assert r.json()["enabled_count"] == 1 and r.json()["duplicate_count"] == 1
    assert reminder_store.get_followup_series(4001, db_path=env["db"]) is None


def test_bulk_resume_resumes_only_the_latest_quote_of_an_address(env):
    _more_quotes(env)
    client.post("/api/inquiries/reminders/bulk", json={"inquiry_ids": [3314, 4001, 4002, 4003], "skip_duplicate_emails": False})
    client.post("/api/inquiries/reminders/bulk-action", json={"inquiry_ids": [3314, 4001, 4002, 4003], "action": "pause"})
    r = client.post("/api/inquiries/reminders/bulk-action", json={"inquiry_ids": [3314, 4001, 4002, 4003], "action": "resume"})
    body = r.json()
    assert body["done_count"] == 2 and body["duplicate_count"] == 2
    status = lambda i: reminder_store.get_followup_series(i, db_path=env["db"])["status"]  # noqa: E731
    assert (status(4001), status(4003), status(3314), status(4002)) == ("active", "active", "paused", "paused")
    r = client.post("/api/inquiries/reminders/bulk-action", json={"inquiry_ids": [3314], "action": "resume"})          # 4001 now owns the address
    assert r.json()["done_count"] == 0 and r.json()["duplicate_count"] == 1
    r = client.post("/api/inquiries/reminders/bulk-action", json={"inquiry_ids": [3314], "action": "resume", "skip_duplicate_emails": False})
    assert r.json()["done_count"] == 1 and status(3314) == "active"


def test_bulk_action_rejects_unknown_action_and_empty_selection(env):
    assert client.post("/api/inquiries/reminders/bulk-action", json={"inquiry_ids": [3314], "action": "delete"}).status_code == 422
    assert client.post("/api/inquiries/reminders/bulk-action", json={"inquiry_ids": [], "action": "stop"}).status_code == 422


def test_ids_endpoint_returns_every_match_without_paging(env):
    d = client.get("/api/inquiries/ids", params={"status": "5"}).json()
    assert d["ids"] == [3314] and d["total"] == 1
    assert client.get("/api/inquiries/ids", params={"status": "9"}).json()["ids"] == []


def test_refresh_is_throttled_and_reads_access_live(env, monkeypatch):
    import inquiry_routes
    calls = []
    monkeypatch.setattr("mirror.refresh.refresh_inquiries", lambda *a, **k: calls.append(1) or 7)
    monkeypatch.setattr(inquiry_routes, "_inq_refreshed_at", 0.0)
    first = client.post("/api/inquiries/refresh").json()
    again = client.post("/api/inquiries/refresh").json()
    forced = client.post("/api/inquiries/refresh", params={"force": "true"}).json()
    assert first["refreshed"] is True and first["count"] == 7
    assert again["refreshed"] is False            # inside the throttle window
    assert forced["refreshed"] is True and len(calls) == 2


def test_refresh_reports_access_failure(env, monkeypatch):
    import inquiry_routes
    def boom(*a, **k):
        raise RuntimeError("file locked")
    monkeypatch.setattr("mirror.refresh.refresh_inquiries", boom)
    r = client.post("/api/inquiries/refresh", params={"force": "true"})
    assert r.status_code == 502 and "file locked" in r.text


# ── status list reads like Access; bi-weekly default ────────────────────────

ACCESS_STATUSES = [(1, "To be Contacted"), (2, "Pending Information"), (3, "Ready to Quote"), (4, "Quote Progressing"),
                   (5, "Quote Submitted"), (6, "Deposit Received"), (7, "Drawing Approved"), (8, "Dep. & Drg. Apr. Rcvd."),
                   (9, "Not Required"), (10, "Project Completed"), (11, "Project Cancelled"), (12, "Project Lost"),
                   (13, "No Response")]


def test_status_filter_lists_every_access_status_in_access_order_with_zero_counts(env):
    store = mirror.store.mirror_store()
    store.set_meta("inquiry_status_lookup", [{"id": i, "name": n} for i, n in ACCESS_STATUSES])
    rows = [_inquiry(), {**_inquiry(), "inquiry_id": 3315, "inquiry_number": "2026-1008-02", "status_id": 9, "status_name": "Not Required"},
            {**_inquiry(), "inquiry_id": 3316, "inquiry_number": "2026-1008-03", "status_id": 0, "status_name": ""}]
    store.replace_inquiries(rows)

    got = client.get("/api/inquiries/filters").json()["statuses"]
    assert [(s["status_id"], s["status_name"]) for s in got[:13]] == ACCESS_STATUSES      # Access's order, all 13
    counts = {s["status_id"]: s["count"] for s in got}
    assert counts[5] == 1 and counts[9] == 1 and counts[1] == 0 and counts[13] == 0       # unused ones are listed too
    assert got[-1] == {"status_id": "none", "status_name": "(No status)", "count": 1}      # blank status in Access

    assert [r["inquiry_number"] for r in client.get("/api/inquiries", params={"status": "none"}).json()["items"]] == ["2026-1008-03"]
    assert client.get("/api/inquiries", params={"status": "9"}).json()["total"] == 1


def test_status_filter_still_works_before_the_lookup_has_been_stored(env):
    got = client.get("/api/inquiries/filters").json()["statuses"]
    assert [(s["status_id"], s["status_name"], s["count"]) for s in got] == [(5, "Quote Submitted", 1)]


def test_refresh_stores_the_lookup_lists_for_the_filters(env):
    from mirror import refresh

    class Cur:
        def __init__(self): self.sql = ""
        def execute(self, sql): self.sql = sql
        def fetchall(self):
            if "T_InquiryStatus" in self.sql: return [(1, "To be Contacted"), (5, "Quote Submitted"), (13, "No Response")]
            if "T_InquirySource" in self.sql: return [(2, "Call to Brian"), (1, "Email to Brian")]
            return []
        description = []
    class Conn:
        def cursor(self): return Cur()
        def close(self): pass
    monkey = pytest.MonkeyPatch()
    try:
        monkey.setattr(refresh, "_rows_as_dicts", lambda cur: [])
        refresh.refresh_inquiries(conn_factory=lambda: Conn())
    finally:
        monkey.undo()
    store = mirror.store.mirror_store()
    assert store.get_meta("inquiry_status_lookup") == [{"id": 1, "name": "To be Contacted"}, {"id": 5, "name": "Quote Submitted"}, {"id": 13, "name": "No Response"}]
    assert store.get_meta("inquiry_source_lookup") == [{"id": 1, "name": "Email to Brian"}, {"id": 2, "name": "Call to Brian"}]


def test_reminders_default_to_bi_weekly(env):
    r = client.post("/api/inquiries/reminders/bulk", json={"inquiry_ids": [3314]})
    assert r.status_code == 200 and r.json()["enabled_count"] == 1
    assert reminder_store.get_followup_series(3314, db_path=env["db"])["frequency"] == "bi-weekly"
    # an explicit choice still wins
    client.post("/api/inquiries/reminders/bulk-action", json={"inquiry_ids": [3314], "action": "stop"})
    r = client.post("/api/inquiries/reminders/bulk", json={"inquiry_ids": [3314], "frequency": "monthly"})
    assert reminder_store.get_followup_series(3314, db_path=env["db"])["frequency"] == "monthly"
    assert "bi-weekly" == reminder_store.save_followup_series(inquiry_id=3314, data={
        "inquiry_number": "2026-1008-01", "customer_id": 5063, "customer_name": "x", "recipient_email": EMAIL, "max_count": 0,
    }, db_path=env["db"])["frequency"]


def test_dashboard_defaults_the_frequency_pickers_to_bi_weekly(env):
    html = client.get("/dashboard").text
    assert html.count('<option value="bi-weekly" selected>') == 2        # per-quote panel and bulk modal
    assert 'value="weekly" selected' not in html


def test_filter_options_cover_renamed_and_missing_lookup_entries_and_sources(env):
    store = mirror.store.mirror_store()
    # lookup knows 1 and 5 only; the data uses 5 (known), 12 (since removed from the lookup) and a blank source
    store.set_meta("inquiry_status_lookup", [{"id": 1, "name": "To be Contacted"}, {"id": 5, "name": "Quote Submitted"}])
    store.set_meta("inquiry_source_lookup", [{"id": 1, "name": "Email to Brian"}, {"id": 2, "name": "Call to Brian"}])
    store.replace_inquiries([
        {**_inquiry(), "source_id": 1, "source_name": "Email to Brian"},
        {**_inquiry(), "inquiry_id": 3320, "inquiry_number": "2026-1008-20", "status_id": 12, "status_name": "Project Lost", "source_id": None, "source_name": ""},
    ])
    f = client.get("/api/inquiries/filters").json()
    assert [(s["status_id"], s["status_name"], s["count"]) for s in f["statuses"]] == [
        (1, "To be Contacted", 0), (5, "Quote Submitted", 1), (12, "Project Lost", 1)]      # in use but not in lookup: still listed
    assert [(s["source_id"], s["source_name"], s["count"]) for s in f["sources"]] == [
        (1, "Email to Brian", 1), (2, "Call to Brian", 0), ("none", "(No source)", 1)]
    assert client.get("/api/inquiries", params={"source": "none"}).json()["total"] == 1
    assert client.get("/api/inquiries", params={"source": "2"}).json()["total"] == 0


def test_csv_export_honours_the_id_based_status_filter(env):
    mirror.store.mirror_store().replace_inquiries([_inquiry(), {**_inquiry(), "inquiry_id": 3321, "inquiry_number": "2026-1008-21", "status_id": 9, "status_name": "Not Required"}])
    body = client.get("/api/inquiries/export/csv", params={"status": "9"}).text
    assert "2026-1008-21" in body and "2026-1008-01" not in body
    assert "2026-1008-01" in client.get("/api/inquiries/export/csv", params={"status": "5"}).text


def test_ids_endpoint_accepts_the_new_none_filters(env):
    mirror.store.mirror_store().replace_inquiries([_inquiry(), {**_inquiry(), "inquiry_id": 3322, "inquiry_number": "2026-1008-22", "status_id": 0, "status_name": ""}])
    assert client.get("/api/inquiries/ids", params={"status": "none"}).json()["ids"] == [3322]


# ── partner's view-only copy ────────────────────────────────────────────────

PARTNER = "partner@example.com"


def test_partner_gets_a_copy_with_no_hub_link_and_no_customer_email(env):
    email_store.set_rule("customer_quote_response", True, "sunil@example.com", db_path=env["db"],
                         view_only_recipients=PARTNER)
    _series(env["db"])
    assert _post(5, reason=["Cost"], note="too pricey").status_code == 200
    mails = _staff_mail(env["db"])
    assert len(mails) == 2
    full = next(m for m in mails if "sunil@example.com" in m["to_recipients"])
    copy = next(m for m in mails if PARTNER in m["to_recipients"])
    # the owner's mail is unchanged: customer email and the Hub button
    assert EMAIL in full["body_text"] and BASE in full["body_html"]
    # the partner sees the answer and the note, nothing that opens the Hub or identifies the contact
    assert "Cost" in copy["body_text"] and "too pricey" in copy["body_text"] and "2026-1008-01" in copy["body_text"]
    assert "Darshil Amalkar" in copy["body_text"]
    for blob in (copy["body_text"], copy["body_html"]):
        assert EMAIL not in blob and BASE not in blob and "Open Access Hub" not in blob and "href" not in blob
    assert PARTNER not in full["to_recipients"]


def test_someone_on_both_lists_gets_only_the_full_mail(env):
    email_store.set_rule("customer_quote_response", True, "sunil@example.com", db_path=env["db"],
                         view_only_recipients="Sunil@Example.com, " + PARTNER)
    _post(5)
    mails = _staff_mail(env["db"])
    assert len(mails) == 2
    copy = next(m for m in mails if PARTNER in m["to_recipients"])
    assert "sunil@example.com" not in copy["to_recipients"].lower()


def test_test_mode_sends_both_versions_to_the_test_address_only(env):
    email_store.set_rule("customer_quote_response", True, "sunil@example.com", db_path=env["db"],
                         view_only_recipients=PARTNER)
    email_store.set_setting("dev_redirect", "me@example.com", db_path=env["db"])
    _post(5)
    mails = _staff_mail(env["db"])
    assert len(mails) == 2 and all(m["to_recipients"] == "me@example.com" for m in mails)
    assert sum(1 for m in mails if "href" not in m["body_html"]) == 1


def test_view_only_list_is_rejected_for_alerts_that_carry_approval_links(env):
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"allowed": True}
    try:
        r = client.put("/api/email/rules/pin_reset_requested",
                       json={"enabled": True, "recipients": "a@example.com", "view_only_recipients": PARTNER})
        assert r.status_code == 422
        ok = client.put("/api/email/rules/customer_quote_response",
                        json={"enabled": True, "recipients": "a@example.com", "view_only_recipients": PARTNER})
        assert ok.status_code == 200
        rule = next(x for x in client.get("/api/email/rules").json() if x["event"] == "customer_quote_response")
        assert rule["view_only_recipients"] == PARTNER
        bad = client.put("/api/email/rules/customer_quote_response",
                         json={"enabled": True, "recipients": "a@example.com", "view_only_recipients": "nope"})
        assert bad.status_code == 422
    finally:
        app.dependency_overrides.pop(dashboard_auth.require_dashboard, None)


# ── changing a quote's status from the Hub ──────────────────────────────────

class _FakeAccess:
    def __init__(self, fail=False):
        self.sql, self.fail = [], fail

    def cursor(self):
        return self

    def execute(self, sql, params=()):
        if self.fail:
            raise RuntimeError("database is locked")
        self.sql.append((sql, params))

    def commit(self):
        pass

    def close(self):
        pass


@pytest.fixture
def status_env(env, monkeypatch):
    import access_bridge_test
    import config
    mirror.store._singleton.set_meta("inquiry_status_lookup", [
        {"id": 4, "name": "Quote Progressing"}, {"id": 5, "name": "Quote Submitted"},
        {"id": 12, "name": "Project Lost"}])
    monkeypatch.setattr(config, "ACCESS_DB_PATH", "x.accdb")
    monkeypatch.setattr(config, "TS_WRITE_THROUGH", True)
    fake = _FakeAccess()
    monkeypatch.setattr(access_bridge_test, "get_connection", lambda: fake)
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"allowed": True}
    yield {**env, "access": fake}
    app.dependency_overrides.pop(dashboard_auth.require_dashboard, None)


def test_status_change_writes_access_updates_the_list_and_stops_reminders(status_env):
    _series(status_env["db"])
    r = client.put("/api/inquiries/2026-1008-01/status", json={"status_id": 12})
    assert r.status_code == 200 and r.json()["status_name"] == "Project Lost"
    sql, params = status_env["access"].sql[0]
    assert "UPDATE T_Inquiry SET Inquiry_Status" in sql and params[0] == 12 and params[-1] == 3314
    assert client.get("/api/inquiries/2026-1008-01").json()["status_name"] == "Project Lost"
    assert reminder_store.get_followup_series(3314, db_path=status_env["db"])["status"] == "stopped"


def test_status_back_to_quote_submitted_leaves_reminders_alone(status_env):
    client.put("/api/inquiries/2026-1008-01/status", json={"status_id": 4})
    _series(status_env["db"])
    assert client.put("/api/inquiries/2026-1008-01/status", json={"status_id": 5}).status_code == 200
    assert reminder_store.get_followup_series(3314, db_path=status_env["db"])["status"] == "active"


def test_status_must_exist_in_access_and_failures_change_nothing(status_env, monkeypatch):
    assert client.put("/api/inquiries/2026-1008-01/status", json={"status_id": 999}).status_code == 422
    assert client.put("/api/inquiries/nope/status", json={"status_id": 12}).status_code == 404
    import access_bridge_test
    monkeypatch.setattr(access_bridge_test, "get_connection", lambda: _FakeAccess(fail=True))
    r = client.put("/api/inquiries/2026-1008-01/status", json={"status_id": 12})
    assert r.status_code == 502 and "locked" in r.json()["detail"]
    assert client.get("/api/inquiries/2026-1008-01").json()["status_name"] == "Quote Submitted"


def test_new_wording_buttons_and_upgrade_of_untouched_previous_default(env, tmp_path):
    text, page = followup_email.build(
        reminder_store.DEFAULT_FOLLOWUP_TEMPLATE["body_text"].replace("{response_options}", "{response_options}"),
        {}, base_url=BASE, inquiry_id=3314,
    )
    for label in ("Update my quote", "Still deciding", "On hold or cancelled", "Prefer to talk it through?"):
        assert label in page
    assert "Update my quote: " + BASE in text

    db = str(tmp_path / "up.db")
    reminder_store.init_reminder_db(db_path=db)
    conn = reminder_store.get_connection(db)
    with conn:
        conn.execute("UPDATE message_templates SET body_text = ?, subject = ?",
                     (reminder_store._PREVIOUS_DEFAULT_BODY, reminder_store._PREVIOUS_DEFAULT_SUBJECT))
    conn.close()
    reminder_store.init_reminder_db(db_path=db)
    t = reminder_store.get_default_template(db_path=db)
    assert t["body_text"] == reminder_store.DEFAULT_FOLLOWUP_TEMPLATE["body_text"]
    assert t["subject"] == reminder_store.DEFAULT_FOLLOWUP_TEMPLATE["subject"]


# ── year filter, Do Not Contact page, blank CSV cells ───────────────────────

def _inq(i, number, date, **kw):
    return {**_inquiry(), "inquiry_id": i, "inquiry_number": number, "inquiry_date": date, **kw}


def test_year_filter_and_do_not_contact_scopes(status_env):
    m = mirror.store._singleton
    m.replace_inquiries([_inq(1, "2025-0101-01", "2025-01-01"), _inq(2, "2026-0101-01", "2026-01-01"),
                         _inq(3, "2026-0202-01", "2026-02-02", do_not_contact=1)])
    names = lambda **q: sorted(it["inquiry_number"] for it in m.get_inquiries(**q)["items"])  # noqa: E731
    assert names() == ["2025-0101-01", "2026-0101-01"]                  # the DNC quote is off the list
    assert names(year="2026") == ["2026-0101-01"]
    assert names(dnc="only") == ["2026-0202-01"]
    assert len(names(dnc="all")) == 3
    f = m.get_inquiry_filters()
    assert [(y["year"], y["count"]) for y in f["years"]] == [("2026", 1), ("2025", 1)]
    assert f["summary"]["do_not_contact"] == 1 and f["summary"]["total"] == 2


def test_do_not_contact_writes_access_hides_the_quote_and_stops_reminders(status_env):
    _series(status_env["db"])
    r = client.post("/api/inquiries/dnc", json={"ids": [3314], "dnc": True})
    assert r.status_code == 200 and r.json()["changed"] == 1
    sql, params = status_env["access"].sql[0]
    assert "Do_Not_Contact = ?" in sql and params[0] == 1 and params[-1] == 3314
    assert client.get("/api/inquiries").json()["total"] == 0
    assert client.get("/api/inquiries?dnc=only").json()["total"] == 1
    assert reminder_store.get_followup_series(3314, db_path=status_env["db"])["status"] == "stopped"
    back = client.post("/api/inquiries/dnc", json={"ids": [3314], "dnc": False})
    assert back.status_code == 200 and status_env["access"].sql[-1][1][0] == 0
    assert client.get("/api/inquiries").json()["total"] == 1


def test_do_not_contact_without_the_access_column_says_how_to_add_it(status_env, monkeypatch):
    import access_bridge_test

    class NoColumn(_FakeAccess):
        def execute(self, sql, params=()):
            raise RuntimeError("Too few parameters. Expected 4.")
    monkeypatch.setattr(access_bridge_test, "get_connection", lambda: NoColumn())
    r = client.post("/api/inquiries/dnc", json={"ids": [3314], "dnc": True})
    assert r.status_code == 409 and "Database Changes" in r.json()["detail"]
    assert client.get("/api/inquiries").json()["total"] == 1


def test_inquiry_csv_leaves_empty_cells_blank(status_env):
    mirror.store._singleton.replace_inquiries([_inq(5, "2026-0303-01", "2026-03-03", customer_phone=None, role_name=None)])
    text = client.get("/api/inquiries/export/csv").text
    assert "None" not in text and ",0," not in text.split("\n", 1)[1]
    assert text.splitlines()[0].endswith("Do Not Contact")


def test_customer_unsubscribe_flags_the_quote_in_access(env, monkeypatch):
    import access_bridge_test
    import config
    fake = _FakeAccess()
    monkeypatch.setattr(config, "ACCESS_DB_PATH", "x.accdb")
    monkeypatch.setattr(config, "TS_WRITE_THROUGH", True)
    monkeypatch.setattr(access_bridge_test, "get_connection", lambda: fake)
    quote_response.record_response(3314, 7, db_path=env["db"])
    assert any("Do_Not_Contact = 1" in sql for sql, _ in fake.sql)


# ── what each answer does to the inquiry status in Access (agreed with the client) ──

class _StatusAccess:
    def __init__(self):
        self.statements = []

    def cursor(self):
        return self

    def execute(self, sql, params=()):
        self.statements.append((sql, params))

    def commit(self):
        pass

    def close(self):
        pass


@pytest.mark.parametrize("option,new_status", [
    (1, None), (2, None), (3, None),        # remind me later: stays Quote Submitted
    (8, None),                              # revision request: stays Quote Submitted
    (9, None),                              # still evaluating
    (4, quote_response.STATUS_PROJECT_CANCELLED),
    (7, quote_response.STATUS_PROJECT_CANCELLED),   # unsubscribe
    (5, quote_response.STATUS_PROJECT_LOST),
    (6, quote_response.STATUS_PROJECT_LOST),
])
def test_answer_sets_the_agreed_inquiry_status(monkeypatch, option, new_status):
    import config
    fake = _StatusAccess()
    monkeypatch.setattr(config, "ACCESS_DB_PATH", "x.accdb")
    monkeypatch.setattr(config, "TS_WRITE_THROUGH", True)
    import access_bridge_test
    monkeypatch.setattr(access_bridge_test, "get_connection", lambda: fake)
    assert quote_response.write_to_access(3314, option, "label", "detail", dt.datetime.now(UTC))
    status_updates = [p for sql, p in fake.statements if "SET Inquiry_Status" in sql]
    if new_status is None:
        assert status_updates == []
    else:
        assert len(status_updates) == 1
        new, _when, who, inquiry_id, only_if = status_updates[0]
        assert (new, who, inquiry_id) == (new_status, "Customer reply", 3314)
        assert only_if == quote_response.STATUS_QUOTE_SUBMITTED   # never drags a later stage backwards


# ── greeting uses the contact person ────────────────────────────────────────

def test_greeting_uses_the_contacts_first_name_then_falls_back():
    g = reminder_scheduler.greeting_name
    assert g({"customer_name": "Steel City", "contact_first_name": "Dana"}) == "Dana"
    assert g({"customer_name": "Steel City", "extra_json": '{"contact_first_name": "Lee"}'}) == "Lee"
    assert g({"customer_name": "Steel City", "contact_first_name": "  "}) == "Steel City"
    assert g({}, fallback="Acme") == "Acme"
    assert g({}) == "Valued Customer"


def test_a_reminder_greets_the_contact_not_the_company(env):
    db = env["db"]
    m = mirror.store.mirror_store()
    row = _inquiry(); row.update(customer_name="Steel City", contact_first_name="Dana", contact_name="Dana Reyes")
    m.replace_inquiries([row])
    _series(db, customer_name="Steel City", first_due="2026-10-05")
    reminder_scheduler.dispatch_due_reminders(db_path=db, now_dt=MONDAY_10AM_CHICAGO)
    body = email_store.get_outbox(db_path=db)[0]["body_text"]
    assert body.startswith("Hi Dana,") and "Steel City" not in body.split("\n")[0]


def test_contact_first_name_survives_the_mirror(tmp_path):
    m = MirrorStore(f"sqlite:///{(tmp_path / 'rt.db').as_posix()}")
    row = _inquiry(); row.update(contact_first_name="Dana")
    m.replace_inquiries([row])
    assert reminder_scheduler.greeting_name(m.get_inquiry("2026-1008-01")) == "Dana"


# ── reply email opens the quote ─────────────────────────────────────────────

def test_reply_email_button_opens_that_quote_on_the_dashboard():
    from mailer.templates import render_event
    subject, text, html_ = render_event(
        "customer_quote_response",
        {"inquiry_number": "2026-1010-91", "answer": "On hold or cancelled", "customer_email": "a@b.com"},
        app_url="https://hub.example.com",
    )
    link = "https://hub.example.com/dashboard?quote=2026-1010-91"
    assert link in text and f'href="{link}"' in html_ and "Open this quote" in html_


def test_partner_copy_has_no_link():
    from mailer.templates import render_event
    _, text, html_ = render_event(
        "customer_quote_response",
        {"inquiry_number": "2026-1010-91", "answer": "x", "view_only": True}, app_url="https://hub.example.com")
    assert "/dashboard" not in text and "/dashboard" not in html_


def test_quote_link_survives_sign_in(monkeypatch):
    import dashboard_auth
    monkeypatch.setattr(dashboard_auth, "auth_state", lambda request: {"allowed": False, "unprotected": False})
    r = client.get("/dashboard?quote=2026-1010-91", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login?next=%2Fdashboard%3Fquote%3D2026-1010-91"
    r = client.get("/dashboard?quote=<script>", follow_redirects=False)
    assert r.headers["location"] == "/login?next=%2Fdashboard"      # junk is dropped
    # and the sign-in form accepts that destination
    assert client.get("/login?next=/dashboard?quote=2026-1010-91").status_code == 200


def test_dashboard_page_opens_the_quote_from_the_link(monkeypatch):
    import dashboard_auth
    monkeypatch.setattr(dashboard_auth, "auth_state", lambda request: {"allowed": True, "unprotected": False})
    page = client.get("/dashboard?quote=2026-1010-91").text
    assert 'get("quote")' in page and "openInquiryModal(q)" in page
