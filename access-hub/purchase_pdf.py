# access-hub/purchase_pdf.py
"""
The printable purchase document (purchase order, quote request or any other type), laid out like the client's own Access report: a
centred title, the Bill To block with the D&M Fabrications logo beside the document facts (Doc. No., Job Name, Doc. Date, Fr. Terms,
Pay. Terms, Exp. Date), the Vendor and Ship To blocks, the lines grid (# / Part # / FN. / Description / Size / Unit Price / Qty. / UOM /
Extended Price), the notes box, the total and "Page x of y". Part # is the vendor's part number and FN. the part's finish code, as on the
client's documents. Notes_Admin is never printed. Built with reportlab, the library the list exports already use; saving it in the
vendor folder is the route's job (filing rule in purchasing_rules.pdf_path).
"""
from __future__ import annotations

import io
import os
import sys
from pathlib import Path
from xml.sax.saxutils import escape

COMPANY = "Chicago BiFold"
LOGO_FILE = "dm_logo.png"      # the logo on the client's purchase documents (D&M Fabrications, the parent company)


def _money(v) -> str:
    if v is None:
        return ""
    v = float(v)
    return f"{'-' if v < 0 else ''}${abs(v):,.2f}"


def _day(v) -> str:
    """m/d/yyyy, as the client's own documents print dates (11/11/2025, 7/20/2026)."""
    text = str(v or "")[:10]
    try:
        y, m, d = (int(x) for x in text.split("-"))
        return f"{m}/{d}/{y}"
    except ValueError:
        return text


def _num(v) -> str:
    """A quantity without a trailing .0 (2000, not 2000.0; 1.5 stays 1.5)."""
    return "" if v is None else f"{float(v):g}"


def _fields(c: dict):
    c = c or {}

    def g(k):
        return str(c.get(k) or "").strip()
    person = " ".join(p for p in (g("first_name"), g("last_name")) if p)
    place = " ".join(p for p in (", ".join(p for p in (g("city"), g("state")) if p), g("zip")) if p)
    return g, person, place


def _party(c: dict) -> list:
    """A contact as address lines: company, person, street lines, 'City, ST ZIP', phone, email (blanks left out)."""
    g, person, place = _fields(c)
    return [s for s in (g("company"), person, g("address_1"), g("address_2"), place, g("business_phone"), g("email")) if s]


def _party_rows(c: dict) -> list:
    """The labelled rows of a party block in the order of the client's documents: Contact, company, street, city, then Phone, Fax, Email."""
    g, person, place = _fields(c)
    top = [("Contact:", person), ("", g("company")), ("", g("address_1")), ("", g("address_2")), ("", place)]
    return [r for r in top if r[1]] + [("Phone:", g("business_phone")), ("Fax:", g("fax")), ("Email:", g("email"))]


def _logo_file():
    """The logo file: an update overlay, the source tree or the packaged bundle; the e-mail logo when none is there."""
    found = []
    overlay = os.environ.get("HUB_RESOURCES_DIR", "").strip()
    if overlay:
        found.append(Path(overlay) / "static" / LOGO_FILE)
    found.append(Path(__file__).resolve().parent / "static" / LOGO_FILE)
    if getattr(sys, "_MEIPASS", None):
        found.append(Path(sys._MEIPASS) / "access-hub" / "static" / LOGO_FILE)
    hit = next((f for f in found if f.is_file()), None)
    if hit:
        return hit
    from mailer.followup_email import logo_path
    return logo_path()


