"""
Builds the client's one-document summary of every change made to the Access back-end (DBMS_be.accdb) since day 1:
tables added, columns added, lookup rows and data rows. The table and column lists are read from manual_changes.sql (the same
statements the upgrade tool runs), so the document cannot drift from the tool.

    python make_changes_pdf.py [output.pdf]
"""
from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

HERE = Path(__file__).resolve().parent
NAVY, RED, INK, MUTED, ZEBRA, LINE = colors.HexColor("#1f3b63"), colors.HexColor("#BF161B"), colors.HexColor("#101828"), colors.HexColor("#5A6B84"), \
    colors.HexColor("#F3F6FA"), colors.HexColor("#D9E0EA")
VERSION = "1.6.21"

ss = getSampleStyleSheet()
H1 = ParagraphStyle("H1", parent=ss["Title"], fontName="Helvetica-Bold", fontSize=20, leading=24, textColor=NAVY, alignment=TA_LEFT, spaceAfter=2)
SUB = ParagraphStyle("SUB", parent=ss["Normal"], fontName="Helvetica", fontSize=9.5, leading=13, textColor=MUTED, spaceAfter=10)
H2 = ParagraphStyle("H2", parent=ss["Heading2"], fontName="Helvetica-Bold", fontSize=12.5, leading=16, textColor=NAVY, spaceBefore=12, spaceAfter=5)
BODY = ParagraphStyle("BODY", parent=ss["Normal"], fontName="Helvetica", fontSize=9, leading=12.2, textColor=INK, spaceAfter=4)
CELL = ParagraphStyle("CELL", parent=BODY, fontSize=8, leading=10.2, spaceAfter=0)
CELLB = ParagraphStyle("CELLB", parent=CELL, fontName="Helvetica-Bold")
HEAD = ParagraphStyle("HEAD", parent=CELL, fontName="Helvetica-Bold", textColor=colors.white)
MONO = ParagraphStyle("MONO", parent=CELL, fontName="Courier", fontSize=7.6, leading=9.6)


def p(text, style=CELL):
    return Paragraph(text, style)


def grid(rows, widths, head=True, mono_cols=()):
    data = []
    for ri, r in enumerate(rows):
        data.append([p(str(c), HEAD if (head and ri == 0) else (MONO if ci in mono_cols else CELL)) for ci, c in enumerate(r)])
    t = Table(data, colWidths=[w * inch for w in widths], repeatRows=1 if head else 0)
    st = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE), ("TOPPADDING", (0, 0), (-1, -1), 3.2),
          ("BOTTOMPADDING", (0, 0), (-1, -1), 3.2), ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5)]
    if head:
        st += [("BACKGROUND", (0, 0), (-1, 0), NAVY)]
    for i in range(1 if head else 0, len(data)):
        if (i % 2) == 0:
            st.append(("BACKGROUND", (0, i), (-1, i), ZEBRA))
    t.setStyle(TableStyle(st))
    return t


# ── what the tool really creates: read the statements ─────────────────────────
def created_tables() -> list[tuple[str, list[str]]]:
    sql = (HERE / "manual_changes.sql").read_text(encoding="utf-8")
    out = []
    for m in re.finditer(r"CREATE TABLE (\w+)\s*\((.*?)\);\s*$", sql, re.S | re.M):
        cols, depth, cur = [], 0, ""
        for ch in m.group(2):
            depth += ch == "("
            depth -= ch == ")"
            if ch == "," and depth == 0:
                cols.append(cur.strip()); cur = ""
            else:
                cur += ch
        cols.append(cur.strip())
        names = [re.sub(r"[\[\]]", "", c.split()[0]) for c in cols if c and not c.upper().startswith(("CONSTRAINT", "FOREIGN"))]
        out.append((m.group(1), names))
    return out


