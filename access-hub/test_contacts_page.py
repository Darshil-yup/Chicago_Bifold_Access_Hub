import re

from fastapi.testclient import TestClient

from main import app

client = TestClient(app)
IDS = ["detail-contacts", "ct-search", "ct-type", "ct-state", "ct-active", "ct-add", "ct-export", "ct-synced", "ct-rows",
       "ct-count", "ct-prev", "ct-next", "ct-empty", "ct-modal-bg", "ct-modal", "ct-dialog",
       "ct-fields-toggle", "ct-fields", "ct-f-company", "ct-f-name", "ct-f-email", "ct-f-phone", "ct-f-city", "ct-f-clear",
       "ct-view-toggle", "ct-table-view", "ct-board-wrap", "ct-board", "ct-board-status"]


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


# The Access attachment-type columns (ProfilePicture / Documents) and anything password-like must never travel as DATA:
# no payload/object key, no bracket lookup, no property read, no quoted column name.  The documents ENDPOINT urls
# ("/documents", "/documents/<id>/download") and the visible label text "Documents" stay allowed.
SECRET_DATA = re.compile(
    r"password|profile_?picture"
    r"|[{,]\s*[\"']?documents[\"']?\s*:"           # key in an object literal / payload body  ({Documents: ..}, {"documents": ..})
    r"|\[\s*[\"']documents[\"']\s*\]"              # row["Documents"]
    r"|[\[,]\s*[\"']documents[\"']\s*[\],]"        # a column-name list  ["Name", "Documents"]
    r"|\.documents\b",                             # row.documents
    re.I)


def _secret_hits(js):
    return [m.group(0) for m in SECRET_DATA.finditer(js)]


def test_secret_guard_catches_the_bad_shapes_and_allows_the_endpoint():
    for bad in ['{Documents: 1}', '{"documents": []}', "row['Documents']", 'c.documents', '"ProfilePicture"', "profile_picture", "password"]:
        assert _secret_hits(bad), bad
    for ok in ['url + "/documents"', '"/documents/" + id + "/download"', 'box("Documents", add)', 'text = "No documents yet."']:
        assert not _secret_hits(ok), ok


def test_script_never_asks_for_secret_fields():
    html = _page()
    block = html[html.index("/* contacts module */"):html.index("/* end contacts module */")]
    assert _secret_hits(block) == []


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


# ── per-field search ────────────────────────────────────────────────────────

def test_field_search_row_has_five_labelled_inputs_and_a_clear_control():
    html = _page()
    for key, label in (("company", "Company"), ("name", "Name"), ("email", "Email"), ("phone", "Phone"), ("city", "City")):
        tag = re.search(r'<input[^>]*id="ct-f-%s"[^>]*>' % key, html).group(0)
        assert 'class="ctl"' in tag and f'placeholder="{label}"' in tag and "aria-label=" in tag, key
    toggle = re.search(r'<button[^>]*id="ct-fields-toggle"[^>]*>', html).group(0)
    assert 'aria-expanded=' in toggle and 'aria-controls="ct-fields"' in toggle
    clear = re.search(r'<button[^>]*id="ct-f-clear"[^>]*>[^<]*</button>', html).group(0)
    assert ">Clear<" in clear


def test_field_values_travel_with_every_list_summary_and_export_request():
    b = _block()
    qs = b[b.index("function qs()"):b.index("function fillSelect")]
    assert "FIELD_IDS" in qs and "p.set(k" in qs
    for key in ("company", "name", "email", "phone", "city"):
        assert f'{key}: "ct-f-{key}"' in b, key
    # Deliberately changed: the export is an exportWire menu (csv/xlsx/pdf) that builds its URL from the same qs().
    assert 'exportWire("ct-export"' in b and "/export/csv" in b and "qs()" in b[b.index('exportWire("ct-export"'):][:200]
    tail = b[b.index("var timer;"):]                             # every field box is wired to the same debounce as the search
    assert "Object.keys(FIELD_IDS).forEach" in tail and "setTimeout(reload, 250)" in tail[tail.index("Object.keys(FIELD_IDS).forEach"):][:300]


def test_field_search_is_debounced_cleared_and_counted():
    b = _block()
    tail = b[b.index("var timer;"):]
    assert "setTimeout(reload, 250)" in tail
    assert "ct-f-clear" in tail and "function syncFields" in b


