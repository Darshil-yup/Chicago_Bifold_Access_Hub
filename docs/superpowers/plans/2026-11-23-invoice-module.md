# Invoice Module (v1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An owner-only **Invoices** page on the Hub dashboard to create, edit, print and track customer invoices for a job (deposit, final and credit card), with payments and job balances, stored in three new Access tables that a one-time tool adds to the back end.

**Architecture:** Same shape as Purchasing. Access is the record. Pure money and rule logic (Decimal only) lives in `invoice_rules.py`; `invoice_access.py` is the gateway (`AccessBackend` over ODBC, `MemoryBackend` for tests) and writes an invoice's header and lines in ONE transaction, worked-out amounts included. `tools/add_invoice_tables_to_access.py` creates `T_Invoices`, `T_InvoiceLines`, `T_InvoicePayments` (plus a `T_Directory` row and `T_Hub_Settings` rows) on the back end, once. A refreshed SQLite table `invoices` serves the list (with each job's outstanding balance); lines and payments are read live when a card opens. Routes under `/api/dashboard/invoices`; the page is `static/invoices.js` (+ `static/invoice_math.js`, the browser copy of the money rules, checked against Python by a test) with a section and a modal in `dashboard.html`.

**Tech Stack:** Python 3.10, FastAPI, pyodbc (Access ODBC driver), SQLite mirror, `decimal`, reportlab (already a dependency), pytest, Node (only to run the money-rule comparison test; skipped when absent), vanilla ES5-style JavaScript (no build step).

**Spec:** `docs/superpowers/specs/2026-11-23-invoice-module-design.md` (binding; section 8 lists the decisions made while planning). Template module: `docs/superpowers/plans/2026-11-22-purchasing-module.md` and its code (`purchasing_rules.py`, `purchasing_access.py`, `purchasing_documents.py`, `purchase_pdf.py`, `purchasing_routes.py`, `static/purchasing.js`). Client sources: `docs/product/NEXT-MODULES-PARTS-INVOICE-PURCHASING.md` and the workbooks `Invoice_Temp NEW.xlsx`, `2026-1116-02 - Parts (Thomas Door).xlsx`, `2026-0715-04 - Cuba City School.xlsx`.

## Global Constraints

- Repo root `D:\project\CHICAGO BIFOLD WEB`; Hub code in `access-hub/` (flat modules, flat `test_*.py`). Every test command runs **from `access-hub/`** as `..\.venv\Scripts\python.exe -m pytest <files> -q -p no:cacheprovider`.
- **Never write to `Z:`, the live share or any real database.** Unit tests use `MemoryBackend`, `tmp_path` folders and temp SQLite. The integration test copies `D:\HubDev\e2e\DBMS_be.e2e.accdb` into `tmp_path`, runs the tables tool on the COPY and works only on it; the original is only ever copied. The browser check uses its own scratch copy (Task 9).
- Owner rule: all data comes from Access. The invoice tables do NOT exist in Access: they are created only by `tools/add_invoice_tables_to_access.py` (backup first, skips what exists, refuses a file that is open, exit codes 0/1). Until it has run, every invoice call answers 503 `tables_missing` and the page says so.
- Every SQL identifier is bracketed (`[T_Invoices]`, `[Invoice_No]`, `[Contact Type]`) and every value is a `?` parameter. Never read `T_Contacts.[Password]`.
- **Money is Decimal everywhere in `invoice_rules` (never float)**, rounded half-up to cents; each line amount is rounded, then totals are summed from the rounded lines. Deposit = half the subtotal. Freight billed = cost x (1 + mark-up %), default mark-up 15 % from settings. **Tax is fields only**: state/county/district percentages (information) and a typed `tax_amount`; nothing is calculated; the rule sits in one replaceable function `invoice_rules.tax_amount()`. Invoice number suggestion = highest plain numeric number + 1 in one replaceable function `invoice_rules.suggest_invoice_no()`, switchable off by `invoice_suggest_number`. Card fee = fixed fee + percent (settings, defaults 3.4 % and $0.30, overridable per card invoice): billed = ROUND_UP((amount + fixed) / (1 - pct/100), 2 places), charge = billed - amount; the printed form shows the rate actually used.
- **No payment methods anywhere. Never store card or bank details.** Payments hold date, amount and reference only; the ACH and card forms print blank lines.
- Optimistic concurrency by `DateModified` (`ConflictError`). Header and lines are saved in ONE transaction with a `removed` id list: a line in Access that was neither sent nor removed is never deleted. Module-level `threading.Lock` around create and save.
- ACE read lag: the mirror keeps a newer local save and a row created in the last 60 s, hides a deleted row for 60 s (tombstone); on a 409 conflict the cache is refreshed only when Access's copy is not older than the cached one.
- Untouched fields are never sent: the browser compares each field with its own starting value (`dataset.start`); the server compares again (`_changed_only`). A stored lookup id in no list round-trips through an extra "(unknown)" option. Every write button is disabled while its request is pending.
- The list has chips for the three invoice types and **no type dropdown**, a "Search by field" panel (invoice no., customer, job/project, notes), a status dropdown and a date range; a zero amount shows as a dash in the list only.
- The card's modal markup sits **outside** every page section; `test_modal_layout.py` exempts `iv-modal-bg` like `pt-modal-bg` / `pu-modal-bg`.
- Files under `deploy/installer/module-src/resources/` must stay byte-identical to their sources (`templates/dashboard.html`, `templates/_hubnav.html`, `static/hub.css`, `static/invoices.js`, `static/invoice_math.js`).
- Edit existing files with an editor that keeps their line endings (`dashboard.html`, `_hubnav.html`, `hub.css`, `mirror/store.py`, `mirror/refresh.py`, `test_mirror_refresh.py`, `test_modal_layout.py` are CRLF; `main.py` is LF); do not rewrite them through a script.
- **No git commits anywhere in this plan** (owner rule: commit only when asked). Leave changes uncommitted and report the file list.
- No placeholders, no `TODO` left in code.

## File Structure

| File | Responsibility |
|---|---|
| Create `access-hub/invoice_rules.py` | Fields, cleaning, required checks, Decimal money (line, subtotal, deposit, freight, typed tax, card fee, totals), number suggestion, status rules, job balance, settings, names, tax notice, drafts, PDF filing path. Pure. |
| Create `access-hub/tools/add_invoice_tables_to_access.py` | One-time tool: backup, create the three tables and their indexes, the `T_Directory` row and the `T_Hub_Settings` rows; refuses an open file. Self-contained (pyodbc only) so it runs from the delivery folder. |
| Create `access-hub/invoice_access.py` | Gateway: row decode, readers and lookup SQL for the refresh, `AccessBackend`, `MemoryBackend`, service functions (create, save header + lines, delete, references, payments, settings, next number). |
| Modify `access-hub/mirror/store.py` | Table `invoices`; replace (keep-newer, grace, tombstone), upsert, remove, get, numbers, job rows, job balance, list, type counts. |
| Modify `access-hub/mirror/refresh.py`, `access-hub/test_mirror_refresh.py` | `refresh_invoices`; registered in `refresh_all` after `purchasing`, isolated like every stage. |
| Create `access-hub/invoice_documents.py` | The "Invoice Documents" folder (T_Directory, `INVOICE_DOC_DIR_OVERRIDE`), reusing the Purchasing folder helpers. |
| Create `access-hub/invoice_pdf.py` | The printable invoice (deposit / final / card), blank ACH page, blank card form on card invoices. |
| Create `access-hub/invoice_routes.py`; modify `access-hub/main.py` | REST under `/api/dashboard/invoices`; router include; cache-buster entries. |
| Create `access-hub/static/invoice_math.js`, `access-hub/static/invoices.js` | Browser money rules (same as Python) and the page script. |
| Modify `access-hub/templates/_hubnav.html`, `templates/dashboard.html`, `static/hub.css`, `test_modal_layout.py` | Nav entry after Purchasing, section, modal, router and page title, styles, modal exemption. |
| Copy to `deploy/installer/module-src/resources/` | `templates/dashboard.html`, `templates/_hubnav.html`, `static/hub.css`, `static/invoices.js`, `static/invoice_math.js`. |
| Create `.claude/dev-hub-invoices.bat`; modify `.claude/launch.json` | Scratch Hub for the browser check (port 8191), tables tool pre-run on its own copy. |
| Create `deploy/installer/delivery/INVOICE-TABLES-README.md` | Client instructions for the tables tool. |
| Tests | `test_invoice_rules.py`, `test_invoice_access.py`, `test_invoice_access_db.py`, `test_invoice_mirror.py`, `test_invoice_documents.py`, `test_invoice_pdf.py`, `test_invoice_routes.py`, `test_invoice_export.py`, `test_invoice_page.py` (87 tests) |
| Docs | `docs/operations/CONFIGURATION-REFERENCE.md`, `docs/api/API-REFERENCE.md` (regenerated), `CHANGELOG.md`, `docs/ROADMAP.md` |

Facts the code relies on (checked on a copy of the scratch back end, 2026-11-23):
- ACE ODBC **refuses `DECIMAL(p,s)` in DDL** ("Syntax error in field definition", with or without `ExtendedAnsiSQL=1`). `CURRENCY` works and round-trips Python `Decimal` exactly with four decimals (`Decimal('29.5800')`, `Decimal('-0.0049')`, `Decimal('1234567.1234')`), so every amount, quantity and percentage column is `CURRENCY`. `COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY`, `INTEGER`, `TEXT(n)`, `MEMO` (5,000 characters stored), `DATETIME` and `CREATE INDEX` all work. `SELECT @@IDENTITY` returns the new ID on the same connection.
- `conn.autocommit = False` raises HY011 once a statement has run on the connection: set it first (the gateway does).
- Opening the file with `Exclusive=1` fails while another connection holds it: the tool uses that as its "file is open" test (plus a non-empty `.laccdb`).
- `T_Hub_Settings` (`SettingName`, `SettingValue`, `DateCreated`, `DateModified`, `CreatedBy`, `ModifiedBy`) exists on the scratch copy; `T_Directory` (`ID`, `Purpose`, `Path`) has no "Invoice Documents" row yet; `T_TaxExemptionStatus` columns are `ID`, `Excemption_Status` (sic) with 1 "Non Excempt", 2 "Illinois Tax Excempt" ...; `T_Contacts.[Tax Status]` reads as the status id.
- Jobs: `T_Inquiry.Inquiry_ID`, job name = the project contact's Company, customer = `T_Inquiry.Customer_ID` (the Purchasing `Q_Job_List` inline, plus the customer id); bill-to / ship-to candidates = contacts whose `Contact Type` is `Customer...`, `Company-...` or `Job-...` (3,276 on the scratch copy).
- Workbook numbers (cached values): Thomas Door subtotal 155.04 (2 x 29.58 + 2 x 47.94), freight 24 (mark-up 0), final 179.04, card billed 185.66 / charge 6.62, deposit would be 77.52. Cuba City School subtotal 61,692.42 (one lump-sum line, qty "-"), deposit 30,846.21, received 31,034.21, final due 30,658.21, card billed 31,737.59 / charge 1,079.38. The workbook's Invoice (CC) sheet forgets the previous payments (prints 62,771.80); the Hub does not copy that (spec section 2, error 5).

---

### Task 1: `invoice_rules.py` (pure rules, Decimal money)

**Files:**
- Create: `access-hub/invoice_rules.py`
- Test: `access-hub/test_invoice_rules.py`

**Interfaces:**
- Consumes: `contact_documents.sanitize_name(raw) -> str`, `contact_documents.BadName`, `purchasing_rules.parse_date(v) -> datetime | None`.
- Produces: constants `DEPOSIT, FINAL, CARD = "Deposit", "Final", "Credit Card"`, `TYPES`, `STATUSES = ("Draft", "Issued", "Paid", "Void")`, `NEXT_STATUS`, `LOCKED_EDITABLE`, `DEFAULT_SHIP_VIA = "Will-Call"`, `COMPANY_HEADER`, `SETTINGS` (T_Hub_Settings name -> (key, default)), `FIELDS`, `COMPUTED`, `LINE_FIELDS`, `PAYMENT_FIELDS`, `KEYS`, `COLUMN_OF` (header + computed), `KIND`, `LINE_KEYS = ["qty", "description", "unit_price", "notes"]`, `LINE_COLUMN_OF` (adds `item_no`, `amount`), `LINE_KIND`, `PAYMENT_KEYS`, `PAYMENT_COLUMN_OF`, `PAYMENT_KIND`, `MONEY_KINDS`, `REQUIRED`, `InvoiceError(fields)`; money `dec(v) -> Decimal | None`, `money(v) -> Decimal`, `line_amount(qty, unit_price) -> Decimal | None`, `subtotal(lines) -> Decimal`, `deposit_due(sub) -> Decimal`, `freight_billed(cost, markup_percent) -> Decimal`, `tax_amount(values) -> Decimal` (replaceable), `card_fee(amount, percent, fixed) -> (billed, charge)`, `card_rate(values) -> (percent, fixed)`, `totals(invoice_type, values, lines) -> dict` (keys `subtotal freight_billed tax_amount before_tax after_tax previous_payments cc_charge total_due`), `computed(invoice_type, values, lines) -> dict` (keys `subtotal freight_billed cc_charge total_due`), `job_balance(invoices, received) -> {"invoiced", "received", "outstanding"}`; checks `clean(payload)`, `clean_line(payload)`, `clean_payment(payload)`, `check_required(values, *, partial=False)`, `check_line(values, *, new)`, `check_payment(values)`, `check_status(old, new)`, `check_locked(current, changed, lines_changed)`; numbers `suggest_invoice_no(existing, enabled=True) -> str` (replaceable), `find_duplicates(invoice_no, rows, exclude_id=None)`; `settings(raw) -> dict` (keys `cc_percent cc_fixed freight_markup suggest_number company_header`), `name_maps(look)`, `with_names(row, maps)` (adds `job job_no customer ship_to`), `tax_notice(tax_status, statuses) -> str`, `deposit_draft(job, look_contacts, cfg, number, today) -> dict`, `final_draft(deposit, lines, received, cfg, number, today, card=False) -> dict`, `pdf_path(root, customer, invoice_date, invoice_no, project) -> Path`.
- API keys (header): `inquiry_id invoice_type invoice_no invoice_date bill_to_id ship_to_id attention project_line1 project_line2 project_line3 customer_po ship_via freight_terms non_taxable tax_state tax_county tax_district tax_amount freight_cost freight_markup previous_payments cc_percent cc_fixed notes status`; stored and computed: `subtotal freight_billed cc_charge total_due`. Percentages are plain percent numbers (15 = 15 %). Lines: `qty description unit_price notes` (+ `item_no amount`). Payments: `inquiry_id invoice_id pay_date amount reference`.

- [ ] **Step 1: Write the failing test**

```python
﻿# access-hub/test_invoice_rules.py
"""The workbook's own numbers (Invoice_Temp NEW.xlsx formulas; cached values of the Thomas Door and Cuba City School job files)."""
from datetime import date, datetime
from decimal import Decimal as D
from pathlib import Path

import pytest

import invoice_rules as rules

# Thomas Door (2026-1126-02): 2 x 29.58 (29 + 2 %) and 2 x 47.94 (47 + 2 %), freight 24 with no mark-up, final invoice 50720
THOMAS = [{"qty": 2, "description": "Bifold Lever Handle in C2 Finish", "unit_price": 29.58},
          {"qty": 2, "description": "Bifold Twinbolt Lock Mechanism", "unit_price": 47.94}]
# Cuba City School (2026-0715-04 Rev 2): three door lines without a price and one lump-sum line (qty '-') of 61,692.42;
# deposit invoice 50714 received 31,034.21
CUBA = [{"qty": 1, "description": "6-Panel BiFold Opening; Elev. 1"}, {"qty": 1, "description": "6-Panel BiFold Opening; Elev. 2"},
        {"qty": 1, "description": "6-Panel BiFold Opening; Elev. 3"}, {"qty": None, "description": "Lump sum", "unit_price": "61692.42"}]


def test_thomas_door_final_and_card_invoice_match_the_workbook():
    t = rules.totals(rules.FINAL, {"freight_cost": 24, "freight_markup": 0}, THOMAS)
    assert (t["subtotal"], t["freight_billed"], t["before_tax"], t["after_tax"], t["total_due"]) == \
        (D("155.04"), D("24.00"), D("179.04"), D("179.04"), D("179.04"))
    c = rules.totals(rules.CARD, {"freight_cost": 24, "freight_markup": 0, "cc_percent": 3.4, "cc_fixed": 0.30}, THOMAS)
    assert (c["cc_charge"], c["total_due"]) == (D("6.62"), D("185.66"))          # Basics R8 185.66, R9 6.62
    assert rules.deposit_due(t["subtotal"]) == D("77.52")                       # Basics C12


def test_cuba_city_school_deposit_final_and_card_match_the_workbook():
    dep = rules.totals(rules.DEPOSIT, {}, CUBA)
    assert (dep["subtotal"], dep["total_due"]) == (D("61692.42"), D("30846.21"))   # Deposit Inv H25, H28
    fin = rules.totals(rules.FINAL, {"previous_payments": "31034.21", "freight_markup": 15}, CUBA)
    assert (fin["freight_billed"], fin["total_due"]) == (D("0.00"), D("30658.21"))  # no freight cost; Final Inv H30
    card = rules.totals(rules.CARD, {"previous_payments": "31034.21", "cc_percent": "3.4", "cc_fixed": "0.30"}, CUBA)
    # Basics R8/R9 work the fee on the amount due (30,658.21). The workbook's Invoice (CC) sheet then forgets the deposit
    # (total due 62,771.80); the Hub keeps the previous payments: 30,658.21 + 1,079.38.
    assert (card["cc_charge"], card["total_due"]) == (D("1079.38"), D("31737.59"))


def test_freight_mark_up_and_the_typed_tax_flow_into_the_totals():
    assert rules.freight_billed(100, 15) == D("115.00") and rules.freight_billed("10.01", 15) == D("11.51")
    assert rules.freight_billed(None, 15) == D("0.00")
    t = rules.totals(rules.FINAL, {"freight_cost": 100, "freight_markup": 15, "tax_amount": "12.345", "tax_state": 6.25,
                                   "previous_payments": 50}, [{"qty": 1, "unit_price": 100}])
    assert (t["before_tax"], t["tax_amount"], t["after_tax"], t["total_due"]) == (D("215.00"), D("12.35"), D("227.35"), D("177.35"))
    assert rules.tax_amount({"tax_state": 6.25, "tax_county": 0.75, "tax_district": 0.5}) == D("0.00")   # percentages calculate nothing


def test_rounding_is_half_up_per_line_then_summed():
    lines = [{"qty": 3, "unit_price": "0.335"}, {"qty": 3, "unit_price": "0.335"}, {"qty": "-1.5", "unit_price": "0.5"}]
    assert [rules.line_amount(ln["qty"], ln["unit_price"]) for ln in lines] == [D("1.01"), D("1.01"), D("-0.75")]
    assert rules.subtotal(lines) == D("1.27")                          # the unrounded products would give 1.26
    assert rules.deposit_due(D("0.05")) == D("0.03") and rules.money("2.675") == D("2.68")
    assert rules.line_amount(2, None) is None and rules.line_amount(None, "61692.42") == D("61692.42")


def test_card_fee_rounds_up_and_charges_nothing_when_nothing_is_due():
    assert rules.card_fee(D("100.00"), 3.4, 0.30) == (D("103.84"), D("3.84"))   # 100.30 / 0.966 = 103.8302 -> up to 103.84
    assert rules.card_fee(D("0"), 3.4, 0.30) == (D("0.00"), D("0.00"))
    assert rules.card_fee(D("-5"), 3.4, 0.30) == (D("-5.00"), D("0.00"))
    assert rules.card_fee(D("100"), 0, 0) == (D("100.00"), D("0.00"))


def test_card_invoice_without_its_own_rate_uses_the_default_rate():
    c = rules.totals(rules.CARD, {}, THOMAS)
    assert c["cc_charge"] == D("5.77") and c["total_due"] == D("160.81")       # (155.04 + 0.30) / 0.966 rounded up


def test_money_never_passes_through_float():
    assert rules.dec(0.1) + rules.dec(0.2) == D("0.3")
    for bad in ("abc", True, float("nan"), "inf"):
        with pytest.raises(ValueError):
            rules.dec(bad)


def test_clean_types_every_field_and_lists_every_problem():
    v = rules.clean({"inquiry_id": "12", "invoice_type": "credit card", "invoice_no": " 50721 ", "invoice_date": "2026-11-23",
                     "tax_amount": 12.5, "cc_percent": "3.4", "status": "issued", "notes": "  ", "subtotal": 999, "bogus": 1})
    assert v == {"inquiry_id": 12, "invoice_type": "Credit Card", "invoice_no": "50721", "invoice_date": datetime(2026, 11, 23),
                 "tax_amount": D("12.5000"), "cc_percent": D("3.4000"), "status": "Issued", "notes": None}
    with pytest.raises(rules.InvoiceError) as e:
        rules.clean({"inquiry_id": 0, "invoice_type": "Quote", "invoice_date": "23/11/2026", "tax_amount": "x", "tax_state": -1,
                     "status": "Open", "invoice_no": "x" * 51})
    assert set(e.value.fields) == {"inquiry_id", "invoice_type", "invoice_date", "tax_amount", "tax_state", "status", "invoice_no"}


def test_required_lines_payments_and_card_percent():
    assert set(rules.check_required({})) == set(rules.REQUIRED)
    assert rules.check_required({"notes": "x"}, partial=True) == {}
    assert rules.check_required({"invoice_no": None}, partial=True) == {"invoice_no": "Enter the invoice number"}
    assert "cc_percent" in rules.check_required({"cc_percent": D("100")}, partial=True)
    assert rules.check_line({"qty": 1}, new=True) == {"description": "Enter the description"}
    assert rules.check_line({"qty": 1}, new=False) == {} and rules.check_line({"description": None}, new=False)
    assert set(rules.check_payment({})) == {"inquiry_id", "pay_date", "amount"}
    assert rules.check_payment({"inquiry_id": 1, "pay_date": datetime(2026, 11, 2), "amount": D("0")}) == {"amount": "Enter an amount other than 0"}


def test_status_changes_and_the_lock_on_issued_invoices():
    rules.check_status("Draft", "Issued")
    rules.check_status(None, "Draft")
    rules.check_status("Issued", "Paid")
    for old, new in (("Draft", "Paid"), ("Void", "Draft"), ("Paid", "Void")):
        with pytest.raises(rules.InvoiceError):
            rules.check_status(old, new)
    rules.check_locked({"status": "Draft"}, {"tax_amount": 1}, True)
    rules.check_locked({"status": "Issued"}, {"status": "Paid", "notes": "x"}, False)
    with pytest.raises(rules.InvoiceError):
        rules.check_locked({"status": "Issued"}, {"tax_amount": 1}, False)
    with pytest.raises(rules.InvoiceError):
        rules.check_locked({"status": "Paid"}, {}, True)


def test_number_suggestion_is_highest_plain_number_plus_one_and_can_be_switched_off():
    assert rules.suggest_invoice_no(["50714", "50720", "CBF-9", None, " 50719 "]) == "50721"
    assert rules.suggest_invoice_no(["A-1"]) == "" and rules.suggest_invoice_no([]) == ""
    assert rules.suggest_invoice_no(["50720"], enabled=False) == ""
    rows = [{"id": 1, "invoice_no": "50720"}, {"id": 2, "invoice_no": "50721 "}]
    assert [r["id"] for r in rules.find_duplicates(" 50721", rows)] == [2] and rules.find_duplicates("50721", rows, exclude_id=2) == []
    assert rules.find_duplicates("", rows) == []


def test_job_balance_counts_the_job_once_and_skips_void_invoices():
    deposit = {"total_due": 30846.21, "previous_payments": None, "status": "Paid"}
    final = {"total_due": 30658.21, "previous_payments": 31034.21, "status": "Issued"}
    card = {"total_due": 31737.59, "previous_payments": 31034.21, "status": "Void"}
    assert rules.job_balance([deposit, final, card], D("31034.21")) == \
        {"invoiced": D("61692.42"), "received": D("31034.21"), "outstanding": D("30658.21")}
    assert rules.job_balance([], 0) == {"invoiced": D("0.00"), "received": D("0.00"), "outstanding": D("0.00")}


def test_settings_defaults_and_overrides():
    s = rules.settings({})
    assert (s["cc_percent"], s["cc_fixed"], s["freight_markup"], s["suggest_number"]) == (D("3.4"), D("0.30"), D("15"), True)
    s = rules.settings({"invoice_cc_percent": "3.5", "invoice_cc_fixed": "abc", "invoice_suggest_number": "off",
                        "invoice_freight_markup": "-1", "invoice_company_header": "CBF\\nHighland"})
    assert (s["cc_percent"], s["cc_fixed"], s["freight_markup"], s["suggest_number"], s["company_header"]) == \
        (D("3.5"), D("0.30"), D("15"), False, "CBF\nHighland")
    assert rules.settings({"invoice_cc_percent": "100"})["cc_percent"] == D("3.4")


def test_names_and_tax_notice():
    maps = rules.name_maps({"jobs": [{"id": 7, "name": "Cuba City School", "customer": "Epic Glass", "customer_id": 70, "inquiry_no": "2026-0715-04"}],
                            "contacts": [{"id": 70, "name": "Epic Glass"}, {"id": 71, "name": "Site"}]})
    row = rules.with_names({"id": 1, "inquiry_id": 7, "bill_to_id": 70, "ship_to_id": None}, maps)
    assert (row["job"], row["job_no"], row["customer"], row["ship_to"]) == ("Cuba City School", "2026-0715-04", "Epic Glass", "Epic Glass")
    assert rules.with_names({"id": 2, "inquiry_id": 99, "bill_to_id": 5}, maps)["customer"] == ""
    st = [{"id": 1, "name": "Non Excempt"}, {"id": 2, "name": "Illinois Tax Excempt"}]
    assert rules.tax_notice(2, st) == "Tax exempt: Illinois Tax Excempt"
    assert rules.tax_notice("1;2", st) == "Tax exempt: Illinois Tax Excempt" and rules.tax_notice(1, st) == "" and rules.tax_notice(None, st) == ""


def test_drafts_from_a_job_and_from_a_deposit():
    cfg = rules.settings({})
    job = {"id": 7, "name": "Cuba City School", "customer_id": 70, "inquiry_no": "2026-0715-04"}
    d = rules.deposit_draft(job, [{"id": 70, "name": "Epic Glass"}], cfg, "50714", date(2026, 11, 2))
    assert (d["invoice_type"], d["inquiry_id"], d["bill_to_id"], d["invoice_no"], d["invoice_date"], d["project_line1"], d["ship_via"],
            d["freight_markup"], d["lines"]) == ("Deposit", 7, 70, "50714", "2026-11-02", "Cuba City School", "Will-Call", 15.0, [])
    assert rules.deposit_draft(job, [], cfg, "", date(2026, 11, 2))["bill_to_id"] is None      # the customer is not a known contact
    dep = {"id": 3, "inquiry_id": 7, "bill_to_id": 70, "customer_po": "EG-160", "freight_markup": 15.0, "invoice_no": "50714",
           "tax_amount": 9.0}
    f = rules.final_draft(dep, [{"id": 11, "item_no": 1, "qty": None, "description": "Lump sum", "unit_price": 61692.42, "amount": 61692.42}],
                          D("31034.21"), cfg, "50715", date(2026, 11, 23), card=True)
    assert (f["invoice_type"], f["invoice_no"], f["previous_payments"], f["customer_po"], f["cc_percent"], f["cc_fixed"]) == \
        ("Credit Card", "50715", 31034.21, "EG-160", 3.4, 0.3)
    assert f["lines"] == [{"qty": None, "description": "Lump sum", "unit_price": 61692.42, "notes": None}] and "tax_amount" not in f


def test_pdf_path_files_by_customer_date_number_and_project():
    p = rules.pdf_path(Path(r"C:\Inv"), "Epic Glass", "2026-11-02T00:00:00", "50714", "Cuba City School")
    assert p == Path(r"C:\Inv") / "Epic Glass" / "20261102 - 50714 - Cuba City School.pdf"
    assert rules.pdf_path(Path("x"), "A/B", None, "1", "").parent.name == "A-B"
    with pytest.raises(rules.InvoiceError) as e:
        rules.pdf_path(Path("x"), "", "2026-11-02", " ", "P")
    assert set(e.value.fields) == {"bill_to_id", "invoice_no"}
```

- [ ] **Step 2: Run it to see it fail**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe -m pytest test_invoice_rules.py -q -p no:cacheprovider`
Expected: collection error `ModuleNotFoundError: No module named 'invoice_rules'`.

- [ ] **Step 3: Write `invoice_rules.py`**

```python
"""
Invoice rules that need no database: the header, line and payment fields, how input is cleaned, what a save needs, the money (line
amounts, subtotal, deposit, freight, the typed tax, the card fee, the total due), the number suggestion, status changes, the job
balance, the names a row shows, the settings and where the PDF is filed. Used by invoice_access (writes), the mirror refresh and
invoice_routes. Nothing here reads or writes Access or the disk.

Money is Decimal everywhere (never float) and rounds half-up to cents; each line amount is rounded first and the totals are added up
from the rounded lines, like the workbook. Two rules are kept in one function each so a later change touches one place:
tax_amount() (v1: the amount typed by hand, nothing calculated) and suggest_invoice_no() (v1: highest plain number + 1).
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import ROUND_HALF_UP, ROUND_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable, Optional

from contact_documents import BadName, sanitize_name
from purchasing_rules import parse_date

ZERO, CENT, UNIT = Decimal("0"), Decimal("0.01"), Decimal("0.0001")   # Access Currency keeps four decimals
DEPOSIT, FINAL, CARD = "Deposit", "Final", "Credit Card"
TYPES = (DEPOSIT, FINAL, CARD)
STATUSES = ("Draft", "Issued", "Paid", "Void")
NEXT_STATUS = {"Draft": ("Issued", "Void"), "Issued": ("Draft", "Paid", "Void"), "Paid": ("Issued",), "Void": ()}
LOCKED_EDITABLE = ("status", "notes")            # all an Issued, Paid or Void invoice still lets you change
DEFAULT_SHIP_VIA = "Will-Call"
COMPANY_HEADER = ("Chicago BiFold\n2640 Condit St. - Highland, IN 46322\n(708) 532-4365 - www.chicagobifold.com\n"
                  "Fax (219) 315-0196 - info@chicagobifold.com")
# T_Hub_Settings name -> (key, default). A missing or unreadable value uses the default.
SETTINGS = {"invoice_cc_percent": ("cc_percent", Decimal("3.4")), "invoice_cc_fixed": ("cc_fixed", Decimal("0.30")),
            "invoice_freight_markup": ("freight_markup", Decimal("15")), "invoice_suggest_number": ("suggest_number", True),
            "invoice_company_header": ("company_header", COMPANY_HEADER)}

# (api key, Access column, kind, max length or None). kinds: lookup (positive id), type, text, date, money, number, percent, status
FIELDS = [
    ("inquiry_id", "Inquiry_ID", "lookup", None), ("invoice_type", "InvoiceType", "type", None), ("invoice_no", "Invoice_No", "text", 50),
    ("invoice_date", "Invoice_Date", "date", None), ("bill_to_id", "BillTo_ID", "lookup", None), ("ship_to_id", "ShipTo_ID", "lookup", None),
    ("attention", "Attention", "text", 255), ("project_line1", "ProjectLine1", "text", 255), ("project_line2", "ProjectLine2", "text", 255),
    ("project_line3", "ProjectLine3", "text", 255), ("customer_po", "Customer_PO", "text", 255), ("ship_via", "ShipVia", "text", 100),
    ("freight_terms", "FreightTerms", "text", 100), ("non_taxable", "NonTaxable", "money", None), ("tax_state", "TaxState", "percent", None),
    ("tax_county", "TaxCounty", "percent", None), ("tax_district", "TaxDistrict", "percent", None), ("tax_amount", "TaxAmount", "money", None),
    ("freight_cost", "FreightCost", "money", None), ("freight_markup", "FreightMarkup", "percent", None),
    ("previous_payments", "PreviousPayments", "money", None), ("cc_percent", "CCPercent", "percent", None), ("cc_fixed", "CCFixed", "money", None),
    ("notes", "Notes", "text", None), ("status", "Status", "status", None),
]
COMPUTED = [("subtotal", "Subtotal"), ("freight_billed", "FreightBilled"), ("cc_charge", "CCCharge"), ("total_due", "TotalDue")]
LINE_FIELDS = [("qty", "Qty", "number", None), ("description", "Description", "text", None), ("unit_price", "Unit_Price", "money", None),
               ("notes", "Notes", "text", None)]
PAYMENT_FIELDS = [("inquiry_id", "Inquiry_ID", "lookup", None), ("invoice_id", "Invoice_ID", "lookup", None), ("pay_date", "Pay_Date", "date", None),
                  ("amount", "Amount", "money", None), ("reference", "Reference", "text", 255)]
KEYS = [f[0] for f in FIELDS]
COLUMN_OF = {**{f[0]: f[1] for f in FIELDS}, **dict(COMPUTED)}
KIND = {**{f[0]: f[2] for f in FIELDS}, **{k: "money" for k, _ in COMPUTED}}
LINE_KEYS = [f[0] for f in LINE_FIELDS]
LINE_COLUMN_OF = {**{f[0]: f[1] for f in LINE_FIELDS}, "item_no": "Item_No", "amount": "Amount"}
LINE_KIND = {f[0]: f[2] for f in LINE_FIELDS}
PAYMENT_KEYS = [f[0] for f in PAYMENT_FIELDS]
PAYMENT_COLUMN_OF = {f[0]: f[1] for f in PAYMENT_FIELDS}
PAYMENT_KIND = {f[0]: f[2] for f in PAYMENT_FIELDS}
MONEY_KINDS = ("money", "number", "percent")
_INT_MAX, _MONEY_MAX = 2147483647, Decimal("1000000000000")
REQUIRED = {"inquiry_id": "Choose the job", "invoice_type": "Choose the invoice type", "invoice_no": "Enter the invoice number",
            "invoice_date": "Enter the invoice date", "bill_to_id": "Choose who is billed"}
PAYMENT_REQUIRED = {"inquiry_id": "Choose the job", "pay_date": "Enter the payment date", "amount": "Enter the amount"}


class InvoiceError(Exception):
    """Input that cannot be saved. `fields` maps an api key (or 'lines.<index>.<key>') to a message shown next to that field."""

    def __init__(self, fields: dict):
        super().__init__("; ".join(f"{k}: {v}" for k, v in fields.items()))
        self.fields = fields


# ── money ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def dec(v) -> Optional[Decimal]:
    """A Decimal from a browser number, a string or an Access Currency value; None when blank. Raises ValueError on anything else."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if isinstance(v, bool):
        raise ValueError("not a number")
    try:
        d = v if isinstance(v, Decimal) else Decimal(str(v).strip())
    except InvalidOperation:
        raise ValueError("not a number") from None
    if not d.is_finite():
        raise ValueError("not a number")
    return d