PURPOSE = {
    "T_Timeoff_AbsenceType": ("Time off", "Lookup: Approved, Partial Day"),
    "T_Timeoff_Type": ("Time off", "Lookup: PTO, Sick, Autho. Absence, Unpaid"),
    "T_Timeoff_ApprovalStatus": ("Time off", "Lookup with fixed IDs: 1 Pending, 2 Approved, 3 Declined, 4 Revoked"),
    "T_Timeoff_logs": ("Time off", "One row per day of time off, with type, status, approval date, approver and Request_ID"),
    "T_Timeoff_Balances": ("Time off", "Each person's PTO balance for each year (carried forward, hours worked before the Hub, ending, confirmed date)"),
    "T_Timeoff_Policy": ("Time off", "The numbers behind the PTO rules (hours per year, caps, sick leave, notice, holiday hours, approver). Change a number here in Access and the Hub follows within a minute"),
    "T_Email_AlertRules": ("Email", "Which events send an email, to whom, instant or digest"),
    "T_Email_Templates": ("Quotes / email", "The quote follow-up email wording"),
    "T_Email_Mailboxes": ("Email", "Sending mailboxes (no passwords)"),
    "T_Email_Settings": ("Email", "Mail-server settings and company holidays"),
    "T_Email_Secrets": ("Email", "Mailbox passwords, stored encrypted"),
    "T_Hub_Settings": ("Hub", "Link addresses used in emails and QR codes; hours display"),
    "T_Email_Outbox": ("Email", "Every email queued, sent, failed or discarded"),
    "T_Followup_Schedules": ("Quotes", "One row per quote follow-up schedule"),
    "T_Followup_Settings": ("Quotes", "Follow-up settings: master switch, sending window, copy"),
    "T_Followup_SendLog": ("Quotes", "One row per follow-up email sent"),
    "T_Timesheet_Weeks": ("Timesheet", "One row per worker per week: submitted, reopened, locked"),
    "T_Timesheet_AccessRoles": ("Timesheet", "Access levels by role (the client's permission workbook)"),
    "T_Access_Roles": ("Timesheet", "Role names (Employee, Supervisor, ...)"),
    "T_Access_Modules": ("Timesheet", "Modules and what can be ticked on each"),
    "T_Timesheet_AccessUsers": ("Timesheet", "Access changes for one worker"),
    "T_ContactDocAttachments": ("Contacts", "One row per document attached to a contact (the file is on the share; this row holds its path)"),
    "T_Invoices": ("Invoices", "One row per invoice (deposit, final or credit card): job, number, bill-to, ship-to, amounts, status"),
    "T_InvoiceLines": ("Invoices", "The lines of each invoice: quantity, description, unit price, amount"),
    "T_InvoicePayments": ("Invoices", "Payments received for a job: date, amount, reference (never card or bank details)"),
    "T_ShippingPackages": ("Invoices", "The crates / packages of a job: type, size, weight, freight class, NMFC"),
    "T_Invoice_ShipVia": ("Invoices", "Pick-list for the invoice's Ship via box"),
    "T_Invoice_ShipTerms": ("Invoices", "Pick-list for the invoice's Freight terms box"),
    "T_Invoice_PaymentMethod": ("Invoices", "Pick-list of payment methods (ACH, Check, Cash, ...)"),
    "T_Invoice_ProductType": ("Invoices", "Pick-list of product types (Parts, Service)"),
    "T_Shipping_PackageType": ("Invoices", "Pick-list of package types (Panel, Framing, Glass, Hardware)"),
    "T_HubSchema": ("Hub", "One row per applied schema version; the last row is 11"),
}


