# Purchasing module — design

Date: 2026-11-22. Status: draft for review. Follows the Parts module pattern (`2026-11-21-parts-module-design.md`).

## 1. Goal

One Hub screen to find, create, edit and print **purchase documents** (quote request, purchase order, vendor acknowledgement and the other five types) with their **part lines**, reading and writing the existing Access tables. Owner rule: **all data comes from Access**; no new Hub-only lists or stores.

Chosen scope (v1): document list, document card (header + part lines), auto document number for PO/QR, attachments, printable PDF saved to the vendor folder. Not in v1: email to vendor, direct-to-printer, receiving/inventory screens, pending-PO quantities, price history, approval workflow beyond the stored fields.

## 2. What exists in Access (read from the scratch copy of the back end)

| Table | Rows | Used for |
|---|---|---|
| `T_PurchasingDocs` | 5,657 | header: `DocType_ID`, `Doc_No`, `RefPO`, 3 reference docs, `Vendor_ID`, `Project_ID`, `BillingAddrs_ID`, `ShippingAddrs_ID`, created/submitted/approved by + date, `FreightTerms_ID`, `PaymentTerms_ID`, `Required_Date`, `Notes`, `Notes_Admin`, `Documents` (attachment column, never written), `DocStatus` Open/Close, `DateCreated/Modified`, `CreatedBy`, `ModifiedBy` |
| `T_PurchaseDocDetails` | 12,677 | lines: `PurchDoc_ID`, `Item_No`, `Part_ID`, `Size`, `Qty`, `UOM_ID`, `Unit_Price`, `Ext_Price`, `Expected_Date`, `Notes_Part`, `PartStatus` Open/Close, audit columns, `Notes_Admin` |
| `T_PurchaseDocType` | 8 | `DocType`, `DocTypShortCode` (QR QT PO AK SO PL IN CM), `DocOwner` (CBF or Vendor), `FolderName` ("C - Purchase Order") |
| `T_PurchaseDocAttachments` | 1,232 | `Doc_ID`, `FileName`, `FilePath` (under `Z:\Database\Documnts\Purchase`, from `T_Directory` "Purchase Doc Attachements") |
| `T_PaymentTerms` 20, `T_Freight_Terms` 4 | | lookups (Incoterms EXW FCA FOB CFR) |
| `T_Contacts` | | vendor, billing and shipping addresses, employees (`Q_Employee`) |
| `T_Parts`, `T_UOM` | | part picker, unit of measure (already in the Parts module) |
| `T_Directory` | | "Vendor Documents" = `Z:\Database\Vendor` |

Data facts that shape the design:
- **3,009 of 5,657 documents are goods-received records** (type 6 **and** `Doc_No` like `RCV-20261010222657`) written by the inventory phone app. They stay untouched and are hidden from the default list. (Corrected 2026-11-22: the other 904 type-6 rows are real vendor packing lists such as "641318" and are shown like any other document.)
- Real documents: 508 POs, 994 vendor invoices, 145 acknowledgements, 35 sales orders, 31 credit memos, 22 quote requests, 9 vendor quotes, 904 packing lists. Vendor-owned types (QT AK SO PL IN CM) carry the **vendor's own number** ("V672784", "1036717"), so only PO and QR are auto-numbered.
- The receiving records have no vendor. `Project_ID` stores **`T_Inquiry.Inquiry_ID`** (the bound column of `Q_Job_List`; the job name is the inquiry's project contact's Company). 343 rows hold 0 and 201 non-receiving rows hold an id that is not an inquiry; both are kept as stored and shown as blank / "(unknown)".
- 21 lines have an empty `PartStatus` and 49 are `#N/A`: shown as-is, normalised to blank when that line is saved.
- Checked 2026-11-22 on the scratch copy: `DateModified` is empty on every header and line (the Access form never stamps it), so the conflict check only catches another Hub save; the Hub stamps `DateModified` on every write. `T_PurchasingDocs.ModifiedBy` is a **Number** column (all empty), so the Hub leaves it alone and writes `CreatedBy` = "Hub (owner)" on a new document; on lines both `CreatedBy` and `ModifiedBy` are text and get "Hub (owner)".
- `Qty` is a required whole number and may be negative (credit memos, minimum -44), as may `Unit_Price`. 2,409 lines have an `Ext_Price` that differs from `Unit_Price × Qty`, so lines the user did not touch are never rewritten.
- Attachments: Access copies the file into the one flat folder as `<document ID> - <file name>` and stores the original name in `FileName`; the Hub does the same.

## 3. Rules taken from the Access form (`F_PurchaseDoc_Details`)

1. **Required to save:** document type, document number, document date, job, billing address, shipping address, vendor, document status.
2. **Number:** PO or QR only: `<code><yy><NNNN>` (PO249797 = PO, 24, 9797). Access takes `Count(documents this year) + 1` over all types, which can repeat a number (it counts receiving rows and counts instead of taking the maximum). The Hub takes **max existing PO/QR suffix for the year + 1** and checks it is unused. A PO's `RefPO` = its own number; other types take the PO they relate to.
3. **Document total** = sum of `Unit_Price × Qty` over its lines; `Ext_Price` is stored as the same product.
4. **Filing rule** (also the meeting's rule): `<Vendor Documents>\<vendor>\<type FolderName>\<yyyymmdd> - <Doc_No> - <job name>.pdf`, i.e. vendor request date, then document number, then job name. Folders are created if missing. (Access's PDF button stamps the day the PDF is made; the Hub uses the document date, today when it is blank.)
5. Status is a free choice Open/Close; no approval workflow is enforced (the three "by/date" pairs are stored and shown).

