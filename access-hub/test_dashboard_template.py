"""
Guards for the dashboard template.

A syntax error in the inline <script> takes the entire operations console down
— no tiles, no queue, no user management — while the server happily returns
200 and every backend test stays green. That happened once during the redesign
(a string opened with " and closed with '), and nothing in the suite noticed.

These tests check the rendered page, not the file on disk, so a Jinja
expression that produces broken output is caught too.
"""
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from main import app

client = TestClient(app)

# Element ids the inline JS reads. If the markup drops one, the console breaks
# at runtime in a way no other test would see.
REQUIRED_IDS = [
    "status", "status-word", "status-why", "status-facts",
    "tiles", "rows", "empty", "history", "users", "updated",
    "as-pill", "as-enabled", "as-interval", "search",
    "modal-bg", "m-id", "m-payload", "m-err", "m-cancel", "m-save",
    "user-modal-bg", "u-title", "u-help", "u-name", "u-role", "u-pin",
    "u-err", "u-cancel", "u-save",
    "apiusers-rows", "apiusers-empty", "newuser-open",
    "detail-contacts", "ct-search", "ct-type", "ct-state", "ct-active", "ct-add", "ct-export",
    "ct-synced", "ct-rows", "ct-count", "ct-prev", "ct-next", "ct-empty", "ct-modal-bg", "ct-modal", "ct-dialog",
    "ct-fields-toggle", "ct-fields", "ct-f-company", "ct-f-name", "ct-f-email", "ct-f-phone", "ct-f-city", "ct-f-clear",
    "ct-view-toggle", "ct-table-view", "ct-board-wrap", "ct-board", "ct-board-status",
    "pto-history", "pto-hist-status", "pto-hist-emp", "pto-hist-year", "pto-hist-rows", "pto-hist-empty",
    "pto-hist-prev", "pto-hist-next", "pto-hist-page",
    "inq-reply-box", "inq-reply-goes-to", "inq-reply-from", "inq-reply-to", "inq-reply-save", "inq-reply-msg", "inq-reply-warn",
    "test-mode-banner", "test-mode-addr", "test-mode-dismiss", "test-mode-link",
    "inq-alert-to", "inq-alert-input", "inq-alert-save", "inq-alert-msg", "inq-alert-none", "inq-alert-off", "inq-alert-testmode",
    "inq-window-note",
    "ts-view-timeoff", "tor-worker", "tor-from", "tor-to", "tor-status", "tor-clear", "tor-rows", "tor-empty", "tor-prev", "tor-next", "tor-page",
    # Projects page (Jobs / Job hours / Project status moved here from the Timesheets chip bar) + the .IIF export button
    "detail-projects", "pj-filters", "swt-projects", "ts-show-allprojects",
    "ts-view-joblist", "job-sync-btn", "job-sync-msg", "job-retired-toggle", "job-list-rows", "job-list-empty",
    "ts-view-jobs", "jh-q", "jh-from", "jh-to", "jh-clear", "jh-count", "jh-rows", "jh-empty",
    "ts-view-status", "ps-rows", "ps-empty", "tse-export", "tse-export-iif",
]


@pytest.fixture(scope="module")
def page() -> str:
    r = client.get("/dashboard")
    assert r.status_code == 200
    return r.text


@pytest.fixture(scope="module")
def inline_js(page: str) -> str:
    blocks = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", page, re.S)
    assert blocks, "dashboard has no <script> block"
    return blocks[-1]


def test_dashboard_renders():
    assert client.get("/dashboard").status_code == 200


@pytest.mark.parametrize("element_id", REQUIRED_IDS)
def test_required_element_ids_present(page, element_id):
    assert f'id="{element_id}"' in page, f'JS reads #{element_id} but the markup has no such element'


def test_filter_chips_present(page):
    for f in ("all", "needs_review", "pending"):
        assert f'data-filter="{f}"' in page


def test_email_nav_and_section_present(page):
    assert '/dashboard#email' in page
    assert 'data-anchor="email"' in page
    assert 'id="detail-email"' in page
    for el_id in (
        "email-save-btn", "email-test-btn", "email-rules-rows", "email-outbox-rows",
        "profile-add-btn", "profile-rows", "template-add-btn", "template-rows",
        "profile-modal-bg", "template-modal-bg", "template-preview-modal-bg"
    ):
        assert f'id="{el_id}"' in page, f"Email element #{el_id} missing from page"
    # The Do Not Contact list lives on the Quotes page now, not on the Email page.
    assert 'data-em-tab="dnc"' not in page and 'data-em-group="dnc"' not in page


def test_inquiries_nav_and_section_present(page):
    assert '/dashboard#inquiries' in page
    assert 'data-anchor="inquiries"' in page
    assert 'id="detail-inquiries"' in page
    for el_id in (
        "inq-kpi-total", "inq-kpi-submitted", "inq-kpi-email", "inq-kpi-attention",
        "inq-search", "inq-status-filter", "inq-source-filter", "inq-email-filter",
        "inq-export-btn", "inq-refresh-btn", "inq-rows", "inq-empty", "inq-page-info",
        "inq-prev-btn", "inq-next-btn", "inq-modal-bg", "inq-m-num",
        "inq-master-chip", "inq-master-toggle-btn", "inq-rem-kpi-active", "inq-rem-kpi-due",
        "inq-rem-kpi-today", "inq-rem-kpi-stopped", "inq-bulk-modal-open-btn", "inq-bulk-modal-bg",
        "inq-rem-email", "inq-rem-freq", "inq-rem-save-btn", "inq-rem-sendnow-btn",
        "inq-rem-status-badge", "inq-rem-logs-rows"
    ):
        assert f'id="{el_id}"' in page, f"Inquiries element #{el_id} missing from page"




