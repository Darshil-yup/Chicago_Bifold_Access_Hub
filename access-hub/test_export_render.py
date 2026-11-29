"""POST /api/dashboard/export/render: a table the page already shows -> csv / xlsx / pdf. Strict validation and limits."""
from __future__ import annotations

import io
import json

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

import config
import dashboard_auth
import export_formats as ef
from main import app

URL = "/api/dashboard/export/render"
COLS = [{"label": "Job", "key": "job"}, {"label": "Hours", "key": "hours", "kind": "hours"}]
ROWS = [["Smith", "12.50"], ["=cmd|' /C calc'!A0", "3"], ["Ünï", None]]
JSON_H = {"Content-Type": "application/json"}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_SECRET", "fixed-test-secret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])


def _authed() -> TestClient:
    cookie, _ = dashboard_auth.make_cookie_value()
    c = TestClient(app)
    c.cookies.set(dashboard_auth.COOKIE_NAME, cookie)
    return c


def _body(**kw) -> dict:
    b = {"title": "Job hours", "subtitle": "All jobs", "filename": "job-hours", "format": "csv", "columns": COLS, "rows": ROWS}
    b.update(kw)
    return b


def _post(body):
    return _authed().post(URL, content=json.dumps(body), headers=JSON_H)


@pytest.mark.parametrize("fmt", ["csv", "xlsx", "pdf"])
def test_requires_the_dashboard_login(fmt):
    assert TestClient(app).post(URL, json=_body(format=fmt)).status_code == 401


def test_csv_quotes_formula_text_and_keeps_plain_numbers():
    r = _post(_body())
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert r.headers["content-disposition"] == 'attachment; filename="job-hours.csv"'
    text = r.content.decode("utf-8")
    assert text.startswith("﻿Job,Hours") and "Smith,12.50" in text and "'=cmd" in text


def test_xlsx_is_typed_and_text_is_never_a_formula():
    r = _post(_body(format="xlsx"))
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert r.headers["content-disposition"] == 'attachment; filename="job-hours.xlsx"'
    wb = load_workbook(io.BytesIO(r.content))
    ws = wb.worksheets[0]
    assert [c.value for c in ws[1]] == ["Job", "Hours"] and ws["B2"].value == 12.5 and ws["B2"].number_format == "0.00"
    assert ws["A3"].data_type == "s" and ws["A3"].value.startswith("=cmd")
    info = {row[0].value: row[1].value for row in wb["Info"].iter_rows() if row[0].value}
    assert info["Rows"] == 3 and "All jobs" in info["Filters"]


def test_pdf_renders_and_object_rows_work():
    r = _post(_body(format="pdf", rows=[{"job": "Smith", "hours": 4}, {"job": "Jones"}]))
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF")


def test_filename_is_sanitised_and_defaulted():
    r = _post(_body(filename='../we"ird\r\nname.pdf'))
    assert r.headers["content-disposition"] == 'attachment; filename="weirdname.csv"'
    assert _post(_body(filename="")).headers["content-disposition"] == 'attachment; filename="export.csv"'


@pytest.mark.parametrize("bad", [
    {"format": "docx"}, {"format": "iif"}, {"format": 5},
    {"columns": []}, {"columns": "x"}, {"columns": [{"label": "A", "kind": "weird"}]},
    {"columns": [{"label": "A", "key": "k"}, {"label": "B", "key": "k"}]},
    {"columns": [{"label": 5}]}, {"columns": [{"label": "A", "extra": 1}]},
    {"rows": "x"}, {"rows": [5]}, {"rows": [["a", "b", "c"]]}, {"rows": [[{"nested": 1}]]}, {"rows": [[["x"]]]},
    {"title": 5}, {"title": "t" * 201}, {"subtitle": "s" * 501},
    {"meta": {"evil": 1}}, {"meta": "x"}, {"unknown_field": 1},
])
def test_invalid_payloads_are_rejected(bad):
    assert _post(_body(**bad)).status_code in (400, 422)


def test_body_must_be_a_json_object():
    assert _authed().post(URL, content=b"[1,2]", headers=JSON_H).status_code == 422
    assert _authed().post(URL, content=b"{not json", headers=JSON_H).status_code == 400


def test_limits_rows_columns_cell_and_body(monkeypatch):
    assert _post(_body(rows=[["x", "1"]] * (ef.RENDER_MAX_ROWS + 1))).status_code == 413
    assert _post(_body(rows=[["x", "1"]] * 50)).status_code == 200
    cols = [{"label": f"C{i}", "key": f"c{i}"} for i in range(ef.RENDER_MAX_COLS + 1)]
    assert _post(_body(columns=cols, rows=[])).status_code == 422
    assert _post(_body(columns=cols[:ef.RENDER_MAX_COLS], rows=[])).status_code == 200
    assert _post(_body(rows=[["x" * (ef.RENDER_MAX_CELL + 1), "1"]])).status_code == 422
    assert _post(_body(rows=[["x" * ef.RENDER_MAX_CELL, "1"]])).status_code == 200
    monkeypatch.setattr(ef, "RENDER_MAX_BODY", 100)
    assert _post(_body()).status_code == 413


def test_non_finite_numbers_are_rejected():
    assert _authed().post(URL, content=b'{"columns":[{"label":"A"}],"rows":[[NaN]]}', headers=JSON_H).status_code == 422


def test_pdf_over_its_own_row_limit_is_a_413_with_the_message(monkeypatch):
    monkeypatch.setattr(ef, "PDF_MAX_ROWS", 2)
    r = _post(_body(format="pdf", rows=[["a", "1"]] * 3))
    assert r.status_code == 413 and r.json()["detail"] == "Too many rows for PDF; export Excel or CSV"
    assert _post(_body(format="xlsx", rows=[["a", "1"]] * 3)).status_code == 200
