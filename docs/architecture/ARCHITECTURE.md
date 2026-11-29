# Architecture

| | |
|---|---|
| **Status** | Current — verified against the code on 2026-11-20 (branch `refactor/access-gateway`, through `464b8c1`). Revised for the 1.6.x releases: Access-backed domains ([ADR-0013](adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md)), the hosted follow-up page ([ADR-0014](adr/0014-hosted-follow-up-page-with-outbound-pull.md)), contacts, PTO, weekly sign-off, exports. |
| **Audience** | Engineers, technical reviewers, anyone taking over maintenance |
| **Method** | [C4 model](https://c4model.com) for structure, [arc42](https://arc42.org) section order for completeness |
| **Companion docs** | [Data architecture](DATA-ARCHITECTURE.md) · [Integrations and dependencies](INTEGRATIONS-AND-DEPENDENCIES.md) · [Decision records](adr/README.md) · [Functional overview](../product/FUNCTIONAL-OVERVIEW.md) · [Security](../security/SECURITY.md) · [Access control](../security/ACCESS-CONTROL-AND-ROLES.md) · [API reference](../api/API-REFERENCE.md) |

---

## 1. Purpose and goals

Chicago BiFold runs its business on a shared Microsoft Access database (`DBMS_be.accdb`). Warehouse staff
need to record requisitions, receiving, make-to-order (MTO) pulls and cycle counts from phones; the shop
floor needs to record hours and clock in and out. An `.accdb` file cannot safely take concurrent writes from
phones, and a wireless dropout mid-write can corrupt it.

The **Access Hub** is the one process that talks to Access. Every other device talks to the Hub.

The system has grown well past its original scope. Beyond the four warehouse transactions it now runs the **timesheet** (weekly grid, clock, time off, weekly sign-off, exports), a **contacts** module, a **quotes and follow-up** workflow with email and a hosted customer page, and an **owner console** over all of it — and, since 1.6.22, **Access also holds the Hub's own configuration and records**. See the [Functional overview](../product/FUNCTIONAL-OVERVIEW.md) for what each module does.

### Quality goals, in priority order

| # | Quality goal | What it means here |
|---|---|---|
| 1 | **Data integrity** | Access is never corrupted, and no accepted submission is lost or written twice. |
| 2 | **Capture availability** | A worker can always record an action, even when Wi-Fi, the Hub or Access is down. |
| 3 | **Operability by non-specialists** | One PC, one installer, one dashboard. Problems are visible and explainable without a terminal. |
| 4 | **Responsiveness** | Reads come from a local mirror, so the app stays fast regardless of file-server latency. |
| 5 | **Maintainability** | Small modules, hermetic tests, generated reference docs, forward-only migrations. |

### Stakeholders

| Role | Interest |
|---|---|
| Warehouse worker | Fast, forgiving data entry on a phone; never loses work. |
| Shop-floor employee | Clock in/out at a terminal; weekly timesheet; knows what they will be paid for. |
| Owner / administrator | Sees queue health, fixes bad data, manages users, approves requests. |
| Payroll / accountant / manager | Timesheet and job-hour reports; CSV exports. |
| Office staff | Keep using the Access front-end directly against the same database. |
| Maintainer | Can build, test, ship and roll back changes without a site visit. |

## 2. Constraints

| Constraint | Consequence |
|---|---|
| Access `.accdb` is the **system of record** and must stay usable from Access itself. | The Hub adapts to Access's schema; it does not replace it. New Hub needs become *small additive* changes to the database, applied by a safe upgrade tool. |
| Access is reached through the **64-bit Microsoft ACE ODBC driver**. | Windows only. 64-bit Python. The driver cannot coexist with opposite-bitness Office. |
| **One writer** to Access. | A single process, single connection discipline. Concurrency is handled upstream by queuing. |
| Runs on **one ordinary always-on Windows PC** on the shop LAN. | No cloud services, no container orchestration, no external database server. SQLite for the Hub's own state. |
| Client IT is minimal. | One-click installer, bundled Python and driver, self-verifying install, in-place updates with rollback. |
| ACE can hide a fresh commit from a new reader for a few seconds. | Writers re-check after commit; verification reads back through the same connection. |

## 3. System context (C4 level 1)

```mermaid
flowchart LR
    W["Warehouse worker<br/>phone / tablet"]
    E["Shop-floor employee<br/>clock terminal, PC"]
    O["Owner / admin<br/>browser console"]
    F["Office staff<br/>Access front-end"]

    HUB(["Access Hub<br/>(this system)"])
    ACC[("DBMS_be.accdb<br/>MS Access on a file share<br/>SYSTEM OF RECORD")]
    SMTP["Mail provider<br/>(SMTP)"]
    CUST["Customers"]
    NET["Hosted follow-up page<br/>(Netlify)"]
    QB["QuickBooks<br/>(file import)"]

    W -->|"HTTP, same Wi-Fi"| HUB
    E -->|"HTTP"| HUB
    O -->|"HTTP"| HUB
    HUB -->|"ODBC, single writer"| ACC
    F -.->|"direct, unchanged"| ACC
    HUB -->|"SMTP 587/465"| SMTP
    SMTP -.->|"approve / decline links"| O
    SMTP -->|"quote follow-ups"| CUST
    CUST -->|"signed link, answer"| NET
    HUB -->|"pull answers, outbound HTTPS"| NET
    O -.->|"downloads .IIF / CSV"| QB
```

The Hub replaced a Google Sheets backend (retired; see [ADR-0001](adr/0001-hub-as-single-writer-gateway-to-access.md)).
Office staff keep working in Access exactly as before — the Hub is additive, not a migration away from Access.

## 4. Containers (C4 level 2)

```mermaid
flowchart TB
    subgraph Devices["Client devices - no install"]
        APP["Worker app<br/>React Native / Expo, web build<br/>offline outbox on device"]
        TS["Timesheet + clock pages<br/>server-rendered SPA"]
        CON["Owner console<br/>Jinja templates + JS"]
    end

    subgraph HubPC["Hub PC - Windows service ChicagoAccessHub (NSSM)"]
        API["FastAPI application<br/>uvicorn, port 8000<br/>routers, auth, validation"]
        BG["Background workers<br/>(5 daemon threads + flush thread)"]
        QDB[("pending_transactions.db<br/>queue, sync log,<br/>cached email / reminder copy")]
        MDB[("mirror.db<br/>parts, projects, inquiries, contacts")]
        TDB[("timesheet.db<br/>working copy: hours, clock, PTO,<br/>sign-off, access levels")]
    end

    ACC[("DBMS_be.accdb<br/>on file share<br/>records AND Hub settings")]
    SMTP["SMTP provider"]
    NET["Hosted follow-up page<br/>Netlify site + Blobs"]

    APP --> API
    TS --> API
    CON --> API
    API --> QDB
    API --> MDB
    API --> TDB
    BG --> QDB
    BG --> MDB
    BG --> TDB
    BG -->|"ODBC"| ACC
    API -->|"ODBC"| ACC
    BG -->|"SMTP"| SMTP
    BG -->|"pull answers, HTTPS outbound"| NET
```

| Container | Technology | Responsibility | State |
|---|---|---|---|
| **Worker app** | React Native 0.81, Expo 54, expo-router, TypeScript; exported as a static web bundle that the Hub serves at `/` | Four transaction screens (requisition, receiving, MTO, inventory), PIN login, part picker, QR scanner. Durable on-device outbox with a stable `client_txn_id` per submission. | AsyncStorage on the device |
| **Timesheet / clock pages** | Server-delivered single-page HTML at `/timesheet`, `/timesheet/clock` | Weekly entry grid, weekly sign-off, clock log, time off, reports, change requests, handbook, exports; stateless clock terminal. | Session token in `sessionStorage` |
| **Owner console** | Jinja2 templates at `/dashboard` | Queue triage, sync control, users and access levels, timesheets (week, clock, PTO, sign-off), contacts and their documents, quotes and follow-ups, email service, exports. | Signed session cookie |
| **Hub API** | Python 3.10+, FastAPI, Pydantic v2, uvicorn | All HTTP; validation; auth; reads; enqueue. | — |
| **Background workers** | Python `threading` daemon threads | Mirror refresh and Access-backed cache refresh, queue drain, email delivery, reminder scheduling, follow-up answer pull, timesheet write-through. | Reads/writes the three SQLite files and Access |
| **Queue DB** | SQLite | Durable transaction queue, sync log, login lock-out counters, and the Hub's **copy** of the email, reminder and settings records whose record is in Access. | **Authoritative only for work not yet in Access** (`pending` rows) and local counters |
| **Mirror DB** | SQLite, WAL | Read copy of parts, projects, inquiries. | Disposable — rebuilt from Access at any time |
| **Timesheet DB** | SQLite | Employees and PINs, job list, hours and punches, PTO, weekly sign-off, access levels — the copy the screens read. Also timesheet change requests and the session key. | Copy of Access records; **Hub-only** for change requests and the signing key |
| **Access database** | MS Access via pyodbc / ACE | System of record for business data **and** (since 1.6.22) for the Hub's settings, email, follow-ups, access levels, sign-off and time off. Schema version 11. | **Authoritative** |
| **Hosted follow-up page** | Static page and two functions on Netlify, Blobs store | Customer answers to quote follow-up emails; holds them until the Hub collects them. Source in `followup/site`. | Transient: deleted on acknowledgement |
| **Access Hub Manager** | Python + pywebview (Edge WebView2), PyInstaller | A window for applying an update package, merging a test database into the main one, and setting the follow-up keys. Runs on the client PC, not as part of the service. | None |
| **Installer / updater** | PyInstaller, Inno Setup, NSSM, `hub-update.exe` | Install, first-run wizard, DB upgrade, `.hubpkg` updates with rollback. | `C:\ProgramData\Chicago BiFold Access Hub\` |

## 5. Components inside the Hub (C4 level 3)

```mermaid
flowchart LR
    subgraph HTTP["HTTP layer (routers)"]
        R1["main: queue, sync, health, settings, login"]
        R2["auth_routes / worker_auth"]
        R3["mirror.routes, project_routes,<br/>inventory_routes, stats_routes"]
        R4["Timesheet.routes"]
        R5["console_routes, job_routes,<br/>admin_user_routes"]
        R6["inquiry_routes, email_routes,<br/>notification_decision_routes"]
        R7["contact_routes, pto_routes,<br/>admin_unlock_routes, handbook_routes,<br/>quote_response_routes"]
    end

    subgraph Domain["Domain / adapters"]
        RES["resolvers<br/>name to Access ID"]
        SW["sync_writer<br/>atomic Access writes"]
        SR["sync_runner<br/>claim, retry, park"]
        TSQ["ts_queue<br/>timesheet to queue"]
        REC["timesheet_reconcile<br/>cross-check vs Access"]
        JS["job_sync<br/>Q_JobList to jobs"]
        AU["app_users, hub_auth,<br/>login_throttle"]
        EX["export_formats<br/>CSV / Excel / PDF"]
    end

    subgraph AccessDomains["Access-backed domains - X_access.py"]
        AD["email_access, outbox_access, followup_access<br/>access_perms, weeks_access, timeoff_access<br/>employees_access, entries_access, clock_access<br/>contacts_access, board_sync, service_items_access"]
    end

    subgraph Mail["mailer package"]
        N["notify (fail-soft)"]
        ES["email_store (outbox)"]
        SN["sender (backoff)"]
        RS["reminder_scheduler / store"]
        SEC["security (DPAPI, sanitise)"]
    end

    subgraph Stores["Stores"]
        QDB[("queue DB")]
        MS["mirror.store / refresh"]
        TDB[("timesheet DB")]
        ACC[("Access")]
    end

    R1 --> SR
    R1 --> QDB
    R2 --> AU
    R3 --> MS
    R4 --> TSQ
    R4 --> TDB
    R5 --> TDB
    R5 --> REC
    R6 --> ES
    R6 --> RS
    R7 --> AD
    R4 --> EX
    R5 --> EX
    AD --> ACC
    AD --> QDB
    AD --> TDB
    AD --> MS
    TSQ --> QDB
    SR --> RES
    SR --> SW
    SW --> ACC
    RES --> ACC
    AU --> ACC
    MS --> ACC
    JS --> ACC
    JS --> TDB
    REC --> ACC
    REC --> TDB
    N --> ES
    SN --> ES
    RS --> ES
    RS --> MS
```

### Background workers

All started from the FastAPI `lifespan` in `access-hub/main.py`; all are daemon threads, so none can block shutdown.

| Worker | Thread name | Cadence | Does |
|---|---|---|---|
| Mirror refresh | `mirror-refresh` | every `MIRROR_REFRESH_SECONDS` (code default 600, **installer sets 60**; floor 30; off when `0`) | `mirror.refresh.refresh_all()`: reads parts, projects, inquiries and contacts from Access and swaps them into the mirror, then re-reads every Access-backed domain into its Hub copy (job list, project board, service items, time off, email, follow-ups, outbox, weekly sign-off, clock, workers, timesheet lines, access levels — [ADR-0013](adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md)). |
| Auto-sync | `auto-sync` | every `auto_sync_seconds` (default 15, bounds 5–3600) when enabled | Drains `pending` rows into Access. The enabled flag and interval are re-read each tick, so changing them needs no restart. |
| Email sender | `email-sender` | every `EMAIL_CHECK_INTERVAL_SECONDS` (default 5) | Drains the outbox through the configured provider with backoff. |
| Reminder scheduler | `reminder-scheduler` | periodic | Dispatches due follow-up reminders inside the business-hours window. |
| Follow-up pull | `followup-pull` | every `FOLLOWUP_PULL_SECONDS` (60) | Collects customer answers from the hosted page and applies each once; idle until a page address and `FOLLOWUP_PULL_KEY` are set ([ADR-0014](adr/0014-hosted-follow-up-page-with-outbound-pull.md)). |
| Write-through flush | on demand (`flush_async`) | after each timesheet/clock save | Pushes `timesheet` and `clock` rows to Access immediately, off the request thread. |

`GET /health` reports whether the sync and mirror threads are actually **alive**, not merely configured — a dead
thread otherwise looks identical to a healthy one while nothing reaches Access. **It does not report the email, reminder or follow-up threads** ([Monitoring](../operations/MONITORING-AND-ALERTING.md)).

## 6. Runtime views

### 6.1 A worker transaction

```mermaid
sequenceDiagram
    autonumber
    actor W as Worker
    participant A as App (outbox)
    participant H as Hub API
    participant Q as Queue DB
    participant S as Auto-sync
    participant X as MS Access

    W->>A: Submit requisition
    A->>A: Persist to outbox with client_txn_id
    A->>H: POST /api/queue (Bearer token)
    H->>H: Validate shape
    H->>Q: INSERT (or return existing row for same client_txn_id)
    H-->>A: 201 queued
    A->>A: Remove from outbox
    loop every sync interval
        S->>Q: Claim pending rows
        S->>S: Resolve part / project / employee to Access IDs
        alt unresolvable
            S->>Q: status = needs_review (permanent)
        else resolvable
            S->>X: Atomic header + detail insert, one connection
            alt Access locked or unreachable
                S->>Q: stay pending, attempts + 1
            else committed
                S->>X: Read back to verify
                S->>Q: status = synced, store access_doc_id
            end
        end
    end
```

Queue row life cycle:

```mermaid
stateDiagram-v2
    [*] --> pending: POST /api/queue
    [*] --> draft: POST /api/queue with hold (inventory counts saved for review)
    draft --> pending: worker submits the reviewed counts
    draft --> [*]: worker deletes the draft
    pending --> synced: written to Access
    pending --> pending: transient failure, attempts plus 1
    pending --> needs_review: permanent reason or attempts reach SYNC_MAX_ATTEMPTS
    needs_review --> pending: owner fixes data and retries
    needs_review --> discarded: owner gives up
    pending --> discarded: owner discards
    synced --> [*]
    discarded --> [*]
```

A `draft` row (inventory counts a worker saved for review, `inventory_drafts.py`) is held in the same table, is **never synced**, and becomes an ordinary `pending` row only when the worker submits it; nothing reaches Access before then.

*Permanent reasons* (`unresolved_fields`, `unknown_type`) never succeed on retry, so they are parked
immediately for a person rather than burning the retry budget. A bad row never blocks the rows behind it.

### 6.2 Timesheet and clock — write-through with reconciliation

```mermaid
sequenceDiagram
    autonumber
    actor U as Employee
    participant T as Timesheet routes
    participant D as timesheet.db
    participant Q as Queue DB
    participant F as flush_async
    participant X as MS Access

    U->>T: PUT /api/timesheet/week (or clock punch)
    T->>D: Save and validate in one transaction
    T->>Q: queue_clock_day / queue_week (supersedes older pending rows for that week)
    T-->>U: 200 saved (never waits on Access)
    T->>F: kick
    F->>X: write_timesheet_transaction / write_clock_transaction
    F->>X: read the record back
    F->>D: compare and log on mismatch, never raises
    Note over Q,X: If Access is down the row stays queued<br/>and auto-sync retries it
```

Edits can also arrive from the other side: lines typed or changed **directly in Access** are read back into the Hub (`entries_access.py`), a worker's PIN, active flag and name are agreed in both directions (`employees_access.py`), and a week set back to `open` in Access reaches the Hub within a minute.

`GET /api/dashboard/timesheets/reconcile` runs the full read-only cross-check between `timesheet.db` and Access
for a date range. It compares **line count and per-day hours** for weeks, and **clock-in, clock-out (to the minute)
and duration (to 0.01 h)** for clock days. Rows still in the retry queue are reported as `queued` (late), not
as mismatches (wrong). Because Access can show a new reader stale data for ~5 s after a commit, the comparison is repeated
after about 6 s and only differences that **persist** are reported. All timesheet/clock writes share **one dedicated,
lock-serialised Access connection** (reopened after 30 s idle): two connections doing find-then-insert duplicated rows.

### 6.3 Sign-in

Three credential stores exist. One form (`/login`) fronts the console and the timesheet; the worker app has its own PIN screen:

```mermaid
flowchart TD
    L["/login - one Username + Password form"] --> Q{"Is the username the owner's?"}
    Q -->|"Owner username + dashboard password"| D["Console session cookie<br/>cbf_hub_dash"]
    Q -->|"No: try name + PIN as a timesheet employee"| T["Timesheet token<br/>role from timesheet.db"]
    WA["Worker app PIN screen"] --> AL["POST /api/auth/login<br/>T_AppUsers in Access"]
    AL --> WT["Worker token<br/>+ offline verifier"]
```

| Credential | Stored in | Hash | Throttle |
|---|---|---|---|
| Console password | `hub.env` (`DASHBOARD_PASSWORD`), paired with the fixed owner username (`OWNER_USERNAME` in `main.py`) | compared in constant time (`hmac.compare_digest`) | none — see Security, known gaps |
| Worker app PIN | Access `T_AppUsers.PinHash` | PBKDF2-SHA256, 200 000 iterations, per-user salt; legacy HMAC/plaintext upgraded silently on next login | `login_attempts` in the queue DB: 5 failures → 15 min |
| Timesheet PIN | `timesheet.db` `employees.pin_hash` **plus a clear-text `pin` copy**, agreed with Access `T_Contacts.Password` ([ADR-0015](adr/0015-owner-visible-timesheet-pins-shared-with-access.md), [S-17](../security/SECURITY.md#7-known-gaps-and-accepted-risks)) | same hash format, shared `hub_auth` code | own `login_attempts` table: 5 failures → 10 min by default, **editable on the dashboard** |

The two PIN stores are throttled separately on purpose: a timesheet employee and a mobile user who share a
name must not share a lockout counter. See [ADR-0006](adr/0006-pbkdf2-pins-with-lockout-as-the-primary-defence.md).

### 6.4 Email approval

A worker's timesheet change request or forgot-PIN request creates a pending record and calls `notify(...)`,
which is **fail-soft**: it never raises and never blocks the worker's action. The admin email carries
Accept / Decline links containing an HMAC-signed, single-purpose, time-limited token (default 7 days); the link
opens a review card on the Hub, where the decision is recorded. The same request can be decided from the console
instead. Time-off requests work the same way with a `time-off`-purpose token, and the decision is written to Access `T_Timeoff_logs`. See [ADR-0009](adr/0009-durable-email-outbox-and-fail-soft-notifications.md).

### 6.5 A setting changed in the console or in Access

```mermaid
sequenceDiagram
    autonumber
    actor O as Owner
    participant H as Hub API
    participant X as MS Access
    participant C as Hub copy (SQLite)
    participant M as mirror-refresh (every 60 s)

    O->>H: Save an alert rule / access level / address
    H->>X: Write the row first (T_Email_*, T_Timesheet_Access*, T_Hub_Settings)
    H->>C: Update the Hub's copy
    H-->>O: Saved
    Note over O,M: Or someone edits the Access table directly
    M->>X: Re-read every Access-backed table
    M->>C: Replace the copy, except rows changed in the last 30 s<br/>or still marked access_dirty
```

Timesheet lines and weekly sign-off use the other order — saved in the Hub first, written to Access straight after, and re-sent by the next refresh if Access was busy. The rules are in [ADR-0013](adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md).

### 6.6 A customer answers a quote follow-up

The email carries a signed link to the hosted page, not to the Hub. The customer confirms an answer on the page, which stores it; the Hub pulls it outbound every minute, applies it once (stop, pause, remind later, do-not-contact, or keep), writes `Customer_Response_A/B/Date` and any status change to `T_Inquiry`, and emails the staff. The sequence is in [ADR-0014](adr/0014-hosted-follow-up-page-with-outbound-pull.md).

### 6.7 Start-up

`lifespan()` initialises the queue, timesheet, email and reminder databases (idempotent `CREATE TABLE IF NOT
EXISTS` plus additive column checks), **reads every Access-backed domain into its Hub copy** (each in its own `try`, so one missing Access table cannot stop start-up), then starts the workers. The packaged launcher first loads `hub.env`,
exports the SQLite paths into the environment, seeds `timesheet.db` from the bundled roster **only** if it is
missing or has no employees, and runs the first-run wizard if `DASHBOARD_PASSWORD` is unset.

## 7. Deployment view

```mermaid
flowchart LR
    subgraph LAN["Shop LAN - one subnet"]
        P["Phones / tablets"]
        PC["Warehouse and office PCs<br/>browser only"]
        subgraph Hub["Hub PC - fixed IP, never sleeps"]
            SVC["ChicagoAccessHub service<br/>access-hub.exe :8000"]
            PD["ProgramData / Chicago BiFold Access Hub<br/>hub.env, *.db, logs, updates"]
            PF["Program Files / Chicago BiFold Access Hub<br/>binaries, templates, static"]
        end
        FS[("File share or local disk<br/>DBMS_be.accdb")]
    end
    P --> SVC
    PC --> SVC
    SVC --> PD
    SVC --> FS
    PC -.->|"Access front-end, direct"| FS
```

| Aspect | Decision |
|---|---|
| Process model | One Windows service (`ChicagoAccessHub`) wrapping `access-hub.exe` via NSSM; `SERVICE_AUTO_START`; NSSM's default restart-on-exit policy; stdout/stderr to `logs\service-stdout.log` / `service-stderr.log`, rotated at 10 MB. |
| Port | TCP 8000. The installer adds an inbound allow rule named `Chicago BiFold Access Hub` with `profile=any` (so it also applies on a Public network profile); the older PowerShell path (`deploy/install.ps1`) limits it to Domain and Private. See [Security](../security/SECURITY.md#7-known-gaps-and-accepted-risks). |
| Service identity | `LocalSystem` for a local database; a named account with Modify rights on the share and the **folder** (for the `.laccdb` lock file) when the database is on a UNC path. A service cannot see mapped drive letters. |
| Writable state | `C:\ProgramData\Chicago BiFold Access Hub\` — survives uninstall, so a reinstall keeps the queue. Never on the share. |
| Updates | Full installer, or a `.hubpkg` module applied by `hub-update.exe` with snapshot and automatic rollback. See [Deployment and release](../release/DEPLOYMENT-AND-RELEASE.md). |
| Network | Fixed IP via DHCP reservation. Phones and the onboarding QR point at it. Outbound 587/465 only if email is enabled; outbound 443 to the follow-up page. See [Network setup](../NETWORK_SETUP.md) and [Integrations](INTEGRATIONS-AND-DEPENDENCIES.md). |

## 8. Cross-cutting concepts

| Concept | How it is done | Where |
|---|---|---|
| **Single writer** | One process owns the Access connection; writes go through the queue. | `sync_runner`, `sync_writer` |
| **Idempotency** | `client_txn_id` unique per submission; an `already done` check on the writer; supersede rules collapse repeated timesheet saves for the same week/day. | `database.enqueue_transaction`, `sync_runner._already_done` |
| **Atomic Access writes** | Header and detail rows in one transaction; pre-validation aborts before touching Access; failures roll back. | `sync_writer` |
| **Retry with a budget** | Transient failures stay `pending` until `SYNC_MAX_ATTEMPTS`; lock errors do not consume the budget. | `sync_runner.record_failure_in_sqlite` |
| **Access-backed domains** | Every Hub-owned record has an Access table; the Hub keeps a copy re-read about every minute; edits go to Access first (or Hub first with a dirty flag); Access wins conflicts; a missing table degrades one feature. | `*_access.py`, `mirror.refresh.refresh_all` ([ADR-0013](adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md)) |
| **Fail-soft side effects** | Notifications, write-through, verification and reconciliation log and swallow errors; they never turn a good save into a worker-visible error. | `mailer.notify`, `ts_queue`, `timesheet_reconcile` |
| **Stateless sessions** | HMAC-signed tokens/cookies: `name.role.expiry.mac`. A restart does not sign anyone out mid-shift. | `worker_auth`, `dashboard_auth`, `Timesheet.auth` |
| **Staged enforcement** | Worker auth is issued and accepted now, enforced later by a flag. | `REQUIRE_WORKER_AUTH` |
| **Layered configuration** | Process env and `hub.env` → defaults in `config.py` → runtime settings recorded in Access (`T_Hub_Settings`, `T_Email_*`) that the console edits live and the Hub re-reads. Runtime values win for the few that are runtime-editable (auto-sync, app URL, email). | [Configuration reference](../operations/CONFIGURATION-REFERENCE.md) |
| **Time** | Stored as UTC ISO-8601. Business-hours logic (reminders) uses `America/Chicago` with DST, implemented without `tzdata` so it works offline. | `mailer.timezone` |
| **Logging** | `hub.log`, rotating (5 MB × 10), plus service stdout/stderr. No PII in `/health`. | `logging_setup` |
| **One export engine** | Every list exports through one function: CSV (bytes unchanged), Excel, PDF; QuickBooks `.IIF` separately. | `export_formats.py` ([ADR-0016](adr/0016-one-export-engine-with-byte-stable-csv.md)) |
| **Role x resource permissions** | A table in Access decides what each role may view or edit, on one's own and on others' records, checked on every request. | `Timesheet/access.py`, `access_perms.py` ([Access control](../security/ACCESS-CONTROL-AND-ROLES.md)) |
| **Schema evolution** | Additive `CREATE ... IF NOT EXISTS` for SQLite; numbered forward-only scripts for Access; a preview/apply/verify upgrade tool for the client (schema version 11) and a data-merge tool for bringing a test copy's rows into the main database. | `migrations/`, `deploy/database-changes/`, `hub-db-upgrade.exe` |

## 9. Quality scenarios

| Scenario | Mechanism | Evidence |
|---|---|---|
| Wi-Fi drops while a worker submits | On-device outbox; same `client_txn_id` on every retry; Hub dedupes. | `inventory/frontend/lib/outbox.ts`; `test_worker_resilience.py` |
| Hub is killed mid-sync | Row is only marked synced after commit; the idempotency check makes re-running safe. | `test_batch_isolation.py`, `test_sync_runner.py`, `test_integration_stress.py` |
| One user holds an Access record lock | Write waits ~5 s per attempt, then the row stays queued and retries without consuming its budget. | `test_sync_runner.py`, `test_load_concurrency.py` (slow) |
| A bad part number is submitted | Pre-validation fails before any Access write; row parks in `needs_review`; the queue keeps flowing. | `test_resolvers.py`, `test_sync_writer.py` |
| The Hub PC reboots | Queue is SQLite on disk; service auto-starts; rows resume. | `test_queue_maintenance.py`; runbook |
| Access is unreachable for hours | `/health` → `degraded`; the admin is emailed once (de-duplicated 30 min) **provided something polls `/health`** ([Monitoring §1](../operations/MONITORING-AND-ALERTING.md)); everything stays queued. | `test_health.py`, `test_mailer_events.py` |
| A mistyped PIN is guessed 10 000 times | Lockout after 5 failures per name; no user enumeration in error text. | `test_login_throttle.py`, `test_auth_routes.py` |
| The Hub PC is lost | Configuration, outbox, schedules, sign-off, time off and PINs are in Access; reinstall and re-enter the follow-up keys and SMTP password. | [Backup and DR](../operations/BACKUP-AND-DISASTER-RECOVERY.md); `test_*_access.py` |
| The hosted follow-up page is unreachable | Answers wait on the host; the Hub retries every minute; an answer is applied once. | `test_followup_pull.py` |
| A bad update is applied | Snapshot before apply; automatic rollback on any failure; hash and version verification. | `deploy/installer/hub_update/test_*.py` |

## 10. Technology stack

| Layer | Choice | Version in the build environment |
|---|---|---|
| Language | Python | 3.10.11 (installer requires 3.10+, 64-bit) |
| Web framework | FastAPI / Starlette / uvicorn | 0.141.1 / 1.6.0 / 0.52.4 |
| Validation | Pydantic v2 | 2.13.5 |
| Templates | Jinja2 | 3.1.6 |
| Access driver | pyodbc + Microsoft ACE 2016 Redistributable (x64) | 5.3.0 |
| QR codes | segno | 1.6.1 |
| Exports | openpyxl / reportlab / olefile (Outlook templates) | 3.1.5 / 5.0.1 / 0.47 |
| Hosted page | Netlify static site, 2 functions, `@netlify/blobs`; Node built-in test runner | Node v25.2.1 (dev) |
| Manager window | pywebview + Edge WebView2 | — |
| Local storage | SQLite (WAL for the mirror) | stdlib |
| Worker app | React Native / Expo / expo-router | RN 0.81.5, Expo ~54, React 19.1 |
| Packaging | PyInstaller, Inno Setup 6, NSSM | PyInstaller 6.22.3 |
| Tests | pytest | 9.1.1 |

## 11. Risks and technical debt

Tracked in [Roadmap and technical debt](../ROADMAP.md), with each item tied to the code that causes it.
The architecturally significant ones:

- Worker-facing writes are open until `REQUIRE_WORKER_AUTH` is enabled — safe only on a trusted LAN ([S-1](../security/SECURITY.md#7-known-gaps-and-accepted-risks)).
- Timesheet PINs are kept in clear text and mirrored to Access and exports ([S-17](../security/SECURITY.md#7-known-gaps-and-accepted-risks)).
- The Access file is now part of the security perimeter: editing its `T_Hub_*`, `T_Email_*`, `T_Followup_*` and `T_Timesheet_Access*` tables changes Hub behaviour ([S-19](../security/SECURITY.md#7-known-gaps-and-accepted-risks)).
- A third party (Netlify) holds the public follow-up page and two shared secrets ([S-21](../security/SECURITY.md#7-known-gaps-and-accepted-risks)).
- The bundled `backup.ps1` still copies almost nothing on an installer install; `hub.env`, the pending queue and timesheet change requests are the Hub-only state left ([S-11](../security/SECURITY.md#7-known-gaps-and-accepted-risks)).
- Several files are very large: `main.py` (1 526 lines), `console_routes.py` (1 886), `sync_writer.py` (1 537), and two single-file pages, `dashboard.html` (9 688 lines of HTML, CSS and script) and `timesheet.html` (4 285); the ~1-minute refresh reads a dozen Access tables, so Access lock exposure grows with every new domain.
