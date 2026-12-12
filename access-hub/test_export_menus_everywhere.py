"""Every export on the Hub dashboard is ONE 'Export ▾' button with a CSV / Excel / PDF menu (IIF only for the timesheet lines).

The menus are built by the shared exportMenu / exportWire helper, so these guards check the helper's contract and that every
export button is wired to its endpoint through it. Server behaviour is covered in test_export_formats_routes.py, test_export_render.py
and test_contact_routes.py.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parent / "templates" / "dashboard.html"
PACKED = Path(__file__).resolve().parents[1] / "deploy" / "installer" / "module-src" / "resources" / "templates" / "dashboard.html"

# button id -> (endpoint its menu downloads, true for the timesheet exports that also offer IIF)
EXPORTS = {
    "tse-export": ("/api/dashboard/timesheets.csv", True),       # Timesheets (payroll export)
    "hx-csv": ("/api/dashboard/timesheets/history.csv", False),  # History
    "hx-mo-csv": ("/api/dashboard/timesheets/monthly.csv", False),   # History, Monthly summary
    "clk-export": ("/api/dashboard/clock.csv", False),           # Clock
    "inv-export": ("/api/dashboard/inventory.csv", False),       # Inventory
    "inq-export-btn": ("/api/inquiries/export/csv", False),      # Quotes
    "users-export": ("/api/admin/users.csv", False),             # Users
    "workers-export": ("/api/dashboard/employees.csv", False),   # Workers (employees)
    "ct-export": ('API + "/export/csv"', False),                 # Contacts (API = /api/dashboard/contacts)
}


@pytest.fixture(scope="module")
def page() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def helper(page) -> str:
    a = page.index("function exportMenu(button, items)")
    return page[a:page.index("function exportWire", a)]


def _wire(page: str, ident: str) -> str:
    a = page.index(f'exportWire("{ident}"')
    return page[a:page.index(");\n", page.index("exportUrl(", a)) + 3]


def test_no_standalone_export_csv_button_or_link_remains(page):
    assert "Export CSV" not in page
    assert not re.search(r'<a[^>]*\.csv[^>]*download', page)
    assert not re.search(r'location\.href\s*=\s*[^;\n]*\.csv', page)


@pytest.mark.parametrize("ident", list(EXPORTS))
def test_each_export_is_one_menu_button_wired_through_the_helper(page, ident):
    endpoint, _iif = EXPORTS[ident]
    buttons = re.findall(rf'<button[^>]*id="{ident}"[^>]*>(.*?)</button>', page, re.S)
    assert len(buttons) == 1 and buttons[0].strip() == "Export &#9662;", ident
    assert page.count(f'exportWire("{ident}"') == 1, ident
    assert endpoint in _wire(page, ident), ident
    assert "exportUrl(" in _wire(page, ident)


def test_exactly_the_nine_exports_use_exportWire(page):
    wired = re.findall(r'exportWire\("([\w-]+)"', page)
    assert sorted(wired) == sorted(EXPORTS)


def test_every_menu_has_csv_excel_pdf_and_the_format_param_is_added_for_non_csv(page):
    assert '{ fmt: "csv", label: "CSV (spreadsheet)" }' in page
    assert '{ fmt: "xlsx", label: "Excel (.xlsx)" }' in page
    assert '{ fmt: "pdf", label: "PDF (printable)" }' in page
    url = page[page.index("function exportUrl("):]
    url = url[:url.index("async function exportDownload")]
    assert '"format=" + encodeURIComponent(fmt)' in url and 'fmt !== "csv"' in url


def test_iif_is_only_in_the_timesheet_export(page):
    assert page.count("iif: true") == 1 and "iif: true" in _wire_block(page, "tse-export")
    assert page.count('"IIF (QuickBooks)"') == 1
    assert page.count("timesheets.iif") == 1 and "timesheets.iif" in _wire_block(page, "tse-export")
    for ident in EXPORTS:
        if ident != "tse-export":
            assert "iif" not in _wire(page, ident).lower(), ident


def _wire_block(page: str, ident: str) -> str:
    a = page.index(f'exportWire("{ident}"')
    return page[a:page.index("}, { iif: true });", a) + 20]


def test_shared_helper_is_defined_exactly_once(page):
    assert page.count("function exportMenu(") == 1 and page.count("function exportWire(") == 1
    assert page.count("function exportDownload(") == 1 and page.count("function exportToast(") == 1


def test_helper_aria_keyboard_and_dismissal(helper):
    for token in ('setAttribute("role", "menu")', 'setAttribute("role", "menuitem")', 'setAttribute("aria-haspopup", "menu")',
                  'setAttribute("aria-expanded", "false")', 'setAttribute("aria-expanded", "true")', 'setAttribute("aria-controls"',
                  '"ArrowDown"', '"ArrowUp"', '"Home"', '"End"', '"Escape"', "button.focus()", "menu.contains(e.target)",
                  'classList.add("up")', 'classList.add("align-left")'):
        assert token in helper, token


def test_failures_are_shown_not_swallowed(page):
    d = page[page.index("async function exportDownload"):page.index("function exportMenu(button, items)")]
    assert "res.ok" in d and "exportToast(" in d and "res.status === 401" in d
    assert d.count("exportToast(") == 2                       # refused by the server (its message, or the expired session), and no connection
    assert 'role", "status"' in page and ".xm-toast" in page


def test_the_menu_fits_a_phone(page):
    assert "max-width:calc(100vw - 16px)" in page and ".tse-export-menu.up" in page and ".tse-export-menu.align-left" in page
    assert ".tse-export-menu button:focus-visible" in page


def test_users_and_workers_pdf_items_say_the_pin_columns_are_left_out(page):
    for ident in ("users-export", "workers-export"):
        w = _wire(page, ident)
        assert "PIN and password columns are not included in the PDF" in w and "pdf:" in w, ident
    assert page.count("PIN and password columns are not included in the PDF") == 2
    assert "titles: (opts.titles || {})" not in page and "(opts.titles || {})[f.fmt]" in page


def test_packaged_page_is_the_same_file():
    if PACKED.exists():
        assert PACKED.read_bytes() == TEMPLATE.read_bytes()
