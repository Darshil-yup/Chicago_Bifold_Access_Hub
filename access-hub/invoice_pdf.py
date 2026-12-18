# access-hub/invoice_pdf.py
"""
The printable customer invoice (deposit, final or credit card), laid out like the client's workbook (Invoice_Temp NEW.xlsx, sheets Deposit Inv /
Final Inv / Invoice (CC) / CC Auth Form): logo and tagline, the boxed invoice facts and bill-to / ship-to blocks, the ruled lines grid, the terms
and the totals worked out by invoice_rules.totals (the same function the save uses), the payment note and company contacts; then the blank ACH
payment authorization page and, on a credit card invoice, the blank credit card authorization page (their footer comes from the setting
invoice_company_header). Both forms print the customer, project, invoice number and amount; every bank and card field is an empty line to fill
in by hand: the Hub never stores card or bank details. The card page states the rate this invoice was worked out with. Saving the PDF is the
route's job.
"""
from __future__ import annotations

import io
from decimal import Decimal
from xml.sax.saxutils import escape

import invoice_rules as rules

LOGO_FILE = "invoice_logo.png"           # the client's own logo (workbook image), larger than the e-mail logo
TAGLINE = "Unfolding Opportunities"
TERMS = ("Balance including any applicable freight charges due in full prior to shipment. Freight charges calculated & included at final invoice. "
         "Alternately, customer may specify Will-Call or Collect shipment via carrier of their choice. All orders are FOB Highland, IN. "
         "Sales tax excluded unless otherwise noted. Specifications shown above are informational only; orders are manufactured as specified "
         "on approved Submittal Drawing.")
PAY_NOTE = ("Payments accepted via Check or ACH. To pay via ACH, complete Authorization Form on page 2 of invoice and email to "
            "accounting@chicagobifold.com or fax to (219) 315-0196.")
# The workbook's wording says the form is "page 2 of invoice"; an invoice with many lines runs longer, so then the note points at the form that follows.
PAY_NOTE_LONG = ("Payments accepted via Check or ACH. To pay via ACH, complete the Authorization Form that follows this invoice and email to "
                 "accounting@chicagobifold.com or fax to (219) 315-0196.")
VALIDITY = "Invoice validity 15 days"
CONTACT_LEFT = ("Chicago BiFold", "2640 Condit St.", "Highland, IN  46322")
CONTACT_RIGHT = ("Voice: (708) 532-4365", "Fax: (219) 315-0196", "Email: info@chicagobifold.com")
FORM_SUB = "(Complete and submit form via email to <b>accounting@chicagobifold.com</b> or fax to <b>(219) 315-0196</b>)"
ACH_TEXT = ('I hereby authorize Chicago BiFold and its parent company, D&M Fabrications, Inc., hereinafter called "Chicago BiFold", to initiate a '
            "one-time debit entry and to initiate, if necessary, credit entries and adjustments for any debit entries in error, to the account "
            "indicated below and the depository institution named below to debit and/or credit the same to such account.")
CARD_TEXT = ('I hereby authorize D&M Fabrications, Inc. (DBA Chicago BiFold), hereinafter called "Chicago BiFold", to initiate a one-time debit '
             "entry and to initiate, if necessary, credit entries and adjustments for any debit entries in error, to the account indicated below "
             "and the depository institution named below to debit and/or credit the same to such account.")
END_TEXT = ("This authority is to remain in full force and effect until Chicago BiFold has received written notification from the undersigned of "
            "its termination in such time and in such manner as to afford Chicago BiFold and the depository institution named above a reasonable "
            "opportunity to act on it.")
CARD_END = END_TEXT + (" I certify that I am an authorized user of this credit card and that I will not dispute the payment with my credit card "
                       "company; so long as the transaction corresponds to the terms indicated in this form.")
MIN_ROWS = 6                              # the workbook's grid always shows ruled rows; short invoices are padded with empty ones
QUOTE_VALIDITY = "Quote validity 15 days"          # the fallback: the setting invoice_quote_validity
SLIP_ROWS = 10                            # the packing slip always shows this many ruled rows (qty, description, a crate number to write in)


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


