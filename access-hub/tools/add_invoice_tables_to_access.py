"""
Add the invoice tables to the Access BACK END (DBMS_be.accdb, the file with the data, not the front end with the forms).

The Hub's Invoice page keeps its invoices in Access. Nothing for invoices exists there yet, so this tool creates, once:

  T_Invoices         one row per invoice (deposit, final or credit card): job, number, date, bill-to, ship-to, amounts, status
  T_InvoiceLines     the lines of each invoice (qty, description, unit price, amount)
  T_InvoicePayments  payments received for a job (date, amount, reference); never any card or bank details
  T_ShippingPackages the crates / packages of a job (type, size, weight, freight class, NMFC), from the client's "Invoice Table Format" workbook

and the columns of that workbook's Invoice Documents sheet that T_Invoices lacked (product type, payment terms, deposit percent, validity,
payment methods, QuickBooks number and date, shipping agent / company / quote / ship date / BOL / tracking, automatic reminder), added to a
T_Invoices that already exists without touching a row. Pick-lists T_Invoice_PaymentMethod, T_Invoice_ProductType and T_Shipping_PackageType
are seeded, and the freight terms the workbook lists (FOBO, FOBD, FP, FC, TPB) are added to T_Freight_Terms when that table is there.

and adds, when missing, the 'Invoice Documents' folder row to T_Directory (where the invoice PDFs are filed) and the invoice
settings to T_Hub_Settings (card fee 3.4 % + $0.30, freight mark-up 15 %, invoice number suggestion on, company header). Anything
already there is left exactly as it is, so it is safe to run twice.

  python add_invoice_tables_to_access.py --be "Z:\\Database\\DBMS_be.accdb"

Close Access on that file first (every PC) and stop the Hub: the tool refuses to run while anyone has the file open. A copy
DBMS_be.backup-<time>-invoices.accdb is made next to the file before anything changes. Needs Python 3 with the pyodbc package and the
Microsoft Access ODBC driver. No Python on the PC? Upgrade-Database.exe (Database Changes) does the same work as one of its steps. Exit code 0 when everything is in place, 1 when it could not run.
"""
from __future__ import annotations

import argparse
import datetime as dt
import shutil
import sys
from pathlib import Path

try:
    import invoice_defaults as defaults            # the delivery folder holds it beside this tool
except ImportError:                                # from the source tree it is one folder up
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import invoice_defaults as defaults

