# Next modules: Parts, Invoice, Purchasing — what the client's files tell us

Collected 2026-11-21 from four files the client sent (read only, nothing changed):

| File | What it is |
|---|---|
| `Invoice_Temp NEW.xlsx` | The blank job workbook (the template). 10 sheets. |
| `2026-1116-02 - Parts (Thomas Door).xlsx` | The template filled for a small **parts-only** order (2 hardware lines, $155.04). |
| `2026-0715-04 - Cuba City School.xlsx` | The template filled for a **full door job** (3 door lines + one lump-sum line, $61,692.42; deposit received, final invoice due). |
| `Meeting started 2026_11_20 23_06 IST – Notes by Gemini.docx` | Notes and transcript of the Nov 20 demo call (Sunil, Darshil): purchasing, invoices, parts, packing slips. The transcript is machine-made and noisy; the summary on top is the reliable part. |

The reusable data is in `docs/product/module-data/` (CSV and JSON, listed at the end).

---

## 1. What the meeting decided (by module)

**Purchasing** (called "simple" in the meeting)
- One screen to manage purchase documents: order request, acknowledgement and the other vendor document types (Access already has 8 types).
- Document list shows: document date, name/number, customer inquiry, billing information, shipping address, vendor contact number.
- Part list: vendor part number, finish or part description, size, quantity, unit of measure (e.g. 25 each, gallon, roll), package, extended price. **Part list fills from the database (just give the size); items can also be added by hand.**
- A finished purchase order or document can be **printed directly to a printer**.
- **Naming/filing rule:** pick vendor and document type, then document number and job name (the job name is the title). Folder order: **vendor request date, then document number, then job name.**

**Invoice** ("too complicated", reviewed through the Excel workbook)
- Three kinds: **deposit invoice, final invoice, credit card invoice.**
- Invoice screen captures: contact list (bill-to), shipping address, invoice date, invoice number, credit card invoice details.
- Balances are automatic: pre-tax invoice amount minus payments already received gives the deposit or final amount.
- **Credit card charge = 3.4% + 30 cents** on the amount; the difference between billed and invoice amount is added as **an extra line item**.
- A **credit card authorization form is attached to the final invoice by default**; the accepted payment methods are shown as checkboxes or a dropdown.
- Shipping cost is calculated. **Sales tax is entered by hand**: choose state, county and district percentages (tax status depends on whether the address is exempt).

**Parts** (door configurations and hardware)
- Several door configurations per job, with quantities, hardware and **replacement parts**.
- **Dropdown-driven:** top rail, bottom rail, style type and the T-frame "engineering frame list" fill in automatically from the chosen parameters. **Glass finish and table finish are added by hand.**
- Frame list data: frame type (for example 3/4 x 4 1/2 in parts) and separate tables for top rail, bottom rail, styles, frame type and sill type.
- Pricing table for invoice hardware: list price, sales price, table sales price, with descriptions.
- **Item 1649** (a component in the drawing code): the left side must move **left and up 0.125 in**; it shares code with the matching item, so heights and lengths on both sides must be checked together. Next step recorded for Darshil: *test the 1649 left-side adjustment.*
- **Packing slip:** creates address labels and crate numbers per shipment.

---

## 2. How the workbook works

One input sheet, **Basics**, drives everything. Nine output sheets read from it:

| Sheet | Purpose | Reads |
|---|---|---|
| Basics | All inputs, calculations, lookup tables (A1:AQ137) | typed in |
| Quote | Quote with lines, "FREIGHT: TBD", sales tax, 15-day validity | Basics |
| Deposit Inv | Deposit invoice: total due = **half the subtotal** | Basics |
| Final Inv | Final invoice: subtotal + freight + tax − previous payments | Deposit Inv, Basics |
| Invoice (CC) | Final invoice plus the credit card charge line | Deposit Inv, Basics |
| CC Auth Form | Credit card payment authorization form (blank, printed for the customer) | none |
| Packing Slip | Lines with a crate number column | Final Inv |
| Install Cover | Installation instructions cover page | Basics |
| Crate Labels | Address labels, "Crate No. n of N - project" (32 logo images) | Deposit Inv, Basics |
| Hardware Price | The hardware catalog (21 SKUs) and package options | none |

