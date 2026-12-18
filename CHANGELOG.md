# Changelog

All notable changes to the Chicago BiFold Access Hub. Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Entries are reconstructed from the git history (`git log`) and the release notes kept with the project; version numbers appear only
where there is direct evidence tying a change to a build. The repository carries no release tags yet ([Roadmap R-12](docs/ROADMAP.md)).

Shipped artefacts seen in `dist/` on 2026-11-20: full installers (delivery folders) up to **1.6.17**; update modules from **1.1.0** through **1.6.25** (`v1.6.24` and `v1.6.25` each with a `.sha256`). Whether a given client has applied a given module is not recorded in the repository.

## [1.6.31] - 2026-12-16

- **Invoice card stepper:** a bar of dots at the top of the card, one per section (a check when it is done, amber when a required field is missing, click to jump to it), the amount due pinned beside it, and on a new invoice a percent bar of the required fields and a **Next section** button. Nothing else about saving changed.
- **From the 17 December meeting:** (1) the owner can change any invoice, even one that is printed, paid in part, paid in full or void: **Edit as new revision** shows an attention message, and saving works the amounts out again and makes it Revision 2, 3 ... (shown on the card and on the PDF as "Rev n", filed beside the earlier PDF, never over it; needs the new `Revision` column from the database upgrade); (2) the contact's "Attn:" now prints beside Ship to as well as Bill to; (3) a **Payments** view on the Invoices page lists every invoice with what was paid, the method, Open or CLOSED and the days open, newest payment first, with the same filters; (4) a **Documents** view lists the PDFs filed in the invoice documents folder (invoice, quote, packing slip, cover, labels, revisions) with a link to open each. The type and status filters no longer fix the names in code, so names edited in Access work in them.
- **The invoice rules now live in Access tables the client can edit (schema version 12):** the invoice types (with how each is worked out and its PDF title), the statuses (with what each does) and the allowed status changes, the freight class by density, the NMFC items and package types, the default ship via, the default deposit percent, the over-length limits, the quote validity line and the text of every field-help "i" entry are read from `T_Invoice_Types`, `T_Invoice_Statuses`, `T_Invoice_StatusFlow`, `T_Freight_Generic`, `T_Freight_Class_Rows`, `T_NMFC_Items`, `T_Invoice_FieldHelp` and `T_Hub_Settings`. The database upgrade creates and fills them once from the built-in rules (`invoice_defaults.py`); an edit in Access reaches the page within a minute, and a missing or empty table leaves the built-in rule in force. Only safety limits (the 10,000 size cap) stay in code.
- **The Manager's Update now upgrades the Access database too:** after the files are copied and while the Hub is stopped it previews the database upgrade and, only when something is missing, applies it (backup first, verified). A database that cannot be upgraded (Access still open on another PC, a failure) rolls the whole update back with the reason in the window. The Database Changes documents list the invoice tables and columns, and `manual_changes.sql` carries the new invoice columns and status words.
- **Invoices follow the client's workbooks (needs the database upgrade step):** the types and statuses are the workbook's own: Deposit, Final, Invoice (no deposit before it, worked out like a Final) and Quote (the project total, nothing paid against it, left out of the job's billed total); Pending, Paid Partial, Paid in Full and Void (Pending is the only status that can be edited; invoices saved as Draft / Issued / Paid read as Pending / Pending / Paid in Full and the upgrade step rewrites them). Credit card is now a payment method: when it is the used method the card charge is added and the credit card authorization form is printed, and each allowed method adds its form (ACH, credit card; nothing chosen keeps the ACH form). An invoice saved as the old Credit Card type still works. Payment terms come from the Payment Terms table. A Payment log report (CSV, Excel, PDF) follows the workbook's Invoice Payment Log: Open or CLOSED, days open, payment, QuickBooks and shipping columns. The crate labels start from the number of packages recorded for the job. sales tax worked out from the state, county and district rates on the taxable part (subtotal minus the non-taxable amount) when no amount is typed, frozen when the invoice leaves Draft, so an issued invoice never changes; a deposit percent on each invoice (blank = 50) and validity printed from the invoice; the workbook's columns on the card (product type, validity, expiry, allowed and used payment methods, QuickBooks number and date, shipping agent, trucking company, quoted freight, ship date, BOL, tracking, automatic reminder); the project specification the Install Cover prints; the QuickBooks breakup (MAT-DEP, MAT-FINAL, FRT, tax) on the card; the payment method on each payment; the company's own freight terms (T_Freight_Terms) offered in the Freight terms box; Packages and crates (T_ShippingPackages) with density, freight class, NMFC number and over-length worked out as the workbook's tables do; a Lines report (every invoice line as CSV, up to 500 invoices); a part finder on each line that fills the description and, for people who may see prices, the sales price. The Access upgrade adds `Spec_*`, `Installed_By` and `Pay_Method` columns; until it has run, the Invoices page says the tables need the Database Changes tool.
- **Payment status warning:** if the invoice status cannot be moved after a payment is recorded or deleted, the payment stands and the screen says so, so the office sets the status by hand.
- **Invoice fixes from the audit:** a bill that earlier payments already cover (total due 0) becomes Paid in Full when it is saved, instead of staying Pending forever. Printing a Quote no longer locks it, so it can still be revised.
- **The field-help window keeps its Close buttons in view:** a fixed title bar with ×, a scrolling list, and a fixed Close button at the bottom, so the list can be read without scrolling back to close it.
- **Invoice card help:** an "i" button next to Close explains every field and shows the one you were on. An empty choice in a drop-down is labelled (none), (not set) or Choose... instead of a blank row. Dragging the scroll bar of a search drop-down no longer closes it.
- **Invoice card follows Purchasing:** sections run Invoice, Customer and job, Terms, Shipping, Specification, Notes, Lines, Amounts. The pick lists (ship via, freight terms, product type, payment terms and methods) are drop-downs like the others instead of the browser's dark suggestion box. A list of more than 15 choices (jobs, bill to, ship to) has a search box. Line description and notes grow as you type. A new invoice shows Pending, not Draft.
- **Invoice clean-up from the audit:** recording or deleting a payment moves its invoice to Paid Partial, Paid in Full or back to Pending by what was paid (a void invoice and a quote stay as they are). The lines report and the payment log read Access in one go instead of once per invoice. The mirror shows the workbook's status words for invoices saved with the old ones. The old "Credit Card" invoice type is gone: credit card is a payment method.
- **A printed invoice is locked:** making an invoice's PDF records the day (new column `Issued_On`, added by the database upgrade) and freezes the amounts as printed; "Reopen to edit" on the card unlocks it. A payment must now name its invoice, so the Payment log shows it (an older payment with no invoice still counts for a job's only billed invoice). A package's size and weight must be above 0 and up to 10,000.

