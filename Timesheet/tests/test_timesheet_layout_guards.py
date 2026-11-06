"""Layout guards for the worker app that can be checked without a browser."""
import re
from pathlib import Path

HTML = (Path(__file__).resolve().parents[1] / "templates" / "timesheet.html").read_text(encoding="utf-8")


def _rule(selector: str) -> str:
    m = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", HTML)
    assert m, f"no rule for {selector}"
    return m.group(1)


def test_tab_strip_scrolls_sideways_instead_of_widening_the_page():
    assert "overflow-x:auto" in _rule(".tabs")
    btn = _rule(".tabs button")
    assert "flex:none" in btn and "white-space:nowrap" in btn


def test_shared_metric_tokens_exist():
    for tok in ("--ctl-h:", "--ctl-h-sm:", "--gutter:", "--sp-1:", "--sp-4:", "--sp-6:"):
        assert tok in HTML, tok


def test_no_wide_fixed_min_width_on_page_containers():
    for sel in ("body", ".wrap"):
        m = re.search(r"min-width\s*:\s*(\d+)px", _rule(sel))
        assert not m or int(m.group(1)) <= 360, sel


def test_view_switch_shares_a_container_with_the_tab_strip():
    bar = HTML.index('id="viewSwitch"')
    tabs = HTML.index('<div class="tabs"')
    wrap = HTML.rindex('<div class="wrap" id="appView"', 0, bar)
    assert wrap < bar < tabs
    between = HTML[wrap:tabs]
    # the wrapper is still open at the tab strip: nothing closed it in between
    assert between.count("<div") - between.count("</div>") == 1


def test_worker_picker_wraps_instead_of_widening_the_page():
    rule = _rule(".emp-picker-wrap")
    assert "flex-wrap:wrap" in rule and "min-width:0" in rule and "max-width:100%" in rule