DRIVER = "Microsoft Access Driver (*.mdb, *.accdb)"
AUDIT = "[DateCreated] DATETIME, [DateModified] DATETIME, [CreatedBy] TEXT(60), [ModifiedBy] TEXT(60)"
# Access ODBC refuses DECIMAL(p,s) in DDL, so every amount, quantity and percentage is CURRENCY: four fixed decimals, exact.
# Columns of the client's workbook (sheet Invoice Documents) that T_Invoices did not have. Everything else on that sheet is already here under
# another name or worked out: Project ID = Inquiry_ID, Billing ID = BillTo_ID, Shipping ID = ShipTo_ID, Invoice Amount = TotalDue,
# Tax-Total = TaxAmount, credit card variable / fixed / total fee = CCPercent / CCFixed / CCCharge, Shipping Billed Amount = FreightBilled,
# payment date / amount / transaction reference = T_InvoicePayments, the two remaining balances are worked out from the payments.
INVOICE_EXTRA = [
    ("Customer_ID", "INTEGER"), ("Shipping_Package_ID", "INTEGER"), ("Product_Type", "TEXT(30)"), ("Payment_Terms_ID", "INTEGER"), ("Payment_Terms", "TEXT(100)"),
    ("Project_Total", "CURRENCY"), ("Deposit_Percent", "CURRENCY"), ("Validity", "TEXT(30)"), ("Expiry_Date", "DATETIME"),
    ("Allowed_Payment_Methods", "TEXT(255)"), ("Used_Payment_Method", "TEXT(30)"), ("QB_Invoice_No", "TEXT(50)"), ("QB_Invoice_Date", "DATETIME"),
    ("Shipping_Agent", "TEXT(100)"), ("Shipping_Comp", "TEXT(100)"), ("Shipping_Quote_Amount", "CURRENCY"), ("Ship_Date", "DATETIME"),
    ("BOL_No", "TEXT(50)"), ("Tracking_Number", "TEXT(100)"), ("Send_Auto_Reminder", "YESNO"), ("Issued_On", "DATETIME"), ("Revision", "INTEGER"),
    # the project specification the Install Cover prints (workbook sheet Basics: Configuration, Finish, Frame, Panel, Sill, Glass, Installed By)
    ("Spec_Configuration", "TEXT(100)"), ("Spec_Finish", "TEXT(100)"), ("Spec_Frame_Type", "TEXT(100)"), ("Spec_Panel_Type", "TEXT(100)"),
    ("Spec_Sill_Type", "TEXT(100)"), ("Spec_Glass_Type", "TEXT(100)"), ("Installed_By", "TEXT(100)"),
]
_EXTRA_SQL = ", " + ", ".join(f"[{n}] {t}" for n, t in INVOICE_EXTRA)
PAYMENT_EXTRA = [("Pay_Method", "TEXT(30)")]       # the payment log's "Check or ACH" column
EXTRA_COLUMNS = {"T_Invoices": INVOICE_EXTRA, "T_InvoicePayments": PAYMENT_EXTRA}
TABLES = [
    ("T_Invoices",
     "[ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Inquiry_ID] INTEGER, [InvoiceType] TEXT(20), [Invoice_No] TEXT(50), "
     "[Invoice_Date] DATETIME, [BillTo_ID] INTEGER, [ShipTo_ID] INTEGER, [Attention] TEXT(255), [ProjectLine1] TEXT(255), "
     "[ProjectLine2] TEXT(255), [ProjectLine3] TEXT(255), [Customer_PO] TEXT(255), [ShipVia] TEXT(100), [FreightTerms] TEXT(100), "
     "[Subtotal] CURRENCY, [NonTaxable] CURRENCY, [TaxState] CURRENCY, [TaxCounty] CURRENCY, [TaxDistrict] CURRENCY, "
     "[TaxAmount] CURRENCY, [FreightCost] CURRENCY, [FreightMarkup] CURRENCY, [FreightBilled] CURRENCY, [PreviousPayments] CURRENCY, "
     "[CCPercent] CURRENCY, [CCFixed] CURRENCY, [CCCharge] CURRENCY, [TotalDue] CURRENCY, [Notes] MEMO, [Status] TEXT(20), " + AUDIT + _EXTRA_SQL,
     [("idx_T_Invoices_job", "[Inquiry_ID]"), ("uq_T_Invoices_no", "[Invoice_No]", True)]),   # unique: the last line of defence for the number check
    ("T_InvoiceLines",
     "[ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Invoice_ID] INTEGER NOT NULL, [Item_No] INTEGER, [Qty] CURRENCY, "
     "[Description] MEMO, [Unit_Price] CURRENCY, [Amount] CURRENCY, [Notes] MEMO",
     [("idx_T_InvoiceLines_invoice", "[Invoice_ID]")]),
    ("T_InvoicePayments",
     "[ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Inquiry_ID] INTEGER NOT NULL, [Invoice_ID] INTEGER, [Pay_Date] DATETIME, "
     "[Amount] CURRENCY, [Reference] TEXT(255), [Pay_Method] TEXT(30), " + AUDIT,
     [("idx_T_InvoicePayments_job", "[Inquiry_ID]")]),
    # sheet "Shipping Package Details": one row per crate or package of a job. SUB is kept as the workbook has it (its meaning is not written down).
    ("T_ShippingPackages",
     "[ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Inquiry_ID] INTEGER, [Number] INTEGER, [PackageType] TEXT(30), [Length] CURRENCY, "
     "[Width] CURRENCY, [Height] CURRENCY, [Weight] CURRENCY, [FreightClass] TEXT(20), [Density] CURRENCY, [NMFC] TEXT(30), "
     "[SpecialService] TEXT(100), [DensityRoundDown] CURRENCY, [LengthOver96] YESNO, [RoundedClass] TEXT(20), [Sub] TEXT(30), " + AUDIT,
     [("idx_T_ShippingPackages_job", "[Inquiry_ID]")]),
]
# Pick-lists for the card's Ship via / Freight terms boxes (from the client's workbook, sheet Basics). Seeded once, then the client edits them in Access.
LIST_TABLES = {
    "T_Invoice_ShipVia": ["Common Carrier", "FedEx Freight", "Customer Pickup", "Delivery", "Will-Call", "UPS Ground", "UPS NDA", "UPS 2nd Day"],
    "T_Invoice_ShipTerms": ["Prepaid and Add", "Collect", "N/A"],
    # from the "Invoice Table Format" workbook
    "T_Invoice_PaymentMethod": ["ACH", "Check", "Cash", "Credit Card", "Debit Card", "Website"],
    "T_Invoice_ProductType": ["Parts", "Service"],
    "T_Shipping_PackageType": ["Panel", "Framing", "Glass", "Hardware"],
}
# Freight terms the workbook lists that the client's own T_Freight_Terms (IncoTerms, Description) lacks. Only missing ones are added; nothing is changed or removed.
FREIGHT_TERMS = [("FOBO", "Free On Board Origin"), ("FOBD", "Free On Board Destination"), ("FP", "Freight Prepaid"),
                 ("FC", "Freight Collect"), ("TPB", "Third-Party Billing")]
