# access-hub/hardware_sheet.py
"""
The customer price sheet for BiFold hardware (the workbook's 'Hardware Price' sheet): every active part of type Hardware that has a sales
price, with its SKU, manufacturer part number, colour (the finish), name, weight, dimension and sale price. The workbook's Description column
is left out on purpose: the only free text on a part is Notes, which holds internal purchasing remarks, and a customer sheet must not print those. It reads the Parts
data (T_Parts through the Hub's mirror), so a price change in Access shows on the next sheet; nothing is stored here. A part with no sales
price is not listed (a blank price on a customer sheet is worse than a missing line). Built with reportlab like the other printable documents.
"""
from __future__ import annotations

import datetime as _dt
import io
import re
from typing import Iterable
from xml.sax.saxutils import escape

HARDWARE_TYPE = "Hardware"
TAGLINE = "Unfolding Opportunities"
COLUMNS = ("SKU (Part number)", "Manufacturer part number", "Color", "Name", "Weight", "Dimension", "Sale price")


def _natural(sku: str):
    return [(0, int(t)) if t.isdigit() else (1, t.lower()) for t in re.split(r"(\d+)", sku or "") if t != ""]


def _one_line(text) -> str:
    return " ".join(str(text or "").split())


def _size(card: dict) -> str:
    """'40 inch x 2 inch x 2 inch' from Length x Width x Breadth when the length is known (the workbook's style)."""
    parts = [card.get(k) for k in ("length", "width", "breadth")]
    if not parts[0]:
        return ""
    return " x ".join(f"{p} inch" for p in parts if p)


def _weight(card: dict) -> str:
    w = card.get("weight")
    return f"{w} {str(card.get('weight_uom') or '').strip()}".strip() if w else ""


def sheet_rows(cards: Iterable[dict]) -> list:
    """The listed parts as dicts (n, sku, mfr_part_no, color, name, weight, dimension, price), in SKU order. Only active
    Hardware parts with a sales price above zero are listed."""
    keep = [c for c in cards if str(c.get("part_type") or "").strip().lower() == HARDWARE_TYPE.lower() and not c.get("discontinued")
            and (c.get("sales_price") or 0) > 0 and (c.get("cbf_part_no") or "").strip()]
    keep.sort(key=lambda c: _natural(c["cbf_part_no"]))
    return [{"n": i, "sku": c["cbf_part_no"].strip(), "mfr_part_no": _one_line(c.get("manufacturer_part_no")), "color": _one_line(c.get("finish")),
             "name": _one_line(c.get("part_description")), "weight": _weight(c),
             "dimension": _size(c), "price": round(float(c["sales_price"]), 2)} for i, c in enumerate(keep, 1)]


def _money(v) -> str:
    return f"${float(v):,.2f}"


def build_pdf(rows: list, cfg: dict | None = None, *, today=None, compress: bool = True) -> bytes:
    """Landscape letter, the invoice logo and tagline, the title and date, then the grid (heading repeated on every page) and the company
    contact lines from invoice settings."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_RIGHT
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    import invoice_pdf
    import invoice_rules as irules

    black = colors.black
    serif = ParagraphStyle("s", fontName="Times-Roman", fontSize=9, leading=11)
    head = ParagraphStyle("h", parent=serif, fontName="Times-Bold", alignment=TA_CENTER)
    right = ParagraphStyle("r", parent=serif, alignment=TA_RIGHT)
    tag = ParagraphStyle("t", parent=serif, fontSize=10, alignment=TA_CENTER)
    title = ParagraphStyle("ti", parent=serif, fontName="Times-Bold", fontSize=16, leading=20, alignment=TA_CENTER)
    center = ParagraphStyle("c", parent=serif, alignment=TA_CENTER)

    def p(text, style=serif):
        return Paragraph(escape(str(text or "")), style)

    page = landscape(letter)
    margin = 36
    width = page[0] - 2 * margin
    day = today or _dt.date.today()
    story = []
    logo = invoice_pdf._logo_file()
    if logo:
        iw, ih = ImageReader(str(logo)).getSize()
        story.append(Image(str(logo), width=200, height=200 * ih / iw))
    story += [Paragraph(TAGLINE, tag), Spacer(1, 6), Paragraph("HARDWARE PRICE LIST", title),
              Paragraph(f"{day.month:02d}-{day.day:02d}-{day.year}", center), Spacer(1, 8)]
    widths = [0.04, 0.13, 0.15, 0.12, 0.30, 0.08, 0.11, 0.07]
    body = [[p("#", head)] + [p(c.upper(), head) for c in COLUMNS]]
    for r in rows:
        body.append([p(r["n"], center), p(r["sku"]), p(r["mfr_part_no"]), p(r["color"]), p(r["name"]), p(r["weight"]),
                     p(r["dimension"]), p(_money(r["price"]), right)])
    grid = Table(body, colWidths=[width * w for w in widths], repeatRows=1)
    grid.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.75, black), ("LINEBELOW", (0, 0), (-1, -1), 0.5, black), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                              ("VALIGN", (0, 0), (-1, 0), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    header = ((cfg or {}).get("company_header") or irules.COMPANY_HEADER).split("\n")
    story += [grid, Spacer(1, 12), *[Paragraph(escape(x), center) for x in header[1:3] if x.strip()]]
    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=page, leftMargin=margin, rightMargin=margin, topMargin=margin - 10, bottomMargin=margin - 10,
                      title="Hardware price list", author=header[0] if header else "", pageCompression=1 if compress else 0).build(story)
    return out.getvalue()
