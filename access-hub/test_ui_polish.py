"""
Guards for the October UI pass: self-hosted font, the clock kiosk's way back
to the login screen, no environment badge in the console header, and the
Inquiries tab now reading "Quotes".
"""
import pytest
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
    assert 'class="ts-app kiosk"' in html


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


def test_search_bars_and_table_headers_are_sticky_everywhere():
    page = client.get("/dashboard").text
    assert "function layoutSticky" in page and ".sticky-tools" in page
    assert "overflow:clip" in page.replace(" ", "")          # panels must not be scroll containers
    assert "thead th { position:sticky" in page.replace("\n", " ") or "thead th{position:sticky" in page.replace(" ", "")


def _inline_scripts(html: str) -> list[str]:
    import re
    return [m for m in re.findall(r"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/json\")[^>]*>(.*?)</script>", html, re.S) if m.strip()]


@pytest.mark.skipif(not __import__("shutil").which("node"), reason="node not installed")
@pytest.mark.parametrize("path", ["/dashboard", "/timesheet"])
def test_every_inline_script_parses(path, tmp_path):
    """A syntax error in one inline script silently kills the whole page; Python tests cannot see it."""
    import subprocess
    scripts = _inline_scripts(client.get(path).text)
    assert scripts, "no inline scripts found"
    for i, code in enumerate(scripts):
        f = tmp_path / f"s{i}.js"
        f.write_text(code, encoding="utf-8")
        r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, f"{path} inline script #{i}: {r.stderr[:400]}"


def test_polish_layer_is_served_and_linked():
    for path in ("/static/hub-polish.css", "/static/hub-motion.js"):
        assert client.get(path).status_code == 200
    assert "hub-polish.css" in client.get("/timesheet").text


def test_table_csv_exports_blank_out_zero_and_dash_cells():
    html = client.get("/timesheet").text
    assert 'td.tagName === "TD"' in html and "in the file it is a blank cell" in html
