# CBF Timesheet

The weekly time-tracking app, as a module of the Access Hub. It replaces
`CBF Timesheet_20260711_2.xlsm` — a macro-driven shared workbook that only one
person could have open at a time, kept its 4-digit PINs in plaintext on a
hidden sheet, and guarded its admin mode with a password written as a constant
in a VBA module.

Open it at **`http://<hub-host>:8000/timesheet`**.

> **Status (2026-11-20).** This module began as a self-contained replacement with its own SQLite file as the system of
> record. That is **no longer true**: **Access is the record** for hours, punches, time off, weekly sign-off, access levels and
> workers' PINs. `timesheet.db` is the copy the screens read (refreshed from Access about once a minute), and it is the home only of
> timesheet **change requests** and the session-signing key. Every save is queued and pushed to Access immediately (write-through),
> read back and verified, and can be cross-checked with the console's *Reconcile* view.
> See [ADR-0004](../docs/architecture/adr/0004-access-is-the-record-for-timesheets-write-through-and-reconcile.md),
> [ADR-0013](../docs/architecture/adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md) and
> [Data architecture](../docs/architecture/DATA-ARCHITECTURE.md).
>
> **Added since the workbook was replaced:** weekly sign-off (submit, lock, reopen), time off / PTO with balances and approvals,
> a role × resource access-level table (editable per worker), a clock log with ranges and filters, logged ≤ clocked and 15-minute
> paid-hour rules, Admin / Self view, an Employee Handbook link, and CSV / Excel / PDF / QuickBooks `.IIF` exports.
> **Removed:** bank-hours recall (1.6.0). The workbook mapping table and design notes below remain accurate for what they describe;
> where they say the module "owns" its database, read this banner. Everything is described in
> [Functional overview](../docs/product/FUNCTIONAL-OVERVIEW.md).

---

## What it does

```mermaid
stateDiagram-v2
    [*] --> Clocked_Out
    Clocked_Out --> Clocked_In: name + PIN at clock terminal
    Clocked_In --> Clocked_Out: name + PIN punch out
    Clocked_Out --> Week_Draft: employee fills weekly grid
    Week_Draft --> Week_Saved: validate rows, save in one transaction
    Week_Saved --> Access: write-through to T_TimeSheetDetails
    Week_Saved --> Reports: job, employee, project status
```

| Workbook | Here |
|---|---|
| `Timesheet` sheet, rows 8–32 | The entry grid — 25 rows × Job / Service Item / Notes / Sun–Sat |
| Employee PIN on hidden `Reference` sheet | `POST /api/timesheet/auth/login`, PBKDF2-hashed, rate-limited |
| `ADMIN-LK` padlock shape + `AdmPswd` cell | **Unlock admin**, same shared password, hashed |
| Cascading `INDIRECT($T8 & "[Item]")` validation | Job → job type → that type's service-item list |
| `Clock_In-Out` table + `UF_ClkPswd` form | `/timesheet/clock` — name + PIN every punch, one row per person per day |
| Column `O` error messages, `M33 <> 0` save guard | Per-row validation, shown live and re-checked on save |
| `SaveTimesheet` macro writing the hidden `DB` sheet | `PUT /api/timesheet/week`, one transaction |
| `PreviousWeek` / `NextWeek` macros | Week arrows; which weeks a person may open is decided by their access level (*View current week* / *View previous weeks*) |
| `RecallBankHours` macro | *Removed in 1.6.0* (legacy Bank/Pay values still round-trip to Access) |
| `Job Hours` sheet | **Job hours** tab |
| `Job-Emp Hours` sheet | The **Break down** picker on that tab |
| `Employee Hours` sheet | **Employee hours** tab |
| `Project Release Status` sheet | **Project status** tab |

The `Project Dashbard` / `Project Hours` sheets are not reproduced: both were
chart scaffolding fed by the same `DB` rows, and the Hub's own dashboard is
where that belongs.

## Who can do what

### The clock