## [1.6.30] - 2026-12-06

- **Same theme everywhere:** every delete, remove, discard, deactivate, revoke and decline button is now the same red (outlined, solid on hover) on the Timesheet and the dashboard, including the confirm buttons in dialogs; the Timesheet's form fields now match the dashboard's. The sidebar's pin stays a small corner toggle button, now fixed in place so no page style can move it or paint it as a white box.
- **A worker can no longer land in the owner's dashboard:** on a browser where the owner had signed in, a worker (for example a supervisor) who clicked Contacts, Parts or another module link got the owner's full dashboard. A worker who signs in now ends any owner session in that browser, and the owner signing in ends any worker session. A signed-in worker is always treated as that worker on the module pages and their data, even if an owner session or an allowed address would otherwise open everything.
- **Database upgrade no longer stops at the invoice tables:** the Database Changes folder now carries `add_invoice_tables_to_access.py` (and `timeoff_seed_data.py`). Without it the upgrade failed at step [6l] with "No module named 'add_invoice_tables_to_access'" and rolled back. Two packaging scripts had the tools path corrupted into control characters; fixed, with a test.
- **Parts page, client feedback:** the vendor, finish and type lists now shrink to what still has parts under the other filters (type a part number and only its vendors and finishes remain). The Parts / Price list buttons are replaced by a Show pricing switch that adds the purchase and sales price columns to the same table, so the header no longer changes; with pricing on, a list chooses Show all parts or Only parts with a purchase or sales price. The Parts icon on the rail is a hex nut instead of a sun. The Hardware price sheet button now says what it makes.
- **Timesheets, History, Monthly summary:** a new button shows hours per employee for each month of a year (a week that crosses a month end is split by day), follows the Employee filter, and exports to CSV, Excel or PDF.
- **Customized access shows in the workers list:** a worker whose access differs from their role's defaults gets a "Customized" badge with the number of changed ticks; the changes themselves are in Edit Access, or in `T_Timesheet_AccessUsers` in Access.
- **Timesheet auto-save and Submit week:** a new Auto-save switch next to Save timesheet (off by default, remembered per worker) saves the week by itself 2.5 seconds after the last change, keeps the cursor where it was, skips rows that are still incomplete, and stops retrying a failure until something changes. Submit week now saves what is on screen first and then submits, instead of refusing with "press Save first"; the auto-save waits while a submit is running. The Unsaved changes pop-up's buttons no longer run past the edge of the box.
- **Filters that narrow as you search:** the Vendor and Status lists on Purchasing, the Type and State lists on Contacts, and the Employee, Job and Service item lists on Timesheets History now offer only what the search and the other filters still leave (the one you picked always stays). Parts already worked this way.
- **Open invoices show in red:** a Pending or Paid Partial invoice (not a quote) shows its status in red in the list and on the card (the word stays, so it does not rely on colour). It was asked for in the 9 December meeting.
- **Quotes and Invoices filters narrow too:** the Status, Source and Year lists on Quotes (with their counts) and the Status list on Invoices now offer only what the search and the other filters still leave; the one you picked always stays.
- **Duplicates is the owner's:** the Duplicates button and its pages are no longer shown to, or reachable by, worker logins.
- **Clearer sort arrows:** bigger arrows, and the sorted column's header is tinted with an underline and one bold arrow.
- **Sortable table headers everywhere:** every column header of every table (MTO, Quotes, Timesheets, Users, Email, Clock, Inventory and the rest) is now a button with a sort arrow: two arrows when it can be sorted, one arrow showing the direction when it is the active sort. Click again to reverse. Dates, numbers and money sort as such, blanks go last, and an opened row stays with its lines. Tables you type into are left alone. One shared file, `static/tablesort.js`.
- **Phones:** the filter chips on Parts, Purchasing, Invoices and Quotes, the quote row links and the tick boxes now meet the touch-size floor (40px, tick boxes 24px). The Show pricing switch is hidden from workers who may not see prices.
- **Timesheet, Submit week:** the first press ("Press again to submit") was forgotten when the page refreshed itself every 20 seconds, so the second press only asked again and nothing was submitted. The armed state now survives a refresh and lasts 8 seconds, unsaved hours stop the submit with a clear message, and a refusal from the server is shown beside the button.
- **Duplicate parts (Parts page):** a new Duplicates button with a bubble in its top left corner showing how many duplicate entries there are (parts that share a part number with an older entry; the oldest entry is the original). Click it to see each duplicate side by side with its original, differences highlighted, and how many purchase lines, MTO lines and inventory counts use each. Switch moves one duplicate's uses onto the original; Switch all does every duplicate, after a confirmation, in one transaction. Invoice lines hold text rather than a part, so there is nothing to switch on invoices. The duplicate row itself is left in the parts list, unused. A Documents button on each row lists the purchase documents, MTO documents and inventory count dates that use that part; each one opens the document (Purchasing card, MTO row, Inventory count day).
- **Access roles and modules in Access:** the database upgrade adds `T_Access_Roles` (role names) and `T_Access_Modules` (every module and what can be ticked on it) next to `T_Timesheet_AccessRoles` (default tick marks per role) and `T_Timesheet_AccessUsers` (per worker). The Hub fills them with the names; rows a client adds or edits are never overwritten.
- **MTO page below Inventory:** a new MTO row in the sidebar (owner only, read-only) lists the material take-offs from Access (`T_MTODocs`): job, customer, who requested and who pulled, dates, lines, asked and pulled quantities, status; filter All / Open / Closed, search, and click a document to see its lines and files. Shows the newest 500 matches; search and filters run on the whole list.
- **Invoice tables match the client's "Invoice Table Format" workbook:** the database upgrade now adds the columns the workbook's Invoice Documents sheet had and `T_Invoices` lacked (customer, product type, payment terms, deposit percent, validity and expiry, allowed and used payment method, QuickBooks number and date, shipping agent, company, quote, ship date, BOL and tracking numbers, automatic reminder) to an existing `T_Invoices` without touching any invoice; a new `T_ShippingPackages` table (the Shipping Package Details sheet); the lists `T_Invoice_PaymentMethod`, `T_Invoice_ProductType` and `T_Shipping_PackageType`; and the freight terms FOBO, FOBD, FP, FC and TPB in `T_Freight_Terms`. Safe to run twice. The Invoices page itself is unchanged; the open questions are in `docs/product/INVOICE-TABLE-FORMAT-REVIEW.md`.
- **Pages always load the current styles after an update:** the browser kept an old copy of the stylesheets after an update and drew the new pages with the old styles (the pin showed up as a white box or a giant icon). Stylesheets and scripts are now re-checked on every page load.
- **No prices for Employee, Supervisor and Manager:** a new "Prices" box under Dashboard in a worker's access card turns prices on or off (off by default for Employee, Supervisor and Manager; on for Accountant, Sales, Data Entry and Admin; the owner always sees them). Without it the module pages get no money figures, no price columns or fields, and no PDFs or exports.
- **Shared-PC safety:** a worker's access to the dashboard pages now ends two hours after their last page load (it was until the browser closed), and the sign-in token is hidden in the service's access log as well as in `hub.log`.
- **One look for everyone.** The Timesheet page now has the same left menu as the dashboard (Timesheet, Contacts, Parts, Purchasing, Invoices, Quotes, Sign out), so moving between the Timesheet and a module page no longer changes the layout. Each person sees only the pages their access level allows; the menu replaces the row of page links under the tabs. The clock kiosk and the dashboard's embedded editor are unchanged.
- **Timesheet on a phone:** the week range now sits on its own line, with the arrows, This week and the date box in one row below it.
- **Employees can reach their pages.** The Timesheet app now shows links to the dashboard pages the worker's access level allows (`GET /api/my-pages`, which also sets the employee cookie, so a worker signed in before 1.6.29 works too). The employee's dashboard menu starts with a Timesheet link, and signing out of the Timesheet also drops the dashboard cookie.

