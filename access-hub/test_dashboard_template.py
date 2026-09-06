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