def money(v) -> Decimal:
    """Cents, rounded half-up (blank counts as 0)."""
    d = dec(v)
    return ZERO.quantize(CENT) if d is None else d.quantize(CENT, rounding=ROUND_HALF_UP)


def line_amount(qty, unit_price) -> Optional[Decimal]:
    """qty x unit price in cents. A line with a price and no quantity is a lump sum (the workbook's '-' quantity): its amount is the
    price. No price: no amount."""
    p = dec(unit_price)
    if p is None:
        return None
    q = dec(qty)
    return money(p if q is None else q * p)


def subtotal(lines: Iterable[dict]) -> Decimal:
    """The sum of the rounded line amounts."""
    return sum((line_amount(ln.get("qty"), ln.get("unit_price")) or ZERO for ln in lines or []), ZERO.quantize(CENT))


def deposit_due(sub) -> Decimal:
    """The deposit invoice asks for half the subtotal (Deposit Inv!H28 = H25/2)."""
    return money(dec(sub) / 2)


def freight_billed(cost, markup_percent) -> Decimal:
    """Freight cost x (1 + mark-up %) in cents; no cost, no freight (Basics!C16 = C14*(1+C15))."""
    c = dec(cost)
    if c is None:
        return money(0)
    return money(c * (1 + (dec(markup_percent) or ZERO) / 100))


def tax_amount(values: dict) -> Decimal:
    """v1: the tax amount typed on the invoice, nothing calculated (the state/county/district percentages are information only).
    The next phase replaces only this function."""
    return money(values.get("tax_amount"))


def card_fee(amount, percent, fixed) -> tuple:
    """(billed, charge): billed = ROUNDUP((amount + fixed) / (1 - percent/100), 2) and charge = billed - amount (Basics!R8, R9).
    Nothing due, nothing charged."""
    a = money(amount)
    if a <= 0:
        return a, money(0)
    p, f = dec(percent) or ZERO, dec(fixed) or ZERO
    billed = ((a + f) / (1 - p / 100)).quantize(CENT, rounding=ROUND_UP)
    return billed, billed - a


def card_rate(values: dict) -> tuple:
    """(percent, fixed fee) of a card invoice: its own values, else the defaults."""
    pct, fixed = values.get("cc_percent"), values.get("cc_fixed")
    return (SETTINGS["invoice_cc_percent"][1] if pct is None else dec(pct)), (SETTINGS["invoice_cc_fixed"][1] if fixed is None else dec(fixed))


def totals(invoice_type: str, values: dict, lines: Iterable[dict]) -> dict:
    """Every amount the invoice shows. Deposit: half the subtotal (freight and tax print as TBD). Final: subtotal + freight billed =
    before tax; + tax = after tax; - previous payments = total due. Credit card: the final total due plus the card charge."""
    lines = list(lines or [])
    sub = subtotal(lines)
    fb = freight_billed(values.get("freight_cost"), values.get("freight_markup"))
    tax = tax_amount(values)
    prev = money(values.get("previous_payments"))
    out = {"subtotal": sub, "freight_billed": fb, "tax_amount": tax, "before_tax": sub + fb, "after_tax": sub + fb + tax,
           "previous_payments": prev, "cc_charge": money(0)}
    if invoice_type == DEPOSIT:
        out["total_due"] = deposit_due(sub)
        return out
    due = out["after_tax"] - prev
    if invoice_type == CARD:
        due, out["cc_charge"] = card_fee(due, *card_rate(values))
    out["total_due"] = due
    return out


def computed(invoice_type: str, values: dict, lines: Iterable[dict]) -> dict:
    """The four amounts stored on the header at save (Subtotal, FreightBilled, CCCharge, TotalDue)."""
    t = totals(invoice_type, values, lines)
    return {k: t[k] for k, _ in COMPUTED}


def job_balance(invoices: Iterable[dict], received) -> dict:
    """The job's billed total, payments received and what is still owed. A final invoice already nets the earlier payments, so the
    job's billed total is the largest 'gross' (total due + previous payments) among its invoices that are not void; adding the
    invoices up would count the deposit twice. Void the alternative (final or card) the customer did not use."""
    gross = [money(i.get("total_due")) + money(i.get("previous_payments")) for i in invoices if i.get("status") != "Void"]
    invoiced = max(gross) if gross else money(0)
    rec = money(received)
    return {"invoiced": invoiced, "received": rec, "outstanding": invoiced - rec}


# ── cleaning and checks ───────────────────────────────────────────────────────────────────────────────────────────

def _clean_one(kind: str, maxlen: Optional[int], v):
    """(cleaned value, error message or None)."""
    if isinstance(v, str):
        v = v.strip() or None
    if v is None:
        return None, None
    if kind == "lookup":
        if isinstance(v, bool) or (isinstance(v, float) and not v.is_integer()):
            return None, "Choose a value"
        try:
            n = int(v) if isinstance(v, (int, float)) else int(str(v))
        except (TypeError, ValueError):
            return None, "Choose a value"
        return (n, None) if 0 < n <= _INT_MAX else (None, "Choose a value")
    if kind in MONEY_KINDS:
        try:
            d = dec(v)
        except ValueError:
            return None, "Must be a number"
        if abs(d) >= _MONEY_MAX:
            return None, "Too large"
        if kind == "percent" and not (0 <= d <= 1000):
            return None, "Enter a percentage from 0 to 1000"
        return d.quantize(UNIT, rounding=ROUND_HALF_UP), None
    if kind == "date":
        d = parse_date(v)
        return (d, None) if d else (None, "Enter a date (YYYY-MM-DD)")
    if kind == "type":
        t = next((t for t in TYPES if t.lower() == str(v).strip().lower()), None)
        return (t, None) if t else (None, "Choose Deposit, Final or Credit Card")
    if kind == "status":
        s = str(v).strip().capitalize()
        return (s, None) if s in STATUSES else (None, "Choose Draft, Issued, Paid or Void")
    v = str(v)
    if maxlen and len(v) > maxlen:
        return None, f"Too long (at most {maxlen} characters)"
    return v, None


def _clean(payload: dict, fields: list) -> dict:
    out, errors = {}, {}
    for key, _col, kind, maxlen in fields:
        if key not in payload:
            continue
        val, err = _clean_one(kind, maxlen, payload[key])
        if err:
            errors[key] = err
        else:
            out[key] = val
    if errors:
        raise InvoiceError(errors)
    return out


def clean(payload: dict) -> dict:
    """Known header fields only; strings stripped and blank -> None; ids, dates, money and choices typed. Raises InvoiceError
    listing every bad field. The four calculated amounts are never taken from the browser."""
    return _clean(payload, FIELDS)


def clean_line(payload: dict) -> dict:
    return _clean(payload, LINE_FIELDS)


def clean_payment(payload: dict) -> dict:
    return _clean(payload, PAYMENT_FIELDS)


def check_required(values: dict, *, partial: bool = False) -> dict:
    """What is missing. A new invoice needs every REQUIRED field; an edit (partial) only reports a required field it clears."""
    missing = {k: m for k, m in REQUIRED.items() if (k in values or not partial) and values.get(k) in (None, "")}
    if values.get("cc_percent") is not None and values["cc_percent"] >= 100:
        missing["cc_percent"] = "The card percentage must be below 100"
    return missing


def check_line(values: dict, *, new: bool) -> dict:
    """A new line needs a description; an edited line may not clear it."""
    if (new or "description" in values) and not values.get("description"):
        return {"description": "Enter the description"}
    return {}


def check_payment(values: dict) -> dict:
    missing = {k: m for k, m in PAYMENT_REQUIRED.items() if values.get(k) in (None, "")}
    if not missing and values["amount"] == 0:
        missing["amount"] = "Enter an amount other than 0"
    return missing


def check_status(old: Optional[str], new: str) -> None:
    """Draft -> Issued / Void; Issued -> Draft / Paid / Void; Paid -> Issued; Void stays void."""
    old = old or "Draft"
    if new != old and new not in NEXT_STATUS.get(old, ()):
        allowed = " or ".join(NEXT_STATUS.get(old, ())) or "nothing (a void invoice stays void)"
        raise InvoiceError({"status": f"A {old.lower()} invoice can only become {allowed}"})


def check_locked(current: dict, changed: dict, lines_changed: bool) -> None:
    """Only a Draft can be edited; an Issued, Paid or Void invoice takes a status change and notes only."""
    if (current.get("status") or "Draft") == "Draft":
        return
    if lines_changed or set(changed) - set(LOCKED_EDITABLE):
        raise InvoiceError({"status": "This invoice is " + str(current["status"]).lower()
                                      + ": only its status and notes can change. Set it back to Draft to edit it."})


# ── numbers ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _norm(s) -> str:
    return " ".join(str(s or "").lower().split())


def suggest_invoice_no(existing: Iterable, enabled: bool = True) -> str:
    """The number offered for a new invoice: the highest plain whole number already used + 1 (50714, 50720 -> 50721). '' when the
    suggestion is switched off (setting invoice_suggest_number) or no plain number exists yet. The only place the rule lives."""
    if not enabled:
        return ""
    nums = [int(s) for s in (str(n or "").strip() for n in existing) if s.isdigit()]
    return str(max(nums) + 1) if nums else ""


def find_duplicates(invoice_no: Optional[str], rows: Iterable[dict], exclude_id: Optional[int] = None) -> list:
    """Rows ({id, invoice_no}) that already use this number, ignoring case and extra spaces; blank never matches."""
    want = _norm(invoice_no)
    if not want:
        return []
    return [r for r in rows if _norm(r.get("invoice_no")) == want and (exclude_id is None or int(r["id"]) != int(exclude_id))]


# ── settings, names, notices, drafts, filing ──────────────────────────────────────────────────────────────────────

def settings(raw: Optional[dict]) -> dict:
    """The invoice settings from T_Hub_Settings rows ({SettingName: SettingValue}); each missing or bad value uses its default."""
    out = {}
    for name, (key, default) in SETTINGS.items():
        v = (raw or {}).get(name)
        if isinstance(default, bool):
            out[key] = default if v in (None, "") else str(v).strip().lower() not in ("0", "no", "off", "false")
        elif isinstance(default, Decimal):
            try:
                d = dec(v)
                out[key] = default if d is None or d < 0 or (key == "cc_percent" and d >= 100) else d
            except ValueError:
                out[key] = default
        else:
            out[key] = default if v in (None, "") else str(v).replace("\\n", "\n")
    return out


def name_maps(look: dict) -> dict:
    """Lookups as dictionaries, built once per refresh or request."""
    return {"jobs": {j["id"]: j for j in look.get("jobs") or []}, "contacts": {c["id"]: c for c in look.get("contacts") or []}}


def with_names(row: dict, maps: dict) -> dict:
    """A header from Access (ids only) plus the names the screens show. An id in no list gets a blank name."""
    job = maps["jobs"].get(row.get("inquiry_id")) or {}
    bill = maps["contacts"].get(row.get("bill_to_id")) or {}
    ship = maps["contacts"].get(row.get("ship_to_id")) or bill
    out = dict(row)
    out.update(job=job.get("name") or "", job_no=job.get("inquiry_no") or "", customer=bill.get("name") or "",
               ship_to=ship.get("name") or "")
    return out


def tax_notice(tax_status, statuses: Iterable[dict]) -> str:
    """'Tax exempt: <status>' when the contact's Tax Status names an exempt status of T_TaxExemptionStatus (the client spells it
    'Excempt'); '' otherwise. Information only: nothing is calculated from it."""
    ids = {s.strip() for s in str(tax_status if tax_status is not None else "").replace(",", ";").split(";") if s.strip()}
    names = [s["name"] for s in statuses or [] if str(s.get("id")) in ids]
    exempt = [n for n in names if ("exempt" in n.lower() or "excempt" in n.lower()) and not n.lower().startswith("non")]
    return "Tax exempt: " + ", ".join(exempt) if exempt else ""


def deposit_draft(job: dict, look_contacts: Iterable[dict], cfg: dict, number: str, today: date) -> dict:
    """A new deposit invoice for a job, not saved: the job's customer billed and shipped to, the job name as the project, the
    suggested number, today, Will-Call, the freight mark-up setting and no lines."""
    known = {c["id"] for c in look_contacts or []}
    cust = job.get("customer_id") if job.get("customer_id") in known else None
    return {"invoice_type": DEPOSIT, "inquiry_id": job["id"], "bill_to_id": cust, "ship_to_id": None, "invoice_no": number,
            "invoice_date": today.isoformat(), "project_line1": job.get("name") or "", "ship_via": DEFAULT_SHIP_VIA,
            "freight_markup": float(cfg["freight_markup"]), "status": "Draft", "lines": []}


def final_draft(deposit: dict, lines: Iterable[dict], received, cfg: dict, number: str, today: date, card: bool = False) -> dict:
    """A new final (or credit card) invoice from a deposit invoice, not saved: the deposit's header and lines (new lines, no ids),
    previous payments = the payments recorded for the job, and on a card invoice the card fee settings."""
    keep = ("inquiry_id", "bill_to_id", "ship_to_id", "attention", "project_line1", "project_line2", "project_line3", "customer_po",
            "ship_via", "freight_terms", "freight_cost", "freight_markup", "tax_state", "tax_county", "tax_district")
    out = {k: deposit.get(k) for k in keep}
    out.update(invoice_type=CARD if card else FINAL, invoice_no=number, invoice_date=today.isoformat(), status="Draft",
               previous_payments=float(money(received)),
               lines=[{k: ln.get(k) for k in LINE_KEYS} for ln in lines or []])
    if out.get("freight_markup") is None:
        out["freight_markup"] = float(cfg["freight_markup"])
    if card:
        out.update(cc_percent=float(cfg["cc_percent"]), cc_fixed=float(cfg["cc_fixed"]))
    return out


def _safe_part(s) -> str:
    return sanitize_name(str(s or "").replace("/", "-").replace("\\", "-"))


def pdf_path(root: Path, customer: str, invoice_date, invoice_no: str, project: str) -> Path:
    """The filing rule: <Invoice Documents>\\<customer>\\<yyyymmdd> - <invoice no> - <project>.pdf (the invoice date, today when
    blank). Each part is made safe as one file or folder name."""
    errors = {}
    try:
        c = _safe_part(customer)
    except BadName:
        errors["bill_to_id"] = "Choose who is billed before making the PDF"
    if not (invoice_no or "").strip():
        errors["invoice_no"] = "Enter the invoice number before making the PDF"
    if errors:
        raise InvoiceError(errors)
    d = parse_date(invoice_date) if invoice_date else None
    stem = " - ".join(s for s in ((d or datetime.now()).strftime("%Y%m%d"), invoice_no.strip(), (project or "").strip()) if s)
    return Path(root) / c / _safe_part(stem + ".pdf")
```

- [ ] **Step 4: Run the tests**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe -m pytest test_invoice_rules.py -q -p no:cacheprovider`
Expected: `16 passed`.

No commit (owner rule).

---

### Task 2: The tables tool and the gateway `invoice_access.py`

**Files:**
- Create: `access-hub/tools/add_invoice_tables_to_access.py`
- Create: `access-hub/invoice_access.py`
- Test: `access-hub/test_invoice_access.py`

