# API reference

> **Generated file — do not edit by hand.** Regenerate with `python access-hub/tools/gen_api_reference.py`; CI can verify it with `--check`. It is built from the live route table, so it matches the code.

The Hub exposes **270 endpoints** over HTTP on port 8000 (interactive docs at `/docs`, schema at `/openapi.json`).

## Authentication classes

| Class | How a caller proves it | Issued by | Lifetime |
|---|---|---|---|
| None | nothing | — | — |
| Console session | `cbf_hub_dash` cookie (HMAC-signed) — or request IP on `DASHBOARD_IP_ALLOWLIST` | `POST /dashboard/login`, `POST /login` | `DASHBOARD_SESSION_HOURS` (12 h) |
| Worker token* | `Authorization: Bearer <name>.<role>.<expiry>.<mac>` | `POST /api/auth/login` | 12 h |
| Timesheet token | `Authorization: Bearer <b64 payload>.<mac>` | `POST /api/timesheet/auth/login` | 12 h |
| Timesheet access level: … | Timesheet token **and** the role's permission on that resource, from the role x resource table recorded in Access (edit others' time log, view others' time log, view job hours, view clock log, view project status) — see [Access control and roles](../security/ACCESS-CONTROL-AND-ROLES.md) | as above | 12 h |
| Timesheet admin | Timesheet token whose role is admin | `POST /api/timesheet/auth/admin` (shared admin-unlock password) or admin login | 12 h |

