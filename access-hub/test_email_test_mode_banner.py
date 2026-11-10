"""
Test mode must never be silent, and times must follow the viewer.

The Email page's "send everything to" test address (dev_redirect) captures EVERY outgoing email, including the
"Customer replied to quote" alert, so while it is on the customers' answers reach the developer and not the client.
These tests pin: the tiny endpoint the dashboard polls, the banner on every section, the Quotes page line that says who
the answer alerts go to, and the helpers that put a UTC offset on server times / show times in the viewer's zone.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import config
import dashboard_auth
import database
from main import app
from mailer import email_store
from mailer.templates import local_stamp, render_event

client = TestClient(app)
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node not installed")


@pytest.fixture(autouse=True)
def email_db(tmp_path, monkeypatch):
    test_db = str(tmp_path / "mode_test.db")
    monkeypatch.setattr(config, "QUEUE_DB_PATH", test_db)
    monkeypatch.setattr(config, "EMAIL_ENABLED", False)
    monkeypatch.setattr(config, "EMAIL_DEV_REDIRECT", "")
    monkeypatch.setattr(database, "DB_PATH", test_db)
    database.init_db()
    email_store.init_email_db(db_path=test_db)
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"user": "admin"}
    yield test_db
    app.dependency_overrides.clear()


@pytest.fixture(scope="module")
def page() -> str:
    r = client.get("/dashboard")
    assert r.status_code == 200
    return r.text


def _block(page: str, name: str) -> str:
    m = re.search(rf"// <{name}>\n(.*?)// </{name}>", page, re.S)
    assert m, f"marker <{name}> not found in the dashboard script"
    return m.group(1)


def _node(code: str, tz: str = "UTC") -> str:
    proc = subprocess.run([NODE, "-e", code], capture_output=True, text=True, encoding="utf-8", env={**os.environ, "TZ": tz})
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


# ── the endpoint the dashboard polls ─────────────────────────────────────────

def test_mode_endpoint_reports_off_by_default():
    d = client.get("/api/email/mode").json()
    assert d == {"test_redirect": "", "email_enabled": False}


def test_mode_endpoint_reports_the_redirect_address_and_enabled_flag():
    email_store.set_setting("dev_redirect", "dev@example.com")
    email_store.set_setting("enabled", "1")
    d = client.get("/api/email/mode").json()
    assert d == {"test_redirect": "dev@example.com", "email_enabled": True}


def test_mode_endpoint_sees_the_env_default(monkeypatch):
    monkeypatch.setattr(config, "EMAIL_DEV_REDIRECT", "env@example.com")
    assert client.get("/api/email/mode").json()["test_redirect"] == "env@example.com"


def test_blank_saved_redirect_turns_test_mode_off_even_with_an_env_default(monkeypatch):
    monkeypatch.setattr(config, "EMAIL_DEV_REDIRECT", "env@example.com")
    email_store.set_setting("dev_redirect", "")
    assert client.get("/api/email/mode").json()["test_redirect"] == ""


def test_mode_endpoint_needs_the_dashboard_login(monkeypatch):
    app.dependency_overrides.clear()
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "secret123")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])
    assert client.get("/api/email/mode").status_code in (401, 303)


# ── the banner, on every section ─────────────────────────────────────────────

def test_banner_markup_is_hidden_until_the_endpoint_says_otherwise(page):
    m = re.search(r'<div class="testmode-banner" id="test-mode-banner"[^>]*>', page)
    assert m and " hidden" in m.group(0) and 'role="alert"' in m.group(0)
    for needle in ("TEST MODE:", "all outgoing email is redirected to", "Customers and staff are NOT receiving alerts",
                   "Turn it off on the Email page", 'id="test-mode-addr"', 'id="test-mode-dismiss"', 'href="#email"'):
        assert needle in page, needle


def test_banner_sits_above_every_section_not_inside_one(page):
    banner = page.index('id="test-mode-banner"')
    assert banner < page.index('id="overviewOnly"')
    assert banner < page.index('id="detail-timesheets"') and banner < page.index('id="detail-email"')


def test_banner_is_driven_by_the_mode_endpoint_and_dismissible_only_until_reload(page):
    assert "/api/email/mode" in page and "function applyEmailMode" in page and "setInterval(pollEmailMode" in page
    assert "testModeDismissed" in page
    assert "localStorage" not in re.search(r"var testModeDismissed.*?function pollEmailMode", page, re.S).group(0)


# ── who gets the "customer replied" alert ────────────────────────────────────

def test_alert_recipients_markup(page):
    for el in ("inq-alert-to", "inq-alert-input", "inq-alert-save", "inq-alert-msg", "inq-alert-none", "inq-alert-off",
               "inq-alert-testmode", "inq-alert-testaddr", "inq-alert-viewonly"):
        assert f'id="{el}"' in page, el
    assert "Alerts when a customer answers go to:" in page
    assert "No one is set to receive these alerts" in page
    assert "Test mode is on: alerts go to" in page and "instead." in page
    assert "/api/email/rules/customer_quote_response" in page


def test_alert_line_sits_inside_the_follow_up_reply_box(page):
    box = page.index('id="inq-reply-box"')
    assert box < page.index('id="inq-alert-to"') < page.index("<!-- Inquiry List & Controls -->")


def test_the_rule_the_line_reads_comes_from_the_existing_rules_api():
    rules = {r["event"]: r for r in client.get("/api/email/rules").json()}
    assert rules["customer_quote_response"]["recipients"] == ""            # the default: nobody, hence the amber note
    r = client.put("/api/email/rules/customer_quote_response",
                   json={"enabled": True, "recipients": "sunil@example.com, sales@example.com", "mode": "instant",
                         "view_only_recipients": "partner@example.com"})
    assert r.status_code == 200
    rule = {x["event"]: x for x in client.get("/api/email/rules").json()}["customer_quote_response"]
    assert rule["recipients"] == "sunil@example.com, sales@example.com" and rule["view_only_recipients"] == "partner@example.com"


def test_inline_save_is_validated_by_the_server_like_the_email_page():
    r = client.put("/api/email/rules/customer_quote_response",
                   json={"enabled": True, "recipients": "good@example.com, not-an-address", "mode": "instant", "view_only_recipients": ""})
    assert r.status_code == 422 and "not-an-address" in r.json()["detail"]


@needs_node
def test_alert_view_reads_the_rule(page):
    fn = _block(page, "inq-alert-view")
    code = fn + """
      var rule = { enabled: 1, recipients: "a@x.com; b@y.com ,", view_only_recipients: "v@z.com" };
      console.log(JSON.stringify([
        inqAlertView(rule, ""),
        inqAlertView({ enabled: 1, recipients: "", view_only_recipients: "" }, ""),
        inqAlertView({ enabled: 0, recipients: "a@x.com" }, ""),
        inqAlertView(null, "dev@example.com")
      ]));
    """
    full, empty, off, missing = json.loads(_node(code))
    assert full == {"list": ["a@x.com", "b@y.com"], "viewOnly": ["v@z.com"], "none": False, "off": False, "testRedirect": ""}
    assert empty["none"] is True and empty["list"] == [] and empty["off"] is False
    assert off["off"] is True and off["none"] is False
    assert missing["none"] is True and missing["testRedirect"] == "dev@example.com"


# ── time follows the viewer ──────────────────────────────────────────────────

def test_no_helper_or_display_is_pinned_to_chicago_any_more(page):
    assert "remChicagoDay" not in page and "remChicagoStamp" not in page
    assert "remLocalDay" in page and "remLocalStamp" in page
    stripped = page.replace(_block(page, "rem-window"), "")
    assert not re.search(r"timeZone\s*:", stripped), "a date/time display names a fixed time zone"
    assert "America/Chicago" not in stripped


@needs_node
def test_stamps_show_the_viewers_own_zone_with_a_label(page):
    code = _block(page, "rem-time") + """
      console.log(JSON.stringify([remLocalStamp("2026-01-05 10:00:00"), remLocalDay("2026-01-05 23:30:00"), remLocalStamp("")]));
    """
    india = json.loads(_node(code, "Asia/Kolkata"))
    chicago = json.loads(_node(code, "America/Chicago"))
    assert india[0].startswith("Jan 5, 3:30 PM") and india[0] != "Jan 5, 3:30 PM"          # 10:00 UTC, plus a zone label
    assert chicago[0].startswith("Jan 5, 4:00 AM") and chicago[0] != "Jan 5, 4:00 AM"
    assert india[1] == "2026-01-06" and chicago[1] == "2026-01-05"                          # the viewer's own calendar day


@needs_node
def test_window_note_says_what_chicago_business_hours_are_where_you_are(page):
    code = _block(page, "rem-time") + _block(page, "rem-window") + """
      var winter = new Date("2026-01-15T12:00:00Z"), summer = new Date("2026-07-15T12:00:00Z");
      console.log(JSON.stringify([remChicagoWindowNote(8, 17, winter), remChicagoWindowNote("8", "17", summer),
                                  remChicagoWindowNote(undefined, undefined, winter)]));
    """
    w, s, d = json.loads(_node(code, "Asia/Kolkata"))
    assert w.startswith("Sends only 8am\u20135pm Chicago time (this is 7:30 PM\u20134:30 AM") and w.endswith("where you are).")
    assert "6:30 PM\u20133:30 AM" in s                                                        # Chicago is on daylight time in July
    assert d.startswith("Sends only 8am\u20135pm Chicago time")                               # no settings yet: the 8-5 default
    here = json.loads(_node(code, "America/Chicago"))
    assert here[0] == "Sends only 8am\u20135pm Chicago time (the same where you are)."


def test_window_note_is_filled_from_the_reminder_settings(page):
    assert 'id="inq-window-note"' in page
    assert "remChicagoWindowNote(d.window_start_hour, d.window_end_hour)" in page


# ── times printed into emails carry the Hub PC's UTC offset ──────────────────

@pytest.mark.parametrize("tz,expected", [
    (timezone(timedelta(hours=5, minutes=30)), "2026-11-05 00:07:46 (UTC+05:30)"),
    (timezone(timedelta(hours=-6)), "2026-11-05 00:07:46 (UTC-06:00)"),
    (timezone.utc, "2026-11-05 00:07:46 (UTC+00:00)"),
    (timezone(timedelta(hours=-3, minutes=-30)), "2026-11-05 00:07:46 (UTC-03:30)"),
])
def test_local_stamp_appends_the_utc_offset(tz, expected):
    assert local_stamp(datetime(2026, 11, 5, 0, 7, 46, tzinfo=tz)) == expected


def test_local_stamp_of_a_naive_time_uses_the_pcs_own_offset():
    assert re.fullmatch(r"2026-11-05 00:07:46 \(UTC[+-]\d\d:\d\d\)", local_stamp(datetime(2026, 11, 5, 0, 7, 46)))
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d \(UTC[+-]\d\d:\d\d\)", local_stamp())


def test_customer_reply_alert_prints_received_time_with_the_offset():
    payload = {"inquiry_number": "2026-1001-01", "answer": "Yes, go ahead", "customer_email": "c@example.com"}
    subject, text, html_body = render_event("customer_quote_response", payload, app_url="http://hub")
    assert re.search(r"Time: \d{4}-\d\d-\d\d \d\d:\d\d:\d\d \(UTC[+-]\d\d:\d\d\)\n", text)
    assert re.search(r"Received \d{4}-\d\d-\d\d \d\d:\d\d:\d\d \(UTC[+-]\d\d:\d\d\)\.", html_body)


def test_every_server_time_in_the_email_templates_goes_through_the_helper():
    src = (Path(__file__).parent / "mailer" / "templates.py").read_text(encoding="utf-8")
    assert "datetime.now().strftime" not in src
    assert "now_str = local_stamp()" in src