**Interfaces:**
- Consumes: everything `invoice_rules` produces (Task 1); `contacts_access.ConflictError(modified_by, date_modified, current)`, `NotFound`, `ReferencedError(refs)`, `SavedNotReread`; `email_access.EmailConfigUnavailable`; `access_bridge_test.get_connection()` (the Hub's autocommit ODBC connection); `mirror.store.mirror_store().invoice_numbers()` (Task 4; until then the `except` falls back to Access alone).
- Produces (tool): `main(argv) -> int` (`--be PATH`, `--no-backup`), `apply(path, log=print) -> int` (changes made), `in_use(path) -> str`, `TABLES`, `DIRECTORY = ("Invoice Documents", r"Z:\Database\Invoice")`, `SETTINGS` (name, default text).
- Produces (gateway): `USER = "Hub (owner)"`, `TABLES = ("T_Invoices", "T_InvoiceLines", "T_InvoicePayments")`, `_HEAD_KEYS`, `SELECT_SQL`, `TablesMissing(missing)` (`.missing` list), `DuplicateNumber(matches)`; readers `missing_tables(conn) -> list`, `read_all_invoices(cur)`, `read_payment_totals(cur) -> {inquiry_id: Decimal}`, `read_settings_rows(cur) -> {name: value}`, `read_lookups(cur, prev) -> {"jobs": [{id, name, customer, customer_id, inquiry_no}], "contacts": [{id, name, contact, place}], "tax_statuses": [{id, name}]}`; both backends: `read_invoice numbers list_lines insert_invoice(values, lines, user) save_invoice(invoice_id, values, deletes, updates, inserts, user) delete_invoice count_payments list_payments(inquiry_id) read_payment add_payment(values, user) delete_payment read_settings`; `MemoryBackend` flags `down`, `missing`, `fail_save`; service `set_backend(b)`, `require_invoice(id)`, `list_lines(id)`, `next_number(*, enabled=True) -> str`, `create_invoice(payload, lines, *, cfg=None) -> (header, lines)`, `save_invoice(id, payload, lines, *, expected_modified, removed=None) -> (header, lines)`, `list_references(id) -> list`, `delete_invoice(id)`, `list_payments(inquiry_id)`, `add_payment(payload) -> dict`, `delete_payment(id) -> dict` (the removed payment), `received_for(inquiry_id) -> Decimal`, `load_settings() -> dict`. Rows are API dicts: ids int, money float, dates ISO strings, plus `id date_created date_modified created_by modified_by`; lines add `id invoice_id item_no amount`; payments add `id date_created created_by`.

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_invoice_access.py
"""The gateway's service rules against MemoryBackend (the real ODBC backend is test_invoice_access_db.py)."""
import pytest

import invoice_access as ia
import invoice_rules as rules

HEAD = {"inquiry_id": 7, "invoice_type": "Final", "invoice_no": "50720", "invoice_date": "2026-11-16", "bill_to_id": 70,
        "freight_cost": 24, "freight_markup": 0}
THOMAS = [{"qty": 2, "description": "Bifold Lever Handle in C2 Finish", "unit_price": 29.58},
          {"qty": 2, "description": "Bifold Twinbolt Lock Mechanism", "unit_price": 47.94}]


@pytest.fixture()
def be(monkeypatch):
    import mirror.store as ms
    monkeypatch.setattr(ms, "mirror_store", lambda: (_ for _ in ()).throw(RuntimeError("no mirror")))   # Access alone
    return ia.MemoryBackend()


def _make(be, lines=THOMAS, **kw):
    return ia.create_invoice({**HEAD, **kw}, lines, backend=be)


def test_create_stores_the_lines_and_the_worked_out_amounts(be):
    row, lines = _make(be)
    assert (row["subtotal"], row["freight_billed"], row["cc_charge"], row["total_due"], row["status"]) == (155.04, 24.0, 0.0, 179.04, "Draft")
    assert [(ln["item_no"], ln["amount"]) for ln in lines] == [(1, 59.16), (2, 95.88)] and row["created_by"] == ia.USER


def test_create_ignores_amounts_sent_by_the_browser_and_fills_the_settings(be):
    cfg = rules.settings({"invoice_cc_percent": "3.5", "invoice_freight_markup": "20"})
    row, _ = ia.create_invoice({**HEAD, "invoice_type": "Credit Card", "freight_markup": None, "total_due": 1, "subtotal": 1},
                               THOMAS, cfg=cfg, backend=be)
    assert (row["cc_percent"], row["cc_fixed"], row["freight_markup"]) == (3.5, 0.3, 20.0)
    assert row["freight_billed"] == 28.8 and row["total_due"] == 190.82     # (155.04 + 28.80 + 0.30) / 0.965 = 190.818..., rounded up


def test_create_reports_header_and_line_errors_together(be):
    with pytest.raises(rules.InvoiceError) as e:
        ia.create_invoice({"tax_amount": "x"}, [{"qty": 1}, {"description": "ok", "unit_price": "y"}], backend=be)
    assert set(e.value.fields) == {"tax_amount", "lines.0.description", "lines.1.unit_price"}
    with pytest.raises(rules.InvoiceError) as e:
        ia.create_invoice({}, [], backend=be)
    assert set(e.value.fields) == set(rules.REQUIRED)


def test_duplicate_numbers_are_refused_on_create_and_edit(be):
    _make(be)
    with pytest.raises(ia.DuplicateNumber) as e:
        _make(be, invoice_no=" 50720")
    assert e.value.matches[0]["id"] == 1
    row, _ = _make(be, invoice_no="50721")
    with pytest.raises(ia.DuplicateNumber):
        ia.save_invoice(row["id"], {"invoice_no": "50720"}, [], expected_modified=row["date_modified"], backend=be)


def test_next_number_and_the_switch(be):
    assert ia.next_number(backend=be) == ""
    _make(be, invoice_no="50714")
    _make(be, invoice_no="CBF-1")
    assert ia.next_number(backend=be) == "50715" and ia.next_number(enabled=False, backend=be) == ""


def test_save_header_and_lines_in_one_go_and_amounts_follow(be):
    row, (a, b) = _make(be)
    row, lines = ia.save_invoice(row["id"], {"tax_amount": 10}, [{"id": a["id"], "qty": 3}, {"id": b["id"]}, {"description": "Freight extra", "unit_price": 5}],
                                 expected_modified=row["date_modified"], backend=be)
    assert [(ln["item_no"], ln["amount"]) for ln in lines] == [(1, 88.74), (2, 95.88), (3, 5.0)]
    assert (row["subtotal"], row["tax_amount"], row["total_due"]) == (189.62, 10.0, 223.62)


def test_only_removed_ids_are_deleted_and_lines_added_elsewhere_survive(be):
    row, (a, b) = _make(be)
    be._put_line(row["id"], {"description": "added in Access", "qty": 1, "unit_price": 1, "item_no": 3, "amount": 1})
    extra = be.list_lines(row["id"])[-1]
    row, lines = ia.save_invoice(row["id"], {}, [{"id": b["id"], "qty": 1}], removed=[a["id"], 987654], expected_modified=row["date_modified"], backend=be)
    assert [ln["id"] for ln in lines] == [b["id"], extra["id"]] and row["subtotal"] == 48.94


def test_reordering_swaps_item_numbers_and_stale_screens_conflict(be):
    row, (a, b) = _make(be)
    row, lines = ia.save_invoice(row["id"], {}, [{"id": b["id"]}, {"id": a["id"]}], expected_modified=row["date_modified"], backend=be)
    assert [(ln["id"], ln["item_no"]) for ln in lines] == [(b["id"], 1), (a["id"], 2)]
    with pytest.raises(ia.ConflictError):
        ia.save_invoice(row["id"], {"notes": "x"}, [], expected_modified="2000-01-01T00:00:00", backend=be)
    with pytest.raises(ia.ConflictError):
        ia.save_invoice(row["id"], {}, [{"id": a["id"]}], removed=[a["id"]], expected_modified=row["date_modified"], backend=be)


def test_untouched_values_are_not_rewritten_and_nothing_changed_writes_nothing(be):
    row, lines = _make(be)
    same, _ = ia.save_invoice(row["id"], {"invoice_no": "50720", "freight_cost": "24.00", "invoice_date": "2026-11-16T00:00:00"},
                              [{"id": ln["id"], "qty": 2.0} for ln in lines], expected_modified=row["date_modified"], backend=be)
    assert same["date_modified"] == row["date_modified"]


def test_issued_invoices_take_status_and_notes_only(be):
    row, lines = _make(be)
    row, _ = ia.save_invoice(row["id"], {"status": "Issued"}, [], expected_modified=row["date_modified"], backend=be)
    with pytest.raises(rules.InvoiceError) as e:
        ia.save_invoice(row["id"], {"tax_amount": 5}, [], expected_modified=row["date_modified"], backend=be)
    assert "status" in e.value.fields
    with pytest.raises(rules.InvoiceError):
        ia.save_invoice(row["id"], {}, [], removed=[lines[0]["id"]], expected_modified=row["date_modified"], backend=be)
    row, _ = ia.save_invoice(row["id"], {"notes": "sent by mail", "status": "Paid"}, [], expected_modified=row["date_modified"], backend=be)
    assert (row["status"], row["notes"]) == ("Paid", "sent by mail")
    with pytest.raises(rules.InvoiceError):
        ia.save_invoice(row["id"], {"status": "Void"}, [], expected_modified=row["date_modified"], backend=be)


def test_delete_only_a_draft_without_payments_and_its_lines_go_too(be):
    row, _ = _make(be)
    p = ia.add_payment({"inquiry_id": 7, "invoice_id": row["id"], "pay_date": "2026-11-20", "amount": 100}, backend=be)
    assert ia.list_references(row["id"], backend=be) == [{"where": "1 payment recorded against it", "count": 1}]
    with pytest.raises(ia.ReferencedError):
        ia.delete_invoice(row["id"], backend=be)
    ia.delete_payment(p["id"], backend=be)
    ia.delete_invoice(row["id"], backend=be)
    assert be.invoices == {} and be.lines == {}
    row, _ = _make(be, invoice_no="2")
    row, _ = ia.save_invoice(row["id"], {"status": "Issued"}, [], expected_modified=row["date_modified"], backend=be)
    with pytest.raises(rules.InvoiceError):
        ia.delete_invoice(row["id"], backend=be)


def test_payments_need_date_amount_job_and_a_matching_invoice(be):
    row, _ = _make(be)
    with pytest.raises(rules.InvoiceError) as e:
        ia.add_payment({"inquiry_id": 7}, backend=be)
    assert set(e.value.fields) == {"pay_date", "amount"}
    with pytest.raises(rules.InvoiceError) as e:
        ia.add_payment({"inquiry_id": 8, "invoice_id": row["id"], "pay_date": "2026-11-20", "amount": 5}, backend=be)
    assert "invoice_id" in e.value.fields
    ia.add_payment({"inquiry_id": 7, "pay_date": "2026-11-02", "amount": "31034.21", "reference": "check 1001"}, backend=be)
    ia.add_payment({"inquiry_id": 7, "pay_date": "2026-11-20", "amount": -34.21}, backend=be)
    assert str(ia.received_for(7, backend=be)) == "31000.00" and [p["amount"] for p in ia.list_payments(7, backend=be)] == [31034.21, -34.21]
    with pytest.raises(ia.NotFound):
        ia.delete_payment(999, backend=be)


def test_reference_check_fails_safe_and_missing_tables_are_reported(be, monkeypatch):
    row, _ = _make(be)
    monkeypatch.setattr(be, "count_payments", lambda i: (_ for _ in ()).throw(RuntimeError("locked")))
    assert ia.list_references(row["id"], backend=be)[0]["count"] == 1
    be.missing = ["T_Invoices"]
    with pytest.raises(ia.TablesMissing) as e:
        ia.require_invoice(1, backend=be)
    assert "T_Invoices" in str(e.value)


def test_a_failed_save_changes_nothing(be):
    row, lines = _make(be)
    be.fail_save = True
    with pytest.raises(RuntimeError):
        ia.save_invoice(row["id"], {"tax_amount": 1}, [{"description": "new"}], removed=[lines[0]["id"]], expected_modified=row["date_modified"], backend=be)
    assert len(be.list_lines(row["id"])) == 2 and be.read_invoice(row["id"])["tax_amount"] is None


def test_settings_come_from_t_hub_settings_with_defaults(be):
    be.settings = {"invoice_cc_percent": "3.5"}
    s = ia.load_settings(backend=be)
    assert str(s["cc_percent"]) == "3.5" and str(s["cc_fixed"]) == "0.30"
```

- [ ] **Step 2: Run it to see it fail**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe -m pytest test_invoice_access.py -q -p no:cacheprovider`
Expected: collection error `ModuleNotFoundError: No module named 'invoice_access'`.

- [ ] **Step 3: Write the tables tool**

It imports nothing from the Hub (only `pyodbc`), so it also runs from the client's delivery folder. Create `access-hub/tools/add_invoice_tables_to_access.py`:

```python
"""
Add the invoice tables to the Access BACK END (DBMS_be.accdb, the file with the data, not the front end with the forms).

The Hub's Invoice page keeps its invoices in Access. Nothing for invoices exists there yet, so this tool creates, once:

  T_Invoices         one row per invoice (deposit, final or credit card): job, number, date, bill-to, ship-to, amounts, status
  T_InvoiceLines     the lines of each invoice (qty, description, unit price, amount)
  T_InvoicePayments  payments received for a job (date, amount, reference); never any card or bank details

and adds, when missing, the 'Invoice Documents' folder row to T_Directory (where the invoice PDFs are filed) and the invoice
settings to T_Hub_Settings (card fee 3.4 % + $0.30, freight mark-up 15 %, invoice number suggestion on, company header). Anything
already there is left exactly as it is, so it is safe to run twice.

  python add_invoice_tables_to_access.py --be "Z:\\Database\\DBMS_be.accdb"

Close Access on that file first (every PC) and stop the Hub: the tool refuses to run while anyone has the file open. A copy
DBMS_be.backup-<time>-invoices.accdb is made next to the file before anything changes. Needs Python 3 with the pyodbc package and the
Microsoft Access ODBC driver (the same as the Database Changes tool). Exit code 0 when everything is in place, 1 when it could not run.
"""
from __future__ import annotations

import argparse
import datetime as dt
import shutil
import sys
from pathlib import Path

DRIVER = "Microsoft Access Driver (*.mdb, *.accdb)"
AUDIT = "[DateCreated] DATETIME, [DateModified] DATETIME, [CreatedBy] TEXT(60), [ModifiedBy] TEXT(60)"
# Access ODBC refuses DECIMAL(p,s) in DDL, so every amount, quantity and percentage is CURRENCY: four fixed decimals, exact.
TABLES = [
    ("T_Invoices",
     "[ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Inquiry_ID] INTEGER, [InvoiceType] TEXT(20), [Invoice_No] TEXT(50), "
     "[Invoice_Date] DATETIME, [BillTo_ID] INTEGER, [ShipTo_ID] INTEGER, [Attention] TEXT(255), [ProjectLine1] TEXT(255), "
     "[ProjectLine2] TEXT(255), [ProjectLine3] TEXT(255), [Customer_PO] TEXT(255), [ShipVia] TEXT(100), [FreightTerms] TEXT(100), "
     "[Subtotal] CURRENCY, [NonTaxable] CURRENCY, [TaxState] CURRENCY, [TaxCounty] CURRENCY, [TaxDistrict] CURRENCY, "
     "[TaxAmount] CURRENCY, [FreightCost] CURRENCY, [FreightMarkup] CURRENCY, [FreightBilled] CURRENCY, [PreviousPayments] CURRENCY, "
     "[CCPercent] CURRENCY, [CCFixed] CURRENCY, [CCCharge] CURRENCY, [TotalDue] CURRENCY, [Notes] MEMO, [Status] TEXT(20), " + AUDIT,
     [("idx_T_Invoices_job", "[Inquiry_ID]"), ("idx_T_Invoices_no", "[Invoice_No]")]),
    ("T_InvoiceLines",
     "[ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Invoice_ID] INTEGER NOT NULL, [Item_No] INTEGER, [Qty] CURRENCY, "
     "[Description] MEMO, [Unit_Price] CURRENCY, [Amount] CURRENCY, [Notes] MEMO",
     [("idx_T_InvoiceLines_invoice", "[Invoice_ID]")]),
    ("T_InvoicePayments",
     "[ID] COUNTER CONSTRAINT [PrimaryKey] PRIMARY KEY, [Inquiry_ID] INTEGER NOT NULL, [Invoice_ID] INTEGER, [Pay_Date] DATETIME, "
     "[Amount] CURRENCY, [Reference] TEXT(255), " + AUDIT,
     [("idx_T_InvoicePayments_job", "[Inquiry_ID]")]),
]
DIRECTORY = ("Invoice Documents", r"Z:\Database\Invoice")
SETTINGS = [("invoice_cc_percent", "3.4"), ("invoice_cc_fixed", "0.30"), ("invoice_freight_markup", "15"),
            ("invoice_suggest_number", "on"),
            ("invoice_company_header", r"Chicago BiFold\n2640 Condit St. - Highland, IN 46322\n(708) 532-4365 - www.chicagobifold.com"
                                       r"\nFax (219) 315-0196 - info@chicagobifold.com")]
USER = "Invoice tables tool"


def connect(path: Path, exclusive: bool = False):
    import pyodbc
    return pyodbc.connect(f"DRIVER={{{DRIVER}}};DBQ={path};" + ("Exclusive=1;" if exclusive else ""), autocommit=True)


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
    added = 0
    try:
        cur = conn.cursor()
        for name, columns, indexes in TABLES:
            if table_exists(conn, name):
                log(f"ok      {name} already exists")
                continue
            cur.execute(f"CREATE TABLE [{name}] ({columns})")
            for idx, col in indexes:
                cur.execute(f"CREATE INDEX [{idx}] ON [{name}] ({col})")
            log(f"CREATE  {name}")
            added += 1
        now = dt.datetime.now().replace(microsecond=0)
        if table_exists(conn, "T_Directory"):
            if cur.execute("SELECT COUNT(*) FROM [T_Directory] WHERE [Purpose] = ?", (DIRECTORY[0],)).fetchone()[0]:
                log(f"ok      T_Directory '{DIRECTORY[0]}' already set")
            else:
                cur.execute("INSERT INTO [T_Directory] ([Purpose], [Path]) VALUES (?, ?)", DIRECTORY)
                log(f"ADD     T_Directory '{DIRECTORY[0]}' = {DIRECTORY[1]}")
                added += 1
        else:
            log("skip    T_Directory is not in this database (the Hub then files PDFs under Z:\\Database\\Invoice)")
        if table_exists(conn, "T_Hub_Settings"):
            for key, value in SETTINGS:
                if cur.execute("SELECT COUNT(*) FROM [T_Hub_Settings] WHERE [SettingName] = ?", (key,)).fetchone()[0]:
                    log(f"ok      setting {key} already set")
                    continue
                cur.execute("INSERT INTO [T_Hub_Settings] ([SettingName], [SettingValue], [DateCreated], [CreatedBy]) VALUES (?, ?, ?, ?)",
                            (key, value, now, USER))
                log(f"ADD     setting {key} = {value}")
                added += 1
        else:
            log("skip    T_Hub_Settings is not in this database (run the Database Changes tool first; the Hub uses the defaults)")
    finally:
        conn.close()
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
```

- [ ] **Step 4: Write the gateway**

Create `access-hub/invoice_access.py`:

```python
# access-hub/invoice_access.py
"""
Everything the Hub does to invoices in Access: T_Invoices (header), T_InvoiceLines (lines) and T_InvoicePayments (payments received),
plus the readers the mirror refresh uses (the job and contact lists, T_TaxExemptionStatus and the invoice settings in T_Hub_Settings).
AccessBackend talks ODBC; MemoryBackend is the same interface for tests.

Named, bracketed columns only and every value a parameter. A save writes the header and its lines in ONE transaction: lines are
deleted only when their id is in `removed`, so a line added in Access meanwhile is never lost. Every write is re-read in the same
connection (ACE can hide a fresh commit from another connection for a few seconds). The four amounts on the header (Subtotal,
FreightBilled, CCCharge, TotalDue) are worked out here from the lines at every save (invoice_rules), never taken from the browser.
Until tools/add_invoice_tables_to_access.py has been run on the back end, every call raises TablesMissing.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime
from decimal import Decimal
from typing import Any, Callable, Optional

import invoice_rules as rules
from contacts_access import ConflictError, NotFound, ReferencedError, SavedNotReread  # noqa: F401  (shared error types)
from email_access import EmailConfigUnavailable  # noqa: F401
from invoice_rules import InvoiceError  # noqa: F401  (re-exported for callers)

logger = logging.getLogger("hub.invoice_access")

USER = "Hub (owner)"
INV, LINES, PAYS = "T_Invoices", "T_InvoiceLines", "T_InvoicePayments"
TABLES = (INV, LINES, PAYS)
_AUDIT = ["DateCreated", "DateModified", "CreatedBy", "ModifiedBy"]
_HEAD_KEYS = rules.KEYS + [k for k, _ in rules.COMPUTED]
SELECT_SQL = "SELECT " + ", ".join(f"[{c}]" for c in ["ID"] + [rules.COLUMN_OF[k] for k in _HEAD_KEYS] + _AUDIT) + f" FROM [{INV}]"
LINE_SELECT_SQL = ("SELECT " + ", ".join(f"[{c}]" for c in ["ID", "Invoice_ID", "Item_No", "Amount"] + [rules.LINE_COLUMN_OF[k] for k in rules.LINE_KEYS])
                   + f" FROM [{LINES}]")
PAY_SELECT_SQL = ("SELECT " + ", ".join(f"[{c}]" for c in ["ID"] + [rules.PAYMENT_COLUMN_OF[k] for k in rules.PAYMENT_KEYS] + _AUDIT)
                  + f" FROM [{PAYS}]")
PAID_SQL = f"SELECT [Inquiry_ID], SUM([Amount]) FROM [{PAYS}] GROUP BY [Inquiry_ID]"
SETTINGS_SQL = "SELECT [SettingName], [SettingValue] FROM [T_Hub_Settings] WHERE [SettingName] LIKE ?"

# Q_Job_List, inline (as in Purchasing): an invoice's Inquiry_ID is T_Inquiry.Inquiry_ID; the job name is the inquiry's project
# contact's Company and the proposed bill-to is the inquiry's customer.
JOBS_SQL = ("SELECT [i].[Inquiry_ID], [p].[Company], [c].[Company], [i].[Customer_ID], [i].[Inquiry_Number] FROM ([T_Inquiry] AS [i] "
            "LEFT JOIN [T_Contacts] AS [c] ON [i].[Customer_ID] = [c].[ID]) LEFT JOIN [T_Contacts] AS [p] ON [i].[Project_ID] = [p].[ID] "
            "WHERE [p].[Company] <> '' ORDER BY [p].[Company], [c].[Company], [i].[Inquiry_Number]")
# Who can be billed or shipped to: customers, company billing / shipping addresses and job sites (never the Password column)
CONTACTS_SQL = ("SELECT [ID], [Company], [First Name], [Last Name], [City], [State] FROM [T_Contacts] WHERE [Contact Type] LIKE ? "
                "OR [Contact Type] LIKE ? OR [Contact Type] LIKE ? ORDER BY [Company], [First Name], [Last Name]")
TAX_SQL = "SELECT [ID], [Excemption_Status] FROM [T_TaxExemptionStatus] ORDER BY [ID]"   # sic: the client's spelling


class TablesMissing(Exception):
    """The back end has not had tools/add_invoice_tables_to_access.py run on it yet."""

    def __init__(self, missing: list):
        super().__init__("The invoice tables are not in the Access database yet: " + ", ".join(missing))
        self.missing = list(missing)


class DuplicateNumber(Exception):
    def __init__(self, matches: list):
        super().__init__("invoice number already used")
        self.matches = matches


def _s(v) -> str:
    return (str(v) if v is not None else "").strip()


def person(first, last) -> str:
    first, last = _s(first), _s(last)
    return first + (", " + last if last else "")


def _iso(v: Any) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.replace(microsecond=0).isoformat()
    return str(v)


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _conv(kind: str, v):
    """An Access value as the API shows it: ids int, money float (Currency arrives as Decimal), dates ISO, text stripped."""
    if v is None:
        return None
    if kind == "lookup":
        return int(v) or None
    if kind in rules.MONEY_KINDS:
        return float(v)
    if kind == "date":
        return _iso(v)
    if isinstance(v, str):
        return v.strip() or None
    return v


def _as_api(values: dict) -> dict:
    return {k: (_iso(v) if isinstance(v, datetime) else float(v) if isinstance(v, Decimal) else v) for k, v in values.items()}


def row_from_access(r) -> dict:
    n = len(_HEAD_KEYS)
    out = {"id": int(r[0])}
    out.update({k: _conv(rules.KIND[k], v) for k, v in zip(_HEAD_KEYS, r[1:n + 1])})
    created, modified, created_by, modified_by = r[n + 1:n + 5]
    out.update(date_created=_iso(created), date_modified=_iso(modified), created_by=_s(created_by) or None, modified_by=_s(modified_by) or None)
    return out


def line_from_access(r) -> dict:
    out = {"id": int(r[0]), "invoice_id": int(r[1]), "item_no": None if r[2] is None else int(r[2]), "amount": None if r[3] is None else float(r[3])}
    out.update({k: _conv(rules.LINE_KIND[k], v) for k, v in zip(rules.LINE_KEYS, r[4:])})
    return out


def payment_from_access(r) -> dict:
    n = len(rules.PAYMENT_KEYS)
    out = {"id": int(r[0])}
    out.update({k: _conv(rules.PAYMENT_KIND[k], v) for k, v in zip(rules.PAYMENT_KEYS, r[1:n + 1])})
    out.update(date_created=_iso(r[n + 1]), created_by=_s(r[n + 3]) or None)
    return out


def missing_tables(conn) -> list:
    return [t for t in TABLES if not any(True for _ in conn.cursor().tables(table=t, tableType="TABLE"))]


# ── readers used by the mirror refresh (take an open cursor) ──────────────────────────────────────────────────────

def read_all_invoices(cur) -> list:
    cur.execute(SELECT_SQL + " ORDER BY [ID]")
    return [row_from_access(r) for r in cur.fetchall()]


def read_payment_totals(cur) -> dict:
    """{job (Inquiry_ID): Decimal sum of its payments}."""
    cur.execute(PAID_SQL)
    return {int(j): Decimal(str(t or 0)) for j, t in cur.fetchall() if j is not None}


def read_settings_rows(cur) -> dict:
    """The invoice rows of T_Hub_Settings ({SettingName: SettingValue}); {} when the table cannot be read."""
    try:
        cur.execute(SETTINGS_SQL, ("invoice%",))
        return {_s(n): _s(v) for n, v in cur.fetchall()}
    except Exception as e:  # noqa: BLE001 - no T_Hub_Settings yet: the defaults apply
        logger.info("invoice settings not read (%s)", e)
        return {}


LOOKUPS = (
    ("jobs", JOBS_SQL, (), lambda r: {"id": int(r[0]), "name": _s(r[1]), "customer": _s(r[2]),
                                      "customer_id": None if r[3] is None else int(r[3]), "inquiry_no": _s(r[4])}),
    ("contacts", CONTACTS_SQL, ("Customer%", "Company-%", "Job-%"),
     lambda r: {"id": int(r[0]), "name": _s(r[1]), "contact": person(r[2], r[3]), "place": ", ".join(p for p in (_s(r[4]), _s(r[5])) if p)}),
    ("tax_statuses", TAX_SQL, (), lambda r: {"id": int(r[0]), "name": _s(r[1])}),
)


def read_lookups(cur, prev: Optional[dict]) -> dict:
    """Every list the card offers. A list that cannot be read keeps its last good copy from `prev`."""
    out = {}
    for key, sql, params, make in LOOKUPS:
        try:
            if params:
                cur.execute(sql, params)
            else:
                cur.execute(sql)
            out[key] = [make(r) for r in cur.fetchall()]
        except Exception as e:  # noqa: BLE001 - keep the last good list
            out[key] = list((prev or {}).get(key) or [])
            logger.info("invoice lookup %s skipped (%s)", key, e)
    return out


# ── backends ──────────────────────────────────────────────────────────────────────────────────────────────────────

class MemoryBackend:
    """The same interface held in memory, for tests. A save is all-or-nothing, like the Access transaction."""

    def __init__(self):
        self.invoices: dict = {}
        self.lines: dict = {}
        self.payments: dict = {}
        self.settings: dict = {}
        self.down = False
        self.missing: list = []
        self.fail_save = False
        self._next = {"inv": 1, "line": 1, "pay": 1}
        self._tick = 0

    def _check(self):
        if self.down:
            raise EmailConfigUnavailable("Access is not reachable")
        if self.missing:
            raise TablesMissing(self.missing)

    def _id(self, kind: str) -> int:
        n = self._next[kind]
        self._next[kind] = n + 1
        return n

    def _stamp(self) -> str:
        self._tick += 1
        return f"2026-11-23T09:{self._tick // 60:02d}:{self._tick % 60:02d}"

    def read_invoice(self, invoice_id):
        self._check()
        r = self.invoices.get(int(invoice_id))
        return dict(r) if r else None

    def numbers(self):
        self._check()
        return [{"id": r["id"], "invoice_no": r.get("invoice_no")} for r in self.invoices.values() if r.get("invoice_no")]

    def list_lines(self, invoice_id):
        self._check()
        rows = [dict(ln) for ln in self.lines.values() if ln["invoice_id"] == int(invoice_id)]
        return sorted(rows, key=lambda ln: (ln.get("item_no") or 0, ln["id"]))

    def _put_line(self, invoice_id, vals):
        lid = self._id("line")
        row = dict.fromkeys(rules.LINE_KEYS)
        row.update(item_no=None, amount=None)
        row.update(_as_api(vals))
        row.update(id=lid, invoice_id=int(invoice_id))
        self.lines[lid] = row

    def insert_invoice(self, values, lines, user):
        self._check()
        if self.fail_save:
            raise RuntimeError("save failed")
        iid, stamp = self._id("inv"), self._stamp()
        row = dict.fromkeys(_HEAD_KEYS)
        row.update(_as_api(values))
        row.update(id=iid, date_created=stamp, date_modified=stamp, created_by=user, modified_by=user)
        self.invoices[iid] = row
        for vals in lines:
            self._put_line(iid, vals)
        return dict(row), self.list_lines(iid)

    def save_invoice(self, invoice_id, values, deletes, updates, inserts, user):
        self._check()
        if self.fail_save:
            raise RuntimeError("save failed")
        iid = int(invoice_id)
        for lid in deletes:
            self.lines.pop(int(lid), None)
        for lid, vals in updates.items():
            self.lines[int(lid)].update(_as_api(vals))
        for vals in inserts:
            self._put_line(iid, vals)
        self.invoices[iid].update(_as_api(values), date_modified=self._stamp(), modified_by=user)
        return dict(self.invoices[iid]), self.list_lines(iid)

    def delete_invoice(self, invoice_id):
        self._check()
        iid = int(invoice_id)
        for lid in [k for k, ln in self.lines.items() if ln["invoice_id"] == iid]:
            del self.lines[lid]
        self.invoices.pop(iid, None)

    def count_payments(self, invoice_id):
        self._check()
        return sum(1 for p in self.payments.values() if p.get("invoice_id") == int(invoice_id))

    def list_payments(self, inquiry_id):
        self._check()
        return sorted((dict(p) for p in self.payments.values() if p["inquiry_id"] == int(inquiry_id)), key=lambda p: (str(p.get("pay_date")), p["id"]))

    def read_payment(self, payment_id):
        self._check()
        p = self.payments.get(int(payment_id))
        return dict(p) if p else None

    def add_payment(self, values, user):
        self._check()
        pid = self._id("pay")
        row = dict.fromkeys(rules.PAYMENT_KEYS)
        row.update(_as_api(values))
        row.update(id=pid, date_created=self._stamp(), created_by=user)
        self.payments[pid] = row
        return dict(row)

    def delete_payment(self, payment_id):
        self._check()
        self.payments.pop(int(payment_id), None)

    def read_settings(self):
        if self.down:
            raise EmailConfigUnavailable("Access is not reachable")
        return dict(self.settings)


class AccessBackend:
    """The real thing: pyodbc against the company database. `conn_factory` lets a test point it at a scratch copy."""

    def __init__(self, conn_factory: Optional[Callable] = None):
        self._factory = conn_factory
        self._tables_ok = False

    def _conn(self, tx: bool = False):
        if self._factory:
            conn = self._factory()
        else:
            from access_bridge_test import get_connection
            try:
                conn = get_connection()
            except Exception as e:  # noqa: BLE001
                raise EmailConfigUnavailable(f"Access is not reachable: {e}") from e
        try:
            if tx:
                conn.autocommit = False     # the Hub's connection is autocommit; a rollback needs a real transaction (set before any query)
            if not self._tables_ok:
                missing = missing_tables(conn)
                if missing:
                    raise TablesMissing(missing)
                self._tables_ok = True
        except Exception:
            conn.close()
            raise
        return conn

    def _read(self, cur, invoice_id) -> Optional[dict]:
        r = cur.execute(SELECT_SQL + " WHERE [ID] = ?", (int(invoice_id),)).fetchone()
        return row_from_access(r) if r else None

    def _lines(self, cur, invoice_id) -> list:
        cur.execute(LINE_SELECT_SQL + " WHERE [Invoice_ID] = ? ORDER BY [Item_No], [ID]", (int(invoice_id),))
        return [line_from_access(r) for r in cur.fetchall()]

    def read_invoice(self, invoice_id):
        conn = self._conn()
        try:
            return self._read(conn.cursor(), invoice_id)
        finally:
            conn.close()

    def numbers(self):
        conn = self._conn()
        try:
            cur = conn.cursor()
            cur.execute(f"SELECT [ID], [Invoice_No] FROM [{INV}] WHERE [Invoice_No] IS NOT NULL")
            return [{"id": int(i), "invoice_no": _s(n)} for i, n in cur.fetchall()]
        finally:
            conn.close()

    def list_lines(self, invoice_id):
        conn = self._conn()
        try:
            return self._lines(conn.cursor(), invoice_id)
        finally:
            conn.close()

    @staticmethod
    def _insert_line(cur, invoice_id: int, vals: dict) -> None:
        cols = ["Invoice_ID"] + [rules.LINE_COLUMN_OF[k] for k in vals]
        cur.execute(f"INSERT INTO [{LINES}] ({', '.join(f'[{c}]' for c in cols)}) VALUES ({', '.join('?' for _ in cols)})",
                    (invoice_id, *vals.values()))

    def insert_invoice(self, values, lines, user):
        """One transaction: the header, its new id (@@IDENTITY, this connection only), then the lines."""
        conn = self._conn(tx=True)
        try:
            cur = conn.cursor()
            now = _now()
            try:
                cols = [rules.COLUMN_OF[k] for k in values] + _AUDIT
                cur.execute(f"INSERT INTO [{INV}] ({', '.join(f'[{c}]' for c in cols)}) VALUES ({', '.join('?' for _ in cols)})",
                            (*values.values(), now, now, user, user))
                iid = int(cur.execute("SELECT @@IDENTITY").fetchone()[0])
                for vals in lines:
                    self._insert_line(cur, iid, vals)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            row = self._read(cur, iid)
            if row is None:
                raise SavedNotReread(iid)
            return row, self._lines(cur, iid)
        finally:
            conn.close()

    def save_invoice(self, invoice_id, values, deletes, updates, inserts, user):
        """One transaction: delete the removed lines, update the changed ones, insert the new ones, write and stamp the header.
        Any failure rolls every step back."""
        conn = self._conn(tx=True)
        try:
            cur = conn.cursor()
            now, iid = _now(), int(invoice_id)
            try:
                for lid in deletes:
                    cur.execute(f"DELETE FROM [{LINES}] WHERE [ID] = ? AND [Invoice_ID] = ?", (int(lid), iid))
                for lid, vals in updates.items():
                    sets = [f"[{rules.LINE_COLUMN_OF[k]}] = ?" for k in vals]
                    cur.execute(f"UPDATE [{LINES}] SET {', '.join(sets)} WHERE [ID] = ? AND [Invoice_ID] = ?", (*vals.values(), int(lid), iid))
                for vals in inserts:
                    self._insert_line(cur, iid, vals)
                sets = [f"[{rules.COLUMN_OF[k]}] = ?" for k in values] + ["[DateModified] = ?", "[ModifiedBy] = ?"]
                cur.execute(f"UPDATE [{INV}] SET {', '.join(sets)} WHERE [ID] = ?", (*values.values(), now, user, iid))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            row = self._read(cur, iid)
            if row is None:
                raise NotFound(invoice_id)
            return row, self._lines(cur, iid)
        finally:
            conn.close()

    def delete_invoice(self, invoice_id):
        conn = self._conn(tx=True)
        try:
            cur = conn.cursor()
            try:
                cur.execute(f"DELETE FROM [{LINES}] WHERE [Invoice_ID] = ?", (int(invoice_id),))
                cur.execute(f"DELETE FROM [{INV}] WHERE [ID] = ?", (int(invoice_id),))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        finally:
            conn.close()

    def count_payments(self, invoice_id):
        conn = self._conn()
        try:
            return int(conn.cursor().execute(f"SELECT COUNT(*) FROM [{PAYS}] WHERE [Invoice_ID] = ?", (int(invoice_id),)).fetchone()[0])
        finally:
            conn.close()

    def list_payments(self, inquiry_id):
        conn = self._conn()
        try:
            cur = conn.cursor()
            cur.execute(PAY_SELECT_SQL + " WHERE [Inquiry_ID] = ? ORDER BY [Pay_Date], [ID]", (int(inquiry_id),))
            return [payment_from_access(r) for r in cur.fetchall()]
        finally:
            conn.close()

    def read_payment(self, payment_id):
        conn = self._conn()
        try:
            r = conn.cursor().execute(PAY_SELECT_SQL + " WHERE [ID] = ?", (int(payment_id),)).fetchone()
            return payment_from_access(r) if r else None
        finally:
            conn.close()

    def add_payment(self, values, user):
        conn = self._conn()
        try:
            cur = conn.cursor()
            now = _now()
            cols = [rules.PAYMENT_COLUMN_OF[k] for k in values] + _AUDIT
            cur.execute(f"INSERT INTO [{PAYS}] ({', '.join(f'[{c}]' for c in cols)}) VALUES ({', '.join('?' for _ in cols)})",
                        (*values.values(), now, now, user, user))
            pid = int(cur.execute("SELECT @@IDENTITY").fetchone()[0])
            conn.commit()
            r = cur.execute(PAY_SELECT_SQL + " WHERE [ID] = ?", (pid,)).fetchone()
            if r is None:
                raise SavedNotReread(pid)
            return payment_from_access(r)
        finally:
            conn.close()

    def delete_payment(self, payment_id):
        conn = self._conn()
        try:
            conn.cursor().execute(f"DELETE FROM [{PAYS}] WHERE [ID] = ?", (int(payment_id),))
            conn.commit()
        finally:
            conn.close()

    def read_settings(self):
        conn = self._conn()
        try:
            return read_settings_rows(conn.cursor())
        finally:
            conn.close()


_backend: Any = None


def set_backend(b: Any) -> None:
    global _backend
    _backend = b


def _be(backend: Any = None):
    return backend or _backend or AccessBackend()


# ── service ───────────────────────────────────────────────────────────────────────────────────────────────────────

_WRITE_LOCK = threading.Lock()   # shortcut: per-process only; a second Hub process on the same Access is not covered


def require_invoice(invoice_id: int, *, backend: Any = None) -> dict:
    row = _be(backend).read_invoice(invoice_id)
    if row is None:
        raise NotFound(invoice_id)
    return row


def list_lines(invoice_id: int, *, backend: Any = None) -> list:
    return _be(backend).list_lines(invoice_id)


def _all_numbers(be: Any) -> list:
    """Access's numbers plus the mirror's: ACE can hide a fresh commit for a few seconds, so back-to-back saves must still see it."""
    rows = list(be.numbers())
    try:
        from mirror.store import mirror_store
        seen = {int(r["id"]) for r in rows}
        rows += [r for r in mirror_store().invoice_numbers() if int(r["id"]) not in seen]
    except Exception:  # noqa: BLE001 - no mirror yet: Access alone
        pass
    return rows


def next_number(*, enabled: bool = True, backend: Any = None) -> str:
    if not enabled:
        return ""
    return rules.suggest_invoice_no([r["invoice_no"] for r in _all_numbers(_be(backend))])


def _check_number(be: Any, no: Optional[str], exclude_id: Optional[int]) -> None:
    dupes = rules.find_duplicates(no, _all_numbers(be), exclude_id)
    if dupes:
        raise DuplicateNumber(dupes)


def _same(kind: str, a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    try:
        if kind == "date":
            return str(rules.parse_date(a) or a)[:10] == str(rules.parse_date(b) or b)[:10]
        if kind in rules.MONEY_KINDS:
            return rules.dec(a) == rules.dec(b)
        if kind == "lookup":
            return int(a) == int(b)
        return str(a) == str(b)
    except (TypeError, ValueError):
        return False


def _changed_only(payload: dict, current: dict, kinds: dict) -> dict:
    """The payload keys whose value differs from what Access holds. Unchanged values are never re-validated or re-written."""
    out = {}
    for k, v in payload.items():
        if k not in kinds:
            continue
        a = (v.strip() or None) if isinstance(v, str) else v
        if not _same(kinds[k], a, current.get(k)):
            out[k] = v
    return out


def _check_stamp(current: dict, expected_modified: Optional[str]) -> None:
    if (current.get("date_modified") or None) != (expected_modified or None):
        raise ConflictError(current.get("modified_by"), current.get("date_modified"), current)


def _line_errors(errors: dict, i: int, fields: dict) -> None:
    errors.update({f"lines.{i}.{k}": m for k, m in fields.items()})


def _new_line(raw: dict, i: int, errors: dict) -> Optional[dict]:
    item = {k: v for k, v in (raw or {}).items() if k != "id"}
    try:
        vals = rules.clean_line(item)
    except InvoiceError as e:
        _line_errors(errors, i, e.fields)
        return None
    missing = rules.check_line(vals, new=True)
    if missing:
        _line_errors(errors, i, missing)
        return None
    return {k: v for k, v in vals.items() if v is not None}


def create_invoice(payload: dict, lines: Optional[list] = None, *, cfg: Optional[dict] = None, backend: Any = None) -> tuple:
    """A new invoice and its lines in one transaction; returns (header, lines). Missing settings-driven values (freight mark-up; the
    card fee on a card invoice) are filled from `cfg` (invoice_rules.settings) so the invoice keeps the rate it was made with."""
    with _WRITE_LOCK:
        return _create_invoice(payload, lines or [], cfg or rules.settings({}), backend)


def _create_invoice(payload, lines, cfg, backend) -> tuple:
    be = _be(backend)
    errors = {}
    try:
        values = rules.clean(payload)
    except InvoiceError as e:
        values, errors = None, dict(e.fields)
    new = [_new_line(raw, i, errors) for i, raw in enumerate(lines)]
    if values is not None:
        values["status"] = values.get("status") or "Draft"
        if values.get("freight_markup") is None:
            values["freight_markup"] = cfg["freight_markup"]
        if values.get("invoice_type") == rules.CARD:
            for k in ("cc_percent", "cc_fixed"):
                if values.get(k) is None:
                    values[k] = cfg[k]
        errors.update(rules.check_required(values))       # what is missing, reported with the line errors in one go
    if errors:
        raise InvoiceError(errors)
    rules.check_status("Draft", values["status"])
    _check_number(be, values["invoice_no"], None)
    for n, vals in enumerate(new, 1):
        vals.update(item_no=n, amount=rules.line_amount(vals.get("qty"), vals.get("unit_price")))
    values.update(rules.computed(values["invoice_type"], values, new))
    return be.insert_invoice({k: v for k, v in values.items() if v is not None}, new, USER)


def save_invoice(invoice_id: int, payload: dict, lines: Optional[list], *, expected_modified: Optional[str], removed: Optional[list] = None,
                 backend: Any = None) -> tuple:
    """Apply the browser's header and line changes in one Access transaction and return (header, all lines). `lines` is what the
    browser holds: an item with an `id` is an existing line (only its changed keys need be sent), one without is new. Only ids in
    `removed` are deleted (unknown ids ignored); lines in Access that were neither sent nor removed (added there meanwhile) are left
    alone. New lines go after the highest Item_No; sent lines keep their Item_No slots (reordering swaps them). The stored amounts are
    worked out again from the full line set. An invoice that is not a Draft takes a status change and notes only."""
    with _WRITE_LOCK:
        return _save_invoice(invoice_id, payload or {}, lines or [], expected_modified, removed, backend)


def _save_invoice(invoice_id, payload, lines, expected_modified, removed, backend) -> tuple:
    be = _be(backend)
    current = require_invoice(invoice_id, backend=be)
    _check_stamp(current, expected_modified)
    have = {ln["id"]: ln for ln in be.list_lines(invoice_id)}
    deletes = sorted({int(x) for x in (removed or [])} & set(have))
    errors = {}
    try:
        values = rules.clean(_changed_only(payload, current, rules.KIND))
    except InvoiceError as e:
        values, errors = {}, dict(e.fields)
    next_no = max([int(ln.get("item_no") or 0) for ln in have.values()] + [0])
    sent = [int(x["id"]) for x in lines if x and x.get("id") is not None and int(x["id"]) in have and int(x["id"]) not in deletes]
    slots = dict(zip(sent, sorted(int(have[i].get("item_no") or 0) for i in sent)))
    updates, inserts, seen = {}, [], set()
    for i, raw in enumerate(lines):
        item = dict(raw or {})
        lid = item.pop("id", None)
        if lid is None:
            vals = _new_line(item, i, errors)
            if vals is not None:
                next_no += 1
                vals.update(item_no=next_no, amount=rules.line_amount(vals.get("qty"), vals.get("unit_price")))
                inserts.append(vals)
            continue
        lid = int(lid)
        old = have.get(lid)
        if old is None or lid in seen or lid in deletes:     # deleted meanwhile, sent twice, or sent and removed: the screen is out of date
            raise ConflictError(current.get("modified_by"), current.get("date_modified"), current)
        seen.add(lid)
        try:
            vals = rules.clean_line(_changed_only(item, old, rules.LINE_KIND))
        except InvoiceError as e:
            _line_errors(errors, i, e.fields)
            continue
        missing = rules.check_line(vals, new=False)
        if missing:
            _line_errors(errors, i, missing)
            continue
        if "qty" in vals or "unit_price" in vals:
            vals["amount"] = rules.line_amount(vals.get("qty", old.get("qty")), vals.get("unit_price", old.get("unit_price")))
        if slots.get(lid) and old.get("item_no") != slots[lid]:
            vals["item_no"] = slots[lid]
        if vals:
            updates[lid] = vals
    if errors:
        raise InvoiceError(errors)
    rules.check_locked(current, values, bool(deletes or updates or inserts))
    if "status" in values:
        rules.check_status(current.get("status"), values["status"] or "")
    missing = rules.check_required(values, partial=True)
    if missing:
        raise InvoiceError(missing)
    if values.get("invoice_no"):
        _check_number(be, values["invoice_no"], int(invoice_id))
    merged = {**current, **values}
    final = [{**ln, **updates.get(lid, {})} for lid, ln in have.items() if lid not in deletes] + inserts
    for k, v in rules.computed(merged.get("invoice_type"), merged, final).items():
        if not _same("money", v, current.get(k)):
            values[k] = v
    if not (values or deletes or updates or inserts):
        return current, list(have.values())
    return be.save_invoice(invoice_id, values, deletes, updates, inserts, USER)


def list_references(invoice_id: int, *, backend: Any = None) -> list:
    """What stops a delete: payments recorded against the invoice. Fails safe: if the check cannot finish, the invoice counts as in use."""
    be = _be(backend)
    require_invoice(invoice_id, backend=be)
    try:
        n = be.count_payments(invoice_id)
    except (EmailConfigUnavailable, TablesMissing):
        raise
    except Exception as e:  # noqa: BLE001 - any failing lookup means we cannot prove it is unused
        logger.warning("payment check for invoice %s failed: %s", invoice_id, e)
        return [{"where": "payment check could not finish", "count": 1}]
    return [{"where": f"{n} payment{'s' if n != 1 else ''} recorded against it", "count": n}] if n else []


def delete_invoice(invoice_id: int, *, backend: Any = None) -> None:
    """Only a Draft with no payments can be deleted (its lines go with it); anything else is voided instead."""
    be = _be(backend)
    row = require_invoice(invoice_id, backend=be)
    if (row.get("status") or "Draft") != "Draft":
        raise InvoiceError({"status": "Only a draft invoice can be deleted. Void it instead."})
    refs = list_references(invoice_id, backend=be)
    if refs:
        raise ReferencedError(refs)
    be.delete_invoice(invoice_id)


def list_payments(inquiry_id: int, *, backend: Any = None) -> list:
    return _be(backend).list_payments(inquiry_id)


def add_payment(payload: dict, *, backend: Any = None) -> dict:
    """A payment received for a job (optionally tied to one invoice). Never any card or bank details: date, amount, reference only."""
    be = _be(backend)
    values = rules.clean_payment(payload or {})
    missing = rules.check_payment(values)
    if missing:
        raise InvoiceError(missing)
    if values.get("invoice_id"):
        inv = require_invoice(values["invoice_id"], backend=be)
        if inv.get("inquiry_id") != values["inquiry_id"]:
            raise InvoiceError({"invoice_id": "That invoice belongs to another job"})
    return be.add_payment({k: v for k, v in values.items() if v is not None}, USER)


def delete_payment(payment_id: int, *, backend: Any = None) -> dict:
    """Removes the payment and returns it (the caller re-works the job's balance)."""
    be = _be(backend)
    p = be.read_payment(payment_id)
    if p is None:
        raise NotFound(payment_id)
    be.delete_payment(payment_id)
    return p


def received_for(inquiry_id: int, *, backend: Any = None) -> Decimal:
    return sum((rules.dec(p.get("amount")) or Decimal(0) for p in list_payments(inquiry_id, backend=backend)), Decimal(0))


def load_settings(*, backend: Any = None) -> dict:
    return rules.settings(_be(backend).read_settings())
```

- [ ] **Step 5: Run the tests**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe -m pytest test_invoice_access.py test_invoice_rules.py -q -p no:cacheprovider`
Expected: `31 passed`.

Also check the tool starts on its own (no Hub modules): `..\.venv\Scripts\python.exe -B -I tools\add_invoice_tables_to_access.py --help` prints the usage and exits 0.

No commit (owner rule).

---

### Task 3: Real Access on a temporary copy (tool + gateway integration)

**Files:**
- Test: `access-hub/test_invoice_access_db.py`

**Interfaces:**
- Consumes: `tools/add_invoice_tables_to_access.main`, `invoice_access.AccessBackend(conn_factory)`, the service functions and readers of Task 2.
- Produces: nothing new; proves the DDL, the transaction, `@@IDENTITY`, Currency money and the open-file refusal on real ACE.

The test copies `D:\HubDev\e2e\DBMS_be.e2e.accdb` into pytest's `tmp_path` and only ever opens the copies (one module-wide copy on which the tool runs, plus throw-away copies for the "missing tables" and "file is open" cases). It is skipped when the scratch file is absent. Rows it creates use `ZZPLAN-` numbers (and one `50714`) and are deleted again; the copy is thrown away anyway.

- [ ] **Step 1: Write the test**

```python
# access-hub/test_invoice_access_db.py
"""The tables tool and AccessBackend against a COPY of the scratch Access database made inside the test (never the live share,
never the scratch file itself). Skipped when the scratch file is not there."""
import shutil
import sys
from decimal import Decimal
from pathlib import Path

import pytest

import invoice_access as ia
import invoice_rules as rules

sys.path.insert(0, str(Path(__file__).parent / "tools"))
import add_invoice_tables_to_access as tool  # noqa: E402

SCRATCH = Path(r"D:\HubDev\e2e\DBMS_be.e2e.accdb")
pytestmark = pytest.mark.skipif(not SCRATCH.is_file(), reason="scratch Access database not available")


def _factory(path):
    import pyodbc

    def make():
        # autocommit like the Hub's real connection (access_bridge_test.get_connection): proves the save transaction switches it off
        return pyodbc.connect(f"DRIVER={{Microsoft Access Driver (*.mdb, *.accdb)}};DBQ={path};", autocommit=True)
    return make


@pytest.fixture(scope="module")
def copy(tmp_path_factory):
    dst = tmp_path_factory.mktemp("inv") / "scratch.accdb"
    shutil.copy2(SCRATCH, dst)
    return dst


@pytest.fixture(scope="module")
def ready(copy):
    assert tool.main(["--be", str(copy)]) == 0
    return copy


@pytest.fixture()
def be(ready, monkeypatch):
    import mirror.store as ms
    monkeypatch.setattr(ms, "mirror_store", lambda: (_ for _ in ()).throw(RuntimeError("no mirror")))   # Access alone
    return ia.AccessBackend(conn_factory=_factory(ready))


@pytest.fixture()
def look(be):
    conn = be._conn()
    try:
        return ia.read_lookups(conn.cursor(), {})
    finally:
        conn.close()


def test_before_the_tool_every_call_says_the_tables_are_missing(tmp_path):
    raw = tmp_path / "raw.accdb"
    shutil.copy2(SCRATCH, raw)
    with pytest.raises(ia.TablesMissing) as e:
        ia.AccessBackend(conn_factory=_factory(raw)).numbers()
    assert e.value.missing == ["T_Invoices", "T_InvoiceLines", "T_InvoicePayments"]


def test_tool_made_a_backup_the_tables_the_folder_row_and_the_settings(ready, capsys):
    assert list(ready.parent.glob("scratch.backup-*-invoices.accdb"))
    conn = _factory(ready)()
    try:
        cur = conn.cursor()
        cols = {c.column_name: c.type_name for c in cur.columns(table="T_Invoices")}
        assert cols["ID"] == "COUNTER" and cols["TotalDue"] == "CURRENCY" and cols["CCPercent"] == "CURRENCY" and cols["Notes"] == "LONGCHAR"
        assert {c.column_name for c in cur.columns(table="T_InvoiceLines")} == {"ID", "Invoice_ID", "Item_No", "Qty", "Description",
                                                                                "Unit_Price", "Amount", "Notes"}
        assert cur.execute("SELECT [Path] FROM [T_Directory] WHERE [Purpose] = ?", ("Invoice Documents",)).fetchone()[0] == r"Z:\Database\Invoice"
        got = dict(cur.execute("SELECT [SettingName], [SettingValue] FROM [T_Hub_Settings] WHERE [SettingName] LIKE 'invoice%'").fetchall())
    finally:
        conn.close()
    assert got["invoice_cc_percent"] == "3.4" and got["invoice_cc_fixed"] == "0.30" and got["invoice_freight_markup"] == "15"
    assert rules.settings(got)["company_header"].splitlines()[0] == "Chicago BiFold"
    capsys.readouterr()
    assert tool.main(["--be", str(ready), "--no-backup"]) == 0                       # second run: nothing to do
    assert "everything was already in place" in capsys.readouterr().out


def test_tool_refuses_a_file_that_is_open_or_missing(tmp_path, capsys):
    raw = tmp_path / "open.accdb"
    shutil.copy2(SCRATCH, raw)
    held = _factory(raw)()                                                           # someone has the database open
    try:
        assert tool.main(["--be", str(raw)]) == 1
    finally:
        held.close()
    assert "Close Access" in capsys.readouterr().out and not list(tmp_path.glob("*.backup-*"))
    assert tool.main(["--be", str(tmp_path / "nope.accdb")]) == 1


def test_lookups_jobs_contacts_and_tax_statuses_read_from_the_real_tables(look):
    assert len(look["jobs"]) > 1000 and {"id", "name", "customer", "customer_id", "inquiry_no"} == set(look["jobs"][0])
    assert len(look["contacts"]) > 1000 and set(look["contacts"][0]) == {"id", "name", "contact", "place"}   # never the Password column
    assert look["tax_statuses"][0] == {"id": 1, "name": "Non Excempt"}


def test_create_save_and_delete_round_trip_with_exact_money(be, look):
    job = look["jobs"][0]
    head = {"inquiry_id": job["id"], "invoice_type": "Credit Card", "invoice_no": "ZZPLAN-50720", "invoice_date": "2026-11-16",
            "bill_to_id": look["contacts"][0]["id"], "freight_cost": 24, "freight_markup": 0, "cc_percent": 3.4, "cc_fixed": 0.3,
            "notes": "n" * 3000}
    row, lines = ia.create_invoice(head, [{"qty": 2, "description": "Bifold Lever Handle in C2 Finish", "unit_price": 29.58},
                                          {"qty": 2, "description": "Bifold Twinbolt Lock Mechanism", "unit_price": 47.94}], backend=be)
    assert (row["subtotal"], row["freight_billed"], row["cc_charge"], row["total_due"]) == (155.04, 24.0, 6.62, 185.66)
    assert row["created_by"] == ia.USER and row["invoice_date"].startswith("2026-11-16") and len(row["notes"]) == 3000
    assert [(ln["item_no"], ln["amount"]) for ln in lines] == [(1, 59.16), (2, 95.88)]
    a, b = lines
    row, lines = ia.save_invoice(row["id"], {"tax_amount": "1.005"}, [{"id": b["id"], "qty": "1.5"}, {"description": "Lump sum", "unit_price": "0.0049"}],
                                 removed=[a["id"]], expected_modified=row["date_modified"], backend=be)
    assert [(ln["item_no"], ln["qty"], ln["amount"]) for ln in lines] == [(2, 1.5, 71.91), (3, None, 0.0)]
    assert (row["subtotal"], row["tax_amount"]) == (71.91, 1.005)      # Currency keeps four decimals; the totals use cents
    conn = be._conn()
    try:
        assert conn.cursor().execute("SELECT [TotalDue] FROM [T_Invoices] WHERE [ID] = ?", (row["id"],)).fetchone()[0] == Decimal("100.6500")   # (71.91 + 24 + 1.01 + 0.30) / 0.966, up
    finally:
        conn.close()
    ia.delete_invoice(row["id"], backend=be)
    assert be.read_invoice(row["id"]) is None and be.list_lines(row["id"]) == []


class _FailOnLineInsert:
    """Wraps a pyodbc connection: every INSERT into T_InvoiceLines fails, as a locked table or a bad value would."""

    def __init__(self, conn):
        self._c = conn

    @property
    def autocommit(self):
        return self._c.autocommit

    @autocommit.setter
    def autocommit(self, value):
        self._c.autocommit = value

    def cursor(self):
        return _FailingCursor(self._c.cursor())

    def commit(self):
        self._c.commit()

    def rollback(self):
        self._c.rollback()

    def close(self):
        self._c.close()


class _FailingCursor:
    def __init__(self, cur):
        self._cur = cur

    def tables(self, **kw):
        return self._cur.tables(**kw)

    def execute(self, sql, *args):
        if sql.startswith("INSERT INTO [T_InvoiceLines]"):
            raise RuntimeError("simulated failure")
        self._cur.execute(sql, *args)
        return self

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()


def test_a_failed_save_rolls_back_the_header_and_every_line(be, look, ready):
    head = {"inquiry_id": look["jobs"][0]["id"], "invoice_type": "Final", "invoice_no": "ZZPLAN-2", "invoice_date": "2026-11-16",
            "bill_to_id": look["contacts"][0]["id"]}
    row, lines = ia.create_invoice(head, [{"qty": 1, "description": "a", "unit_price": 5}], backend=be)
    bad = ia.AccessBackend(conn_factory=lambda: _FailOnLineInsert(_factory(ready)()))
    with pytest.raises(RuntimeError):
        ia.save_invoice(row["id"], {"tax_amount": 9}, [{"id": lines[0]["id"], "qty": 9}, {"description": "b"}], expected_modified=row["date_modified"],
                        backend=bad)
    assert [(ln["id"], ln["qty"]) for ln in ia.list_lines(row["id"], backend=be)] == [(lines[0]["id"], 1.0)]
    again = be.read_invoice(row["id"])
    assert again["tax_amount"] is None and again["date_modified"] == row["date_modified"]
    with pytest.raises(RuntimeError):                                                  # a failed create leaves no header behind
        ia.create_invoice({**head, "invoice_no": "ZZPLAN-3"}, [{"description": "x"}], backend=bad)
    assert not any(r["invoice_no"] == "ZZPLAN-3" for r in be.numbers())
    ia.delete_invoice(row["id"], backend=be)


def test_lines_added_in_access_meanwhile_survive(be, look):
    head = {"inquiry_id": look["jobs"][0]["id"], "invoice_type": "Deposit", "invoice_no": "ZZPLAN-4", "invoice_date": "2026-11-16",
            "bill_to_id": look["contacts"][0]["id"]}
    row, (a, b) = ia.create_invoice(head, [{"description": "a", "qty": 1, "unit_price": 10}, {"description": "b", "qty": 1, "unit_price": 20}], backend=be)
    other, lines = be.save_invoice(row["id"], {}, [], {}, [{"description": "added in Access", "qty": 1, "unit_price": 3, "item_no": 3, "amount": 3}], "Access user")
    extra = lines[-1]
    row, lines = ia.save_invoice(row["id"], {}, [{"id": b["id"], "qty": 2}], removed=[a["id"], 987654321], expected_modified=other["date_modified"], backend=be)
    assert [ln["id"] for ln in lines] == [b["id"], extra["id"]] and (row["subtotal"], row["total_due"]) == (43.0, 21.5)
    ia.delete_invoice(row["id"], backend=be)


def test_numbers_duplicates_payments_and_settings_on_the_real_tables(be, look):
    job = look["jobs"][0]["id"]
    head = {"inquiry_id": job, "invoice_type": "Final", "invoice_no": "50714", "invoice_date": "2026-11-02", "bill_to_id": look["contacts"][0]["id"]}
    row, _ = ia.create_invoice(head, [], backend=be)
    assert ia.next_number(backend=be) == "50715"
    with pytest.raises(ia.DuplicateNumber):
        ia.create_invoice({**head, "invoice_no": "50714 "}, [], backend=be)
    p = ia.add_payment({"inquiry_id": job, "invoice_id": row["id"], "pay_date": "2026-11-02", "amount": "31034.21", "reference": "check 1001"}, backend=be)
    assert (p["amount"], p["reference"], p["pay_date"][:10], p["created_by"]) == (31034.21, "check 1001", "2026-11-02", ia.USER)
    assert ia.received_for(job, backend=be) == Decimal("31034.21")
    with pytest.raises(ia.ReferencedError):
        ia.delete_invoice(row["id"], backend=be)
    conn = be._conn()
    try:
        assert ia.read_payment_totals(conn.cursor())[job] == Decimal("31034.21")
    finally:
        conn.close()
    ia.delete_payment(p["id"], backend=be)
    ia.delete_invoice(row["id"], backend=be)
    assert str(ia.load_settings(backend=be)["cc_percent"]) == "3.4"
```

- [ ] **Step 2: Run it**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe -m pytest test_invoice_access_db.py -q -p no:cacheprovider`
Expected: `8 passed` in about 35 s (or `8 skipped` on a PC without the scratch file). A failure here means the code from Task 2 does not match real ACE: fix the gateway or the tool, never the test's expectations of the workbook numbers.

No commit (owner rule).

---

### Task 4: Mirror table `invoices` and the refresh

**Files:**
- Modify: `access-hub/mirror/store.py` (constants block near `_PURCHASE_SEARCH`, `__init__`, `_init_schema`, a new section after `purchase_type_counts`)
- Modify: `access-hub/mirror/refresh.py` (new `refresh_invoices` after `refresh_purchase_docs`; `refresh_all`)
- Modify: `access-hub/test_mirror_refresh.py` (the isolated-stages expectation)
- Test: `access-hub/test_invoice_mirror.py`

**Interfaces:**
- Consumes: `invoice_access.missing_tables`, `read_lookups`, `read_settings_rows`, `read_all_invoices`, `read_payment_totals`, `TABLES`, `_HEAD_KEYS`; `invoice_rules.name_maps`, `with_names`, `job_balance`.
- Produces: `MirrorStore.replace_invoices(rows, now=None) -> int`, `upsert_invoice(row)`, `remove_invoice(id, now=None)`, `get_invoice(id) -> dict | None` (the stored header JSON plus `balance`), `invoice_numbers() -> [{id, invoice_no}]`, `invoices_for_job(inquiry_id) -> list`, `set_job_balance(inquiry_id, outstanding)`, `list_invoices(q, invoice_type, status, date_from, date_to, inquiry_id, sort, desc, page, page_size, number, customer_q, job_q, notes) -> {"items", "total"}` (sorts `date type number customer job status total balance`), `invoice_type_counts(...) -> [{"invoice_type", "count"}]` (always the three types, in order); `refresh.refresh_invoices(store=None, conn_factory=None) -> {"invoices": n}` or `{"invoices": None, "missing": [...]}`; mirror meta `invoice_lookups`, `invoice_settings` (raw T_Hub_Settings rows), `invoice_tables_missing`, `invoice_received` (`{str(job): "decimal text"}`), `invoices_synced_at`.

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_invoice_mirror.py
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

import invoice_access as ia
from mirror import refresh
from mirror.store import MirrorStore


@pytest.fixture()
def st(tmp_path):
    return MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")


def _inv(i, no, **kw):
    r = {"id": i, "inquiry_id": 7, "invoice_type": "Final", "invoice_no": no, "invoice_date": "2026-11-16T00:00:00", "bill_to_id": 70,
         "customer": "Epic Glass", "job": "Cuba City School", "job_no": "2026-0715-04", "status": "Draft", "total_due": 100.0,
         "balance": 0.0, "notes": None, "date_created": "2026-01-01T00:00:00", "date_modified": "2026-01-01T00:00:00"}
    r.update(kw)
    return r


def test_round_trip_keeps_every_field(st):
    assert st.replace_invoices([_inv(1, "50720", notes="Rush", tax_amount=1.5, balance=30658.21)]) == 1
    got = st.get_invoice(1)
    assert (got["invoice_no"], got["notes"], got["tax_amount"], got["balance"], got["customer"]) == ("50720", "Rush", 1.5, 30658.21, "Epic Glass")


def test_filters_search_sort_paging_and_the_three_type_chips(st):
    st.replace_invoices([
        _inv(1, "50714", invoice_type="Deposit", invoice_date="2026-11-02T00:00:00", total_due=30846.21, status="Paid"),
        _inv(2, "50720", invoice_date="2026-11-16T00:00:00", total_due=30658.21, status="Issued", notes="Ship Friday"),
        _inv(3, "50721", invoice_type="Credit Card", customer="Thomas Door", job="Parts", job_no="2026-1126-02", inquiry_id=8,
             invoice_date="2026-11-20T00:00:00", total_due=185.66)])
    ids = lambda **kw: [r["id"] for r in st.list_invoices(**kw)["items"]]  # noqa: E731
    assert ids() == [3, 2, 1]                                           # newest first
    assert ids(invoice_type="Deposit") == [1] and ids(status="Issued") == [2] and ids(inquiry_id=8) == [3]
    assert ids(q="thomas parts") == [3] and ids(q="100%") == []
    assert ids(number="5072") == [3, 2] and ids(customer_q="EPIC") == [2, 1] and ids(job_q="1126") == [3] and ids(notes="friday") == [2]
    assert ids(date_from="2026-11-03", date_to="2026-11-16") == [2] and ids(sort="total", desc=False) == [3, 2, 1]
    res = st.list_invoices(page=2, page_size=2)
    assert res["total"] == 3 and [r["id"] for r in res["items"]] == [1]
    assert st.invoice_type_counts(invoice_type="Deposit", customer_q="epic") == [{"invoice_type": "Deposit", "count": 1},
                                                                                  {"invoice_type": "Final", "count": 1},
                                                                                  {"invoice_type": "Credit Card", "count": 0}]


def test_job_rows_and_balance(st):
    st.replace_invoices([_inv(1, "1"), _inv(2, "2"), _inv(3, "3", inquiry_id=8)])
    st.set_job_balance(7, 12.5)
    assert [(r["id"], r["balance"]) for r in st.invoices_for_job(7)] == [(1, 12.5), (2, 12.5)] and st.get_invoice(3)["balance"] == 0.0
    assert st.invoice_numbers() == [{"id": 1, "invoice_no": "1"}, {"id": 2, "invoice_no": "2"}, {"id": 3, "invoice_no": "3"}]


def test_replace_keeps_a_fresh_local_save_and_a_fresh_local_create(st):
    now = datetime(2026, 11, 23, 10, 0, 0)
    st.replace_invoices([_inv(1, "A")])
    st.upsert_invoice(_inv(1, "A", notes="edited", date_modified=(now - timedelta(seconds=10)).isoformat()))
    st.upsert_invoice(_inv(2, "B", date_created=(now - timedelta(seconds=5)).isoformat(), date_modified=(now - timedelta(seconds=5)).isoformat()))
    st.replace_invoices([_inv(1, "A", date_modified="2026-01-01T00:00:00")], now=now)     # Access still shows the old row
    assert st.get_invoice(1)["notes"] == "edited" and st.get_invoice(2) is not None
    st.replace_invoices([_inv(1, "A")], now=now + timedelta(seconds=200))
    assert st.get_invoice(1)["notes"] is None and st.get_invoice(2) is None


def test_replace_honours_the_delete_tombstone(st):
    now = datetime(2026, 11, 23, 10, 0, 0)
    st.replace_invoices([_inv(1, "A"), _inv(2, "B")])
    st.remove_invoice(2, now=now)
    st.replace_invoices([_inv(1, "A"), _inv(2, "B")], now=now + timedelta(seconds=20))      # Access lag: still lists 2
    assert st.get_invoice(2) is None
    st.replace_invoices([_inv(1, "A"), _inv(2, "B")], now=now + timedelta(seconds=200))
    assert st.get_invoice(2) is not None


def test_gateway_numbers_include_the_mirror(st, monkeypatch):
    import mirror.store as ms
    monkeypatch.setattr(ms, "mirror_store", lambda: st)
    be = ia.MemoryBackend()
    st.replace_invoices([_inv(50, "50800")])
    assert ia.next_number(backend=be) == "50801"
    with pytest.raises(ia.DuplicateNumber):
        ia.create_invoice({"inquiry_id": 7, "invoice_type": "Final", "invoice_no": "50800", "invoice_date": "2026-11-23", "bill_to_id": 70},
                          [], backend=be)


# ── refresh ─────────────────────────────────────────────────────────────────────────────────────────────────────────

class FakeCur:
    """Answers each SQL by a substring of the SQL text plus its parameters; an Exception as the answer is raised."""

    def __init__(self, answers, tables):
        self.answers, self.have, self._rows = answers, tables, []

    def tables(self, table=None, tableType=None):
        return [table] if table in self.have else []

    def execute(self, sql, params=()):
        text = sql + " " + repr(tuple(params))
        for key, rows in self.answers.items():
            if key in text:
                if isinstance(rows, Exception):
                    raise rows
                self._rows = rows
                return self
        raise AssertionError("unexpected SQL: " + sql)

    def fetchall(self):
        return list(self._rows)


class FakeConn:
    def __init__(self, answers, tables=ia.TABLES):
        self.cur = FakeCur(answers, tables)

    def cursor(self):
        return self.cur

    def close(self):
        pass


def _row(**kw):
    """A header row in invoice_access.SELECT_SQL order."""
    keys = ["id"] + ia._HEAD_KEYS + ["date_created", "date_modified", "created_by", "modified_by"]
    row = dict.fromkeys(keys)
    row.update(kw)
    return tuple(row[k] for k in keys)


def _answers(**over):
    a = {
        "FROM [T_Invoices]": [
            _row(id=1, inquiry_id=7, invoice_type="Deposit", invoice_no="50714", bill_to_id=70, status="Paid", total_due=Decimal("30846.2100"),
                 invoice_date=datetime(2026, 11, 2)),
            _row(id=2, inquiry_id=7, invoice_type="Final", invoice_no="50720", bill_to_id=70, status="Issued", total_due=Decimal("30658.2100"),
                 previous_payments=Decimal("31034.2100")),
            _row(id=3, inquiry_id=8, invoice_type="Final", invoice_no="50721", bill_to_id=99, status="Draft", total_due=Decimal("10"))],
        "FROM [T_InvoicePayments]": [(7, Decimal("31034.2100"))],
        "FROM ([T_Inquiry]": [(7, "Cuba City School", "Epic Glass", 70, "2026-0715-04"), (8, "Parts", "Thomas Door", 71, "2026-1126-02")],
        "FROM [T_Contacts]": [(70, "Epic Glass", "Karl", "Phillips", "Kieler", "WI")],
        "FROM [T_TaxExemptionStatus]": [(1, "Non Excempt"), (2, "Illinois Tax Excempt")],
        "FROM [T_Hub_Settings]": [("invoice_cc_percent", "3.4")],
    }
    a.update(over)
    return a


def test_refresh_copies_headers_with_names_balances_lookups_and_settings(st):
    assert refresh.refresh_invoices(store=st, conn_factory=lambda: FakeConn(_answers())) == {"invoices": 3}
    one, two, three = st.get_invoice(1), st.get_invoice(2), st.get_invoice(3)
    assert (one["customer"], one["job"], one["job_no"], one["total_due"], one["invoice_date"]) == \
        ("Epic Glass", "Cuba City School", "2026-0715-04", 30846.21, "2026-11-02T00:00:00")
    assert one["balance"] == two["balance"] == 30658.21 and three["balance"] == 10.0 and three["customer"] == ""
    look = st.get_meta("invoice_lookups")
    assert look["jobs"][0] == {"id": 7, "name": "Cuba City School", "customer": "Epic Glass", "customer_id": 70, "inquiry_no": "2026-0715-04"}
    assert look["contacts"] == [{"id": 70, "name": "Epic Glass", "contact": "Karl, Phillips", "place": "Kieler, WI"}]
    assert look["tax_statuses"][1] == {"id": 2, "name": "Illinois Tax Excempt"}
    assert st.get_meta("invoice_settings") == {"invoice_cc_percent": "3.4"} and st.get_meta("invoice_tables_missing") == []
    assert st.get_meta("invoice_received") == {"7": "31034.2100"} and st.get_meta("invoices_synced_at")


def test_refresh_before_the_tool_keeps_the_lists_and_names_the_missing_tables(st):
    res = refresh.refresh_invoices(store=st, conn_factory=lambda: FakeConn(_answers(), tables=()))
    assert res == {"invoices": None, "missing": ["T_Invoices", "T_InvoiceLines", "T_InvoicePayments"]}
    assert st.get_meta("invoice_tables_missing") == res["missing"] and st.get_meta("invoice_lookups")["jobs"]


def test_a_failing_lookup_keeps_its_last_good_list(st):
    refresh.refresh_invoices(store=st, conn_factory=lambda: FakeConn(_answers()))
    refresh.refresh_invoices(store=st, conn_factory=lambda: FakeConn(_answers(**{"FROM [T_TaxExemptionStatus]": RuntimeError("locked")})))
    assert len(st.get_meta("invoice_lookups")["tax_statuses"]) == 2


def test_refresh_all_runs_invoices_after_purchasing():
    import inspect
    src = inspect.getsource(refresh.refresh_all)
    assert src.index('("purchasing", refresh_purchase_docs)') < src.index('("invoices", refresh_invoices)') < src.index('("projects", refresh_projects)')
    assert '"invoices": None' in src
```

- [ ] **Step 2: Run it to see it fail**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe -m pytest test_invoice_mirror.py -q -p no:cacheprovider`
Expected: failures with `AttributeError: 'MirrorStore' object has no attribute 'replace_invoices'` (and `refresh_invoices`).

- [ ] **Step 3: The store**

In `access-hub/mirror/store.py`, find:

```
_PURCHASE_SEARCH = ("doc_no", "ref_po", "vendor", "job", "doc_type", "doc_code", "notes", "ref_doc1_no", "ref_doc2_no", "ref_doc3_no")
```

replace with:

```
_PURCHASE_SEARCH = ("doc_no", "ref_po", "vendor", "job", "doc_type", "doc_code", "notes", "ref_doc1_no", "ref_doc2_no", "ref_doc3_no")
_INVOICE_TYPES = ("Deposit", "Final", "Credit Card")
_INVOICE_SORTS = {"date": "invoice_date", "type": "invoice_type", "number": "invoice_no COLLATE NOCASE", "customer": "customer COLLATE NOCASE",
                  "job": "job COLLATE NOCASE", "status": "status", "total": "total_due", "balance": "balance"}
_INVOICE_SEARCH = ("invoice_no", "customer", "ship_to", "job", "job_no", "invoice_type", "customer_po", "project_line1", "notes")
```

In `access-hub/mirror/store.py` (in `__init__`), find:

```
        self._purchase_tombstones: dict = {}
```

replace with:

```
        self._purchase_tombstones: dict = {}
        self._invoice_tombstones: dict = {}
```

In `access-hub/mirror/store.py` (end of `_init_schema`), find:

```
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_purchase_docs_no ON purchase_docs(doc_no COLLATE NOCASE)")
```

replace with:

```
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_purchase_docs_no ON purchase_docs(doc_no COLLATE NOCASE)")
            # the Invoice list: the columns it filters and sorts on, the job's outstanding balance, the whole header as JSON
            self._conn.execute("CREATE TABLE IF NOT EXISTS invoices (id INTEGER PRIMARY KEY, inquiry_id INTEGER, invoice_type TEXT DEFAULT '', "
                               "invoice_no TEXT DEFAULT '', invoice_date TEXT DEFAULT '', bill_to_id INTEGER, customer TEXT DEFAULT '', "
                               "job TEXT DEFAULT '', status TEXT DEFAULT '', total_due REAL DEFAULT 0, balance REAL DEFAULT 0, "
                               "date_created TEXT, date_modified TEXT, search_text TEXT DEFAULT '', data TEXT NOT NULL)")
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_invoices_job ON invoices(inquiry_id)")
```

In `access-hub/mirror/store.py` (end of `purchase_type_counts`, just before `# ── writes (full swap)`), find:

```
        out = [{"doc_type_id": r["i"], "doc_type": r["t"] or "No type", "count": r["n"]} for r in rows]
        out.sort(key=lambda g: (g["doc_type_id"] is None, g["doc_type_id"] or 0))
        return out
```

replace with:

```
        out = [{"doc_type_id": r["i"], "doc_type": r["t"] or "No type", "count": r["n"]} for r in rows]
        out.sort(key=lambda g: (g["doc_type_id"] is None, g["doc_type_id"] or 0))
        return out

    # ── invoices (the Invoice module) ─────────────────────────────────────────────────────────────────
    @staticmethod
    def _invoice_values(r: dict) -> dict:
        return {"id": int(r["id"]), "inquiry_id": r.get("inquiry_id"), "invoice_type": r.get("invoice_type") or "",
                "invoice_no": r.get("invoice_no") or "", "invoice_date": str(r.get("invoice_date") or ""), "bill_to_id": r.get("bill_to_id"),
                "customer": r.get("customer") or "", "job": r.get("job") or "", "status": r.get("status") or "",
                "total_due": float(r.get("total_due") or 0), "balance": float(r.get("balance") or 0),
                "date_created": r.get("date_created"), "date_modified": r.get("date_modified"),
                "search_text": " ".join(str(r.get(k) or "") for k in _INVOICE_SEARCH).lower(), "data": json.dumps(r, default=str)}

    def _put_invoice(self, r: dict) -> None:
        v = self._invoice_values(r)
        cols = list(v)
        self._conn.execute(f"INSERT OR REPLACE INTO invoices ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})", v)

    def replace_invoices(self, rows: Iterable[dict], now: Optional[datetime] = None) -> int:
        """Full swap from Access, except a row the Hub saved a moment ago is kept while Access still shows the older version, a row the
        Hub created in the last 60 seconds is kept even if Access does not list it yet, and a deleted row stays hidden for 60 seconds."""
        incoming = [r for r in rows if r.get("id") is not None]
        cutoff = (now or datetime.now()) - timedelta(seconds=60)

        def recent(stamp) -> bool:
            try:
                return bool(stamp) and datetime.fromisoformat(str(stamp)) >= cutoff
            except (ValueError, TypeError):
                return False
        with self._lock, self._conn:
            self._invoice_tombstones = {k: t for k, t in self._invoice_tombstones.items() if t >= cutoff}
            incoming = [r for r in incoming if int(r["id"]) not in self._invoice_tombstones]
            local = {r["id"]: (r["date_modified"] or "", r["date_created"]) for r in self._conn.execute("SELECT id, date_modified, date_created FROM invoices")}
            keep = {int(r["id"]) for r in incoming if (local.get(int(r["id"])) or ("",))[0] > (r.get("date_modified") or "")
                    and recent(local[int(r["id"])][0])}
            ids = {int(r["id"]) for r in incoming}
            for iid, (_mod, created) in local.items():
                if int(iid) not in ids and not recent(created):
                    self._conn.execute("DELETE FROM invoices WHERE id = ?", (int(iid),))
            for r in incoming:
                if int(r["id"]) not in keep:
                    self._put_invoice(r)
        return len(incoming)

    def upsert_invoice(self, row: dict) -> None:
        with self._lock, self._conn:
            self._put_invoice(row)

    def remove_invoice(self, invoice_id: int, now: Optional[datetime] = None) -> None:
        with self._lock, self._conn:
            self._invoice_tombstones[int(invoice_id)] = now or datetime.now()
            self._conn.execute("DELETE FROM invoices WHERE id = ?", (int(invoice_id),))

    @staticmethod
    def _invoice_out(r) -> dict:
        d = json.loads(r["data"])
        d["balance"] = r["balance"]
        return d

    def get_invoice(self, invoice_id: int) -> Optional[dict]:
        with self._lock:
            r = self._conn.execute("SELECT * FROM invoices WHERE id = ?", (int(invoice_id),)).fetchone()
        return self._invoice_out(r) if r else None

    def invoice_numbers(self) -> list:
        with self._lock:
            return [{"id": r[0], "invoice_no": r[1]} for r in self._conn.execute("SELECT id, invoice_no FROM invoices WHERE invoice_no <> ''")]

    def invoices_for_job(self, inquiry_id: int) -> list:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM invoices WHERE inquiry_id = ? ORDER BY invoice_date, id", (int(inquiry_id),)).fetchall()
        return [self._invoice_out(r) for r in rows]

    def set_job_balance(self, inquiry_id: int, outstanding: float) -> None:
        """Every invoice of the job shows the job's outstanding balance."""
        with self._lock, self._conn:
            self._conn.execute("UPDATE invoices SET balance = ? WHERE inquiry_id = ?", (float(outstanding), int(inquiry_id)))

    @staticmethod
    def _invoice_where(q, invoice_type, status, date_from, date_to, inquiry_id, fields=None) -> tuple:
        where, args = [], []
        cols = {"number": "invoice_no", "customer_q": "customer", "job_q": "job || ' ' || COALESCE(json_extract(data, '$.job_no'), '')",
                "notes": "COALESCE(json_extract(data, '$.notes'), '')"}
        for key, text in (fields or {}).items():
            text = (text or "").strip().lower()
            if text and key in cols:
                where.append(f"lower({cols[key]}) LIKE ? ESCAPE '\\'")
                args.append(MirrorStore._like(text))
        for word in (q or "").lower().split():
            where.append("search_text LIKE ? ESCAPE '\\'")
            args.append(MirrorStore._like(word))
        for col, val in (("invoice_type", invoice_type), ("status", status)):
            if val:
                where.append(f"{col} = ?")
                args.append(val)
        if inquiry_id not in (None, ""):
            where.append("inquiry_id = ?")
            args.append(int(inquiry_id))
        if date_from:
            where.append("substr(invoice_date, 1, 10) >= ?")
            args.append(str(date_from)[:10])
        if date_to:
            where.append("substr(invoice_date, 1, 10) <= ?")
            args.append(str(date_to)[:10])
        return ((" WHERE " + " AND ".join(where)) if where else ""), args

    def list_invoices(self, q: str = "", invoice_type: str = "", status: str = "", date_from: str = "", date_to: str = "", inquiry_id=None,
                      sort: str = "date", desc: bool = True, page: int = 1, page_size: int = 50, number: str = "", customer_q: str = "",
                      job_q: str = "", notes: str = "") -> dict:
        where, args = self._invoice_where(q, invoice_type, status, date_from, date_to, inquiry_id,
                                          dict(number=number, customer_q=customer_q, job_q=job_q, notes=notes))
        order = _INVOICE_SORTS.get(sort, _INVOICE_SORTS["date"])
        page, page_size = max(1, int(page)), max(1, min(int(page_size), 5000))
        with self._lock:
            total = self._conn.execute("SELECT COUNT(*) FROM invoices" + where, args).fetchone()[0]
            rows = self._conn.execute(f"SELECT * FROM invoices{where} ORDER BY {order} {'DESC' if desc else 'ASC'}, id LIMIT ? OFFSET ?",
                                      [*args, page_size, (page - 1) * page_size]).fetchall()
        return {"items": [self._invoice_out(r) for r in rows], "total": total}

    def invoice_type_counts(self, q: str = "", invoice_type: str = "", status: str = "", date_from: str = "", date_to: str = "", inquiry_id=None,
                            number: str = "", customer_q: str = "", job_q: str = "", notes: str = "") -> list:
        """Invoices per type for the filters, always the three types in order (the type filter itself is ignored so every chip shows)."""
        where, args = self._invoice_where(q, "", status, date_from, date_to, inquiry_id,
                                          dict(number=number, customer_q=customer_q, job_q=job_q, notes=notes))
        with self._lock:
            n = dict(self._conn.execute(f"SELECT invoice_type, COUNT(*) FROM invoices{where} GROUP BY invoice_type", args).fetchall())
        return [{"invoice_type": t, "count": int(n.get(t, 0))} for t in _INVOICE_TYPES]
```

- [ ] **Step 4: The refresh**

In `access-hub/mirror/refresh.py` (end of `refresh_purchase_docs`), find:

```
    return {"purchase_docs": count}
```

replace with:

```
    return {"purchase_docs": count}


def refresh_invoices(store: Optional[MirrorStore] = None, conn_factory: Optional[ConnFactory] = None) -> dict:
    """Copy every invoice header (customer and job names, the job's outstanding balance) and the invoice lookup lists and settings into
    the mirror for the Invoice screen. Lines and payments are not copied: the card reads them live. Before the tables tool has run on
    the back end the lists and settings are still copied and 'invoice_tables_missing' names the missing tables (the page explains it)."""
    import invoice_access
    import invoice_rules
    store = store or mirror_store()
    conn = (conn_factory or _default_conn_factory)()
    try:
        missing = invoice_access.missing_tables(conn)
        cur = conn.cursor()
        look = invoice_access.read_lookups(cur, store.get_meta("invoice_lookups") or {})
        cfg = invoice_access.read_settings_rows(cur)
        rows, paid = [], {}
        if not missing:
            rows = invoice_access.read_all_invoices(cur)
            paid = invoice_access.read_payment_totals(cur)
    finally:
        conn.close()
    store.set_meta("invoice_lookups", look)
    store.set_meta("invoice_settings", cfg)
    store.set_meta("invoice_tables_missing", missing)
    store.set_meta("invoice_received", {str(k): str(v) for k, v in paid.items()})
    if missing:
        store.set_meta("invoices_synced_at", datetime.now(timezone.utc).isoformat())
        return {"invoices": None, "missing": missing}
    maps = invoice_rules.name_maps(look)
    by_job: dict = {}
    for r in rows:
        by_job.setdefault(r.get("inquiry_id"), []).append(r)
    out = []
    for job, items in by_job.items():
        bal = float(invoice_rules.job_balance(items, paid.get(job, 0))["outstanding"])
        out += [{**invoice_rules.with_names(r, maps), "balance": bal} for r in items]
    count = store.replace_invoices(out)
    store.set_meta("invoices_synced_at", datetime.now(timezone.utc).isoformat())
    return {"invoices": count}
```

In `access-hub/mirror/refresh.py` (in `refresh_all`), find:

```
"finishes": None, "purchasing": None, "errors": []}
    stages = (("parts", refresh_parts), ("finishes", refresh_finishes), ("part_cards", refresh_part_cards), ("purchasing", refresh_purchase_docs), ("projects", refresh_projects),
```

replace with:

```
"finishes": None, "purchasing": None, "invoices": None, "errors": []}
    stages = (("parts", refresh_parts), ("finishes", refresh_finishes), ("part_cards", refresh_part_cards), ("purchasing", refresh_purchase_docs),
              ("invoices", refresh_invoices), ("projects", refresh_projects),
```

- [ ] **Step 5: The existing stage expectation**

With Access unreachable every Access-backed stage records an error, so `invoices` joins the set.

In `access-hub/test_mirror_refresh.py` (in `test_refresh_all_isolates_and_records`), find:

```
{"parts", "part_cards", "purchasing", "projects",
```

replace with:

```
{"parts", "part_cards", "purchasing", "invoices", "projects",
```

- [ ] **Step 6: Run the tests**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe -m pytest test_invoice_mirror.py test_mirror_refresh.py test_purchasing_mirror.py test_purchasing_refresh.py test_invoice_access.py -q -p no:cacheprovider`
Expected: all pass (`10` new).

No commit (owner rule).

---

### Task 5: `invoice_documents.py` (the Invoice Documents folder)

**Files:**
- Create: `access-hub/invoice_documents.py`
- Test: `access-hub/test_invoice_documents.py`

**Interfaces:**
- Consumes: `purchasing_documents._base(purpose, env, fallback) -> Path` (T_Directory read, 5-minute cache, documented-default fallback), `purchasing_documents._read_directory_path`, `_reset_cache`, `inside`, `reachable` (the contact documents helpers).
- Produces: `invoice_dir() -> Path` (`INVOICE_DOC_DIR_OVERRIDE` wins, else T_Directory "Invoice Documents", else `Z:\Database\Invoice`), `PURPOSE`, `FALLBACK`, re-exported `inside(base, candidate)`, `reachable(base)`.

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_invoice_documents.py
import invoice_documents as idocs
import purchasing_documents as pdocs


def test_the_environment_override_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("INVOICE_DOC_DIR_OVERRIDE", str(tmp_path / "inv"))
    assert idocs.invoice_dir() == tmp_path / "inv"


def test_t_directory_names_the_folder_and_is_read_once(monkeypatch):
    monkeypatch.delenv("INVOICE_DOC_DIR_OVERRIDE", raising=False)
    calls = []

    def fake(purpose):
        calls.append(purpose)
        return r"\\srv\share\Invoice"
    monkeypatch.setattr(pdocs, "_read_directory_path", fake)
    pdocs._reset_cache()
    assert str(idocs.invoice_dir()) == r"\\srv\share\Invoice"
    idocs.invoice_dir()
    assert calls == ["Invoice Documents"]
    pdocs._reset_cache()


def test_no_row_or_no_access_falls_back_to_the_documented_folder(monkeypatch):
    monkeypatch.delenv("INVOICE_DOC_DIR_OVERRIDE", raising=False)
    monkeypatch.setattr(pdocs, "_read_directory_path", lambda purpose: None)       # the tool has not added the row yet
    pdocs._reset_cache()
    assert str(idocs.invoice_dir()) == r"Z:\Database\Invoice"

    def boom(purpose):
        raise RuntimeError("no access")
    monkeypatch.setattr(pdocs, "_read_directory_path", boom)
    pdocs._reset_cache()
    assert str(idocs.invoice_dir()) == r"Z:\Database\Invoice"
    pdocs._reset_cache()


def test_reachable_and_inside_are_the_shared_helpers(tmp_path):
    assert idocs.reachable(tmp_path / "new") and not idocs.reachable(tmp_path / "no" / "such" / "root")
    assert idocs.inside(tmp_path, tmp_path / "a" / "b.pdf") is not None and idocs.inside(tmp_path, tmp_path / ".." / "x.pdf") is None
```

- [ ] **Step 2: Run it to see it fail**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe -m pytest test_invoice_documents.py -q -p no:cacheprovider`
Expected: `ModuleNotFoundError: No module named 'invoice_documents'`.

- [ ] **Step 3: Write `invoice_documents.py`**

```python
# access-hub/invoice_documents.py
"""
Where invoice PDFs are filed: the folder T_Directory names 'Invoice Documents' (the tables tool adds the row, normally
Z:\\Database\\Invoice), filed by invoice_rules.pdf_path as <customer>\\<yyyymmdd> - <invoice no> - <project>.pdf.
INVOICE_DOC_DIR_OVERRIDE wins (tests, the scratch Hub). The T_Directory read, its five-minute cache and the documented-default fallback
are the Purchasing helpers; the path-safety check is the contact documents one.
"""
from __future__ import annotations

from pathlib import Path

from purchasing_documents import _base, inside, reachable  # noqa: F401  (re-exported for invoice_routes)

PURPOSE, FALLBACK = "Invoice Documents", r"Z:\Database\Invoice"


def invoice_dir() -> Path:
    return _base(PURPOSE, "INVOICE_DOC_DIR_OVERRIDE", FALLBACK)
```

- [ ] **Step 4: Run the tests**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe -m pytest test_invoice_documents.py test_purchasing_documents.py -q -p no:cacheprovider`
Expected: all pass (`4` new).

No commit (owner rule).

---

### Task 6: `invoice_pdf.py` (the printable invoice and the blank forms)

**Files:**
- Create: `access-hub/invoice_pdf.py`
- Test: `access-hub/test_invoice_pdf.py`

**Interfaces:**
- Consumes: `invoice_rules.totals`, `card_rate`, `money`, `dec`, `line_amount`, `COMPANY_HEADER`, `DEPOSIT/FINAL/CARD`; `purchase_pdf._party(contact) -> list[str]` (company, person, street, "City, ST ZIP", phone, email).
- Produces: `build_pdf(inv, lines, parties, cfg, *, compress=True) -> bytes` (`parties` = `{"bill_to": contact, "ship_to": contact}`, `cfg` = `invoice_rules.settings()`), `totals_rows(inv, t) -> [(label, text)]`, `TITLES`, helpers `_money`, `_pct`, `_num`. Page 1 the invoice; page 2 the blank ACH authorization (customer, project, address, amount, invoice number filled; bank lines blank); page 3 on a credit card invoice only, the blank card authorization with the rate used. No card or bank value is ever printed.

reportlab writes `(` and `)` inside page text as `\(` and `\)`; the test's `_has` helper accounts for that.

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_invoice_pdf.py
import re

import invoice_pdf
import invoice_rules as rules

CFG = rules.settings({})
BILL = {"company": "Epic Glass", "first_name": "Karl", "last_name": "Phillips", "address_1": "3749 Killian Lane", "city": "Kieler",
        "state": "WI", "zip": "53812", "business_phone": "(608) 568-7577", "email": "karl@egcmail.com"}
CUBA = {"invoice_type": "Final", "invoice_no": "50720", "invoice_date": "2026-11-23T00:00:00", "customer": "Epic Glass", "job": "Cuba City School",
        "job_no": "2026-0715-04", "project_line1": "Cuba City School", "customer_po": "EG-160", "ship_via": "Common Carrier",
        "freight_terms": "Customer Prepaid and Add", "previous_payments": 31034.21, "tax_state": 6.25, "notes": "Thank you & <goodbye>"}
LINES = [{"qty": 1, "description": "6-Panel BiFold Opening; Elev. 1"}, {"qty": None, "description": "Lump sum", "unit_price": 61692.42}]


def _text(inv, lines=LINES, parties=None):
    data = invoice_pdf.build_pdf(inv, lines, parties if parties is not None else {"bill_to": BILL}, CFG, compress=False)
    assert data[:4] == b"%PDF"
    return data


def _has(data: bytes, s: bytes) -> bool:
    """reportlab writes ( and ) inside page text with a backslash before them."""
    return s.replace(b"(", b"\\(").replace(b")", b"\\)") in data


def _pages(data: bytes) -> int:
    return len(re.findall(rb"/Type /Page\b", data))


def test_final_invoice_prints_the_workbook_totals_and_the_ach_page():
    data = _text(CUBA)
    for s in (b"FINAL INVOICE", b"50720", b"CBF-2026-0715-04", b"EG-160", b"Epic Glass", b"Kieler, WI 53812", b"Karl Phillips",
              b"$61,692.42", b"-$31,034.21", b"$30,658.21", b"SALES TAX (state 6.25%)", b"ACH PAYMENT AUTHORIZATION FORM",
              b"Routing number", b"goodbye", b"Chicago BiFold"):
        assert _has(data, s), s
    assert b"CREDIT CARD PAYMENT AUTHORIZATION FORM" not in data and _pages(data) == 2


def test_deposit_invoice_asks_for_half_and_prints_freight_and_tax_as_tbd():
    data = _text({**CUBA, "invoice_type": "Deposit", "invoice_no": "50714", "previous_payments": None})
    assert b"DEPOSIT INVOICE" in data and b"$30,846.21" in data and b"TBD" in data and b"LESS PREVIOUS PAYMENTS" not in data


def test_card_invoice_adds_the_charge_line_and_a_blank_card_form_with_the_rate_used():
    data = _text({**CUBA, "invoice_type": "Credit Card", "cc_percent": 3.4, "cc_fixed": 0.3})
    for s in (b"CREDIT CARD CHARGE (3.40% + $0.30)", b"$1,079.38", b"$31,737.59", b"CREDIT CARD PAYMENT AUTHORIZATION FORM",
              b"$1,079.38 on this invoice", b"Card number", b"CVV2 number"):
        assert _has(data, s), s
    assert _pages(data) == 3 and b"3.50%" not in data


def test_the_printed_rate_follows_the_invoice_not_a_fixed_text():
    data = _text({**CUBA, "invoice_type": "Credit Card", "cc_percent": 3.5, "cc_fixed": 0})
    assert _has(data, b"CREDIT CARD CHARGE (3.50% + $0.00)") and b"$31,770.17" in data      # 30,658.21 / 0.965 = 31,770.166..., rounded up


def test_thomas_door_lines_print_qty_price_and_amount():
    inv = {"invoice_type": "Final", "invoice_no": "50720", "freight_cost": 24, "freight_markup": 0, "customer": "Thomas Door"}
    lines = [{"qty": 2, "description": "Bifold Lever Handle in C2 Finish", "unit_price": 29.58},
             {"qty": 1.5, "description": "Bifold Twinbolt Lock Mechanism", "unit_price": 47.94}]
    data = _text({**inv, "attention": "Brian Bolyard"}, lines, {})
    for s in (b"$59.16", b"1.5", b"$71.91", b"$24.00", b"$155.07", b"Thomas Door", b"Attn: Brian Bolyard"):
        assert s in data, s


def test_an_empty_invoice_still_prints_and_the_header_comes_from_the_setting():
    cfg = rules.settings({"invoice_company_header": "Acme Doors\\nSomewhere 1"})
    data = invoice_pdf.build_pdf({"invoice_no": "X1"}, [], {}, cfg, compress=False)
    assert data[:4] == b"%PDF" and b"Acme Doors" in data and b"Somewhere 1" in data


def test_money_and_quantity_text():
    assert invoice_pdf._money(-3.25) == "-$3.25" and invoice_pdf._money("1234.5") == "$1,234.50" and invoice_pdf._money(None) == "$0.00"
    assert invoice_pdf._num(None) == "-" and invoice_pdf._num(2.0) == "2" and invoice_pdf._num("1.50") == "1.5"
```

- [ ] **Step 2: Run it to see it fail**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe -m pytest test_invoice_pdf.py -q -p no:cacheprovider`
Expected: `ModuleNotFoundError: No module named 'invoice_pdf'`.

- [ ] **Step 3: Write `invoice_pdf.py`**

```python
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


def _pct(v) -> str:
    d = rules.dec(v) or Decimal(0)
    return f"{d.quantize(Decimal('0.01'))}%"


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
        rows.append((f"CREDIT CARD CHARGE ({_pct(pct)} + {_money(fixed)})", _money(t["cc_charge"])))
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
    t = rules.totals(inv.get("invoice_type"), inv, lines or [])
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
                  p(f"The amount includes a card charge of {_pct(pct)} + {_money(fixed)} "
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
```

- [ ] **Step 4: Run the tests**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe -m pytest test_invoice_pdf.py test_purchase_pdf.py -q -p no:cacheprovider`
Expected: all pass (`7` new).

No commit (owner rule).

---

### Task 7: REST routes `invoice_routes.py` and `main.py`

**Files:**
- Create: `access-hub/invoice_routes.py`
- Modify: `access-hub/main.py` (router import and include)
- Test: `access-hub/test_invoice_routes.py`

**Interfaces:**
- Consumes: `invoice_access` (Task 2), `invoice_rules` (Task 1), the mirror methods and meta keys (Task 4), `invoice_documents.invoice_dir/inside/reachable` (Task 5), `invoice_pdf.build_pdf` (Task 6), `MirrorStore.get_contact(id)` (Contacts mirror: `company first_name last_name address_1 city state zip business_phone email tax_status`), `export_formats._safe_stem`, `dashboard_auth.require_dashboard`.
- Produces (all under `/api/dashboard/invoices`, owner session): `GET ""` list (`q invoice_type status date_from date_to inquiry_id sort desc page page_size number customer_q job_q notes` -> `{items, total, page, page_size, counts, synced_at, missing}`); `GET /lookups` (`jobs contacts tax_statuses settings{cc_percent cc_fixed freight_markup suggest_number} synced_at missing`); `GET /next-number` -> `{invoice_no}`; `GET /jobs/{inquiry_id}/payments` -> `{items, balance{invoiced received outstanding}}`; `POST /payments {values}` -> `{payment, items, balance}`; `DELETE /payments/{id}` -> `{deleted, items, balance}`; `GET /{id}` card (header + `lines totals tax_notice locked`); `POST "" {values, lines}`; `PUT /{id} {values, lines, removed, expected_modified}`; `GET /{id}/references` -> `{refs}`; `DELETE /{id}`; `POST /{id}/pdf` (PDF body, `X-Saved-To` or `X-Save-Error`). Errors `{"detail": {"code", "message", ...}}`: 422 `invalid` (+`fields`), 409 `duplicate_invoice_number` (+`matches`, no override), 409 `conflict`, 409 `referenced` (+`refs`), 404 `not_found`, 503 `tables_missing` (+`missing`), `access_down`, `saved_unconfirmed`, `folder_unreachable`.

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_invoice_routes.py
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

import invoice_access as ia
import invoice_routes
from main import app
from mirror.store import MirrorStore

client = TestClient(app)
BASE = "/api/dashboard/invoices"
LOOK = {"jobs": [{"id": 7, "name": "Cuba City School", "customer": "Epic Glass", "customer_id": 70, "inquiry_no": "2026-0715-04"},
                 {"id": 8, "name": "Parts", "customer": "Thomas Door", "customer_id": 71, "inquiry_no": "2026-1126-02"}],
        "contacts": [{"id": 70, "name": "Epic Glass", "contact": "Karl, Phillips", "place": "Kieler, WI"},
                     {"id": 71, "name": "Thomas Door", "contact": "Brian, Bolyard", "place": "Columbus, OH"}],
        "tax_statuses": [{"id": 1, "name": "Non Excempt"}, {"id": 2, "name": "Illinois Tax Excempt"}]}
HEAD = {"inquiry_id": 8, "invoice_type": "Final", "invoice_no": "50720", "invoice_date": "2026-11-16", "bill_to_id": 71, "freight_cost": 24,
        "freight_markup": 0, "project_line1": "Parts"}
THOMAS = [{"qty": 2, "description": "Bifold Lever Handle in C2 Finish", "unit_price": 29.58},
          {"qty": 2, "description": "Bifold Twinbolt Lock Mechanism", "unit_price": 47.94}]


@pytest.fixture()
def env(tmp_path, monkeypatch):
    import mirror.store as ms
    store = MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")
    mem = ia.MemoryBackend()
    ia.set_backend(mem)
    inv = tmp_path / "Invoice"
    inv.mkdir()
    monkeypatch.setenv("INVOICE_DOC_DIR_OVERRIDE", str(inv))
    monkeypatch.setattr(invoice_routes, "mirror_store", lambda: store)
    monkeypatch.setattr(ms, "mirror_store", lambda: store)
    store.set_meta("invoice_lookups", LOOK)
    store.set_meta("invoice_settings", {})
    store.replace_contacts([{"id": 71, "company": "Thomas Door", "first_name": "Brian", "last_name": "Bolyard", "address_1": "4196 Indianola Avenue",
                             "city": "Columbus", "state": "OH", "zip": "43214", "tax_status": "2"}])
    yield store, mem, inv
    ia.set_backend(None)


def _make(lines=THOMAS, **kw):
    return client.post(BASE, json={"values": {**HEAD, **kw}, "lines": lines})


def test_create_returns_names_totals_and_the_tax_notice_and_the_invoice_is_listed(env):
    r = _make()
    assert r.status_code == 200, r.text
    c = r.json()
    assert (c["id"], c["customer"], c["job"], c["job_no"], c["total_due"], c["balance"], c["locked"]) == \
        (1, "Thomas Door", "Parts", "2026-1126-02", 179.04, 179.04, False)
    assert c["totals"]["before_tax"] == 179.04 and [ln["amount"] for ln in c["lines"]] == [59.16, 95.88]
    assert c["tax_notice"] == "Tax exempt: Illinois Tax Excempt"
    lst = client.get(BASE).json()
    assert lst["total"] == 1 and lst["items"][0]["invoice_no"] == "50720" and lst["missing"] == []
    assert lst["counts"] == [{"invoice_type": "Deposit", "count": 0}, {"invoice_type": "Final", "count": 1}, {"invoice_type": "Credit Card", "count": 0}]


def test_validation_and_duplicate_number(env):
    r = client.post(BASE, json={"values": {"invoice_no": "1"}, "lines": [{"qty": 1}]})
    assert r.status_code == 422 and {"inquiry_id", "bill_to_id", "lines.0.description"} <= set(r.json()["detail"]["fields"])
    _make()
    r = _make()
    assert r.status_code == 409 and r.json()["detail"]["code"] == "duplicate_invoice_number" and r.json()["detail"]["matches"][0]["id"] == 1
    assert client.post(BASE, json={"values": HEAD, "force": True}).status_code == 422      # no override: a duplicate is refused


def test_save_header_and_lines_with_removed_ids_and_conflict(env):
    c = _make().json()
    a, b = c["lines"]
    r = client.put(f"{BASE}/1", json={"values": {"tax_amount": 10}, "lines": [{"id": b["id"], "qty": 1}, {"description": "Extra", "unit_price": 5}],
                                      "removed": [a["id"]], "expected_modified": c["date_modified"]})
    assert r.status_code == 200, r.text
    s = r.json()
    assert [ln["id"] for ln in s["lines"]][0] == b["id"] and (s["subtotal"], s["total_due"]) == (52.94, 86.94)
    assert client.get(BASE).json()["items"][0]["total_due"] == 86.94
    r = client.put(f"{BASE}/1", json={"values": {"notes": "x"}, "expected_modified": c["date_modified"]})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "conflict"


def test_conflict_with_a_stale_access_copy_does_not_roll_the_cache_back(env):
    store, mem, _ = env
    c = _make().json()
    newer = store.get_invoice(1)["date_modified"]
    mem.invoices[1]["date_modified"] = "2000-01-01T00:00:00"     # ACE serving a copy older than what we just saved
    r = client.put(f"{BASE}/1", json={"values": {"notes": "x"}, "expected_modified": c["date_modified"]})
    assert r.status_code == 409 and store.get_invoice(1)["date_modified"] == newer


def test_issued_invoice_is_locked_and_the_card_says_so(env):
    c = _make().json()
    c = client.put(f"{BASE}/1", json={"values": {"status": "Issued"}, "expected_modified": c["date_modified"]}).json()
    assert c["locked"] is True and client.get(f"{BASE}/1").json()["locked"] is True
    r = client.put(f"{BASE}/1", json={"values": {"tax_amount": 3}, "expected_modified": c["date_modified"]})
    assert r.status_code == 422 and "status" in r.json()["detail"]["fields"]
    assert client.delete(f"{BASE}/1").status_code == 422


def test_payments_balance_and_delete_rules(env):
    store, mem, _ = env
    _make()
    r = client.post(f"{BASE}/payments", json={"values": {"inquiry_id": 8, "invoice_id": 1, "pay_date": "2026-11-20", "amount": 100,
                                                         "reference": "check 1001"}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["payment"]["reference"] == "check 1001" and body["balance"] == {"invoiced": 179.04, "received": 100.0, "outstanding": 79.04}
    assert store.get_invoice(1)["balance"] == 79.04 and client.get(BASE).json()["items"][0]["balance"] == 79.04
    assert client.get(f"{BASE}/1/references").json()["refs"][0]["count"] == 1
    r = client.delete(f"{BASE}/1")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "referenced"
    pid = body["payment"]["id"]
    out = client.delete(f"{BASE}/payments/{pid}").json()
    assert out["deleted"] == pid and out["balance"]["outstanding"] == 179.04
    assert client.get(f"{BASE}/jobs/8/payments").json()["items"] == []
    assert client.delete(f"{BASE}/1").json() == {"deleted": 1} and store.get_invoice(1) is None
    assert client.post(f"{BASE}/payments", json={"values": {"inquiry_id": 8}}).status_code == 422
    assert client.delete(f"{BASE}/payments/999").status_code == 404


def test_next_number_follows_the_setting(env):
    store, _, _ = env
    _make(invoice_no="50714")
    assert client.get(f"{BASE}/next-number").json() == {"invoice_no": "50715"}
    store.set_meta("invoice_settings", {"invoice_suggest_number": "off"})
    assert client.get(f"{BASE}/next-number").json() == {"invoice_no": ""}
    lk = client.get(f"{BASE}/lookups").json()
    assert lk["settings"] == {"cc_percent": 3.4, "cc_fixed": 0.3, "freight_markup": 15.0, "suggest_number": False} and lk["jobs"][0]["id"] == 7


def test_card_invoice_uses_the_settings_rate(env):
    store, _, _ = env
    store.set_meta("invoice_settings", {"invoice_cc_percent": "3.5", "invoice_cc_fixed": "0"})
    c = _make(invoice_type="Credit Card").json()
    assert (c["cc_percent"], c["cc_fixed"], c["cc_charge"], c["total_due"]) == (3.5, 0.0, 6.5, 185.54)    # 179.04 / 0.965, rounded up


def test_pdf_is_returned_and_filed_in_the_customer_folder(env):
    _, _, inv = env
    _make()
    r = client.post(f"{BASE}/1/pdf")
    assert r.status_code == 200 and r.content[:4] == b"%PDF" and r.headers["content-type"] == "application/pdf"
    target = inv / "Thomas Door" / "20261116 - 50720 - Parts.pdf"
    assert target.read_bytes() == r.content and unquote(r.headers["x-saved-to"]) == str(target)


def test_pdf_still_opens_when_the_folder_cannot_be_written_and_refuses_an_unreachable_root(env, monkeypatch, tmp_path):
    _make()
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x")
    monkeypatch.setenv("INVOICE_DOC_DIR_OVERRIDE", str(blocker))
    r = client.post(f"{BASE}/1/pdf")
    assert r.status_code == 200 and r.content[:4] == b"%PDF" and "x-save-error" in r.headers and "x-saved-to" not in r.headers
    monkeypatch.setenv("INVOICE_DOC_DIR_OVERRIDE", str(tmp_path / "no" / "such" / "root"))
    r = client.post(f"{BASE}/1/pdf")
    assert r.status_code == 503 and r.json()["detail"]["code"] == "folder_unreachable"


def test_pdf_needs_a_customer(env):
    store, mem, _ = env
    _make()
    mem.invoices[1]["bill_to_id"] = None
    store.remove_invoice(1)
    r = client.post(f"{BASE}/1/pdf")
    assert r.status_code == 422 and "bill_to_id" in r.json()["detail"]["fields"]


def test_missing_tables_access_down_and_missing_invoice(env):
    store, mem, _ = env
    mem.missing = ["T_Invoices"]
    r = _make()
    assert r.status_code == 503 and r.json()["detail"]["code"] == "tables_missing" and "add_invoice_tables_to_access" in r.json()["detail"]["message"]
    mem.missing = []
    mem.down = True
    assert _make().json()["detail"]["code"] == "access_down"
    mem.down = False
    _make()
    mem.invoices.clear()
    assert client.put(f"{BASE}/1", json={"values": {"notes": "x"}}).status_code == 404 and store.get_invoice(1) is not None   # save keeps the row
    assert client.delete(f"{BASE}/1").status_code == 404 and store.get_invoice(1) is None                                 # a header read drops it
```

- [ ] **Step 2: Run it to see it fail**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe -m pytest test_invoice_routes.py -q -p no:cacheprovider`
Expected: collection error `ModuleNotFoundError: No module named 'invoice_routes'`.

- [ ] **Step 3: Write `invoice_routes.py`**

The list export and the two drafts are added in Task 8.

```python
# access-hub/invoice_routes.py
"""
Invoice API for the owner dashboard: the invoice list (from the mirror), the card (header from the mirror, lines and the job's payments
read live from Access), create / save (header and lines in one Access transaction) / delete, the next-number suggestion, payments,
the printable PDF filed in the Invoice Documents folder, the list export, and the two prefilled drafts (deposit from a job, final or
card from a deposit). Every write goes straight to Access (invoice_access) and the saved header is put back in the mirror at once,
with the job's balance worked out again. Owner session only (dashboard_auth.require_dashboard). Until the tables tool has run on the
back end every Access call answers 503 tables_missing and the list carries the missing table names.
"""
from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

import dashboard_auth
import invoice_access as ia
import invoice_documents as idocs
import invoice_pdf
import invoice_rules as rules
from email_access import EmailConfigUnavailable
from mirror.store import mirror_store

logger = logging.getLogger("hub.invoice_routes")

router = APIRouter(prefix="/api/dashboard/invoices", tags=["invoices"], dependencies=[Depends(dashboard_auth.require_dashboard)])

LOOKUP_KEYS = ("jobs", "contacts", "tax_statuses")
DATE = Query("", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
STATUS = Query("", pattern="^(|Draft|Issued|Paid|Void)$")
TYPE = Query("", pattern="^(|Deposit|Final|Credit Card)$")


class InvoiceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any] = Field(default_factory=dict)
    lines: list[dict[str, Any]] = Field(default_factory=list)


class InvoiceSave(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any] = Field(default_factory=dict)
    lines: list[dict[str, Any]] = Field(default_factory=list)
    removed: list[int] = Field(default_factory=list)   # ids of existing lines the user removed; nothing else is deleted
    expected_modified: Optional[str] = None


class PaymentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any] = Field(default_factory=dict)