# ── Datasheet / Pipeline ────────────────────────────────────────────────────

def test_view_toggle_matches_the_quotes_toggle_markup_and_order():
    html = _page()
    i = html.index('id="ct-view-toggle"')
    seg = html[i - 120:i + 700]
    assert '<div class="vseg" role="group" aria-label="View mode" id="ct-view-toggle">' in seg
    assert seg.index('data-ct-view="pipeline"') < seg.index('data-ct-view="datasheet"')      # Pipeline first, like Quotes
    assert 'title="Pipeline view' in seg and 'title="Datasheet view, like the Access table"' in seg
    assert "aria-pressed" in seg and 'id="ct-table-view"' in html and 'id="ct-board"' in html


COLUMNS = ["#", "Company", "Name", "Type", "Business phone", "Mobile phone", "Email", "City", "State", "ZIP", "Job title",
           "Address 1", "Country", "Payment terms", "Credit limit", "Active", "Date modified", "Modified by"]


def _sheet():
    html = _page()
    i = html.index('id="ct-table-view"')
    return html[i:html.index("</section>", i)]


def test_datasheet_uses_the_quotes_dsheet_classes_and_columns():
    sheet = _sheet()
    assert '<div class="panel" id="ct-table-view">' in _page()
    assert '<div class="dsheet-wrap" id="ct-datasheet">' in sheet and '<table class="dsheet">' in sheet
    head = sheet[sheet.index("<thead>"):sheet.index("</thead>")]
    labels = re.findall(r"<th(?:\s[^>]*)?>(?:<button[^>]*>)?([^<]*)", head)
    assert labels == COLUMNS
    assert '<th class="rs">' in head
    assert 'id="ct-rows"' in sheet and "<tbody" in sheet


def test_every_sortable_header_is_a_button_with_aria_sort_and_an_arrow():
    sheet = _sheet()
    head = sheet[sheet.index("<thead>"):sheet.index("</thead>")]
    sortable = re.findall(r'<th data-sort="(\w+)" aria-sort="none"><button type="button" class="ds-sort">', head)
    assert set(sortable) >= {"company", "name", "contact_type", "business_phone", "mobile_phone_1", "email", "city", "state", "zip",
                             "job_title", "address_1", "country", "credit_limit", "active", "date_modified", "modified_by"}
    css = re.sub(r"\s+", " ", _page())
    assert ".ds-sort::after" in css and 'th[aria-sort="ascending"] .ds-sort::after' in css and 'th[aria-sort="descending"] .ds-sort::after' in css
    b = _block()
    assert "aria-sort" in b[b.index("function markSort"):][:500]


def test_datasheet_footer_is_the_quotes_pagination_bar():
    sheet = _sheet()
    assert 'display:flex; justify-content:space-between; align-items:center; padding:16px 26px; border-top:1px solid var(--border); font-size:13px; color:var(--muted);' in sheet
    assert '<span id="ct-count">Showing 0 of 0</span>' in sheet
    assert '<button class="btn sm ghost" id="ct-prev" type="button" disabled>Previous</button>' in sheet
    assert '<button class="btn sm ghost" id="ct-next" type="button" disabled>Next</button>' in sheet
    b = _block()
    load = b[b.index("function load()"):b.index("function reload")]
    assert '"Showing "' in load and r"\u2013" in load and "toLocaleString()" in load and '" contacts"' in load
    assert "var pages" in load and load.index("var pages") < load.index("st.page > pages")


def test_datasheet_rows_have_row_numbers_titles_dimming_and_open_the_card():
    b = _block()
    load = b[b.index("function load()"):b.index("function reload")]
    assert '"rs"' in load and "firstNo" in load and "title:" in load
    assert 'tabindex: "0"' in load and "openCard(c.id, tr)" in load and "opacity" in load
    assert "function termName" in b and "credit_limit" in load and "date_modified" in load


def test_view_choice_is_remembered_in_local_storage_guarded_by_try():
    b = _block()
    assert "localStorage.getItem" in b and "localStorage.setItem" in b
    for needle in ("localStorage.getItem", "localStorage.setItem"):
        i = b.index(needle)
        assert "try {" in b[max(0, i - 120):i], needle


