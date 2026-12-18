# access-hub/test_invoice_page.py
import json
import re
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import invoice_rules as rules
from main import app

client = TestClient(app)
HERE = Path(__file__).parent
IDS = ["detail-invoices", "iv-search", "iv-status", "iv-from", "iv-to", "iv-fields-toggle", "iv-deposit", "iv-add", "iv-export", "iv-fields",
       "iv-f-number", "iv-f-customer", "iv-f-job", "iv-f-notes-q", "iv-f-clear", "iv-notice", "iv-chips", "iv-rows", "iv-empty", "iv-count",
       "iv-prev", "iv-next", "iv-modal-bg", "iv-modal", "iv-dialog"]


def _page():
    r = client.get("/dashboard")
    assert r.status_code == 200
    return r.text


def _js(name="invoices.js"):
    r = client.get(f"/static/{name}")
    assert r.status_code == 200
    return r.text


def test_dashboard_has_the_invoice_section_and_every_id_the_script_reads():
    html = _page()
    for i in IDS:
        assert f'id="{i}"' in html, i
    assert 'id="iv-type"' not in html                                  # the three types are chips, not a dropdown
    assert 'data-anchor="invoices"' in html and "/dashboard#invoices" in html
    assert html.index("/static/invoice_math.js") < html.index("/static/invoices.js")


def test_every_id_the_script_reads_exists_in_the_page():
    html, js = _page(), _js()
    used = set(re.findall(r'\$\("(iv-[a-z-]+)"\)', js))
    assert used, "the script should read some iv- ids"
    for i in used:
        assert f'id="{i}"' in html, i


def test_the_card_sits_outside_every_page_section():
    html = _page()
    before = html[:html.index('id="iv-modal-bg"')]
    assert before.rfind("</section>") > before.rfind("<section")


def test_script_uses_the_documented_endpoints_and_never_card_or_bank_data():
    js = _js()
    assert 'var API = "/api/dashboard/invoices"' in js
    for frag in ("/lookups", "/next-number", "/payments", "/jobs/", "/pdf", "/export?", "/references", "/drafts/deposit", "/drafts/final"):
        assert frag in js, frag
    low = js.lower()
    for bad in ("card_number", "cvv", "routing", "account_number", "password"):      # a method NAME (ACH, Check) is not account data
        assert bad not in low, bad


def test_card_is_an_accessible_dialog_with_guards():
    js = _js()
    assert "aria-modal" in js and "aria-labelledby" in js and '"Escape"' in js
    assert "Discard your changes?" in js and "Keep editing" in js
    assert '"(unknown)"' in js and "dataset.start" in js and "v !== was" in js and "v[k] !== ln.start[k]" in js
    assert js.count("if (st.busy) return;") >= 4 and "removed: st.removed.slice()" in js


def test_make_pdf_is_guarded_against_a_double_click():
    js = _js()
    f = js[js.index("function makePdf"):js.index("function fromDeposit")]
    assert f.index("if (st.busy) return;") < f.index("window.open") and "setBusy(true)" in f and "setBusy(false)" in f


def test_list_has_type_chips_field_search_and_dashes_for_zero():
    js = _js()
    assert "hubInvoiceFields" in js and "invoice_type" in js and '"iv-type"' not in js
    assert 'Number(v) === 0 ? "\u2014"' in js


def test_failed_first_load_can_be_retried():
    js = _js()
    show = js[js.index("function show()"):]
    assert ".catch(" in show and "st.loaded = false" in show.split(".catch(")[1]


def test_hub_css_styles_the_page_and_the_lines_scroll_on_a_phone():
    css = client.get("/static/hub.css").text
    assert "#detail-invoices .iv-chips" in css and "#iv-modal .iv-lines-wrap { overflow-x:auto; }" in css


def test_hash_router_page_meta_nav_and_cache_buster_know_invoices():
    html = _page()
    block = html[html.index("HASH_TO_SECTION"):]
    assert 'invoices: "invoices"' in block.split("}")[0]
    assert re.search(r'^\s*invoices:\s*\["Invoices"', html, re.M)
    nav = (HERE / "templates" / "_hubnav.html").read_text(encoding="utf-8")
    assert nav.index("'/dashboard#purchasing'") < nav.index("'/dashboard#invoices'") and "'invoices':" in nav
    main = (HERE / "main.py").read_text(encoding="utf-8")
    assert '"invoice_math.js", "invoices.js"' in main


