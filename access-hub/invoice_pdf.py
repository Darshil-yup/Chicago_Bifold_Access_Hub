# access-hub/invoice_pdf.py
"""
The printable customer invoice (deposit, final or credit card): the company header (setting invoice_company_header), the invoice facts,
bill-to / ship-to blocks, the lines, the totals worked out by invoice_rules.totals (the same function the save uses), the printed notes;
then the blank ACH payment authorization page and, on a credit card invoice, the blank credit card authorization page. Both forms
print the customer, project, invoice number and amount; every bank and card field is an empty line to fill in by hand: the Hub never
stores card or bank details. The card page states the rate this invoice was worked out with. Saving the PDF is the route's job.
"""
from __future__ import annotations

import io
from decimal import Decimal
from xml.sax.saxutils import escape

import invoice_rules as rules
from purchase_pdf import _party

TITLES = {rules.DEPOSIT: "DEPOSIT INVOICE", rules.FINAL: "FINAL INVOICE", rules.CARD: "INVOICE"}


def _money(v) -> str:
    d = rules.money(v)
    return f"{'-' if d < 0 else ''}${abs(d):,.2f}"


def _trim(v) -> str:
    """Up to 4 decimals (how rates are stored), trailing zeros trimmed but at least 2 kept."""
    s = f"{(rules.dec(v) or Decimal(0)).quantize(Decimal('0.0001')):f}"
    return s[:-2] if s.endswith("00") else s[:-1] if s.endswith("0") else s


def _pct(v) -> str:
    return f"{_trim(v)}%"


def _fee(v) -> str:
    return f"${_trim(v)}"


def _num(v) -> str:
    d = rules.dec(v)
    return "-" if d is None else (f"{d.normalize():f}" if d != d.to_integral() else str(int(d)))


def _tax_label(inv: dict) -> str:
    parts = [(n, inv.get(k)) for n, k in (("state", "tax_state"), ("county", "tax_county"), ("district", "tax_district")) if inv.get(k)]
    return "SALES TAX" + (" (" + " + ".join(f"{n} {_pct(v)}" for n, v in parts) + ")" if parts else "")


def totals_rows(inv: dict, t: dict) -> list:
    """(label, amount text) for the totals block of this invoice type; `t` is invoice_rules.totals() for it."""
    if inv.get("invoice_type") == rules.DEPOSIT:
        return [("PROJECT SUBTOTAL", _money(t["subtotal"])), ("FREIGHT", "TBD"), ("SALES TAX", "TBD"),
                ("TOTAL DUE THIS INVOICE (50% DEPOSIT)", _money(t["total_due"]))]
    rows = [("PROJECT SUBTOTAL", _money(t["subtotal"])), ("FREIGHT", _money(t["freight_billed"])), ("TOTAL BEFORE TAX", _money(t["before_tax"])),
            (_tax_label(inv), _money(t["tax_amount"])), ("LESS PREVIOUS PAYMENTS", _money(-t["previous_payments"]))]
    if inv.get("invoice_type") == rules.CARD:
        pct, fixed = rules.card_rate(inv)
        rows.append((f"CREDIT CARD CHARGE ({_pct(pct)} + {_fee(fixed)})", _money(t["cc_charge"])))
    rows.append(("TOTAL DUE THIS INVOICE", _money(t["total_due"])))
    return rows