Punching is its own screen at **`/timesheet/clock`**, not a button inside a
signed-in timesheet. Pick your name, enter your PIN, clock in or out — and the
screen retains nothing: no session, and the name and PIN fields clear
themselves for the next person. A terminal by the door can be parked on that
URL all day, and it discards any session left in the browser when it loads.

This is what the workbook's `UF_ClkPswd` form did, and it is the client's
requirement ("Clock-in Time when employee entered with name and password").
Attaching the punch to a timesheet session instead would leave whoever clocked
in at 7am signed in on a shared machine for the next twelve hours.

The name and the PIN must belong to the same person, so nobody can punch a
mate's clock. Failures are rate-limited exactly like a sign-in.

> **Added later:** `POST /api/timesheet/clock/self` lets an employee who has *already* signed in to their own timesheet punch from
> inside that session, without re-entering the PIN (the shared-terminal risk above does not apply on their own open page). The
> walk-up terminal at `/timesheet/clock` is unchanged and still asks for name + PIN every time.

**Who can do what** is no longer a two-column Employee/Admin table. It is a table of role × resource × permission
(Employee, Supervisor, Accountant, Sales, Data Entry, Admin), recorded in Access and editable per worker, checked on every request:
see [Access control and roles](../docs/security/ACCESS-CONTROL-AND-ROLES.md). By default an Employee reads and writes their own current
week and time off and sees their own clock; a Supervisor can *view* everyone's time, clock and time off; an Accountant can also
*edit* other people's current week; only an Admin can edit past weeks or anyone's clock. A submitted week is locked until a manager
reopens it.

Scoping is enforced on every request, not by hiding buttons. The workbook's
equivalent — `WSt.Protect "CBFTimesheet21&"` and hidden columns — protected
nothing, since the password was a literal in `TimeSht.bas`.

Admin unlock is still one shared password, as it was in Excel; the owner can now set a new one on the dashboard (it is stored
as a hash in Access `T_Hub_Settings`). Individual people can hold the Admin **role** through the access-level table.

---

## Setup

### 1. Seed the database from the workbook

Once, before cutover:

```bash
python -m Timesheet.import_workbook
```

Reads the newest `.xlsm` in this folder and writes `Timesheet/timesheet.db`:
8 employees, 20 jobs, 37 service items, 20 projects, 927 timesheet entries and
6,548 clock punches. Two normalisation steps run at the end — see
*Reference data* below. It is idempotent — re-run it if the workbook changes
before cutover, and it will refresh rather than duplicate. A PIN that has been
changed in the web app is **not** reset by a re-run.

Needs `openpyxl`, which the Hub itself does not require at runtime.

### 2. Mount it on the Hub

Already applied in `access-hub/main.py`. The repo root is put on `sys.path` by `access-hub/config.py` (appended, so it cannot
shadow real modules), so any process that imports `config` can import `Timesheet`:

```python
from Timesheet.routes import router as timesheet_router
from Timesheet.db import init_db as init_timesheet_db
```

```python
app.include_router(timesheet_router)     # next to the other routers
init_timesheet_db()                      # in lifespan(), next to init_db()
```

`"timesheet"` was also added to `_RESERVED_PREFIXES` so the worker-app SPA
fallback never swallows a bad `/timesheet/...` URL.

### 3. Run the Hub as usual

```bash
python -m uvicorn main:app --host 0.0.0.0 --port 8000
```

## Tests

```bash
python -m pytest Timesheet/tests -q
```

138 tests against a temporary database — no Access, no workbook, no network. `Timesheet/tests/conftest.py` forces write-through off
so a test can never push to a real Access file.

---

## Design notes

**Weeks.** The workbook keyed everything on `WEEKNUM(TODAY(), 1)` — Sunday-start,
week 1 contains January 1. That is not ISO 8601, so `date.isocalendar()` is the
wrong tool and would shift roughly a third of the imported rows by a week.
`weeks.py` implements Excel's convention and is tested against the workbook's
own numbers.