def _err(status: int, code: str, message: str, **extra) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message, **extra})


def _lookups() -> dict:
    return mirror_store().get_meta("invoice_lookups") or {k: [] for k in LOOKUP_KEYS}


def _cfg() -> dict:
    return rules.settings(mirror_store().get_meta("invoice_settings") or {})


def _received(inquiry_id) -> Decimal:
    raw = (mirror_store().get_meta("invoice_received") or {}).get(str(inquiry_id))
    return Decimal(raw) if raw else Decimal(0)


def _rebalance(inquiry_id) -> float:
    """Work the job's outstanding balance out again from the mirror's invoices and the payments known for the job."""
    if inquiry_id is None:
        return 0.0
    st = mirror_store()
    out = float(rules.job_balance(st.invoices_for_job(inquiry_id), _received(inquiry_id))["outstanding"])
    st.set_job_balance(inquiry_id, out)
    return out


def _enrich(row: dict) -> dict:
    """A header from Access (ids only) with the names the screens show. A name the lists do not have yet keeps the last one known."""
    st = mirror_store()
    out = rules.with_names(row, rules.name_maps(_lookups()))
    old = st.get_invoice(row["id"]) or {}
    for key, name in (("inquiry_id", "job"), ("inquiry_id", "job_no"), ("bill_to_id", "customer"), ("ship_to_id", "ship_to")):
        if not out[name] and row.get(key) and old.get(key) == row.get(key):
            out[name] = old.get(name) or ""
    out["balance"] = float(old.get("balance") or 0)
    return out