def build_pdf(doc: dict, lines: list, parties: dict, *, compress: bool = True) -> bytes:
    """`doc` is the header with names (doc_type, vendor, job, freight_terms, payment_terms ...); `lines` carry vendor_part_no, finish_code,
    part_description, size, qty, uom and unit_price; `parties` maps vendor / billing / shipping to contact dicts."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_RIGHT
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas as rl_canvas
    from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    band, ink, rule, grey = colors.HexColor("#A9BEDB"), colors.HexColor("#333333"), colors.HexColor("#c8c8c8"), colors.HexColor("#666666")
    base = ParagraphStyle("b", fontName="Helvetica", fontSize=9, leading=12, textColor=ink)
    label = ParagraphStyle("l", parent=base, textColor=grey)
    bold = ParagraphStyle("k", parent=base, fontName="Helvetica-Bold")
    right = ParagraphStyle("r", parent=base, alignment=TA_RIGHT)
    center = ParagraphStyle("c", parent=base, alignment=TA_CENTER)
    head = ParagraphStyle("h", parent=bold, textColor=colors.white, alignment=TA_CENTER, leading=10)
    band_text = ParagraphStyle("bt", parent=bold, textColor=colors.white, fontSize=10)
    title = ParagraphStyle("t", parent=bold, fontSize=20, leading=26, alignment=TA_CENTER)
    total_label = ParagraphStyle("tl", parent=bold, alignment=TA_RIGHT)

    def p(text, style=base):
        return Paragraph(escape(str("" if text is None else text)), style)

    class Numbered(rl_canvas.Canvas):
        """'Page x of y' in the footer: the page count is only known once every page has been drawn."""

        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self._pages = []

        def showPage(self):
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            for state in self._pages:
                self.__dict__.update(state)
                self.setFont("Helvetica", 9)
                self.setFillColor(ink)
                self.drawCentredString(letter[0] / 2, 28, f"Page {self._pageNumber} of {len(self._pages)}")
                super().showPage()
            super().save()

    margin = 36
    width = letter[0] - 2 * margin
    flat = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]
    gap = [("BACKGROUND", (0, 0), (-1, -1), band), ("LEFTPADDING", (0, 0), (-1, -1), 4), ("TOPPADDING", (0, 0), (-1, -1), 1),
           ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
    kind = (doc.get("doc_type") or "Purchase document").strip()

    def kv(rows, col, key_width=48):
        return Table([[p(k, label), p(v)] for k, v in rows] or [[p("")]], colWidths=[key_width, col - key_width], style=flat)

    logo = _logo_file()
    logo_cell = ""
    if logo:
        iw, ih = ImageReader(str(logo)).getSize()
        logo_cell = Image(str(logo), width=78, height=78 * ih / iw)
    facts = [("Doc. No.", doc.get("doc_no")), ("Job Name", doc.get("job")), ("Doc. Date", _day(doc.get("doc_date"))),
             ("Fr. Terms", doc.get("freight_terms")), ("Pay. Terms", doc.get("payment_terms")), ("Exp. Date", _day(doc.get("required_date")))]
    if doc.get("ref_po"):
        facts.append(("Ref. PO", doc.get("ref_po")))
    parties = parties or {}
    story = [
        Paragraph(escape(kind), title),
        Table([[p("Bill To:", band_text), ""]], colWidths=[width * 0.6, width * 0.4], style=gap + [("LINEAFTER", (0, 0), (0, 0), 3, colors.white)]),
        Table([[logo_cell, kv(_party_rows(parties.get("billing")), width * 0.44), kv(facts, width * 0.40, 52)]],
              colWidths=[width * 0.16, width * 0.44, width * 0.40],
              style=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                     ("LEFTPADDING", (0, 0), (-1, -1), 2)]),
        Table([[p("Vendor:", band_text), p("Ship To:", band_text)]], colWidths=[width * 0.5, width * 0.5],
              style=gap + [("LINEAFTER", (0, 0), (0, 0), 3, colors.white)]),
    ]
    vendor_rows = _party_rows(parties["vendor"]) if parties.get("vendor") else [("Contact:", ""), ("", doc.get("vendor") or "")]
    story.append(Table([[kv(vendor_rows, width * 0.47), kv(_party_rows(parties.get("shipping")), width * 0.47)]],
                       colWidths=[width * 0.5, width * 0.5],
                       style=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                              ("LEFTPADDING", (0, 0), (-1, -1), 4)]))
    cols = [("#", 0.04, center), ("Part #", 0.15, base), ("FN.", 0.05, base), ("Description", 0.30, base), ("Size", 0.12, base),
            ("Unit Price", 0.09, right), ("Qty.", 0.07, right), ("UOM", 0.08, base), ("Extended Price", 0.10, right)]
    body = [[Paragraph(escape(c[0]), head) for c in cols]]
    total = 0.0
    for i, ln in enumerate(lines or [], 1):
        qty, price = ln.get("qty"), ln.get("unit_price")
        amount = round(float(price) * float(qty), 2) if price is not None and qty is not None else None
        total += amount or 0.0
        values = [ln.get("item_no") or i, ln.get("vendor_part_no"), ln.get("finish_code"), ln.get("part_description"), ln.get("size"),
                  _money(price), _num(qty), ln.get("uom"), _money(amount)]
        body.append([p(v, c[2]) for v, c in zip(values, cols)])
    grid = Table(body, colWidths=[width * c[1] for c in cols], repeatRows=1)
    grid.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), band), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("VALIGN", (0, 0), (-1, 0), "MIDDLE"),
                              ("LINEBELOW", (0, 1), (-1, -1), 0.5, rule), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    notes = (doc.get("notes") or "").strip()
    notes_box = Table([[Paragraph(escape(notes).replace("\n", "<br/>"), base)]], colWidths=[width * 0.6],
                      rowHeights=[max(60, 12 * (notes.count("\n") + 2))], style=[("BOX", (0, 0), (-1, -1), 0.5, rule), ("VALIGN", (0, 0), (-1, -1), "TOP")])
    sum_row = Table([[p("Total:", total_label), Paragraph("<b>" + escape(_money(round(total, 2))) + "</b>", right)]],
                    colWidths=[width * 0.2, width * 0.2], style=flat)
    foot = Table([[[p("Notes:", bold), notes_box], [Spacer(1, 2), sum_row]]], colWidths=[width * 0.6, width * 0.4],
                 style=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)])
    story += [grid, Spacer(1, 4), foot]
    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=letter, leftMargin=margin, rightMargin=margin, topMargin=margin, bottomMargin=48,
                      title=f"{kind} {doc.get('doc_no') or ''}".strip(), author=COMPANY,
                      pageCompression=1 if compress else 0).build(story, canvasmaker=Numbered)
    return out.getvalue()
