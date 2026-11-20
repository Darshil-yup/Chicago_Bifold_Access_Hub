# Glossary

Terms as used in this codebase and by the client. Business terms come from Chicago BiFold's Access database; technical terms are the
project's own.

## Business terms

| Term | Meaning |
|---|---|
| **CBF part number** | Chicago BiFold's own part identifier (`T_Parts.CBFPartNumber`), e.g. `CBF-101GL-DB`. Distinct from the vendor's part number. |
| **Requisition** | A worker pulling parts from stock for a project. Recorded as a fully-pulled (Closed) MTO document. |
| **Receiving** | Parts arriving from a supplier against a project. Written to `T_PurchasingDocs` / `T_PurchaseDocDetails`. |
| **MTO (make-to-order)** | A requirement for parts a customized order needs. Written to `T_MTODocs` / `T_MTODocDetails`; an open MTO is a requirement, a pulled one is closed. |
| **Inventory / cycle count** | A physical count of a part, written to `T_InventoryLog`. |
| **Project** | A customer job in `T_ProjectManagement`; `Project_Status` codes 1–20 (Estimating … Shipped). Codes 7–18 count as *active* by default. |
| **Job** (timesheet) | What hours are booked against: a released project, or a shop bucket (Administrative, Overhead, Time Off). Comes from the Access saved query `Q_JobList`. |
| **Job type** | `FAB` fabrication · `OVHD` overhead · `ADM` administrative · `PTO` time off · `DMA` — selects which service items a worker is offered. |
| **Service item** | A task category within a job type (e.g. Fabrication, Crating, Loading). |
| **Bank / Pay** | Legacy timesheet line status from the Excel workbook: *Bank* = hours banked rather than paid, *Pay* = a recall. **The bank-recall feature was removed in 1.6.0**; the values still round-trip to Access so old rows are unharmed. |
| **Clock-in / clock-out** | A punch. One row per employee per day; lunch (0.5 h) is deducted unless `no_lunch`. |
| **Employee week** | One employee's timesheet for one Sunday-start week; key `EmpID_YY_WK` in Access. |
| **Inquiry** | A sales enquiry in `T_Inquiry`, tracked through statuses; the reminder feature follows these up. |
| **Follow-up series** | A scheduled run of reminder emails for one inquiry. |
| **Do-not-contact** | An address reminders must never be sent to. |
| **Hub PC** | The one always-on Windows PC that runs the service. |
| **Worker app** | The phone/tablet app for requisition, receiving, MTO and inventory. |
| **Console / dashboard** | The owner's browser interface at `/dashboard`. |
| **Owner / admin** | The person who runs the console. In code the owner username is a constant. |
| **Quote / inquiry** | A sales enquiry in `T_Inquiry`, followed up by email until it is won, lost or cancelled. The console calls the page *Quotes*. |
| **Follow-up (reminder) series** | The schedule of reminder emails for one quote: frequency (bi-weekly by default), count, next due, active / paused / stopped. |
| **Customer answer** | One of nine choices a customer makes on the hosted page (remind me later, on hold, bought elsewhere, awarded to another contractor, do not follow up, revise, still evaluating). |
| **Do Not Contact** | A flag on an inquiry (`Do_Not_Contact`) and a suppression list that stop reminders; set when a customer asks not to be followed up. |
| **Weekly sign-off** | A worker *submits* their timesheet week; submitting is final and locks it. A manager can *reopen* (`returned`) or *unlock* a past week. Recorded in `T_Timesheet_Weeks`. |
| **Access level / role** | The table of what a role may view or edit on a resource, on one's own and on others' records (Employee, Supervisor, Accountant, Sales, Data Entry, Admin), plus per-worker overrides. |
| **Admin unlock** | The shared password that gives a timesheet worker's session the `admin` role. Stored as a hash; the shipped seed still carries the workbook's default. |
| **Logged vs clocked hours** | Logged = hours a worker books to jobs; clocked = the punches. Logged may not exceed clocked (default rule). |
| **Paid hours** | Clocked time plus paid time off, rounded to the nearest 15 minutes per day (`Paid_Hours`). |
| **PTO / sick / accrual** | Paid time off earned by years of service (10 h per year, cap 120 h, divisor 2,000 h); sick leave 16 h per year after 90 days; rules in `T_Timeoff_Policy`. |
| **Contact** | A person or company in `T_Contacts` (customer, vendor, employee, job site). The Contacts module edits them; `Tax Status` is read-only. |
| **Contact document** | A file attached to a contact, stored on the share and listed in `T_ContactDocAttachments`. |
| **Draft (inventory)** | A count saved for review but not yet submitted; held in the queue with status `draft` and never synced until submitted. |
| **Rack** | The grouping of inventory counts by shelf; the app shows one tab per rack. |
| **IIF** | QuickBooks' import file format; the Hub exports timesheet lines as `.IIF` in the owner's own layout. |

## Technical terms

