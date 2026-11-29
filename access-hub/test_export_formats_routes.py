"""
Every Hub export endpoint in three formats. `?format=` is csv (default, byte-identical to what the endpoint always
produced: compared with the golden files in golden_exports/), xlsx or pdf. The Timesheet app's own export is covered in
Timesheet/tests/test_export_formats_routes.py.

To regenerate the golden files from the CURRENT endpoints (only when a CSV is changed on purpose):
    GOLDEN_CAPTURE=1 python -m pytest test_export_formats_routes.py -q
"""
from __future__ import annotations

import io
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

import app_users
import config
import dashboard_auth
import console_routes
from main import app
from Timesheet import db as tdb
from test_inquiry_routes import SAMPLE_INQUIRIES

GOLDEN = Path(__file__).resolve().parent / "golden_exports"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

TS_Q = "from=2026-09-06&to=2026-09-12&employee=Alpha,Bravo"
HIST_Q = "from=2026-09-01&to=2026-09-30"
CLOCK_Q = "from=2026-09-07&to=2026-09-08"

# name -> (url, golden file, first header label, filename stem expected in Content-Disposition)
ENDPOINTS = {
    "employees": ("/api/dashboard/employees.csv", "employees.csv", "Emp ID", "timesheet-workers"),
    "timesheets": (f"/api/dashboard/timesheets.csv?{TS_Q}", "timesheets.csv", "Week start", "timesheet-2026-09-06_2026-09-06_Alpha-Bravo"),
    "history": (f"/api/dashboard/timesheets/history.csv?{HIST_Q}", "history.csv", "Week starting", "timesheet-history_2026-09-01_to_2026-09-30"),
    "clock": (f"/api/dashboard/clock.csv?{CLOCK_Q}", "clock.csv", "Employee", "clock-2026-09-07_2026-09-08"),
    "inventory": ("/api/dashboard/inventory.csv?date=2026-09-01", "inventory.csv", "Date", "inventory-2026-09-01"),
    "inquiries": ("/api/inquiries/export/csv?q=", "inquiries.csv", "Inquiry #", "inquiries_export"),
    "users": ("/api/admin/users.csv", "users.csv", "User ID", "app-users"),
}


_TABLES = ("entries", "clock_events", "change_requests", "employees")


def _snapshot() -> dict:
    """The shared test timesheet database is copied from the real one: put back exactly what this module replaces."""
    conn = tdb.get_connection()
    try:
        return {t: ([c[1] for c in conn.execute(f"PRAGMA table_info({t})")], [tuple(r) for r in conn.execute(f"SELECT * FROM {t}")])
                for t in _TABLES}
    finally:
        conn.close()