Each invoice sheet also carries a second page: the **ACH payment authorization form** (bank debit), with the company's return e-mail and fax.

### Basics: the fields

| Block | Fields |
|---|---|
| Customer | Bill-to name, address, city/state/zip, attention, phone, email. Ship-to copies bill-to (can differ). |
| Project | Job number (for example `2026-1126-02`), project name, customer PO number |
| Vendor POs (derived) | `CBF-<job>` plus a suffix per vendor group: **ALM** (Tubelite, aluminum), **GLS** (glass), **HNG** (Select, hinges), **CRT** (crates) |
| Shipping | Ship via, ship terms (lists below) |
| Dates | Deposit invoice no./date, deposit received date, final invoice no./date, received date, ship date; "days elapsed from deposit receipt" |
| Install cover | Configuration, finish, frame type, panel type, sill type, glass type, installed by |
| Money | Project subtotal, deposit invoice amount, deposit received, freight charge, freight mark-up %, freight billable, tax rates (state, county, district), final invoice amount, project total |
| Credit card | Variable fee % (3.4), fixed fee ($0.30) |

**Door/window line (up to ten, rows 24 to 33):** qty, left panels, right panels, swing (In-/Out-), door or window, number of panels, width, height, dimension type (R.O. and others), aluminum finish code, finish description (looked up), glass type, top rail, bottom rail, stile (Narrow and others), frame type, sill type, miscellaneous, elevation, YouTube link.
**Non-BiFold line:** description, purchase price each, mark-up %, sale price each, price ext.
A line with qty `-` is a **lump-sum** line (the whole Cuba City School price is one such line).

**Crates (up to eight, rows 37 to 44):** type (Glass, Framing, Panels), length, width, height, weight, freight class, density, NMFC code, special service.

### Calculation rules (exact formulas, with the client's own numbers)

| Rule | Formula |
|---|---|
| Sale price each | purchase price × (1 + mark-up% / 100). Example: 29 × 1.02 = 29.58 |
| Line total | qty × sale price each (lump-sum line: the price itself) |
| Project subtotal | sum of the line totals |
| Deposit invoice amount | subtotal ÷ 2 |
| Freight billable | freight charge × (1 + freight mark-up) |
| Sales tax | state % + county % + district %, each on the taxable material amount; **rates are typed by hand** |
| Final amount due | subtotal − deposit received + freight billable + tax |
| Credit card billed amount | ROUNDUP((invoice amount + 0.30) ÷ (1 − 3.4/100), 2); charge = billed − invoice |
| Quote | no freight ("TBD"); total = subtotal |
| Final Inv | total before tax = subtotal + freight; less previous payments; total due this invoice |
| Invoice (CC) | total balance = subtotal + tax + freight; plus the credit card charge line |

Worked examples from the files: **Thomas Door:** subtotal 155.04, freight 24, due 179.04, card billed **185.66** (charge 6.62, 3.70%). **Cuba City School:** subtotal 61,692.42, deposit received 31,034.21, due 30,658.21, card billed **31,737.59** (charge 1,079.38).

**QuickBooks invoice breakup** (Basics rows 47 to 71) uses fixed item codes: **MAT-DEP** (deposit, not taxable), **MAT-FINAL** (material, taxable), **LAB** (labor, not taxable), **FRT** (freight, not taxable); tax is "calculated within QuickBooks". This is the bridge to QuickBooks and should survive in the new module.