LINKS = [("T_InvoiceLines", "fk_invoicelines_invoice", "Invoice_ID"), ("T_InvoicePayments", "fk_invoicepayments_invoice", "Invoice_ID")]
DIRECTORY = ("Invoice Documents", r"Z:\Database\Invoice")
SETTINGS = [("invoice_cc_percent", "3.4"), ("invoice_cc_fixed", "0.30"), ("invoice_freight_markup", "15"),
            ("invoice_suggest_number", "on"),
            ("invoice_company_header", r"Chicago BiFold\n2640 Condit St. - Highland, IN 46322\n(708) 532-4365 - www.chicagobifold.com"
                                       r"\nFax (219) 315-0196 - info@chicagobifold.com")] + list(defaults.SETTINGS)
# The rules the client edits in Access: (table, column DDL, insert columns, starting rows from invoice_defaults). Seeded only into an empty table.
_GEN = [(a, b) for a, b in defaults.FREIGHT_GENERIC]
RULE_TABLES = [
    ("T_Invoice_Types", "[Name] TEXT(30), [Behaves_As] TEXT(20), [Pdf_Title] TEXT(60), [Sort_Order] INTEGER", ("Name", "Behaves_As", "Pdf_Title", "Sort_Order"),
     [(n, b, t, i) for i, (n, b, t) in enumerate(defaults.TYPES, 1)]),
    ("T_Invoice_Statuses", "[Name] TEXT(30), [Role] TEXT(20), [Sort_Order] INTEGER", ("Name", "Role", "Sort_Order"),
     [(n, r, i) for i, (n, r) in enumerate(defaults.STATUSES, 1)]),
    ("T_Invoice_StatusFlow", "[From_Status] TEXT(30), [To_Status] TEXT(30)", ("From_Status", "To_Status"), list(defaults.STATUS_FLOW)),
    ("T_Freight_Generic", "[From_Density] DOUBLE, [Freight_Class] DOUBLE", ("From_Density", "Freight_Class"), _GEN),
    ("T_Freight_Class_Rows", "[Density] INTEGER, [Door_Class] DOUBLE, [Frame_Class] DOUBLE, [Glass_Over_Class] DOUBLE, [Glass_Under_Class] DOUBLE, "
     "[Door_Sub] INTEGER, [Frame_Sub] INTEGER, [Glass_Over_Sub] INTEGER, [Glass_Under_Sub] INTEGER",
     ("Density", "Door_Class", "Frame_Class", "Glass_Over_Class", "Glass_Under_Class", "Door_Sub", "Frame_Sub", "Glass_Over_Sub", "Glass_Under_Sub"),
     list(defaults.FREIGHT_ROWS)),
    ("T_NMFC_Items", "[Package_Type] TEXT(30), [NMFC] TEXT(20), [Description] TEXT(100), [Class_Rule] TEXT(10)", ("Package_Type", "NMFC", "Description", "Class_Rule"),
     list(defaults.NMFC_ITEMS)),
    ("T_Invoice_FieldHelp", "[Field_Key] TEXT(40), [Help_Text] MEMO", ("Field_Key", "Help_Text"), sorted(defaults.HELP.items())),
]
USER = "Invoice tables tool"


def connect(path: Path, exclusive: bool = False):
    import pyodbc
    return pyodbc.connect(f"DRIVER={{{DRIVER}}};DBQ={path};" + ("Exclusive=1;" if exclusive else ""), autocommit=True)


def _has_duplicates(cur, table: str, col: str) -> bool:
    return bool(cur.execute(f"SELECT COUNT(*) FROM (SELECT {col} FROM [{table}] WHERE {col} IS NOT NULL GROUP BY {col} HAVING COUNT(*) > 1)").fetchone()[0])


def _seeded_by_client(cur, name: str, values) -> bool:
    """True when the list holds values that are not ours: the client edited it, so it is left alone."""
    return any(r[0] not in values for r in cur.execute(f"SELECT [Name] FROM [{name}]").fetchall())


def table_exists(conn, name: str) -> bool:
    return any(True for _ in conn.cursor().tables(table=name, tableType="TABLE"))


