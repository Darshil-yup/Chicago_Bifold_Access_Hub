import re
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "hub_manager" / "ui"


def test_the_page_has_the_three_screens_and_the_hooks_the_shell_calls():
    html = (UI / "index.html").read_text(encoding="utf-8")
    js = (UI / "app.js").read_text(encoding="utf-8")
    for sid in ("screen-update", "screen-merge", "screen-keys"):
        assert f'id="{sid}"' in html
    assert "window.onManagerEvent" in js and "window.startScreen" in js


def test_every_api_method_the_page_calls_exists():
    from hub_manager.api import Api
    js = (UI / "app.js").read_text(encoding="utf-8")
    called = set(re.findall(r"api\(\s*['\"](\w+)['\"]", js))
    assert called and called <= {m for m in dir(Api) if not m.startswith("_")}, called - {m for m in dir(Api) if not m.startswith("_")}


def test_the_page_pulls_nothing_from_the_internet():
    for name in ("index.html", "app.css", "app.js"):
        assert not re.search(r"https?://", (UI / name).read_text(encoding="utf-8")), name


def _js():
    return (UI / "app.js").read_text(encoding="utf-8")


def test_esc_escapes_quotes_and_no_names_go_into_attributes():
    js = _js()
    esc = re.search(r"function esc\(.*?\n", js).group(0)
    for token in ("&amp;", "&lt;", "&gt;", "&quot;", "&#39;"):
        assert token in esc, token
    assert "data-name=" not in js


def test_the_mock_is_only_for_a_plain_browser_and_the_real_bridge_is_awaited():
    js = _js()
    assert "mock=1" in js and "useMock" in js and "!window.pywebview" not in js
    assert 'addEventListener("pywebviewready"' in js and "setInterval(" in js and "did not connect" in js
    assert re.search(r"if \(useMock\)\s*\{?\s*bridgeReady\.then\(loadState\)|if \(useMock\) loadState\(\)", js) or "if (useMock) loadState();" in js
    assert "bridgeReady.then(loadState)" not in js
    assert "stepsDrawn || !s.can_update" in js


def test_api_never_rejects():
    body = re.search(r"function api\(.*?\n  \}\n", _js(), re.S).group(0)
    assert ".catch(" in body


def test_numbers_and_versions_are_escaped_and_events_start_the_steps():
    js = _js()
    assert "esc(s.installed)" in js and "esc(p.version)" in js and "esc(r.read)" in js
    assert "ensureSteps" in js


def test_the_page_closes_itself_after_handing_over_to_the_elevated_copy():
    js = _js()
    m = re.search(r"r\.relaunched === true\)(.*?)r\.relaunched === false", js, re.S)
    assert m and 'api("close_app")' in m.group(1) and "1500" in m.group(1)


def test_buttons_inputs_and_nav_items_have_a_visible_focus_outline():
    css = (UI / "app.css").read_text(encoding="utf-8")
    focus = re.findall(r"([^{}]*:focus-visible[^{}]*)\{([^}]*)\}", css)
    assert focus
    selectors = " ".join(sel for sel, _ in focus)
    for target in ("button", "input", ".nav"):
        assert target in selectors, target
    assert all("outline" in body for _, body in focus)


def test_keys_buttons_follow_the_update_pattern_and_the_result_text_is_accurate():
    js = _js()
    m = re.search(r'\$\("k-elevate"\)(.*?)\n  \}\);', js, re.S)
    assert m and 'api("close_app")' in m.group(1) and "1500" in m.group(1) and "need administrator rights" in m.group(1)
    assert "hub.env.bak" not in js and "r.message" in re.search(r'\$\("k-save"\)(.*?)\n  \}\);', js, re.S).group(1)