## [1.6.29] - 2026-12-06

Cumulative update module for a Hub on 1.6.21 (everything from 1.6.22; the entries under [Unreleased] below shipped in it).

- **Employees on the module pages.** Name + PIN sign-in also opens the dashboard pages the employee's access level allows (Contacts, Invoices, Parts, Purchasing, Quotes): View reads, Create changes, other pages are refused and hidden. Quote reminders, do-not-contact and the owner console stay owner-only (`module_access.py`).
- **Access levels** cover the whole "Access Permission Level" workbook (11 more modules with the workbook's role defaults).
- **Purchasing**: PDF viewer, filed PDF overwritten in place at `<Vendor Documents>\<vendor>\<type folder>\<date> - <Doc No> - <job>.pdf`, Outlook draft (`.eml`, unsent) with a copy kept in `<Vendor Documents>\Mail`.
- **Contact documents** are filed under `<Contact Type>\<Company>\<ID>-<First Middle Last>`; the import tool reads that layout and the older `<ID>` folders.

## [Unreleased]

### Interface
- **Industrial look (same colours).** New `static/hub-industrial.css` layer on the dashboard, the Timesheet app and the sign-in page: square machined plates and hard hairlines instead of soft cards, flat plate buttons, capital headings and labels, the existing Inter type (no new fonts), denser ruled tables, red stripe marks on section heads, tighter panel heads (no dead band under them), wrapping tile labels (no more cut-off "NEEDS REVI…"), themed scrollbars. Delete the `<link>` to the file to get the old look back.

### Security
- Signing out of the dashboard now kills that browser's cookie for good, so a copied cookie stops working. Each sign-in cookie carries a random part so two sign-ins in one second stay apart.
- The queue and worker heartbeat refuse oversized input (names and ids over 100 characters, a payload over 1 MB), and the heartbeat now needs a worker sign-in once `REQUIRE_WORKER_AUTH` is on.
- Timesheet sign-ins can no longer be renewed forever: `/auth/me` keeps the original sign-in time and a session ends 7 days after it began.
- Finished queue rows (synced 90 days, discarded 30 days) are now cleaned up daily by the Hub itself; pending and needs-review rows are never touched.
- Two people saving the same part at once: only the first save goes through, the other gets the usual conflict message.
- **Worker session tokens** (the mobile app's sign-in) are now signed with the Hub's random session key, not the dashboard password or the old built-in string, so a worker cannot crack the owner password from their own token or forge one. Workers sign in again once after the update.
- `PATCH /api/queue/{id}/mark-synced` now needs the owner session (it was open to the whole network).
- The owner password locks after 5 wrong tries (15 minutes), counted per client address, so a guess run from one PC cannot lock the owner out from another.
- **Sync runs one batch at a time.** "Sync all" pressed while the automatic run is going now does nothing instead of writing the same MTO, receiving or inventory document twice.
- **Invoice numbers are unique in Access.** The invoice tables tool adds a unique index `uq_T_Invoices_no` (new installs and existing ones; if two invoices already share a number it skips and says so). A save that loses the race for a number answers "Another invoice already uses this number".
- Changing your own Timesheet PIN no longer answers "already in use by someone else", which let a signed-in worker find out which PINs their co-workers use.
- **E-mail left "sending" by a restart is queued again** at startup instead of staying stuck (a message the mail server had already accepted can go out twice; losing a quote or follow-up is worse).
- **Contacts:** two saves at once (a double-click) can no longer create the contact twice, and the new id is read from the connection's own insert rather than guessed from the creation time.
- **Weekly sign-off:** an empty answer from Access (restored backup, truncated table) no longer deletes every signed-off week from the Hub on the next refresh. Weeks and outbox writes to Access also take turns, so two writers cannot each add the same new row.
- **Sync no longer writes a document twice when the local database is busy.** The Hub's own SQLite files wait up to 15 s for a busy writer (was 5 s), and a successful Access write whose "synced" mark cannot be saved is retried four times instead of being treated as a broken connection and written again. If the mark still fails, the log names the queue row and says it is already in Access.
- **No empty runs in the sync history while Access is down:** the run row is only opened after the Access connection works.
- **Database Changes tool:** a `T_Timeoff_Balances` table made by an earlier run or by hand now gets the one-row-per-worker-and-year index and the link to `T_Contacts` (checked on every run; skipped with a message when a worker/year is already twice). The invoice pick-lists finish a seeding cut off part-way, and still leave a list the client edited alone.
- **Mirror cache follows the code.** A cache table (contacts, parts, finishes, purchasing, invoices) whose columns differ from what this version creates is dropped and refilled from Access on start; before, the first new column made every write to an older mirror fail.
- **Invoice lines and payments are linked to their invoice in Access** (`fk_invoicelines_invoice`, `fk_invoicepayments_invoice`, added by the invoice tables step; skipped with a message if rows of no invoice exist). The Database Changes tool also no longer records an older version number over a newer one.
- **Old e-mail links:** the retired password-derived signing key is only accepted for links that expire before 2026-12-01, so a cracked password cannot be used to forge new Accept/Decline links.
- **Follow-up answer page:** one link stores at most five answers an hour (HTTP 429 after that), so a forwarded link cannot flood the office with alert e-mails. Needs the follow-up site redeployed (`npm test` passes; not deployed).
- **Parts:** two saves at once of the same part make one part, like contacts.
- **`/health` shows how long the oldest waiting queue row has waited** (`queue.oldest_pending_minutes`) and says "attention" once it passes `QUEUE_STALE_MINUTES` (default 30). A sync thread that is alive but cannot reach Access no longer looks healthy.
- **Sign-in tokens are kept out of the log:** `token=`, `login_token=` and `key=` values in logged URLs are replaced with `***` (console and `hub.log`).
- **Database Changes tool:** it checks again that nobody has opened the database right before the backup (the YES prompt can wait), will not copy the backup back over a file someone has open (it says where the backup is), and does not fail on a time-off status ID already taken (it names the one to add by hand).
- The dashboard session key is now a random key kept in `hub_session.key` beside the queue database, no longer derived from the password, so a captured cookie cannot be used to guess the password offline. Everyone signs in once after the update; e-mail Accept/Decline links sent before it keep working for their 7 days.
- Mailbox passwords are never locked with the key printed in the source any more: without Windows encryption they need `DASHBOARD_SECRET` or a dashboard password (the key file), otherwise the save answers 503 with a plain message. Values saved by older versions still read.
- The Users page, its list API and its CSV/Excel export no longer carry any worker's stored password: only whether one is set (shown as dots). A card invoice refuses a negative card fee percentage or fixed fee.
- Removed the hard-coded worker PIN list from `Timesheet/db.py` (it re-seeded PINs on every start).
- Owner dashboard with no `DASHBOARD_PASSWORD` now answers only to this PC; other machines are refused until a password is set.
- CSV exports prefix text starting with `=`, `+`, `-` or `@` with `'` so Excel cannot run it as a formula.
- A save conflict no longer overwrites the cached part/contact with an older Access copy.

### Parts module (not yet released)
- Hardware price sheet (the workbook's Hardware Price tab): the Parts page has a Hardware price sheet button that opens a printable PDF of every active Hardware part that has a sales price (SKU, manufacturer part number, colour, name, weight, dimension, sale price), also as CSV or Excel at `/api/dashboard/parts/hardware-price-sheet?format=`. Parts without a price are left off, and the part Notes are never printed. `tools/load_hardware_prices.py` fills blank SalesPrice and Weight in T_Parts from the workbook sheet (dry run by default, never overwrites a value).

#### Added
- **Parts module (Parts page).** List, card, add/edit/discontinue/delete, documents, picture, and a price list with CSV / Excel / PDF export. CBF part numbers are generated per part type (Tubelite rule included). Finishes are read from `DnM DB.accdb` (read-only, path `DNM_DB_PATH`, last cached list used if it is unavailable). No database change.

### Purchasing module (not yet released)
- The purchase PDF now matches the client's own Access report: centred title, D&M Fabrications logo, Doc. No. / Job Name / Doc. Date / Fr. Terms / Pay. Terms / Exp. Date block, Vendor and Ship To blocks with Phone / Fax / Email, a lines grid with Part # (the vendor's number), FN. (finish code), Unit Price, Qty., UOM and Extended Price, a notes box, the total and "Page x of y". Dates print as m/d/yyyy. Exp. Date shows the document's Required date.

#### Added
- **Purchasing page.** List of every purchase document (quote requests, purchase orders and the six vendor document types) with type chips, filters, sort and CSV / Excel / PDF export; goods-received records from the inventory app are hidden unless asked for and are read-only. Card with header, part lines (part picker fills unit and price), live total, attachments, Close / Reopen, guarded delete and a printable PDF filed as `<Vendor Documents>\<vendor>\<type folder>\<yyyymmdd> - <number> - <job>.pdf`. PO and QR numbers are generated (`PO<yy>NNNN`, never below Access's own counter) and checked for duplicates. Reads and writes `T_PurchasingDocs`, `T_PurchaseDocDetails` and `T_PurchaseDocAttachments`; the line set is saved in one Access transaction. No database change. New settings `PURCHASE_DOC_DIR_OVERRIDE` and `VENDOR_DOC_DIR_OVERRIDE` (tests and scratch only).

### Invoice module (not yet released)
- Install Cover and Crate Labels sheets (the workbook's Install Cover and Crate Labels tabs), from an invoice's own data: the Install cover button prints the customer and project block (order date = the job's first payment, ship date and the six specification lines plus INSTALLED BY left to write in) with the openings listed from the invoice lines; the Crate labels button asks how many crates (1 to 30) and prints one page per crate with four identical shipping labels (logo, company address, ship-to, "Crate No. n of m - project"). Filed beside the invoice as `... - Install Cover.pdf` / `... - Crate Labels.pdf`.
- Quote and Packing Slip sheets (the workbook's Quote and Packing Slip tabs): on an invoice, the Quote button prints the same lines with the job number as the quote number, freight and tax as TBD, the subtotal as the total, "Quote validity 15 days" and the ACH form; the Packing slip button prints quantities and descriptions with a CRATE NO column to write in and the ship date (the day it is printed), no prices. Each is filed beside the invoice PDF as `... - Quote.pdf` / `... - Packing Slip.pdf`.

#### Added

- **Invoice PDF follows the client's workbook** (`Invoice_Temp NEW.xlsx`): logo and tagline, boxed invoice-number / date / ship via / freight terms and bill-to / ship-to blocks (dates as MM-DD-YYYY), ruled lines grid with QTY / DESCRIPTION / PRICE (EA) / SUBTOTAL, the terms text, the totals block, payment note, "Invoice validity 15 days", company contacts, then the ACH form (with the voided-check box) and, on a card invoice, the credit card form with card-type boxes. New file `static/invoice_logo.png` (the workbook's logo). The Access front end has no invoice report, so the workbook is the only source.
- **Invoices page.** Deposit, final and credit card invoices for a job: list with type chips, search by field, status and date filters and CSV / Excel / PDF export; card with lines typed in the Hub, live totals (deposit = half the subtotal, freight = cost x (1 + mark-up), typed sales tax, card fee = fixed + percent rounded up, less previous payments), the job's payments and balance, "deposit from job" and "final / card from deposit", Draft / Issued / Paid / Void with issued invoices locked, and a printable PDF (with blank ACH and card authorization pages) filed as `<Invoice Documents>\<customer>\<yyyymmdd> - <invoice no> - <project>.pdf`. The invoice number suggestion (highest number + 1) can be switched off. No payment methods, and no card or bank details are ever stored.
- **Database change: new tables.** `T_Invoices`, `T_InvoiceLines`, `T_InvoicePayments`, the pick-lists `T_Invoice_ShipVia` (8 values) and `T_Invoice_ShipTerms` (3 values) behind the card's Ship via and Freight terms boxes, a `T_Directory` row "Invoice Documents" and invoice settings in `T_Hub_Settings` (card fee 3.4 % + $0.30, freight mark-up 15 %), added once by the Database Changes tool (`Upgrade-Database.exe`, no Python needed: its new step "Invoice tables" has the usual preview, backup and undo), or by `add_invoice_tables_to_access.py` (see `INVOICE-TABLES-README.md`). New setting `INVOICE_DOC_DIR_OVERRIDE` (tests and scratch only).

#### Fixed
- Signing in with a blank user name or password no longer gives a server error; it is a wrong login.
- **A just-saved invoice number is refused at once.** The duplicate check also uses the numbers this Hub saved in the last 30 seconds, so two saves a moment apart (or at the same time) cannot both take one number while Access still hides the first commit.

### 1.6.25 (update module: `exe` + `resources`, requires 1.5.0 or later; database change: run the Database Changes tool once for Contact documents; includes everything in 1.6.24)

#### Added
- **Contact documents.** The Contacts card is split into Notes | Documents: add (drag and drop or button, progress bar), view, download and delete documents per contact. Files live in the folder registered in Access `T_Directory` as "Contact Doc Attachements" (`Z:\Database\Documnts\Contact\<ContactID>\`); rows live in the new Access table `T_ContactDocAttachments`, created by the Database Changes tool (schema version 11). Endpoints `GET/POST /api/dashboard/contacts/{id}/documents`, `GET .../documents/{doc_id}/download` (`?inline=1` for pdf/png/jpg/gif/txt/csv only), `DELETE .../documents/{doc_id}`; 25 MB limit, allow-listed extensions, path-traversal safe (`contact_documents.py`). Without the table the box shows "Documents need the database update" and everything else works.
- **One Export menu everywhere, CSV / Excel (.xlsx) / PDF** (plus IIF for the two timesheet-line exports): 12 menus across the dashboard and Timesheet app. New `export_formats.py` (openpyxl, reportlab); every export endpoint takes `?format=csv|xlsx|pdf`; `POST /api/dashboard/export/render` and `POST /api/timesheet/export/render` render the table the screen shows. PIN and password columns are left out of PDFs. CSV bytes are unchanged (golden-file tests). New libraries: openpyxl, reportlab, python-multipart (`requirements.txt`, `hub.spec`).
- **Clock page:** default date range, quick range buttons, a summary line and an honest empty state that names the range.
- **Clock:** a repeat clock-in/out asks before replacing the earlier punch; every punch is kept in a history shown in the clock logs. A second punch that would replace the day's clock-in (or clock-out) now gets HTTP 409 `punch_exists` and a Keep / Replace dialog (Timesheet app, sign-in page Clock tab); Replace repeats the request with `confirm_overwrite`. New append-only table `clock_punch_log` in the timesheet database (created on start-up, no Access change; an audit trail only, hours still use the single effective value), history chip and panel on the Clock log, My clock log and the dashboard Clock page, `GET /api/timesheet/clock/history` and `GET /api/dashboard/clock/history`.

#### Changed
- **QuickBooks .IIF matches the client's real QuickBooks** (a file the client imported successfully): employees are written as `First Middle Last` from their Access contact (`Emanuel H Ivy`), not `Last, First`; the payroll item column is `Hourly` (`IIF_PAYROLL_ITEM`); a name that cannot be built from the contact is written as stored and listed in the `X-IIF-Warnings` header; `IIF_EMPLOYEE_NAMES` in `hub.env` overrides a name. Both exports (`/api/timesheet/export.iif`, `/api/dashboard/timesheets.iif`).
- **QuickBooks .IIF layout retuned to the owner's real QuickBooks sample** (`Timesheet/iif.py`; fixture `Timesheet/tests/fixtures/free_timesheet_template.iif`): no TIMERHDR lines, `HDR` block `QuickBooks Pro / Version 20.0D / Release R1`, fields quoted only when they hold a comma or double quote, employee as `Last, First`, DURATION as decimal hours (`7`, `7.5`), BILLINGSTATUS 1 for customer-project (FAB) jobs else 0. hub.env switches: `IIF_EMPLOYEE_FORMAT` (`last_first` | `as_stored`), `IIF_DURATION_FORMAT` (`decimal` | `hhmm`), `IIF_BILLING_STATUS` (`auto` | `0` | `1`).
- **PDF exports are limited to 1,500 rows** (HTTP 413 "Too many rows for PDF; export Excel or CSV"); Excel allows 200,000 rows.
- Timesheet app: the "submit your week" button blinks on Thursday and Friday only.
- Quotes page: the Reply-To and alert-recipient blocks are replaced by a link to the Email page (the settings and API are unchanged).
- Fine-tune pass: tap targets, narrow-width overflow, contrast of muted text, control heights.

#### Fixed
- The owner admin session can now use the Timesheet app exports (it answered 401 before).
- PDF generation is faster (cell wrapping is memoised).
- Fixed: the .IIF export no longer includes days outside the chosen date range (a custom range that ended or started mid-week used to pull in the rest of that week).

### 1.6.24 (update module: `exe` + `resources`, requires 1.5.0 or later; no database changes; includes everything in 1.6.23)

#### Changed
- **One Export button.** The dashboard Timesheets view and the Timesheet app each show a single "Export" button that opens a menu with CSV and QuickBooks (.IIF) choices, replacing the separate Export CSV and .IIF (QuickBooks) buttons (`dashboard.html`, `timesheet.html`; tests `access-hub/test_export_menu.py`, `Timesheet/tests/test_timesheet_export_menu.py`). The export endpoints are unchanged.
- **Fixed:** the Previous / Next buttons under the time-off request history covered the last row.

### 1.6.23 (update module: `exe` + `resources`, requires 1.5.0 or later; no database changes)

#### Added
- **Contacts: per-field search** (company, name, email, phone, city on `GET /api/dashboard/contacts`), **Pipeline | Datasheet views** (pipeline = cards in columns by contact type; datasheet = Quotes-style grid with row numbers and a "Showing 1-50 of N" footer), a map button (Google Maps in a new tab) and `GET /api/dashboard/contacts/summary`.
- **Dashboard sidebar: corner pin toggle and draggable width** (keyboard-operable separator, pinned only, not on narrow screens).
- **Dashboard Projects page** (Jobs, Job hours, Project status moved below Timesheets) and a **Time-off requests** view on the Timesheets page (history sorted by first day).
- **QuickBooks .IIF export** of timesheets: `GET /api/dashboard/timesheets.iif` and `GET /api/timesheet/export.iif` (Timesheet app export menu: CSV | IIF; `Timesheet/iif.py`).
- **Email test-mode banner** and an "alerts when a customer answers go to" line (`GET /api/email/mode` returns `test_redirect`, `email_enabled`).
- **Timesheet app:** Friday "submit your week" reminder.

#### Changed
- All on-screen times use the viewer's own timezone; reminder sending stays on Chicago business hours; alert emails print the UTC offset.
- Timesheet Self view is scoped to the viewer's own rows.

#### Fixed
- Timesheet export menu showed a duplicate entry.

#### Tools (not in the package)
- `access-hub/tools/import_pto_history.py` and `deploy/installer/delivery/IMPORT-PTO-HISTORY.md`: one-off importer for previous years' time off, available on request.

### 1.6.22 (update module: `exe` + `resources`, requires 1.5.0 or later; no database changes)

#### Added
- **Contacts module on the owner dashboard** (Contacts tab, API `/api/dashboard/contacts`; `contacts_rules.py`, `contacts_access.py`, `contact_routes.py`, a `contacts` mirror table with refresh in `mirror/`). A Quotes-style card views, edits and creates contacts. Writes go straight to `T_Contacts` (Tax Status is read-only). A hard delete is refused while any of about 37 Access or Hub places still reference the contact.
- **Timesheet Clock log tab shows a date range** with week and employee filters (`GET /api/timesheet/clock/log` returns `from`, `to`, `rows`, `week_totals`).
- **Timesheet Admin view / Self view switch** for elevated roles.
- **Time-off request history** on the dashboard (`GET /api/dashboard/pto/requests-history`).
- **Quotes follow-up: "Customers' replies go to"** (Reply-To) shown and editable in the follow-up settings (`reply_to`, `sender_profile_id`; the settings reply also carries `replies_go_to`). `mailer/sender.py` falls back to the system `reply_to` setting.

#### Changed
- Paid hours are rounded to the nearest 15 minutes per day.
- Logged hours can no longer exceed clocked hours; a save that would add hours beyond the clocked time is refused (422). `TS_LIMIT_LOGGED_TO_CLOCKED=0` in `hub.env` turns the rule off (default on).
- Spacing, control-height and alignment polish across the dashboard, Timesheet and shared CSS (`hub.css` tokens); narrow-width layout fixes.

### Added
- Documentation set under `docs/` (rewritten 2026-11-20 for 1.6.25): architecture (C4 + arc42), data architecture, integrations and dependencies, **16** architecture decision records (0013–0016 are new), functional overview, security and threat model (known gaps S-0…S-22), access control and roles, data privacy, generated API reference (221 endpoints), configuration reference, backup and disaster recovery, monitoring and alerting, testing strategy, development guide, deployment and release, roadmap and technical-debt register (R-0…R-37), glossary.
- `access-hub/tools/gen_api_reference.py` — generates `docs/api/API-REFERENCE.md` from the live route table; `--check` fails when the committed file is stale.
- `SECURITY.md` and `CONTRIBUTING.md` at the repository root.

### Changed
- `README.md`, `access-hub/README.md`, `Timesheet/README.md`, `deploy/installer/README.md`, `docs/RUNBOOK.md` and `docs/NETWORK_SETUP.md` updated to match the current system.

### Fixed (test sweep, 2026-11-02; each has a test that failed before the fix)
- **PTO: the manager's PTO tab and the worker's own page disagreed.** Timesheet hours are stored under the worker's login name, but the manager's tab looked the person up by their Access roster name, so any person whose two names differ showed fewer hours worked, and a lower Earned / Available figure. Hours are now summed over every name the person's timesheet can be under (`pto._timesheet_names`).
- **PTO: the supervisor's list of time-off requests offered one person under two names** (the login and the roster name). Requests now carry the roster name for the worker filter.
- **PTO: a request the worker revoked read "by <the approver>"** on both PTO screens, as if the manager had revoked it. It now reads "revoked by <who revoked it>".
- PTO screens printed "÷ 2000" as fixed text; they now show the policy's real divisor (`PTO_Accrual_Base_Hours`). The manager's PTO tab no longer lets a slow reply for one person overwrite the person just picked, and shows the error instead of "undefined is not in the PTO tracker".
- **Timesheets > Week opened on a week that has not happened yet.** Approved future time off creates timesheet rows in future weeks, and the console chose the newest week with any row. It now picks the latest week up to the current one (a week asked for by date is still honoured).
- **Follow-up emails could go out with buttons that can never work.** When the hosted page address is set but `FOLLOWUP_SECRET` is missing from `hub.env`, the links were signed with the Hub's own key and the page showed "link not valid". Scheduled follow-ups are now held (schedules untouched, one log line) and "Send Now" explains why it refuses, until the key is added.
- `tools/gen_api_reference.py` had a string split over two lines (a syntax error), so the API reference could not be regenerated or checked; the reference is regenerated (198 endpoints). `mailer/sender.py` used `Any` without importing it.

### Known issues recorded (not fixed here)
- Timesheet admin password in the bundled seed is the workbook default — [Security S-0](docs/security/SECURITY.md#7-known-gaps-and-accepted-risks).
- Worker API writes are unauthenticated until `REQUIRE_WORKER_AUTH=1` — S-1.
- `deploy/backup.ps1` omits `timesheet.db` and `hub.env` and targets the repo layout — S-11.

## 2026-10-12 — 1.6.3: Do Not Contact page, year filter, blank CSV cells, new follow-up wording (update module only)

Update module **1.6.3** (`exe` + `resources`, requires 1.5.0 or later). Includes everything in 1.6.2.

### Added
- **Quotes: Do Not Contact.** New `Do_Not_Contact` column at the end of `T_Inquiry` (1 = do not contact, 0 = normal). A "Do not contact" button on the selection bar and in the quote window takes quotes off the working list and stops their reminders; the **Do not contact** tab lists them, and **Restore to quotes** puts them back. A customer who answers "Please do not follow up again" is flagged the same way. Active-list counts and the CSV export leave them out unless that tab is open.
- **Quotes: Year filter** (by inquiry date, with counts).
- The Database Changes tool adds the `T_Inquiry` columns (`Customer_Response_A/B/Date`, `Do_Not_Contact`) and sets `Do_Not_Contact` to 0 on existing quotes; `manual_changes.sql` has the same statements. Without the column the Hub keeps working: the Do Not Contact button explains what to add.
- New default wording for the customer follow-up email (subject, body, buttons, footer). Only a template nobody has edited is replaced.

### Changed
- CSV exports leave nothing-entered cells blank instead of 0 (timesheet day columns, line total, clocked total; quotes export). The timesheet export column "Access contact id" is now **Employee ID**.

### Fixed
- Outlined buttons (Hub "Disable reminders", Timesheet "Export CSV" and similar) were drawn dark-on-dark by the 1.6.2 polish layer and could not be read. Only solid-blue buttons get the gradient now.

## 2026-10-11 — 1.6.2: customer replies reach Access, UI polish (update module only)

Update module **1.6.2** (`exe` + `resources`, requires 1.5.0 or later).

### Added
- **Customer answers are written to Access.** When a customer answers a follow-up email, the Hub fills `Customer_Response_A` (the answer), `Customer_Response_B` (reasons and note) and `Customer_Response_Date` on the inquiry. Answers that settle the quote also move `Inquiry_Status`, but only while it is still "Quote Submitted": cancelled → Project Cancelled, bought elsewhere / awarded to another contractor → Project Lost, revise → Quote Progressing. A locked or unreachable Access database never loses the answer.
- The "Customer replied to quote" alert email now shows the project name and customer name.
- UI polish layer (`hub-polish.css`) and motion layer (`hub-motion.js`, Framer Motion `motion` 11.18.2 vendored in `static/vendor/`) on the Hub dashboard and the Timesheet.

### Fixed
- Dashboard stat tiles flashed on every live refresh (their entrance animation replayed). They now animate once per page load.
- Script and style links carry a version number, so UI edits show without a hard refresh.

## 2026-10-11 — 1.6.1: job list fixes, quotes page corrections (installer + update module)

Full installer `AccessHub-Setup-1.6.1.exe` and update module **1.6.1** (`exe` + `resources`, requires 1.5.0 or later; it also applies over an installed 1.6.0 or an earlier 1.6.1 build). Everything in 1.6.0 is included.

### Fixed
- **Quotes: the reminder counters and the master switch were wrong.** The page read `active_series` / `master_switch` at the top level of the summary, but the API nests the counters under `kpis` and calls the switch `master_enabled`. So Active / Due soon / Sent today / Stopped always showed 0, the engine always read "Reminders Paused", and "Pause All Reminders" could never be pressed. Now correct, and a Paused counter was added.
- **Quotes: the status filter now reads like Access.** It lists every status in `T_InquiryStatus` in Access's order (1 To be Contacted … 13 No Response), including ones nobody uses yet (count 0), plus "(No status)" for quotes whose status is blank or 0. The Source filter follows `T_InquirySource` the same way. Counts refresh with the live update (the lists used to be built once and never updated). Filters now use the Access IDs.
- **Job list:** a switch-off of five or more jobs that is over half the list used to be blocked forever; it now needs the same Access answer on two consecutive reads (about 1-2 minutes), so finished jobs leave the workers' list. (`job_sync.py`)
- **Installer seed:** `deploy/installer/clean_seed.py` strips developer test data (test jobs, change requests, lockouts, test punches, the shared signing key) from the bundled timesheet roster and syncs its job list to the backend. (`make-seed.ps1`)

### Changed
- **Bi-weekly is the default reminder frequency** (bulk enable window, per-quote panel, and the API when none is given).
- **Search bars, the "N selected" action bar and table column headers stay pinned** while a long table scrolls (Quotes, Queue, Timesheets, Clock, Inventory, Users, Email, Notifications). On a screen narrower than about 1100 px the headers do not pin, and bars that would take over 40% of the window scroll normally.
- **Console job list:** jobs Access no longer lists and nobody ever booked hours to are hidden by default ("Show N unused retired" shows them); they are labelled "Retired: not in Access now".
- Go-live checklist and client install guide describe the quote follow-up emails.

### Packaging
`package-delivery.ps1 -NoBackend` builds the delivery folder and zip without the 270 MB database (the client keeps its own file and setup upgrades it in place). 1.6.1 was packaged this way.

### Tests
Every inline script in the console and timesheet page is now syntax-checked by the suite, and the reminder summary contract between API and page is covered.

## 2026-10-11 — Update module 1.6.0: quotes bulk actions, hosted follow-up page, live statuses

Update module **1.6.0** (`exe` + `resources`, requires 1.5.0 or later). Backend logic changed, so it carries a whole new `access-hub.exe`.

### Added
- **Quotes:** row checkboxes in the Pipeline and Datasheet views, select-all and "select all N matching", and bulk enable / pause / resume / disable of follow-up reminders (`POST /api/inquiries/reminders/bulk-action`, `GET /api/inquiries/ids`).
- **Live statuses:** `POST /api/inquiries/refresh` re-reads `T_Inquiry` from Access (throttled to once per 20 s); the Quotes page calls it on open and about every 30 s while it is showing.
- **Customer answer alert:** a `customer_quote_response` email rule; set its recipient on the Email page.
- **Hosted follow-up page** (`followup/site`, Netlify): customers answer on the hosted page and the Hub collects the answers outbound (`mailer/followup_pull.py`), so the Hub PC is never exposed to the internet. Links are signed with a dedicated `FOLLOWUP_SECRET`; collection needs `FOLLOWUP_PULL_KEY`. New Users-tab status line shows whether the link works.
- **Timesheet console:** logged vs clocked hours per worker, with daily subtotals, in the multi-worker view.
- `docs/GO-LIVE-CHECKLIST.md` for the client; `docs/CLIENT-MEETING-QUESTIONS.md`.

### Changed
- Unknown jobs / service items on a timesheet line are now **parked for review** instead of being created in Access. Set `TS_AUTO_PROVISION=1` to restore the old automatic creation.

### Removed
- Bank hours: the recall endpoint (`POST /api/timesheet/week/recall-bank`), the bank balance in the week data, and their tests. Bank/Pay status values still round-trip to Access.

### Fixed
- **Updater rollback** (`deploy/installer/hub_update/orchestrator.py`): when a new version failed its health check, the rollback tried to overwrite the exe while the new exe was still running, which Windows refuses, and it still reported "rolled back". It now stops the service first, restores, restarts, and reports honestly if the restore failed. Found by the 1.6.0 sandbox test. A module cannot replace the updater itself, so a client's existing `hub-update.exe` keeps the old behaviour until the next full installer; the 1.6.0 module was proven healthy in the sandbox so the rollback path is not expected to be needed.

### After applying
Add `FOLLOWUP_SECRET` and `FOLLOWUP_PULL_KEY` to `hub.env` and restart the service; set the follow-up page address on the Users tab. See the go-live checklist.

## 2026-10-08 — Job sync, inquiries, email and reminders

Update module **1.5.0** shipped job sync and the inquiries module together; the client was on 1.4.1. The email and reminder work landed in the same commit (`c7df744`); which module carried it is not recorded.

### Added
- **Job sync:** the worker timesheet job list follows Access's saved query `Q_JobList` on every mirror refresh (`job_sync.py`). Jobs added in Access appear; jobs dropped are switched off without touching booked hours; an empty read changes nothing; a pass that would switch off ≥ 5 jobs and over half the list is refused.
- **Inquiries module:** inquiry pipeline from Access (`T_Inquiry` and lookups) in the mirror, search/filter/detail/CSV export in the console.
- **Email service:** durable outbox, SMTP/console/fake providers, exponential backoff (1 m · 5 m · 30 m · 2 h), DPAPI-encrypted secrets, per-event rules, sender profiles, templates, test-mode redirect.
- **Follow-up reminders:** per-inquiry series with frequency, max count, business-hours window (America/Chicago), per-sender daily caps, stop-on-status-change, do-not-contact list.
- **One-click decisions:** signed Accept/Decline links in admin emails for timesheet change requests and PIN resets.
- Console: change-request and PIN-reset review, employee and job views, timesheet range and reconcile views.

### Changed
- Console "jobs" view is read-only; business data stays owned by Access.

## 2026-10-05 → 2026-10-06 — Unified login, timesheet module, database upgrade tooling

Installer **1.2.1** fixes landed on 10-05; **1.3.0** was built and shipped on 10-06. Installers 1.4.0/1.4.1 and modules 1.3.0/1.4.0/1.4.1 exist in `dist/`; their individual contents are not recorded in the history.

### Added
- **Unified sign-in** (`/login`): one form routes the owner to the console and a timesheet employee to their timesheet.
- **Timesheet module** (`Timesheet/`): weekly grid, clock terminal, reports, change requests, importer from the legacy `.xlsm` (138 tests today).
- **Timesheet write-through to Access** with background verification and a read-only reconcile report; clock-day and week upserts; migrations 001–009.
- **Database upgrade tooling:** previewable, backed-up, self-verifying `hub-db-upgrade.exe` and standalone `Upgrade-Database.exe`; client change list.
- Root README with architecture diagrams and screenshots; installer 1.2.1 fixes (`InstallDelete` paths, stale overlay and old web bundles cleared on install).

### Fixed
- Frozen-exe template lookup (a module using `__file__`-relative paths returned 500 once packaged) — found only by running the built exe.

## 2026-09-19 → 2026-09-20 — Packaged installer and update modules

### Added
- **Packaged installer** (Inno Setup + PyInstaller + NSSM): one `Setup.exe`, bundled Python, silent ACE driver install (only if none registered), first-run wizard, service registration, firewall rule, post-install health verification, client install guide.
- **Readiness page** that blocks on `[FAIL]` before anything is touched.
- **Network-share handling:** mapped drive → UNC, optional share login via `nssm ObjectName`, local lettered drives kept as-is.
- **Worker URL pinning:** detected LAN IPv4 written as `PUBLIC_APP_URL`; editable from the dashboard.
- **Timesheet roster seed** copied into a fresh install only when the target is missing or empty.
- **`.hubpkg` update modules:** manifest model, SHA-256 and version verification, snapshot/restore, atomic apply, forward-only migration ledger, service control, health-check, automatic rollback, `pack-module.ps1`, resource overlay (`HUB_RESOURCES_DIR`).

### Fixed
- Service never started: wrong env-var names (`DB_PATH`, `MIRROR_DB_URL`), `ProgramData` folder name mismatch, leftover service registration blocking `nssm install`.
- Data directory passed as a quoted CLI argument split on spaces — now `HUB_DATA_DIR`.
- **Access Database Engine installed twice corrupted itself** (a real 2-hour client failure) — now installed once, only if absent, `/quiet`; `-RequireDriver` guards the build.
- Wizard forced a UNC on a local `Z:` drive and saved `\\` as the database path.
- QR code encoded `localhost`.
- `VERSION` written with a BOM broke every version check.

## 2026-09-06 — One-port deploy and first client install

### Added
- Hub serves the worker app (built Expo bundle) at `/`; dashboard QR for onboarding a device; same-origin default URL.
- PowerShell install path: `install.ps1`, `package-client.ps1` (refuses to zip unless secret scan, parse, CRLF and a clean import of the staged Hub pass), service-account support.
- Business and risk analysis; deploy-readiness assessment; runbook; manual test plan.
- Operations console rebuilt (health pills, sync drill-down, user administration, Chicago BiFold branding).
- Project parts served from Access; the app's last tie to the hosted backend removed.

### Fixed
- A share blip permanently killed the sync and mirror threads — daemons now survive any Access error.
- TCP 8000 never opened by the installer; health now verified over the LAN, not only loopback.
- `POST /api/mirror/refresh` required console auth.

## 2026-09-05 — Auth moves onto the Hub

### Added
- Hub-owned PIN hashing (PBKDF2, silent migration from legacy hashes) and login lockout; mobile login against `T_AppUsers`; admin creates users and resets PINs; queue retention tool; today-count endpoints; requisitions recorded as fully-pulled MTO documents.

## 2026-09-03 → 2026-09-04 — Access gateway rebuild, phases 0–5

### Added
- **Phase 1:** read mirror (SQLite/WAL) served from MS Access; parts, projects, images.
- **Phase 2:** all writes through the queue; device-side offline outbox.
- **Phase 3:** automatic sync; bad rows parked in `needs_review`, never blocking.
- **Phase 4:** dashboard becomes an operations console with authentication.
- **Phase 5:** `/health`, rotating file logs, deployment scripts, runbook.
- End-to-end tests against a real Access copy, with a guard against the live database; per-column fill verification.

### Fixed
- Document dates stored date-only so Access filters work; part images matched by vendor part number too.

## Baseline

`ee28fe7` — `chore: baseline commit of existing codebase` (Google Sheets backend and Expo app).