def test_packaged_copies_match_the_source():
    res = HERE.parent / "deploy" / "installer" / "module-src" / "resources"
    for rel in ("static/invoices.js", "static/invoice_math.js", "static/hub.css", "templates/dashboard.html", "templates/_hubnav.html"):
        assert (res / rel).read_bytes() == (HERE / rel).read_bytes(), rel


CASES = [
    ("Final", {"freight_cost": "24", "freight_markup": "0"},
     [{"qty": "2", "unit_price": "29.58"}, {"qty": "2", "unit_price": "47.94"}]),                        # Thomas Door
    ("Final", {"used_payment_method": "Credit Card", "freight_cost": "24", "freight_markup": "0", "cc_percent": "3.4", "cc_fixed": "0.30"},
     [{"qty": "2", "unit_price": "29.58"}, {"qty": "2", "unit_price": "47.94"}]),
    ("Deposit", {}, [{"qty": "", "unit_price": "61692.42"}, {"qty": "1", "unit_price": ""}]),            # Cuba City School
    ("Final", {"used_payment_method": "Credit Card", "previous_payments": "31034.21"}, [{"qty": "", "unit_price": "61692.42"}]),       # default card rate
    ("Final", {"freight_cost": "10.01", "freight_markup": "15", "tax_amount": "12.345", "previous_payments": "50"},
     [{"qty": "3", "unit_price": "0.335"}, {"qty": "3", "unit_price": "0.335"}, {"qty": "-1.5", "unit_price": "0.5"}]),
    ("Final", {"used_payment_method": "Credit Card", "previous_payments": "500", "cc_percent": "3.5", "cc_fixed": "0"}, [{"qty": "1", "unit_price": "100"}]),
    ("Deposit", {}, [{"qty": "1", "unit_price": "0.05"}]),
    ("Final", {"freight_cost": "1234.5678", "freight_markup": "12.5"}, [{"qty": "7.25", "unit_price": "1999.9999"}]),
    ("Quote", {"freight_cost": "24", "tax_state": "7", "previous_payments": "100", "used_payment_method": "Credit Card"}, [{"qty": "1", "unit_price": "1000"}]),   # no deposit, no card charge
    ("Invoice", {"used_payment_method": "credit card", "freight_cost": "24", "freight_markup": "0"}, [{"qty": "2", "unit_price": "29.58"}]),            # paid by card: the charge applies
    ("Final", {"tax_state": "6.25", "tax_county": "0.75", "tax_district": "0.5"}, [{"qty": "1", "unit_price": "3500"}]),                  # worked out: 7.5%
    ("Final", {"tax_state": "6.25", "non_taxable": "500.55", "freight_cost": "24"}, [{"qty": "3", "unit_price": "333.33"}]),             # non-taxable part
    ("Final", {"tax_state": "7", "tax_amount": "0"}, [{"qty": "1", "unit_price": "100"}]),                                              # typed zero wins
    ("Invoice", {"tax_county": "0.333", "previous_payments": "10"}, [{"qty": "7", "unit_price": "1.11"}]),
    ("Deposit", {"deposit_percent": "33.333"}, [{"qty": "1", "unit_price": "1000.01"}]),
    ("Deposit", {"deposit_percent": "0"}, [{"qty": "1", "unit_price": "1000"}]),
]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_live_totals_in_the_browser_match_the_server_to_the_cent():
    script = ("var M = require(%s); var cases = %s; console.log(JSON.stringify(cases.map(function (c) { return M.totals(c[0], c[1], c[2]); })));"
              % (json.dumps(str(HERE / "static" / "invoice_math.js")), json.dumps(CASES)))
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=60, check=True).stdout
    got = json.loads(out)
    for (kind, values, lines), js in zip(CASES, got):
        py = rules.totals(kind, values, lines)
        assert {k: Decimal(js[k]) / 100 for k in py} == py, (kind, values, lines)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_preview_takes_exponent_numbers_and_the_settings_card_rate():
    script = ("var M = require(%s); var ln = [{qty: '1e1', unit_price: '1e1'}], one = [{qty: '1', unit_price: '100'}];"
              "console.log(JSON.stringify([M.totals('Final', {}, ln).subtotal, M.units('1e5'), M.units('1e999'), M.units('NaN'), M.units('Infinity'),"
              " M.totals('Final', {used_payment_method: 'Credit Card'}, one, {cc_percent: 3, cc_fixed: 0.25}).cc_charge, M.totals('Final', {used_payment_method: 'Credit Card'}, one).cc_charge]));"
              % json.dumps(str(HERE / "static" / "invoice_math.js")))
    got = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=60, check=True).stdout)
    assert got == [10000, 1000000000, None, None, None, int(rules.card_fee(100, "3", "0.25")[1] * 100), int(rules.card_fee(100, "3.4", "0.30")[1] * 100)]


