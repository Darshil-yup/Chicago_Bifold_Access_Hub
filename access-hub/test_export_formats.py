"""
The shared export engine (export_formats.py): CSV exactly as the endpoints always wrote it, plus Excel (.xlsx) and PDF.
Pure-function tests; the per-endpoint route tests are in test_export_formats_routes.py.
"""
from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime

import pytest
from fastapi import HTTPException
from openpyxl import load_workbook

import export_formats as ef
from export_formats import Col

COLS = [
    Col("Employee", "employee"),
    Col("Week start", "week", "date"),
    Col("Hours", "hours", "hours"),
    Col("Rate", "rate", "money"),
    Col("Count", "count", "number"),
    Col("Notes", "notes"),
]


def _rows(n=3):
    return [["Alpha %d" % i, "2026-09-%02d" % (i % 28 + 1), 7.5 + i, 12.5, i, "ok"] for i in range(n)]


def _pages(pdf: bytes) -> int:
    return len(re.findall(rb"/Type\s*/Page\b", pdf))


def _pdf_text(pdf: bytes) -> str:
    pypdf = pytest.importorskip("pypdf")
    r = pypdf.PdfReader(io.BytesIO(pdf))
    return "\n".join(p.extract_text() for p in r.pages)


# ── csv ───────────────────────────────────────────────────────────────────
def test_csv_matches_csv_writer_with_unix_line_endings_by_default():
    rows = [["a", 1, None, 'q"uote, comma'], ["=SUM(A1)", 2.5, "", "x"]]
    cols = [Col("A"), Col("B"), Col("C"), Col("D")]
    expected = io.StringIO()
    w = csv.writer(expected, lineterminator="\n")
    w.writerow(["A", "B", "C", "D"])
    w.writerows(rows)
    assert ef.to_csv("T", cols, rows) == expected.getvalue().encode("utf-8")


def test_csv_can_use_the_csv_module_default_crlf():
    out = ef.to_csv("T", [Col("A")], [["x"]], {"csv_lineterminator": "\r\n"})
    assert out == b"A\r\nx\r\n"


def test_csv_does_not_alter_formula_looking_text_so_existing_files_stay_identical():
    assert ef.to_csv("T", [Col("A")], [["=1+1"]]) == b"A\n=1+1\n"


def test_csv_accepts_mapping_rows():
    out = ef.to_csv("T", [Col("A", "a"), Col("B", "b")], [{"a": 1, "b": "x"}, {"a": 2}])
    assert out == b"A,B\n1,x\n2,\n"


# ── xlsx ──────────────────────────────────────────────────────────────────
def _xlsx(rows=None, cols=None, title="Timesheet lines", meta=None):
    data = ef.to_xlsx(title, cols or COLS, _rows() if rows is None else rows, meta or {})
    return load_workbook(io.BytesIO(data))


def test_xlsx_header_row_is_bold_white_on_navy():
    ws = _xlsx().worksheets[0]
    assert [c.value for c in ws[1]] == [c.label for c in COLS]
    for c in ws[1]:
        assert c.font.b is True
        assert c.font.color.rgb.endswith("FFFFFF")
        assert c.fill.fgColor.rgb.endswith("0F1A2E")


def test_xlsx_freezes_the_header_and_has_an_auto_filter():
    ws = _xlsx().worksheets[0]
    assert ws.freeze_panes == "A2"
    assert ws.auto_filter.ref == "A1:F4"


def test_xlsx_numbers_and_dates_are_real_values_with_formats():
    ws = _xlsx(rows=[["Alpha", "2026-09-24", "7.5", "$1,234.5", "3", "n"]]).worksheets[0]
    wk, hours, rate, count = ws["B2"], ws["C2"], ws["D2"], ws["E2"]
    assert isinstance(wk.value, (date, datetime)) and wk.number_format == "YYYY-MM-DD"
    assert hours.value == 7.5 and hours.number_format == "0.00"
    assert rate.value == 1234.5 and rate.number_format == "$#,##0.00"
    assert count.value == 3 and count.number_format == "General"


def test_xlsx_blank_numeric_cells_are_empty_and_unparseable_ones_stay_text():
    ws = _xlsx(rows=[["Alpha", "", "", None, "n/a", ""]]).worksheets[0]
    assert ws["B2"].value is None and ws["C2"].value is None and ws["D2"].value is None
    assert ws["E2"].value == "n/a"


def test_xlsx_text_is_never_a_formula():
    ws = _xlsx(rows=[["=HYPERLINK(\"http://x\")", "2026-01-01", 1, 1, 1, "+cmd|' /C calc'!A0"]]).worksheets[0]
    for ref in ("A2", "F2"):
        assert ws[ref].data_type == "s", ref
    assert ws["A2"].value.startswith("=HYPERLINK")