**Freight crates:** density = weight ÷ (L × W × H ÷ 1728) in lb per cubic foot, rounded up (with a special rounding near 22.5); class comes from the density tables; NMFC text is `86700-<sub> FLAT GLASS CRATED`, `13120-<sub> ALUM EXTRUSIONS NOI CRATED` or `34265-<sub> ALUMINUM DOORS NOI CRATED`; special service flags **Over Length at 96 in** and **Extreme Length at 144 in** (the FedEx LTL limits).

---

## 3. Lookup data (ready to load)

| Data | Rows | File |
|---|---|---|
| Aluminum finishes (code, name, Tubelite description, price multiplier) | 29 | `aluminum_finishes.csv` |
| Glass types | 30 | `glass_types.csv` |
| Framing types / sill types | 4 / 3 | `framing_types.csv`, `sill_types.csv` |
| Ship via / ship terms | 8 / 3 | `ship_via.csv`, `ship_terms.csv` |
| Base freight class by density | 18 | `freight_class_base_by_density.csv` |
| NMFC class and sub-code by density (door 32465, frame 13120, glass 86700 over/under 96 in) | 36 | `nmfc_class_and_sub_by_density.csv`, `nmfc_density_brackets.csv` |
| Over/Extreme length limits | 2 | `freight_limits.csv` |
| **Hardware catalog**: SKU, manufacturer part number, color, direction/length, name, description, weight, dimension, sale price | 21 | `hardware_catalog.csv` |
| Hardware package options | 3 | `hardware_package_options.csv` |
| Template change history 2018 to 2021 | | `template_revision_log.txt` |
| The two filled jobs (header, lines, financials, tax, card, breakup) | 2 | `job_thomas_door_parts.json`, `job_cuba_city_school.json` |

---

## 4. What Access already has, and what is missing

Read from the live back end (`DBMS_be.accdb`), read-only.

| Need | In Access today | Gap |
|---|---|---|
| **Parts catalog** | `T_Parts` (1,848 rows: CBF/vendor/manufacturer part number, finish, description, list/effective/sales price, size, weight, reorder levels, picture, documents), `T_PartsVendor` (9,471), `T_PartType` (11 types incl. Crate, Glass, Hardware, Hinge, Product), `T_PartDocAttachments` (87), `T_UOM` (13), `MetalFinishes` (46 finishes with multipliers and setup costs) | **Checked:** 20 of the workbook's 21 hardware SKUs exist in `T_Parts` (`CBF-104`, the nylon bottom guide roller, is missing), and all 29 finish codes exist in `MetalFinishes`. **But none of those 20 SKUs has a sales price in Access** (only 4 of 899 `CBF-` parts have one; 98 have a list purchase price), while the workbook's Hardware Price sheet holds the sale prices (for example CBF-110 $165, CBF-514 $3). The catalog prices need to be loaded into `T_Parts.SalesPrice` |
| **Purchasing** | `T_PurchasingDocs` (3,633: type, doc no., reference POs, vendor, project, billing/shipping address, created/submitted/approved by and date, freight and payment terms, required date, notes, status Open/Close), `T_PurchaseDocDetails` (12,895 lines: part, size, qty, UOM, unit and extended price, expected date), `T_PurchaseDocType` (8 types, each with a **FolderName**), `T_PurchaseDocAttachments` (2,042), `T_PaymentTerms`, `T_Freight_Terms` | Printing to a printer, the document list view, and the "vendor request date / doc number / job name" **folder rule** (Access gives each type a folder name such as "C - Purchase Order", but not the vendor request date / document number / job name levels) |
| **Invoices** | **Nothing.** No invoice, deposit, payment or tax table. `T_ProjectManagement` only has *Deposit/Final Payment Receipt Date* | New tables needed: invoice header (type deposit/final/credit card, number, date, amounts), invoice lines, payments, tax rates, credit card fee settings |
| **Tax** | `T_TaxExemptionStatus` (5 values) | No state/county/district rate table (the workbook types them each time) |
| **Door configuration (project lines)** | Nothing for per-line door specs | New table for door/window lines, plus the rail/stile/frame-type lookup tables (not in these files) |
| **Crates / freight** | `T_PartType` has "Crate"; `T_ProjectManagement` has crate PO date and tracking number | New crate table and freight-class tables (data in section 3) |
| **Vendor POs per job** | PO dates per material group in `T_ProjectManagement` (Metal, Hinge, Hardware, Glass, Crate, Misc) | The `ALM/GLS/HNG/CRT` suffix naming is not in Access |