def _date(v) -> str:
    """The workbook's date style: MM-DD-YYYY."""
    t = str(v or "")[:10]
    return f"{t[5:7]}-{t[8:10]}-{t[:4]}" if len(t) == 10 and t[4] == "-" and t[7] == "-" else t


def _logo_file():
    """The invoice logo beside the Hub's own logo (source tree, packaged bundle or update overlay); the e-mail logo when it is missing."""
    from mailer.followup_email import logo_path
    base = logo_path()
    big = base.with_name(LOGO_FILE) if base else None
    return big if big is not None and big.is_file() else base


def _addr(c: dict) -> list:
    """A contact as the workbook prints it: company, street lines, 'City, ST ZIP', then the person (no phone or e-mail)."""
    def g(k):
        return str((c or {}).get(k) or "").strip()
    place = " ".join(x for x in (", ".join(x for x in (g("city"), g("state")) if x), g("zip")) if x)
    person = " ".join(x for x in (g("first_name"), g("last_name")) if x)
    return [x for x in (g("company"), g("address_1"), g("address_2"), place, person) if x]


def _tax_label(inv: dict) -> str:
    parts = [(n, inv.get(k)) for n, k in (("state", "tax_state"), ("county", "tax_county"), ("district", "tax_district")) if inv.get(k)]
    return "SALES TAX" + (" (" + " + ".join(f"{n} {_pct(v)}" for n, v in parts) + ")" if parts else "")


def totals_rows(inv: dict, t: dict) -> list:
    """(label, amount text) for the totals block of this invoice type; `t` is invoice_rules.totals() for it."""
    if rules.is_quote(inv.get("invoice_type")):    # the quote sheet: freight and tax are worked out at the final invoice
        return [("PROJECT SUBTOTAL", _money(t["subtotal"])), ("FREIGHT", "TBD"), ("SALES TAX", "TBD"), ("TOTAL", _money(t["subtotal"]))]
    if rules.type_role(inv.get("invoice_type")) == rules.DEPOSIT:
        return [("PROJECT SUBTOTAL", _money(t["subtotal"])), ("FREIGHT", "TBD"), ("SALES TAX", "TBD"),
                (f"TOTAL DUE THIS INVOICE ({format((rules.dec(inv.get('deposit_percent')) if inv.get('deposit_percent') is not None else rules.deposit_default()).normalize(), 'f')}% DEPOSIT)", _money(t["total_due"]))]
    rows = [("PROJECT SUBTOTAL", _money(t["subtotal"])), ("FREIGHT", _money(t["freight_billed"])), ("TOTAL BEFORE TAX", _money(t["before_tax"])),
            (_tax_label(inv), _money(t["tax_amount"])), ("LESS PREVIOUS PAYMENTS", _money(-t["previous_payments"]))]
    if rules.is_card(inv):
        pct, fixed = rules.card_rate(inv)
        rows.append((f"CREDIT CARD CHARGE ({_pct(pct)} + {_fee(fixed)})", _money(t["cc_charge"])))
    rows.append(("TOTAL DUE THIS INVOICE", _money(t["total_due"])))
    return rows


KINDS = ("invoice", "quote", "packing", "cover", "labels")


def _forms(inv: dict) -> tuple:
    """(ACH form, credit card form) to print after the invoice: the workbook adds the authorization form of each Allowed Payment Method.
    Nothing chosen = the ACH form, as before. The card form also follows a card payment."""
    allowed = {m.strip().lower() for m in str(inv.get("allowed_payment_methods") or "").split(";") if m.strip()}
    used = str(inv.get("used_payment_method") or "").strip().lower()
    return (not allowed or "ach" in allowed or used == "ach"), ("credit card" in allowed or rules.is_card(inv))
MAX_CRATES = 30