def in_use(path: Path) -> str:
    """Why the file cannot be changed now ('' when it can): a lock file with users in it, or Access / the Hub holding it open."""
    for sfx in (".laccdb", ".ldb"):
        lock = path.with_suffix(sfx)
        if lock.exists() and lock.stat().st_size > 0:
            return f"{lock.name} shows the database is open. Close Access on every PC and stop the Hub, then run this again."
    try:
        connect(path, exclusive=True).close()
    except Exception as e:  # noqa: BLE001 - someone holds the file, or it is not an Access file
        return f"The database could not be opened on its own ({e}). Close Access on every PC and stop the Hub, then run this again."
    return ""


def apply(path: Path, log=print) -> int:
    """Create what is missing; returns how many things were added."""
    conn = connect(path)
    try:
        return apply_to(conn, log)
    finally:
        conn.close()


def apply_to(conn, log=print, write: bool = True) -> int:
    """The work on an open connection (the Upgrade-Database tool calls this too). write=False only reports what would be added."""
    added, would = 0, ("" if write else "would ")
    cur = conn.cursor()

    def run(sql, *params):
        if write:
            cur.execute(sql, *params)

    for name, columns, indexes in TABLES:
        have_table = table_exists(conn, name)
        if have_table:
            log(f"ok      {name} already exists")
        else:
            run(f"CREATE TABLE [{name}] ({columns})")
            log(f"{would}CREATE  {name}")
            added += 1
        have = {r.index_name for r in cur.statistics(name) if r.index_name} if have_table else set()   # each index on its own, so a rerun retries a missing one
        for idx, col, *unique in indexes:
            if idx in have:
                continue
            if unique and have_table and _has_duplicates(cur, name, col):
                log(f"skip    {idx}: two invoices already share a number; fix them in Access, then run this again")
                continue
            run(f"CREATE {'UNIQUE ' if unique else ''}INDEX [{idx}] ON [{name}] ({col})")
            log(f"{would}INDEX   {idx}")
            added += 1
    for table, extra in EXTRA_COLUMNS.items():       # a T_Invoices made by an earlier version gets the workbook's columns, rows untouched
        if not table_exists(conn, table):
            continue
        have_cols = {r.column_name.lower() for r in cur.columns(table=table)}
        for col, typ in extra:
            if col.lower() not in have_cols:
                run(f"ALTER TABLE [{table}] ADD COLUMN [{col}] {typ}")
                log(f"{would}COLUMN  {table}.{col}")
                added += 1
    if table_exists(conn, "T_Invoices"):             # the workbook's status words replace Draft / Issued / Paid (rows already saved keep their meaning)
        for old, new in (("Draft", "Pending"), ("Issued", "Pending"), ("Paid", "Paid in Full")):
            n = cur.execute("SELECT COUNT(*) FROM [T_Invoices] WHERE [Status] = ?", (old,)).fetchone()[0]
            if n:
                run(f"UPDATE [T_Invoices] SET [Status] = '{new}' WHERE [Status] = '{old}'")
                log(f"{would}STATUS  {n} invoice(s) {old} -> {new}")
                added += 1
    for table, fk, col in LINKS:      # a line or payment must belong to a real invoice (no orphans after a delete)
        have_table = table_exists(conn, table)
        if have_table and fk in {r.index_name for r in cur.statistics(table) if r.index_name}:
            continue
        if have_table and cur.execute(f"SELECT COUNT(*) FROM [{table}] WHERE [{col}] IS NOT NULL AND [{col}] NOT IN (SELECT [ID] FROM [T_Invoices])").fetchone()[0]:
            log(f"skip    {fk}: {table} has rows of no invoice; remove them in Access, then run this again")
            continue
        run(f"ALTER TABLE [{table}] ADD CONSTRAINT {fk} FOREIGN KEY ([{col}]) REFERENCES [T_Invoices] ([ID])")
        log(f"{would}LINK    {table}.{col} -> T_Invoices.ID")
        added += 1
    for name, values in LIST_TABLES.items():
        have_table = table_exists(conn, name)
        if not have_table:
            run(f"CREATE TABLE [{name}] ([ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Name] TEXT(100))")
            log(f"{would}CREATE  {name}")
            added += 1
        count = cur.execute(f"SELECT COUNT(*) FROM [{name}]").fetchone()[0] if have_table else 0
        if count == 0:   # seed only an empty list: never re-add what the client deleted... or edited
            for v in values:
                run(f"INSERT INTO [{name}] ([Name]) VALUES (?)", (v,))
            log(f"{would}ADD     {len(values)} values in {name}")
            added += 1
        elif count < len(values) and write and not _seeded_by_client(cur, name, values):
            have_names = {r[0] for r in cur.execute(f"SELECT [Name] FROM [{name}]").fetchall()}
            for v in (v for v in values if v not in have_names):   # a run cut off part-way: finish the list
                run(f"INSERT INTO [{name}] ([Name]) VALUES (?)", (v,))
            log(f"ADD     the missing values in {name}")
            added += 1
    for name, ddl, cols, rows in RULE_TABLES:
        have_table = table_exists(conn, name)
        if not have_table:
            run(f"CREATE TABLE [{name}] ([ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, {ddl})")
            log(f"{would}CREATE  {name}")
            added += 1
        have_rows = [tuple(r) for r in cur.execute(f"SELECT {', '.join(f'[{c}]' for c in cols)} FROM [{name}]").fetchall()] if have_table else []
        want = [tuple(r) for r in rows]
        if have_rows and not (set(have_rows) <= set(want) and len(have_rows) < len(want)):
            log(f"ok      {name} already has rows (the client's own are kept)")      # edited by the client, or complete
            continue
        todo = [r for r in want if r not in set(have_rows)]        # an empty table gets everything; a run cut off part-way gets the rest
        for row in todo:
            run(f"INSERT INTO [{name}] ({', '.join(f'[{c}]' for c in cols)}) VALUES ({', '.join('?' * len(cols))})", row)
        log(f"{would}ADD     {len(todo)} rows in {name}" + (" (finishing an earlier run)" if have_rows else ""))
        added += 1
    if table_exists(conn, "T_Freight_Terms") and {"incoterms", "description"} <= {r.column_name.lower() for r in cur.columns(table="T_Freight_Terms")}:
        have_terms = {str(r[0]).strip().upper() for r in cur.execute("SELECT [IncoTerms] FROM [T_Freight_Terms]").fetchall()}
        for code, desc in FREIGHT_TERMS:
            if code not in have_terms:
                run("INSERT INTO [T_Freight_Terms] ([IncoTerms], [Description]) VALUES (?, ?)", (code, desc))
                log(f"{would}ADD     T_Freight_Terms {code}")
                added += 1
    else:
        log("skip    T_Freight_Terms (IncoTerms, Description) is not in this database, so the workbook's freight terms are not added")
    now = dt.datetime.now().replace(microsecond=0)
    if table_exists(conn, "T_Directory"):
        if cur.execute("SELECT COUNT(*) FROM [T_Directory] WHERE [Purpose] = ?", (DIRECTORY[0],)).fetchone()[0]:
            log(f"ok      T_Directory '{DIRECTORY[0]}' already set")
        else:
            run("INSERT INTO [T_Directory] ([Purpose], [Path]) VALUES (?, ?)", DIRECTORY)
            log(f"{would}ADD     T_Directory '{DIRECTORY[0]}' = {DIRECTORY[1]}")
            added += 1
    else:
        log("skip    T_Directory is not in this database (the Hub then files PDFs under Z:\\Database\\Invoice)")
    if table_exists(conn, "T_Hub_Settings"):
        for key, value in SETTINGS:
            if cur.execute("SELECT COUNT(*) FROM [T_Hub_Settings] WHERE [SettingName] = ?", (key,)).fetchone()[0]:
                log(f"ok      setting {key} already set")
                continue
            run("INSERT INTO [T_Hub_Settings] ([SettingName], [SettingValue], [DateCreated], [CreatedBy]) VALUES (?, ?, ?, ?)",
                (key, value, now, USER))
            log(f"{would}ADD     setting {key} = {value}")
            added += 1
    else:
        log("skip    T_Hub_Settings is not in this database (run the Database Changes tool first; the Hub uses the defaults)")
    return added


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--be", required=True, help="the back-end .accdb (DBMS_be.accdb, the one with the data)")
    ap.add_argument("--no-backup", action="store_true", help="do not copy the file first (tests only)")
    a = ap.parse_args(argv)
    src = Path(a.be)
    if not src.is_file():
        print(f"File not found: {src}")
        return 1
    why = in_use(src)
    if why:
        print(why)
        return 1
    if not a.no_backup:
        backup = src.with_name(f"{src.stem}.backup-{dt.datetime.now():%Y%m%d-%H%M%S}-invoices{src.suffix}")
        shutil.copy2(src, backup)
        print(f"Backup: {backup}")
    try:
        n = apply(src)
    except Exception as e:  # noqa: BLE001
        print(f"Could not finish: {e}\nRestore the backup file if the database looks wrong.")
        return 1
    print(f"Done: {n} change{'s' if n != 1 else ''} made." if n else "Done: everything was already in place.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
