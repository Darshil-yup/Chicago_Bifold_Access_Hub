# Access control and roles

| | |
|---|---|
| **Status** | Current — timesheet matrix generated from `Timesheet/access.py` on 2026-11-20; module-page pages, Prices and the worker-versus-owner rule added 2026-12-09 (version 1.6.30) |
| **Audience** | The owner (deciding who may do what), auditors, engineers adding a permission |
| **Companion docs** | [Security](SECURITY.md) · [ADR-0013](../architecture/adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md) · [API reference](../api/API-REFERENCE.md) |

> **Supersedes** the fixed role list in earlier versions of these docs ("admin, manager, payroll, accountant are *elevated*"). Timesheet permissions are now a table of
> *role × resource × permission*, recorded in Access and editable per worker.

---

## 1. Who can sign in, and as what

| Identity | Signs in with | Gets | Used for |
|---|---|---|---|
| **Owner** | The owner username (a constant, `sunil`, in `main.py`) and `DASHBOARD_PASSWORD` — or a request from an IP on `DASHBOARD_IP_ALLOWLIST` | A console session cookie (12 h) | The whole operations console |
| **Worker (app)** | Name + PIN against Access `T_AppUsers` | A worker token (12 h) and an offline verifier | Requisition, receiving, MTO, inventory |
| **Timesheet worker** | Name + PIN against `timesheet.db` (kept in step with Access `T_Contacts`) | A timesheet token (12 h) | Own timesheet, clock, time off; more if their role allows |
| **Timesheet admin** | A timesheet worker who then enters the shared *admin unlock* password | The `admin` role for the session | Edit past weeks, anyone's clock |
| **Email recipient** | A signed link | One decision on one request | Approve / decline a time-off, change or PIN-reset request |
| **Customer** | A signed link to the hosted page | One answer on one quote | Quote follow-up ([ADR-0014](../architecture/adr/0014-hosted-follow-up-page-with-outbound-pull.md)) |

**A worker is only ever that worker.** A Timesheet worker who signs in also gets a worker cookie (`cbf_hub_emp`, 2 hours, renewed by every page load) that carries the same token. The module pages
(Contacts, Invoices, Parts, Purchasing, Quotes) read it and apply the worker's access levels (section 3b). Two rules keep a worker from inheriting the owner's dashboard on a shared PC:

- A worker signing in ends any owner session in that browser (the owner cookie is removed), and the owner signing in ends any worker session.
- When a worker cookie is present it wins: the module pages and their data follow the worker's levels even if an owner cookie or an allowed address would otherwise open everything. The owner's own embedded
  Timesheet token (name `Sunil (owner)`, `Timesheet.auth.OWNER_NAME`) is not a worker and does not trigger this.

Worker-app roles (`T_AppUsers.Access`, for example `Shop_Superviser`) are free-text values merged with whatever exists in Access; they do not currently gate Hub endpoints beyond signing in
(`known_roles()` only feeds a dropdown). The timesheet role below is what gates the timesheet.

## 2. The timesheet permission model

Five **resources**, each with up to four **permissions**; every permission has two flags: **S** (on one's *own* records) and **O** (on *others'* records).

| Resource | Permissions |
|---|---|
| Time Log | View current week · View previous weeks · Edit current week · Edit previous weeks |
| Clock Log | the same four |
| Time Off Log | the same four |
| Job Hours Log | View current week · View previous weeks |
| Project Status | View · Edit |

"Current" means this week, any future week, or a past week a manager has **unlocked**; every other week is "previous"
(`access.week_kind`). A permission is checked on every request, server-side; hiding a button is never the control.

### Defaults by role

Source: the client's *Access Permission Level* workbook, loaded into Access `T_Timesheet_AccessRoles` the first time the table is empty.
`S` = own records, `O` = others' records, `-` = not allowed.

| Resource · permission | Employee | Supervisor | Accountant | Sales | Data Entry | Admin |
|---|:-:|:-:|:-:|:-:|:-:|:-:|
| Time Log · view current | S | S O | S O | S | S | S O |
| Time Log · view previous | S | S O | S O | S | S | S O |
| Time Log · edit current | S | S | S O | S | S | S O |
| Time Log · edit previous | - | - | - | - | - | S O |
| Clock Log · view current | S | S O | S O | S | S | S O |
| Clock Log · view previous | S | S O | S O | S | S | S O |
| Clock Log · edit current | - | - | - | - | - | S O |
| Clock Log · edit previous | - | - | - | - | - | S O |
| Time Off Log · view current | S | S O | S O | S | S | S O |
| Time Off Log · view previous | S | S O | S O | S | S | S O |
| Time Off Log · edit current | S | S | S O | S | S | S O |
| Time Off Log · edit previous | - | - | - | - | - | S O |
| Job Hours Log · view current | S | S O | S O | S | S | S O |
| Job Hours Log · view previous | S | S O | S O | S | S | S O |
| Project Status · view | S O | S O | S O | S O | S O | S O |
| Project Status · edit | - | - | - | - | - | S O |

