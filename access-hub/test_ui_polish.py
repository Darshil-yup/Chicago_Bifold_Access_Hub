"""
Guards for the October UI pass: self-hosted font, the clock kiosk's way back
to the login screen, no environment badge in the console header, and the
Inquiries tab now reading "Quotes".
"""
from fastapi.testclient import TestClient

from main import app

client = TestClient(app)


def test_inter_font_is_served_locally():
    css = client.get("/static/fonts.css")
    assert css.status_code == 200 and "Inter" in css.text
    assert client.get("/static/fonts/Inter-Regular.ttf").status_code == 200


def test_clock_kiosk_has_back_to_login_and_no_mode_tabs():
    html = client.get("/timesheet/clock").text
    assert 'href="/login"' in html and "Back to login" in html
    assert 'data-mode="timesheet"' not in html
    assert 'class="kiosk"' in html


def test_dashboard_header_has_no_production_badge_and_quotes_tab():
    html = client.get("/dashboard").text
    assert 'class="env"' not in html
    assert ">Quotes<" in html
    assert ">Inquiries<" not in html
    assert 'data-inq-view="datasheet"' in html


def test_bank_hours_ui_is_gone():
    ts = client.get("/timesheet").text
    assert "Bank hours" not in ts
    assert "recallModal" not in ts and "factBank" not in ts
    assert "recall bank" not in client.get("/dashboard").text