def _store(row: dict, old_job=None) -> dict:
    """Put a saved header in the mirror and re-work the balance of its job (and of the job it moved from)."""
    st = mirror_store()
    st.upsert_invoice(row)
    for job in {old_job, row.get("inquiry_id")} - {None}:
        _rebalance(job)
    return st.get_invoice(row["id"]) or row


def _money_out(t: dict) -> dict:
    return {k: float(v) for k, v in t.items()}


def _run(fn, invoice_id: Optional[int] = None, *, drop_on_missing: bool = True):
    """Call an invoice_access function and turn its errors into the API's error shapes."""
    try:
        return fn()
    except rules.InvoiceError as e:
        raise _err(422, "invalid", "Fix the highlighted fields.", fields=e.fields)
    except ia.DuplicateNumber as e:
        raise _err(409, "duplicate_invoice_number", "Another invoice already uses this number.", matches=e.matches)
    except ia.TablesMissing as e:
        raise _err(503, "tables_missing", f"{e} Run tools\\add_invoice_tables_to_access.py on the back end first.", missing=e.missing)
    except ia.ConflictError as e:
        who = e.modified_by or "someone else"
        # ACE can serve a copy a few seconds old: only refresh the cache when Access's copy is not older than ours
        st, cur = mirror_store(), e.current
        have = st.get_invoice(cur["id"]) if cur and cur.get("id") is not None else None
        if cur and (have is None or str(cur.get("date_modified") or "") >= str(have.get("date_modified") or "")):
            st.upsert_invoice(_enrich(cur))
        when = str(e.date_modified or "").replace("T", " ")
        raise _err(409, "conflict", f"This invoice was changed by {who}{f' ({when})' if when else ''}. Reload it and try again.",
                   modified_by=e.modified_by, date_modified=e.date_modified)
    except ia.ReferencedError as e:
        raise _err(409, "referenced", "This invoice has payments recorded against it and cannot be deleted.", refs=e.refs)
    except ia.NotFound:
        if invoice_id is not None and drop_on_missing:
            mirror_store().remove_invoice(invoice_id)
        raise _err(404, "not_found", "No such invoice or payment.")
    except ia.SavedNotReread:
        raise _err(503, "saved_unconfirmed", "Saved in Access but could not be re-read; it will appear within a minute.")
    except EmailConfigUnavailable as e:
        raise _err(503, "access_down", f"Access is not reachable, so nothing was saved. {e}")
    except Exception as e:  # noqa: BLE001
        if type(e).__module__.split(".")[0] == "pyodbc":
            logger.warning("Access error during invoice request: %s", e)
            raise _err(503, "access_down", "Access returned an error, so nothing may have been saved. Check the invoice and try again.")
        raise


