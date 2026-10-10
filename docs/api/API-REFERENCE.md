# API reference

> **Generated file — do not edit by hand.** Regenerate with `python access-hub/tools/gen_api_reference.py`; CI can verify it with `--check`. It is built from the live route table, so it matches the code.

The Hub exposes **148 endpoints** over HTTP on port 8000 (interactive docs at `/docs`, schema at `/openapi.json`).

## Authentication classes

| Class | How a caller proves it | Issued by | Lifetime |
|---|---|---|---|
| None | nothing | — | — |
| Console session | `cbf_hub_dash` cookie (HMAC-signed) — or request IP on `DASHBOARD_IP_ALLOWLIST` | `POST /dashboard/login`, `POST /login` | `DASHBOARD_SESSION_HOURS` (12 h) |
| Worker token* | `Authorization: Bearer <name>.<role>.<expiry>.<mac>` | `POST /api/auth/login` | 12 h |
| Timesheet token | `Authorization: Bearer <b64 payload>.<mac>` | `POST /api/timesheet/auth/login` | 12 h |
| Timesheet elevated | Timesheet token whose role is admin, manager, payroll or accountant | as above | 12 h |
| Timesheet admin | Timesheet token whose role is admin | `POST /api/timesheet/auth/admin` or admin login | 12 h |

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
| `POST` | `/api/timesheet/auth/admin` | Timesheet token | Upgrade the current session to admin — the workbook's ADMIN-LK padlock. |
| `POST` | `/api/timesheet/auth/change-pin` | Timesheet token | A worker resets their own PIN. |
| `POST` | `/api/timesheet/auth/login` | None | Employee sign-in. Same answer for a bad name and a bad PIN. |
| `GET` | `/api/timesheet/auth/me` | Timesheet token |  |
| `GET` | `/api/timesheet/change-requests` | Timesheet token | Always scoped to the signed-in worker's own requests (and requests |
| `POST` | `/api/timesheet/change-requests` | Timesheet token | Submit a timesheet change request for the Access Hub Server Admin to review. |
| `GET` | `/api/timesheet/clock` | Timesheet token | Today's punch for an employee, or null if they have not clocked in. |
| `POST` | `/api/timesheet/clock` | None | Clock in or out. Name and PIN every time, and no session is created. |
| `POST` | `/api/timesheet/clock/self` | Timesheet token | Clock in/out for whoever this Bearer token belongs to. No PIN. |
| `GET` | `/api/timesheet/export.csv` | None | CSV export of timesheet lines with daily hours and employee clocked totals. |
| `GET` | `/api/timesheet/reference` | None | Everything the entry screen's dropdowns need, in one call. |
| `GET` | `/api/timesheet/reports/employee-hours` | Timesheet token | Weekly Project / Overhead / Training / PTO split. |
| `GET` | `/api/timesheet/reports/job-employee-hours` | Timesheet elevated |  |
| `GET` | `/api/timesheet/reports/job-hours` | Timesheet elevated |  |
| `GET` | `/api/timesheet/reports/project-status` | Timesheet elevated |  |
| `GET` | `/api/timesheet/week` | Timesheet token | One employee-week: lines, daily totals, clock figures. |
| `PUT` | `/api/timesheet/week` | Timesheet token | Replace an employee-week. Refuses on any validation error, as Excel did. |
| `GET` | `/timesheet` ⟡ | None | The single-page app. Everything else it needs it fetches from /api/timesheet. |
| `GET` | `/timesheet/clock` ⟡ | None | The same app opened straight onto the clock. |

## Console: timesheets, clock, inventory, employees

