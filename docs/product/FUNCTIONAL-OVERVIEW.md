# Functional overview

| | |
|---|---|
| **Status** | Current — assembled from the code, the generated API reference and the [changelog](../../CHANGELOG.md) on 2026-11-20 (through `464b8c1`) |
| **Audience** | The owner, new staff, anyone asking "what does it actually do?" |
| **Companion docs** | [Architecture](../architecture/ARCHITECTURE.md) · [Access control and roles](../security/ACCESS-CONTROL-AND-ROLES.md) · [Go-live checklist](../GO-LIVE-CHECKLIST.md) · [Runbook](../RUNBOOK.md) |

This describes behaviour as built, in business terms. It is not a requirements document: where the code does something the client may not have asked for, it says so in §8.

---

## 1. The surfaces

| Surface | Where | Who uses it | Needs an install? |
|---|---|---|---|
| **Worker app** | `http://<hub>:8000/` on a phone, tablet or PC (add to Home Screen) | Warehouse and shop staff | No |
| **Timesheet app** | `/timesheet` | Every employee; supervisors, accountants and admins see more | No |
| **Clock terminal** | `/timesheet/clock` — a PC or tablet by the door | Everyone, one punch at a time | No |
| **Owner console** | `/dashboard` — nine pages: *Overview, Quotes, Timesheets, Projects, Clock, Inventory, Contacts, Users, Email* | The owner and anyone given console access | No |
| **Customer follow-up page** | A hosted address in each quote email | Customers | No — it is a web page |
| **Access Hub Manager** | `AccessHub-Manager.exe` on the client PC | Whoever applies updates | Yes — one file |
| **Microsoft Access** | The client's own front-end, unchanged | Office staff | Already there |

## 2. Worker app — inventory and requisitions

| Feature | What it does |
|---|---|
| **Sign-in** | Name + 4-digit PIN; *Forgot PIN* files a request the owner sees; *Change PIN* |
| **Four transactions** | **Requisition** (pull parts for a project; recorded as a fully-pulled MTO document), **Receiving** (parts arrive against a project), **MTO** (make-to-order requirements) and **Inventory** (cycle counts) |
| **Part picker** | Search the ~1,500-part catalogue by CBF or vendor part number, description or finish; scan a QR code; part images from the share |
| **Projects** | The active jobs by default (Access `Project_Status` 7–18), with a *show all* toggle |
| **Save for review** | Inventory counts can be noted and held (`draft`) without sending, corrected, then submitted together; nothing reaches Access until submitted |
| **Rack tabs** | Counts are grouped by rack; swipe between racks; the list refreshes itself |
| **View past inventory** | List the dates with counts, open one, and correct a row (written straight to `T_InventoryLog`) |
| **Offline** | Every submission is saved on the device first and retried until the Hub accepts it, with one idempotency key so a retry never doubles it |
| **Today's counts** | Home-screen activity counts per transaction type |

A submission is *queued*, not instantly in Access. It reaches Access within seconds. A line the Hub cannot resolve (unknown part, project or person) is **parked for the owner** instead of blocking the others.

## 3. Timesheet app