def build_pdf(inv: dict, lines: list, parties: dict, cfg: dict, *, compress: bool = True, kind: str = "invoice", today=None, crates: int = 0) -> bytes:
    """`inv` is the header with names (customer, job, job_no ...); `lines` carry qty, description and unit_price; `parties` maps
    bill_to / ship_to to contact dicts (ship_to empty = same as bill-to); `cfg` is invoice_rules.settings(). `kind` is "invoice" (the
    default), "quote" (the workbook's Quote sheet: the same lines, freight and tax to be decided, then the ACH form), "packing" (the
    Packing Slip sheet: quantities and descriptions with a crate number to write in, no prices; `today` is its ship date), "cover" (the
    Install Cover: who, where and which openings, with the specification lines and the installer to write in; inv["order_date"] is the
    date the deposit came in) or "labels" (the Crate Labels: one page per crate, four identical shipping labels each; `crates` is how many)."""
    if kind not in KINDS:
        raise ValueError(f"unknown document kind {kind!r}")
    if kind == "labels" and not 1 <= int(crates or 0) <= MAX_CRATES:
        raise ValueError(f"crates must be 1 to {MAX_CRATES}")
    if kind == "invoice" and rules.is_quote(inv.get("invoice_type")):       # a document saved as a Quote prints as the quote
        kind = "quote"
    if kind == "quote":
        inv = {**inv, "invoice_type": rules.type_name_for(rules.QUOTE)}
    data, pages = _build(inv, lines, parties, cfg, compress, PAY_NOTE, kind, today, int(crates or 0))
    ach, card = _forms(inv)
    if kind in ("invoice", "quote") and pages > 1 + ach + card:     # the invoice itself spilled onto a second page
        data, _ = _build(inv, lines, parties, cfg, compress, PAY_NOTE_LONG, kind, today, 0)
    return data


