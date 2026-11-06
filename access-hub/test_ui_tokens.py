"""Guards for the shared spacing / control-height tokens and the narrow-width layout fixes
on the owner dashboard. Source checks only (no browser)."""
import re
from pathlib import Path

HERE = Path(__file__).parent
CSS = (HERE / "static" / "hub.css").read_text(encoding="utf-8")
HTML = (HERE / "templates" / "dashboard.html").read_text(encoding="utf-8")


def test_spacing_and_control_tokens_exist():
    tokens = {
        "--sp-1": "4px", "--sp-2": "8px", "--sp-3": "12px", "--sp-4": "16px",
        "--sp-5": "20px", "--sp-6": "24px", "--sp-7": "32px", "--gutter": "24px",
        "--ctl-h": "36px", "--ctl-h-sm": "30px", "--ctl-h-xs": "24px",
    }
    for src in (CSS, HTML):
        for token, value in tokens.items():
            assert re.search(re.escape(token) + r"\s*:\s*" + re.escape(value), src), token


def test_buttons_chips_and_inputs_use_the_control_height_tokens():
    flat = re.sub(r"\s+", " ", HTML)
    assert "min-height:var(--ctl-h)" in flat
    assert re.search(r"\.btn\.sm \{[^}]*min-height:var\(--ctl-h-sm\)", flat)
    assert re.search(r"\.btn\.xs \{[^}]*min-height:var\(--ctl-h-xs\)", flat)


def test_users_panel_header_wraps_instead_of_clipping():
    flat = re.sub(r"\s+", " ", HTML)
    m = re.search(r"\.panel\.panel--users > h2 \{([^}]*)\}", flat)
    assert m and "flex-wrap:wrap" in m.group(1)


def test_kpi_tiles_tighten_on_phones():
    flat = re.sub(r"\s+", " ", HTML)
    start = flat.index(".tiles { grid-template-columns:1fr 1fr; gap:var(--sp-3); }")
    block = flat[start:start + 700]
    assert ".tile { padding:" in block and ".tile .tile-l { white-space:normal; }" in block
    assert ".tile .tile-top { flex-wrap:wrap;" in block


def test_both_record_modals_share_the_padded_card_rhythm():
    for modal_open in ('<div class="modal" id="ct-modal" data-card',
                       '<div class="modal" data-card style="max-width:680px; width:92vw;">'):
        assert modal_open in HTML
    assert HTML.count('<div class="modal-head">') == 2
    assert HTML.count("m-body m-body--card") == 2
    assert 'id="ct-m-close"' in HTML and 'id="inq-m-close"' in HTML
    assert ".modal-head {" in HTML and ".modal[data-card] .m-foot" in HTML


def test_contacts_toolbar_controls_use_the_shared_control_class():
    for ident in ("ct-search", "ct-type", "ct-state", "ct-active"):
        tag = re.search(r"<(?:input|select)[^>]*id=\"%s\"[^>]*>" % ident, HTML).group(0)
        assert 'class="ctl"' in tag, ident
    assert re.search(r"\.toolbar select, \.toolbar input\[type=date\], \.ctl \{", HTML)