Reading the table: a **Supervisor** can *see* everyone's time, clock, time off and job hours, but can edit only their own current week. An **Accountant** can additionally *edit other people's current
week* of time and time off, but never the clock. Only **Admin** can edit previous weeks, edit anyone's clock, or edit project status. **Sales** and **Data Entry** have the same *timesheet* defaults as **Employee**; they differ on the module pages above (Sales: Contacts create, Invoice view, Quotes create; Data Entry: create on Contacts, Parts and Purchasing).

### The workbook's other pages (one yes/no each)

These have a single Status column — the same answer for own and others' records. `Y` = allowed, `-` = not allowed. They gate the module pages (section 3b); **Project Management, Inventory Log, Inventory Cost, Youtube Videos, Tutorials
Training and Dashboard are recorded and editable but no page enforces them yet.**

| Page · permission | Employee | Supervisor | Accountant | Sales | Data Entry | Admin |
|---|:-:|:-:|:-:|:-:|:-:|:-:|
| Contacts · view | Y | Y | Y | Y | Y | Y |
| Contacts · create | - | - | - | Y | Y | Y |
| Invoice · view | - | - | Y | Y | - | Y |
| Invoice · create | - | - | - | - | - | Y |
| Project Management · view | Y | Y | Y | Y | Y | Y |
| Project Management · create | - | - | - | - | - | Y |
| Project Management · edit specific sections | Y | Y | - | - | - | Y |
| Inquiry List · view | - | - | Y | Y | Y | Y |
| Inquiry List · create | - | - | - | Y | - | Y |
| Parts List · view | Y | Y | Y | Y | Y | Y |
| Parts List · create | - | - | - | - | Y | Y |
| Purchase Documents List · view | Y | Y | Y | Y | Y | Y |
| Purchase Documents List · create | - | - | - | - | Y | Y |
| Inventory Log · view | Y | Y | Y | Y | Y | Y |
| Inventory Log · create | Y | Y | - | - | Y | Y |
| Inventory Cost · view | - | - | - | - | - | Y |
| Inventory Cost · create | - | - | - | - | - | Y |
| Youtube Videos · view | Y | Y | Y | Y | Y | Y |
| Youtube Videos · create | - | - | - | - | Y | Y |
| Tutorials Training · view | Y | Y | Y | Y | Y | Y |
| Tutorials Training · create | - | - | - | - | Y | Y |
| Dashboard · view | Y | Y | Y | Y | Y | Y |
| Dashboard · create | - | - | - | - | Y | Y |
| Prices · view prices | - | - | Y | Y | Y | Y |

**Prices** is the last row: Employee, Supervisor and **Manager** see no price in any module (the client's rule); Accountant, Sales, Data Entry and Admin do, and the owner always does. Manager takes every other
default from Accountant but not this one (`role_defaults` special-cases it). Ticking *Prices* in a worker's access card turns it on or off for that worker alone.

**Role names in the database map onto these rows** (`ROLE_ALIAS`): `manager` and `payroll` → Accountant; `dataentry` / `data_entry` / `data entry` → Data Entry; an unknown or blank role → Employee.

### How the defaults change

| Change | Where | Effect |
|---|---|---|
| Edit a role's default tick | Access, table `T_Timesheet_AccessRoles` | Reaches the Hub within about a minute |
| Change one worker's access | Dashboard → Users → worker access (writes `T_Timesheet_AccessUsers` first, then the Hub's copy) | Only the cells that differ from the role are stored; deleting a worker's rows restores the role |
| Put a worker on a different role | Dashboard → Users, employee role | Takes effect on the worker's next request |

A refresh does not undo a change made in the last 30 seconds, because Access can briefly show an older value.

## 3. How the rules show up in the API

Every timesheet endpoint that touches other people's data depends on one of these, all built from the table above (`Timesheet/routes.py`, `_needs`):

| Dependency | Requires | Used by (examples) |
|---|---|---|
| `current_user` | A valid, active timesheet token; role re-read from the database on each request (except an `admin` token) | every signed-in endpoint |
| `require_elevated` | **Edit Time Log on others** | Reading or writing another employee's week |
| `require_viewer` | **View Time Log on others** | Reports across people |
| `require_jobs_viewer` | **View Job Hours Log on others** | Job-hours reports |
| `require_clock_viewer` | **View Clock Log on others** | Everyone's clock log |
| `require_status_viewer` | **View Project Status** | Project status board |
| `require_admin` | The `admin` role | Admin-only actions |
| *(console)* `require_dashboard` | The owner's console session | Everything under `/api/dashboard/*`, `/api/admin/*`, `/api/email/*`, `/api/inquiries/*` |

> `require_elevated` used to mean "admin, manager, payroll or accountant". It now means "may edit other people's time log", which is Accountant and Admin by default. A Supervisor, who can view but not edit others, is no longer "elevated".

## 3b. The module pages and prices