def _build(inv: dict, lines: list, parties: dict, cfg: dict, compress: bool, pay_note: str, kind_of: str = "invoice", today=None, crates: int = 0):
    """The PDF bytes and the number of pages it has."""
    ach_form, card_form = _forms(inv)
    if not ach_form:      # the note about the ACH form would point at a page that is not there
        pay_note = "Payments accepted via " + ", ".join(m.strip() for m in str(inv.get("allowed_payment_methods") or "").split(";") if m.strip()) + "."
    import datetime as _dt
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_RIGHT
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    black, red = colors.black, colors.HexColor("#E00000")
    serif = ParagraphStyle("s", fontName="Times-Roman", fontSize=11, leading=14)
    label = ParagraphStyle("l", parent=serif, fontName="Times-Bold", fontSize=9, alignment=TA_RIGHT)
    cell = ParagraphStyle("c", parent=serif, fontSize=9, leading=11)
    cell_c = ParagraphStyle("cc", parent=cell, alignment=TA_CENTER)
    cell_r = ParagraphStyle("cr", parent=cell, alignment=TA_RIGHT)
    head_c = ParagraphStyle("hc", parent=cell_c, fontName="Times-Bold")
    head_r = ParagraphStyle("hr", parent=cell_r, fontName="Times-Bold")
    small = ParagraphStyle("sm", parent=serif, fontSize=7, leading=8.5)
    tot_v = ParagraphStyle("tv", parent=serif, alignment=TA_RIGHT)
    due_l = ParagraphStyle("dl", parent=label, fontSize=11)
    due_v = ParagraphStyle("dv", parent=serif, fontSize=14, leading=17, alignment=TA_RIGHT)
    pay = ParagraphStyle("p", parent=serif, fontName="Times-Bold", fontSize=9, leading=11, alignment=TA_CENTER)
    pay_red = ParagraphStyle("pr", parent=pay, textColor=red)
    tagline = ParagraphStyle("tg", parent=serif, fontSize=10, alignment=TA_CENTER)
    title = ParagraphStyle("t", parent=serif, fontName="Times-Bold", fontSize=16, leading=20, alignment=TA_CENTER)
    sans = ParagraphStyle("f", fontName="Helvetica", fontSize=10, leading=12.5)
    sans_c = ParagraphStyle("fc", parent=sans, alignment=TA_CENTER)
    sans_r = ParagraphStyle("fr", parent=sans, alignment=TA_RIGHT)
    sans_sub = ParagraphStyle("fs", parent=sans_c, fontSize=8, leading=10)
    sans_note = ParagraphStyle("fn", parent=sans, fontSize=7.5, leading=9)

    def esc(text):
        return escape(str("" if text is None else text)).replace("\n", "<br/>")

    def p(text, style=serif):
        return Paragraph(esc(text), style)

    def stack(rows, style):
        return Paragraph("<br/>".join(esc(x) for x in rows), style)

    margin = 40
    width = letter[0] - 2 * margin
    flat = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]
    box = [("BOX", (0, 0), (-1, -1), 0.75, black), ("VALIGN", (0, 0), (-1, -1), "TOP")]
    quote = kind_of == "quote"
    kind = {"packing": "PACKING SLIP", "cover": "INSTALLATION INSTRUCTIONS"}.get(kind_of) or (rules.type_title(inv.get("invoice_type")) if rules.type_role(inv.get("invoice_type")) else "INVOICE")
    header = cfg.get("company_header") or rules.COMPANY_HEADER
    first = header.split("\n", 1)[0]
    foot = [ln for ln in header.split("\n")[1:3] if ln.strip()]

    def heading(text, sub=None):
        out = []
        logo = _logo_file()
        if logo:
            iw, ih = ImageReader(str(logo)).getSize()
            out.append(Image(str(logo), width=230, height=230 * ih / iw))
        out += [Paragraph(TAGLINE, tagline), Spacer(1, 8), Paragraph(escape(text), title)]
        if sub:
            out.append(Paragraph(sub, sans_sub))
        return out

    bill = (parties or {}).get("bill_to") or {}
    ship = (parties or {}).get("ship_to") or bill
    attention = inv.get("attention") or " ".join(s for s in (str(bill.get("first_name") or ""), str(bill.get("last_name") or "")) if s.strip())
    bill_rows = _addr(bill) or ([inv["customer"]] if inv.get("customer") else [])
    if attention and attention not in bill_rows:
        bill_rows.append("Attn: " + attention)
    ship_rows = _addr(ship) or bill_rows
    if attention and attention not in ship_rows:           # the contact is printed beside Ship to as well as Bill to
        ship_rows = ship_rows + ["Attn: " + attention]
    project = [s for s in (inv.get("project_line1"), inv.get("project_line2"), inv.get("project_line3")) if s]
    if inv.get("job_no"):
        project.append(f"CBF-{inv['job_no']}")
    project = project or [""]
    n = max(len(project), 3)                       # PROJECT sits at the top of its block, PO NUMBER at the bottom
    cols = [0.18 * width, 0.35 * width, 0.10 * width, 0.37 * width]

    def facts_box(left_labels, left_values, right_label, right_rows):
        pads = [("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (0, 0), 6), ("RIGHTPADDING", (2, 0), (2, 0), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]
        return Table([[stack(left_labels, label), stack(left_values, serif), p(right_label, label), stack(right_rows, serif)]],
                     colWidths=cols, style=box + pads)

    story = heading(kind) + [Spacer(1, 10)]
    project_box = facts_box(["PROJECT:"] + [""] * (n - 1) + ["PO NUMBER:"], project + [""] * (n - len(project)) + [inv.get("customer_po") or ""],
                            "SHIP TO:", ship_rows)
    if kind_of == "packing":
        day = today or _dt.date.today()
        story += [project_box, facts_box(["SHIP DATE:"], [f"{day.month:02d}-{day.day:02d}-{day.year}"], "SHIP VIA:", [inv.get("ship_via") or ""])]
        slip = [("QTY", 0.08, head_c), ("DESCRIPTION", 0.74, head_c), ("CRATE NO", 0.18, head_c)]
        rows = [[Paragraph(c[0], c[2]) for c in slip]] + [[p(_num(ln.get("qty")), cell_c), p(ln.get("description"), cell), p("")] for ln in lines or []]
        rows += [[p(""), p(""), p("")] for _ in range(max(0, SLIP_ROWS - len(lines or [])))]
        grid_t = Table(rows, colWidths=[width * c[1] for c in slip], repeatRows=1,
                       rowHeights=[None] + [None if i < len(lines or []) else 24 for i in range(len(rows) - 1)])
        grid_t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.75, black), ("LINEBELOW", (0, 0), (-1, -2), 0.5, black),
                                    ("LINEAFTER", (1, 0), (1, -1), 0.5, black), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 1), (-1, -1), 4)]))
        story += [grid_t, Spacer(1, 18), *[p(x, sans_c) for x in foot]]
        out = io.BytesIO()
        doc = SimpleDocTemplate(out, pagesize=letter, leftMargin=margin, rightMargin=margin, topMargin=margin - 10, bottomMargin=margin - 10,
                                title=f"Packing slip {inv.get('invoice_no') or ''}".strip(), author=first, pageCompression=1 if compress else 0)
        doc.build(story)
        return out.getvalue(), doc.page
    if kind_of == "cover":
        place = " ".join(s for s in (", ".join(s for s in (str(bill.get("city") or ""), str(bill.get("state") or "")) if s.strip()),
                                     str(bill.get("zip") or "")) if s.strip())
        left = [("CUSTOMER:", inv.get("customer") or bill.get("company")), ("ADDRESS:", bill.get("address_1")), ("CITY/STATE/ZIP:", place),
                ("ATTN:", attention), ("PHONE:", bill.get("business_phone")), ("EMAIL/FAX:", bill.get("email"))]
        right = [("PROJECT NAME:", inv.get("project_line1") or inv.get("job")), ("ADDRESS:", inv.get("project_line2")),
                 ("CITY/STATE/ZIP:", inv.get("project_line3")), ("PO NUMBER:", inv.get("customer_po")),
                 ("ORDER DATE:", _date(inv.get("order_date"))), ("SHIP DATE:", "")]
        info = [[p(lk, label), p(lv, serif), p(rk, label), p(rv, serif)] for (lk, lv), (rk, rv) in zip(left, right)]
        story.append(Table(info, colWidths=[0.17 * width, 0.31 * width, 0.17 * width, 0.35 * width],
                           style=box + [("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (0, -1), 6), ("RIGHTPADDING", (2, 0), (2, -1), 6),
                                        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        story += [Spacer(1, 10), Table([[Paragraph("SPECIFICATIONS", head_c)]], colWidths=[width], style=box + [("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#D9D9D9"))])]
        spec = [[Paragraph("QTY", head_c), Paragraph("OPENING", head_c)]] + [[p(_num(ln.get("qty")), cell_c), p(ln.get("description"), cell)] for ln in lines or []]
        spec += [[p(""), p("")] for _ in range(max(0, 4 - len(lines or [])))]
        spec_t = Table(spec, colWidths=[0.08 * width, 0.92 * width], repeatRows=1, rowHeights=[None] + [None if i < len(lines or []) else 22 for i in range(len(spec) - 1)])
        spec_t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.75, black), ("LINEBELOW", (0, 0), (-1, -2), 0.5, black), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                    ("TOPPADDING", (0, 1), (-1, -1), 4)]))
        story += [spec_t, Spacer(1, 14)]
        # what was typed on the invoice prints on the line; anything left blank is still written in by hand
        blanks = [("CONFIGURATION:", "spec_configuration"), ("FINISH:", "spec_finish"), ("FRAME TYPE:", "spec_frame"), ("PANEL TYPE:", "spec_panel"),
                  ("SILL TYPE:", "spec_sill"), ("GLASS TYPE:", "spec_glass"), ("INSTALLED BY:", "installed_by")]
        write_in = Table([[p(k, label), p(esc(inv.get(key) or ""))] for k, key in blanks], colWidths=[0.22 * width, 0.5 * width], hAlign="LEFT",
                         rowHeights=[24] * len(blanks), style=[("VALIGN", (0, 0), (-1, -1), "BOTTOM"), ("LINEBELOW", (1, 0), (1, -1), 0.75, black),
                                                               ("RIGHTPADDING", (0, 0), (0, -1), 6)])
        story += [write_in, Spacer(1, 26), *[p(x, sans_c) for x in foot]]
        out = io.BytesIO()
        doc = SimpleDocTemplate(out, pagesize=letter, leftMargin=margin, rightMargin=margin, topMargin=margin - 10, bottomMargin=margin - 10,
                                title=f"Install cover {inv.get('invoice_no') or ''}".strip(), author=first, pageCompression=1 if compress else 0)
        doc.build(story)
        return out.getvalue(), doc.page
    if kind_of == "labels":
        from reportlab.platypus import KeepInFrame, PageBreak as _PageBreak
        lm = 24
        cell_w, cell_h = (letter[0] - 2 * lm - 12) / 2, (letter[1] - 2 * lm - 12) / 2 - 1     # the page frame keeps 6 pt inside each edge
        name = inv.get("project_line1") or inv.get("job") or ""
        big = ParagraphStyle("lb", parent=serif, fontSize=16, leading=21)
        small_c = ParagraphStyle("ls", parent=serif, fontSize=10, alignment=TA_CENTER)
        crate_s = ParagraphStyle("lc", parent=serif, fontName="Times-Bold", fontSize=14, leading=18, alignment=TA_CENTER)
        logo_file = _logo_file()

        def one_label(n):
            parts = []
            if logo_file:
                iw, ih = ImageReader(str(logo_file)).getSize()
                parts.append(Image(str(logo_file), width=cell_w - 40, height=(cell_w - 40) * ih / iw))
            parts += [Spacer(1, 4), Paragraph(esc(foot[0].replace(" - ", " ").strip() if foot else ""), small_c), Spacer(1, 26),
                      Paragraph("<br/>".join(esc(x) for x in ship_rows), big), Spacer(1, 30),
                      Paragraph(esc(f"Crate No. {n} of {crates} - {name}"), crate_s)]
            return KeepInFrame(cell_w - 16, cell_h - 16, parts, mode="shrink")
        story = []
        for n in range(1, crates + 1):
            grid_l = Table([[one_label(n), one_label(n)], [one_label(n), one_label(n)]], colWidths=[cell_w] * 2, rowHeights=[cell_h] * 2,
                           style=[("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#999999")), ("LEFTPADDING", (0, 0), (-1, -1), 8),
                                  ("TOPPADDING", (0, 0), (-1, -1), 8), ("VALIGN", (0, 0), (-1, -1), "TOP")])
            story.append(grid_l)
            if n < crates:
                story.append(_PageBreak())
        out = io.BytesIO()
        doc = SimpleDocTemplate(out, pagesize=letter, leftMargin=lm, rightMargin=lm, topMargin=lm, bottomMargin=lm,
                                title=f"Crate labels {inv.get('invoice_no') or ''}".strip(), author=first, pageCompression=1 if compress else 0)
        doc.build(story)
        return out.getvalue(), doc.page
    number = (inv.get("job_no") or inv.get("invoice_no") or "") if quote else (inv.get("invoice_no") or "")
    if int(inv.get("revision") or 1) > 1:
        number += f" (Rev {int(inv['revision'])})"
    story.append(facts_box(["QUOTE NUMBER:" if quote else "INVOICE NUMBER:", "QUOTE DATE:" if quote else "INVOICE DATE:", "SHIP VIA:", "FREIGHT TERMS:"],
                           [number, _date(inv.get("invoice_date")), inv.get("ship_via") or "", inv.get("freight_terms") or ""],
                           "BILL TO:", bill_rows))
    story.append(project_box)
    grid = [("QTY", 0.07, head_c), ("DESCRIPTION", 0.65, head_c), ("PRICE (EA)", 0.14, head_r), ("SUBTOTAL", 0.14, head_r)]
    body = [[Paragraph(c[0], c[2]) for c in grid]]
    heights = [None]
    for ln in lines or []:
        amount = rules.line_amount(ln.get("qty"), ln.get("unit_price"))
        body.append([p(_num(ln.get("qty")), cell_c), p(ln.get("description"), cell),
                     p("" if ln.get("unit_price") is None else _money(ln.get("unit_price")), cell_r),
                     p("" if amount is None else _money(amount), cell_r)])
        heights.append(None)
    for _ in range(max(0, MIN_ROWS - len(lines or []))):
        body.append([p("") for _ in range(4)])
        heights.append(24)
    lines_table = Table(body, colWidths=[width * c[1] for c in grid], rowHeights=heights, repeatRows=1)
    lines_table.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.75, black), ("LINEBELOW", (0, 0), (-1, -2), 0.5, black),
                                     ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 1), (-1, -1), 4)]))
    story.append(lines_table)
    t = rules.shown_totals(inv.get("invoice_type"), inv, lines or [])
    tot = totals_rows(inv, t)
    due_label, due_text = tot[-1]
    mid = Table([[p(k + ":", label), p(v, tot_v)] for k, v in tot[:-1]], colWidths=[0.42 * width, 0.14 * width],
                style=[("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
                       ("RIGHTPADDING", (0, 0), (-1, -1), 6)])
    story.append(Table([[p(TERMS, small), mid]], colWidths=[0.42 * width, 0.58 * width],
                       style=box + [("LEFTPADDING", (0, 0), (0, 0), 2), ("RIGHTPADDING", (0, 0), (0, 0), 6), ("LINEAFTER", (0, 0), (0, 0), 0.75, black)]))
    story.append(Table([[p(due_label + ":", due_l), p(due_text, due_v)]], colWidths=[0.78 * width, 0.22 * width],
                       style=box + [("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("RIGHTPADDING", (0, 0), (-1, -1), 6)]))
    if (inv.get("notes") or "").strip():
        story.append(Table([[Paragraph("<b>Notes</b><br/>" + esc(inv["notes"].strip()), cell)]], colWidths=[width],
                           style=box + [("LEFTPADDING", (0, 0), (-1, -1), 4), ("TOPPADDING", (0, 0), (-1, -1), 4)]))
    contacts = Table([[stack(CONTACT_LEFT, serif), stack(CONTACT_RIGHT, ParagraphStyle("cr2", parent=serif, alignment=TA_RIGHT))]],
                     colWidths=[width / 2 - 4] * 2, style=flat)
    story.append(Table([[p(pay_note, pay)], [p((cfg.get("quote_validity") or QUOTE_VALIDITY) if quote else VALIDITY if not inv.get("validity") else f"Invoice validity {esc(inv['validity'])}", pay_red)], [contacts]], colWidths=[width],
                       style=box + [("TOPPADDING", (0, 0), (-1, -1), 3), ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                                    ("TOPPADDING", (0, 2), (-1, 2), 6)]))

    due = _money(t["subtotal"] if quote else t["total_due"])
    place = " ".join(s for s in (", ".join(s for s in (str(bill.get("city") or ""), str(bill.get("state") or "")) if s.strip()),
                                 str(bill.get("zip") or "")) if s.strip())
    project_name = ", ".join(s for s in (inv.get("job_no"), inv.get("project_line1") or inv.get("job")) if s)
    who = [("Customer Name:", inv.get("customer") or bill.get("company")), ("Project Number, Name:", project_name),
           ("Address:", bill.get("address_1")), ("City, State, ZIP:", place)]

    def form(groups, total=500):
        """Right-aligned labels, each value centred over its own rule; a gap between groups."""
        rows, gaps = [], []
        for gi, g in enumerate(groups):
            rows += [[p(k, sans_r), p(v or "", sans_c)] for k, v in g]
            if gi < len(groups) - 1:
                gaps.append(len(rows))
                rows.append([p(""), p("")])
        style = [("VALIGN", (0, 0), (-1, -1), "BOTTOM"), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]
        style += [("LINEBELOW", (1, i), (1, i), 0.75, black) for i in range(len(rows)) if i not in gaps]
        return Table(rows, colWidths=[total * 0.41, total * 0.59], style=style, hAlign="CENTER")

    def foot_lines():
        return [Spacer(1, 18)] + [p(x, sans_c) for x in foot]

    if ach_form:
        story += [PageBreak(), *heading("ACH PAYMENT AUTHORIZATION FORM", FORM_SUB), Spacer(1, 22), p(ACH_TEXT, sans), Spacer(1, 8),
                  form([who, [("Amount:", due), ("Invoice Number:", number)],
                        [("Depository (Bank) Name:", ""), ("Routing Number:", ""), ("Checking Account Number:", "")]]),
                  Spacer(1, 8), p(END_TEXT, sans), Spacer(1, 4),
                  form([[("Authorized Signature:", ""), ("Printed Name:", ""), ("Date:", "")]]), Spacer(1, 14),
                  Table([[p("ATTACH COPY OF VOIDED CHECK HERE (optional)", sans_c)]], colWidths=[width], rowHeights=[185],
                        style=[("BOX", (0, 0), (-1, -1), 0.75, black), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]), *foot_lines()]
    if card_form:
        pct, fixed = rules.card_rate(inv)
        inner = width - 60
        def tick():
            return Table([[""]], colWidths=[10], rowHeights=[10], style=[("BOX", (0, 0), (-1, -1), 0.75, black)])
        names = ("Visa", "MasterCard", "AMEX", "Discover")
        card_type = Table([[p("Card Type:", sans_r)] + [x for n in names for x in (tick(), p(n, sans))]],
                          colWidths=[inner * 0.41 - 10] + [x for w in (40, 70, 38, 60) for x in (16, w)],
                          style=[("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0)])
        info = Table([[Paragraph("<b>CREDIT CARD INFORMATION:</b>", sans)], [card_type],
                      [form([[("Cardholder Name (on card) :", ""), ("Card Number:", ""), ("Expiration (mm/yy):", ""), ("CVV2 Number:", "")]], inner - 16)],
                      [p("(three-digit number on the back of Visa, MasterCard, and Discover cards, four-digit number on the front of AMEX)", sans_note)],
                      [form([[("Card Billing Zip Code:", "")]], inner - 16)]],
                     colWidths=[inner], style=[("BOX", (0, 0), (-1, -1), 0.75, black), ("LEFTPADDING", (0, 0), (-1, -1), 8)], hAlign="CENTER")
        note = ParagraphStyle("note", parent=sans_note, leftIndent=(width - 500) / 2 + 205)
        story += [PageBreak(), *heading("CREDIT CARD PAYMENT AUTHORIZATION FORM", FORM_SUB), Spacer(1, 22), p(CARD_TEXT, sans), Spacer(1, 8),
                  form([who + [("Email:", bill.get("email")), ("Phone Number:", bill.get("business_phone")), ("Invoice Number:", inv.get("invoice_no")),
                               ("Amount:", due)]]),
                  p(f"The amount includes a card charge of {_pct(pct)} + {_fee(fixed)} ({_money(t['cc_charge'])} on this invoice)." if t["cc_charge"]
                    else f"A card charge of {_pct(pct)} + {_fee(fixed)} is added to the authorized amount.", note),
                  Spacer(1, 8), info, Spacer(1, 8), p(CARD_END, sans), Spacer(1, 4),
                  form([[("Authorized Signature:", ""), ("Printed Name:", ""), ("Date:", "")]]), *foot_lines()]
    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=letter, leftMargin=margin, rightMargin=margin, topMargin=margin - 10, bottomMargin=margin - 10,
                            title=f"{kind.title()} {number}".strip(), author=first, pageCompression=1 if compress else 0)
    doc.build(story)
    return out.getvalue(), doc.page
