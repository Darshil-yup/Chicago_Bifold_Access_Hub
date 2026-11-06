import re

from fastapi.testclient import TestClient

from main import app

client = TestClient(app)
IDS = ["detail-contacts", "ct-search", "ct-type", "ct-state", "ct-active", "ct-add", "ct-export", "ct-synced", "ct-rows",
       "ct-count", "ct-prev", "ct-next", "ct-page", "ct-modal-bg", "ct-modal", "ct-dialog"]


def _page():
    r = client.get("/dashboard")
    assert r.status_code == 200
    return r.text


def test_dashboard_has_the_contacts_section_and_every_id_the_script_reads():
    html = _page()
    for i in IDS:
        assert f'id="{i}"' in html, i
    assert 'data-anchor="contacts"' in html


def test_nav_links_to_contacts():
    assert "/dashboard#contacts" in _page()


def test_script_never_asks_for_secret_fields():
    html = _page()
    block = html[html.index("/* contacts module */"):html.index("/* end contacts module */")]
    assert not re.search(r"password|profile_picture|documents", block, re.I)


def test_failed_first_load_can_be_retried():
    html = _page()
    block = html[html.index("/* contacts module */"):html.index("/* end contacts module */")]
    show = block[block.index("function show()"):]
    assert ".catch(" in show and "st.loaded = false" in show.split(".catch(")[1]


def test_tax_status_is_shown_but_read_only():
    html = _page()
    block = html[html.index("/* contacts module */"):html.index("/* end contacts module */")]
    assert '["tax_status", "Tax status", "ro"]' in block
    form = block[block.index("var form = el(\"form\""):block.index("function collect")]
    assert 'f[2] === "ro"' in form


def _block():
    html = _page()
    return html[html.index("/* contacts module */"):html.index("/* end contacts module */")]


def test_read_view_shows_term_name_and_currency():
    b = _block()
    read = b[b.index("function readRow"):b.index("function field")]
    assert "payment_terms" in read and "st.meta" in read and "toLocaleString" in read and "currency" in read


def test_zip_lookup_has_catch_and_replaces_its_warning():
    b = _block()
    zipjs = b[b.index('if (kind === "zip")'):b.index("return wrap;")]
    assert ".catch(" in zipjs and "ct-zip-warn" in zipjs and "remove()" in zipjs


def test_load_steps_back_when_the_page_is_past_the_end():
    b = _block()
    load = b[b.index("function load()"):b.index("function reload")]
    assert "st.page > pages" in load and "st.page = pages" in load


def test_edit_form_warns_about_linked_timesheet_names():
    b = _block()
    assert "Renaming this contact also renames the linked timesheet worker." in b
    assert "Renaming this job location affects timesheet job names." in b


def test_inquiries_comment_sits_above_the_inquiries_section_and_markers_exist():
    html = _page()
    assert html.count("/* contacts module */") == 1 and html.count("/* end contacts module */") == 1
    i = html.index('id="detail-contacts"')
    j = html.index('id="detail-inquiries"')
    assert "inquiries pipeline (Phase 1)" not in html[i - 200:i]
    assert "inquiries pipeline (Phase 1)" in html[j - 200:j]


def test_contacts_use_a_quotes_style_modal_card_not_a_side_panel():
    html = _page()
    assert "ct-panel" not in html
    assert '<div class="modal-bg" id="ct-modal-bg">' in html
    assert re.search(r'<div class="modal" id="ct-modal"', html)
    section = html[html.index('id="detail-contacts"'):html.index("</section>", html.index('id="detail-contacts"'))]
    assert "ct-panel" not in section and "flex:1; min-width:0" not in section


def test_card_script_is_an_accessible_dialog_with_escape_and_backdrop_close():
    b = _block()
    assert "aria-modal" in b and "aria-labelledby" in b and '"Escape"' in b
    assert "ct-modal-bg" in b and "e.target === bg" in b
    assert "Discard your changes?" in b and "Keep editing" in b


def test_card_meta_line_omits_missing_parts_and_has_no_question_mark_fallbacks():
    b = _block()
    assert ': "?"' not in b and '|| "?"' not in b
    assert "metaPart(" in b and "if (metaText)" in b


def test_legacy_full_state_names_display_as_abbreviations():
    b = _block()
    assert "function stateAbbr" in b and "st.meta.states" in b and "stateAbbr(c.state)" in b


def test_closing_the_card_restores_focus_to_the_opener():
    b = _block()
    close = b[b.index("function closeCard"):b.index("function dirty")]
    assert "st.opener" in close and "back.focus()" in close and 'tabindex: "0"' in b
