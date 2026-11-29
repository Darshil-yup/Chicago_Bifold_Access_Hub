"""
One export engine for every download in the Hub and the Timesheet app: CSV, Excel (.xlsx) and PDF.

An endpoint builds (title, columns, rows, meta) once and hands them to `respond_export(fmt, ...)`;
`fmt` is the endpoint's `?format=` query value (csv by default, so every existing URL and its bytes stay as they were).
QuickBooks .IIF stays a separate, timesheet-only endpoint.

Lives in access-hub/ and is imported by the Timesheet package the same way it reaches `ts_queue`
(`Timesheet.routes._hub_module("export_formats")`), so there is no circular import.

Columns carry a label, a key and a kind (text, number, date, money, hours). Rows are sequences in column order, or
mappings read by column key. The same rows feed all three formats:
  * CSV   - exactly csv.writer's output for the values given (no BOM, "\\n" line endings unless meta says otherwise,
            no formula guard: the existing endpoints never had one and their bytes must not change).
  * XLSX  - openpyxl. Header row bold white on navy (#0f1a2e), panes frozen under it, auto filter, column widths
            by content (8-60 characters), numbers and dates stored as real numbers/dates with number formats
            (hours 0.00, money $#,##0.00, dates YYYY-MM-DD), text cells always stored as strings (never formulas),
            plus an 'Info' sheet (title, exported-at local time, filters, row count). Max 200000 rows.
  * PDF   - reportlab, landscape Letter, title + subtitle (filters, date, row count) and a repeated table header on
            every page, zebra rows, word-wrapped cells (text over 200 characters is cut with an ellipsis), numbers
            right-aligned, "Chicago BiFold" and "Page n of m" in the footer. Font size by column count: up to 8
            columns 9 pt, up to 14 columns 8 pt, more 7 pt. Up to 20 columns go in one table; more than 20 are split
            into groups of 11 columns (first column repeated in every group so rows stay identifiable), one group
            per page run. Built-in Helvetica only (WinAnsi): characters it cannot show become '?'.
            Max 1500 rows (HTTP 413 beyond that).
meta keys (all optional): filters (dict label -> value, or a string), exported_at (datetime; default now, local),
csv_lineterminator ("\\n" default), csv_bom (bool), extra_headers (dict added to the response), pdf_max_rows.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Iterable, Mapping, Sequence

from fastapi import HTTPException
from fastapi.responses import Response

XLSX_MAX_ROWS = 200000
PDF_MAX_ROWS = 1500
PDF_CELL_MAX_CHARS = 200
PDF_WIDE_LIMIT = 20          # more columns than this are split into groups
PDF_GROUP_SIZE = 11          # columns per group after the repeated first one

NAVY = "0F1A2E"
XLSX_MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FORMATS = ("csv", "xlsx", "pdf")
KINDS = ("text", "number", "date", "money", "hours")
TOO_MANY_PDF = "Too many rows for PDF; export Excel or CSV"


class ExportTooLarge(ValueError):
    """More rows than the format allows."""


@dataclass(frozen=True)
class Col:
    label: str
    key: str | None = None
    kind: str = "text"
    sensitive: bool = False      # left out of the PDF (printable); csv and xlsx keep it

    @property
    def k(self) -> str:
        return self.key if self.key is not None else self.label


def _norm_cols(columns: Iterable) -> list[Col]:
    out = []
    for c in columns:
        if isinstance(c, Col):
            out.append(c)
        elif isinstance(c, str):
            out.append(Col(c))
        else:                                  # (label, key[, kind]) or (label, key, kind)
            out.append(Col(*c))
    return out


def _norm_rows(columns: list[Col], rows: Iterable) -> list[list]:
    out = []
    for r in rows:
        if isinstance(r, Mapping):
            out.append([r.get(c.k) for c in columns])
        else:
            out.append(list(r))
    return out


def _filters_text(meta: Mapping) -> str:
    f = meta.get("filters")
    if not f:
        return ""
    if isinstance(f, str):
        return f.strip()
    if isinstance(f, Mapping):
        return "; ".join(f"{k}: {v}" for k, v in f.items() if v not in (None, "", [], ()))
    return "; ".join(str(x) for x in f if x)


def _exported_at(meta: Mapping) -> str:
    when = meta.get("exported_at") or datetime.now()
    return when.strftime("%Y-%m-%d %H:%M")


# ── CSV ───────────────────────────────────────────────────────────────────
_CSV_NUMBER = re.compile(r"[+-]?\d+(\.\d+)?")


def _csv_safe(v):
    """Blank for None; text that Excel would run as a formula (=, +, -, @) gets a leading apostrophe."""
    if v is None:
        return ""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") and v != "-" and not _CSV_NUMBER.fullmatch(v):
        return "'" + v
    return v


def to_csv(title: str, columns, rows, meta: Mapping | None = None) -> bytes:
    import csv
    meta = meta or {}
    cols = _norm_cols(columns)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator=meta.get("csv_lineterminator", "\n"))
    w.writerow([c.label for c in cols])
    for r in _norm_rows(cols, rows):
        w.writerow([_csv_safe(v) for v in r])
    text = buf.getvalue()
    if meta.get("csv_bom"):
        text = "﻿" + text
    return text.encode("utf-8")


# ── value coercion shared by xlsx and pdf ─────────────────────────────────
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _blank(v) -> bool:
    return v is None or (isinstance(v, str) and v.strip() == "")


def _to_number(v):
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        return v
    s = str(v).strip().replace("$", "").replace(",", "")
    try:
        f = float(s)
    except ValueError:
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return int(f) if re.fullmatch(r"[+-]?\d+", s) else f


def _to_date(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    if _ISO_DATE.match(s):
        try:
            return date.fromisoformat(s[:10])
        except ValueError:
            return None
    return None


def _typed(kind: str, v):
    """(value, number_format) for a cell, or (text, None) when it cannot be read as its kind."""
    if _blank(v):
        return None, None
    if kind in ("number", "hours", "money"):
        n = _to_number(v)
        if n is not None:
            return n, {"hours": "0.00", "money": "$#,##0.00"}.get(kind, "General")
    elif kind == "date":
        d = _to_date(v)
        if d is not None:
            return d, "YYYY-MM-DD"
    return _ILLEGAL.sub("", v if isinstance(v, str) else str(v)), None


def _check_rows(count: int, limit: int):
    if count > limit:
        raise ExportTooLarge(f"{count} rows is over the limit of {limit}")


# ── XLSX ──────────────────────────────────────────────────────────────────
def _sheet_name(title: str, avoid: str = "") -> str:
    name = re.sub(r"[\[\]:*?/\\]", "", title or "").strip().strip("'")[:31].strip()
    name = name or "Export"
    if name.lower() == avoid.lower():
        name = (name[:25] + " data").strip()
    return name


def to_xlsx(title: str, columns, rows, meta: Mapping | None = None) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    meta = meta or {}
    cols = _norm_cols(columns)
    data = _norm_rows(cols, rows)
    _check_rows(len(data), XLSX_MAX_ROWS)

    wb = Workbook()
    ws = wb.active
    ws.title = _sheet_name(title, "Info")
    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor=NAVY)
    for i, c in enumerate(cols, 1):
        cell = ws.cell(row=1, column=i, value=_ILLEGAL.sub("", c.label))
        cell.font, cell.fill = head_font, head_fill
        cell.alignment = Alignment(vertical="center")

    widths = [len(c.label) + 2 for c in cols]
    for r_i, r in enumerate(data, 2):
        for c_i, c in enumerate(cols, 1):
            raw = r[c_i - 1] if c_i - 1 < len(r) else None
            value, fmt = _typed(c.kind, raw)
            if value is None:
                continue
            cell = ws.cell(row=r_i, column=c_i, value=value)
            if isinstance(value, str):
                cell.data_type = "s"          # text is never a formula, even if it starts with = + - @
            elif fmt:
                cell.number_format = fmt
            if r_i <= 502:                    # widths come from the first 500 rows
                shown = value.isoformat() if isinstance(value, date) else (f"{value:,.2f}" if isinstance(value, float) else str(value))
                widths[c_i - 1] = max(widths[c_i - 1], len(shown.split("\n")[0]) + 2)
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = max(8, min(60, w))

    ws.freeze_panes = "A2"
    if cols:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{max(1, len(data) + 1)}"

    info = wb.create_sheet("Info")
    info["A1"], info["B1"] = _ILLEGAL.sub("", title or "Export"), None
    info["A1"].font = Font(bold=True, size=13)
    for r_i, (k, v) in enumerate((("Exported at", _exported_at(meta)),
                                  ("Filters", _ILLEGAL.sub("", _filters_text(meta)) or "None"),
                                  ("Rows", len(data))), 2):
        info.cell(row=r_i, column=1, value=k).font = Font(bold=True)
        cell = info.cell(row=r_i, column=2, value=v)
        if isinstance(v, str):
            cell.data_type = "s"
    info.column_dimensions["A"].width = 16
    info.column_dimensions["B"].width = 60

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


# ── PDF ───────────────────────────────────────────────────────────────────
def pdf_font_size(ncols: int) -> int:
    return 9 if ncols <= 8 else 8 if ncols <= 14 else 7


def _pdf_text(v, limit: int = PDF_CELL_MAX_CHARS) -> str:
    """Text for a PDF cell: single line breaks, cut at `limit`, Windows-1252 only, XML-escaped for Paragraph."""
    s = "" if v is None else str(v)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > limit:
        s = s[:limit].rstrip() + "…"
    s = s.encode("cp1252", errors="replace").decode("cp1252")
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _pdf_value(c: Col, v) -> str:
    if _blank(v):
        return ""
    if c.kind in ("number", "hours", "money"):
        n = _to_number(v)
        if n is not None:
            if c.kind == "hours":
                return f"{n:.2f}"
            if c.kind == "money":
                return f"${n:,.2f}"
            return str(n) if isinstance(n, int) else f"{n:g}"
    if c.kind == "date":
        d = _to_date(v)
        if d is not None:
            return d.isoformat()
    return str(v)


def to_pdf(title: str, columns, rows, meta: Mapping | None = None) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfgen import canvas as rl_canvas
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    class _Cell(Paragraph):
        """A table cell. reportlab re-measures every cell each time the table splits across a page (about three
        times per cell), and line-breaking dominates the time: a 2000-row x 12-column export took 24 s. A cell is
        always measured at the same width, so remember the first answer."""
        def wrap(self, availWidth, availHeight):
            memo = self.__dict__.get("_memo")
            if memo is None or memo[0] != availWidth:
                memo = (availWidth, Paragraph.wrap(self, availWidth, availHeight))
                self._memo = memo
            return memo[1]

    meta = meta or {}
    cols = _norm_cols(columns)
    data = _norm_rows(cols, rows)
    _check_rows(len(data), int(meta.get("pdf_max_rows", PDF_MAX_ROWS)))

    page = landscape(letter)
    margin = 36
    avail = page[0] - 2 * margin
    navy = colors.HexColor("#" + NAVY)
    fs = pdf_font_size(len(cols))
    base = ParagraphStyle("cell", fontName="Helvetica", fontSize=fs, leading=fs + 2)
    right = ParagraphStyle("cellr", parent=base, alignment=TA_RIGHT)
    head = ParagraphStyle("head", parent=base, fontName="Helvetica-Bold", textColor=colors.white)
    headr = ParagraphStyle("headr", parent=head, alignment=TA_RIGHT)
    note = ParagraphStyle("note", parent=base, fontSize=9, leading=11, textColor=colors.HexColor("#555555"))

    head_title = _pdf_text(title or "Export", 90)
    f = _filters_text(meta)
    subtitle = _pdf_text(("Filters: " + f if f else "No filters") + f"   |   Exported {_exported_at(meta)}   |   {len(data)} row" + ("" if len(data) == 1 else "s"), 170)

    class _Canvas(rl_canvas.Canvas):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self._pages: list[dict] = []

        def showPage(self):
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._pages)
            for state in self._pages:
                self.__dict__.update(state)
                self._decorate(total)
                super().showPage()
            super().save()

        def _decorate(self, total):
            w, h = page
            self.saveState()
            self.setFillColor(navy)
            self.setFont("Helvetica-Bold", 14)
            self.drawString(margin, h - 34, head_title.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">"))
            self.setFillColor(colors.HexColor("#555555"))
            self.setFont("Helvetica", 8.5)
            self.drawString(margin, h - 48, subtitle.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">"))
            self.setStrokeColor(navy)
            self.setLineWidth(1)
            self.line(margin, h - 54, w - margin, h - 54)
            self.setFont("Helvetica", 8)
            self.drawString(margin, 22, "Chicago BiFold")
            self.drawRightString(w - margin, 22, f"Page {self._pageNumber} of {total}")
            self.restoreState()

    def _table(group: list[int]):
        gcols = [cols[i] for i in group]
        weights = []
        for i in group:
            longest = max([len(cols[i].label)] + [min(len(_pdf_value(cols[i], r[i] if i < len(r) else None)), 40) for r in data[:300]])
            weights.append(max(4, min(longest, 40)))
        total_w = sum(weights) or 1
        widths = [avail * w / total_w for w in weights]
        body = [[_Cell(_pdf_text(c.label), headr if c.kind in ("number", "hours", "money") else head) for c in gcols]]
        for r in data:
            body.append([_Cell(_pdf_text(_pdf_value(c, r[i] if i < len(r) else None)),
                                   right if c.kind in ("number", "hours", "money") else base)
                         for c, i in zip(gcols, group)])
        t = Table(body, colWidths=widths, repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), navy),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#eef1f6")]),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#d0d5de")),
            ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ]))
        return t

    story: list = []
    if not data or not cols:
        story.append(Spacer(1, 6))
        story.append(Paragraph("No rows match.", ParagraphStyle("none", parent=base, fontSize=11, leading=14)))
    else:
        n = len(cols)
        if n <= PDF_WIDE_LIMIT:
            groups = [list(range(n))]
        else:
            groups = [[0] + list(range(s, min(s + PDF_GROUP_SIZE, n))) for s in range(1, n, PDF_GROUP_SIZE)]
        for g_i, group in enumerate(groups):
            if g_i:
                story.append(PageBreak())
            if len(groups) > 1:
                story.append(Paragraph(f"Columns {group[1] + 1}-{group[-1] + 1} of {n} (first column repeated)", note))
                story.append(Spacer(1, 4))
            story.append(_table(group))

    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=page, leftMargin=margin, rightMargin=margin, topMargin=64, bottomMargin=36,
                            title=_pdf_text(title or "Export", 90).replace("&amp;", "&"), author="Chicago BiFold")
    doc.build(story, canvasmaker=_Canvas)
    return out.getvalue()


# ── the response ──────────────────────────────────────────────────────────
def _safe_stem(stem: str) -> str:
    s = re.sub(r'["\r\n\\]', "", str(stem or "export"))
    s = "".join(ch if ord(ch) < 256 else "_" for ch in s)
    return s or "export"


def respond_export(fmt, title: str, columns, rows, filename_stem: str, meta: Mapping | None = None) -> Response:
    """The download for `?format=fmt`: csv (the default), xlsx or pdf. Unknown format -> 400; too many rows -> 413."""
    meta = dict(meta or {})
    f = (fmt or "csv").strip().lower()
    if f not in FORMATS:
        raise HTTPException(status_code=400, detail=f"Unknown export format '{fmt}'. Use csv, xlsx or pdf.")
    rows = list(rows)
    cols = _norm_cols(columns)
    if f == "pdf" and any(c.sensitive for c in cols):
        keep = [i for i, c in enumerate(cols) if not c.sensitive]
        rows = [[(r.get(c.k) if isinstance(r, Mapping) else (r[i] if i < len(r) else None)) for i, c in enumerate(cols) if i in keep]
                for r in rows]
        cols = [cols[i] for i in keep]
    try:
        if f == "csv":
            body, media = to_csv(title, cols, rows, meta), "text/csv"
        elif f == "xlsx":
            body, media = to_xlsx(title, cols, rows, meta), XLSX_MEDIA
        else:
            body, media = to_pdf(title, cols, rows, meta), "application/pdf"
    except ExportTooLarge:
        raise HTTPException(status_code=413, detail=TOO_MANY_PDF if f == "pdf" else "Too many rows for Excel; export CSV")
    headers = {"Content-Disposition": f'attachment; filename="{_safe_stem(filename_stem)}.{f}"'}
    headers.update(meta.get("extra_headers") or {})
    return Response(content=body, media_type=media, headers=headers)


# ── client-side tables: POST {title, columns, rows, ...} -> the file ──────
RENDER_MAX_ROWS = 20000
RENDER_MAX_COLS = 60
RENDER_MAX_CELL = 5000
RENDER_MAX_BODY = 20 * 1024 * 1024
_PLAIN_NUMBER = re.compile(r"^[+-]?\d+(\.\d+)?$")
_RENDER_KEYS = {"title", "subtitle", "filename", "format", "columns", "rows", "meta"}


def _bad(msg: str, status: int = 422) -> HTTPException:
    return HTTPException(status_code=status, detail=msg)


def _str(v, what: str, limit: int, required: bool = False) -> str:
    if v is None and not required:
        return ""
    if not isinstance(v, str):
        raise _bad(f"{what} must be text")
    if len(v) > limit:
        raise _bad(f"{what} is longer than {limit} characters")
    return v


def render_request(body: bytes) -> Response:
    """Validate a posted table strictly and return it rendered by `respond_export`.

    The page posts the rows it already shows: {title, subtitle, filename, format: csv|xlsx|pdf,
    columns: [{label, key, kind}], rows: [[...] | {key: value}], meta: {filters}}.
    Limits: 20000 rows, 60 columns, 5000 characters per cell, 20 MB body. Cells are text, numbers, booleans or null only
    (nothing is evaluated; Excel text is stored as strings and CSV text that starts with = + - @ is quoted with a leading ').
    400 unreadable JSON; 413 too big; 422 anything that fails validation.
    """
    import json
    if len(body) > RENDER_MAX_BODY:
        raise _bad("The table is too large to export (20 MB limit)", 413)
    try:
        p = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise _bad("The request body is not valid JSON", 400)
    if not isinstance(p, dict):
        raise _bad("The request body must be a JSON object")
    extra = set(p) - _RENDER_KEYS
    if extra:
        raise _bad("Unknown field: " + ", ".join(sorted(map(str, extra))))
    fmt = p.get("format", "csv")
    if not isinstance(fmt, str) or fmt.strip().lower() not in FORMATS:
        raise _bad("format must be csv, xlsx or pdf", 400)
    title = _str(p.get("title"), "title", 200) or "Export"
    subtitle = _str(p.get("subtitle"), "subtitle", 500)
    stem = re.sub(r"[^A-Za-z0-9 _.\-]", "", _str(p.get("filename"), "filename", 120)).strip(" .")
    stem = re.sub(r"\.(csv|xlsx|pdf)$", "", stem, flags=re.I) or "export"

    raw_cols = p.get("columns")
    if not isinstance(raw_cols, list) or not raw_cols:
        raise _bad("columns must be a non-empty list")
    if len(raw_cols) > RENDER_MAX_COLS:
        raise _bad(f"Too many columns (limit {RENDER_MAX_COLS})")
    cols, seen = [], set()
    for c in raw_cols:
        if not isinstance(c, dict) or set(c) - {"label", "key", "kind"}:
            raise _bad("each column must be {label, key, kind}")
        label = _str(c.get("label"), "column label", 200, True)
        key = _str(c.get("key", label), "column key", 200, True)
        kind = c.get("kind", "text")
        if kind not in KINDS:
            raise _bad("column kind must be one of " + ", ".join(KINDS))
        if key in seen:
            raise _bad(f"duplicate column key '{key}'")
        seen.add(key)
        cols.append(Col(label, key, kind))

    raw_rows = p.get("rows")
    if not isinstance(raw_rows, list):
        raise _bad("rows must be a list")
    if len(raw_rows) > RENDER_MAX_ROWS:
        raise _bad(f"Too many rows to export (limit {RENDER_MAX_ROWS})", 413)

    def cell(v):
        if v is None or isinstance(v, bool):
            return v
        if isinstance(v, (int, float)):
            if v != v or v in (float("inf"), float("-inf")):
                raise _bad("numbers must be finite")
            return v
        if isinstance(v, str):
            if len(v) > RENDER_MAX_CELL:
                raise _bad(f"A cell is longer than {RENDER_MAX_CELL} characters")
            return v
        raise _bad("cells must be text, numbers, true/false or null")

    rows = []
    for r in raw_rows:
        if isinstance(r, list):
            if len(r) > len(cols):
                raise _bad("a row has more cells than there are columns")
            rows.append([cell(v) for v in r])
        elif isinstance(r, dict):
            if any(not isinstance(k, str) for k in r):
                raise _bad("row keys must be text")
            rows.append([cell(r.get(c.k)) for c in cols])
        else:
            raise _bad("each row must be a list or an object")

    meta_in = p.get("meta") or {}
    if not isinstance(meta_in, dict) or set(meta_in) - {"filters"}:
        raise _bad("meta may only contain filters")
    filters = meta_in.get("filters")
    if isinstance(filters, dict):
        if any(not isinstance(k, str) or not isinstance(v, (str, int, float)) or isinstance(v, bool) for k, v in filters.items()) or len(filters) > 30:
            raise _bad("filters must be a small object of text values")
        filters = {_str(k, "filter name", 100): _str(str(v), "filter value", 500) for k, v in filters.items()}
    elif filters is not None:
        filters = _str(filters, "filters", 1000)
    if not filters and subtitle:
        filters = subtitle
    meta: dict = {"filters": filters} if filters else {}

    if fmt.strip().lower() == "csv":
        rows = [["'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") and not _PLAIN_NUMBER.match(v) else v for v in r] for r in rows]
        meta["csv_bom"] = True
    return respond_export(fmt, title, cols, rows, stem, meta)
