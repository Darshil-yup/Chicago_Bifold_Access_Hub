# Data architecture

| | |
|---|---|
| **Status** | Current — verified against the code on 2026-10-08 |
| **Audience** | Engineers, DBAs, anyone reconciling the Hub with Access |
| **Companion docs** | [Architecture](ARCHITECTURE.md) · [Required Access changes](../CLIENT_DATABASE_CHANGES.md) · [Backup and DR](../operations/BACKUP-AND-DISASTER-RECOVERY.md) |

---

## 1. Principles

1. **Access is the system of record.** Anything that has reached Access is final. Anything that has not is
   authoritative *only* in the Hub's queue until it does.
2. **Everything the Hub keeps locally is either disposable or on its way to Access.** The one exception is
   Hub-only state with no Access home (PIN hashes for timesheet staff, change requests, email configuration,
   reminder series) — see §5.
3. **Additive changes only to the client's database.** The Hub adds columns and an index; it never drops or
   restructures an existing table. Every change is applied by a previewable, backed-up, self-verifying tool.
4. **No second writer.** Only the Hub's sync worker writes transactions into Access.

## 2. Data stores

| Store | Location (installed) | Engine | Authority | Rebuildable? |
|---|---|---|---|---|
| `DBMS_be.accdb` | client file share or local disk | MS Access (ACE) | **System of record** | no — back it up |
| `pending_transactions.db` | `C:\ProgramData\Chicago BiFold Access Hub\` | SQLite | Authoritative for un-synced work; also settings, email, reminders | **no** |
| `mirror.db` | same | SQLite, WAL | Read copy | **yes** — `POST /api/mirror/refresh` or wait for the timer |
| `timesheet.db` | same | SQLite | Working copy of hours/punches; authoritative for timesheet PINs, change requests | partly — see §5 |
| `hub.env` | same | text | Configuration and secrets (dashboard password) | no |
| `image_cache/` | same | files | Cache of part images | yes |

Development default paths are beside the code (`access-hub/*.db`); overridden by `DB_PATH`, `MIRROR_DB_URL`,
`TIMESHEET_DB_PATH`. Tests force every path to scratch locations — see [Testing strategy](../engineering/TESTING-STRATEGY.md).

## 3. Data flow

```mermaid
flowchart LR
    subgraph In["Inbound"]
        APP["Worker app<br/>requisition, receiving,<br/>MTO, inventory"]
        TSU["Timesheet / clock UI"]
    end

    subgraph Hub["Hub-owned stores"]
        Q[("queue DB<br/>pending_transactions")]
        T[("timesheet.db")]
        M[("mirror.db")]
    end

    ACC[("MS Access<br/>system of record")]

    APP -->|"POST /api/queue"| Q
    TSU -->|"save week / punch"| T
    T -->|"queue_week / queue_clock_day"| Q
    Q -->|"sync_writer<br/>atomic insert"| ACC
    ACC -->|"read-only refresh<br/>parts, projects, inquiries"| M
    ACC -->|"Q_JobList"| T
    M -->|"GET /api/parts, /projects"| APP
    T -.->|"reconcile<br/>read-only compare"| ACC
```

| Direction | What | Mechanism | Cadence |
|---|---|---|---|
| App → Access | requisition, receiving, MTO, inventory | queue → `sync_writer` | auto-sync (default 15 s) |
| Timesheet → Access | weeks, clock punches | `timesheet.db` + queue → immediate background write-through; retried by auto-sync | per save |
| Access → Hub | parts, projects, inquiries | `mirror.refresh` (read-only) swaps whole tables transactionally | code default 10 min; installer sets 60 s |
| Access → Hub | job list for the timesheet | `job_sync` from saved query `Q_JobList` | with each mirror refresh |
| Access ↔ Hub | integrity check | `timesheet_reconcile` (read-only on both sides) | on demand and after each write |

## 4. Access tables the Hub touches

### Written by the Hub

| Table | By | Purpose |
|---|---|---|
| `T_MTODocs`, `T_MTODocDetails` | MTO and requisition transactions | Make-to-order header and lines |
| `T_PurchasingDocs`, `T_PurchaseDocDetails` | receiving transactions | Receiving header and lines |
| `T_InventoryLog` | inventory transactions; console row editor | Cycle counts (also edited live via `/api/inventory/update_row`) |
| `T_TimeSheetList` | timesheet write-through | One row per employee per week; key `EmpID_YY_WK` (unique index added by the upgrade tool) |
| `T_TimeSheetDetails` | timesheet write-through | Lines with `Time_Sunday`…`Time_Saturday`, `Activity_Total`, `Status`, `Paid_Hours` |
| `T_TimeSheetClocking` | clock write-through | In/out/lunch/duration per day |
| `T_EmployeeClocking` | clock write-through | The legacy clocking table, written in its existing time-of-day format so existing Access forms keep working |
| `T_AppUsers` | PIN set/change, admin | `PinHash`, `PinSetAt`, `IsDisabled`, `MustChangePin` |
| `T_Contacts` | migrations 003/005/006/007; auto-add of a missing Job-Location | Employee and job-site contacts |
| `T_TimeSheetServiceItems` | migration 004; auto-add of a missing service item | Timesheet service items |

### Read by the Hub

`T_Parts`, `T_PartType`, `T_PartDocAttachments` (images), `T_ProjectManagement`, `T_ProjectStatus`,
`T_Inquiry`, `T_InquiryStatus`, `T_InquirySource`, `T_CustomerRole`, `T_ProjectType`, `T_Contacts`, and the saved
query `Q_JobList`.

### Schema changes the Hub requires

Defined in [CLIENT_DATABASE_CHANGES.md](../CLIENT_DATABASE_CHANGES.md); applied by `hub-db-upgrade.exe` (preview →
backup → apply → verify → roll back on failure). In summary: wider `T_AppUsers.Access`, four PIN/state columns on
`T_AppUsers`, hours columns in `T_TimeSheetDetails` widened from integer to `DOUBLE` (so 7.5 h is not stored as 8),
`Status` and `Paid_Hours` added, `T_TimeSheetClocking.Duration` widened, and `T_TimeSheetList` de-duplicated
before its unique index is added.

> **Why the Hub detects columns at runtime.** `app_users.columns_present()` and
> `sync_writer._timesheet_detail_optional_cols()` probe the live schema once per process and degrade gracefully
> (legacy `Password` column; no `Status`/`Paid_Hours`) when the upgrade has not been applied. A Hub deployed ahead
> of the database change therefore keeps working in the old mode instead of failing every login. Restart the
> service after applying an upgrade so the probe re-runs.

### Numbered Access migrations

`access-hub/migrations/` holds forward-only, idempotent scripts applied to the client database (and shipped inside
`.hubpkg` update modules): 001 fractional hours and Bank/Pay state · 002 repair `T_TimeSheetList` keys · 003 map
timesheet employees to `T_Contacts` · 004 missing service items · 005–007 create/register missing workers and
jobs · 008 backfill historical clock rows into both clocking tables · 009 assign PINs to workers registered by 007.

## 5. Hub-owned SQLite schemas

### 5.1 Queue database — `pending_transactions.db`

```mermaid
erDiagram
    pending_transactions ||--o{ sync_log : "sync_run_id"
    pending_transactions {
        int id PK
        text transaction_type "requisition|receiving|mto|inventory|timesheet|clock"
        text payload "JSON object"
        text employee_name
        text client_txn_id "idempotency key"
        text status "pending|synced|needs_review|discarded"
        int attempts
        text last_error
        text access_doc_id "ID of the Access header row"
        int sync_run_id FK
        text created_at
        text synced_at
    }
    sync_log {
        int id PK
        text ran_at
        text trigger "auto|manual"
        int processed
        int succeeded
        int failed
    }
    user_presence {
        text employee_name PK
        text last_seen
    }
    app_settings {
        text key PK
        text value "auto_sync_*, public_app_url, admin_link_url"
    }
    login_attempts {
        text username PK
        int failures
        text locked_until
    }
```

The same file also holds the **email** tables (`email_settings`, `email_secrets`, `email_rules`, `email_outbox`)
and the **reminder** tables (`sender_profiles`, `message_templates`, `followup_series`, `reminder_log`,
`reminder_settings`, `do_not_contact`). They share the file because it is the one durable, already-backed-up
store; they are separate tables with their own access modules (`mailer/email_store.py`,
`mailer/reminder_store.py`) and touch Access not at all — the reminder store makes **zero** changes to the
Access database.

**Rules enforced in code**

- `client_txn_id` makes `POST /api/queue` idempotent.
- For `timesheet` and `clock` rows, saving again **supersedes** (hard-deletes) any *pending* row for the same
  employee and week/day, leaving one queued save each. Rows in `needs_review` are never superseded — a human is
  looking at them.
- `queue_maintenance.py` prunes finished rows only: default **90 days** for `synced`, **30 days** for
  `discarded`. `pending` and `needs_review` are never deleted at any age. It runs as a CLI with a dry-run
  default; **nothing schedules it**, so the table grows until someone runs `--apply`.
- Email secrets are stored encrypted (Windows DPAPI where available); SMTP passwords are write-only through the API.

### 5.2 Mirror database — `mirror.db`

| Table | Source | Key columns |
|---|---|---|
| `parts` | `T_Parts` (+ type, attachments) | `cbf_part_no`, `part_type`, `vendor`, `vendor_part_no`, `finish`, `part_description`, `discontinued`, `has_image` |
| `projects` | `T_ProjectManagement` + status | `project_number`, `project_name`, `status` (`open`/`close`) |
| `inquiries` | `T_Inquiry` + lookups + `T_Contacts` | `inquiry_id`, `inquiry_number`, `customer_*`, `status_*`, `source_*`, `project_*`, `has_customer_email`, `is_broken_link` |
| `mirror_meta` | — | refresh timestamps used for the stale warning |

`replace_parts` / `replace_projects` do a transactional **full swap**: readers see the whole old set or the whole
new set, never a mixture. "Open" projects are those with `Project_Status` 7–18 by default
(`PROJECT_OPEN_MODE`, `PROJECT_ACTIVE_STATUS_MIN/MAX`). Freshness is exposed at `GET /api/mirror/health` and in
`/health`; the Hub serves stale data with a warning rather than failing.

### 5.3 Timesheet database — `timesheet.db`

```mermaid
erDiagram
    employees ||--o{ entries : "employee (name)"
    employees ||--o{ clock_events : "employee (name)"
    employees ||--o{ change_requests : "requester"
    jobs ||--o{ entries : "job (job_name)"
    service_items }o--|| jobs : "by type"
    employees {
        text emp_id PK
        text name UK
        text pin_hash "pbkdf2_sha256"
        text role "employee|manager|payroll|accountant|admin"
        int active
        int contact_id "T_Contacts link"
    }
    jobs {
        int id PK
        int sq
        text customer
        text job_name
        text type "FAB|OVHD|ADM|PTO|DMA"
        int active
    }
    entries {
        text id PK "EmpID+yymmdss+nn"
        text employee
        text job
        text service_item
        real sun_to_sat "7 day columns"
        real total
        text week_start "Sunday, ISO date"
        int week_no "Excel WEEKNUM"
        text status "''|Bank|Pay"
    }
    clock_events {
        int id PK
        text employee
        text work_date UK
        text clock_in
        text clock_out
        int no_lunch
        real duration
    }
    change_requests {
        int id PK
        text requester
        text week_start
        text changes "JSON"
        text status "pending|approved|declined"
        text decided_by
    }
```

Design decisions that matter when reading the data:

- **`week_start` (the Sunday) is the canonical time key.** The source workbook stored only a week number with
  no year, so week 45 of 2025 and week 45 of 2026 collided. `week_no` is kept for display and for Excel's
  `WEEKNUM(…,1)` convention (Sunday start, week 1 contains 1 January) — **not** ISO 8601.
- **Seven day columns, one row per timesheet line** (the workbook's shape). A line's identity includes its
  `status`, so a bank recall (a `Pay` row) does not collide with its `Bank` source.
- **A day is capped at 24 h** (cell and column total) and negative hours are refused at the keyboard and the server.
- **Clock-out earlier than clock-in yields −0.5 h**, deliberately preserved from the workbook's formula so migrated
  and new punches agree. Five such rows exist in the imported history.
- **Job list follows Access.** `job_sync` makes `jobs` match `Q_JobList`: add new, deactivate dropped, reactivate
  returned, follow the customer name. An empty or failed Access read changes nothing, and switching off
  five or more jobs (over half the list) in one pass is refused.
- **Installer seed.** A fresh install copies the bundled `timesheet.db` into place only if the target is missing
  or has zero employees — never over a database workers have used. An earlier-build install has clock history
  back-filled from the seed.

## 6. Consistency model

| Question | Answer |
|---|---|
| Can a submission be lost? | Not after `201`: it is in SQLite on disk. Before `201` it is in the device outbox. |
| Can it be written twice? | Guarded by `client_txn_id`, an `already done` check before the Access write, and one transaction per document. |
| What if Access is down? | Rows stay `pending`; timesheet saves still succeed locally; `/health` reports `degraded`; everything drains when Access returns. |
| What if the Hub dies mid-write? | The row is marked `synced` only after commit. A header-only orphan (crash between header and detail) is covered by a simulated-crash test and is detectable. |
| Are `timesheet.db` and Access always equal? | Eventually. Differences are either `queued` (late) or a real mismatch; `reconcile` reports them separately. |
| Is the mirror consistent with Access? | Eventually, within `MIRROR_REFRESH_SECONDS`. Whole-table swap means never torn. |
| Does the Hub see its own fresh commit immediately? | Not always: ACE can hide a fresh commit from a new reader for ~5 s, so writers use one connection and verification re-checks. |

## 7. Data classification and retention

| Data | Sensitivity | Where | Retention |
|---|---|---|---|
| PIN hashes | Secret-derived | Access `T_AppUsers`, `timesheet.db` | until changed |
| Employee names, hours, punches | Personal / payroll | Access, `timesheet.db`, queue payloads | Access: per client policy. Queue: `synced` 90 d, `discarded` 30 d (manual purge) |
| Customer names and emails | Personal / commercial | Access, `mirror.db` (inquiries) | mirror is replaced each refresh |
| SMTP credentials | Secret | `email_secrets`, encrypted | until changed |
| Dashboard password | Secret | `hub.env` | until changed |
| Logs | Operational; no PII in `/health` | `logs\` | rotating: 5 MB × 10 (`hub.log`), 10 MB (service logs) |
| Part images | Commercial | `image_cache/` | `IMAGE_CACHE_TTL_SECONDS` (24 h) |

Neither database nor `hub.env` is committed to version control (`.gitignore`: `*.db`, `.env`, `production/`,
`dist/`).