def _filters(q, invoice_type, status, date_from, date_to, inquiry_id, number, customer_q, job_q, notes) -> dict:
    return dict(q=q, invoice_type=invoice_type, status=status, date_from=date_from, date_to=date_to, inquiry_id=inquiry_id, number=number,
                customer_q=customer_q, job_q=job_q, notes=notes)


@router.get("")
def list_invoices(q: str = "", invoice_type: str = TYPE, status: str = STATUS, date_from: str = DATE, date_to: str = DATE,
                  inquiry_id: Optional[int] = None, sort: str = "date", desc: bool = True, page: int = Query(1, ge=1),
                  page_size: int = Query(50, ge=1, le=2000), number: str = "", customer_q: str = "", job_q: str = "", notes: str = ""):
    st = mirror_store()
    f = _filters(q, invoice_type, status, date_from, date_to, inquiry_id, number, customer_q, job_q, notes)
    res = st.list_invoices(**f, sort=sort, desc=desc, page=page, page_size=page_size)
    return {"items": res["items"], "total": res["total"], "page": page, "page_size": page_size, "counts": st.invoice_type_counts(**f),
            "synced_at": st.get_meta("invoices_synced_at"), "missing": st.get_meta("invoice_tables_missing") or []}


@router.get("/lookups")
def lookups():
    cfg = _cfg()
    st = mirror_store()
    return {**_lookups(), "settings": {"cc_percent": float(cfg["cc_percent"]), "cc_fixed": float(cfg["cc_fixed"]),
                                       "freight_markup": float(cfg["freight_markup"]), "suggest_number": cfg["suggest_number"]},
            "synced_at": st.get_meta("invoices_synced_at"), "missing": st.get_meta("invoice_tables_missing") or []}


@router.get("/next-number")
def next_number():
    return {"invoice_no": _run(lambda: ia.next_number(enabled=_cfg()["suggest_number"]))}


@router.get("/jobs/{inquiry_id}/payments")
def job_payments(inquiry_id: int):
    """The payments recorded for a job and its balance; also brings the mirror's copy of the job's payments up to date."""
    st = mirror_store()
    items = _run(lambda: ia.list_payments(inquiry_id))
    received = sum((rules.dec(p["amount"]) or Decimal(0) for p in items), Decimal(0))
    st.set_meta("invoice_received", {**(st.get_meta("invoice_received") or {}), str(inquiry_id): str(received)})
    _rebalance(inquiry_id)
    return {"items": items, "balance": _money_out(rules.job_balance(st.invoices_for_job(inquiry_id), received))}


@router.post("/payments")
def add_payment(body: PaymentCreate):
    p = _run(lambda: ia.add_payment(body.values))
    return {"payment": p, **job_payments(p["inquiry_id"])}


@router.delete("/payments/{payment_id}")
def delete_payment(payment_id: int):
    p = _run(lambda: ia.delete_payment(payment_id))
    return {"deleted": payment_id, **job_payments(p["inquiry_id"])}


def _card(row: dict, lines: list) -> dict:
    st, look = mirror_store(), _lookups()
    contact = st.get_contact(row["bill_to_id"]) if row.get("bill_to_id") else None
    return {**row, "lines": lines, "totals": _money_out(rules.totals(row.get("invoice_type"), row, lines)),
            "tax_notice": rules.tax_notice((contact or {}).get("tax_status"), look.get("tax_statuses", [])),
            "locked": (row.get("status") or "Draft") != "Draft"}


@router.get("/{invoice_id}")
def get_invoice(invoice_id: int):
    st = mirror_store()
    lines = _run(lambda: ia.list_lines(invoice_id), invoice_id)
    row = st.get_invoice(invoice_id)
    if row is None:
        row = _store(_enrich(_run(lambda: ia.require_invoice(invoice_id), invoice_id)))
    return _card(row, lines)


@router.post("")
def add_invoice(body: InvoiceCreate):
    row, lines = _run(lambda: ia.create_invoice(body.values, body.lines, cfg=_cfg()))
    return _card(_store(_enrich(row)), lines)


@router.put("/{invoice_id}")
def save_invoice(invoice_id: int, body: InvoiceSave):
    old = mirror_store().get_invoice(invoice_id) or {}
    row, lines = _run(lambda: ia.save_invoice(invoice_id, body.values, body.lines, expected_modified=body.expected_modified, removed=body.removed),
                      invoice_id, drop_on_missing=False)
    return _card(_store(_enrich(row), old.get("inquiry_id")), lines)


@router.get("/{invoice_id}/references")
def invoice_references(invoice_id: int):
    return {"refs": _run(lambda: ia.list_references(invoice_id), invoice_id)}


@router.delete("/{invoice_id}")
def delete_invoice(invoice_id: int):
    old = mirror_store().get_invoice(invoice_id) or {}
    _run(lambda: ia.delete_invoice(invoice_id), invoice_id)
    mirror_store().remove_invoice(invoice_id)
    _rebalance(old.get("inquiry_id"))
    return {"deleted": invoice_id}


@router.post("/{invoice_id}/pdf")
def make_pdf(invoice_id: int):
    """Build the PDF, file it in the Invoice Documents folder (invoice_rules.pdf_path) and return it to open in the browser. A folder
    that cannot be written still returns the PDF, with X-Save-Error saying why; X-Saved-To names the file when it was saved."""
    import export_formats as ef
    st = mirror_store()
    row = _enrich(_run(lambda: ia.require_invoice(invoice_id), invoice_id))
    lines = _run(lambda: ia.list_lines(invoice_id), invoice_id)
    parties = {k: (st.get_contact(row[col]) or {}) if row.get(col) else {} for k, col in (("bill_to", "bill_to_id"), ("ship_to", "ship_to_id"))}
    root = idocs.invoice_dir()
    if not idocs.reachable(root):
        raise _err(503, "folder_unreachable", f"The invoice documents folder cannot be reached ({root}), so no PDF was filed.")
    try:
        path = rules.pdf_path(root, row.get("customer") or "", row.get("invoice_date"), row.get("invoice_no") or "",
                              row.get("project_line1") or row.get("job") or "")
    except rules.InvoiceError as e:
        raise _err(422, "invalid", "Fill these in before making the PDF.", fields=e.fields)
    data = invoice_pdf.build_pdf(row, lines, parties, _cfg())
    headers = {"Content-Disposition": f'inline; filename="{ef._safe_stem(path.stem)}.pdf"'}
    try:
        if idocs.inside(root, path) is None:
            raise OSError("the file would land outside the invoice documents folder")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        headers["X-Saved-To"] = quote(str(path))
    except OSError as e:
        logger.warning("invoice PDF for %s not saved to %s: %s", invoice_id, path, e)
        headers["X-Save-Error"] = quote(str(e)[:200])
    return Response(content=data, media_type="application/pdf", headers=headers)
```

- [ ] **Step 4: Include the router**

In `access-hub/main.py`, find:

```
from purchasing_routes import router as purchasing_router
```

replace with:

```
from purchasing_routes import router as purchasing_router
from invoice_routes import router as invoice_router
```

In `access-hub/main.py`, find:

```
app.include_router(purchasing_router)
```

replace with:

```
app.include_router(purchasing_router)
app.include_router(invoice_router)
```

- [ ] **Step 5: Run the tests**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe -m pytest test_invoice_routes.py test_invoice_access.py test_purchasing_routes.py -q -p no:cacheprovider`
Expected: all pass (`12` new).

No commit (owner rule).

---

### Task 8: List export and the job-based drafts

**Files:**
- Modify: `access-hub/invoice_routes.py`
- Test: `access-hub/test_invoice_export.py`