\* **Worker token is accepted, not required, by default.** While `REQUIRE_WORKER_AUTH` is off (the shipped default) these endpoints let an unauthenticated caller through and log a warning. See [Security](../security/SECURITY.md#7-known-gaps-and-accepted-risks) and [ADR-0010](../architecture/adr/0010-staged-enforcement-of-worker-auth.md).

## Conventions

- **Errors** use FastAPI's `{"detail": "..."}` body. `401` = not signed in, `403` = signed in but not allowed, `404` = no such record, `422` = request body failed validation, `429` = locked out (response carries the seconds remaining), `503` = Access or a required migration is unavailable.
- **Idempotency.** `POST /api/queue` accepts a `client_txn_id`; resubmitting the same id returns the existing row rather than creating a duplicate. The worker app mints one id per submission and reuses it on every retry.
- **Writes are asynchronous.** A `201` from `POST /api/queue` means *durably queued*, not *written to Access*. Read `status` (`pending` → `synced`, or `needs_review` / `discarded`) to learn the outcome.
- **CSV exports** (`*.csv`) require the same console session as the page they export.
- **Hidden routes** (HTML pages, the SPA fallback `GET /{path}`, `/favicon.ico`) are listed only where they matter for access control.

## Core: queue, sync, health, console shell

The durable transaction queue, sync control, health and the owner console pages.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/` ⟡ | None | Bare host -> the worker app. The ops console is at /dashboard. |
| `GET` | `/api/dashboard-data` | Console session | Live dashboard state as JSON for polling. |
| `POST` | `/api/heartbeat` | None | Lightweight presence heartbeat endpoint for worker app. |
| `GET` | `/api/queue` | Console session | Lists queue rows, most recent first. `status` (if given) wins over `synced`. |
| `POST` | `/api/queue` | Worker token* | Inserts a new transaction into the pending queue. |
| `PATCH` | `/api/queue/{item_id}` | Console session | Fix a not-yet-synced row's data (bad project / part / employee) and requeue it. |
| `POST` | `/api/queue/{item_id}/discard` | Console session | Soft-drop a row the owner gives up on. Kept in the table, never synced. |
| `PATCH` | `/api/queue/{item_id}/mark-synced` | None | Marks a transaction as synced (synced=true) and records synced_at timestamp. |
| `POST` | `/api/queue/{item_id}/retry` | Console session | Requeue a needs_review / discarded row: status -> pending, attempts -> 0, error cleared. |
| `GET` | `/api/settings/admin-url` | Console session | The address used by links in admin emails ('' = fall back to the worker app address). |
| `PUT` | `/api/settings/admin-url` | Console session | Dashboard-editable base address for admin email links (e.g. http://100.x.y.z:8000). |
| `GET` | `/api/settings/admin-urls` | Console session | Both admin-email link addresses (office Wi-Fi and Tailscale) and which one the links in emails use right now. |
| `PUT` | `/api/settings/admin-urls` | Console session | Save the office address and/or the Tailscale address for the Approve / Decline links in admin emails, and/or switch between |
| `GET` | `/api/settings/app-url` | Console session | The worker app URL currently in effect (stored setting, else hub.env). |
| `PUT` | `/api/settings/app-url` | Console session | Dashboard-editable worker app URL (what the QR encodes and phones open). |
| `GET` | `/api/settings/auto-sync` | Console session |  |
| `PUT` | `/api/settings/auto-sync` | Console session | Dashboard-editable: how often the Hub drains the queue, and whether it does |
| `GET` | `/api/settings/followup-url` | Console session | Public address of the customer follow-up page ('' = use the admin email link address). |
| `PUT` | `/api/settings/followup-url` | Console session | Address customers' browsers open from the follow-up email buttons (the tunnel/domain). |
| `POST` | `/api/sync-all` | Console session | Manually drain the pending queue. Redirects to the dashboard, or returns JSON. |
| `GET` | `/api/sync-history` | Console session | Only runs that actually processed something — no-op ticks aren't logged |
| `GET` | `/api/sync-history/{run_id}` | Console session | The transactions processed in one sync run — each with its type, the |
| `GET` | `/dashboard` | None | Owner-facing operations console: pending + needs_review queue, per-row |
| `GET` | `/dashboard/login` ⟡ | None | Old bookmark/shortcut compat -- the real form now lives at /login. |
| `POST` | `/dashboard/login` ⟡ | None | Old bookmark/shortcut compat -- back to the unified form, sign in again. |
| `GET` | `/dashboard/logout` | None |  |
| `GET` | `/dashboard/qr.svg` ⟡ | None | QR for the worker-app URL, shown on the dashboard onboarding panel. |
| `GET` | `/favicon.ico` ⟡ | None | Browsers ask for this unprompted; serve the mark rather than 404 on every tab. |
| `GET` | `/health` | None | Unauthenticated liveness + summary for monitoring. No PII (no user names). |
| `GET` | `/login` | None |  |
| `POST` | `/login` | None |  |
| `GET` | `/{full_path:path}` ⟡ | None |  |

## Worker authentication

PIN sign-in, PIN change and forgot-PIN for the mobile/web app.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `PUT` | `/api/auth/change-pin` | None |  |
| `POST` | `/api/auth/login` | None |  |
| `POST` | `/api/auth/pin-reset-request` | None | A worker tapped "Forgot PIN" on the app's sign-in screen. |
| `GET` | `/api/employees` | Console session | Employee picker on the login screen. Names and roles only -- no credentials. |

## Read mirror

Parts, projects and images served from the local mirror.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/mirror/health` | None |  |
| `POST` | `/api/mirror/refresh` | Console session | Rebuilds the mirror from Access. Auth-gated: a refresh is a burst of reads |
| `GET` | `/api/parts` | None |  |
| `GET` | `/api/parts/{cbf_part_no}/image` | None |  |
| `GET` | `/api/projects` | None |  |

## Project parts

Per-project part lists used by the transaction screens.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/projects/{project_number}/parts` | Worker token* | Every part seen on this project, with the latest quantity of each kind. |

## Past inventory

View and correct inventory log rows (reads/writes Access directly).

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/inventory/by-date` | Worker token* | All logged counts for one date, enriched with part details from the mirror. |
| `GET` | `/api/inventory/dates` | Worker token* | Distinct dates that have a physical count logged, most recent first. |
| `GET` | `/api/inventory/last-location` | Worker token* | Where this part was last counted: the rack, level and bin of its newest line in T_InventoryLog. The phone app uses it to fill in |
| `POST` | `/api/inventory/update_row` | Worker token* | Edits one T_InventoryLog row (when `inventory_log_id` is given — the |

## Home-screen counts

Today's activity counts.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/{transaction_type}/today-count` | Worker token* |  |

## Timesheet and clock

Weekly grid, clock terminal, reports, change requests.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/timesheet/approvals` | Timesheet access level: view others | Every worker's sign-off state for one week, with the hours on it. |
| `POST` | `/api/timesheet/auth/admin` | Timesheet token | Upgrade the current session to admin — the workbook's ADMIN-LK padlock. |
| `POST` | `/api/timesheet/auth/change-pin` | Timesheet token | A worker resets their own PIN. |
| `POST` | `/api/timesheet/auth/login` | None | Employee sign-in. Same answer for a bad name and a bad PIN. |
| `GET` | `/api/timesheet/auth/me` | Timesheet token |  |
| `GET` | `/api/timesheet/change-requests` | Timesheet token | Always scoped to the signed-in worker's own requests (and requests |
| `POST` | `/api/timesheet/change-requests` | Timesheet token | Submit a timesheet change request for the Access Hub Server Admin to review. |
| `GET` | `/api/timesheet/clock` | Timesheet token | Today's punch for an employee, or null if they have not clocked in. |
| `POST` | `/api/timesheet/clock` | None | Clock in or out. Name and PIN every time, and no session is created. |
| `GET` | `/api/timesheet/clock/daily` | Timesheet access level: view clock log | Everyone's clock-in and clock-out for one day, for the roles that may see the whole shop (supervisor, manager, payroll, |
| `PUT` | `/api/timesheet/clock/day` | Timesheet token | Correct (or add) one person's clock-in / clock-out for one day. Allowed for whoever the access level says may edit the Clock Log, for |
| `GET` | `/api/timesheet/clock/history` | Timesheet token | Every punch record kept for one person on one day, oldest first (newest last): clock-ins, clock-outs and corrections, with the |
| `GET` | `/api/timesheet/clock/log` | Timesheet access level: view clock log | Everyone's clock-in / clock-out over a date range, newest day first then by name, filtered by date, week and employee (blank |
| `GET` | `/api/timesheet/clock/mine` | Timesheet token | A worker's own clock-in / clock-out log, a day per line, newest first, with each week's total. It is the Hub's copy of what Access |
| `POST` | `/api/timesheet/clock/self` | Timesheet token | Clock in/out for whoever this Bearer token belongs to. No PIN. |
| `GET` | `/api/timesheet/export.csv` | None | Export of timesheet lines with daily hours and employee clocked totals: CSV by default, or `?format=xlsx\|pdf`. |
| `GET` | `/api/timesheet/export.iif` | None | The same timesheet lines as /export.csv (same filters, same permission), as a QuickBooks .IIF file. |
| `POST` | `/api/timesheet/export/render` | None | Render a table the page is already showing (job hours, employee hours, project status) as csv, xlsx or pdf. |
| `GET` | `/api/timesheet/handbook` | Timesheet token | The Employee Handbook, for any signed-in worker: the PDF the owner uploaded on the dashboard, else the one that ships with the Hub. |
| `GET` | `/api/timesheet/handbook/info` | Timesheet token | When the handbook was last updated (shown in the viewer). |
| `GET` | `/api/timesheet/pto` | Timesheet token | The PTO page: balances, eligibility and time-off history. Always the signed-in worker's own. |
| `POST` | `/api/timesheet/pto/confirm` | Timesheet token | The worker agrees with their beginning balance for the year (open 1 to 15 January). |
| `GET` | `/api/timesheet/reference` | None | Everything the entry screen's dropdowns need, in one call. |
| `GET` | `/api/timesheet/reports/employee-hours` | Timesheet token | Weekly Project / Overhead / Training / PTO split. |
| `GET` | `/api/timesheet/reports/job-employee-hours` | Timesheet access level: view job hours |  |
| `GET` | `/api/timesheet/reports/job-hours` | Timesheet access level: view job hours | Hours per job. All time unless a date range is given; `q` matches job or customer; `active_only` keeps the jobs on the Access job list. |
| `GET` | `/api/timesheet/reports/my-job-hours` | Timesheet token | Jobs the worker has logged hours on, with each job's allotted hours against what it has used (green / red). |
| `GET` | `/api/timesheet/reports/project-status` | Timesheet access level: view project status |  |
| `GET` | `/api/timesheet/time-off-requests` | Timesheet token | The signed-in worker's own time-off requests, newest first (from Access, through the Hub's cache). |
| `POST` | `/api/timesheet/time-off-requests` | Timesheet token | Ask for time off. One request is stored per timesheet week (the approval adds a "Time Off" line |
| `GET` | `/api/timesheet/time-off-requests/all` | Timesheet token | Every worker's time-off requests (who, which days, how many hours, the decision) for a supervisor - filtered by worker and by |
| `DELETE` | `/api/timesheet/time-off-requests/{request_id}` | Timesheet token | The worker withdraws a request that has not been decided. It leaves Access and its emailed link stops working. |
| `POST` | `/api/timesheet/time-off-requests/{request_id}/edit` | Timesheet token | A manager changes a worker's request in place (type, days, hours), in any state but revoked. The decision stays as it was, so |
| `POST` | `/api/timesheet/time-off-requests/{request_id}/revoke` | Timesheet token | Give back a time-off request in any state (waiting, approved or declined). A worker revokes their own; a manager with "edit others" |
| `GET` | `/api/timesheet/week` | Timesheet token | One employee-week: lines, daily totals, clock figures. |
| `PUT` | `/api/timesheet/week` | Timesheet token | Replace an employee-week. Refuses on any validation error, as Excel did. |
| `POST` | `/api/timesheet/week/lock` | Timesheet access level: edit others | Close an unlocked past week again. |
| `POST` | `/api/timesheet/week/submit` | Timesheet token | Submit the week (from Friday, or the last working day before a Friday holiday). Final: it locks the sheet and the owner is told. A manager may submit for a worker. |
| `POST` | `/api/timesheet/week/unlock` | Timesheet access level: edit others | Reopen a submitted or past week so it can be corrected directly; it is submitted again afterwards. |
| `GET` | `/timesheet` ⟡ | None | The single-page app. Everything else it needs it fetches from /api/timesheet. |
| `GET` | `/timesheet/clock` ⟡ | None | The same app opened straight onto the clock. |

## Console: timesheets, clock, inventory, employees

Owner-facing views and corrections.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/dashboard/access-levels` | Console session | The role's default access for each table (the client's Access Permission Level workbook, as kept in Access), and - when a |
| `PUT` | `/api/dashboard/access-levels/{emp_id}` | Console session | Save what the admin ticked for one worker. Only the cells that differ from the worker's role defaults are kept, so |
| `GET` | `/api/dashboard/change-requests` | Console session | Everything the workers and timesheet admins have submitted, newest first. |
| `GET` | `/api/dashboard/change-requests/pending-count` | Console session | A cheap poll target for the Notifications badge in the nav bar. |
| `POST` | `/api/dashboard/change-requests/{req_id}/approve` | Console session | Apply the requested diff and mark the request approved. The write goes |
| `POST` | `/api/dashboard/change-requests/{req_id}/decline` | Console session | Mark the request declined. No write to entries. |
| `GET` | `/api/dashboard/clock` | Console session | Every punch in the range, newest first -- the audit trail behind the totals. |
| `GET` | `/api/dashboard/clock.csv` | Console session | The same filter surface as GET /clock, exported as one row per punch (CSV, or `?format=xlsx\|pdf`). |
| `GET` | `/api/dashboard/clock/history` | Console session | Every punch record kept for one person on one day, oldest first (newest last): who punched or corrected what, the earlier value |
| `PATCH` | `/api/dashboard/clock/{clock_id}` | Console session | Admin fix for a punch: correct a mistyped time, mark a lunch-skipped shift, |
| `GET` | `/api/dashboard/employee-hours` | Console session | Weekly Project / Overhead / Training / PTO split. Opens on the last 90 days; filter by dates, person, job and active workers. |
| `GET` | `/api/dashboard/employees` | Console session | Roster used by the filter dropdown on Timesheets and Clock, and the |
| `POST` | `/api/dashboard/employees` | Console session | Register a new Timesheet worker with role and PIN. |
| `GET` | `/api/dashboard/employees.csv` | Console session | Worker roster export for admin / payroll: CSV by default, or `?format=xlsx\|pdf`. |
| `PATCH` | `/api/dashboard/employees/{emp_id}` | Console session | Update a Timesheet worker's access level (role), sign-in PIN, or active status. |
| `POST` | `/api/dashboard/export/render` | Console session | Render a table the page already shows (client-side data) as csv, xlsx or pdf. Owner session only; see export_formats.render_request. |
| `GET` | `/api/dashboard/inventory` | Console session | Physical counts for one date, newest date by default. |
| `GET` | `/api/dashboard/inventory.csv` | Console session | Physical counts for one date as CSV (or `?format=xlsx\|pdf`). Reuses `inventory_overview` so the two |
| `GET` | `/api/dashboard/job-hours` | Console session | Shop-wide hours per job, task-by-task - the workbook's `Job Hours` sheet. Filter by dates, name and active jobs. |
| `GET` | `/api/dashboard/project-status` | Console session | The release board, highest priority first - the workbook's `Project Release Status`. |
| `POST` | `/api/dashboard/timesheet-session` | Console session | The owner's way into the workers' own timesheet screen, from the dashboard (Timesheets > Edit timesheets): the same grid, clock log, |
| `GET` | `/api/dashboard/timesheets` | Console session | One row per employee for a week: what they logged, what the clock recorded, |
| `GET` | `/api/dashboard/timesheets.csv` | Console session | Timesheet lines as CSV (or `?format=xlsx\|pdf`), for payroll or a spreadsheet. |
| `GET` | `/api/dashboard/timesheets.iif` | Console session | The same timesheet lines as /timesheets.csv (same filters, same default of last week), as a QuickBooks .IIF file. |
| `GET` | `/api/dashboard/timesheets/entries` | Console session | Every line the weekly overview aggregates -- exposed so the admin edit |
| `PATCH` | `/api/dashboard/timesheets/entries/{entry_id}` | Console session | Admin correction of a single timesheet line. Day cells + notes only -- the |
| `GET` | `/api/dashboard/timesheets/history` | Console session | Every timesheet line on file, years of it, with filters. Opens on the last 90 days. The page size only sets how much is sent to the |
| `GET` | `/api/dashboard/timesheets/history.csv` | Console session | The same filtered lines as a spreadsheet file - every row, no page size (CSV, or `?format=xlsx\|pdf`). |
| `GET` | `/api/dashboard/timesheets/reconcile` | Console session | Proof that timesheet.db and MS Access agree for hours and clock punches. |
| `GET` | `/api/dashboard/timesheets/summary` | Console session | Per-employee total hours across a date range — the "employee total hours" |

## Console: jobs

The job list workers book hours to.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/dashboard/jobs` | Console session | Every job the Hub knows, with whether Access still lists it and how many timesheet lines use it. |

## Console: contacts and contact documents

List, search, add, edit, deactivate, restore, delete, ZIP lookup, export, and files attached to a contact.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/dashboard/contacts` | Console session |  |
| `POST` | `/api/dashboard/contacts` | Console session |  |
| `GET` | `/api/dashboard/contacts/export/csv` | Console session | The filtered contacts as a download. csv (default) keeps its exact old bytes (every column, BOM, formula guard); |
| `GET` | `/api/dashboard/contacts/lookup/zip/{zip5}` | Console session |  |
| `GET` | `/api/dashboard/contacts/meta` | Console session |  |
| `GET` | `/api/dashboard/contacts/summary` | Console session | Contacts per type for the current filters (the Pipeline view's columns). A typeless contact comes back as contact_type null; |
| `DELETE` | `/api/dashboard/contacts/{contact_id}` | Console session |  |
| `GET` | `/api/dashboard/contacts/{contact_id}` | Console session |  |
| `PUT` | `/api/dashboard/contacts/{contact_id}` | Console session |  |
| `POST` | `/api/dashboard/contacts/{contact_id}/deactivate` | Console session |  |
| `GET` | `/api/dashboard/contacts/{contact_id}/documents` | Console session |  |
| `POST` | `/api/dashboard/contacts/{contact_id}/documents` | Console session |  |
| `DELETE` | `/api/dashboard/contacts/{contact_id}/documents/{doc_id}` | Console session |  |
| `GET` | `/api/dashboard/contacts/{contact_id}/documents/{doc_id}/download` | Console session |  |
| `GET` | `/api/dashboard/contacts/{contact_id}/references` | Console session |  |
| `POST` | `/api/dashboard/contacts/{contact_id}/restore` | Console session |  |

## Console: time off (PTO)

Managers' view of everyone's paid time off, requests and history.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/dashboard/pto` | Console session | Every person in the PTO tracker with their balances, plus time-off requests still waiting. |
| `GET` | `/api/dashboard/pto/requests-history` | Console session | Every time-off request the Hub holds (waiting and past), newest first, for the dashboard's History table. |
| `POST` | `/api/dashboard/pto/requests/{request_id}/approve` | Console session |  |
| `POST` | `/api/dashboard/pto/requests/{request_id}/decline` | Console session |  |
| `GET` | `/api/dashboard/pto/worker` | Console session | One worker's PTO page, exactly as the worker sees it, plus that worker's time-off requests. |

## Console: admin-unlock password and lock-out

The timesheet lock-out limits, the shared admin-unlock password (write-only) and who is locked out.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/dashboard/admin-unlock` | Console session |  |
| `PUT` | `/api/dashboard/admin-unlock/limits` | Console session |  |
| `PUT` | `/api/dashboard/admin-unlock/password` | Console session | A new shared admin unlock password. It is stored as a hash in the timesheet file and in Access, and takes effect at once. |
| `POST` | `/api/dashboard/admin-unlock/release` | Console session | Let a locked-out worker (or the admin unlock box for that worker) try again now. `all` releases every lock and clears the counters. |

## Console: employee handbook

Upload the handbook every worker's menu links to.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `DELETE` | `/api/dashboard/handbook` | Console session | Put back the handbook that ships with the Hub. |
| `GET` | `/api/dashboard/handbook` | Console session |  |
| `POST` | `/api/dashboard/handbook` | Console session | The new handbook, as the raw PDF in the request body (the page sends the chosen file; the file name is in X-File-Name). |
| `GET` | `/api/dashboard/handbook/file` | Console session |  |

## Inventory drafts

Counts a worker saved for review before sending.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/inventory/drafts` | Worker token* | The signed-in worker's saved counts, oldest first, with each part's description. |
| `POST` | `/api/inventory/drafts/submit` | Worker token* | Send the reviewed counts on: each becomes an ordinary pending transaction, and the usual sync writes it to Access. |
| `DELETE` | `/api/inventory/drafts/{draft_id}` | Worker token* | Throw away a saved count (it never reached Access). |
| `PATCH` | `/api/inventory/drafts/{draft_id}` | Worker token* | Correct a saved count before it is submitted (part, location, quantity or date). |

## Console: app-user administration

Create, disable and reset PINs for app users.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/admin/user-roles` | Console session | The role dropdown source. Merges the canonical shop list with whatever |
| `GET` | `/api/admin/users` | Console session |  |
| `POST` | `/api/admin/users` | Console session |  |
| `GET` | `/api/admin/users.csv` | Console session | The roster as CSV (or `?format=xlsx\|pdf`). Shows role, password/PIN, and status. |
| `PATCH` | `/api/admin/users/{user_id}` | Console session | Rename a user or change their role. Both fields optional; at least one required. |
| `POST` | `/api/admin/users/{user_id}/clear-pin-reset` | Console session | Undo a forced PIN change. |
| `POST` | `/api/admin/users/{user_id}/disable` | Console session | Soft-disable a mobile-app login. The Access row is preserved so history stays intact. |
| `POST` | `/api/admin/users/{user_id}/enable` | Console session |  |
| `POST` | `/api/admin/users/{user_id}/force-pin-reset` | Console session | Flag the user so their next login redirects them through change-PIN before |
| `PUT` | `/api/admin/users/{user_id}/pin` | Console session | Set a user's PIN without knowing the old one -- the 'forgot my PIN' path. |

## Console: inquiries and follow-up reminders

The inquiry pipeline, reminder series and do-not-contact list.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/inquiries` | Console session | Return paginated inquiries from the local mirror with search and filters. |
| `POST` | `/api/inquiries/dnc` | Console session | Put quotes on, or take them off, the Do Not Contact page. The flag lives in Access |
| `GET` | `/api/inquiries/do-not-contact` | Console session | List contacts excluded from quote reminders (Requirement B13). |
| `POST` | `/api/inquiries/do-not-contact` | Console session | Flag a customer email as Do Not Contact and stop any active series. |
| `DELETE` | `/api/inquiries/do-not-contact/{email}` | Console session | Remove an email from the Do Not Contact exclusion list. |
| `GET` | `/api/inquiries/export/csv` | Console session | Export filtered inquiries as CSV (or `?format=xlsx\|pdf`). Empty values are left blank, never written as 0 or None. |
| `GET` | `/api/inquiries/filters` | Console session | Return distinct statuses, sources, and summary KPI metrics. |
| `GET` | `/api/inquiries/ids` | Console session | Every inquiry id matching the filters (no paging) - backs "select all N matching" in the quotes table. |
| `POST` | `/api/inquiries/refresh` | Console session | Re-read T_Inquiry (statuses, customers) from Access so the quotes page shows |
| `POST` | `/api/inquiries/reminders/bulk` | Console session | Bulk-enable follow-up reminders for a selected list of inquiry IDs (Requirement B9). |
| `POST` | `/api/inquiries/reminders/bulk-action` | Console session | Disable (stop), pause or resume follow-up reminders for many selected quotes at once. |
| `GET` | `/api/inquiries/reminders/settings` | Console session | Get global reminder engine settings including sending window and master switch, plus where customers' replies go. |
| `PUT` | `/api/inquiries/reminders/settings` | Console session | Update global reminder settings (Requirement F3, B11, B12). |
| `GET` | `/api/inquiries/reminders/summary` | Console session | Summary KPI metrics, due soon items, and recent logs (Requirement B15). |
| `GET` | `/api/inquiries/{inquiry_ref}` | Console session | Fetch full detail for a single inquiry by number or ID. |
| `POST` | `/api/inquiries/{inquiry_ref}/duplicate` | Console session | Copy a quote for another recipient. One job can go to several people, each at their own address: the copy has all the |
| `GET` | `/api/inquiries/{inquiry_ref}/reminder` | Console session | Fetch reminder schedule, history, sender profiles and templates for one inquiry. |
| `POST` | `/api/inquiries/{inquiry_ref}/reminder` | Console session | Turn on or configure automated follow-up reminders for an inquiry (Requirements B1, B2, B3, B6). |
| `POST` | `/api/inquiries/{inquiry_ref}/reminder/pause` | Console session | Pause reminder schedule for an inquiry without losing configured frequency (Requirement B8). |
| `POST` | `/api/inquiries/{inquiry_ref}/reminder/resume` | Console session | Resume a paused reminder schedule for an inquiry (Requirement B8). |
| `POST` | `/api/inquiries/{inquiry_ref}/reminder/send-now` | Console session | Immediately send one quote follow-up reminder for an inquiry (Requirement B8). |
| `POST` | `/api/inquiries/{inquiry_ref}/reminder/stop` | Console session | Turn off reminders for an inquiry (Requirement B1, B6). |
| `PUT` | `/api/inquiries/{inquiry_ref}/status` | Console session | Change a quote's status. The status lives in Access (T_Inquiry.Inquiry_Status), so it is |

## Console: email service

Sender profiles, templates, rules, outbox, status.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/email/message-templates` | Console session | List editable message templates. |
| `POST` | `/api/email/message-templates` | Console session | Create a new message template. |
| `POST` | `/api/email/message-templates/import` | Console session | Read an uploaded mail template (Outlook .oft or .msg, .html, .txt) and show what it holds. With save=true it is also kept as a message |
| `POST` | `/api/email/message-templates/preview` | Console session | Live preview a template rendered with sample or actual inquiry tokens (Requirement B5). |
| `DELETE` | `/api/email/message-templates/{template_id}` | Console session | Delete a message template. |
| `GET` | `/api/email/message-templates/{template_id}` | Console session | Fetch template details. |
| `PUT` | `/api/email/message-templates/{template_id}` | Console session | Update a message template. |
| `GET` | `/api/email/message-templates/{template_id}/original` | Console session |  |
| `GET` | `/api/email/message-templates/{template_id}/view` | Console session | The template as it was made: the uploaded file with its pictures, else the saved HTML or text, on a plain page. |
| `GET` | `/api/email/mode` | Console session | Tiny read the dashboard polls on every page: is test mode on (all mail redirected to one address), and is |
| `GET` | `/api/email/outbox` | Console session | View outbound delivery history and queue state, newest first, a page at a time. |
| `DELETE` | `/api/email/outbox/{outbox_id}` | Console session | Discard a failed or pending outbox message. |
| `POST` | `/api/email/outbox/{outbox_id}/retry` | Console session | Requeue a failed outbox row for immediate retry. |
| `GET` | `/api/email/profiles` | Console session | List all configured sender profiles. |
| `POST` | `/api/email/profiles` | Console session | Create a new sender profile with optional encrypted password. |
| `DELETE` | `/api/email/profiles/{profile_id}` | Console session | Delete a sender profile. |
| `GET` | `/api/email/profiles/{profile_id}` | Console session | Fetch details for a specific sender profile. |
| `PUT` | `/api/email/profiles/{profile_id}` | Console session | Update an existing sender profile. |
| `POST` | `/api/email/profiles/{profile_id}/default` | Console session | Set a profile as the primary default sender. |
| `POST` | `/api/email/profiles/{profile_id}/test` | Console session | Send an immediate test message from this specific sender profile (Requirement C3). |
| `GET` | `/api/email/rules` | Console session | List event notification rules. |
| `PUT` | `/api/email/rules/{event}` | Console session | Update notification preferences and recipients for a specific event. |
| `GET` | `/api/email/settings` | Console session | Return non-secret email configuration. Password is reported strictly as configured or not. |
| `PUT` | `/api/email/settings` | Console session | Save email configuration. Blank password preserves existing credential. |
| `GET` | `/api/email/status` | Console session | Summary of email system health, outbox counts, and last delivery/error. |
| `GET` | `/api/email/templates/{event}` | Console session | Get sample data and description for an event template. |
| `POST` | `/api/email/templates/{event}/preview` | Console session | Render a live preview of an event template using provided or sample parameters. |
| `POST` | `/api/email/test` | Console session | Send an immediate test email to verify credentials and SMTP connectivity. |

## Customer follow-up answer page (Hub fallback)

The page a customer reaches from a quote follow-up email when it is served by the Hub itself. Normally the hosted page on Netlify is used instead (ADR-0014).

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/notifications/quote/{token}` | None |  |
| `POST` | `/notifications/quote/{token}` | None |  |

## Email decision links

One-click approve/decline of worker requests from an email.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `POST` | `/api/notifications/decide` | None | Applies the admin decision (approve/decline) for a worker notification. |
| `POST` | `/api/notifications/time-off` | None |  |
| `GET` | `/notifications/decide` | None | Renders standalone review & decision card from email links. |
| `GET` | `/notifications/time-off` | None |  |

## Framework

Interactive API docs generated by FastAPI.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/docs` ⟡ | None |  |
| `GET` | `/docs/oauth2-redirect` ⟡ | None |  |
| `GET` | `/openapi.json` ⟡ | None |  |
| `GET` | `/redoc` ⟡ | None |  |

## Other

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/dashboard/parts` | Console session |  |
| `POST` | `/api/dashboard/parts` | Console session |  |
| `GET` | `/api/dashboard/parts/lookups` | Console session |  |
| `GET` | `/api/dashboard/parts/next-number` | Console session |  |
| `GET` | `/api/dashboard/parts/price-list` | Console session |  |
| `GET` | `/api/dashboard/parts/price-list/export` | Console session |  |
| `DELETE` | `/api/dashboard/parts/{pid}` | Console session |  |
| `GET` | `/api/dashboard/parts/{pid}` | Console session |  |
| `PUT` | `/api/dashboard/parts/{pid}` | Console session |  |
| `POST` | `/api/dashboard/parts/{pid}/discontinue` | Console session |  |
| `GET` | `/api/dashboard/parts/{pid}/documents` | Console session |  |
| `POST` | `/api/dashboard/parts/{pid}/documents` | Console session |  |
| `DELETE` | `/api/dashboard/parts/{pid}/documents/{doc_id}` | Console session |  |
| `GET` | `/api/dashboard/parts/{pid}/documents/{doc_id}/download` | Console session |  |
| `GET` | `/api/dashboard/parts/{pid}/references` | Console session |  |
| `POST` | `/api/dashboard/parts/{pid}/restore` | Console session |  |
| `GET` | `/api/dashboard/purchasing` | Console session |  |
| `POST` | `/api/dashboard/purchasing` | Console session |  |
| `GET` | `/api/dashboard/purchasing/export` | Console session | The list with the same filters as CSV, Excel or PDF (export_formats); unknown format -> 400. |
| `GET` | `/api/dashboard/purchasing/lookups` | Console session |  |
| `GET` | `/api/dashboard/purchasing/next-number` | Console session |  |
| `GET` | `/api/dashboard/purchasing/parts` | Console session | Active parts for a line, from the Parts mirror: the document's vendor's parts first; when none match, every vendor's |
| `DELETE` | `/api/dashboard/purchasing/{doc_id}` | Console session |  |
| `GET` | `/api/dashboard/purchasing/{doc_id}` | Console session |  |
| `PUT` | `/api/dashboard/purchasing/{doc_id}` | Console session |  |
| `GET` | `/api/dashboard/purchasing/{doc_id}/attachments` | Console session |  |
| `POST` | `/api/dashboard/purchasing/{doc_id}/attachments` | Console session |  |
| `DELETE` | `/api/dashboard/purchasing/{doc_id}/attachments/{file_id}` | Console session |  |
| `GET` | `/api/dashboard/purchasing/{doc_id}/attachments/{file_id}/download` | Console session |  |
| `PUT` | `/api/dashboard/purchasing/{doc_id}/lines` | Console session |  |
| `POST` | `/api/dashboard/purchasing/{doc_id}/pdf` | Console session | Build the PDF, file it in the vendor folder (purchasing_rules.pdf_path) and return it to open in the browser. A folder that cannot |
| `GET` | `/api/dashboard/purchasing/{doc_id}/references` | Console session |  |
| `GET` | `/api/dashboard/invoices` | Console session |  |
| `POST` | `/api/dashboard/invoices` | Console session |  |
| `GET` | `/api/dashboard/invoices/drafts/deposit` | Console session | A new deposit invoice for the job, prefilled and NOT saved (the card opens it as a new invoice). |
| `GET` | `/api/dashboard/invoices/drafts/final` | Console session | A new final (or credit card) invoice from an invoice of the job, prefilled and NOT saved: its lines, and previous payments = |
| `GET` | `/api/dashboard/invoices/export` | Console session | The list with the same filters as CSV, Excel or PDF (export_formats); unknown format -> 400. |
| `GET` | `/api/dashboard/invoices/jobs/{inquiry_id}/payments` | Console session | The payments recorded for a job and its balance; also brings the mirror's copy of the job's payments up to date. |
| `GET` | `/api/dashboard/invoices/lookups` | Console session |  |
| `GET` | `/api/dashboard/invoices/next-number` | Console session |  |
| `POST` | `/api/dashboard/invoices/payments` | Console session |  |
| `DELETE` | `/api/dashboard/invoices/payments/{payment_id}` | Console session |  |
| `DELETE` | `/api/dashboard/invoices/{invoice_id}` | Console session |  |
| `GET` | `/api/dashboard/invoices/{invoice_id}` | Console session |  |
| `PUT` | `/api/dashboard/invoices/{invoice_id}` | Console session |  |
| `POST` | `/api/dashboard/invoices/{invoice_id}/pdf` | Console session | Build the PDF, file it in the Invoice Documents folder (invoice_rules.pdf_path) and return it to open in the browser. A folder |
| `GET` | `/api/dashboard/invoices/{invoice_id}/references` | Console session |  |

⟡ = not part of the public OpenAPI schema (HTML page or internal route).

## Endpoints with no authentication

These declare no auth dependency, so they are reachable by anyone who can reach port 8000. Some check a credential inside the handler instead. Each is intentional or a tracked gap — see the Security document.

| Method | Path | Why open |
|---|---|---|
| `GET` | `/` | Page or static route. |
| `PUT` | `/api/auth/change-pin` | Authenticates with the current PIN in the body; throttled. |
| `POST` | `/api/auth/login` | This *is* the sign-in; throttled by lockout. |
| `POST` | `/api/auth/pin-reset-request` | Forgot-PIN request; creates a pending request only. |
| `POST` | `/api/heartbeat` | Worker presence ping. |
| `GET` | `/api/mirror/health` | Mirror freshness for monitoring. |
| `POST` | `/api/notifications/decide` | Authorised by a signed single-purpose token in the request. |
| `POST` | `/api/notifications/time-off` | Authorised by a signed token bound to `time-off`, or by a console session. |
| `GET` | `/api/parts` | Read-only parts catalogue (LAN-only deployment). |
| `GET` | `/api/parts/{cbf_part_no}/image` | Read-only part image. |
| `GET` | `/api/projects` | Read-only project list (LAN-only deployment). |
| `PATCH` | `/api/queue/{item_id}/mark-synced` | **Gap** — see Security (known gaps). |
| `POST` | `/api/timesheet/auth/login` | This *is* the sign-in; throttled by lockout. |
| `POST` | `/api/timesheet/clock` | Clock terminal: name + PIN in the body, no session issued; throttled. |
| `GET` | `/api/timesheet/export.csv` | Checks the Timesheet token itself (header or `?token=`), so a plain download link works; the `?token=` form puts a token in a URL — see Security. |
| `GET` | `/api/timesheet/export.iif` | Checks the Timesheet token itself (header or `?token=`); same access rules as `export.csv`. |
| `POST` | `/api/timesheet/export/render` | Checks the Timesheet token itself and that the account is active; it only formats a table the caller posts. |
| `GET` | `/api/timesheet/reference` | Names and job lists for the sign-in screen; no credentials. |
| `GET` | `/dashboard` | Serves the console shell; redirects to login when unauthenticated. |
| `GET` | `/dashboard/login` | Page or static route. |
| `POST` | `/dashboard/login` | Page or static route. |
| `GET` | `/dashboard/logout` | Clears the session cookie. |
| `GET` | `/dashboard/qr.svg` | Page or static route. |
| `GET` | `/favicon.ico` | Page or static route. |
| `GET` | `/health` | Monitoring probe; contains no personal data. |
| `GET` | `/login` | Unified sign-in page / form. |
| `POST` | `/login` | Unified sign-in page / form. |
| `GET` | `/notifications/decide` | Authorised by a signed single-purpose token in the link. |
| `GET` | `/notifications/quote/{token}` | Public customer page; the link is signed (purpose `quote-response`). GET shows the choice, POST records it — a mail scanner opening the link cannot unsubscribe anyone. |
| `POST` | `/notifications/quote/{token}` | Public customer page; the link is signed (purpose `quote-response`). GET shows the choice, POST records it — a mail scanner opening the link cannot unsubscribe anyone. |
| `GET` | `/notifications/time-off` | Review card; authorised by a signed `time-off` token or a console session, otherwise shows "Access Denied". |
| `GET` | `/timesheet` | Page or static route. |
| `GET` | `/timesheet/clock` | Page or static route. |
| `GET` | `/{full_path:path}` | Page or static route. |
