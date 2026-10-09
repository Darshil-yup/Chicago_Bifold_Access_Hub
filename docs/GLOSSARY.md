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
| **Bank / Pay** | Timesheet line status. *Bank* = hours banked rather than paid this week. *Pay* = a recall that moves banked hours back into a week. Stored as `Status` and `Paid_Hours`. |
| **Clock-in / clock-out** | A punch. One row per employee per day; lunch (0.5 h) is deducted unless `no_lunch`. |
| **Employee week** | One employee's timesheet for one Sunday-start week; key `EmpID_YY_WK` in Access. |
| **Inquiry** | A sales enquiry in `T_Inquiry`, tracked through statuses; the reminder feature follows these up. |
| **Follow-up series** | A scheduled run of reminder emails for one inquiry. |
| **Do-not-contact** | An address reminders must never be sent to. |
| **Hub PC** | The one always-on Windows PC that runs the service. |
| **Worker app** | The phone/tablet app for requisition, receiving, MTO and inventory. |
| **Console / dashboard** | The owner's browser interface at `/dashboard`. |
| **Owner / admin** | The person who runs the console. In code the owner username is a constant. |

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