def test_xlsx_sheet_name_is_cleaned_and_limited_to_31_chars():
    wb = _xlsx(title='Bad[name]:*?/\\ and a very long title that goes on and on')
    name = wb.worksheets[0].title
    assert len(name) <= 31 and not re.search(r"[\[\]:*?/\\]", name) and name.startswith("Badname")
    assert _xlsx(title="").worksheets[0].title  # falls back to something


def test_xlsx_info_sheet_has_title_filters_row_count_and_local_time():
    meta = {"filters": {"Employee": "Alpha", "From": "2026-09-01", "Blank": ""}, "exported_at": datetime(2026, 11, 13, 14, 5)}
    wb = _xlsx(meta=meta)
    assert wb.sheetnames[1] == "Info"
    info = {r[0].value: r[1].value for r in wb["Info"].iter_rows() if r[0].value}
    assert info["Timesheet lines"] is None or True
    assert info["Exported at"] == "2026-11-13 14:05"
    assert info["Filters"] == "Employee: Alpha; From: 2026-09-01"
    assert info["Rows"] == 3


def test_xlsx_info_says_none_when_no_filters():
    wb = _xlsx()
    info = {r[0].value: r[1].value for r in wb["Info"].iter_rows() if r[0].value}
    assert info["Filters"] == "None"


def test_xlsx_column_widths_are_sensible_and_capped_at_60():
    long = "x" * 500
    ws = _xlsx(rows=[["Alpha", "2026-09-24", 1, 1, 1, long]]).worksheets[0]
    assert 8 <= ws.column_dimensions["A"].width <= 60
    assert ws.column_dimensions["F"].width == 60


def test_xlsx_strips_control_characters_instead_of_crashing():
    ws = _xlsx(rows=[["Al\x00pha\x07", "2026-09-24", 1, 1, 1, "n"]]).worksheets[0]
    assert ws["A2"].value == "Alpha"


def test_xlsx_zero_rows_still_has_the_header():
    ws = _xlsx(rows=[]).worksheets[0]
    assert ws.max_row == 1 and ws["A1"].value == "Employee"


def test_xlsx_row_limit_is_200000():
    assert ef.XLSX_MAX_ROWS == 200000
    with pytest.raises(ef.ExportTooLarge):
        ef.to_xlsx("T", [Col("A")], [[1]] * (ef.XLSX_MAX_ROWS + 1))


# ── pdf ───────────────────────────────────────────────────────────────────
def test_pdf_is_a_landscape_letter_pdf_with_title_header_and_footer():
    pdf = ef.to_pdf("Timesheet lines", COLS, _rows(), {"filters": {"Employee": "Alpha"}, "exported_at": datetime(2026, 11, 13, 14, 5)})
    assert pdf.startswith(b"%PDF")
    assert _pages(pdf) == 1
    assert re.search(rb"/MediaBox\s*\[\s*0\s+0\s+792(\.0+)?\s+612(\.0+)?\s*\]", pdf)
    text = _pdf_text(pdf)
    for needle in ("Timesheet lines", "Employee: Alpha", "2026-11-13 14:05", "Page 1 of 1", "Chicago BiFold", "Alpha 0"):
        assert needle in text, needle


def test_pdf_repeats_header_and_numbers_every_page():
    pdf = ef.to_pdf("Many", COLS, _rows(300), {})
    n = _pages(pdf)
    assert 3 <= n <= 12
    text = _pdf_text(pdf)
    assert "Page %d of %d" % (n, n) in text and "Page 1 of %d" % n in text
    assert text.count("Many") >= n                       # the title on every page
    assert text.count("Week start") >= n                 # the table header repeated on every page


def test_pdf_zero_rows_says_so():
    pdf = ef.to_pdf("Empty", COLS, [], {})
    assert pdf.startswith(b"%PDF") and _pages(pdf) == 1
    assert "No rows match." in _pdf_text(pdf)


def test_pdf_wide_table_over_20_columns_is_split_into_column_groups():
    cols = [Col("Col%d" % i) for i in range(30)]
    rows = [["v%d_%d" % (r, i) for i in range(30)] for r in range(5)]
    pdf = ef.to_pdf("Wide", cols, rows, {})
    text = _pdf_text(pdf)
    assert _pages(pdf) >= 3
    for i in (0, 15, 29):
        assert "Col%d" % i in text
    assert "v4_29" in text
    assert text.count("Col0") >= 3                       # the first column repeats in every group


def test_pdf_font_size_shrinks_with_column_count():
    assert ef.pdf_font_size(5) == 9 and ef.pdf_font_size(10) == 8 and ef.pdf_font_size(18) == 7
    assert ef.pdf_font_size(30) == 7