def test_bootstrap_json_is_valid(page):
    """The server injects state as JSON; malformed output would break the page."""
    m = re.search(r'<script id="bootstrap" type="application/json">(.*?)</script>', page, re.S)
    assert m, "bootstrap block missing"
    json.loads(m.group(1))  # raises if the server emitted invalid JSON


def test_no_unrendered_jinja_left_in_output(page):
    assert "{{" not in page and "{%" not in page, "template expression survived rendering"


def test_css_custom_properties_are_all_defined(page):
    """
    A typo'd var(--foo) fails silently — the rule is dropped and the element
    renders unstyled rather than erroring. Caught one this way (--accent).
    """
    defined = set(re.findall(r"(--[a-z0-9-]+)\s*:", page))
    used = set(re.findall(r"var\((--[a-z0-9-]+)", page))
    missing = sorted(used - defined)
    assert not missing, f"var() references undefined custom properties: {missing}"


# ── branding ──────────────────────────────────────────────────────────────
def test_logo_is_served():
    r = client.get("/static/logo.png")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n", "not a valid PNG"


def test_favicon_is_served():
    """Browsers request this unprompted; a 404 on every tab is noise in the log."""
    r = client.get("/favicon.ico")
    assert r.status_code == 200


def test_dashboard_shows_the_wordmark_not_a_text_placeholder(page):
    assert '/static/logo.png' in page
    assert 'alt="Chicago BiFold"' in page
    assert ">CB<" not in page, "the placeholder mark should be gone"


def test_hidden_attribute_is_forced_off(page):
    """
    [hidden] is display:none only in the UA stylesheet, so any author rule that
    sets display beats it. That shipped once: .appbar .logo{display:block} kept
    a broken <img> visible next to its own text fallback. Several elements here
    toggle .hidden from JS, so the guard has to stay.
    """
    assert re.search(r"\[hidden\]\s*\{[^}]*display\s*:\s*none\s*!important", page), \
        "the [hidden] { display:none !important } guard is missing"


def test_logo_fallback_removes_the_broken_image(page):
    """Hiding it was not enough — it must leave the layout entirely."""
    m = re.search(r'<img class="logo".*?onerror="([^"]+)"', page, re.S)
    assert m, "logo has no onerror fallback"
    handler = m.group(1)
    assert "this.remove()" in handler, "must remove the img, not just hide it"
    assert 'id="logo-fallback" hidden' in page, "the text fallback must start hidden"


def test_pages_carry_the_company_name(page):
    assert "Chicago BiFold" in page
    assert "<title>Chicago BiFold — Access Hub</title>" in page


def test_login_page_is_branded(monkeypatch):
    import config
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])
    r = client.get("/dashboard/login")
    assert r.status_code == 200
    assert "/static/logo.png" in r.text
    assert "Chicago BiFold" in r.text


@pytest.mark.parametrize("path", ["/dashboard", "/dashboard/login"])
def test_referenced_static_assets_actually_resolve(path, monkeypatch):
    """A logo <img> pointing at a moved file fails silently as a broken image."""
    import config
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", ["testclient"])
    html = client.get(path).text
    for src in set(re.findall(r'(?:src|href)="(/static/[^"]+)"', html)):
        assert client.get(src).status_code == 200, f"{path} references missing asset {src}"


def test_add_device_panel_present(page):
    assert "Add a worker device" in page
    assert 'src="/dashboard/qr.svg"' in page


def test_add_device_panel_shows_a_url(page):
    # the resolved app URL is rendered as selectable text (testclient Host)
    assert re.search(r"http://testserver/?", page)


# ── worker-device onboarding QR ───────────────────────────────────────────
def test_qr_redirects_to_login_without_auth(monkeypatch):
    import config
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])
    r = client.get("/dashboard/qr.svg", follow_redirects=False)
    assert r.status_code == 303
    assert "/login" in r.headers["location"]


def test_qr_svg_is_served_when_allowed(monkeypatch):
    import config
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "")   # unprotected -> allowed
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])
    r = client.get("/dashboard/qr.svg")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("image/svg+xml")
    assert b"<svg" in r.content


def test_qr_encodes_public_app_url_when_set(monkeypatch):
    import config
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "")
    monkeypatch.setattr(config, "PUBLIC_APP_URL", "https://hub.example.com")
    r = client.get("/dashboard/qr.svg")
    assert r.status_code == 200
    # segno SVG embeds the payload only as modules, so just assert it renders;
    # URL selection is covered by test_app_url.py.
    assert b"<svg" in r.content


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_inline_js_parses(inline_js):
    """
    The one that matters. A hand-rolled quote-balance heuristic was tried first
    and flagged legitimate code (esc()'s entity map mixes ' and " by necessity),
    so this defers to a real parser and simply skips where node is absent.
    """
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "dash.js"
        f.write_text(inline_js, encoding="utf-8")
        proc = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
    assert proc.returncode == 0, f"dashboard JS is not valid JavaScript:\n{proc.stderr}"