**Interfaces:**
- Consumes: `export_formats.Col(label, key, kind)`, `export_formats.respond_export(format, title, cols, rows, stem, meta)` (CSV / XLSX / PDF, unknown format -> 400); `invoice_rules.deposit_draft`, `final_draft`; `invoice_access.next_number`, `require_invoice`, `list_lines`, `received_for`.
- Produces: `GET /api/dashboard/invoices/export` (the list filters + `format`), `GET /drafts/deposit?inquiry_id=` (a prefilled, unsaved deposit invoice: the job's customer as bill-to when it is a known contact, the job name as project line 1, the suggested number, today, Will-Call, the freight mark-up setting, no lines), `GET /drafts/final?from_id=&card=` (a prefilled, unsaved final or card invoice from an invoice of the job: its header and lines without ids, previous payments = the payments recorded for the job, the card fee settings on a card invoice); `_today() -> date` (patched by tests). Both routes are registered before `GET /{invoice_id}` so `export` is not taken for an id.

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_invoice_export.py
from datetime import date

import invoice_routes
from test_invoice_routes import BASE, THOMAS, _make, client, env  # noqa: F401  (env is the shared fixture)


def test_export_formats_follow_the_filters(env):  # noqa: F811
    _make()
    _make(invoice_no="50714", invoice_type="Deposit", inquiry_id=7, bill_to_id=70)
    r = client.get(f"{BASE}/export", params={"format": "csv", "invoice_type": "Deposit"})
    assert r.status_code == 200 and "50714" in r.text and "50720" not in r.text and "Customer" in r.text and "Job balance" in r.text
    assert "2026-11-16" in r.text and "Cuba City School" in r.text
    assert client.get(f"{BASE}/export", params={"format": "xlsx"}).content[:2] == b"PK"
    assert client.get(f"{BASE}/export", params={"format": "pdf"}).content[:4] == b"%PDF"
    assert client.get(f"{BASE}/export", params={"format": "doc"}).status_code == 400
    r = client.get(f"{BASE}/export", params={"format": "csv", "customer_q": "thomas", "number": "507"})
    assert "50720" in r.text and "50714" not in r.text


def test_export_and_the_drafts_are_not_taken_for_an_invoice_id(env):  # noqa: F811
    assert client.get(f"{BASE}/export").status_code == 200
    assert client.get(f"{BASE}/drafts/deposit", params={"inquiry_id": 999}).status_code == 404


def test_deposit_draft_from_a_job_proposes_its_customer_and_the_next_number(env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(invoice_routes, "_today", lambda: date(2026, 11, 2))
    _make(invoice_no="50713")
    d = client.get(f"{BASE}/drafts/deposit", params={"inquiry_id": 7}).json()
    assert (d["invoice_type"], d["inquiry_id"], d["bill_to_id"], d["invoice_no"], d["invoice_date"], d["project_line1"], d["ship_via"],
            d["freight_markup"], d["lines"]) == ("Deposit", 7, 70, "50714", "2026-11-02", "Cuba City School", "Will-Call", 15.0, [])
    assert client.get(BASE).json()["total"] == 1                                   # a draft is not saved


def test_final_and_card_drafts_from_a_deposit_take_its_lines_and_the_recorded_payments(env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(invoice_routes, "_today", lambda: date(2026, 11, 23))
    dep = _make(invoice_no="50714", invoice_type="Deposit", inquiry_id=7, bill_to_id=70, customer_po="EG-160", freight_cost=None,
                lines=[{"qty": None, "description": "Lump sum", "unit_price": 61692.42}]).json()
    assert dep["total_due"] == 30846.21
    client.post(f"{BASE}/payments", json={"values": {"inquiry_id": 7, "invoice_id": dep["id"], "pay_date": "2026-11-02", "amount": 31034.21}})
    f = client.get(f"{BASE}/drafts/final", params={"from_id": dep["id"]}).json()
    assert (f["invoice_type"], f["invoice_no"], f["previous_payments"], f["customer_po"], f["invoice_date"]) == \
        ("Final", "50715", 31034.21, "EG-160", "2026-11-23")
    assert f["lines"] == [{"qty": None, "description": "Lump sum", "unit_price": 61692.42, "notes": None}]
    saved = client.post(BASE, json={"values": {k: v for k, v in f.items() if k != "lines"}, "lines": f["lines"]}).json()
    assert saved["total_due"] == 30658.21 and saved["balance"] == 30658.21           # the workbook's final invoice amount
    c = client.get(f"{BASE}/drafts/final", params={"from_id": dep["id"], "card": "true"}).json()
    assert (c["invoice_type"], c["cc_percent"], c["cc_fixed"], c["invoice_no"]) == ("Credit Card", 3.4, 0.3, "50716")
    card = client.post(BASE, json={"values": {k: v for k, v in c.items() if k != "lines"}, "lines": c["lines"]}).json()
    assert (card["cc_charge"], card["total_due"]) == (1079.38, 31737.59)
    assert client.get(f"{BASE}/drafts/final", params={"from_id": 999}).status_code == 404
```

- [ ] **Step 2: Run it to see it fail**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe -m pytest test_invoice_export.py -q -p no:cacheprovider`
Expected: failures: `/export` answers 422 (taken for an invoice id) and `invoice_routes` has no `_today`.

- [ ] **Step 3: Add the routes**

In `access-hub/invoice_routes.py`, find:

```
import logging
from decimal import Decimal
```

replace with:

```
import logging
from datetime import date
from decimal import Decimal
```

In `access-hub/invoice_routes.py`, find:

```
def _lookups() -> dict:
```

replace with:

```
def _today() -> date:
    return date.today()


def _lookups() -> dict:
```

In `access-hub/invoice_routes.py`, find:

```
@router.get("/jobs/{inquiry_id}/payments")
```

replace with:

```
EXPORT_COLUMNS = [("Date", "invoice_date", "date"), ("Type", "invoice_type", "text"), ("Number", "invoice_no", "text"),
                  ("Customer", "customer", "text"), ("Job", "job", "text"), ("Job no.", "job_no", "text"), ("Status", "status", "text"),
                  ("Total due", "total_due", "money"), ("Job balance", "balance", "money")]


@router.get("/export")
def export_invoices(q: str = "", invoice_type: str = TYPE, status: str = STATUS, date_from: str = DATE, date_to: str = DATE,
                    inquiry_id: Optional[int] = None, format: str = Query("csv"), number: str = "", customer_q: str = "", job_q: str = "",
                    notes: str = ""):
    """The list with the same filters as CSV, Excel or PDF (export_formats); unknown format -> 400."""
    import export_formats as ef
    st, rows, page = mirror_store(), [], 1
    f = _filters(q, invoice_type, status, date_from, date_to, inquiry_id, number, customer_q, job_q, notes)
    while True:
        res = st.list_invoices(**f, page=page, page_size=1000)
        rows += [{**r, "invoice_date": str(r.get("invoice_date") or "")[:10]} for r in res["items"]]
        if not res["items"] or len(rows) >= res["total"]:
            break
        page += 1
    cols = [ef.Col(label, key, kind) for label, key, kind in EXPORT_COLUMNS]
    return ef.respond_export(format, "Invoices", cols, rows, "invoices",
                             {"filters": {"Search": q, "Type": invoice_type, "Status": status, "From": date_from, "To": date_to,
                                          "Invoice no.": number, "Customer contains": customer_q, "Job contains": job_q, "Notes": notes}})


@router.get("/drafts/deposit")
def deposit_draft(inquiry_id: int):
    """A new deposit invoice for the job, prefilled and NOT saved (the card opens it as a new invoice)."""
    look = _lookups()
    job = next((j for j in look.get("jobs", []) if j["id"] == inquiry_id), None)
    if job is None:
        raise _err(404, "not_found", "No such job in the job list.")
    number = _run(lambda: ia.next_number(enabled=_cfg()["suggest_number"]))
    return rules.deposit_draft(job, look.get("contacts", []), _cfg(), number, _today())


@router.get("/drafts/final")
def final_draft(from_id: int, card: bool = False):
    """A new final (or credit card) invoice from an invoice of the job, prefilled and NOT saved: its lines, and previous payments =
    the payments recorded for the job."""
    src = _run(lambda: ia.require_invoice(from_id), from_id)
    lines = _run(lambda: ia.list_lines(from_id), from_id)
    received = _run(lambda: ia.received_for(src["inquiry_id"])) if src.get("inquiry_id") else Decimal(0)
    number = _run(lambda: ia.next_number(enabled=_cfg()["suggest_number"]))
    return rules.final_draft(src, lines, received, _cfg(), number, _today(), card=card)


@router.get("/jobs/{inquiry_id}/payments")
```

- [ ] **Step 4: Run the tests**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe -m pytest test_invoice_export.py test_invoice_routes.py -q -p no:cacheprovider`
Expected: all pass (`4` new).

No commit (owner rule).

---

### Task 9: Dashboard page (nav, section, card, live totals, payments, styles, packaged copies, launcher, browser check)

**Files:**
- Create: `access-hub/static/invoice_math.js`, `access-hub/static/invoices.js`
- Modify: `access-hub/templates/dashboard.html` (section after Purchasing, modal after the Purchasing card, `HASH_TO_SECTION`, `PAGE_META`, script tags), `access-hub/templates/_hubnav.html`, `access-hub/static/hub.css`, `access-hub/main.py` (cache-buster), `access-hub/test_modal_layout.py`
- Copy: the five packaged files under `deploy/installer/module-src/resources/`
- Create: `.claude/dev-hub-invoices.bat`; modify `.claude/launch.json`
- Test: `access-hub/test_invoice_page.py`

**Interfaces:**
- Consumes: every endpoint of Tasks 7 and 8 and their JSON names; `window.exportWire(buttonId, urlFn)` and `window.queueSticky()` from `dashboard.html`; the shared `.modal-bg/.modal/.m-body/.m-foot/.btn/.ctl/.dsheet/.schip/.toolbar` styles.
- Produces: `window.InvoiceMath` (`units lineAmount subtotal depositDue freightBilled taxAmount cardFee totals format`, whole cents; `module.exports` under Node), the `#invoices` page with ids `detail-invoices iv-search iv-status iv-from iv-to iv-fields-toggle iv-deposit iv-add iv-export iv-fields iv-f-number iv-f-customer iv-f-job iv-f-notes iv-f-clear iv-notice iv-chips iv-rows iv-empty iv-count iv-prev iv-next iv-modal-bg iv-modal iv-dialog`, localStorage key `hubInvoiceFields`.

The card: Invoice box (type, number + "Suggest number", date, status limited to the allowed next statuses, ship via, freight terms), Customer and job box (job, bill to, ship to, attention, customer PO, three project lines), Lines (qty, description, unit price, live amount, notes, up / down / remove, add), Amounts (freight cost and mark-up, three tax percentages, typed tax amount, non-taxable, previous payments on final/card, card % and fixed fee on card) with the live totals worked out by `InvoiceMath` exactly as the server does, the tax-exempt notice, Notes, and on a saved invoice the job's payments (record / delete, date + amount + reference only) and balance. Footer: Delete (draft only), PDF, "Make final invoice" / "Make card invoice" on a deposit, Cancel, Save. An issued, paid or void invoice shows a notice and only status and notes stay editable.

- [ ] **Step 1: Write the failing test**

The last test runs `invoice_math.js` under Node on the workbook cases and edge cases and compares every total with `invoice_rules.totals` to the cent (skipped where Node is not installed).

```python
# access-hub/test_invoice_page.py
import json
import re
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import invoice_rules as rules
from main import app

client = TestClient(app)
HERE = Path(__file__).parent
IDS = ["detail-invoices", "iv-search", "iv-status", "iv-from", "iv-to", "iv-fields-toggle", "iv-deposit", "iv-add", "iv-export", "iv-fields",
       "iv-f-number", "iv-f-customer", "iv-f-job", "iv-f-notes", "iv-f-clear", "iv-notice", "iv-chips", "iv-rows", "iv-empty", "iv-count",
       "iv-prev", "iv-next", "iv-modal-bg", "iv-modal", "iv-dialog"]


def _page():
    r = client.get("/dashboard")
    assert r.status_code == 200
    return r.text


def _js(name="invoices.js"):
    r = client.get(f"/static/{name}")
    assert r.status_code == 200
    return r.text


def test_dashboard_has_the_invoice_section_and_every_id_the_script_reads():
    html = _page()
    for i in IDS:
        assert f'id="{i}"' in html, i
    assert 'id="iv-type"' not in html                                  # the three types are chips, not a dropdown
    assert 'data-anchor="invoices"' in html and "/dashboard#invoices" in html
    assert html.index("/static/invoice_math.js") < html.index("/static/invoices.js")


def test_every_id_the_script_reads_exists_in_the_page():
    html, js = _page(), _js()
    used = set(re.findall(r'\$\("(iv-[a-z-]+)"\)', js))
    assert used, "the script should read some iv- ids"
    for i in used:
        assert f'id="{i}"' in html, i


def test_the_card_sits_outside_every_page_section():
    html = _page()
    before = html[:html.index('id="iv-modal-bg"')]
    assert before.rfind("</section>") > before.rfind("<section")


def test_script_uses_the_documented_endpoints_and_never_card_or_bank_data():
    js = _js()
    assert 'var API = "/api/dashboard/invoices"' in js
    for frag in ("/lookups", "/next-number", "/payments", "/jobs/", "/pdf", "/export?", "/references", "/drafts/deposit", "/drafts/final"):
        assert frag in js, frag
    low = js.lower()
    for bad in ("card_number", "cvv", "routing", "account_number", "payment_method", "password"):
        assert bad not in low, bad


def test_card_is_an_accessible_dialog_with_guards():
    js = _js()
    assert "aria-modal" in js and "aria-labelledby" in js and '"Escape"' in js
    assert "Discard your changes?" in js and "Keep editing" in js
    assert '"(unknown)"' in js and "dataset.start" in js and "v !== was" in js and "v[k] !== ln.start[k]" in js
    assert js.count("if (st.busy) return;") >= 4 and "removed: st.removed.slice()" in js


def test_list_has_type_chips_field_search_and_dashes_for_zero():
    js = _js()
    assert "hubInvoiceFields" in js and "invoice_type" in js and '"iv-type"' not in js
    assert 'Number(v) === 0 ? "\u2014"' in js


def test_failed_first_load_can_be_retried():
    js = _js()
    show = js[js.index("function show()"):]
    assert ".catch(" in show and "st.loaded = false" in show.split(".catch(")[1]


def test_hub_css_styles_the_page_and_the_lines_scroll_on_a_phone():
    css = client.get("/static/hub.css").text
    assert "#detail-invoices .iv-chips" in css and "#iv-modal .iv-lines-wrap { overflow-x:auto; }" in css


def test_hash_router_page_meta_nav_and_cache_buster_know_invoices():
    html = _page()
    block = html[html.index("HASH_TO_SECTION"):]
    assert 'invoices: "invoices"' in block.split("}")[0]
    assert re.search(r'^\s*invoices:\s*\["Invoices"', html, re.M)
    nav = (HERE / "templates" / "_hubnav.html").read_text(encoding="utf-8")
    assert nav.index("'/dashboard#purchasing'") < nav.index("'/dashboard#invoices'") and "'invoices':" in nav
    main = (HERE / "main.py").read_text(encoding="utf-8")
    assert '"invoice_math.js", "invoices.js"' in main


def test_packaged_copies_match_the_source():
    res = HERE.parent / "deploy" / "installer" / "module-src" / "resources"
    for rel in ("static/invoices.js", "static/invoice_math.js", "static/hub.css", "templates/dashboard.html", "templates/_hubnav.html"):
        assert (res / rel).read_bytes() == (HERE / rel).read_bytes(), rel


CASES = [
    ("Final", {"freight_cost": "24", "freight_markup": "0"},
     [{"qty": "2", "unit_price": "29.58"}, {"qty": "2", "unit_price": "47.94"}]),                        # Thomas Door
    ("Credit Card", {"freight_cost": "24", "freight_markup": "0", "cc_percent": "3.4", "cc_fixed": "0.30"},
     [{"qty": "2", "unit_price": "29.58"}, {"qty": "2", "unit_price": "47.94"}]),
    ("Deposit", {}, [{"qty": "", "unit_price": "61692.42"}, {"qty": "1", "unit_price": ""}]),            # Cuba City School
    ("Credit Card", {"previous_payments": "31034.21"}, [{"qty": "", "unit_price": "61692.42"}]),       # default card rate
    ("Final", {"freight_cost": "10.01", "freight_markup": "15", "tax_amount": "12.345", "previous_payments": "50"},
     [{"qty": "3", "unit_price": "0.335"}, {"qty": "3", "unit_price": "0.335"}, {"qty": "-1.5", "unit_price": "0.5"}]),
    ("Credit Card", {"previous_payments": "500", "cc_percent": "3.5", "cc_fixed": "0"}, [{"qty": "1", "unit_price": "100"}]),
    ("Deposit", {}, [{"qty": "1", "unit_price": "0.05"}]),
    ("Final", {"freight_cost": "1234.5678", "freight_markup": "12.5"}, [{"qty": "7.25", "unit_price": "1999.9999"}]),
]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_live_totals_in_the_browser_match_the_server_to_the_cent():
    script = ("var M = require(%s); var cases = %s; console.log(JSON.stringify(cases.map(function (c) { return M.totals(c[0], c[1], c[2]); })));"
              % (json.dumps(str(HERE / "static" / "invoice_math.js")), json.dumps(CASES)))
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=60, check=True).stdout
    got = json.loads(out)
    for (kind, values, lines), js in zip(CASES, got):
        py = rules.totals(kind, values, lines)
        assert {k: Decimal(js[k]) / 100 for k in py} == py, (kind, values, lines)
```

- [ ] **Step 2: Run it to see it fail**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe -m pytest test_invoice_page.py -q -p no:cacheprovider`
Expected: failures: no `detail-invoices` section and `/static/invoices.js` answers 404.

- [ ] **Step 3: The browser money rules**

Create `access-hub/static/invoice_math.js`:

```javascript
/* invoice money math for the live totals on the invoice card: the same rules as invoice_rules.py (test_invoice_page.py runs both on
   the same cases). Amounts are whole cents and inputs exact counts of 1/10000 (Access Currency), so no float rounding creeps in:
   each value is rounded half-up to four decimals, a line amount half-up to cents, the totals are sums of the rounded lines, the deposit
   is half the subtotal, freight = cost x (1 + mark-up %), tax is the typed amount, the card bill is rounded UP to the cent.
   shortcut: exact while a line's qty x price stays under about $90 million (2^53 / 10^8); use BigInt if invoices ever get that big. */
(function (root) {
  var DEFAULT_CC_PERCENT = "3.4", DEFAULT_CC_FIXED = "0.30";

  function units(v) {                       // exact 1/10000 units, rounded half-up like Decimal.quantize(0.0001); null when blank or bad
    if (v === null || v === undefined) return null;
    var s = typeof v === "number" ? (isFinite(v) ? v.toFixed(5) : "") : String(v).trim();
    var m = /^([+-]?)(\d*)(?:\.(\d*))?$/.exec(s);
    if (!s || !m || (m[2] === "" && !m[3])) return null;
    var frac = ((m[3] || "") + "00000").slice(0, 5);
    var n = Number((m[2] || "0") + frac.slice(0, 4)) + (frac.charAt(4) >= "5" ? 1 : 0);
    return m[1] === "-" ? -n : n;
  }
  function divHalfUp(n, d) {                // n / d rounded half away from zero (Python ROUND_HALF_UP); d even, both exact integers
    var a = Math.abs(n), q = Math.floor(a / d), r = a - q * d;
    if (r * 2 >= d) q += 1;
    return n < 0 ? -q : q;
  }
  function divUp(n, d) {                    // n / d rounded up (n >= 0, d > 0), integers only
    var q = Math.floor(n / d), r = n - q * d;
    if (r < 0) { q -= 1; r += d; }
    if (r >= d) { q += 1; r -= d; }
    return r > 0 ? q + 1 : q;
  }
  function lineAmount(qty, price) {         // cents; a price with no quantity is a lump sum; no price, no amount (null)
    var p = units(price), q = units(qty);
    if (p === null) return null;
    return q === null ? divHalfUp(p, 100) : divHalfUp(q * p, 1000000);
  }
  function subtotal(lines) {
    return (lines || []).reduce(function (t, ln) { return t + (lineAmount(ln.qty, ln.unit_price) || 0); }, 0);
  }
  function depositDue(sub) { return divHalfUp(sub, 2); }
  function freightBilled(cost, markup) {
    var c = units(cost), m = units(markup) || 0;
    return c === null ? 0 : divHalfUp(c * (1000000 + m), 100000000);
  }
  function taxAmount(values) { return divHalfUp(units(values.tax_amount) || 0, 100); }   // v1: typed by hand (invoice_rules.tax_amount)
  function cents(v) { return divHalfUp(units(v) || 0, 100); }
  function cardFee(amount, percent, fixed) { // [billed, charge] in cents; nothing due, nothing charged
    if (amount <= 0) return [amount, 0];
    var p = units(percent) || 0, f = units(fixed) || 0;
    var billed = divUp((amount * 100 + f) * 10000, 1000000 - p);
    return [billed, billed - amount];
  }
  function totals(type, values, lines) {
    values = values || {};
    var sub = subtotal(lines), fb = freightBilled(values.freight_cost, values.freight_markup), tax = taxAmount(values);
    var prev = cents(values.previous_payments);
    var out = { subtotal: sub, freight_billed: fb, tax_amount: tax, before_tax: sub + fb, after_tax: sub + fb + tax, previous_payments: prev, cc_charge: 0 };
    if (type === "Deposit") { out.total_due = depositDue(sub); return out; }
    var due = out.after_tax - prev;
    if (type === "Credit Card") {
      var pct = values.cc_percent == null || String(values.cc_percent).trim() === "" ? DEFAULT_CC_PERCENT : values.cc_percent;
      var fixed = values.cc_fixed == null || String(values.cc_fixed).trim() === "" ? DEFAULT_CC_FIXED : values.cc_fixed;
      var fee = cardFee(due, pct, fixed);
      due = fee[0]; out.cc_charge = fee[1];
    }
    out.total_due = due;
    return out;
  }
  function format(c) {                      // cents -> "$1,234.56" / "-$3.25"
    var a = Math.abs(c), d = Math.floor(a / 100), r = a - d * 100;
    return (c < 0 ? "-$" : "$") + d.toLocaleString("en-US") + "." + (r < 10 ? "0" : "") + r;
  }
  var api = { units: units, lineAmount: lineAmount, subtotal: subtotal, depositDue: depositDue, freightBilled: freightBilled,
              taxAmount: taxAmount, cardFee: cardFee, totals: totals, format: format };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.InvoiceMath = api;
})(this);
```

- [ ] **Step 4: The page script**

Create `access-hub/static/invoices.js` (the `—` and `×` are the literal characters, as in `purchasing.js`):

```javascript
/* invoice module */
(function () {
  var API = "/api/dashboard/invoices";
  var M = window.InvoiceMath;
  var $ = function (id) { return document.getElementById(id); };
  var st = { type: "", page: 1, size: 200, sort: "date", desc: true, look: null, loaded: false, cur: null, form: null, lines: [], removed: [],
             busy: false, initial: "", seq: 0, opener: null, lineErrs: null, ro: false, linesBody: null, totalsEl: null, msg: null };
  var TYPES = ["Deposit", "Final", "Credit Card"];
  var NEXT = { Draft: ["Issued", "Void"], Issued: ["Draft", "Paid", "Void"], Paid: ["Issued"], Void: [] };
  var GROUPS = [
    ["Invoice", [["invoice_type", "Type", "type"], ["invoice_no", "Invoice number", "number"], ["invoice_date", "Invoice date", "date"],
                 ["status", "Status", "status"], ["ship_via", "Ship via"], ["freight_terms", "Freight terms"]]],
    ["Customer and job", [["inquiry_id", "Job", "jobs"], ["bill_to_id", "Bill to", "contacts"], ["ship_to_id", "Ship to (blank = bill to)", "contacts"],
                          ["attention", "Attention"], ["customer_po", "Customer PO"], ["project_line1", "Project (line 1)"],
                          ["project_line2", "Project (line 2)"], ["project_line3", "Project (line 3)"]]],
    ["Amounts", [["freight_cost", "Freight cost", "money"], ["freight_markup", "Freight mark-up %", "money"], ["tax_state", "State tax %", "money"],
                 ["tax_county", "County tax %", "money"], ["tax_district", "District tax %", "money"], ["tax_amount", "Sales tax amount (typed)", "money"],
                 ["non_taxable", "Non-taxable amount", "money"], ["previous_payments", "Previous payments", "money", "final"],
                 ["cc_percent", "Card fee %", "money", "card"], ["cc_fixed", "Card fixed fee", "money", "card"]]],
    ["Notes", [["notes", "Notes (printed)", "area"]]]
  ];
  var LISTS = { jobs: 1, contacts: 1 };
  var ENRICHED = { inquiry_id: "job", bill_to_id: "customer", ship_to_id: "ship_to" };
  var LINE_KEYS = ["qty", "description", "unit_price", "notes"];
  var LINE_NUM = { qty: 1, unit_price: 1 };
  var timer;

  /* ---------- helpers ---------- */
  function el(tag, attrs, text) {
    var n = document.createElement(tag), k;
    for (k in (attrs || {})) if (Object.prototype.hasOwnProperty.call(attrs, k)) n.setAttribute(k, attrs[k]);
    if (text != null) n.textContent = text;
    return n;
  }
  function api(method, url, body) {
    var opt = { method: method, credentials: "same-origin", headers: {} };
    if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    return fetch(url, opt).then(function (r) {
      return r.text().then(function (t) {
        var j = null;
        try { j = t ? JSON.parse(t) : null; } catch (e) { j = null; }
        if (!r.ok) throw { status: r.status, body: j };
        return j;
      });
    });
  }
  function has(v) { return v != null && String(v).trim() !== ""; }
  function sval(v) { return v == null ? "" : String(v); }
  function day(v) { return v ? String(v).slice(0, 10) : ""; }
  function stamp(t) { return t ? String(t).replace("T", " ").slice(0, 19) : ""; }
  function today() {
    var d = new Date();
    return d.getFullYear() + "-" + ("0" + (d.getMonth() + 1)).slice(-2) + "-" + ("0" + d.getDate()).slice(-2);
  }
  function money(v) { return v == null || v === "" ? "" : M.format(M.lineAmount(null, v)); }   // dollars -> "$1,234.56" (half-up cents)
  function errText(err, fallback) {
    var d = err && err.body && err.body.detail;
    if (d && typeof d === "object" && d.message) return d.message;
    if (typeof d === "string") return d;
    return fallback || "Something went wrong. Try again.";
  }
  function btn(label, cls, handler) {
    var b = el("button", { type: "button", "class": cls || "btn" }, label);
    if (handler) b.addEventListener("click", handler);
    return b;
  }
  function notice(msg) { var n = $("iv-notice"); n.textContent = msg || ""; n.hidden = !msg; }
  function dialog(title, message, buttons) {
    var d = $("iv-dialog"); d.textContent = "";
    d.appendChild(el("h3", {}, title));
    (Array.isArray(message) ? message : [message]).forEach(function (m) { d.appendChild(el("p", {}, m)); });
    var row = el("div", { "class": "iv-dlg-row" });
    buttons.forEach(function (b) { row.appendChild(btn(b[0], "btn", function () { d.close(); if (b[1]) b[1](); })); });
    d.appendChild(row); d.showModal();
  }
  function missingText(missing) {
    return missing && missing.length ? "The invoice tables are not in the Access database yet (" + missing.join(", ") +
      "). Run add_invoice_tables_to_access.py on the back end (see the Invoice Tables README); until then invoices cannot be saved." : "";
  }

  /* ---------- lookups ---------- */
  function labelOf(list, x) {
    if (list === "jobs") return [x.name, x.customer, x.inquiry_no].filter(has).join(" - ");
    if (list === "contacts") return [x.name, x.contact, x.place].filter(has).join(" - ");
    return x.name || String(x.id);
  }
  function optionsFor(sel, list, val, known) {
    var items = (st.look && st.look[list]) || [];
    sel.appendChild(el("option", { value: "" }, ""));
    items.forEach(function (x) { sel.appendChild(el("option", { value: String(x.id) }, labelOf(list, x))); });
    // a stored id missing from the list gets its own option, so the form round-trips it instead of blanking it
    if (val !== "" && !items.some(function (x) { return String(x.id) === val; })) sel.appendChild(el("option", { value: val }, known || "(unknown)"));
    sel.value = val;
  }
  function choices(sel, values, val) {         // type and status always have a value: no blank option
    values.forEach(function (v) { sel.appendChild(el("option", { value: v }, v)); });
    if (val !== "" && values.indexOf(val) < 0) sel.appendChild(el("option", { value: val }, val));
    sel.value = val;
  }
  function loadLookups() {
    return api("GET", API + "/lookups").then(function (l) {
      st.look = l;
      notice(missingText(l.missing) || (l.synced_at ? "" : "The invoice lists have not been copied from Access yet; they appear after the next refresh."));
    });
  }

  /* ---------- list ---------- */
  var FIELD_IDS = { number: "iv-f-number", customer_q: "iv-f-customer", job_q: "iv-f-job", notes: "iv-f-notes" };
  function filters() {
    var p = new URLSearchParams(), q = $("iv-search").value.trim();
    if (q) p.set("q", q);
    [["iv-status", "status"], ["iv-from", "date_from"], ["iv-to", "date_to"]].forEach(function (m) { if ($(m[0]).value) p.set(m[1], $(m[0]).value); });
    if (st.type) p.set("invoice_type", st.type);
    Object.keys(FIELD_IDS).forEach(function (k) { var v = $(FIELD_IDS[k]).value.trim(); if (v) p.set(k, v); });
    return p;
  }
  function qs() {
    var p = filters();
    p.set("sort", st.sort); p.set("desc", st.desc); p.set("page", st.page); p.set("page_size", st.size);
    return p.toString();
  }
  function markSort() {
    Array.prototype.forEach.call(document.querySelectorAll("#detail-invoices th[data-sort]"), function (th) {
      var on = th.getAttribute("data-sort") === st.sort;
      th.setAttribute("aria-sort", on ? (st.desc ? "descending" : "ascending") : "none");
    });
  }
  function renderChips(counts) {
    var box = $("iv-chips"), cur = st.type;
    box.textContent = "";
    (counts || []).forEach(function (c) {
      var on = c.invoice_type === cur;
      var b = btn(c.invoice_type + " (" + c.count + ")", "iv-chip" + (on ? " active" : ""), function () { st.type = on ? "" : c.invoice_type; reload(); });
      b.setAttribute("aria-pressed", on ? "true" : "false");
      box.appendChild(b);
    });
  }
  function dash(v) { return Number(v) === 0 ? "—" : money(v); }   // a zero amount in the list is a dash, not $0.00
  function load() {
    return api("GET", API + "?" + qs()).then(function (r) {
      var body = $("iv-rows"), items = r.items || [], first = (r.page - 1) * r.page_size;
      body.textContent = "";
      items.forEach(function (d, i) {
        var tr = el("tr", { tabindex: "0", "data-id": String(d.id) });
        if (d.status === "Void") tr.className = "iv-muted";
        tr.appendChild(el("td", { "class": "rs" }, String(first + i + 1)));
        [day(d.invoice_date), d.invoice_type, d.invoice_no, d.customer, [d.job, d.job_no].filter(has).join(" - "), d.status].forEach(function (v) {
          tr.appendChild(el("td", {}, v || ""));
        });
        tr.appendChild(el("td", { "class": "iv-num" }, dash(d.total_due)));
        tr.appendChild(el("td", { "class": "iv-num" }, dash(d.balance)));
        tr.addEventListener("click", function () { openCard(d.id, tr); });
        tr.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); openCard(d.id, tr); } });
        body.appendChild(tr);
      });
      var from = items.length ? first + 1 : 0, to = first + items.length;
      $("iv-count").textContent = "Showing " + from + (items.length ? "-" + to : "") + " of " + r.total;
      $("iv-prev").disabled = r.page <= 1; $("iv-next").disabled = to >= r.total;
      $("iv-empty").hidden = items.length > 0; $("iv-empty").textContent = "No invoices match these filters.";
      if (r.missing && r.missing.length) notice(missingText(r.missing));
      renderChips(r.counts);
      if (window.queueSticky) window.queueSticky();
    });
  }
  function reload() {
    st.page = 1;
    load().catch(function (e) { $("iv-empty").hidden = false; $("iv-empty").textContent = errText(e, "Could not load invoices."); });
  }

  /* ---------- card ---------- */
  function cardOpen() { return $("iv-modal-bg").classList.contains("open"); }
  function focusables() {
    return Array.prototype.filter.call($("iv-modal").querySelectorAll('button, input, select, textarea, a[href], [tabindex]:not([tabindex="-1"])'),
      function (n) { return !n.disabled && !n.hidden && n.type !== "hidden" && n.offsetParent !== null; });
  }
  function closeCard() {
    $("iv-modal-bg").classList.remove("open"); st.seq += 1; st.form = null; st.initial = "";
    var o = st.opener; st.opener = null;
    if (!o || !o.isConnected) o = $("iv-add");
    o.focus();
  }
  function collect(form) { var out = {}; Object.keys(form).forEach(function (k) { out[k] = form[k].value; }); return out; }
  function collectLine(ln) { var out = {}; LINE_KEYS.forEach(function (k) { out[k] = ln.ctl[k].value; }); return out; }
  function snapshot() {
    return JSON.stringify({ h: st.form ? collect(st.form) : null, r: st.removed,
                            l: st.lines.map(function (ln) { return [ln.id || 0, ln.ctl ? collectLine(ln) : ln.cur]; }) });
  }
  function dirty() { return !!st.form && snapshot() !== st.initial; }
  function requestClose() {
    if (dirty()) dialog("Discard your changes?", "You have unsaved changes to this invoice.", [["Keep editing", null], ["Discard", closeCard]]);
    else closeCard();
  }
  function openCard(id, opener, draft) {
    if (!cardOpen()) st.opener = opener || document.activeElement;
    var modal = $("iv-modal"), seq = st.seq = st.seq + 1;
    $("iv-modal-bg").classList.add("open"); st.form = null;
    modal.textContent = ""; modal.appendChild(el("p", { "class": "iv-loading", role: "status" }, id ? "Loading..." : "New invoice"));
    modal.focus();
    var blank = { invoice_type: "Final", status: "Draft", invoice_date: today(), ship_via: "Will-Call",
                  freight_markup: st.look && st.look.settings ? st.look.settings.freight_markup : 15, lines: [] };
    (id ? api("GET", API + "/" + id) : Promise.resolve(draft || blank)).then(function (c) {
      if (seq !== st.seq) return;
      renderCard(c, null, null);
    }).catch(function (e) {
      if (seq !== st.seq) return;
      modal.textContent = ""; modal.appendChild(el("p", { role: "alert", "class": "iv-loading" }, errText(e, "Could not open the invoice.")));
      modal.appendChild(btn("Close", "btn", closeCard));
    });
  }
  function lineState(l, i) {
    var s = {};
    LINE_KEYS.forEach(function (k) { s[k] = sval(l[k]); });
    return { id: l.id || null, pos: i, start: s, cur: JSON.parse(JSON.stringify(s)), ctl: null };
  }
  function box(title) { var b = el("section", { "class": "iv-box" }); b.appendChild(el("h4", {}, title)); return b; }
  function renderCard(c, errors, draft) {
    var modal = $("iv-modal"), form = {}, locked = !!c.locked;
    modal.textContent = ""; st.form = null; st.cur = c;
    if (!draft) { st.lines = (c.lines || []).map(lineState); st.removed = []; }
    var head = el("div", { "class": "modal-head" }), h = el("h3", { id: "iv-title" }, c.invoice_no || "New invoice");
    if (c.invoice_type) h.appendChild(el("span", { "class": "schip synced" }, c.invoice_type));
    if (c.id && c.status) h.appendChild(el("span", { "class": "schip" + (c.status === "Void" ? " discarded" : "") }, c.status));
    head.appendChild(h);
    var x = btn("Close", "btn modal-x", requestClose); x.setAttribute("aria-label", "Close"); x.textContent = "×"; head.appendChild(x);
    modal.appendChild(head);
    var body = el("div", { "class": "m-body m-body--card" });
    if (locked) body.appendChild(el("p", { "class": "iv-note", role: "note" }, "This invoice is " + String(c.status).toLowerCase() +
      ": only its status and notes can change. Set it back to Draft to edit it."));
    GROUPS.forEach(function (g) {
      var bx = box(g[0]), grid = el("div", { "class": "iv-grid" });
      g[1].forEach(function (f) { grid.appendChild(fieldEl(c, f, errors, draft, form, locked)); });
      bx.appendChild(grid);
      if (g[0] === "Amounts" && c.tax_notice) bx.appendChild(el("p", { "class": "iv-note" }, c.tax_notice + " (information only: the tax amount is typed)."));
      body.appendChild(bx);
      if (g[0] === "Customer and job") body.appendChild(linesBox(errors, locked));
      if (g[0] === "Amounts") { st.totalsEl = el("div", { "class": "iv-totals", "aria-live": "polite" }); bx.appendChild(st.totalsEl); }
    });
    if (c.id && c.inquiry_id) body.appendChild(paymentsBox(c));
    st.msg = el("p", { "class": "iv-msg", role: "status" }); body.appendChild(st.msg);
    var parts = [], by1 = has(c.created_by) ? " by " + c.created_by : "";
    if (c.date_created || by1) parts.push("Created" + (c.date_created ? " " + stamp(c.date_created) : "") + by1 + ".");
    if (c.date_modified) parts.push("Last changed " + stamp(c.date_modified) + ".");
    if (parts.length) body.appendChild(el("p", { "class": "iv-audit" }, parts.join(" ")));
    modal.appendChild(body);
    var foot = el("div", { "class": "m-foot" });
    if (c.id && !locked) foot.appendChild(btn("Delete", "btn ghost iv-danger", function () { askDelete(c); }));
    if (c.id) foot.appendChild(btn("PDF", "btn ghost", function () { makePdf(c); }));
    if (c.id && c.invoice_type === "Deposit") {
      foot.appendChild(btn("Make final invoice", "btn ghost", function () { fromDeposit(c, false); }));
      foot.appendChild(btn("Make card invoice", "btn ghost", function () { fromDeposit(c, true); }));
    }
    foot.appendChild(btn("Cancel", "btn ghost", requestClose));
    foot.appendChild(btn("Save", "btn", function () { save(c); }));
    modal.appendChild(foot);
    modal.setAttribute("aria-labelledby", "iv-title");
    st.form = form;
    showTypeFields();
    updateTotals();
    if (!draft) st.initial = snapshot();        // after a failed save the card still differs from what Access holds
    var first = modal.querySelector(".m-body input:not([disabled]), .m-body select:not([disabled]), .m-body textarea:not([disabled])");
    (first || focusables()[0] || modal).focus();
  }
  function fieldEl(c, f, errs, draft, form, locked) {
    var key = f[0], kind = f[2] || "text", id = "iv-f-" + key, wrap = el("div", { "class": "iv-field" + (kind === "area" ? " wide" : "") });
    var start = kind === "date" ? day(c[key]) : sval(c[key]), val = draft && draft[key] != null ? draft[key] : start, input;
    if (!c.id) start = "";                       // a new invoice (or a prefilled draft) sends every value it has
    wrap.appendChild(el("label", { "for": id }, f[1]));
    if (LISTS[kind]) { input = el("select", { id: id, "class": "ctl" }); optionsFor(input, kind, val, c[ENRICHED[key]]); }
    else if (kind === "type") { input = el("select", { id: id, "class": "ctl" }); choices(input, TYPES, val); }
    else if (kind === "status") {
      var now = c.id ? (c.status || "Draft") : "Draft";
      input = el("select", { id: id, "class": "ctl" }); choices(input, [now].concat(c.id ? NEXT[now] || [] : ["Issued"]), val);
    }
    else if (kind === "area") { input = el("textarea", { id: id, "class": "ctl", rows: "3" }); input.value = val; }
    else {
      input = el("input", { id: id, "class": "ctl", type: kind === "date" ? "date" : kind === "money" ? "number" : "text" });
      if (kind === "money") input.setAttribute("step", "any");
      input.value = val;
    }
    input.dataset.start = start; input.dataset.kind = kind;
    if (f[3]) wrap.dataset.only = f[3];
    if (locked && key !== "status" && key !== "notes") input.disabled = true;
    form[key] = input;
    input.addEventListener("input", function () { if (key === "invoice_type") showTypeFields(); updateTotals(); });
    input.addEventListener("change", function () { if (key === "invoice_type") showTypeFields(); updateTotals(); });
    var errBox = el("div", { "class": "iv-err", id: "iv-e-" + key, role: "alert" }, errs && errs[key] ? errs[key] : "");
    if (kind === "number" && !locked) {
      var row = el("div", { "class": "iv-inline" }); row.appendChild(input);
      row.appendChild(btn("Suggest number", "btn sm ghost", function () { nextNumber(form, errBox); }));
      wrap.appendChild(row);
    } else wrap.appendChild(input);
    if (errs && errs[key]) input.setAttribute("aria-invalid", "true");
    input.setAttribute("aria-describedby", errBox.id);
    wrap.appendChild(errBox);
    return wrap;
  }
  function showTypeFields() {                   // previous payments on final and card invoices; the card fee on card invoices only
    if (!st.form) return;
    var t = st.form.invoice_type.value;
    Array.prototype.forEach.call($("iv-modal").querySelectorAll("[data-only]"), function (w) {
      w.hidden = w.dataset.only === "card" ? t !== "Credit Card" : t === "Deposit";
    });
  }
  function nextNumber(form, errBox) {
    errBox.textContent = "";
    function go() {
      api("GET", API + "/next-number").then(function (r) {
        if (r.invoice_no) form.invoice_no.value = r.invoice_no;
        else errBox.textContent = "No number to suggest (no plain number yet, or the suggestion is switched off). Type the number.";
      }).catch(function (e) { errBox.textContent = errText(e, "Could not suggest a number."); });
    }
    if (form.invoice_no.value.trim()) dialog("Replace the number?", "This invoice already has a number. Replace it with the suggested one?", [["Replace", go], ["Keep it", null]]);
    else go();
  }

  /* ---------- lines and live totals ---------- */
  function linesBox(errs, locked) {
    var b = box("Lines"), wrap = el("div", { "class": "iv-lines-wrap" }), table = el("table", { "class": "dsheet iv-lines" });
    var thead = el("thead", {}), hr = el("tr", {});
    ["#", "Qty", "Description", "Unit price", "Amount", "Notes", ""].forEach(function (t) { hr.appendChild(el("th", {}, t)); });
    thead.appendChild(hr); table.appendChild(thead);
    st.linesBody = el("tbody", {}); table.appendChild(st.linesBody);
    wrap.appendChild(table); b.appendChild(wrap);
    b.appendChild(el("p", { "class": "iv-lbl" }, "A line with a price and no quantity is a lump sum."));
    if (!locked) b.appendChild(btn("Add line", "btn sm", addLine));
    st.lineErrs = errs || null; st.ro = locked;
    renderLines();
    return b;
  }
  function renderLines() {
    st.lines.forEach(function (ln) { if (ln.ctl) ln.cur = collectLine(ln); });
    var body = st.linesBody;
    body.textContent = "";
    if (!st.lines.length) {
      var tr = el("tr", {}); tr.appendChild(el("td", { colspan: "7", "class": "iv-lbl" }, "No lines yet.")); body.appendChild(tr);
    }
    st.lines.forEach(function (ln, i) { body.appendChild(lineRow(ln, i)); });
    updateTotals();
  }
  function cellInput(type, val, label) { var n = el("input", { type: type, "class": "ctl", "aria-label": label }); n.value = val; return n; }
  function lineRow(ln, i) {
    var tr = el("tr", {}), c = ln.cur, ctl = ln.ctl = {}, errs = st.lineErrs || {}, n = i + 1;
    function cell(node, key, cls) {
      var td = el("td", cls ? { "class": cls } : {}), msg = errs["lines." + i + "." + key];
      td.appendChild(node);
      if (msg) { node.setAttribute("aria-invalid", "true"); td.appendChild(el("div", { "class": "iv-err", role: "alert" }, msg)); }
      tr.appendChild(td);
    }
    tr.appendChild(el("td", { "class": "rs" }, String(n)));
    ctl.qty = cellInput("number", c.qty, "Quantity, line " + n); ctl.qty.setAttribute("step", "any"); cell(ctl.qty, "qty", "iv-num");
    ctl.description = el("textarea", { "class": "ctl", rows: "2", "aria-label": "Description, line " + n }); ctl.description.value = c.description;
    cell(ctl.description, "description");
    ctl.unit_price = cellInput("number", c.unit_price, "Unit price, line " + n); ctl.unit_price.setAttribute("step", "any");
    cell(ctl.unit_price, "unit_price", "iv-num");
    ln.ext = el("td", { "class": "iv-num" }); tr.appendChild(ln.ext);
    ctl.notes = cellInput("text", c.notes, "Notes, line " + n); cell(ctl.notes, "notes");
    var acts = el("td", { "class": "iv-lineacts" });
    if (!st.ro) {
      var up = btn("Up", "btn sm ghost", function () { move(i, -1); }), down = btn("Down", "btn sm ghost", function () { move(i, 1); });
      up.setAttribute("aria-label", "Move line " + n + " up"); down.setAttribute("aria-label", "Move line " + n + " down");
      up.disabled = i === 0; down.disabled = i === st.lines.length - 1;
      var rm = btn("Remove", "btn sm ghost", function () { removeLine(i); }); rm.setAttribute("aria-label", "Remove line " + n);
      acts.appendChild(up); acts.appendChild(down); acts.appendChild(rm);
    }
    tr.appendChild(acts);
    [ctl.qty, ctl.unit_price].forEach(function (inp) { inp.addEventListener("input", function () { updateExt(ln); updateTotals(); }); });
    if (st.ro) Object.keys(ctl).forEach(function (k) { ctl[k].disabled = true; });
    updateExt(ln);
    return tr;
  }
  function updateExt(ln) { var a = M.lineAmount(ln.ctl.qty.value, ln.ctl.unit_price.value); ln.ext.textContent = a == null ? "" : M.format(a); }
  function updateTotals() {
    if (!st.form || !st.totalsEl) return;
    var v = collect(st.form), t = M.totals(v.invoice_type, v, st.lines.map(function (ln) { return ln.ctl ? collectLine(ln) : ln.cur; }));
    var rows = v.invoice_type === "Deposit"
      ? [["Project subtotal", t.subtotal], ["Freight", "TBD"], ["Sales tax", "TBD"], ["Total due (50% deposit)", t.total_due]]
      : [["Project subtotal", t.subtotal], ["Freight billed", t.freight_billed], ["Total before tax", t.before_tax], ["Sales tax", t.tax_amount],
         ["Total after tax", t.after_tax], ["Less previous payments", -t.previous_payments]]
        .concat(v.invoice_type === "Credit Card" ? [["Card charge", t.cc_charge]] : []).concat([["Total due", t.total_due]]);
    st.totalsEl.textContent = "";
    rows.forEach(function (r, i) {
      var line = el("div", { "class": "iv-trow" + (i === rows.length - 1 ? " iv-tdue" : "") });
      line.appendChild(el("span", {}, r[0])); line.appendChild(el("span", {}, typeof r[1] === "number" ? M.format(r[1]) : r[1]));
      st.totalsEl.appendChild(line);
    });
  }
  function move(i, d) {
    var j = i + d, t;
    if (j < 0 || j >= st.lines.length) return;
    st.lines.forEach(function (ln) { if (ln.ctl) ln.cur = collectLine(ln); });
    t = st.lines[i]; st.lines[i] = st.lines[j]; st.lines[j] = t;
    st.lineErrs = null; renderLines();
  }
  function removeLine(i) { if (st.busy) return; if (st.lines[i].id) st.removed.push(st.lines[i].id); st.lines.splice(i, 1); st.lineErrs = null; renderLines(); }
  function addLine() {
    var blank = { qty: "", description: "", unit_price: "", notes: "" };
    st.lines.push({ id: null, pos: -1, start: blank, cur: JSON.parse(JSON.stringify(blank)), ctl: null });
    renderLines();
    st.lines[st.lines.length - 1].ctl.qty.focus();
  }

  /* ---------- payments (no card or bank details: date, amount, reference only) ---------- */
  function paymentsBox(c) {
    var b = box("Payments for this job"), msg = el("p", { "class": "iv-err", role: "status" }), list = el("ul", { "class": "iv-pays" });
    var bal = el("p", { "class": "iv-balance", "aria-live": "polite" });
    var date = cellInput("date", today(), "Payment date"), amount = cellInput("number", "", "Payment amount"), ref = cellInput("text", "", "Payment reference");
    amount.setAttribute("step", "any"); ref.setAttribute("placeholder", "Reference (check no., note)");
    var mine = el("input", { type: "checkbox", id: "iv-pay-mine" }); mine.checked = true;
    var add = btn("Record payment", "btn sm", function () {
      if (st.busy) return;
      var values = { inquiry_id: c.inquiry_id, pay_date: date.value, amount: amount.value.trim() === "" ? null : Number(amount.value), reference: ref.value };
      if (mine.checked) values.invoice_id = c.id;
      st.busy = true; add.disabled = true; msg.textContent = "";
      api("POST", API + "/payments", { values: values }).then(function (r) { amount.value = ""; ref.value = ""; render(r); load().catch(function () {}); })
        .catch(function (e) { msg.textContent = errText(e, "The payment was not recorded."); })
        .then(function () { st.busy = false; add.disabled = false; });
    });
    function render(r) {
      list.textContent = "";
      if (!(r.items || []).length) list.appendChild(el("li", { "class": "iv-lbl" }, "No payments recorded for this job."));
      (r.items || []).forEach(function (p) {
        var li = el("li", {});
        li.appendChild(el("span", {}, day(p.pay_date) + "  " + money(p.amount) + (p.reference ? "  " + p.reference : "") + (p.invoice_id === c.id ? "  (this invoice)" : "")));
        var del = btn("Delete", "btn sm ghost", function () {
          dialog("Delete this payment?", day(p.pay_date) + " " + money(p.amount) + ". This cannot be undone.", [["Cancel", null], ["Delete", function () {
            if (st.busy) return;
            st.busy = true; del.disabled = true;
            api("DELETE", API + "/payments/" + p.id).then(function (x) { render(x); load().catch(function () {}); })
              .catch(function (e) { msg.textContent = errText(e, "The payment was not deleted."); })
              .then(function () { st.busy = false; del.disabled = false; });
          }]]);
        });
        del.setAttribute("aria-label", "Delete payment of " + money(p.amount) + " on " + day(p.pay_date));
        li.appendChild(del); list.appendChild(li);
      });
      var x = r.balance || {};
      bal.textContent = "Job billed " + M.format(Math.round((x.invoiced || 0) * 100)) + ", received " + M.format(Math.round((x.received || 0) * 100)) +
        ", outstanding " + M.format(Math.round((x.outstanding || 0) * 100)) + ".";
    }
    var row = el("div", { "class": "iv-payrow" });
    [date, amount, ref].forEach(function (n) { row.appendChild(n); });
    var lab = el("label", { "for": "iv-pay-mine", "class": "iv-check" }); lab.appendChild(mine); lab.appendChild(document.createTextNode(" for this invoice"));
    row.appendChild(lab); row.appendChild(add);
    b.appendChild(list); b.appendChild(bal); b.appendChild(row); b.appendChild(msg);
    api("GET", API + "/jobs/" + c.inquiry_id + "/payments").then(render).catch(function (e) { msg.textContent = errText(e, "Could not load the payments."); });
    return b;
  }

  /* ---------- saving ---------- */
  function typed(kind, raw) { raw = String(raw).trim(); if (raw === "") return null; return LISTS[kind] || kind === "money" ? Number(raw) : raw; }
  function headPayload(c) {
    var values = {}, n = 0;
    Object.keys(st.form).forEach(function (k) {
      var inp = st.form[k], v = inp.value, was = inp.dataset.start;  // the field's own starting value, so an untouched field is never sent
      if (c.id ? v !== was : String(v).trim() !== "") { values[k] = typed(inp.dataset.kind, v); n += 1; }
    });
    return n ? values : null;
  }
  function typedLine(k, raw) { raw = String(raw).trim(); if (raw === "") return null; return LINE_NUM[k] ? Number(raw) : raw; }
  function linesPayload() {
    var out = [], changed = st.removed.length > 0;
    st.lines.forEach(function (ln, i) {
      var v = collectLine(ln), item = {};
      if (ln.id) {
        item.id = ln.id;
        LINE_KEYS.forEach(function (k) { if (v[k] !== ln.start[k]) { item[k] = typedLine(k, v[k]); changed = true; } });
        if (ln.pos !== i) changed = true;
      } else {
        LINE_KEYS.forEach(function (k) { if (String(v[k]).trim() !== "") item[k] = typedLine(k, v[k]); });
        changed = true;
      }
      out.push(item);
    });
    return changed ? out : null;
  }
  function setBusy(on) {      // one request at a time: a second click must not start a second save
    st.busy = on;
    var m = $("iv-modal");
    if (m) Array.prototype.forEach.call(m.querySelectorAll(".m-foot button, .iv-lines button"), function (b) {
      if (on) { b.dataset.was = b.disabled ? "1" : "0"; b.disabled = true; }
      else if (b.dataset.was) { b.disabled = b.dataset.was === "1"; delete b.dataset.was; }
    });
  }
  function save(c) {
    if (st.busy) return;
    var head = headPayload(c), lp = linesPayload(), draft = collect(st.form);
    if (c.id && !head && !lp) { st.msg.textContent = "Nothing to save."; return; }
    st.msg.textContent = "Saving...";
    setBusy(true);
    // lines not sent and not in `removed` are kept as they are, so an unchanged line set is simply not sent
    var req = c.id ? api("PUT", API + "/" + c.id, { values: head || {}, lines: lp || [], removed: st.removed.slice(), expected_modified: c.date_modified })
                   : api("POST", API, { values: head || {}, lines: lp || [] });
    req.then(function (r) {
      renderCard(r, null, null);
      st.msg.textContent = "Saved.";
      load().catch(function () {});
    }).catch(function (e) {
      var d = (e && e.body && e.body.detail) || {};
      if (e.status === 409 && d.code === "duplicate_invoice_number") {
        var m = d.matches || [];
        dialog("This number is already used", m.map(function (x) { return (x.invoice_no || "") + " (invoice " + x.id + ")"; }).concat(["Pick another number."]), [["OK", null]]);
      } else if (e.status === 409 && d.code === "conflict") {
        dialog("Changed by someone else", d.message || "This invoice was changed. Reload it and try again.", [["Reload", function () { openCard(c.id); }]]);
      } else if (e.status === 422 && d.fields) {
        renderCard(c, d.fields, draft);
        st.msg.textContent = "Fix the highlighted fields.";
      } else {
        dialog("Not saved", errText(e), [["OK", null]]);
      }
    }).then(function () { setBusy(false); });
  }
  function askDelete(c) {
    api("GET", API + "/" + c.id + "/references").then(function (r) {
      var refs = r.refs || [];
      if (refs.length) {
        dialog("Cannot delete", ["This invoice has:"].concat(refs.map(function (x) { return x.where; })).concat(["Void it instead."]), [["OK", null]]);
      } else {
        dialog("Delete permanently?", "Delete invoice " + (c.invoice_no || "") + " and its lines permanently? This cannot be undone.", [["Cancel", null], ["Delete", function () {
          if (st.busy) return;
          setBusy(true);
          api("DELETE", API + "/" + c.id).then(function () { st.form = null; closeCard(); load().catch(function () {}); })
            .catch(function (e) { dialog("Not deleted", errText(e), [["OK", null]]); }).then(function () { setBusy(false); });
        }]]);
      }
    }).catch(function (e) { dialog("Could not check", errText(e), [["OK", null]]); });
  }
  function makePdf(c) {
    if (dirty()) { dialog("Save first", "Save your changes before making the PDF.", [["OK", null]]); return; }
    var w = window.open("", "_blank");  // opened now, while the click still counts, so a popup blocker lets it through
    st.msg.textContent = "Making the PDF...";
    fetch(API + "/" + c.id + "/pdf", { method: "POST", credentials: "same-origin" }).then(function (r) {
      if (!r.ok) return r.json().then(function (j) { throw { status: r.status, body: j }; }, function () { throw { status: r.status, body: null }; });
      var savedTo = r.headers.get("X-Saved-To"), bad = r.headers.get("X-Save-Error");
      return r.blob().then(function (b) {
        var url = URL.createObjectURL(b);
        if (w) w.location = url; else window.open(url, "_blank");
        st.msg.textContent = savedTo ? "PDF saved to " + decodeURIComponent(savedTo) + "."
          : "The PDF opened but was not saved to the invoice folder: " + decodeURIComponent(bad || "unknown error") + ".";
      });
    }).catch(function (e) {
      if (w) w.close();
      st.msg.textContent = "";
      dialog("No PDF", errText(e, "Could not make the PDF."), [["OK", null]]);
    });
  }
  function fromDeposit(c, card) {
    if (dirty()) { dialog("Save first", "Save your changes before making the next invoice.", [["OK", null]]); return; }
    api("GET", API + "/drafts/final?from_id=" + c.id + (card ? "&card=true" : "")).then(function (d) { openCard(null, null, d); })
      .catch(function (e) { dialog("Could not start the invoice", errText(e), [["OK", null]]); });
  }
  function depositFromJob() {
    var d = $("iv-dialog"), sel = el("select", { "class": "ctl", "aria-label": "Job" });
    d.textContent = "";
    d.appendChild(el("h3", {}, "Deposit invoice from a job"));
    d.appendChild(el("p", {}, "Pick the job. The card opens with its customer, the project name and the next number; add the lines and save."));
    optionsFor(sel, "jobs", "", "");
    d.appendChild(sel);
    var row = el("div", { "class": "iv-dlg-row" });
    row.appendChild(btn("Cancel", "btn", function () { d.close(); }));
    var go = btn("Open", "btn", function () {
      if (!sel.value) return;
      go.disabled = true;
      api("GET", API + "/drafts/deposit?inquiry_id=" + encodeURIComponent(sel.value)).then(function (x) { d.close(); openCard(null, $("iv-deposit"), x); })
        .catch(function (e) { d.close(); dialog("Could not start the invoice", errText(e), [["OK", null]]); })
        .then(function () { go.disabled = false; });
    });
    row.appendChild(go); d.appendChild(row); d.showModal(); sel.focus();
  }

  /* ---------- wiring ---------- */
  (function () {
    var bg = $("iv-modal-bg"), modal = $("iv-modal");
    modal.setAttribute("role", "dialog"); modal.setAttribute("aria-modal", "true"); modal.setAttribute("aria-labelledby", "iv-title");
    bg.addEventListener("click", function (e) { if (e.target === bg) requestClose(); });
    document.addEventListener("keydown", function (e) {
      if (!cardOpen() || $("iv-dialog").open) return;
      if (e.key === "Escape") { e.preventDefault(); requestClose(); return; }
      if (e.key !== "Tab") return;
      var f = focusables(); if (!f.length) return;
      var inside = modal.contains(document.activeElement);
      if (e.shiftKey && (!inside || document.activeElement === f[0])) { e.preventDefault(); f[f.length - 1].focus(); }
      else if (!e.shiftKey && (!inside || document.activeElement === f[f.length - 1])) { e.preventDefault(); f[0].focus(); }
    });
  })();
  $("iv-search").addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(reload, 250); });
  function syncFields() {
    var n = Object.keys(FIELD_IDS).filter(function (k) { return $(FIELD_IDS[k]).value.trim() !== ""; }).length;
    $("iv-fields-toggle").textContent = n ? "Search by field (" + n + ")" : "Search by field";
    $("iv-f-clear").disabled = !n;
  }
  function setFieldsOpen(open) {
    $("iv-fields").hidden = !open; $("iv-fields-toggle").setAttribute("aria-expanded", open ? "true" : "false");
    try { localStorage.setItem("hubInvoiceFields", open ? "1" : "0"); } catch (e) { /* private mode */ }
    if (window.queueSticky) window.queueSticky();
  }
  Object.keys(FIELD_IDS).forEach(function (k) {
    $(FIELD_IDS[k]).addEventListener("input", function () { syncFields(); clearTimeout(timer); timer = setTimeout(reload, 250); });
  });
  $("iv-f-clear").addEventListener("click", function () {
    Object.keys(FIELD_IDS).forEach(function (k) { $(FIELD_IDS[k]).value = ""; });
    clearTimeout(timer); syncFields(); reload(); $(FIELD_IDS.number).focus();
  });
  $("iv-fields-toggle").addEventListener("click", function () { setFieldsOpen($("iv-fields").hidden); });
  var savedFields = "1";
  try { savedFields = localStorage.getItem("hubInvoiceFields") || "1"; } catch (e) { /* private mode */ }
  setFieldsOpen(savedFields !== "0"); syncFields();
  ["iv-status", "iv-from", "iv-to"].forEach(function (id) { $(id).addEventListener("change", reload); });
  $("iv-prev").addEventListener("click", function () { st.page -= 1; load(); });
  $("iv-next").addEventListener("click", function () { st.page += 1; load(); });
  $("iv-add").addEventListener("click", function () { openCard(null, $("iv-add")); });
  $("iv-deposit").addEventListener("click", depositFromJob);
  Array.prototype.forEach.call(document.querySelectorAll("#detail-invoices th[data-sort]"), function (th) {
    th.addEventListener("click", function () {
      var k = th.getAttribute("data-sort"); st.desc = st.sort === k ? !st.desc : k === "date"; st.sort = k; st.page = 1; markSort(); load();
    });
  });
  if (window.exportWire) {
    window.exportWire("iv-export", function (fmt) { return API + "/export?format=" + encodeURIComponent(fmt) + "&" + filters().toString(); });
  }
  markSort();
  function show() {
    if (st.loaded) { reload(); return; }
    st.loaded = true;
    loadLookups().then(load).catch(function (e) {
      st.loaded = false; $("iv-empty").hidden = false; $("iv-empty").textContent = "Could not load invoices: " + errText(e, "the Hub did not answer.");
    });
  }
  window.addEventListener("hashchange", function () { if (location.hash === "#invoices") show(); });
  if (location.hash === "#invoices") show();
})();
/* end invoice module */
```

- [ ] **Step 5: The page markup**

In `access-hub/templates/dashboard.html` (the end of the Purchasing section), find:

```
        <button class="btn sm ghost" id="pu-next" type="button" disabled>Next</button></div></div>
    </div>
  </section>
