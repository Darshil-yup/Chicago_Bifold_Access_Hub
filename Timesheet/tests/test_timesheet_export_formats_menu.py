"""Timesheet app: every export offers CSV, Excel and PDF (QuickBooks IIF only for the timesheet lines).

The scoped timesheet menu (format row, then scope) is covered in test_timesheet_export_menu.py; here: the three table exports
(job hours, employee hours, project status) and the shared exportMenu helper. Server side: test_export_formats_routes.py.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = REPO_ROOT / "Timesheet" / "templates" / "timesheet.html"
PACKED = REPO_ROOT / "deploy" / "installer" / "module-src" / "resources" / "templates" / "timesheet.html"

TABLE_BUTTONS = ("btnExportJobs", "btnExportPeople", "btnExportStatus")


@pytest.fixture(scope="module")
def page() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


def test_no_standalone_export_csv_button_remains(page):
    assert "Export CSV" not in page
    assert "exportTableToCsv" not in page and "text/csv" not in page          # no client-side CSV builder any more


@pytest.mark.parametrize("ident", TABLE_BUTTONS)
def test_each_table_export_is_one_export_menu_button(page, ident):
    btns = re.findall(rf'<button[^>]*id="{ident}"[^>]*>([^<]*)</button>', page)
    assert btns == ["Export ▾"]
    assert page.count(f'exportMenu($("#{ident}")') == 1


def test_table_menus_offer_csv_excel_pdf_and_no_iif(page):
    assert '{ fmt: "csv", label: "CSV (spreadsheet)" }' in page
    assert '{ fmt: "xlsx", label: "Excel (.xlsx)" }' in page
    assert '{ fmt: "pdf", label: "PDF (printable)" }' in page
    section = page[page.index("function formatItems(spec)"):page.index("// ── boot")]
    assert "iif" not in section.lower()
    assert page.count("EXPORT_FORMATS.map(") == 1


def test_table_exports_post_the_shown_cells_to_the_render_endpoint(page):
    body = page[page.index("async function exportTable("):page.index("// Scoped timesheet menu")]
    assert 'API + "/export/render"' in body and 'method: "POST"' in body
    assert "format: fmt" in body and "columns: data.columns" in body and "rows: data.rows" in body
    assert "There is nothing to export yet." in body
    pay = page[page.index("function tableToPayload("):page.index("async function exportTable(")]
    assert r"/^(0+(\.0+)?|[—–-])$/" in pay                                    # nothing entered stays a blank cell, as before


def test_iif_is_only_in_the_scoped_timesheet_menu(page):
    assert page.count('data-fmt="iif"') == 1 and 'value="iif"' in page
    assert page.count('"/export." + (fmt === "iif"') == 1


def test_shared_helper_is_defined_exactly_once_and_has_the_aria_contract(page):
    assert page.count("function exportMenu(") == 1 and page.count("function exportDownload(") == 1 and page.count("function exportToast(") == 1
    h = page.split("function exportMenu(button, items)")[1].split("function setExportFormat")[0]
    for token in ('setAttribute("role", "menu")', 'setAttribute("role", "menuitem")', 'setAttribute("aria-haspopup", "menu")',
                  'setAttribute("aria-expanded"', 'setAttribute("aria-controls"', '"Escape"', '"ArrowDown"', '"ArrowUp"',
                  "button.focus()", "menu.contains(e.target)"):
        assert token in h, token


def test_errors_show_a_message_including_the_pdf_limit_and_expired_session(page):
    d = page.split("async function exportDownload(")[1].split("function exportMenu(button, items)")[0]
    assert "res.ok" in d and "exportToast(" in d and "res.status === 401" in d and "Authorization" in d
    assert ".xm-toast" in page and 'setAttribute("role", "status")' in page


def test_menu_is_narrow_safe(page):
    assert "max-width:calc(100vw - 32px)" in page and ".export-dropdown.align-left" in page and ".export-dropdown.up" in page


def test_packaged_page_is_the_same_file():
    if PACKED.exists():
        assert PACKED.read_bytes() == TEMPLATE.read_bytes()
