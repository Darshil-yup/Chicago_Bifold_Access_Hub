import re

from fastapi.testclient import TestClient

from main import app

client = TestClient(app)
IDS = ["detail-parts", "pt-search", "pt-type", "pt-vendor", "pt-finish", "pt-disc", "pt-add", "pt-pricing", "pt-priced", "pt-chips",
       "pt-rows", "pt-count", "pt-prev", "pt-next", "pt-empty", "pt-notice", "pt-export",
       "pt-modal-bg", "pt-modal", "pt-dialog"]


def _page():
    r = client.get("/dashboard")
    assert r.status_code == 200
    return r.text


def _js():
    r = client.get("/static/parts.js")
    assert r.status_code == 200
    return r.text


def test_dashboard_has_the_parts_section_and_every_id_the_script_reads():
    html = _page()
    for i in IDS:
        assert f'id="{i}"' in html, i
    assert 'data-anchor="parts"' in html and "/dashboard#parts" in html and "/static/parts.js" in html


def test_every_id_the_script_reads_exists_in_the_page():
    html, js = _page(), _js()
    used = set(re.findall(r'\$\("(pt-[a-z-]+)"\)', js))
    assert used, "the script should read some pt- ids"
    for i in used:
        assert f'id="{i}"' in html, i


def test_script_never_asks_for_the_attachment_columns():
    js = _js()
    assert not re.search(r"profile_?picture|[{,]\s*[\"']?documents[\"']?\s*:|\.documents\b|\[\s*[\"']documents[\"']\s*\]", js, re.I)
    assert "PartPicture" not in js


def test_script_uses_the_documented_endpoints_only():
    js = _js()
    assert 'var API = "/api/dashboard/parts"' in js
    for frag in ("/lookups", "/next-number", "/price-list", "/documents", "/discontinue", "/restore"):
        assert frag in js, frag


def test_card_is_an_accessible_dialog_that_asks_before_discarding():
    js = _js()
    assert "aria-modal" in js and "aria-labelledby" in js and '"Escape"' in js
    assert "Discard your changes?" in js and "Keep editing" in js


def test_failed_first_load_can_be_retried():
    js = _js()
    show = js[js.index("function show()"):]
    assert ".catch(" in show and "st.loaded = false" in show.split(".catch(")[1]


def test_hub_css_styles_the_parts_page():
    css = client.get("/static/hub.css").text
    assert "#detail-parts" in css or ".pt-" in css


def test_hash_router_and_page_meta_know_parts():
    html = _page()
    block = html[html.index("HASH_TO_SECTION"):]
    assert 'parts: "parts"' in block.split("}")[0]
    assert re.search(r'^\s*parts:\s*\["Parts"', html, re.M)


def test_script_keeps_a_stored_id_that_is_missing_from_the_option_list():
    js = _js()
    assert '"(unknown)"' in js and "dataset.start" in js
    assert "var was = c[k]" not in js


def test_the_pricing_switch_is_named_so_the_worker_page_hides_it():
    # a worker without "Prices" gets every field whose id/label says price hidden (the hideMoney sweep in dashboard.html)
    assert 'id="pt-pricing" role="switch" aria-label="Show prices"' in _page()