def test_a_new_line_cannot_be_moved_above_a_saved_one():
    js = (HERE / "static" / "invoices.js").read_text(encoding="utf-8")
    assert "st.lines[Math.min(i, j)].id && !st.lines[Math.max(i, j)].id" in js and "calcSettings());" in js


def test_open_invoices_show_their_status_in_red():
    js = (HERE / "static" / "invoices.js").read_text(encoding="utf-8")
    css = (HERE / "static" / "hub.css").read_text(encoding="utf-8")
    assert 'r === "Pending" || r === "Paid Partial"' in js and 'typeRole(d.invoice_type) !== "Quote"' in js and '{ "class": "iv-open" }' in js and '" declined"' in js
    assert "td.iv-open { color:var(--bad)" in css


def test_the_card_has_the_workbook_sections_the_part_finder_and_the_lines_report():
    js = _js()
    for frag in ('"Terms and payment"', '"Shipping"', '"Project specification (printed on the Install Cover)"', "packagesBox(c)", "M.qbBreakup",
                 "function partPicker", "/api/dashboard/parts?page_size=8", '"export-lines"', '"export-payment-log"', "payment_terms: 1", '["Invoice", "Invoice"], ["Quote", "Quote"]'):
        assert frag in js, frag
    html = (HERE / "templates" / "dashboard.html").read_text(encoding="utf-8")
    assert 'id="iv-lines-export"' in html and 'id="iv-log-export"' in html and 'value="Paid in Full"' in html


def test_the_card_can_reopen_a_printed_invoice_and_a_payment_always_names_its_invoice():
    js = (HERE / "static" / "invoices.js").read_text(encoding="utf-8")
    assert "Reopen to edit" in js and "function reopen" in js and 'issued_on: ""' in js and "Set it back to Draft" not in js
    assert 'nameFor(CAT.statuses, "Pending")' in js and 'status: "Draft"' not in js                                  # a new invoice starts Pending
    assert "datalist" not in js.split("function partPicker")[0] and "function grow" in js and 'rows: "2"' not in js     # pick lists are drop-downs; line text cells grow
    assert js.index('"Notes") body.appendChild(linesBox') > 0 and js.index('["Notes", [["notes"') < js.index('["Amounts", [')          # header, notes, lines, then the money
    assert "function searchable" in js and "> 15) searchable(input)" in js and "#iv-modal .iv-combo-list" in (HERE / "static" / "hub.css").read_text(encoding="utf-8")
    assert "function helpDialog" in js and '"About the fields"' in js and "list.addEventListener(\"mousedown\"" in js and '"(none)"' in js
    import re as _re
    keys = set(_re.findall(r"\[\"([a-z_0-9]+)\", \"[^\"]+\"(?:, \"[a-z_]+\")*(?:, \"[a-z]+\")?\]", js.split("var GROUPS")[1].split("var LISTS")[0]))
    import invoice_defaults
    assert keys and keys <= set(invoice_defaults.HELP), sorted(keys - set(invoice_defaults.HELP))      # every field on the card has its starting help text (it lives in Access)
    assert "iv-help-head" in js and "iv-help-body" in js, "the help window keeps its close buttons fixed while the field list scrolls"
    assert "status_updated === false" in js and "the invoice status was not updated" in js
    assert "iv-pay-mine" not in js and "invoice_id: c.id" in js


def test_the_card_edits_a_locked_invoice_as_a_revision_and_the_page_has_payments_and_documents_views():
    js = (HERE / "static" / "invoices.js").read_text(encoding="utf-8")
    html = (HERE / "templates" / "dashboard.html").read_text(encoding="utf-8")
    assert "function askRevise" in js and "revise: !!c.revising" in js and '"Edit as new revision"' in js and "Attention: you are changing" in js
    for view in ("invoices", "payments", "documents"):
        assert f'id="iv-tab-{view}"' in html and f'id="iv-view-{view}"' in html
    assert js.count("The payments could not be listed.") == 1 and "function unknownText" in js
    assert "c.id && locked && st.owner" in js and "iv-pay-more" in js and "function buildSteps" in js and "STEP_REQUIRED" in js and 'aria-label": "Invoice sections"' in js and "Next section" in js and "it.bx.hidden = k !== cur" in js     # the section stepper shows one section at a time
    assert "/payments-log?" in js and "/documents?q=" in js and "function setView" in js
