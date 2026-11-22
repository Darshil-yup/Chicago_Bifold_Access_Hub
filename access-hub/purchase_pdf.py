# access-hub/purchase_pdf.py
"""
The printable purchase document (purchase order, quote request or any other type): the company and document heading, the facts (date,
job, required-by date, reference PO, freight and payment terms), vendor / bill-to / ship-to blocks, the part lines with their amounts and
the total, and the printed notes. Notes_Admin is never printed. Built with reportlab, the library the list exports already use; saving it
in the vendor folder is the route's job (filing rule in purchasing_rules.pdf_path).
"""
from __future__ import annotations

import io
from xml.sax.saxutils import escape

COMPANY = "Chicago BiFold"


def _money(v) -> str:
    if v is None:
        return ""
    v = float(v)
    return f"{'-' if v < 0 else ''}${abs(v):,.2f}"


def _day(v) -> str:
    return str(v or "")[:10]


def _party(c: dict) -> list:
    """A contact as address lines: company, person, street lines, 'City, ST ZIP', phone, email (blanks left out)."""
    c = c or {}

    def g(k):
        return str(c.get(k) or "").strip()
    person = " ".join(p for p in (g("first_name"), g("last_name")) if p)
    place = " ".join(p for p in (", ".join(p for p in (g("city"), g("state")) if p), g("zip")) if p)
    return [s for s in (g("company"), person, g("address_1"), g("address_2"), place, g("business_phone"), g("email")) if s]


def build_pdf(doc: dict, lines: list, parties: dict, *, compress: bool = True) -> bytes:
    """`doc` is the header with names (doc_type, vendor, job, freight_terms, payment_terms ...); `lines` carry cbf_part_no,
    vendor_part_no, part_description, size, qty, uom and unit_price; `parties` maps vendor / billing / shipping to contact dicts."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    navy, rule = colors.HexColor("#0F1A2E"), colors.HexColor("#d0d5de")
    base = ParagraphStyle("b", fontName="Helvetica", fontSize=9, leading=11)
    bold = ParagraphStyle("k", parent=base, fontName="Helvetica-Bold")
    right = ParagraphStyle("r", parent=base, alignment=TA_RIGHT)
    right_bold = ParagraphStyle("rb", parent=right, fontName="Helvetica-Bold")
    head = ParagraphStyle("h", parent=bold, textColor=colors.white)
    head_right = ParagraphStyle("hr", parent=head, alignment=TA_RIGHT)
    big = ParagraphStyle("big", parent=bold, fontSize=16, leading=20, textColor=navy)
    title = ParagraphStyle("t", parent=big, fontSize=14, leading=18, alignment=TA_RIGHT)

    def p(text, style=base):
        return Paragraph(escape(str("" if text is None else text)), style)

    def block(label, rows):
        return Paragraph(f"<b>{escape(label)}</b><br/>" + "<br/>".join(escape(r) for r in rows), base)

    margin = 40
    width = letter[0] - 2 * margin
    kind = (doc.get("doc_type") or "Purchase document").upper()
    flat = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]
    story = [Table([[Paragraph(escape(COMPANY), big), Paragraph(f"{escape(kind)}<br/>{escape(doc.get('doc_no') or '')}", title)]],
                   colWidths=[width * 0.5, width * 0.5], style=flat), Spacer(1, 8)]
    facts = [(k, v) for k, v in (("Date", _day(doc.get("doc_date"))), ("Job", doc.get("job")), ("Required by", _day(doc.get("required_date"))),
                                 ("Reference PO", doc.get("ref_po")), ("Freight", doc.get("freight_terms")),
                                 ("Payment terms", doc.get("payment_terms"))) if v]
    if facts:
        story.append(Table([[p(k + ":", bold), p(v)] for k, v in facts], colWidths=[90, width - 90], style=flat))
    vendor = _party((parties or {}).get("vendor")) or ([doc["vendor"]] if doc.get("vendor") else [])
    story += [Spacer(1, 10),
              Table([[block("Vendor", vendor), block("Bill to", _party((parties or {}).get("billing"))),
                      block("Ship to", _party((parties or {}).get("shipping")))]], colWidths=[width / 3] * 3,
                    style=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOX", (0, 0), (-1, -1), 0.5, rule), ("INNERGRID", (0, 0), (-1, -1), 0.5, rule)]),
              Spacer(1, 12)]
    cols = [("#", 0.05, False), ("Part no", 0.15, False), ("Description", 0.33, False), ("Size", 0.10, False), ("Qty", 0.07, True),
            ("UOM", 0.07, False), ("Unit price", 0.11, True), ("Amount", 0.12, True)]
    body = [[Paragraph(escape(c[0]), head_right if c[2] else head) for c in cols]]
    total = 0.0
    for i, ln in enumerate(lines or [], 1):
        qty, price = ln.get("qty"), ln.get("unit_price")
        amount = round(float(price) * float(qty), 2) if price is not None and qty is not None else None
        total += amount or 0.0
        desc = ln.get("part_description") or ""
        if ln.get("vendor_part_no"):
            desc = f"{desc} (vendor no. {ln['vendor_part_no']})".strip()
        values = [ln.get("item_no") or i, ln.get("cbf_part_no"), desc, ln.get("size"), qty, ln.get("uom"), _money(price), _money(amount)]
        body.append([p(v, right if c[2] else base) for v, c in zip(values, cols)])
    body.append([p("") for _ in range(6)] + [p("Total", right_bold), p(_money(round(total, 2)), right_bold)])
    lines_table = Table(body, colWidths=[width * c[1] for c in cols], repeatRows=1)
    lines_table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), navy), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                     ("LINEBELOW", (0, 0), (-1, -2), 0.25, rule), ("LINEABOVE", (0, -1), (-1, -1), 1, navy)]))
    story.append(lines_table)
    if (doc.get("notes") or "").strip():
        story += [Spacer(1, 12), Paragraph("<b>Notes</b><br/>" + escape(doc["notes"].strip()).replace("\n", "<br/>"), base)]
    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=letter, leftMargin=margin, rightMargin=margin, topMargin=margin, bottomMargin=margin,
                      title=f"{kind.title()} {doc.get('doc_no') or ''}".strip(), author=COMPANY,
                      pageCompression=1 if compress else 0).build(story)
    return out.getvalue()
