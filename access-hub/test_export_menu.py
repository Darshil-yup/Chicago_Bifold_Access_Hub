"""Dashboard Timesheets view: ONE Export button that opens a CSV / Excel / PDF / IIF menu (built by the shared exportMenu helper).

Deliberately changed when every export got the multi-format menu: the menu is no longer hand-written markup (it is created by
exportMenu/exportWire), so these tests check the button, the wiring and the helper's behaviour instead.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parent / "templates" / "dashboard.html"
PACKED = Path(__file__).resolve().parents[1] / "deploy" / "installer" / "module-src" / "resources" / "templates" / "dashboard.html"


@pytest.fixture(scope="module")
def page() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def bar(page) -> str:
    start = page.index('<strong class="note" style="font-size:12.5px;">Payroll export</strong>')
    return page[start:page.index('id="tse-summary-wrap"', start)]


@pytest.fixture(scope="module")
def helper(page) -> str:
    a = page.index("function exportMenu(button, items)")
    return page[a:page.index("function exportWire", a)]


def test_one_export_button_and_no_separate_iif_button(bar):
    buttons = re.findall(r"<button[^>]*>.*?</button>", bar, re.S)
    export = [b for b in buttons if 'id="tse-export"' in b]
    assert len(export) == 1 and "Export" in export[0] and "&#9662;" in export[0]
    assert "Export CSV" not in bar and ".IIF (QuickBooks)" not in bar
    assert 'class="btn sm"' in export[0]
    assert 'role="menuitem"' not in bar            # the items come from the shared helper


def test_the_timesheets_menu_offers_csv_excel_pdf_and_iif(page):
    assert '{ fmt: "csv", label: "CSV (spreadsheet)" }' in page
    assert '{ fmt: "xlsx", label: "Excel (.xlsx)" }' in page
    assert '{ fmt: "pdf", label: "PDF (printable)" }' in page
    assert 'label: "IIF (QuickBooks)"' in page
    wire = page[page.index('exportWire("tse-export"'):]
    wire = wire[:wire.index("}, { iif: true });")]
    assert "exportRangeParams().toString()" in wire
    assert '"/api/dashboard/timesheets.csv"' in wire and '"/api/dashboard/timesheets.iif"' in wire


def test_helper_sets_the_aria_contract(helper):
    for token in ('setAttribute("role", "menu")', 'setAttribute("role", "menuitem")', 'setAttribute("aria-haspopup", "menu")',
                  'setAttribute("aria-expanded", "false")', 'setAttribute("aria-expanded", "true")', 'setAttribute("aria-controls"'):
        assert token in helper, token


def test_keyboard_and_dismissal_wiring(helper):
    for token in ('"Escape"', '"ArrowDown"', '"ArrowUp"', '"Home"', '"End"', "button.focus()", "menu.contains(e.target)"):
        assert token in helper, token
    assert helper.count("close(false)") >= 2 and helper.count("close(true)") >= 2   # outside click / Tab ; Escape / choosing


def test_menu_styles_have_a_focus_ring_edge_flips_and_a_narrow_width_limit(page):
    assert ".tse-export-menu button:focus-visible" in page
    assert ".tse-export-menu.up" in page and ".tse-export-menu.align-left" in page
    assert "max-width:calc(100vw - 16px)" in page


def test_every_other_export_still_exists_under_its_old_id(page):
    for ident in ("clk-export", "inv-export", "hx-csv", "ct-export", "inq-export-btn", "users-export", "workers-export"):
        assert f'id="{ident}"' in page


def test_packaged_page_is_the_same_file():
    if PACKED.exists():
        assert PACKED.read_bytes() == TEMPLATE.read_bytes()