**Recovering the year.** The `DB` sheet stored a week number 1–54 and no year,
so week 45 of 2025 and week 45 of 2026 were the same key. The entry ID
recovers it: `SaveTimesheet` built IDs as `EmpID & Format(Now(), "yymmdss") & row`,
so the two digits after the employee prefix are the year the row was saved.
Here the canonical key is `week_start` — the actual Sunday — with the week
number kept alongside for display.

**Verifying the import.** Every figure the workbook had already computed was
checked against the same figure derived from the imported rows: the
`Employee Hours` weekly totals, the `Job Hours` used-hours column, and the
`Job-Emp Hours` per-person split. All matched.

**No blocking dialogs.** Nothing on either page calls `alert`, `confirm` or
`prompt`. They freeze a shop terminal until someone walks over and clicks, and
in contexts where dialogs are suppressed the message is discarded entirely —
which is how a broken report once failed in complete silence. Errors go to the
panel they belong to; the bank recall is a real form. A test enforces this.

**PINs.** A 4-digit PIN is 10,000 possibilities; PBKDF2 raises the cost per
guess but cannot make four digits strong. The lockout in `auth.py` (5 failures,
10 minutes) is what actually bounds an online attack. Its counters are kept in
this module's database rather than in the Hub's `login_throttle` table, which
is keyed on a bare username shared with the mobile app's user directory — a
timesheet employee with the same name would otherwise share a lockout with
them.

### Reference data

The workbook's job list did not match the spec, and the importer fixes both
issues on the way in (idempotently, so re-running is safe).

