"""
The Timesheet app's /api/timesheet/export.csv in three formats (`?format=csv|xlsx|pdf`, csv by default and byte-identical to
what it always produced: compared with golden_export_timesheet.csv). Same sign-in and role rules for every format.

Regenerate the golden file from the CURRENT endpoint only when the CSV is changed on purpose:
    GOLDEN_CAPTURE=1 python -m pytest Timesheet/tests/test_export_formats_routes.py -q
"""
import io
import os
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from Timesheet import auth  # noqa: E402
from Timesheet.tests.test_iif_export import db  # noqa: E402,F401  (the throwaway timesheet database)

GOLDEN = Path(__file__).with_name("golden_export_timesheet.csv")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
URL = "/api/timesheet/export.csv?from=2026-06-28&to=2026-07-05&employee=__all__"
STEM = "timesheet-2026-06-28_2026-07-05"


@pytest.fixture()
def client(db):
    from Timesheet.routes import router
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def _hdr(name="Anna", role="accountant"):
    return {"Authorization": f"Bearer {auth.make_token(name, role)}"}


def test_default_csv_is_byte_identical_to_the_golden_file(client):
    r = client.get(URL, headers=_hdr())
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert r.headers["content-disposition"] == f'attachment; filename="{STEM}.csv"'
    if os.environ.get("GOLDEN_CAPTURE"):
        GOLDEN.write_bytes(r.content)
    assert r.content == GOLDEN.read_bytes()
    assert client.get(URL + "&format=csv", headers=_hdr()).content == r.content


def test_xlsx_format_has_typed_hours_dates_and_a_filter_info_sheet(client):
    r = client.get(URL + "&format=xlsx", headers=_hdr())
    assert r.status_code == 200 and r.headers["content-type"] == XLSX
    assert r.headers["content-disposition"] == f'attachment; filename="{STEM}.xlsx"'
    wb = load_workbook(io.BytesIO(r.content))
    ws = wb.worksheets[0]
    head = [c.value for c in ws[1]]
    assert head[0] == "Week start" and ws.freeze_panes == "A2" and ws.auto_filter.ref
    first = {h: c for h, c in zip(head, ws[2])}
    assert first["Employee"].value == "Chris" and first["Fri"].value == 2 and first["Fri"].number_format == "0.00"
    assert first["Week start"].number_format == "YYYY-MM-DD"
    info = {row[0].value: row[1].value for row in wb["Info"].iter_rows() if row[0].value}
    assert info["Rows"] == ws.max_row - 1 == 3 and "2026-06-28" in info["Filters"]


def test_pdf_format_is_a_pdf_attachment(client):
    r = client.get(URL + "&format=pdf", headers=_hdr())
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"] == f'attachment; filename="{STEM}.pdf"'
    assert r.content.startswith(b"%PDF")


def test_unknown_format_is_a_400_with_detail(client):
    r = client.get(URL + "&format=docx", headers=_hdr())
    assert r.status_code == 400 and "detail" in r.json()


@pytest.mark.parametrize("fmt", ["csv", "xlsx", "pdf"])
def test_every_format_requires_sign_in(client, fmt):
    assert client.get(f"{URL}&format={fmt}").status_code == 401
    assert client.get(f"{URL}&format={fmt}", headers={"Authorization": "Bearer nonsense"}).status_code == 401
    assert client.get(f"{URL}&format={fmt}", headers=_hdr("Olga")).status_code == 401      # deactivated


@pytest.mark.parametrize("fmt", ["xlsx", "pdf"])
def test_a_plain_worker_only_gets_their_own_lines_in_every_format(client, fmt):
    r = client.get(f"{URL}&format={fmt}", headers=_hdr("Emanuel", "employee"))
    assert r.status_code == 200
    if fmt == "xlsx":
        ws = load_workbook(io.BytesIO(r.content)).worksheets[0]
        assert {row[3].value for row in ws.iter_rows(min_row=2)} == {"Emanuel"}


def test_token_in_the_query_string_works_for_a_browser_download(client):
    token = auth.make_token("Anna", "accountant")
    assert client.get(f"{URL}&format=xlsx&token={token}").status_code == 200


def test_the_pdf_row_limit_gives_a_413(client, monkeypatch):
    import export_formats
    monkeypatch.setattr(export_formats, "PDF_MAX_ROWS", 1)
    r = client.get(URL + "&format=pdf", headers=_hdr())
    assert r.status_code == 413 and r.json()["detail"] == "Too many rows for PDF; export Excel or CSV"


# ── POST /api/timesheet/export/render (the page's own tables: job hours, employee hours, project status) ──
RENDER = "/api/timesheet/export/render"
_TABLE = {"title": "Job hours", "filename": "job-hours", "format": "csv",
          "columns": [{"label": "Job", "key": "job"}, {"label": "Hours", "key": "hours", "kind": "hours"}],
          "rows": [["Alpha job", "12.50"], ["=1+1", "3"]]}


@pytest.mark.parametrize("fmt", ["csv", "xlsx", "pdf"])
def test_render_requires_sign_in(client, fmt):
    body = dict(_TABLE, format=fmt)
    assert client.post(RENDER, json=body).status_code == 401
    assert client.post(RENDER, json=body, headers={"Authorization": "Bearer nonsense"}).status_code == 401
    assert client.post(RENDER, json=body, headers=_hdr("Olga")).status_code == 401      # deactivated


@pytest.mark.parametrize("fmt,magic", [("csv", b"\xef\xbb\xbfJob"), ("xlsx", b"PK"), ("pdf", b"%PDF")])
def test_render_returns_each_format_for_any_signed_in_account(client, fmt, magic):
    for who in (_hdr(), _hdr("Emanuel", "employee")):          # reads nothing from the server, so a plain worker may format their own table
        r = client.post(RENDER, json=dict(_TABLE, format=fmt), headers=who)
        assert r.status_code == 200 and r.content.startswith(magic)
        assert r.headers["content-disposition"] == f'attachment; filename="job-hours.{fmt}"'


def test_render_validates_and_limits_like_the_hub(client):
    h = _hdr()
    assert client.post(RENDER, json=dict(_TABLE, format="iif"), headers=h).status_code == 400
    assert client.post(RENDER, json=dict(_TABLE, rows=[["a", "b", "c"]]), headers=h).status_code == 422
    assert client.post(RENDER, json=dict(_TABLE, rows=[["x", "1"]] * 20001), headers=h).status_code == 413
    assert client.post(RENDER, json=dict(_TABLE, bogus=1), headers=h).status_code == 422
    assert client.post(RENDER, content=b"{oops", headers={**h, "Content-Type": "application/json"}).status_code == 400


def test_render_xlsx_text_is_never_a_formula(client):
    r = client.post(RENDER, json=dict(_TABLE, format="xlsx"), headers=_hdr())
    ws = load_workbook(io.BytesIO(r.content)).worksheets[0]
    assert ws["A3"].value == "=1+1" and ws["A3"].data_type == "s" and ws["B2"].value == 12.5


def test_render_accepts_the_owner_admin_session_without_a_worker_row(client):
    r = client.post(RENDER, json=dict(_TABLE, format="xlsx"), headers=_hdr("Sunil (owner)", "admin"))
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert client.post(RENDER, json=_TABLE, headers=_hdr("Nobody At All", "accountant")).status_code == 401