Rule from the owner: **all data comes from Access.** Anything new above is a proposal for new Access tables (created through the Database Changes tool), not Hub-only lists. Ask before adding a Hub store.

---

## 5. Problems in the template worth fixing, not copying

1. **Over-length test drifts down the crate rows:** the length-limit cell reference is not anchored, so row 1 checks 96 in but later rows compare against the next cells down (the maximum limit, then blanks). "Over Length" is therefore wrong for crates 2 to 8.
2. **"Final Invoice Amount (before tax)" includes the tax:** its formula adds the tax total, so it equals the "after tax" figure.
3. **Credit card surcharge disagrees with the form:** the calculation is 3.4% + $0.30, but the printed form says "A 3.50% surcharge will be added".
4. **"Days elapsed" shows 46342** on the Thomas Door file (an invoice date minus a blank deposit date turns into a date serial).
5. **The Quote date** is wired to the deposit invoice date cell and shows 00:00 when empty.
6. **Names disagree with file names:** Thomas Door is job `2026-1126-02` in a file named `...1116-02`; Cuba City School is `2026-0715-04 Rev 2` in a file named `...0715-04`, billed to Epic Glass. A job number rule is needed (revision handling).
7. **Typos** printed on documents: "QUOTE NUBMER", "INVOICE NUBMER", "PANEL TIPE".
8. **Install Cover sheet** carries about 4,100 merged ranges (formatting bloat); **the Parts workbooks are copies of the whole template**, so every change needs updating in each file.
9. **Card data:** the authorization form asks for card number, expiry and CVV. The Hub should **never store these**; keep the form as a printable document only.

---

## 6. Missing from what was sent

- The **top rail / bottom rail / stile / frame type tables and the T-frame "engineering frame list"** the meeting describes (only their names appear as dropdown values).
- The **1649 component** drawing or code, so the left/up 0.125 in change cannot be checked from these files.
- **Sales tax rates** by state, county and district (only the Ohio example 6.25 + 0.75 + 0.5 appears).
- The **printer** and document **folder** structure (T_Directory has only the folder for each document kind).
- Invoice numbering rules (50714, 50720 look sequential) and QuickBooks item/customer names.

## 7. Questions for the client

1. Is the **invoice number** a plain running number (50714, 50720), and does it come from QuickBooks?
2. Is the **credit card fee** 3.4% + $0.30 (the calculation) or 3.5% (the form)? Which is right?
3. Should **freight mark-up** and the 50% **deposit** be fixed rules or editable per job?
4. For **tax**, may we store a rate table by state, county and district, or must it stay typed by hand?
5. Which **payment methods** appear as checkboxes on a final invoice?
6. Should **purchase documents print** to a named printer, or just open a printable PDF?
7. Do **revisions** (Rev 2) create a new job number or a new version of the same job?
8. Who maintains the **hardware catalog**: Access `T_Parts` or the Excel sheet?

## 8. Suggested order

1. **Purchasing first** (simplest; the tables and data already exist): document list, part list, print, naming/filing rule.
2. **Parts** next: reconcile the catalog and finishes, then the door-line configuration and rail/frame tables once the client sends them.
3. **Invoice last** (largest): new Access tables, the calculation engine above, deposit/final/credit card documents, the QuickBooks breakup, crates and packing slips.

Files for reuse: everything under `docs/product/module-data/`.
