# Invoice module — design

Date: 2026-11-23. Status: draft for review. Follows the Parts and Purchasing pattern (`2026-11-21-parts-module-design.md`, `2026-11-22-purchasing-module-design.md`). Sources: the client's `Invoice_Temp NEW.xlsx` (sheets Basics, Deposit Inv, Final Inv, Invoice (CC), CC Auth Form), the two job copies (Thomas Door `2026-1126-02`, Cuba City School `2026-0715-04 Rev 2`), and the meeting notes of 2026-11-20 (Gemini). Details of the files: `docs/product/NEXT-MODULES-PARTS-INVOICE-PURCHASING.md`.

## 1. Goal

One Hub screen to create, edit and print **customer invoices** for a job: **deposit invoice, final invoice and credit card invoice**, with balances worked out automatically. Owner rule: **all data comes from Access**; so the invoices live in **new Access tables**, created by a tool the client runs once.

Decisions already made with the owner (2026-11-23):
- **Lines typed in the Hub** (qty, description, unit price). The door-configuration pricing of the workbook (rails, frames, finish multipliers) is NOT in v1; the tables it needs were never sent.
- **Sales tax: fields only in v1.** The invoice carries the state, county and district percentage fields and a **tax amount typed by hand**; the Hub does NOT calculate tax (a calculation and a rate table are the next phase). The typed tax amount flows into the totals. Nothing in the code may assume how tax is worked out, so the next phase only has to replace one function (`invoice_rules.tax_amount`).
- **Invoice number**: the Hub suggests the highest existing number + 1 (plain running numbers); any number can be typed; a duplicate is refused. **The numbering rule is isolated in one replaceable function** (`invoice_rules.suggest_invoice_no`) and the suggestion can be switched off with one setting, so a change of rule asked by the client touches one place.
- **Card fee: a fixed fee plus a variable percentage**, both settings (defaults 3.4% and $0.30) that can be changed in `T_Hub_Settings` and overridden on each card invoice; the printed form always shows the rate actually used.
- **Payment methods: on hold.** No accepted-payment-method choice on the invoice and no method column on payments in v1.

Not in v1: tax calculation and tax rate table, payment methods, door configuration pricing, the Quote sheet, packing slip / crate labels / install cover, QuickBooks export, emailing invoices, card payment processing, storing any card or bank details.

## 2. What the workbook does (the rules to reproduce)

All amounts in dollars; round half-up to cents.

| Item | Rule (workbook cell) |
|---|---|
| Project subtotal | sum of line amounts (`Basics!C11`); a line amount = qty × unit price (`Z = A*Y`) |
| **Deposit invoice** | total due = **half the subtotal** (`Deposit Inv!H28 = H25/2`); freight and sales tax print as "TBD" |
| Freight | freight cost typed; billable = cost × (1 + mark-up), mark-up default **15%** (`C16 = C14*(1+C15)`) |
| Tax (next phase) | the workbook adds state % + county % + district % and multiplies by the taxable amount (`D65`, `D66..D69`); **v1 keeps the percentage fields and a typed tax amount only, no calculation** |
| **Final invoice** | subtotal + freight billable = total before tax; + typed tax amount; − previous payments (deposit received) = **total due** (`Final Inv!H30`) |
| **Credit card invoice** | final invoice + a **card charge line**: billed = `ROUNDUP((amount + fixed) / (1 − pct/100), 2)`, charge = billed − amount (`R8`, `R9`); a fixed fee plus a variable percentage, defaults **3.4%** and **$0.30**, both settings |
| Header | invoice number, date, ship via (default "Will-Call"), freight terms, project name (3 lines), customer PO, job number `CBF-<job>`, bill-to (name, address, city/state/zip, attention, phone, email), ship-to (defaults to bill-to) |
| Footer pages | ACH authorization form (blank, with customer, project, address, amount, invoice number filled in); on a card invoice also the credit card authorization form (blank card fields; amount filled in) |

Meeting decisions that add to this: the invoice screen takes the **bill-to from the contact list**, shipping address, invoice date and invoice number; the **card difference is an extra line item**; the **authorization form is attached to the final invoice by default**; (accepted payment methods: on hold); **shipping cost is calculated**; **sales tax is entered by hand**.