| Feature | What it does |
|---|---|
| **Weekly grid** | Up to 25 lines per week: job, service item (the list depends on the job's type), notes, Sunday to Saturday hours; a blank line is always left to type into; weeks run **Sunday to Saturday** |
| **Rules** | A day cannot exceed 24 h; negative hours are refused; **logged hours cannot exceed clocked hours** (a save that would is refused; switchable with `TS_LIMIT_LOGGED_TO_CLOCKED`); paid hours are **rounded to the nearest 15 minutes per day** |
| **Jobs** | The list follows the company's Access job query; an unknown job or service item is parked for review rather than created |
| **Clock** | Pick a name and enter the PIN to clock in or out at the terminal (nothing is kept on the screen afterwards); a signed-in worker can also punch from their own page |
| **Clock log** | A date range with week and employee filters, week totals, and logged-versus-clocked hours per worker |
| **Weekly sign-off** | Save through the week; **submit** when it ends (from Friday, or the last working day before it if Friday is a holiday). Submitting is final and locks the sheet; the owner is told; a manager can reopen it. The button blinks on Thursday and Friday |
| **Time off (PTO)** | Request days off (PTO, sick, authorised absence, unpaid); see balance, accrual and history; revoke approved days not yet taken. A manager approves or declines on the dashboard or from an emailed link; approved days put hours on the timesheet |
| **Change requests** | A worker asks to change a locked past week; the owner approves or declines |
| **Reports** | Job hours, job-by-employee hours, employee hours, project status (each only if the role allows) |
| **Exports** | CSV, Excel and PDF of what the screen shows; **QuickBooks `.IIF`** for timesheet lines |
| **Handbook** | The latest Employee Handbook, uploaded by the owner, one click from the account menu |
| **Admin view / Self view** | A role that may see others can switch to seeing only its own sheet |
| **Lock-out** | Repeated wrong PINs lock a worker (default 5 tries, 10 minutes); the owner can release them |

**Time-off policy** (held in Access `T_Timeoff_Policy`, editable there): 10 PTO hours per year of service, capped at 120 h; accrual divisor 2,000 h; 16 sick hours per year after a 90-day wait; carry-forward cap blank (none); approver name blank (shown as "Hub manager").

**Who can do what** is a table of role × resource × permission held in Access: [Access control and roles](../security/ACCESS-CONTROL-AND-ROLES.md).

## 4. Owner console

| Page | What it holds |
|---|---|
| **Overview** | Queue counts by state (`pending`, `needs_review`, `synced`, `discarded`, `draft`), per-row retry / discard / edit-and-requeue, sync history with the Access document ids, the auto-sync switch and interval, health pills, and the *Add a worker device* panel (a QR code for phones) |
| **Quotes** | The inquiry pipeline from Access in **Pipeline** and **Datasheet** views; filters by status, source and **year**; bulk and per-quote follow-up reminders (enable, pause, resume, disable); **Do Not Contact** tab; duplicate a quote for another recipient; live statuses refreshed about every 30 s; customer replies and where they go |
| **Timesheets** | Week view (one worker or all, with logged-versus-clocked); **Clock** range; **PTO** tab (everyone's time off, requests, history); change requests; weekly sign-off; **Reconcile** against Access; handbook upload |
| **Projects** | Jobs (read-only, following Access), job hours, project status |
| **Clock** | Everyone's punches by range, with corrections by an admin |
| **Inventory** | Count history and the row editor |
| **Contacts** | All of `T_Contacts`: per-field search, **Pipeline** (cards by contact type) and **Datasheet** views, a Quotes-style card to view/edit/add, deactivate and restore, a guarded hard delete, a ZIP lookup, a map button, **Documents** (drag-and-drop up to 25 MB), CSV/Excel/PDF export |
| **Users** | Worker-app users (create, disable, reset PIN, roles), the timesheet *Worker Access & PIN* table, access levels, lock-out limits, the admin-unlock password, and the customer follow-up page address and status |
| **Email** | Whether sending is on, the test-mode redirect (all mail to one address), alert rules per event, sender mailboxes, message templates, the outbox with retry/discard, and a test-send |

Everything in the console that edits a setting writes it to Access first, so the office can see and correct it there ([ADR-0013](../architecture/adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md)).

## 5. Quote follow-up, end to end

```mermaid
flowchart LR
    Q["Quote in Access<br/>status: Quote Submitted"] --> S["Reminder schedule<br/>bi-weekly by default"]
    S -->|"business hours,<br/>Chicago time"| E["Branded email<br/>with answer buttons"]
    E --> C["Customer clicks"]
    C --> P["Hosted page: confirm answer"]
    P --> H["Hub collects it<br/>within about a minute"]
    H --> A["Applied once"]
    A --> X["Access: Customer_Response_A/B/Date<br/>status moves if it settles the quote"]
    A --> M["Staff alert email"]
    A --> S
```

The nine answers a customer can choose:

| # | Answer | Effect |
|---|---|---|
| 1 / 2 / 3 | Remind me in 1 week / 1 month / 3 months | Next reminder moves out |
| 4 | Project is on hold / cancelled | Stops reminders; note asked for; status → *Project Cancelled* |
| 5 | Product was purchased from another supplier | Stops reminders; reasons (Quality, Cost, Lead Time, Product/Design, Other) and note; status → *Project Lost* |
| 6 | Project was awarded to another contractor | Stops reminders; reasons (Quality, Cost, Lead Time, Installation, Other) and note; status → *Project Lost* |
| 7 | Please do not follow up again | Flags **Do Not Contact** and stops reminders; note asked for; status → *Project Cancelled* |
| 8 | Quote needs to be revised | **Pauses** reminders; note asked for; status unchanged |
| 9 | Still evaluating options / decision pending | Keeps the schedule running; status unchanged |

Reminders send only inside a configurable window (default 08:00–17:00 Chicago, Monday–Friday), once per due date, with a daily cap per sender, and stop when the inquiry's status changes. A status change (answers 4–7 above) is applied **only while the quote is still "Quote Submitted"**, so a late answer can never drag an inquiry back from, say, *Deposit Received*; reminding later (1–3) and revisions (8) leave the status alone.

## 6. Email alerts

Fourteen events (hub degraded/recovered, queue row parked, forgot-PIN, change requests, customer answered, time-off pending/revoked/changed, weekly timesheet submitted/decided/missing, test) — each with its own recipients and on/off, edited on the Email page. Full list and cadence: [Monitoring §5](../operations/MONITORING-AND-ALERTING.md). Nothing is sent until recipients are added.

## 7. Reports and exports

| From | CSV | Excel | PDF | QuickBooks `.IIF` |
|---|:-:|:-:|:-:|:-:|
| Timesheet lines (dashboard and app) | yes | yes | yes | yes |
| Clock log | yes | yes | yes | — |
| Workers list and users list | yes (**includes PIN columns**) | yes (**includes PIN columns**) | yes (PIN omitted) | — |
| Inventory | yes | yes | yes | — |
| Quotes / inquiries | yes | yes | yes | — |
| Contacts | yes | yes | yes | — |
| Job hours, employee hours, project status (formatted from the table the page shows, via the *render* endpoints) | yes | yes | yes | — |

CSV bytes are unchanged from earlier versions; Excel stores text as text; PDF is limited to 1,500 rows. The `.IIF` layout follows the owner's own QuickBooks sample (`IIF_*` settings in [Configuration](../operations/CONFIGURATION-REFERENCE.md)).

## 8. What the product does **not** do (and one surprise)

- It does **not** calculate pay, overtime or taxes; it records and exports hours.
- It has **no live QuickBooks connection**; a person imports the file.
- It is **not a customer portal**: customers see one answer page.
- There is **no person-level "export or erase everything about me"** ([Data privacy §6](../security/DATA-PRIVACY.md)).
- The "Company Assistant" chat over company data is a **draft design with nothing built** (`docs/superpowers/specs/2026-11-02-company-assistant-design.md`).
- **Surprise to confirm with the owner:** timesheet PINs are visible to the owner, kept in clear text, and shared with Access ([ADR-0015](../architecture/adr/0015-owner-visible-timesheet-pins-shared-with-access.md)).

## 9. Installing and updating (for the person at the client)

One installer sets the Hub up as a Windows service; later changes arrive as small update packages applied through the Manager window; a separate tool upgrades the Access file and another copies a test database's data into the main one. All with backups and rollback. Steps: [Client install guide](../../deploy/installer/CLIENT-INSTALL.md), [Go-live checklist](../GO-LIVE-CHECKLIST.md), [Deployment and release](../release/DEPLOYMENT-AND-RELEASE.md).
