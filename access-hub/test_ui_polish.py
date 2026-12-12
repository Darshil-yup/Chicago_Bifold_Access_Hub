"""
Guards for the October UI pass: self-hosted font, the clock kiosk's way back
to the login screen, no environment badge in the console header, and the
Inquiries tab now reading "Quotes".
"""
from pathlib import Path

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


# ── pinnable sidebar ─────────────────────────────────────────────────────────

def test_sidebar_pin_toggle_is_in_the_rail_and_remembered():
    nav = client.get("/dashboard").text
    assert 'id="hubnavPin"' in nav and 'aria-pressed="false"' in nav and 'title="Pin sidebar"' in nav
    assert 'aria-label="Pin sidebar"' in nav and "Unpin sidebar" in nav
    # applied before the rail paints, and storage may be unavailable
    first = nav.index("hubNavPinned")
    assert first < nav.index('class="hubnav-shell"')
    assert "try { if (localStorage.getItem(\"hubNavPinned\") === \"1\")" in nav
    assert nav.count("catch (e) {}") >= 3


def test_pinned_rail_css_keeps_labels_open_and_makes_room():
    css = (Path(__file__).parent / "static" / "hub.css").read_text(encoding="utf-8")
    assert "html.hubnav-pinned .hubnav-shell { width:clamp(var(--hubnav-w-min), var(--hubnav-w), var(--hubnav-w-max)); }" in css
    assert "html.hubnav-pinned .hubnav { width:clamp(" in css and "html.hubnav-pinned .hubnav .hubnav-label { opacity:1;" in css
    assert "@media (min-width:1024px)" in css                       # pinning only where there is room
    assert ".hubnav-pin, .hubnav-handle { display:none !important; }" in css                  # no toggle on narrow screens (the rail behaves as before)


def test_module_copies_of_the_shared_shell_match_the_sources():
    root = Path(__file__).resolve().parent.parent
    res = root / "deploy" / "installer" / "module-src" / "resources"
    here = Path(__file__).parent
    for src, dst in (("templates/_hubnav.html", "templates/_hubnav.html"), ("static/hub.css", "static/hub.css"),
                     ("static/hub-polish.css", "static/hub-polish.css"), ("templates/dashboard.html", "templates/dashboard.html")):
        if (res / dst).exists():
            assert (res / dst).read_bytes() == (here / src).read_bytes(), f"{dst} in module-src is out of date"


def test_every_table_header_gets_the_shared_sorter():
    from fastapi.testclient import TestClient
    from main import app
    c = TestClient(app)
    js = c.get("/static/tablesort.js")
    assert js.status_code == 200 and "aria-sort" in js.text and "tsort" in js.text
    assert "/static/tablesort.js" in c.get("/dashboard").text and "/static/tablesort.js" in c.get("/timesheet").text


def test_timesheet_page_has_the_auto_save_switch_and_submit_saves_first():
    from pathlib import Path
    html = (Path(__file__).resolve().parent.parent / "Timesheet" / "templates" / "timesheet.html").read_text(encoding="utf-8")
    assert 'id="autoSave"' in html and "saveWeek({ auto: true })" in html
    assert "await saveWeek();" in html and "soBusy" in html            # Submit week saves what is on screen first, and the auto-save waits for it