### Workbook errors not copied (see the discovery doc, section 5)
1. "Final Invoice Amount (before tax)" in the workbook includes the tax; the Hub keeps "before tax" and "after tax" apart.
2. The printed card form says 3.50% while the calculation uses 3.4% + $0.30; the Hub prints the same rate it calculates, from one setting.
3. "Days elapsed" and the quote date wiring bugs are dropped; "NUBMER" typos are not reproduced.
4. Card number, expiry and CVV are never stored; the form is a blank printable page only.
5. The Invoice (CC) sheet adds the card charge to the whole project (Cuba City School: 61,692.42 + 1,079.38 = 62,771.80) and forgets the deposit already paid, while the charge itself (Basics R8/R9) is worked on the amount due (30,658.21). The Hub's card invoice is the final invoice plus the card charge on its amount due: 30,658.21 + 1,079.38 = **31,737.59**.

## 3. Data in Access

Nothing for invoices exists today. New tables, created by `tools/add_invoice_tables_to_access.py` (backs the back end up first, skips what exists, refuses to run if Access is open on the file):

| Table | Columns (all bracketed in SQL) |
|---|---|
| `T_Invoices` | `ID` autonumber; `Inquiry_ID` (the job, `T_Inquiry`); `InvoiceType` (Deposit, Final, Credit Card); `Invoice_No` text; `Invoice_Date`; `BillTo_ID` (`T_Contacts`); `ShipTo_ID` (`T_Contacts`, empty = same as bill-to); `Attention`; `ProjectLine1..3`; `Customer_PO`; `ShipVia`; `FreightTerms`; `Subtotal`, `NonTaxable`, `TaxState`, `TaxCounty`, `TaxDistrict` (percent, typed, informational), `TaxAmount` (typed), `FreightCost`, `FreightMarkup`, `FreightBilled`, `PreviousPayments`, `CCPercent`, `CCFixed`, `CCCharge`, `TotalDue` (all stored as calculated at save); `Notes`; `Status` (Draft, Issued, Paid, Void); `DateCreated`, `DateModified`, `CreatedBy`, `ModifiedBy` |
| `T_InvoiceLines` | `ID`; `Invoice_ID`; `Item_No`; `Qty`; `Description`; `Unit_Price`; `Amount`; `Notes` |
| `T_InvoicePayments` | `ID`; `Inquiry_ID`; `Invoice_ID` (optional); `Pay_Date`; `Amount`; `Reference`; audit columns |

Reused: `T_Contacts` (bill-to, ship-to), `T_Inquiry` (jobs, as in Purchasing), `T_Hub_Settings` (the card fee percent and fixed fee, freight mark-up and company header text become settings with the defaults above), `T_Directory` (a new purpose row "Invoice Documents" for filing the PDFs, with an override env var like Purchasing), `T_TaxExemptionStatus` (shown beside the customer: an exempt customer is shown with a notice beside the tax fields; nothing is calculated). `T_ProjectManagement`'s deposit and final receipt dates are NOT written by v1.

## 4. Architecture

Same layers as Purchasing:

- `invoice_rules.py`: pure functions only. **Decimal money** (never float): line amount, subtotal, deposit (half), freight billed, total due (typed tax amount), card billed and charge, number suggestion, validation, status transitions, PDF filing path. Unit-tested against the numbers in the two client job files.
- `invoice_access.py`: gateway (`AccessBackend`, `MemoryBackend`) with bracketed, parameterised SQL; save = header + lines in **one transaction** with `removed` ids so lines added elsewhere are never deleted (the Purchasing lesson); optimistic concurrency; module-level lock around create and save; a clear "tables missing" error until the tool has run.
- Mirror table `invoices` (header plus customer, job and balance for the list) with the keep-newer, 60 s grace and tombstone rules; refresh after `purchase_docs`. Lines are read live on card open.
- `invoice_pdf.py` (reportlab): one layout for the three types plus the blank ACH page, and the card form on card invoices; the printed rate comes from the same setting as the calculation.
- Routes under `/api/dashboard/invoices` behind `require_dashboard`: list (status, customer, job, date range, field searches like Contacts, chips for the three types, no type dropdown), lookups, next-number, card GET/POST/PUT/lines/DELETE, payments, PDF (filed under `Invoice Documents\<customer>\<yyyymmdd> - <invoice no> - <project>.pdf`), export.
- UI: `#invoices` section, `static/invoices.js`, the card as a modal outside the page sections, **live totals on screen** as lines and tax change (the same formulas as the server, checked by tests), a "deposit from job" button (creates the deposit invoice at half the subtotal) and a "final from deposit" button (previous payments taken from recorded payments). Nav entry after Purchasing. A double-click guard on every write button.

## 5. Behaviour details