def build_pdf(inv: dict, lines: list, parties: dict, cfg: dict, *, compress: bool = True) -> bytes:
    """`inv` is the header with names (customer, job, job_no ...); `lines` carry qty, description and unit_price; `parties` maps
    bill_to / ship_to to contact dicts (ship_to empty = same as bill-to); `cfg` is invoice_rules.settings()."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_RIGHT
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    navy, rule = colors.HexColor("#0F1A2E"), colors.HexColor("#d0d5de")
    base = ParagraphStyle("b", fontName="Helvetica", fontSize=9, leading=11)
    bold = ParagraphStyle("k", parent=base, fontName="Helvetica-Bold")
    right = ParagraphStyle("r", parent=base, alignment=TA_RIGHT)
    right_bold = ParagraphStyle("rb", parent=right, fontName="Helvetica-Bold")
    head = ParagraphStyle("h", parent=bold, textColor=colors.white)
    head_right = ParagraphStyle("hr", parent=head, alignment=TA_RIGHT)
    big = ParagraphStyle("big", parent=bold, fontSize=14, leading=18, textColor=navy)
    title = ParagraphStyle("t", parent=big, alignment=TA_RIGHT)
    form_title = ParagraphStyle("f", parent=big, alignment=TA_CENTER)

    def p(text, style=base):
        return Paragraph(escape(str("" if text is None else text)).replace("\n", "<br/>"), style)

    def block(label, rows):
        return Paragraph(f"<b>{escape(label)}</b><br/>" + "<br/>".join(escape(r) for r in rows), base)

    margin = 40
    width = letter[0] - 2 * margin
    flat = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]
    kind = TITLES.get(inv.get("invoice_type"), "INVOICE")
    header = cfg.get("company_header") or rules.COMPANY_HEADER
    first, rest = (header.split("\n", 1) + [""])[:2]

    def heading(text, form=False):
        company = Paragraph(f"<font size=14><b>{escape(first)}</b></font><br/>" + escape(rest).replace("\n", "<br/>"), base)
        if form:                                    # a form title is too long for the right-hand column: centred under the header
            return [company, Spacer(1, 8), Paragraph(escape(text), form_title)]
        return [Table([[company, Paragraph(escape(text), title)]], colWidths=[width * 0.55, width * 0.45], style=flat)]

    bill = (parties or {}).get("bill_to") or {}
    ship = (parties or {}).get("ship_to") or bill
    attention = inv.get("attention") or " ".join(s for s in (str(bill.get("first_name") or ""), str(bill.get("last_name") or "")) if s.strip())
    bill_rows = _party(bill) or ([inv["customer"]] if inv.get("customer") else [])
    if attention and attention not in bill_rows:
        bill_rows.append("Attn: " + attention)
    project = "\n".join(s for s in (inv.get("project_line1"), inv.get("project_line2"), inv.get("project_line3")) if s)
    job = f"CBF-{inv['job_no']}" if inv.get("job_no") else ""
    facts = [(k, v) for k, v in (("Invoice number", inv.get("invoice_no")), ("Invoice date", str(inv.get("invoice_date") or "")[:10]),
                                 ("Ship via", inv.get("ship_via")), ("Freight terms", inv.get("freight_terms")), ("Project", project),
                                 ("PO number", inv.get("customer_po")), ("Job number", job)) if v]
    story = heading(kind) + [Spacer(1, 10)]
    if facts:
        story.append(Table([[p(k + ":", bold), p(v)] for k, v in facts], colWidths=[95, width - 95], style=flat))
    story += [Spacer(1, 10),
              Table([[block("Bill to", bill_rows), block("Ship to", _party(ship) or bill_rows)]], colWidths=[width / 2] * 2,
                    style=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOX", (0, 0), (-1, -1), 0.5, rule), ("INNERGRID", (0, 0), (-1, -1), 0.5, rule)]),
              Spacer(1, 12)]
    cols = [("Qty", 0.08, True), ("Description", 0.62, False), ("Price (ea)", 0.14, True), ("Amount", 0.16, True)]
    body = [[Paragraph(escape(c[0]), head_right if c[2] else head) for c in cols]]
    for ln in lines or []:
        amount = rules.line_amount(ln.get("qty"), ln.get("unit_price"))
        values = [_num(ln.get("qty")), ln.get("description"), "" if ln.get("unit_price") is None else _money(ln.get("unit_price")),
                  "" if amount is None else _money(amount)]
        body.append([p(v, right if c[2] else base) for v, c in zip(values, cols)])
    lines_table = Table(body, colWidths=[width * c[1] for c in cols], repeatRows=1)
    lines_table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), navy), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                     ("LINEBELOW", (0, 0), (-1, -1), 0.25, rule)]))
    story.append(lines_table)
    t = rules.shown_totals(inv.get("invoice_type"), inv, lines or [])
    tot = totals_rows(inv, t)
    story += [Spacer(1, 6), Table([[p(k, right_bold if i == len(tot) - 1 else right), p(v, right_bold if i == len(tot) - 1 else right)]
                                   for i, (k, v) in enumerate(tot)], colWidths=[width * 0.78, width * 0.22],
                                  style=[("LINEABOVE", (0, -1), (-1, -1), 1, navy)])]
    if (inv.get("notes") or "").strip():
        story += [Spacer(1, 12), Paragraph("<b>Notes</b><br/>" + escape(inv["notes"].strip()).replace("\n", "<br/>"), base)]

    due = _money(t["total_due"])
    place = " ".join(s for s in (", ".join(s for s in (str(bill.get("city") or ""), str(bill.get("state") or "")) if s.strip()),
                                 str(bill.get("zip") or "")) if s.strip())
    project_name = ", ".join(s for s in (inv.get("job_no"), inv.get("project_line1") or inv.get("job")) if s)
    who = [("Customer name", inv.get("customer") or bill.get("company")), ("Project number, name", project_name),
           ("Address", bill.get("address_1")), ("City, State, ZIP", place)]

    def form(rows):
        return Table([[p(k + ":", bold), p(v or "")] for k, v in rows], colWidths=[160, width - 160],
                     style=[("LINEBELOW", (1, 0), (1, -1), 0.5, rule), ("TOPPADDING", (0, 0), (-1, -1), 6), ("VALIGN", (0, 0), (-1, -1), "BOTTOM")])

    story += [PageBreak(), *heading("ACH PAYMENT AUTHORIZATION FORM", form=True), Spacer(1, 10),
              p("I authorize Chicago BiFold (D&M Fabrications, Inc.) to make a one-time debit from the account below for the amount shown, "
                "and if necessary a credit to correct a debit made in error."), Spacer(1, 10),
              form(who + [("Amount", due), ("Invoice number", inv.get("invoice_no")), ("Bank name", ""), ("Routing number", ""),
                          ("Checking account number", ""), ("Authorized signature", ""), ("Printed name", ""), ("Date", "")]),
              Spacer(1, 10), p("Return this form by email or fax (see the header). Attach a voided check if you like.")]
    if inv.get("invoice_type") == rules.CARD:
        pct, fixed = rules.card_rate(inv)
        story += [PageBreak(), *heading("CREDIT CARD PAYMENT AUTHORIZATION FORM", form=True), Spacer(1, 10),
                  p("I authorize Chicago BiFold (D&M Fabrications, Inc.) to charge the card below for the amount shown."), Spacer(1, 6),
                  p(f"The amount includes a card charge of {_pct(pct)} + {_fee(fixed)} "
                    f"({_money(t['cc_charge'])} on this invoice)."), Spacer(1, 10),
                  form(who + [("Email", bill.get("email")), ("Phone", bill.get("business_phone")), ("Invoice number", inv.get("invoice_no")),
                              ("Amount", due), ("Card type", ""), ("Cardholder name (on card)", ""), ("Card number", ""),
                              ("Expiration (mm/yy)", ""), ("CVV2 number", ""), ("Card billing ZIP code", ""), ("Authorized signature", ""),
                              ("Printed name", ""), ("Date", "")])]
    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=letter, leftMargin=margin, rightMargin=margin, topMargin=margin, bottomMargin=margin,
                      title=f"{kind.title()} {inv.get('invoice_no') or ''}".strip(), author=first,
                      pageCompression=1 if compress else 0).build(story)
    return out.getvalue()