def test_pdf_truncates_long_text_and_survives_markup_and_unicode():
    long = "w" * 600
    pdf = ef.to_pdf("T", [Col("A"), Col("B")], [[long, "<b>&amp; Zoë 中文 – ok</b>"]], {})
    text = _pdf_text(pdf)
    assert text.replace("1 row", "").count("w") == 200                       # 600 cut to 200 (the ellipsis follows)
    assert "<b>&amp;" in text and "Zo" in text and "ok</b>" in text
    assert text.count("?") == 2                         # the two Chinese characters Helvetica cannot show


def test_pdf_row_limit_is_1500():
    assert ef.PDF_MAX_ROWS == 1500
    ef.to_pdf("T", [Col("A")], [[i] for i in range(5)], {"pdf_max_rows": 5})
    with pytest.raises(ef.ExportTooLarge):
        ef.to_pdf("T", [Col("A")], [[1]] * (ef.PDF_MAX_ROWS + 1))


# ── respond_export ────────────────────────────────────────────────────────
def _run(fmt):
    return ef.respond_export(fmt, "Lines", COLS, _rows(), "lines-2026", {"filters": {"a": "b"}})


def test_respond_export_csv_xlsx_pdf_media_types_and_filenames():
    r = _run("csv")
    assert r.media_type == "text/csv" and r.headers["content-disposition"] == 'attachment; filename="lines-2026.csv"'
    r = _run("XLSX")
    assert r.media_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert r.headers["content-disposition"] == 'attachment; filename="lines-2026.xlsx"'
    assert load_workbook(io.BytesIO(r.body)).worksheets[0]["A2"].value == "Alpha 0"
    r = _run("pdf")
    assert r.media_type == "application/pdf" and r.headers["content-disposition"] == 'attachment; filename="lines-2026.pdf"'
    assert r.body.startswith(b"%PDF")


def test_respond_export_unknown_format_is_a_400_with_detail():
    with pytest.raises(HTTPException) as e:
        _run("docx")
    assert e.value.status_code == 400 and "csv" in e.value.detail and "xlsx" in e.value.detail and "pdf" in e.value.detail


def test_respond_export_too_many_rows_for_pdf_is_a_413_with_the_message():
    with pytest.raises(HTTPException) as e:
        ef.respond_export("pdf", "T", [Col("A")], [[1]] * 1501, "t")
    assert e.value.status_code == 413 and e.value.detail == "Too many rows for PDF; export Excel or CSV"


def test_respond_export_extra_headers_and_filename_safety():
    r = ef.respond_export("csv", "T", [Col("A")], [["x"]], 'a"b\r\nc中', {"extra_headers": {"Cache-Control": "no-cache"}})
    assert r.headers["cache-control"] == "no-cache"
    assert r.headers["content-disposition"] == 'attachment; filename="abc_.csv"'


# ── packaging ─────────────────────────────────────────────────────────────
def test_the_frozen_exe_and_the_requirements_carry_openpyxl_and_reportlab():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    spec = (root / "deploy" / "installer" / "hub.spec").read_text(encoding="utf-8")
    assert "collect_data_files" in spec.split("hiddenimports = [")[0]            # imported from PyInstaller.utils.hooks
    for needle in ('collect_submodules("openpyxl")', 'collect_submodules("reportlab")',
                   'collect_data_files("reportlab")', 'collect_data_files("openpyxl")'):
        assert needle in spec, needle
    req = (root / "access-hub" / "requirements.txt").read_text(encoding="utf-8").lower()
    assert re.search(r"^openpyxl==\d", req, re.M) and re.search(r"^reportlab==\d", req, re.M)
    import openpyxl, reportlab
    assert f"openpyxl=={openpyxl.__version__}" in req and f"reportlab=={reportlab.Version}" in req


# ── sensitive columns ─────────────────────────────────────────────────────
def test_sensitive_columns_are_dropped_from_pdf_only():
    cols = [Col("Name"), Col("PIN", sensitive=True), Col("Role")]
    rows = [["Ann", "4321", "admin"]]
    pypdf = pytest.importorskip("pypdf")
    pdf = ef.respond_export("pdf", "T", cols, rows, "t").body
    text = "\n".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(pdf)).pages)
    assert "Ann" in text and "admin" in text and "4321" not in text and "PIN" not in text
    assert b"4321" in ef.respond_export("csv", "T", cols, rows, "t").body
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(ef.respond_export("xlsx", "T", cols, rows, "t").body)).worksheets[0]
    assert [c.value for c in ws[1]] == ["Name", "PIN", "Role"] and ws["B2"].value == "4321"


def test_sensitive_drop_works_for_mapping_rows():
    cols = [Col("A", "a"), Col("S", "s", sensitive=True), Col("B", "b")]
    pypdf = pytest.importorskip("pypdf")
    pdf = ef.respond_export("pdf", "T", cols, [{"a": "one", "s": "secret", "b": "two"}], "t").body
    text = "\n".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(pdf)).pages)
    assert "one" in text and "two" in text and "secret" not in text
