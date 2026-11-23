"""Guards: every modal card stays inside the viewport, header/footer pinned, only the body scrolls."""
import re
from pathlib import Path

HTML = (Path(__file__).parent / "templates" / "dashboard.html").read_text(encoding="utf-8")
FLAT = re.sub(r"\s+", " ", HTML)


def _rule(selector):
    m = re.search(re.escape(selector) + r" \{([^}]*)\}", FLAT)
    assert m, selector
    return m.group(1)


def test_modal_card_is_capped_flex_column():
    r = _rule(".modal")
    assert "display:flex" in r and "flex-direction:column" in r
    assert "max-height:calc(100dvh - 32px)" in r and "max-height:calc(100vh - 32px)" in r
    assert "overflow:hidden" in r and "margin:auto" in r


def test_modal_body_is_the_only_scroller_and_header_footer_pinned():
    body = _rule(".modal .m-body")
    assert "overflow-y:auto" in body and "min-height:0" in body
    assert "max-height:70vh" not in FLAT
    assert "flex:none" in re.search(r"\.modal > h3[^{]*\{([^}]*)\}", FLAT).group(1)
    assert ".modal > .m-foot" in FLAT


def test_overlay_never_clips_card_top():
    r = _rule(".modal-bg")
    assert "align-items:center" not in r
    assert "align-items:flex-start" in r and "overflow-y:auto" in r


def test_template_editor_has_pinned_footer_with_save():
    i = HTML.index('id="template-modal-bg"')
    block = HTML[i:HTML.index('id="template-upload-modal-bg"')]
    foot = block[block.index('class="m-foot"'):]
    assert 'id="template-modal-save"' in foot and 'id="template-modal-cancel"' in foot
    assert block.index('class="m-body"') < block.index('class="m-foot"')


def test_every_modal_has_body_and_foot_wrapper():
    for m in re.finditer(r'<div class="modal-bg" id="([^"]+)">', HTML):
        if m.group(1) in ("pt-modal-bg", "pu-modal-bg", "iv-modal-bg"):  # Parts, Purchasing, Invoice cards: empty shells, their scripts build m-body/m-foot
            continue
        nxt = HTML.find('<div class="modal-bg"', m.end())
        block = HTML[m.end(): nxt if nxt > 0 else m.end() + 6000]
        assert 'class="m-body' in block and 'class="m-foot' in block, m.group(1)


def test_template_html_fields_scroll_themselves_and_stack_on_narrow():
    assert "max-height:40vh" in _rule("#template-body-html")
    assert 'class="tmpl-html-grid"' in HTML
    assert "@media (max-width:720px) { .tmpl-html-grid { grid-template-columns:1fr; } }" in FLAT