Owner-facing views and corrections.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/dashboard/change-requests` | Console session | Everything the workers and timesheet admins have submitted, newest first. |
| `GET` | `/api/dashboard/change-requests/pending-count` | Console session | A cheap poll target for the Notifications badge in the nav bar. |
| `POST` | `/api/dashboard/change-requests/{req_id}/approve` | Console session | Apply the requested diff and mark the request approved. The write goes |
| `POST` | `/api/dashboard/change-requests/{req_id}/decline` | Console session | Mark the request declined. No write to entries. |
| `GET` | `/api/dashboard/clock` | Console session | Every punch in the range, newest first -- the audit trail behind the totals. |
| `GET` | `/api/dashboard/clock.csv` | Console session | The same filter surface as GET /clock, exported as one CSV row per punch. |
| `PATCH` | `/api/dashboard/clock/{clock_id}` | Console session | Admin fix for a punch: correct a mistyped time, mark a lunch-skipped shift, |
| `GET` | `/api/dashboard/employee-hours` | Console session | Weekly Project / Overhead / Training / PTO split, every employee. |
| `GET` | `/api/dashboard/employees` | Console session | Roster used by the filter dropdown on Timesheets and Clock, and the |
| `POST` | `/api/dashboard/employees` | Console session | Register a new Timesheet worker with role and PIN. |
| `GET` | `/api/dashboard/employees.csv` | Console session | Worker roster export as CSV for admin / payroll. |
| `PATCH` | `/api/dashboard/employees/{emp_id}` | Console session | Update a Timesheet worker's access level (role), sign-in PIN, or active status. |
| `GET` | `/api/dashboard/inventory` | Console session | Physical counts for one date, newest date by default. |
| `GET` | `/api/dashboard/inventory.csv` | Console session | Physical counts for one date as CSV. Reuses `inventory_overview` so the two |
| `GET` | `/api/dashboard/job-hours` | Console session | Shop-wide hours per job, task-by-task - the workbook's `Job Hours` sheet. |
| `GET` | `/api/dashboard/project-status` | Console session | The release board, highest priority first - the workbook's `Project Release Status`. |
| `GET` | `/api/dashboard/timesheets` | Console session | One row per employee for a week: what they logged, what the clock recorded, |
| `GET` | `/api/dashboard/timesheets.csv` | Console session | Timesheet lines as CSV, for payroll or a spreadsheet. |
| `GET` | `/api/dashboard/timesheets/entries` | Console session | Every line the weekly overview aggregates -- exposed so the admin edit |
| `PATCH` | `/api/dashboard/timesheets/entries/{entry_id}` | Console session | Admin correction of a single timesheet line. Day cells + notes only -- the |
| `GET` | `/api/dashboard/timesheets/reconcile` | Console session | Proof that timesheet.db and MS Access agree for hours and clock punches. |
| `GET` | `/api/dashboard/timesheets/summary` | Console session | Per-employee total hours across a date range — the "employee total hours" |

## Console: jobs

The job list workers book hours to.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/dashboard/jobs` | Console session | Every job the Hub knows, with whether Access still lists it and how many timesheet lines use it. |

## Console: app-user administration