- **Create deposit from a job**: pick the job and bill-to (the job's customer is proposed), type or paste the lines, save. Deposit total due = half the subtotal; its payment is recorded when received (`T_InvoicePayments`).
- **Create final**: lines default to the deposit invoice's lines; previous payments = sum of payments recorded for the job; freight and tax entered; total due as in section 2. The credit card variant adds the card line and the card form.
- **Status**: Draft (editable), Issued (locked except status and notes, after a warning), Paid, Void (kept, excluded from balances). Delete only for Draft with no payments.
- **Balance** per job on the list and the card: invoiced total, payments received, outstanding.
- **Rounding**: each line amount to cents, then totals from the rounded lines.
- **Negative quantities and prices** are allowed (credits); the totals follow.

## 6. Risks and open questions for the client

1. **Schema step**: the live back end needs the new tables before the module works; delivered as a tool with a backup, like the contact documents tool. Until then the page explains what is missing.
2. **Tax (next phase)**: how tax is worked out (the workbook taxes a typed "taxable material" amount and treats labour as non-taxable) and whether a rate table is wanted are for the next phase; v1 keeps fields only.
3. **Invoice number rule** (50714, 50720): assumed plain running numbers shared with QuickBooks; replaceable in one function if the client wants another rule.
4. **Card fee**: fixed fee + variable percentage as settings (default 3.4% + $0.30; the workbook's printed form said 3.5%).
5. **Freight mark-up and 50% deposit**: defaults, editable per invoice.
6. **Payment methods**: on hold.
7. **Revisions** (Rev 2) and job numbering: not decided; the invoice just points at the job.
8. **Lines from door pricing** arrive later with the Parts door-configuration work.

## 7. Testing

Rules against the workbook's own numbers (Thomas Door and Cuba City School totals, deposit half, 15% freight, 3.4% + $0.30 gross-up rounding up); gateway with `MemoryBackend`; real-Access integration on a temporary copy of the scratch back end (the new tables are created by the tool inside the test); route and page tests; browser check on a scratch Hub (never Z:), including a PDF filed into a scratch folder.

## 8. Decisions made while planning (2026-11-23)

Checked on a copy of the scratch back end and against the workbooks while writing `docs/superpowers/plans/2026-11-23-invoice-module.md`:

- **Column types.** Access ODBC refuses `DECIMAL(p,s)` in DDL, so every amount, quantity and percentage column is `CURRENCY` (four fixed decimals, exact; Python `Decimal` round-trips). IDs `COUNTER`, links `INTEGER`, notes and line descriptions `MEMO`. `T_InvoiceLines` has exactly the columns listed in section 3 (no audit columns); the line order is `Item_No`.
- **Percentages are percent numbers** (15 = 15 %) for the freight mark-up, the card fee and the three tax fields; the workbook's 0.15 mark-up becomes 15.
- **Lump-sum line:** a line with a price and no quantity counts the price as its amount (the workbook's "-" quantity, the Cuba City School line). A new line needs a description; quantities and prices may be negative or fractional.
- **No card charge when nothing is due** (amount due 0 or less).
- **Job balance:** a final invoice already nets the earlier payments, so the job's billed total is the largest (total due + previous payments) among its invoices that are not void, and outstanding = that − payments recorded for the job. Void the alternative (final or card) the customer did not use.
- **Statuses:** Draft → Issued or Void; Issued → Draft, Paid or Void; Paid → Issued; Void stays void. Deleting a draft deletes its lines with it (one transaction); a duplicate invoice number is refused with no override.
- **Settings** (rows in `T_Hub_Settings`, added by the tool when missing, read by the Hub each refresh): `invoice_cc_percent` 3.4, `invoice_cc_fixed` 0.30, `invoice_freight_markup` 15, `invoice_suggest_number` on, `invoice_company_header` (the printed address block, `\n` for a new line). A card invoice stores the rate it was made with.
- **Invoice Documents folder:** the tool adds the `T_Directory` row "Invoice Documents" = `Z:\Database\Invoice` when missing; `INVOICE_DOC_DIR_OVERRIDE` wins (tests, scratch Hub); the PDF is filed under the bill-to company.
- **Forms:** the blank ACH page is printed with every invoice; the blank card authorization page with credit card invoices (the meeting's "card form attached to the final invoice" = the card variant of the final invoice). The card form has a blank "Card type" line, not a list of card brands.
- **Tax exemption notice:** the bill-to contact's `Tax Status` id is matched with `T_TaxExemptionStatus.Excemption_Status` (sic); a name containing "Excempt"/"Exempt" that does not start with "Non" shows "Tax exempt: <name>" beside the tax fields. Nothing is calculated from it.
- **Live totals in the browser** use `static/invoice_math.js`, the same rules in whole cents; a test runs it under Node against `invoice_rules.totals` on the workbook cases.
- **The tool** needs Python 3 with `pyodbc` on the PC that runs it (like the Contact Documents tools); it refuses to run while the file is open (a non-empty `.laccdb` or a failed exclusive open).