def build(out_path: Path) -> None:
    tables = created_tables()
    doc = SimpleDocTemplate(str(out_path), pagesize=letter, leftMargin=0.7 * inch, rightMargin=0.7 * inch, topMargin=0.7 * inch,
                            bottomMargin=0.7 * inch, title="Access database changes since day 1", author="Chicago BiFold Access Hub")

    def page(canvas, d):
        canvas.saveState()
        canvas.setFillColor(RED); canvas.rect(0, letter[1] - 0.18 * inch, letter[0], 0.18 * inch, stroke=0, fill=1)
        canvas.setFont("Helvetica", 7.5); canvas.setFillColor(MUTED)
        canvas.drawString(0.7 * inch, 0.42 * inch, f"Chicago BiFold Access Hub  -  Access database changes since day 1  -  update {VERSION}")
        canvas.drawRightString(letter[0] - 0.7 * inch, 0.42 * inch, f"Page {d.page}")
        canvas.restoreState()

    s = []
    s += [p("Access database changes since day 1", H1),
          p(f"Back-end file <b>DBMS_be.accdb</b> (live: <b>Z:\\Database\\DBMS_be.accdb</b>). Covers every change from the first timesheet work to update {VERSION}, "
            f"prepared {date.today().strftime('%B %d, %Y').replace(' 0', ' ')}. Nothing already in the database is renamed or removed, except the two "
            "clean-ups marked <b>(cleanup)</b>. Every change is made by <b>upgrade_database.bat</b>, which backs up first, makes the same change only once and "
            "undoes everything if a step fails.", SUB)]

    # 1. at a glance
    new_tables = len(tables)
    s += [p("1. At a glance", H2),
          grid([["", "Count", "Where"],
                ["New tables", f"{new_tables + 1}", "Section 3 (the 20 below plus the version marker T_HubSchema)"],
                ["Columns added to tables you already had", "13", "Section 4 (T_AppUsers 4, T_TimeSheetDetails 2, T_Contacts 3, T_Inquiry 4)"],
                ["Columns changed", "10", "Section 4 (9 whole-number columns became decimals; 1 widened)"],
                ["Lookup and setting rows added", "26", "Section 5 (lookups 10, policy 7, service items 9)"],
                ["Index added", "1", "T_TimeSheetList key (Section 4)"],
                ["Rows copied in once", "about 6,700", "Section 6 (6,549 clock punches, 61 absences, balances, workers, jobs, access levels)"]],
               [3.2, 1.2, 2.7]),
          Spacer(1, 4)]

    # 2. how it grew
    s += [p("2. How the database grew", H2),
          grid([["Step", "What was done in Access"],
                ["Timesheet foundation", "Hours stored as decimals (7.5 h was being cut to 7 or 8); Bank/Pay status and paid hours added; clocking duration made decimal; "
                                         "T_TimeSheetList made safe to update (one row per person per week)."],
                ["People, jobs and clock history", "Workers linked to their contacts; missing employee and job-site contacts added; historical clock workers registered; "
                                                   "the 6,549 historical clock punches copied into the clocking tables; PINs stored securely on app users."],
                ["Service items", "The seven workbook items that had no Access row were added (CNC, Vinyl, Shop Work, Training, Miscellaneous, Admin, Cold Calling)."],
                ["Quote follow-ups", "Customer answers and the Do Not Contact flag on T_Inquiry; the follow-up schedule, settings and send log tables; "
                                     "email rules, templates, mailboxes, settings, outbox and encrypted passwords."],
                ["Time off (PTO)", "Joining date, probation days and earlier service on contacts; the time-off log, its lookups, balances and policy; the 61 absences and "
                                   "the 2026 balances loaded from the PTO Tracker; request, approval and confirmation fields."],
                ["Weekly timesheet and access levels", "T_Timesheet_Weeks (submit, reopen, lock); T_Timesheet_AccessRoles and T_Timesheet_AccessUsers (who may view or edit what)."],
                [f"Latest ({VERSION})", "Revoked time-off status; Holiday pay and other missing service items; "
                                        "company holidays kept in T_Email_Settings."]],
               [1.7, 5.4]), Spacer(1, 2)]

    # 3. new tables
    s += [p("3. Tables added", H2)]
    rows = [["Table", "Area", "What it holds", "Columns"]]
    for name, cols in tables:
        area, what = PURPOSE.get(name, ("", ""))
        rows.append([f"<b>{name}</b>", area, what, ", ".join(cols)])
    rows.append(["<b>T_HubSchema</b>", "Hub", "One row per applied upgrade version (the last row is 11)", "SchemaVersion, AppliedOn, AppliedBy, Remarks"])
    s += [grid(rows, [1.55, 0.7, 2.0, 2.85], mono_cols=(3,))]

    # 4. columns on existing tables
    s += [p("4. Columns added or changed on tables you already had", H2),
          grid([["Table", "Column", "Change", "Why"],
                ["T_AppUsers", "PinHash, PinSetAt, IsDisabled, MustChangePin", "added", "PINs stored securely; accounts can be switched off"],
                ["T_AppUsers", "Access", "widened to TEXT(20)", "the role name Shop_Superviser did not fit"],
                ["T_TimeSheetDetails", "Time_Sunday ... Time_Saturday, Activity_Total (8 columns)", "whole number to DOUBLE", "7.5 hours was stored as 7 or 8"],
                ["T_TimeSheetDetails", "Status TEXT(10), Paid_Hours DOUBLE", "added", "Bank/Pay state; paid hours"],
                ["T_TimeSheetClocking", "Duration", "to DOUBLE", "same reason"],
                ["T_TimeSheetList", "EmpID_YY_WK", "key rebuilt, unique index idx_tsl_key (cleanup)", "one row per person per week; unfixable rows are listed for review"],
                ["T_Contacts", "Joining Date, Probation Days, Previous Service Years", "added", "PTO is earned by years of service"],
                ["T_Inquiry", "Customer_Response_A, Customer_Response_B, Customer_Response_Date, Do_Not_Contact, Recipient_Email, Duplicate_Of", "added", "what a customer answered on the follow-up page; the unsubscribe flag; a quote copied for another recipient (who it goes to, and which quote it came from)"],
                ["T_Timeoff_logs (older copy only)", "ApprovalStatus_ID, ApprovalDate, Approved_by, Request_ID", "added", "approval tracking; days of one request share Request_ID (a new copy has them from the start)"]],
               [1.35, 2.55, 1.35, 1.85])]

    # 5. rows
    s += [p("5. Lookup rows added", H2),
          grid([["Table", "Rows"],
                ["T_Timeoff_AbsenceType", "Approved, Partial Day"],
                ["T_Timeoff_Type", "PTO, Sick, Autho. Absence, Unpaid"],
                ["T_Timeoff_ApprovalStatus", "1 Pending, 2 Approved, 3 Declined, 4 Revoked (do not renumber)"],
                ["T_Timeoff_Policy", "PTO_Hours_Per_Year_Of_Service 10, PTO_Cap_Hours 120, PTO_Accrual_Base_Hours 2000, Sick_Hours_Per_Year 16, Sick_Wait_Days 90, "
                                     "Carry_Forward_Cap_Hours (blank), Approver_Name (blank); you can add Holiday_Hours_Per_Period (the Hub uses 8) and PTO_Notice_Hours (48) if you want to change them"],
                ["T_TimeSheetServiceItems", "CNC, Vinyl, Loading-Unloading (FAB); Shop Work, Training, Miscellaneous (OHD); Admin, Cold Calling (ADM); Holiday pay (TOF). "
                                            "Only the ones that are missing are added"],
                ["T_Email_AlertRules", "one row per alert, with no recipients until you set them (includes timesheet submitted / reopened / not submitted and time off revoked)"]],
               [1.9, 5.2])]

    # 6. data copied once
    s += [p("6. Data copied in once", H2),
          grid([["What", "Where", "Rows"],
                ["Historical clock punches", "T_TimeSheetClocking and T_EmployeeClocking", "6,549"],
                ["Absences already taken (from the PTO Tracker), all Approved", "T_Timeoff_logs", "61"],
                ["2026 beginning balances and hours worked", "T_Timeoff_Balances", "6 people"],
                ["Employee contacts for Chris, Douglas, Jesse, Jordon, Emanuel and the clock-only workers", "T_Contacts", "as listed in the upgrade report"],
                ["Job-site contacts the workbook uses that Access lacked (for example High Point NC)", "T_Contacts", "as listed in the upgrade report"],
                ["Access levels from the client's permission workbook", "T_Timesheet_AccessRoles", "84"]],
               [3.6, 2.4, 1.1])]

    # 7. later, by the Hub
    s += [p("7. What the Hub writes later (no action needed)", H2),
          p("Time-off requests and decisions (<b>T_Timeoff_logs</b>, including the Revoked status when a worker gives back approved days); the January balance rollover and "
            "confirmations (<b>T_Timeoff_Balances</b>); the email, settings, follow-up and outbox tables as they are used; weekly submit and reopen "
            "(<b>T_Timesheet_Weeks</b>); service items the worker list offers that Access lacks (<b>T_TimeSheetServiceItems</b>). Changes you make by hand in these tables reach the Hub within about a minute. "
            "Times in the follow-up and outbox tables are UTC.", BODY)]

    # 8. apply & check
    s += [p("8. Apply and check", H2),
          p("Close the database and stop the Hub. Run <b>upgrade_database.bat</b>, choose <b>1</b> to preview, then <b>2</b> to apply. It ends with "
            "<i>Verified: the database needs no further changes</i>; the backup stays next to the database (copy it back to undo everything). Then run "
            "<b>link_timeoff_tables.ps1</b> so the new tables appear in the front-end, and start the Hub. Quick check in Access (Query Design, SQL view):", BODY),
          p("SELECT MAX(SchemaVersion) FROM T_HubSchema;   -- 11<br/>SELECT COUNT(*) FROM T_Timeoff_ApprovalStatus;   -- 4 (Pending, Approved, Declined, Revoked)<br/>"
            "SELECT COUNT(*) FROM T_TimeSheetServiceItems WHERE ServiceItem = 'Holiday pay';   -- 1", MONO)]

    doc.build(s, onFirstPage=page, onLaterPages=page)


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent.parent / "docs" / "Access_Database_Changes_Day1_to_Latest.pdf"
    build(out)
    print(out)