`module_access.guard(resource)` protects `/api/dashboard/{contacts,invoices,parts,purchasing}` and `/api/inquiries`. A worker needs **View** on the page's resource for a read and **Create** for any change; the owner is unrestricted.
Quotes keep their own limits: a worker reads the list and a quote and may duplicate it or change its status; reminders, the do-not-contact list and refresh stay with the owner.
Dashboard pages and APIs outside these (queue, sync, users, email, reminders) still need the owner session.

| Page | Resource | Default (Employee / Supervisor) |
|---|---|---|
| Contacts | `Contacts` | view only |
| Invoices | `Invoice` | none |
| Parts | `PartsList` | view only |
| Purchasing | `PurchaseDocuments` | view only |
| Quotes | `InquiryList` | none |

**Prices.** A worker without *Prices / View* gets no money on these pages: `hide_prices` in `main.py` blanks every money field in the JSON responses (`module_access.scrub`, matched by field name — price, cost, amount,
total, tax, freight, discount, deposit, balance …; paging counts are kept), refuses PDFs and exports (`PRICE_BLOCKED`) with 403, and the dashboard page hides price columns, fields and buttons by label. The server-side
blanking is the control; the page hiding is cosmetic.

## 4. Weekly sign-off and locks

- A worker saves their sheet through the week and **submits** it when the week ends (from Friday, or the last working day before it when Friday is a holiday). The "submit your week" button blinks on Thursday and Friday.
- **Submitting is final and locks the sheet.** Nobody approves it; the owner is notified.
- A manager — **anyone who may edit other people's sheets** — can **reopen** the week for a correction (`returned`), or **unlock** a past week so it can be edited directly (`unlocked`, which also makes it count as "current").
- States: `open`, `submitted`, `returned`; `approved` exists only for rows written by an earlier build and is treated as `submitted`.
- The record is Access `T_Timesheet_Weeks`; setting a week back to `open` or ticking *Unlocked* in Access reaches the Hub within a minute.

## 5. Admin unlock and lock-out

- The **admin unlock** password is one shared secret (the old workbook's padlock). It is stored only as a PBKDF2 hash, in Access `T_Hub_Settings` (`ts_admin_password_hash`) and the timesheet file; it cannot be read back. The owner sets a new one on the dashboard.
- **The shipped seed still carries the workbook's original value** ([Security S-0](SECURITY.md#7-known-gaps-and-accepted-risks)); change it at install.
- Lock-out after repeated wrong PINs — and wrong admin-unlock attempts — uses `ts_lock_max_failures` and `ts_lock_minutes` (defaults **5** and **10**), editable under *Users → Worker timesheet lock-out*. The owner can release a locked worker at once.

## 6. Time-off decisions

A time-off request is `Pending` until a manager decides it. The decision can be made on the dashboard, or from an emailed link carrying a signed, purpose-bound token (7 days). The decision is written to Access
(`T_Timeoff_logs`: status, date, `Approved_by`) and, when approved, the hours land on the worker's timesheet. A worker can revoke approved time off that has not been taken; the days stay with status `Revoked`.

## 7. Known gaps in this model

| Gap | Detail | Ref |
|---|---|---|
| The owner is a single shared login | One username and one password; no per-person audit of console actions | [S-5](SECURITY.md#7-known-gaps-and-accepted-risks) |
| Editing the Access tables changes permissions | Anyone who can edit `T_Timesheet_AccessRoles`, `T_Timesheet_AccessUsers` or `T_Hub_Settings` can grant themselves access or reset the admin-unlock hash | [S-19](SECURITY.md#7-known-gaps-and-accepted-risks) |
| Price hiding is by field name | A new money field whose name does not contain one of the price words is not blanked until the list in `module_access.PRICE_KEY` is extended | — |
| Trusted addresses and no-password mode skip the owner login | A request from an address in `DASHBOARD_IP_ALLOWLIST`, or from the Hub PC when no dashboard password is set, passes `require_dashboard`, so a worker on that machine can still call owner-only endpoints directly. The module pages themselves follow the worker's levels. Set a dashboard password and keep the allow-list empty or owner-only | — |
| Six of the workbook's other pages are not enforced | Project Management, Inventory Log/Cost, Youtube Videos, Tutorials Training and Dashboard are recorded only | — |
| Worker-app roles do not gate anything | `T_AppUsers.Access` feeds a dropdown only; worker-API authentication is not yet enforced | [S-1](SECURITY.md#7-known-gaps-and-accepted-risks) |
| No separation of duties on payroll | An Accountant can edit current-week time for others and an Admin can edit any week | — |

## 8. Regenerating the matrix

```powershell
.\.venv\Scripts\python -c "import sys; sys.path.insert(0,'.'); from Timesheet import access as a; [print(r) for r in a.default_rows()]"
```

Role defaults in a *running* Hub come from Access (`T_Timesheet_AccessRoles`) once it has rows; the table above shows the built-in defaults that seed it.