```

replace with:

```
        <button class="btn sm ghost" id="pu-next" type="button" disabled>Next</button></div></div>
    </div>
  </section>

  <section class="hub-detail" data-anchor="invoices" id="detail-invoices" hidden>
    <div class="toolbar sticky-tools">
      <input id="iv-search" type="search" placeholder="Search number, customer, job, notes" autocomplete="off" class="ctl" style="min-width:240px;">
      <select id="iv-status" class="ctl" aria-label="Status"><option value="">All statuses</option><option value="Draft">Draft</option><option value="Issued">Issued</option><option value="Paid">Paid</option><option value="Void">Void</option></select>
      <label class="iv-date">From <input id="iv-from" type="date" class="ctl"></label>
      <label class="iv-date">To <input id="iv-to" type="date" class="ctl"></label>
      <button id="iv-fields-toggle" type="button" class="btn ghost" aria-expanded="true" aria-controls="iv-fields">Search by field</button>
      <button id="iv-deposit" type="button" class="btn ghost">Deposit from job</button>
      <button id="iv-add" type="button" class="btn">New invoice</button>
      <button id="iv-export" type="button" class="btn" title="Download this list as CSV, Excel or PDF">Export &#9662;</button>
      <div class="iv-fields" id="iv-fields" role="group" aria-label="Search by field">
        <input id="iv-f-number" type="text" class="ctl" placeholder="Invoice no." aria-label="Search by invoice number" autocomplete="off">
        <input id="iv-f-customer" type="text" class="ctl" placeholder="Customer" aria-label="Search by customer" autocomplete="off">
        <input id="iv-f-job" type="text" class="ctl" placeholder="Job / project" aria-label="Search by job or project number" autocomplete="off">
        <input id="iv-f-notes" type="text" class="ctl" placeholder="Notes" aria-label="Search by notes" autocomplete="off">
        <button id="iv-f-clear" type="button" class="btn ghost" title="Clear the field searches" disabled>Clear</button>
      </div>
    </div>
    <div id="iv-notice" class="note" role="status" hidden></div>
    <div id="iv-chips" class="iv-chips" aria-label="Invoices by type"></div>
    <div class="panel">
      <div class="dsheet-wrap"><table class="dsheet">
        <thead><tr><th class="rs">#</th><th data-sort="date">Date</th><th data-sort="type">Type</th><th data-sort="number">Number</th>
          <th data-sort="customer">Customer</th><th data-sort="job">Job</th><th data-sort="status">Status</th>
          <th data-sort="total" class="iv-num">Total due</th><th data-sort="balance" class="iv-num">Job balance</th></tr></thead>
        <tbody id="iv-rows"></tbody></table></div>
      <div class="empty" id="iv-empty" hidden>No invoices match these filters.</div>
      <div class="iv-pager"><span id="iv-count">Showing 0 of 0</span>
        <div><button class="btn sm ghost" id="iv-prev" type="button" disabled>Previous</button>
        <button class="btn sm ghost" id="iv-next" type="button" disabled>Next</button></div></div>
    </div>
  </section>
```

In `access-hub/templates/dashboard.html` (the Purchasing card, outside the page sections), find:

```
    <dialog id="pu-dialog"></dialog>
```

replace with:

```
    <dialog id="pu-dialog"></dialog>
<!-- invoice card (built by invoices.js; outside the page sections so it centres on the viewport) -->
<div class="modal-bg" id="iv-modal-bg"><div class="modal" id="iv-modal" role="dialog" aria-modal="true" aria-labelledby="iv-title" tabindex="-1"></div></div>
    <dialog id="iv-dialog"></dialog>
```

In `access-hub/templates/dashboard.html` (`HASH_TO_SECTION`), find:

```
contacts: "contacts", parts: "parts", purchasing: "purchasing"
  };
```

replace with:

```
contacts: "contacts", parts: "parts", purchasing: "purchasing",
    invoices: "invoices"
  };
```

In `access-hub/templates/dashboard.html` (`PAGE_META`), find:

```
    purchasing:    ["Purchasing", "Purchase orders, quote requests and vendor documents"],
```

replace with:

```
    purchasing:    ["Purchasing", "Purchase orders, quote requests and vendor documents"],
    invoices:      ["Invoices", "Deposit, final and credit card invoices, payments and job balances"],
```

In `access-hub/templates/dashboard.html` (script tags at the end), find:

```
  <script src="/static/purchasing.js?v={{ hub_css_v }}" defer></script>
```

replace with:

```
  <script src="/static/purchasing.js?v={{ hub_css_v }}" defer></script>
  <script src="/static/invoice_math.js?v={{ hub_css_v }}" defer></script>
  <script src="/static/invoices.js?v={{ hub_css_v }}" defer></script>
```

- [ ] **Step 6: Nav entry after Purchasing**

In `access-hub/templates/_hubnav.html`, find:

```
     ('purchasing',    '/dashboard#purchasing',      'Purchasing'),
```

replace with:

```
     ('purchasing',    '/dashboard#purchasing',      'Purchasing'),
     ('invoices',      '/dashboard#invoices',        'Invoices'),
```

In `access-hub/templates/_hubnav.html` (the `_icons` map; the text before this is the end of the `'purchasing'` icon line), find:

```
<circle cx="9.5" cy="19" r="1.5"/><circle cx="17" cy="19" r="1.5"/></svg>',
```

replace with:

```
<circle cx="9.5" cy="19" r="1.5"/><circle cx="17" cy="19" r="1.5"/></svg>',
  'invoices':      '<svg viewBox="0 0 24 24"><path d="M6 2.5h12v19l-3-2-3 2-3-2-3 2z"/><path d="M9 7.5h6M9 11h6M9 14.5h3.5"/></svg>',
```

- [ ] **Step 7: Styles**

Append to the end of `access-hub/static/hub.css` (after the Purchasing `@media` block):

```css
/* ── Invoice page ───────────────────────────────────────────────────────── */
#detail-invoices .iv-chips { display:flex; flex-wrap:wrap; gap:var(--sp-2); margin:0 0 var(--sp-3); }
#detail-invoices .iv-chip {
  border:1px solid var(--border-strong); background:var(--card); color:var(--text); border-radius:999px;
  padding:4px 12px; font-size:12.5px; cursor:pointer;
}
#detail-invoices .iv-chip:hover { background:var(--sunken); }
#detail-invoices .iv-chip.active { background:var(--brand); border-color:var(--brand); color:#fff; }
#detail-invoices tbody tr[data-id] { cursor:pointer; }
#detail-invoices tbody tr:focus-visible { outline:2px solid var(--brand); outline-offset:-2px; }
#detail-invoices .iv-muted td { color:var(--muted); text-decoration:line-through; }
#detail-invoices .iv-date { display:inline-flex; align-items:center; gap:6px; font-size:12.5px; color:var(--muted); }
#detail-invoices #iv-fields { flex:1 1 100%; display:grid; grid-template-columns:repeat(auto-fit, minmax(150px, 1fr)); gap:var(--sp-3); align-items:center; }
#detail-invoices #iv-fields[hidden] { display:none; }
#detail-invoices #iv-fields .ctl { width:100%; box-sizing:border-box; }
#detail-invoices #iv-fields input::placeholder { color:var(--muted); opacity:1; }
#iv-fields-toggle[aria-expanded="true"] { color:var(--text); border-color:var(--faint); background:var(--sunken); }
.iv-num { text-align:right; font-variant-numeric:tabular-nums; }
.iv-pager { display:flex; justify-content:space-between; align-items:center; gap:var(--sp-3); padding:var(--sp-3) var(--sp-4); font-size:12.5px; color:var(--muted); }
.iv-pager > div { display:flex; gap:var(--sp-2); }
.iv-loading { padding:var(--sp-5); margin:0; }
.iv-lbl { font-size:12px; color:var(--muted); }
#iv-modal { max-width:1180px; }
#iv-modal .iv-box { border:1px solid var(--border); border-radius:10px; padding:var(--sp-3) var(--sp-4); margin-bottom:var(--sp-3); }
#iv-modal .iv-box h4 { margin:0 0 var(--sp-2); font-size:12.5px; letter-spacing:.03em; text-transform:uppercase; color:var(--muted); }
#iv-modal .iv-grid { display:grid; grid-template-columns:repeat(auto-fit, minmax(210px, 1fr)); gap:var(--sp-3); }
#iv-modal .iv-field.wide { grid-column:1 / -1; }
#iv-modal .iv-field[hidden] { display:none; }
#iv-modal .iv-field label { display:block; font-size:12px; color:var(--muted); margin-bottom:2px; }
#iv-modal .iv-field .ctl { width:100%; box-sizing:border-box; }
#iv-modal .iv-inline { display:flex; gap:var(--sp-2); align-items:center; }
#iv-modal .iv-err { color:var(--bad); font-size:12px; min-height:0; }
#iv-modal .iv-note { font-size:12.5px; color:var(--text); background:var(--sunken); border-radius:8px; padding:var(--sp-2) var(--sp-3); margin:0 0 var(--sp-3); }
#iv-modal .iv-msg { font-size:12.5px; color:var(--muted); margin:var(--sp-2) 0 0; overflow-wrap:anywhere; }
#iv-modal .iv-audit { font-size:12px; color:var(--muted); margin:var(--sp-2) 0 0; }
#iv-modal .iv-danger { margin-right:auto; color:var(--bad); }
#iv-modal .iv-lines-wrap { overflow-x:auto; }
#iv-modal .iv-lines { min-width:820px; }
#iv-modal .iv-lines td { vertical-align:top; padding:4px; }
#iv-modal .iv-lines .ctl { width:100%; min-width:64px; box-sizing:border-box; }
#iv-modal .iv-lines textarea.ctl { min-width:280px; resize:vertical; }
#iv-modal .iv-lineacts { white-space:nowrap; }
#iv-modal .iv-totals { margin:var(--sp-3) 0 0 auto; max-width:360px; font-variant-numeric:tabular-nums; }
#iv-modal .iv-trow { display:flex; justify-content:space-between; gap:var(--sp-3); padding:2px 0; font-size:13px; }
#iv-modal .iv-trow.iv-tdue { border-top:1px solid var(--border-strong); margin-top:4px; padding-top:6px; font-weight:650; }
#iv-modal .iv-pays { list-style:none; margin:0; padding:0; }
#iv-modal .iv-pays li { display:flex; justify-content:space-between; align-items:center; gap:var(--sp-2); padding:4px 0; border-top:1px solid var(--border); font-size:13px; }
#iv-modal .iv-balance { font-size:13px; font-weight:600; margin:var(--sp-2) 0; }
#iv-modal .iv-payrow { display:flex; flex-wrap:wrap; gap:var(--sp-2); align-items:center; }
#iv-modal .iv-payrow .ctl { width:auto; min-width:120px; }
#iv-modal .iv-check { display:inline-flex; align-items:center; gap:6px; font-size:12.5px; color:var(--muted); }
#iv-dialog { background:var(--card); color:var(--text); border:1px solid var(--border); border-radius:14px; box-shadow:var(--shadow-lg); padding:16px 24px; width:100%; max-width:min(560px, 92vw); }
#iv-dialog::backdrop { background:rgba(15,23,42,.55); backdrop-filter:blur(2px); }
#iv-dialog h3 { margin:0 0 8px; font-size:1.02rem; font-weight:650; }
#iv-dialog p { margin:0 0 8px; font-size:13px; line-height:1.5; }
#iv-dialog .ctl { width:100%; box-sizing:border-box; }
.iv-dlg-row { display:flex; gap:8px; justify-content:flex-end; margin-top:12px; }
@media (max-width:720px) {
  #detail-invoices .toolbar { flex-direction:column; align-items:stretch; }
  #detail-invoices .toolbar .ctl, #detail-invoices .toolbar #iv-search { width:100%; min-width:0 !important; box-sizing:border-box; }
  #detail-invoices .iv-date { justify-content:space-between; }
  #detail-invoices #iv-fields { grid-template-columns:1fr 1fr; }
  .iv-pager { flex-direction:column; align-items:flex-start; }
  #iv-modal .iv-totals { max-width:none; }
}
```

- [ ] **Step 8: Cache-buster and modal exemption**

The invoice files go before `purchasing.js` so the existing `'"purchasing.js")'` check in `test_purchasing_page.py` still holds.

In `access-hub/main.py`, find:

```
"parts.js", "purchasing.js")
```

replace with:

```
"parts.js", "invoice_math.js", "invoices.js", "purchasing.js")
```

In `access-hub/test_modal_layout.py`, find:

```
if m.group(1) in ("pt-modal-bg", "pu-modal-bg"):  # Parts and Purchasing cards: empty shells, their scripts build m-body/m-foot
```

replace with:

```
if m.group(1) in ("pt-modal-bg", "pu-modal-bg", "iv-modal-bg"):  # Parts, Purchasing, Invoice cards: empty shells, their scripts build m-body/m-foot
```

- [ ] **Step 9: Packaged copies**

Run (from the repo root, PowerShell):

```powershell
$r = "deploy\installer\module-src\resources"
Copy-Item access-hub\templates\dashboard.html "$r\templates\dashboard.html"
Copy-Item access-hub\templates\_hubnav.html "$r\templates\_hubnav.html"
Copy-Item access-hub\static\hub.css "$r\static\hub.css"
Copy-Item access-hub\static\invoices.js "$r\static\invoices.js"
Copy-Item access-hub\static\invoice_math.js "$r\static\invoice_math.js"
```

- [ ] **Step 10: Run the page tests**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe -m pytest test_invoice_page.py test_purchasing_page.py test_parts_page.py test_modal_layout.py test_ui_polish.py test_hubnav_pin_resize.py test_dashboard_template.py test_export_menus_everywhere.py -q -p no:cacheprovider`
Expected: all pass (`11` new). Also check both scripts parse: `node -e "new Function(require('fs').readFileSync('static/invoices.js','utf8'))"` and the same for `static/invoice_math.js` print nothing and exit 0.

- [ ] **Step 11: Scratch launcher**

Create `.claude/dev-hub-invoices.bat`. It copies the scratch back end ONCE into its own folder and runs the tables tool on that copy only:

```bat
@echo off
REM  Isolated Hub for checking the Invoice module. Port 8191. Works on its OWN copy of the scratch back end (copied once into the
REM  scratch folder below and given the invoice tables by the tool, on that copy only; D:\HubDev\e2e\DBMS_be.e2e.accdb itself is never
REM  opened), scratch queue/timesheet/mirror, scratch invoice folder, no email, no sync. Nothing here points at Z: or the live share.
REM  Delete the folder to start again from the scratch file.
set S=C:\Users\darsh\AppData\Local\Temp\claude\43f9ddf27a49cf36\4e9fce36-790d-4ad2-8041-200a5d9eb7d1\scratchpad\invoices
if not exist "%S%" mkdir "%S%"
if not exist "%S%\invoice-docs" mkdir "%S%\invoice-docs"
if not exist "%S%\DBMS_be.inv.accdb" (
  copy "D:\HubDev\e2e\DBMS_be.e2e.accdb" "%S%\DBMS_be.inv.accdb"
  "%~dp0..\.venv\Scripts\python.exe" "%~dp0..\access-hub\tools\add_invoice_tables_to_access.py" --be "%S%\DBMS_be.inv.accdb" --no-backup
)
cd /d "%~dp0..\access-hub"
set HUB_RESOURCES_DIR=
set WEBROOT_DIR=
set ACCESS_DB_PATH=%S%\DBMS_be.inv.accdb
set TS_WRITE_THROUGH=0
set AUTO_SYNC_ENABLED=0
set EMAIL_ENABLED=0
set MIRROR_REFRESH_SECONDS=30
set DASHBOARD_PASSWORD=demo-pass
set QUEUE_DB_PATH=%S%\queue.db
set DB_PATH=%S%\queue.db
set TIMESHEET_DB_PATH=%S%\timesheet.db
set MIRROR_DB_URL=sqlite:///%S%\mirror.db
set PART_IMAGE_BASE_DIR=%S%\part-images
set PART_DOC_BASE_DIR=%S%\part-docs
set PART_DOC_DIR_OVERRIDE=%S%\part-docs
set CONTACT_DOC_BASE_DIR=%S%\contact-docs
set PURCHASE_DOC_DIR_OVERRIDE=%S%\attachments
set VENDOR_DOC_DIR_OVERRIDE=%S%\vendor
set INVOICE_DOC_DIR_OVERRIDE=%S%\invoice-docs
set DNM_DB_PATH=%S%\DnM DB.accdb
set LOG_DIR=%S%\logs
"%~dp0..\.venv\Scripts\python.exe" -m uvicorn main:app --host 127.0.0.1 --port 8191 --workers 1
```

Add to the `configurations` array of `.claude/launch.json` (after the `access-hub-purchasing` entry; mind the comma after the previous entry):

```json
    {
      "name": "access-hub-invoices",
      "runtimeExecutable": "cmd",
      "runtimeArgs": ["/c", ".claude\\dev-hub-invoices.bat"],
      "port": 8191
    }
```

If the scratch folder path in the launcher no longer exists on this PC, replace it with this session's scratch folder (never with a path on `Z:` or under `D:\HubDev`).

- [ ] **Step 12: Browser check on the scratch Hub (never the live ones)**

Start the `access-hub-invoices` preview (port 8191). The sign-in page has a name list and a password box: choose the owner and use the launcher's test password. Open `#invoices` and check, at 1400 px and at 375 px, with no console errors (this flow was run on the scratch copy while writing the plan):
1. The page shows the three type chips with counts, the search box, status, From / To, "Search by field" (open by default, remembered), "Deposit from job", "New invoice" and "Export"; no type dropdown. At 375 px the toolbar stacks and the table scrolls sideways.
2. "Deposit from job": pick a job; the card opens as a new Deposit with the job's customer as Bill to, the job name as Project line 1, Will-Call, mark-up 15, today's date (the number is empty until a plain number exists; type `50714`). Add a line with no quantity and unit price `61692.42`: the live totals show subtotal $61,692.42, Freight TBD, Sales tax TBD, Total due (50% deposit) $30,846.21.
3. Save (double-click it: only one invoice is created; the button is disabled while saving). The card shows the number, Deposit and Draft chips, the footer gains Delete, PDF, "Make final invoice", "Make card invoice", and the Payments box says "Job billed $30,846.21, received $0.00, outstanding $30,846.21."
4. Record a payment of 31034.21 (reference "check 1001", for this invoice): the list shows it and the balance becomes "received $31,034.21, outstanding -$188.00"; the list row's Job balance shows -$188.00.
5. "Make card invoice": a new Credit Card card opens with the deposit's lines, Previous payments 31034.21, Card fee % 3.4, Card fixed fee 0.3, the next number 50715; the live totals end Card charge $1,079.38, Total due $31,737.59 (the workbook's figures). Save; both invoices show a Job balance of $31,737.59.
6. PDF on the card invoice: a tab opens; the card says "PDF saved to ...\invoice-docs\<customer>\<yyyymmdd> - 50715 - <project>.pdf". The PDF has three pages: the invoice (CREDIT CARD CHARGE (3.40% + $0.30) $1,079.38, TOTAL DUE $31,737.59), the ACH form with only customer / project / address / amount / number filled, the card form with the 3.40% + $0.30 line and every card field blank.
7. Set the status to Issued and Save: a notice says only status and notes can change, every other field and the line buttons are disabled, Delete is gone; the status list offers Issued, Draft, Paid, Void only.
8. Delete a draft with a payment: refused ("1 payment recorded against it ... Void it instead"); delete the payment, then Delete works and the row leaves the list.
9. A second invoice saved with an existing number: "This number is already used" (no override).
10. Escape with unsaved changes asks "Discard your changes?"; focus stays in the card. On the real back end before the tool has run, the page shows the "invoice tables are not in the Access database yet" notice and saving answers that message.
Restart the preview after editing a template (templates are read once at start). Stop it afterwards.

No commit (owner rule).

---

### Task 10: Docs, client README, regenerated API reference, full suites

**Files:**
- Create: `deploy/installer/delivery/INVOICE-TABLES-README.md`
- Modify: `docs/operations/CONFIGURATION-REFERENCE.md`, `CHANGELOG.md`, `docs/ROADMAP.md`
- Regenerate: `docs/api/API-REFERENCE.md`

**Interfaces:**
- Consumes: the finished module. Produces: documentation only.

- [ ] **Step 1: Client README for the tables tool**

Create `deploy/installer/delivery/INVOICE-TABLES-README.md` (it goes into the delivery folder next to `add_invoice_tables_to_access.py`, in a folder "Invoice Tables Tool", the same way as the Contact Documents tools):

````markdown
# Invoice tables: one-time step before using the Invoices page

The Hub's **Invoices** page keeps every invoice in your Access database. Access has no invoice tables yet, so they are added once with
the small tool in this folder, `add_invoice_tables_to_access.py`. Until then the Invoices page says the tables are missing and nothing
can be saved there; everything else in the Hub works as before.

## What the tool adds

| Added | What it holds |
|---|---|
| `T_Invoices` | One row per invoice (deposit, final or credit card): job, invoice number and date, bill-to, ship-to, amounts, status |
| `T_InvoiceLines` | The lines of each invoice: quantity, description, unit price, amount |
| `T_InvoicePayments` | Payments received for a job: date, amount, reference. **Never card numbers or bank details.** |
| `T_Directory` row "Invoice Documents" | Where the invoice PDFs are filed: `Z:\Database\Invoice` (change the path in `T_Directory` if you want another folder) |
| `T_Hub_Settings` rows | `invoice_cc_percent` = 3.4, `invoice_cc_fixed` = 0.30 (card fee), `invoice_freight_markup` = 15, `invoice_suggest_number` = on, `invoice_company_header` (the address block printed on invoices; `\n` starts a new line) |

Nothing that already exists is changed. Running the tool a second time changes nothing.

## How to run it

1. Close Access on **every** PC and stop the Hub (the tool refuses to run while anyone has the database open).
2. On the PC where you ran the Database Changes tool (it has Python 3 with `pyodbc` and the Access driver), open a Command Prompt in
   this folder and run, with your real back-end path:

   ```
   python add_invoice_tables_to_access.py --be "Z:\Database\DBMS_be.accdb"
   ```

   If `python` is not found, try `py -3` instead of `python`.
3. The tool first copies the database to `DBMS_be.backup-<date-time>-invoices.accdb` next to it, then lists each table, folder row and
   setting it adds. The last line says `Done: ...`.
4. Start the Hub again. Within a minute the Invoices page works.

## If something goes wrong

* "shows the database is open" / "could not be opened on its own": someone still has Access open, or the Hub is running. Close it and
  run the tool again.
* "Could not finish": nothing is lost. Close everything, copy the backup file back over `DBMS_be.accdb`, and send the message to support.
* Exit code 0 means everything is in place; 1 means it could not run.

## Changing the settings later

Open `T_Hub_Settings` in Access and change the value: for example `invoice_cc_percent` = 3.5 for a 3.5 % card fee, or
`invoice_suggest_number` = off to stop the Hub suggesting the next invoice number. The Hub picks the change up within a minute; invoices
already made keep the rate they were made with.
````

- [ ] **Step 2: Configuration reference**

In `docs/operations/CONFIGURATION-REFERENCE.md`, directly below the `VENDOR_DOC_DIR_OVERRIDE` row add:

```markdown
| `INVOICE_DOC_DIR_OVERRIDE` | blank | — | Where invoice PDFs are filed. Blank = the folder `T_Directory` lists as "Invoice Documents" (added by `add_invoice_tables_to_access.py`, `Z:\Database\Invoice`), as `<customer>\<yyyymmdd> - <invoice no> - <project>.pdf`. Set only for tests and the scratch Hub. The invoice settings themselves (`invoice_cc_percent`, `invoice_cc_fixed`, `invoice_freight_markup`, `invoice_suggest_number`, `invoice_company_header`) live in Access `T_Hub_Settings`, not in the environment. |
```

- [ ] **Step 3: Regenerate the API reference**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe tools\gen_api_reference.py` then `..\.venv\Scripts\python.exe tools\gen_api_reference.py --check`
Expected: `wrote ...API-REFERENCE.md`, then `API reference is up to date.`; the reference now lists the `/api/dashboard/invoices` routes.

- [ ] **Step 4: CHANGELOG**

In `CHANGELOG.md`, under `## [Unreleased]`, directly below the `### Purchasing module (not yet released)` block add:

```markdown
### Invoice module (not yet released)

#### Added
- **Invoices page.** Deposit, final and credit card invoices for a job: list with type chips, search by field, status and date filters and CSV / Excel / PDF export; card with lines typed in the Hub, live totals (deposit = half the subtotal, freight = cost x (1 + mark-up), typed sales tax, card fee = fixed + percent rounded up, less previous payments), the job's payments and balance, "deposit from job" and "final / card from deposit", Draft / Issued / Paid / Void with issued invoices locked, and a printable PDF (with blank ACH and card authorization pages) filed as `<Invoice Documents>\<customer>\<yyyymmdd> - <invoice no> - <project>.pdf`. The invoice number suggestion (highest number + 1) can be switched off. No payment methods, and no card or bank details are ever stored.
- **Database change: new tables.** `T_Invoices`, `T_InvoiceLines`, `T_InvoicePayments`, a `T_Directory` row "Invoice Documents" and invoice settings in `T_Hub_Settings` (card fee 3.4 % + $0.30, freight mark-up 15 %), added once by `add_invoice_tables_to_access.py` (backup first, refuses an open database; see `INVOICE-TABLES-README.md`). New setting `INVOICE_DOC_DIR_OVERRIDE` (tests and scratch only).
```

- [ ] **Step 5: ROADMAP**

In `docs/ROADMAP.md`, row R-38, replace `**Status: Parts v1 and Purchasing v1 are built (not yet released); Invoice remains.**` with `**Status: Parts v1, Purchasing v1 and Invoice v1 are built (not yet released); Invoice needs the tables tool run on the client's back end; tax calculation, payment methods, door-configuration pricing, packing slips and the QuickBooks export are the next phase.**`

- [ ] **Step 6: Full suites, one after another**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider`
Then (from `deploy\installer`): `..\..\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider`
Then (from `Timesheet`): `..\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider`
Expected: all pass; the Hub suite gains 87 tests. Do not run suites in parallel (they share the dev test databases).

- [ ] **Step 7: Report**

Report the file list and the test totals to the owner, and say that the client must run the tables tool (with a backup) before the page works. Do not commit, do not build a module, do not run the tool on `Z:`.

---

## Self-review (spec coverage)

| Spec | Task |
|---|---|
| 1 goal, three invoice types, owner decisions | 1 (`TYPES`, rules), 2, 7, 9 |
| 1 tax fields only, one replaceable `tax_amount` | 1 (`tax_amount`, test that percentages calculate nothing), 6 (label shows the percentages), 9 (typed field) |
| 1 number = highest + 1, one replaceable `suggest_invoice_no`, switch, duplicate refused | 1, 2 (`next_number`, `_check_number`, mirror union), 3 (real table), 7 (409, no override), 9 ("Suggest number") |
| 1 card fee fixed + percent, settings, per-invoice override, printed rate | 1 (`card_fee`, `card_rate`, `settings`), 2 (filled from settings at create), 6 (form prints the rate used), 7 (`/lookups` settings), 9 |
| 1 no payment methods; never card or bank details | 2 (payments: date, amount, reference), 6 (blank lines), 9 (page test greps the script) |
| 2 workbook rules and numbers | 1 (Thomas Door and Cuba City School tests), 3 (exact Currency), 8 (deposit -> final -> card on the route), 9 (Node vs Python) |
| 2 workbook errors not copied | 1 (before / after tax apart; card uses previous payments), 6 (rate printed from the invoice), 6 (no card data) |
| 3 new tables, tool with backup, skip, refuse open file | 2 (tool), 3 (DDL types, backup, re-run, open-file refusal) |
| 3 reused tables (T_Contacts, T_Inquiry, T_Hub_Settings, T_Directory, T_TaxExemptionStatus) | 2 (`LOOKUPS`, `read_settings_rows`), 4, 5, 7 (`tax_notice`) |
| 4 architecture, one transaction with `removed`, lock, keep-newer / grace / tombstone, refresh after purchase_docs | 2, 3 (rollback on real ACE), 4, 7 (conflict cache rule) |
| 4 routes, PDF filing, export, list filters and chips | 5, 6, 7, 8 |
| 4 UI, live totals, deposit-from-job, final-from-deposit, nav after Purchasing, double-click guard | 9 |
| 5 behaviour: status, lock, delete rule, balance, rounding, negative amounts | 1, 2, 7, 9 |
| 6 risks: schema step | 2, 3, 7 (`tables_missing`), 9 (notice), 10 (README) |
| 7 testing | every task; 3 is the scratch-copy integration; 9 step 12 is the browser check |

Type consistency: header keys are `invoice_rules.KEYS` plus `subtotal freight_billed cc_charge total_due` and `id date_created date_modified created_by modified_by`; `with_names` adds `job job_no customer ship_to`; the mirror stores the whole row and adds `balance`; the card adds `lines totals tax_notice locked`. `save_invoice(id, payload, lines, *, expected_modified, removed)` and `create_invoice(payload, lines, *, cfg)` return `(header, lines)`; the routes answer the card. Both backends expose `read_invoice numbers list_lines insert_invoice(values, lines, user) save_invoice(invoice_id, values, deletes, updates, inserts, user) delete_invoice count_payments list_payments read_payment add_payment delete_payment read_settings`. `InvoiceMath.totals` returns the same keys as `invoice_rules.totals`, in cents.