def test_pipeline_loads_summary_then_25_cards_per_column_and_pages_with_show_more():
    b = _block()
    assert 'API + "/summary?"' in b
    assert "var PAGE_CARDS = 25" in b
    assert "Show more" in b and "function showMore" in b
    board = b[b.index("var NO_TYPE"):b.index("function dialog")]
    assert 'p.set("contact_type"' in b and "__none__" in b
    assert "page_size" in board and "Promise.all" in board
    assert "col.count" in board                       # header shows the true total, not the number of cards loaded


def test_pipeline_cards_open_the_same_card_and_are_real_buttons():
    b = _block()
    card = b[b.index("function cardEl"):b.index("function renderCol")]
    assert 'el("button"' in card and "openCard(c.id, main)" in card
    assert "Inactive" in card and "ct-card-main" in card
    assert "ct-board .ct-card-main" in b[b.index("function closeCard"):b.index("function dirty")]


def test_board_scrolls_inside_its_container_with_280px_columns_and_sticky_headers():
    html = _page()
    css = re.sub(r"\s+", " ", html)
    assert re.search(r"\.ct-board \{[^}]*overflow:auto", css)
    assert re.search(r"\.ct-col \{[^}]*flex:0 0 280px", css)
    assert re.search(r"\.ct-col-head \{[^}]*position:sticky", css)


def test_contacts_block_builds_dom_with_text_content_only():
    b = _block()
    assert "innerHTML" not in b and "insertAdjacentHTML" not in b and "outerHTML" not in b


# ── view on map ─────────────────────────────────────────────────────────────

def test_map_link_is_a_google_maps_search_url_in_a_new_tab_without_a_key_or_iframe():
    b = _block()
    assert "https://www.google.com/maps/search/?api=1&query=" in b
    assert "encodeURIComponent(" in b[b.index("function mapUrl"):b.index("function mapUrl") + 600]
    assert 'target: "_blank"' in b and 'rel: "noopener noreferrer"' in b
    assert "iframe" not in b and "&key=" not in b
    assert "View on map" in b


def test_map_button_is_in_the_address_box_and_follows_unsaved_edits():
    b = _block()
    assert 'g[0] === "Address"' in b and 's[0] === "Address"' in b
    assert "function hasMapAddress" in b and "aria-disabled" in b
    form = b[b.index('var form = el("form"'):b.index("function collect")]
    assert 'addEventListener("input"' in form and "setMapLink(" in form
    zipjs = b[b.index('if (kind === "zip")'):b.index("return wrap;")]
    assert "dispatchEvent" in zipjs                      # a ZIP-filled city/state also refreshes the link


# ── documents box (Notes | Documents split) ─────────────────────────────────

def _docs_js():
    b = _block()
    return b[b.index("// ── Documents box"):b.index("function readRow(c)")]


def test_notes_and_documents_are_two_boxes_in_one_split_row_for_view_and_edit():
    b = _block()
    assert b.count("splitRow(") == 3  # definition + read mode + edit mode
    assert '["Notes", [["notes"' not in b  # notes no longer a full-width form group
    assert 'box("Documents", add)' in b and "No notes." in b
    html = _page()
    assert "@media (min-width:720px) { .ct-split { grid-template-columns:minmax(0, 1fr) minmax(0, 1fr); } }" in html
    assert ".ct-split { display:grid; grid-template-columns:minmax(0, 1fr);" in html


def test_documents_box_has_its_ids_and_calls_the_four_endpoints():
    js = _docs_js()
    for i in ["ct-doc-box", "ct-doc-add", "ct-doc-drop", "ct-doc-file", "ct-doc-list", "ct-doc-msg", "ct-doc-note", "ct-doc-count"]:
        assert f'"{i}"' in js, i
    assert '"/documents"' in js and '"DELETE"' in js and "/download" in js and "?inline=1" in js
    assert 'multiple: "multiple"' in js and 'rel: "noopener noreferrer"' in js
    for text in ["Add document", "Drop files here or click Add document", "No documents yet.", "Save the contact first, then add documents.",
                 "This removes the file from the shared folder.", "They are not part of Save."]:
        assert text in js, text


def test_documents_code_uses_progress_events_and_no_markup_strings():
    js = _docs_js()
    assert "xhr.upload.onprogress" in js and "new XMLHttpRequest()" in js
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js
    assert _secret_hits(js) == []