| Term | Meaning |
|---|---|
| **Access / ACE** | Microsoft Access, reached through the *Access Database Engine* ODBC driver (64-bit). |
| **`.accdb`, `.laccdb`** | The database file, and the lock file Access creates beside it while open. Every user needs Modify rights on the *folder*. |
| **System of record** | The authoritative copy. For business data and timesheet hours: Access. |
| **Hub** | The FastAPI service in `access-hub/`; the single gateway to Access. |
| **Queue** | `pending_transactions` — durable SQLite table of work not yet in Access. |
| **Mirror** | `mirror.db` — disposable read copy of parts, projects and inquiries. |
| **Sync / auto-sync** | Draining `pending` rows into Access, on a timer or on demand. |
| **Write-through** | Pushing a timesheet/clock save to Access immediately instead of waiting for the timer. |
| **Reconcile** | The read-only comparison of `timesheet.db` against Access. |
| **`pending` · `synced` · `needs_review` · `discarded`** | Queue row states. *needs_review* = parked for a person; never blocks other rows. |
| **Permanent / transient failure** | Permanent (unresolvable name, unknown type) parks the row at once; transient (lock, unreachable) retries up to `SYNC_MAX_ATTEMPTS`. |
| **`client_txn_id`** | The idempotency key a device mints once per submission and reuses on every retry. |
| **Supersede** | A newer timesheet/clock save deleting the older *pending* queue row for the same week/day. |
| **Outbox (device)** | The phone's durable local queue of unsent submissions. |
| **Outbox (email)** | `email_outbox` — messages awaiting delivery. |
| **Fail-soft** | An operation that logs and swallows its own errors so it cannot break its caller (notifications, verification). |
| **Staged enforcement** | Issuing a credential before requiring it, so rollout cannot lock users out (`REQUIRE_WORKER_AUTH`). |
| **PBKDF2** | Salted, iterated password hash used for PINs. |
| **HMAC token** | A value signed with a server secret; verified without server-side session storage. |
| **DPAPI** | Windows Data Protection API; encrypts the SMTP password to the machine/account. |
| **NSSM** | Non-Sucking Service Manager; wraps `access-hub.exe` as a Windows service. |
| **Inno Setup / PyInstaller** | Builds the installer / freezes Python into `access-hub.exe`. |
| **`.hubpkg`** | A versioned update module applied by `hub-update.exe`, with snapshot and rollback. |
| **Overlay** | Loose files (`HUB_RESOURCES_DIR`, `WEBROOT_DIR`) that take precedence over the frozen bundle so content can be updated without a new exe. |
| **Frozen** | Running as the PyInstaller-built exe rather than from source; file paths behave differently. |
| **WEEKNUM(…,1)** | Excel's week numbering: Sunday start, week 1 contains 1 January. Not ISO 8601. |
| **ADR** | Architecture decision record — see [adr/](architecture/adr/README.md). |
| **C4 / arc42** | Diagramming and documentation structures used in the architecture document. |
| **RPO / RTO** | Recovery point / recovery time objective: how much data, and how much time, a recovery may cost. |
| **Access-backed domain** | A kind of Hub data whose record is an Access table and whose Hub copy is refreshed about once a minute (settings, email, follow-ups, access levels, sign-off, time off, workers, contacts…). One `*_access.py` module each ([ADR-0013](architecture/adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md)). |
| **`sync_cache()`** | The function each `*_access.py` module has that re-reads its Access table into the Hub's copy. |
| **Access first / Hub first** | The two write orders: write Access then the Hub's copy (settings, access levels, contacts), or save in the Hub, write Access straight after, and leave an `access_dirty` mark if Access is busy (sign-off, timesheet lines). |
| **Settling window** | The 30 seconds after a change during which a refresh will not undo it, because Access can briefly show an older value. |
| **Schema version** | The number in `T_HubSchema` recording which Hub changes the Access file has (currently 11). The Hub needs it; the upgrade tool applies it. |
| **Upgrade tool** | `hub-db-upgrade.exe` / `Upgrade-Database.exe`: previews, backs up, applies, verifies and rolls back the Access changes the Hub needs. |
| **Data merge** | `Merge-Databases.exe`: copies only the rows a main database lacks from a test copy, never overwriting or deleting. |
| **Access Hub Manager** | A windowed program for applying updates, merging data and setting the follow-up keys; Python + pywebview. |
| **Hosted follow-up page** | The customer-facing answer page on Netlify (`followup/site`); the Hub pulls answers from it outbound. |
| **`FOLLOWUP_SECRET` / `FOLLOWUP_PULL_KEY`** | The two keys that must match on the Hub and on Netlify: one signs answer links, the other lets the Hub collect answers. |
| **Purpose-bound token** | A signed link token that includes what it may be used for (`quote-response`, `time-off`), so it cannot be replayed on another kind of link. |
| **Honeypot** | A form field real people never see; a bot that fills it is silently ignored. |
| **Golden file** | A saved export (`golden_exports/*.csv`) the tests compare against, so CSV bytes cannot change by accident. |
| **Export engine** | `export_formats.py`: the one function behind every CSV, Excel and PDF download. |
| **T_Hub_Settings** | The Access table holding link addresses, hours display, lock-out limits and the admin-unlock hash. |
| **WebView2** | Microsoft Edge's embeddable browser control that the Manager window uses. |
