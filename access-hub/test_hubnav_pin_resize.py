"""Guards for the sidebar's corner pin toggle and the draggable pinned width."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
NAV = (HERE / "templates" / "_hubnav.html").read_text(encoding="utf-8")
CSS = (HERE / "static" / "hub.css").read_text(encoding="utf-8")
DASH = (HERE / "templates" / "dashboard.html").read_text(encoding="utf-8")


def _rail_markup() -> str:
    start = NAV.index('<div class="hubnav-shell">')
    return NAV[start:NAV.index("</div><!-- /.hubnav-shell -->")]


def test_pin_control_is_a_corner_icon_button_not_a_menu_row():
    rail = _rail_markup()
    btn = re.search(r'<button[^>]*id="hubnavPin"[^>]*>(.*?)</button>', rail, re.S)
    assert btn, "pin button missing"
    tag = re.search(r'<button[^>]*id="hubnavPin"[^>]*>', rail).group(0)
    assert 'class="hubnav-pin"' in tag and "hubnav-item" not in tag
    assert 'aria-pressed="false"' in tag and 'aria-label="Pin sidebar"' in tag and 'title="Pin sidebar"' in tag
    assert "<svg" in btn.group(1) and "hubnav-label" not in btn.group(1)   # icon only, no text row
    # it lives in the corner wrapper at the top of the nav, before the items
    nav = rail[rail.index("<nav"):]
    assert nav.index("hubnav-corner") < nav.index('id="hubnavPin"') < nav.index("hubnav-items")
    # the old full-width row and its label are gone
    assert 'id="hubnavPinLabel"' not in NAV and "hubnav-item hubnav-pin" not in NAV
    assert 'class="hubnav-label">Pin sidebar' not in NAV
    # toggled text is still swapped in script
    assert '"Unpin sidebar"' in NAV and 'setAttribute("aria-pressed"' in NAV


def test_pin_button_css_is_small_square_ghost_and_hidden_when_collapsed():
    block = re.search(r"\.hubnav-pin \{(.*?)\}", CSS, re.S).group(1)
    assert "width:30px" in block and "height:30px" in block and "right:10px" in block
    assert "background:transparent" in block and "visibility:hidden" in block
    assert ".hubnav:hover .hubnav-pin, .hubnav:focus-within .hubnav-pin, html.hubnav-pinned .hubnav-pin" in CSS
    assert ".hubnav-pin[aria-pressed=\"true\"]" in CSS
    assert ".hubnav-pin:focus-visible" in CSS


def test_resize_handle_is_a_keyboard_operable_separator():
    rail = _rail_markup()
    tag = re.search(r'<div[^>]*id="hubnavHandle"[^>]*>', rail, re.S).group(0)
    for needle in ('role="separator"', 'aria-orientation="vertical"', 'aria-valuemin="220"',
                   'aria-valuemax="420"', 'aria-valuenow="280"', 'tabindex="0"', 'aria-label='):
        assert needle in tag, needle
    assert '"ArrowLeft"' in NAV and '"ArrowRight"' in NAV and '"Home"' in NAV and "STEP = 16" in NAV
    assert '"dblclick"' in NAV and '"pointerdown"' in NAV and "requestAnimationFrame" in NAV
    assert "setPointerCapture" in NAV
    # only offered while pinned, never on narrow screens
    assert "html.hubnav-pinned .hubnav-handle { display:block; }" in CSS
    assert ".hubnav-pin, .hubnav-handle { display:none !important; }" in CSS
    assert "cursor:col-resize" in CSS and "touch-action:none" in CSS and "user-select:none" in CSS


def test_css_defines_the_width_variable_with_its_clamp():
    assert "--hubnav-w:280px" in CSS and "--hubnav-w-min:220px" in CSS and "--hubnav-w-max:420px" in CSS
    clamp = "clamp(var(--hubnav-w-min), var(--hubnav-w), var(--hubnav-w-max))"
    assert f"html.hubnav-pinned .hubnav-shell {{ width:{clamp}; }}" in CSS
    assert f"html.hubnav-pinned .hubnav {{ width:{clamp};" in CSS
    # the hover flyout of an unpinned rail keeps its fixed 280px
    assert re.search(r"\.hubnav:hover, \.hubnav:focus-within \{\s*width:280px;", CSS)
    # labels truncate instead of wrapping
    assert re.search(r"\.hubnav-label \{[^}]*text-overflow:ellipsis", CSS)


def test_prepaint_script_reads_both_keys_inside_try_catch():
    pre = NAV[:NAV.index('<div class="hubnav-shell">')]
    pre = pre[pre.index("<script>"):]
    assert pre.index("hubNavPinned") < pre.index("hubnav_w")
    for key in ("hubNavPinned", "hubnav_w"):
        m = re.search(r"try \{[^}]*?(?:\{[^}]*\}[^}]*?)*getItem\(\"%s\"\)" % key, pre, re.S)
        assert m, f"{key} is not read inside try"
    assert pre.count("catch (e) {}") == 2
    assert "clampHubnavWidth(saved)" in pre and 'setProperty("--hubnav-w"' in pre
    # and it runs before the rail markup
    assert NAV.index("hubnav_w") < NAV.index('<div class="hubnav-shell">')


def test_dashboard_sticky_release_covers_a_wider_pinned_rail():
    assert "html.hubnav-pinned .hub-detail table:not(.dsheet) thead th" in DASH
    assert "html.hubnav-pinned.hubnav-wide .hub-detail table:not(.dsheet) thead th" in DASH
    assert "@media (min-width:1280px) and (max-width:1419px)" in DASH


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_clamp_function_in_node():
    src = NAV[NAV.index("function clampHubnavWidth"):]
    src = src[:src.index("(function () {")]
    probe = src + "\nconsole.log(JSON.stringify([%s].map(clampHubnavWidth)));" % ",".join(
        ["100", "219", "220", "280", "300.6", "420", "421", "9999", "-5", "'350'", "'abc'", "null", "undefined", "''", "NaN"])
    out = subprocess.run(["node", "-e", probe], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [220, 220, 220, 280, 301, 420, 420, 420, 220, 350, 280, 280, 280, 280, 280]


def test_module_copies_match():
    res = HERE.parent / "deploy" / "installer" / "module-src" / "resources"
    for rel in ("templates/_hubnav.html", "static/hub.css", "templates/dashboard.html"):
        if (res / rel).exists():
            assert (res / rel).read_bytes() == (HERE / rel).read_bytes(), rel
