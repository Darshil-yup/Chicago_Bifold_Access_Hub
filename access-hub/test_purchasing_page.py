import re
from pathlib import Path

from fastapi.testclient import TestClient

from main import app

client = TestClient(app)
HERE = Path(__file__).parent
IDS = ["detail-purchasing", "pu-search", "pu-vendor", "pu-status", "pu-from", "pu-to", "pu-received", "pu-add",
       "pu-export", "pu-notice", "pu-type", "pu-rows", "pu-empty", "pu-count", "pu-prev", "pu-next", "pu-modal-bg", "pu-modal", "pu-dialog",
       "pu-fields-toggle", "pu-fields", "pu-f-number", "pu-f-vendor", "pu-f-job", "pu-f-ref", "pu-f-notes", "pu-f-clear"]


def _page():
    r = client.get("/dashboard")
    assert r.status_code == 200
    return r.text


def _js():
    r = client.get("/static/purchasing.js")
    assert r.status_code == 200
    return r.text


def test_dashboard_has_the_purchasing_section_and_every_id_the_script_reads():
    html = _page()
    for i in IDS:
        assert f'id="{i}"' in html, i
    assert "<th>Ref.</th>" in html
    assert 'data-anchor="purchasing"' in html and "/dashboard#purchasing" in html and "/static/purchasing.js" in html


def test_every_id_the_script_reads_exists_in_the_page():
    html, js = _page(), _js()
    used = set(re.findall(r'\$\("(pu-[a-z-]+)"\)', js))
    assert used, "the script should read some pu- ids"
    for i in used:
        assert f'id="{i}"' in html, i


def test_the_card_sits_outside_every_page_section():
    html = _page()
    before = html[:html.index('id="pu-modal-bg"')]
    assert before.rfind("</section>") > before.rfind("<section")


def test_script_never_asks_for_the_attachment_column_or_a_password():
    js = _js()
    assert not re.search(r"[{,]\s*[\"']?documents[\"']?\s*:|\.documents\b|\[\s*[\"']documents[\"']\s*\]", js, re.I)
    assert "password" not in js.lower()


def test_script_uses_the_documented_endpoints():
    js = _js()
    assert 'var API = "/api/dashboard/purchasing"' in js
    for frag in ("/lookups", "/next-number", "/lines", "/attachments", "/pdf", "/parts?", "/export?", "/references"):
        assert frag in js, frag


def test_card_is_an_accessible_dialog_that_asks_before_discarding():
    js = _js()
    assert "aria-modal" in js and "aria-labelledby" in js and '"Escape"' in js
    assert "Discard your changes?" in js and "Keep editing" in js


def test_untouched_fields_are_never_sent_and_unknown_ids_round_trip():
    js = _js()
    assert '"(unknown)"' in js and "dataset.start" in js and "v !== was" in js
    assert "v[k] !== ln.start[k]" in js                  # a line sends only the fields that changed


def test_failed_first_load_can_be_retried():
    js = _js()
    show = js[js.index("function show()"):]
    assert ".catch(" in show and "st.loaded = false" in show.split(".catch(")[1]


def test_hub_css_styles_the_page_and_the_lines_scroll_on_a_phone():
    css = client.get("/static/hub.css").text
    assert "#detail-purchasing .pu-chips" in css and "#pu-modal .pu-lines-wrap { overflow-x:auto; }" in css


def test_hash_router_page_meta_and_cache_buster_know_purchasing():
    html = _page()
    block = html[html.index("HASH_TO_SECTION"):]
    assert 'purchasing: "purchasing"' in block.split("}")[0]
    assert re.search(r'^\s*purchasing:\s*\["Purchasing"', html, re.M)
    assert '"purchasing.js")' in (HERE / "main.py").read_text(encoding="utf-8")


def test_packaged_copy_of_the_script_matches_the_source():
    packed = HERE.parent / "deploy" / "installer" / "module-src" / "resources" / "static" / "purchasing.js"
    assert packed.read_bytes() == (HERE / "static" / "purchasing.js").read_bytes()


def test_field_search_state_and_zero_totals_in_the_script():
    js = _js()
    assert "hubPurchasingFields" in js and '"pu-type"' in js and "doc_type_id" in js
    assert 'Number(d.total) === 0 ? "\u2014"' in js


def test_lines_have_a_keep_sorted_tick_that_is_applied_at_save():
    js = (HERE / "static" / "purchasing.js").read_text(encoding="utf-8")
    assert "Keep lines sorted A-Z by part" in js and "function orderLines" in js
    assert "orderLines();" in js[js.index("function linesPayload"):js.index("function linesPayload") + 200]   # the stored Item_No order (and the PDF) follows
    body = js[js.index("function orderLines"):js.index("function removeLine")]
    assert "api(" not in body      # saving stays with the normal Save


def test_the_card_keyboard_trap_stands_aside_while_the_pdf_viewer_is_open():
    js = (HERE / "static" / "purchasing.js").read_text(encoding="utf-8")
    guard = js[js.index('document.addEventListener("keydown"'):][:200]
    assert '$("pu-pdfview").open' in guard      # else Tab is stolen and Esc closes the card behind the viewer