def _restore(saved: dict) -> None:
    conn = tdb.get_connection()
    try:
        with conn:
            for t in ("entries", "clock_events", "change_requests", "employees"):
                conn.execute(f"DELETE FROM {t}")
            for t in ("employees", "entries", "clock_events", "change_requests"):
                cols, rows = saved[t]
                if rows:
                    conn.executemany(f"INSERT INTO {t} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", rows)
    finally:
        conn.close()


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    tdb.init_db()
    saved = _snapshot()
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_SECRET", "fixed-test-secret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])

    conn = tdb.get_connection()
    try:
        with conn:
            for t in ("entries", "clock_events", "change_requests", "employees"):
                conn.execute(f"DELETE FROM {t}")
            for emp_id, name, role, active, cid, pin in (("A1", "Alpha", "employee", 1, 101, "0042"),
                                                         ("B1", "Bravo", "admin", 1, None, ""),
                                                         ("C1", "Zoë Charlie", "employee", 0, 103, "7777")):
                conn.execute("INSERT INTO employees (emp_id, name, role, active, contact_id, pin) VALUES (?,?,?,?,?,?)",
                             (emp_id, name, role, active, cid, pin))
            lines = [
                ("E1", "Alpha", "Job One", "FAB", 'Cut "glass", then pack', 0, 8, 7.5, 0, 0, 0, 0, 15.5, "2026-09-06", 37, 2026, "Submitted"),
                ("E2", "Alpha", "Job Two", "INSTALL", "=1+1", 0, 0, 0, 2, 0, 0, 0, 2, "2026-09-06", 37, 2026, ""),
                ("E3", "Bravo", "Job One", "FAB", "Zoë – notes, more", 0, 4, 0, 0, 0, 0, 0, 4, "2026-09-06", 37, 2026, "Approved"),
                ("E4", "Bravo", "Job One", "FAB", "", 0, 0, 0, 0, 0, 0, 0, 0, "2026-09-13", 38, 2026, ""),
            ]
            for r in lines:
                conn.execute(
                    "INSERT INTO entries (id, employee, job, service_item, notes, sun, mon, tue, wed, thu, fri, sat, total, week_start, week_no, "
                    "year, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (*r, "2026-09-10T09:00:00", "2026-09-11T10:30:00"))
            for cid, emp, day, cin, cout, nl, dur in (
                (9101, "Alpha", "2026-09-07", "2026-09-07T08:00:00", "2026-09-07T16:30:00", 0, 8.0),
                (9102, "Bravo", "2026-09-07", "2026-09-07T08:00:00", None, 1, None),
                (9103, "Alpha", "2026-09-08", "2026-09-08T07:30:00", "2026-09-08T15:00:00", 1, 7.5)):
                conn.execute("INSERT INTO clock_events (id, employee, work_date, clock_in, clock_out, no_lunch, duration, updated_at) "
                             "VALUES (?,?,?,?,?,?,?,?)", (cid, emp, day, cin, cout, nl, dur, "2026-09-09T00:00:00"))
    finally:
        conn.close()

    monkeypatch.setattr(console_routes, "inventory_overview", lambda date_str=None, **kw: {
        "available": True, "date": "2026-09-01",
        "rows": [{"part": "BF-100", "description": 'Rail, 6" long', "quantity": 12, "length": 144, "location": "A1", "location_status": "ok"},
                 {"part": "BF-200", "description": "Zoë seal", "quantity": 3, "length": None, "location": "B2"}]})

    monkeypatch.setattr(app_users, "list_users_admin", lambda: [
        {"user_id": 1, "name": "Brian", "role": "Sales", "has_password": True, "has_pin": True, "pin_set_at": "2026-09-01T00:00:00",
         "is_disabled": False, "must_change_pin": False},
        {"user_id": 2, "name": "Ryan, Jr", "role": None, "has_pin": None, "pin_set_at": None, "is_disabled": True, "must_change_pin": True}])

    monkeypatch.setattr(config, "MIRROR_DB_URL", f"sqlite:///{(tmp_path / 'mirror.db').as_posix()}")
    import mirror.store as ms
    ms._singleton = None
    store = ms.mirror_store()
    store.replace_inquiries(SAMPLE_INQUIRIES)
    yield
    store.close()
    ms._singleton = None
    _restore(saved)


def _authed() -> TestClient:
    cookie, _ = dashboard_auth.make_cookie_value()
    c = TestClient(app)
    c.cookies.set(dashboard_auth.COOKIE_NAME, cookie)
    return c


def _with_format(url: str, fmt: str) -> str:
    return url + ("&" if "?" in url else "?") + "format=" + fmt


@pytest.mark.parametrize("name", list(ENDPOINTS))
def test_default_csv_is_byte_identical_to_the_golden_file(name):
    url, golden, _first, stem = ENDPOINTS[name]
    r = _authed().get(url)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert r.headers["content-disposition"] == f'attachment; filename="{stem}.csv"'
    path = GOLDEN / golden
    if os.environ.get("GOLDEN_CAPTURE"):
        GOLDEN.mkdir(exist_ok=True)
        path.write_bytes(r.content)
    assert r.content == path.read_bytes()
    assert _authed().get(_with_format(url, "csv")).content == r.content


def test_the_unavailable_inventory_csv_is_unchanged(monkeypatch):
    monkeypatch.setattr(console_routes, "inventory_overview", lambda date_str=None, **kw: {"available": False, "reason": "Access is down"})
    r = _authed().get("/api/dashboard/inventory.csv")
    assert r.content == b"Inventory unavailable\nAccess is down\n"
    assert r.headers["content-disposition"] == 'attachment; filename="inventory-unavailable.csv"'
    assert _authed().get("/api/dashboard/inventory.csv?format=xlsx").status_code == 200


@pytest.mark.parametrize("name", list(ENDPOINTS))
def test_xlsx_format_is_a_workbook_with_the_same_header_and_row_count(name):
    url, golden, first, stem = ENDPOINTS[name]
    csv_lines = (GOLDEN / golden).read_text(encoding="utf-8").splitlines()
    r = _authed().get(_with_format(url, "xlsx"))
    assert r.status_code == 200 and r.headers["content-type"] == XLSX
    assert r.headers["content-disposition"] == f'attachment; filename="{stem}.xlsx"'
    wb = load_workbook(io.BytesIO(r.content))
    ws = wb.worksheets[0]
    assert ws["A1"].value == first and ws.freeze_panes == "A2" and ws.auto_filter.ref
    assert "Info" in wb.sheetnames
    info = {row[0].value: row[1].value for row in wb["Info"].iter_rows() if row[0].value}
    assert info["Rows"] == ws.max_row - 1 >= 1
    if name not in ("timesheets", "inquiries"):           # csv rows can span lines (embedded newlines): only compare plain ones
        assert ws.max_row == len(csv_lines)


@pytest.mark.parametrize("name", list(ENDPOINTS))
def test_pdf_format_is_a_pdf(name):
    url, _golden, _first, stem = ENDPOINTS[name]
    r = _authed().get(_with_format(url, "pdf"))
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"] == f'attachment; filename="{stem}.pdf"'
    assert r.content.startswith(b"%PDF")
    pypdf = pytest.importorskip("pypdf")
    assert len(pypdf.PdfReader(io.BytesIO(r.content)).pages) >= 1


@pytest.mark.parametrize("name", list(ENDPOINTS))
def test_unknown_format_is_a_400_with_detail(name):
    url = ENDPOINTS[name][0]
    r = _authed().get(_with_format(url, "docx"))
    assert r.status_code == 400 and "detail" in r.json()


@pytest.mark.parametrize("name", list(ENDPOINTS))
@pytest.mark.parametrize("fmt", ["csv", "xlsx", "pdf"])
def test_every_format_still_needs_the_dashboard_login(name, fmt):
    r = TestClient(app).get(_with_format(ENDPOINTS[name][0], fmt))
    assert r.status_code == 401


def test_xlsx_types_text_and_formula_guard_in_the_timesheet_export():
    ws = load_workbook(io.BytesIO(_authed().get(_with_format(ENDPOINTS["timesheets"][0], "xlsx")).content)).worksheets[0]
    head = [c.value for c in ws[1]]
    row = {h: c for h, c in zip(head, ws[3])}                      # Alpha, Job Two: Notes is =1+1
    assert row["Notes"].data_type == "s" and row["Notes"].value == "=1+1"
    first = {h: c for h, c in zip(head, ws[2])}
    assert first["Mon"].value == 8 and first["Mon"].number_format == "0.00"
    assert first["Week start"].number_format == "YYYY-MM-DD" and first["Week no"].value == 37


def test_xlsx_info_sheet_lists_the_filters_of_the_request():
    wb = load_workbook(io.BytesIO(_authed().get(_with_format(ENDPOINTS["clock"][0], "xlsx")).content))
    info = {row[0].value: row[1].value for row in wb["Info"].iter_rows() if row[0].value}
    assert "2026-09-07" in info["Filters"] and "2026-09-08" in info["Filters"]


def test_the_pdf_row_limit_gives_a_413(monkeypatch):
    import export_formats
    monkeypatch.setattr(export_formats, "PDF_MAX_ROWS", 2)
    r = _authed().get(_with_format(ENDPOINTS["timesheets"][0], "pdf"))
    assert r.status_code == 413 and r.json()["detail"] == "Too many rows for PDF; export Excel or CSV"
    assert _authed().get(_with_format(ENDPOINTS["timesheets"][0], "xlsx")).status_code == 200


# ── PIN / password columns are never printed ───────────────────────────────
def _pdf_text(content: bytes) -> str:
    pypdf = pytest.importorskip("pypdf")
    return "\n".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(content)).pages)


def test_workers_pdf_omits_the_pin_column_but_csv_and_xlsx_keep_it():
    url = ENDPOINTS["employees"][0]
    pdf = _pdf_text(_authed().get(_with_format(url, "pdf")).content)
    assert "Emp ID" in pdf and "Name" in pdf and "0042" not in pdf and "7777" not in pdf and "PIN" not in pdf
    assert "0042" in _authed().get(url).text
    ws = load_workbook(io.BytesIO(_authed().get(_with_format(url, "xlsx")).content)).worksheets[0]
    assert "PIN" in [c.value for c in ws[1]]


def test_users_pdf_omits_the_password_column_and_no_export_carries_a_password_value():
    url = ENDPOINTS["users"][0]
    pdf = _pdf_text(_authed().get(_with_format(url, "pdf")).content)
    assert "User ID" in pdf and "Brian" in pdf and "Password" not in pdf
    csv_text = _authed().get(url).text
    assert "Password/PIN" in csv_text and ",set," in csv_text and "0123" not in csv_text       # only whether one is set
    ws = load_workbook(io.BytesIO(_authed().get(_with_format(url, "xlsx")).content)).worksheets[0]
    assert "Password/PIN" in [c.value for c in ws[1]]