Create, disable and reset PINs for app users.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/admin/user-roles` | Console session | The role dropdown source. Merges the canonical shop list with whatever |
| `GET` | `/api/admin/users` | Console session |  |
| `POST` | `/api/admin/users` | Console session |  |
| `GET` | `/api/admin/users.csv` | Console session | The roster as CSV. Shows role, password/PIN, and status. |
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
| `GET` | `/api/inquiries/do-not-contact` | Console session | List contacts excluded from quote reminders (Requirement B13). |
| `POST` | `/api/inquiries/do-not-contact` | Console session | Flag a customer email as Do Not Contact and stop any active series. |
| `DELETE` | `/api/inquiries/do-not-contact/{email}` | Console session | Remove an email from the Do Not Contact exclusion list. |
| `GET` | `/api/inquiries/export/csv` | Console session | Export filtered inquiries to CSV format. |
| `GET` | `/api/inquiries/filters` | Console session | Return distinct statuses, sources, and summary KPI metrics. |
| `GET` | `/api/inquiries/ids` | Console session | Every inquiry id matching the filters (no paging) - backs "select all N matching" in the quotes table. |
| `POST` | `/api/inquiries/refresh` | Console session | Re-read T_Inquiry (statuses, customers) from Access so the quotes page shows |
| `POST` | `/api/inquiries/reminders/bulk` | Console session | Bulk-enable follow-up reminders for a selected list of inquiry IDs (Requirement B9). |
| `POST` | `/api/inquiries/reminders/bulk-action` | Console session | Disable (stop), pause or resume follow-up reminders for many selected quotes at once. |
| `GET` | `/api/inquiries/reminders/settings` | Console session | Get global reminder engine settings including sending window and master switch. |
| `PUT` | `/api/inquiries/reminders/settings` | Console session | Update global reminder settings (Requirement F3, B11, B12). |
| `GET` | `/api/inquiries/reminders/summary` | Console session | Summary KPI metrics, due soon items, and recent logs (Requirement B15). |
| `GET` | `/api/inquiries/{inquiry_ref}` | Console session | Fetch full detail for a single inquiry by number or ID. |
| `GET` | `/api/inquiries/{inquiry_ref}/reminder` | Console session | Fetch reminder schedule, history, sender profiles and templates for one inquiry. |
| `POST` | `/api/inquiries/{inquiry_ref}/reminder` | Console session | Turn on or configure automated follow-up reminders for an inquiry (Requirements B1, B2, B3, B6). |
| `POST` | `/api/inquiries/{inquiry_ref}/reminder/pause` | Console session | Pause reminder schedule for an inquiry without losing configured frequency (Requirement B8). |
| `POST` | `/api/inquiries/{inquiry_ref}/reminder/resume` | Console session | Resume a paused reminder schedule for an inquiry (Requirement B8). |
| `POST` | `/api/inquiries/{inquiry_ref}/reminder/send-now` | Console session | Immediately send one quote follow-up reminder for an inquiry (Requirement B8). |
| `POST` | `/api/inquiries/{inquiry_ref}/reminder/stop` | Console session | Turn off reminders for an inquiry (Requirement B1, B6). |

## Console: email service

Sender profiles, templates, rules, outbox, status.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/email/message-templates` | Console session | List editable message templates. |
| `POST` | `/api/email/message-templates` | Console session | Create a new message template. |
| `POST` | `/api/email/message-templates/preview` | Console session | Live preview a template rendered with sample or actual inquiry tokens (Requirement B5). |
| `DELETE` | `/api/email/message-templates/{template_id}` | Console session | Delete a message template. |
| `GET` | `/api/email/message-templates/{template_id}` | Console session | Fetch template details. |
| `PUT` | `/api/email/message-templates/{template_id}` | Console session | Update a message template. |
| `GET` | `/api/email/outbox` | Console session | View outbound delivery history and queue state. |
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

## Email decision links

One-click approve/decline of worker requests from an email.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `POST` | `/api/notifications/decide` | None | Applies the admin decision (approve/decline) for a worker notification. |
| `GET` | `/notifications/decide` | None | Renders standalone review & decision card from email links. |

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
| `GET` | `/notifications/quote/{token}` | None |  |
| `POST` | `/notifications/quote/{token}` | None |  |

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
| `GET` | `/api/parts` | Read-only parts catalogue (LAN-only deployment). |
| `GET` | `/api/parts/{cbf_part_no}/image` | Read-only part image. |
| `GET` | `/api/projects` | Read-only project list (LAN-only deployment). |
| `PATCH` | `/api/queue/{item_id}/mark-synced` | **Gap** — see Security (known gaps). |
| `POST` | `/api/timesheet/auth/login` | This *is* the sign-in; throttled by lockout. |
| `POST` | `/api/timesheet/clock` | Clock terminal: name + PIN in the body, no session issued; throttled. |
| `GET` | `/api/timesheet/export.csv` | Checks the Timesheet token itself (header or `?token=`), so a plain download link works; the `?token=` form puts a token in a URL — see Security. |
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
| `GET` | `/notifications/quote/{token}` | Page or static route. |
| `POST` | `/notifications/quote/{token}` | Page or static route. |
| `GET` | `/timesheet` | Page or static route. |
| `GET` | `/timesheet/clock` | Page or static route. |
| `GET` | `/{full_path:path}` | Page or static route. |