## 4. Architecture

Same shape as Parts and Contacts; nothing new to learn:

- `purchasing_rules.py`: pure validation, number generator, totals, filing path. No I/O.
- `purchasing_access.py`: gateway (`AccessBackend`, `MemoryBackend`): bracketed parameterised SQL, writes then re-read, the Access native attachment column never named, optimistic concurrency by `DateModified` (`ConflictError`), `NotFound`, `SavedNotReread`.
- Mirror (SQLite) caches only what lists need: `purchase_docs` (header + vendor/project/type names + line count + total + status + dates) and lookups. **Lines are read live from Access when a card opens** (avoids mirroring 12k rows and their lag). Same keep-newer, 60 s new-row grace and delete tombstone as contacts and parts; refresh joined to `refresh_all` after parts.
- `purchasing_routes.py` under `/api/dashboard/purchasing`, behind `require_dashboard`.
- `purchase_pdf.py`: builds the PO/QR/other PDF with reportlab (already a dependency used by the exports) and saves it by rule 4.
- UI: `#purchasing` section in the dashboard, `static/purchasing.js`, modal outside the page sections (lesson from Parts), module-src copies kept identical.

## 5. API (summary)

| Method | Path | Purpose |
|---|---|---|
| GET | `/` | list: filters type, vendor, job, status, text, date range, `received=1` to include RCV records (default hidden); sort; page |
| GET | `/lookups` | types, vendors, jobs, companies (billing/shipping), employees, UOMs, freight and payment terms |
| GET | `/next-number?type_id=` | next PO/QR number |
| GET/POST/PUT/DELETE | `/{id}`, `/` | document header (+ lines on GET); delete only if no attachments or children |
| PUT | `/{id}/lines` | replace the line set atomically (add, edit, remove, reorder `Item_No`) |
| GET | `/parts?q=&vendor_id=` | part picker (vendor part no, description, price, UOM) from the Parts mirror |
| GET/POST/DELETE | `/{id}/attachments…` | list, upload, remove, download (same safeguards as contact documents) |
| POST | `/{id}/pdf` | build PDF, save to the vendor folder, return it inline |
| GET | `/export?format=` | list export through `export_formats` (csv xlsx pdf) |

## 6. UI

List: columns document date, type, number, vendor, job, status, lines, total; type chips with counts; filters; "Include received goods" toggle; export. Card: header grouped as Document / Parties / Terms / Notes; line grid with part picker (fills description, UOM, price, `Size` free text), quantity, price, extended price, expected date; totals; attachments; buttons Save, PDF, Close/Reopen, Delete. Unsaved-change guard, discard prompt, 409 conflict banner, duplicate-number prompt. Mobile layout like Parts.

## 7. Risks and decisions to confirm

1. **Number allocation under ACE lag**: two users generating at once. Mitigation as Parts: union with the mirror, and a final unique check at save.
2. **Line replacement** is one Access transaction that deletes the removed lines, updates only the changed ones and inserts the new ones (kept lines keep their IDs; untouched lines are not rewritten); a failure rolls back and leaves the old lines (tested on a scratch copy). The Hub's ODBC connection is autocommit, so the transaction switches autocommit off first.
3. **Receiving rows**: the inventory app keeps writing them; the Hub never edits them (read-only if shown).
4. **PDF look**: the Access report (`R_PurchasingDoc_Report`) was not read; the Hub PDF follows the header and line fields above. A real PO PDF from `Z:\Database\Vendor` should be used to match the layout (ask the client).
5. **Printer**: PDF opened in the browser; no printer integration (client question 6 still open).
6. **The card's lists (checked 2026-11-22, read-only, on a scratch copy of the front end).** The back end holds no queries, so the Hub runs the same filters inline (through ODBC `LIKE` takes `%`, not `*`):
   - `Q_Company_Billing`: `T_Contacts` whose `[Contact Type]` contains `Company-Billing` (4 on the scratch copy: Chicago BiFold and D&M Fabrications, Inc., each with Brian Hennessy and Sunil Singnapure). `Q_Company_Shipping`: contains `Company-Shipping` (7). Shown as "Company - First, Last".
   - `Q_Vendor_List`: `[Contact Type] = 'Vendor'` (81), ordered by Company.
   - `Q_Employee`: `[Contact Type]` contains `Employee`, `Company = 'Chicago BiFold'`, `Active` (23). Its `Password` column is never read.
   - `Q_Job_List`: `T_Inquiry` left-joined to the customer and project contacts, rows whose project Company is not blank (2,310); the stored id is `Inquiry_ID`, the label "Job name - Customer - Inquiry number".
   - Names use Access's format `First` or `First, Last`.

## 8. Testing

Rules and gateway with `MemoryBackend`; a real-Access integration test on a temporary copy of the scratch back end (create, edit, replace lines, delete, number allocation); route and page tests like Parts; browser check on the scratch Hub (never Z:), including PDF creation into a scratch vendor folder.