**The three buckets appeared twice each.** `CustomerJob` listed every
non-project bucket once from `ProjectsTracker` (customer "D&M Fabrications,
Inc.") and once from its own Overhead list, and both halves reached the
dropdown. People used both: "Time Off" had 28 entries and "Paid Time" 15, for
the same thing. `_merge_duplicate_special_jobs` collapses each to one entry
labelled plainly — `Administrative`, `Overhead`, `Time Off` — and re-points the
15 stragglers.

That was not cosmetic. Every "Paid Time" row was P.T.O., Sick or Auth. T.O.,
and because the `Employee Hours` report bucketed PTO by matching the job name
`"Time Off"`, all 127 hours were being counted as **project** work — including
Frank T.'s entire 40-hour week 50 of 2025. The eighteen rows that the workbook
itself displayed are unchanged, so nothing that was verifiable before has
moved.

**The service items were not in a sequence.** The picker's order ended
`…Crating, Fabrication, Machining, Loading, Unloading, Material Pull, Material
Handling` — items appended as they were invented. The `Job Hours` report
already used real shop order, so `_resequence_fab_items` aligns the picker to
it and the two now read the same way down the page. An item added to the
workbook later sorts after the known sequence rather than jumping to the front.

### Deliberate deviations from the workbook

Three of these are bugs in the sheet, fixed here:

1. **`Job Hours` → "Material Handling"** summed the *Fabrication* header — an
   uncorrected fill-right, so the sheet showed Fabrication's hours twice and
   Material Handling's never. (The later `Job-Emp Hours` sheet gets it right.)
2. **`Ratio`** was guarded by `IF(OR(Target="",Target=0)="", …)`. `OR(...)` is a
   boolean and never equals `""`, so the guard was always false and a
   zero-panel job produced `#DIV/0!`. A zero target now yields no ratio.
3. **Bank hours** on the entry screen read from a `Bank` sheet the macros wrote
   to but which shipped empty, so the figure was always 0. It is now derived
   from the entries themselves (`Bank` rows add, `Pay` rows subtract), which
   cannot drift out of step with the ledger.

Three more are rules the workbook lacked, added because the data showed it
needed them:

4. **A day cannot exceed 24 hours.** The workbook checked only that a cell was
   numeric, so "99" typed where "9" was meant saved silently. Both a single
   cell and a day's column total are now bounded, and the message names the
   day so it is obvious which column to fix.
5. **Negative hours are refused at the keyboard.** The server already floored
   them on save, but the grid showed the negative total until then, so the
   figure on screen was not the figure that would be stored.
6. **A row's identity includes its status.** A bank recall creates a "Pay" row
   matching its "Bank" source on job, service item and notes — which the
   workbook's own COUNTIFS counted as a duplicate. Here that meant a recalled
   week could never be saved again.

Two are wording, not behaviour: *"Intermidiate empty row"* is spelled
correctly, and *"Use Clear Row button"* is gone — it pointed at a macro that
existed only because Excel could not delete a row inside a protected sheet.

One is preserved on purpose: a clock-out earlier than the clock-in yields
`-0.5` hours, exactly as the workbook's `IF(out<in, 0, …) - 0.5` did, so a
migrated punch and a new one agree. Five such rows exist in the imported data.

---

## Layout

```
Timesheet/
  CBF Timesheet_20260711_2.xlsm   the source workbook (kept for reference)
  timesheet.db                    SQLite, created by the importer (gitignored)
  db.py                           schema and connections
  weeks.py                        Excel-compatible week arithmetic
  auth.py                         PIN hashing, lockout, session tokens
  timesheets.py                   load / validate / save a week, clock, bank
  reports.py                      the four report sheets, as SQL
  routes.py                       /api/timesheet/* and the /timesheet page
  import_workbook.py              one-shot .xlsm -> SQLite importer
  templates/timesheet.html        the single-page app (timesheet + clock modes)
  tests/test_timesheet.py         138 tests
```

## API

| Method | Path | Auth |
|---|---|---|
| `GET` | `/timesheet` | — (the page) |
| `GET` | `/api/timesheet/reference` | — (names, jobs, task lists; no credentials) |
| `POST` | `/api/timesheet/auth/login` | — |
| `POST` | `/api/timesheet/auth/admin` | employee (shared admin password, throttled) |
| `POST` | `/api/timesheet/auth/change-pin` | employee (own PIN) |
| `GET` | `/api/timesheet/auth/me` | employee |
| `GET` / `POST` | `/api/timesheet/change-requests` | employee (own); elevated/console decide |
| `GET` | `/api/timesheet/export.csv` | employee (own) / elevated (any); checks the token itself, header or `?token=` |
| `GET` | `/api/timesheet/week` | employee (own) / admin (any) |
| `PUT` | `/api/timesheet/week` | employee (own, current) / admin (any) |
| `GET` | `/timesheet/clock` | — (the clock screen) |
| `GET` | `/api/timesheet/clock` | employee (read today's punch) |
| `POST` | `/api/timesheet/clock/self` | employee (punch from a signed-in session) |
| `POST` | `/api/timesheet/clock` | — (name + PIN in the body; issues no session) |
| `GET` | `/api/timesheet/reports/job-hours` | elevated (admin, manager, payroll, accountant) |
| `GET` | `/api/timesheet/reports/job-employee-hours?job=…` | elevated |
| `GET` | `/api/timesheet/reports/employee-hours?weeks_back=…` | employee |
| `GET` | `/api/timesheet/reports/project-status` | elevated |

The authoritative list, generated from the code, is [`docs/api/API-REFERENCE.md`](../docs/api/API-REFERENCE.md).

Sessions are HMAC-signed bearer tokens, 12 hours, sent as
`Authorization: Bearer …` and held in `sessionStorage` so they do not outlive
the tab on a shared shop PC.

## Before cutover

- [ ] **Change the admin password.** It is still the workbook's original default, which has been readable in the sheet
      (and in this repository) for years, and **the installer's bundled seed carries it** — nothing in the installer, API or
      console can change it. `python -m Timesheet.import_workbook --admin-password '<new>'` regenerates the hash
      ([Security S-0](../docs/security/SECURITY.md#7-known-gaps-and-accepted-risks)).
- [ ] Have each employee set a new PIN — the current ones came from the
      workbook and were never secret.
- [ ] Confirm week numbers and totals against the workbook for the last two
      weeks before switching over.
- [ ] `timesheet.db` is gitignored. It holds PIN hashes and change requests that exist nowhere else, so **back it up**
      with the Hub's other SQLite files — note `deploy/backup.ps1` does not copy it yet
      ([Backup and DR](../docs/operations/BACKUP-AND-DISASTER-RECOVERY.md)).
