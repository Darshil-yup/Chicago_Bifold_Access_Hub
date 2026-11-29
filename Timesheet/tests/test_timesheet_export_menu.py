"""Timesheet app: one Export button; its menu has a format row (CSV | Excel | PDF | IIF) and then the three scopes.

Deliberately changed when every export got the multi-format menu: the two format groups (CSV, QuickBooks) became ONE row of
four formats chosen first, then a single set of scope entries, so the menu stays short.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = REPO_ROOT / "Timesheet" / "templates" / "timesheet.html"
PACKED = REPO_ROOT / "deploy" / "installer" / "module-src" / "resources" / "templates" / "timesheet.html"


@pytest.fixture(scope="module")
def page() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def wrap(page) -> str:
    a = page.index('<div class="export-wrap" id="exportWrap">')
    return page[a:page.index('id="btnSave"', a)]


def test_single_export_button(wrap, page):
    assert page.count('id="btnExportMenu"') == 1
    btn = re.search(r"<button[^>]*id=\"btnExportMenu\"[^>]*>([^<]*)</button>", wrap)
    assert btn.group(1) == "Export ▾"
    assert 'aria-haspopup="menu"' in btn.group(0) and 'aria-expanded="false"' in btn.group(0)
    assert "Export CSV" not in wrap
    assert "optFmtCsv" not in page


def test_format_row_then_the_three_scopes(wrap):
    menu = wrap[wrap.index('id="exportDropdown"'):]
    assert 'role="menu"' in menu.split(">")[0]
    row = menu[menu.index('class="export-fmt"'):menu.index("</div>", menu.index('class="export-fmt"'))]
    assert 'role="group"' in row and "data-row" in row
    fmts = re.findall(r'role="menuitemradio" aria-checked="(\w+)"[^>]*data-fmt="(\w+)"[^>]*>([^<]*)</button>', row)
    assert fmts == [("true", "csv", "CSV"), ("false", "xlsx", "Excel"), ("false", "pdf", "PDF"), ("false", "iif", "IIF")]
    scopes = re.findall(r'<button[^>]*role="menuitem"[^>]*data-scope="(\w+)"', menu)
    assert scopes == ["all", "one", "custom"]
    assert "This week — All workers" in menu and "Custom date range &amp; worker selection…" in menu
    assert menu.count('class="export-one-name"') == 1


def test_selected_worker_entry_hides_for_all_workers(page):
    sync = page.split("function syncExportNames()")[1].split("function selectWorker")[0]
    assert 'querySelectorAll(".export-opt-one")' in sync and ".hidden = !m.one" in sync


def test_scope_click_uses_the_chosen_format_and_the_custom_dialog_is_preset_to_it(page):
    click = page.split('for (const opt of expDrop.querySelectorAll(".export-opt")) {')[1]
    assert "const fmt = expFmt;" in click
    custom = click.split("} else {")[1].split("modal.hidden = false")[0]
    assert "setExportFormat(fmt)" in custom
    sel = page[page.index('<select id="expFormat">'):]
    sel = sel[:sel.index("</select>")]
    assert re.findall(r'value="(\w+)"', sel) == ["csv", "xlsx", "pdf", "iif"]


def test_urls_per_format(page):
    t = page.split("function triggerExport(")[1].split("function tableToPayload")[0]
    assert '"/export." + (fmt === "iif" ? "iif" : "csv")' in t
    assert 'qs.set("format", fmt)' in t and 'fmt === "xlsx" || fmt === "pdf"' in t


def test_keyboard_and_edge_handling_live_in_the_shared_helper(page):
    block = page.split("function exportMenu(button, items)")[1].split("function setExportFormat")[0]
    for token in ('"Escape"', '"ArrowDown"', '"ArrowUp"', '"ArrowRight"', '"Home"', '"End"', "button.focus()", 'setAttribute("aria-expanded"',
                  'classList.add("up")', 'classList.add("align-left")', "menu.contains(e.target)"):
        assert token in block, token
    assert ".export-dropdown.up" in page and ".export-dropdown.align-left" in page and "max-width:calc(100vw - 32px)" in page
    assert ".export-opt:focus-visible" in page and ".export-fmt-opt:focus-visible" in page


def test_elevated_role_and_self_view_rule_kept(page):
    assert 'exportWrap.hidden = !adminMode || !(role === "admin" || role === "payroll" || role === "accountant")' in page


def test_packaged_page_is_the_same_file():
    if PACKED.exists():
        assert PACKED.read_bytes() == TEMPLATE.read_bytes()
