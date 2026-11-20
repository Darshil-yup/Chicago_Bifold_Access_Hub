# Data architecture

| | |
|---|---|
| **Status** | Current — verified against the code on 2026-11-20 (through `464b8c1`). Revised for Access schema version 11 and [ADR-0013](adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md). |
| **Audience** | Engineers, DBAs, anyone reconciling the Hub with Access |
| **Companion docs** | [Architecture](ARCHITECTURE.md) · [Complete list of Access changes](../ACCESS-DATABASE-CHANGES-LIST.md) · [Data privacy](../security/DATA-PRIVACY.md) · [Backup and DR](../operations/BACKUP-AND-DISASTER-RECOVERY.md) |

---

## 1. Principles

1. **Access is the system of record** — for business data **and**, since 1.6.22, for the Hub's own settings, email, follow-ups, access levels, weekly sign-off and time off. Anything that has reached Access is final.
   Anything that has not is authoritative *only* in the Hub's queue until it does.
2. **The Hub keeps copies, not originals.** Each Access-backed domain has a Hub copy that is re-read from Access about once a minute ([ADR-0013](adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md)).
   What stays Hub-only is short: the pending queue and sync log, login lock-out counters, timesheet change requests, the session-signing key, the list of follow-up answers already collected, and `hub.env`.
3. **Additive changes only to the client's database.** The Hub adds columns, tables and an index; it never drops or restructures an existing table. Every change is applied by a previewable, backed-up, self-verifying tool, and the Hub degrades one feature (not all of them) when a table is missing.
4. **No second writer** for business transactions. Only the Hub's sync worker writes them into Access. (Office staff may edit Access directly; the Hub reads those edits back.)

## 2. Data stores

| Store | Location (installed) | Engine | Authority | Rebuildable? |
|---|---|---|---|---|
| `DBMS_be.accdb` | client file share or local disk | MS Access (ACE) | **System of record** | no — back it up |
| `pending_transactions.db` | `C:\ProgramData\Chicago BiFold Access Hub\` | SQLite | Authoritative for **un-synced work** (`pending` rows) and local counters. Also holds the Hub's *copy* of the email, reminder and settings records whose record is in Access | the copies rebuild from Access; **the pending queue does not** |
| `mirror.db` | same | SQLite, WAL | Read copy | **yes** — `POST /api/mirror/refresh` or wait for the timer |
| `timesheet.db` | same | SQLite | Copy of the Access records the timesheet screens read (hours, punches, PTO, sign-off, access levels, workers). **Hub-only:** timesheet change requests and the session-signing key | mostly — see §5.3 |
| `hub.env` | same | text | Configuration and secrets (dashboard password, `FOLLOWUP_SECRET`, `FOLLOWUP_PULL_KEY`) | no — re-create with the wizard / Manager |
| Hosted follow-up page store | Netlify Blobs | key-value | Customer answers until the Hub collects them | n/a — transient |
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
| Access ↔ Hub | settings, email rules/templates/mailboxes, outbox, follow-up schedules, access levels, weekly sign-off, time off, workers' PIN/active/name, clock, timesheet lines, service items, project board | the `*_access.py` modules; **Access first** or **Hub first with a dirty flag**, per domain ([ADR-0013](adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md)) | with each mirror refresh (installer: 60 s) |
| Netlify → Hub | customer answers to quote follow-ups | `followup_pull` over outbound HTTPS, applied once, then acknowledged | every 60 s ([ADR-0014](adr/0014-hosted-follow-up-page-with-outbound-pull.md)) |
| Hub → Access | contacts, contact documents (add, edit, deactivate, delete) | `contacts_access`, straight to Access, then the mirror row is updated | per request |
| Access ↔ Hub | integrity check | `timesheet_reconcile` (read-only on both sides) | on demand and after each write |

## 4. Access tables the Hub touches

The authoritative, plain-language list is [ACCESS-DATABASE-CHANGES-LIST.md](../ACCESS-DATABASE-CHANGES-LIST.md); `deploy/database-changes/upgrade_database.py` applies it (`SCHEMA_VERSION = 11`, recorded in `T_HubSchema`).

### Existing client tables the Hub writes

| Table | By | Purpose |
|---|---|---|
| `T_MTODocs`, `T_MTODocDetails` | MTO and requisition transactions | Make-to-order header and lines |
| `T_PurchasingDocs`, `T_PurchaseDocDetails` | receiving transactions | Receiving header and lines |
| `T_InventoryLog` | inventory transactions; console row editor | Cycle counts (also edited live via `/api/inventory/update_row`) |
| `T_TimeSheetList` | timesheet write-through | One row per employee per week; key `EmpID_YY_WK` (unique index added by the upgrade tool) |
| `T_TimeSheetDetails` | timesheet write-through | Lines with `Time_Sunday`…`Time_Saturday`, `Activity_Total`; `Status` (approval state or legacy Bank/Pay) and `Paid_Hours` (clocked time plus paid time off, rounded to 15 minutes per day) |
| `T_TimeSheetClocking` | clock write-through | In/out/lunch/duration per day |
| `T_EmployeeClocking` | clock write-through | The legacy clocking table, in its existing time-of-day format so existing Access forms keep working |
| `T_AppUsers` | PIN set/change, admin | `PinHash`, `PinSetAt`, `IsDisabled`, `MustChangePin` |
| `T_Contacts` | Contacts module; `employees_access`; auto-add of a missing job-site contact | Contact fields (see [Data privacy §2](../security/DATA-PRIVACY.md)); `Password` carries a worker's 4-digit PIN ([ADR-0015](adr/0015-owner-visible-timesheet-pins-shared-with-access.md)); `Joining Date`, `Probation Days`, `Previous Service Years` |
| `T_Inquiry` | follow-up answers, Do-Not-Contact, duplicate quote | `Customer_Response_A/B/Date`, `Do_Not_Contact`, `Recipient_Email`, `Duplicate_Of`; `Inquiry_Status` moves only while it is still "Quote Submitted" |
| `T_TimeSheetServiceItems` | `service_items_access`; migration 004 | Timesheet service items (the Hub adds missing ones; never renames or removes) |

### Tables the upgrade tool creates for the Hub

| Group | Tables | Holds |
|---|---|---|
| Time off | `T_Timeoff_logs`, `T_Timeoff_Balances`, `T_Timeoff_Policy`, `T_Timeoff_AbsenceType`, `T_Timeoff_Type`, `T_Timeoff_ApprovalStatus` | One row per day off (status 1 Pending, 2 Approved, 3 Declined, 4 Revoked — **do not renumber**); yearly balances; the accrual rules |
| Email | `T_Email_AlertRules`, `T_Email_Templates`, `T_Email_Mailboxes`, `T_Email_Settings`, `T_Email_Secrets`, `T_Email_Outbox` | Who is told about what; follow-up templates; sending mailboxes; mail-server settings; **DPAPI-encrypted** mailbox passwords; every queued/sent/failed email |
| Follow-ups | `T_Followup_Schedules`, `T_Followup_Settings`, `T_Followup_SendLog` | Reminder schedules, settings, and one row per reminder sent (times in **UTC**) |
| Hub settings | `T_Hub_Settings` | Link addresses, `hours_display`, timesheet lock-out limits, the admin-unlock hash |
| Permissions | `T_Timesheet_AccessRoles`, `T_Timesheet_AccessUsers` | Role defaults and per-worker overrides ([Access control](../security/ACCESS-CONTROL-AND-ROLES.md)) |
| Sign-off | `T_Timesheet_Weeks` | One row per worker per week: status, who/when, hours, *Unlocked* |
| Documents | `T_ContactDocAttachments` (version 11) | One row per file attached to a contact |
| Version | `T_HubSchema` | One row per applied schema version |

### Read by the Hub

`T_Parts`, `T_PartType`, `T_PartDocAttachments` (images), `T_ProjectManagement`, `T_ProjectStatus`, `T_InquiryStatus`, `T_InquirySource`, `T_CustomerRole`, `T_ProjectType`, `T_Zip` (the Contacts ZIP lookup),
`T_Directory` (where document folders live — the Hub reads it only for the contact-documents folder), and the saved query `Q_JobList`.

> **Why the Hub detects columns and tables at runtime.** `app_users.columns_present()`, `sync_writer._timesheet_detail_optional_cols()` and each `*_access.py` module probe the live schema and degrade gracefully (legacy `Password` column; no `Status`/`Paid_Hours`; "Documents need the database update";
> `EmailConfigUnavailable`) when the upgrade has not been applied. A Hub deployed ahead of the database change therefore keeps working in a reduced mode instead of failing every request. Restart the service after applying an upgrade so the probe re-runs.

### Schema change history

`access-hub/migrations/` holds the first nine forward-only, idempotent scripts: 001 fractional hours and Bank/Pay state · 002 repair `T_TimeSheetList` keys · 003 map timesheet employees to `T_Contacts` · 004 missing service items · 005–007 create/register
missing workers and jobs · 008 backfill historical clock rows into both clocking tables · 009 assign PINs to workers registered by 007. **Later changes (time off, email, follow-ups, settings, permissions, sign-off, contact documents) are made by the upgrade tool itself**, which is idempotent, backs up first, verifies, and restores on failure.

### Merging a test database into the main one

`deploy/database-changes/merge_databases.py` (the `Merge-Databases.exe` in the delivery folder) copies **only the rows the main database lacks** from a test copy — timesheet weeks, punches, time off, quotes, people, jobs — never overwriting or deleting. Because two copies hand out the same new ID numbers to different rows, it recognises
work records by their content, not their ID. It previews, makes a backup, copies, then re-checks. See [DATA-MERGE-README](../../deploy/installer/delivery/DATA-MERGE-README.md).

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
        text status "pending|synced|needs_review|discarded|draft"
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

The same file also holds the Hub's **copy** of the **email** tables (`email_settings`, `email_secrets`, `email_rules`, `email_outbox`) and the **reminder** tables (`sender_profiles`, `message_templates`, `followup_series`,
`reminder_log`, `reminder_settings`, `do_not_contact`), plus `followup_pulled` (the ids of customer answers already collected, so none is applied twice) and `*_dirty` marker tables for rows waiting to be written to Access.
**Their record is in Access** (`T_Email_*`, `T_Followup_*`, `T_Hub_Settings` — [ADR-0013](adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md)); the Hub edits Access first and re-reads it about once a minute. An earlier version of this document said the
reminder store made no changes to Access; that stopped being true in 1.6.22. The access modules are `mailer/email_store.py` and `mailer/reminder_store.py` (the Hub-side copies) and `email_access.py`, `outbox_access.py`, `followup_access.py` (the Access side).

**Rules enforced in code**

- `client_txn_id` makes `POST /api/queue` idempotent.
- For `timesheet` and `clock` rows, saving again **supersedes** (hard-deletes) any *pending* row for the same
  employee and week/day, leaving one queued save each. Rows in `needs_review` are never superseded — a human is
  looking at them.
- `queue_maintenance.py` prunes finished rows only: default **90 days** for `synced`, **30 days** for
  `discarded`. `pending` and `needs_review` are never deleted at any age. It runs as a CLI with a dry-run
  default; **nothing schedules it**, so the table grows until someone runs `--apply`.
- Email secrets are stored encrypted (Windows DPAPI where available, in `T_Email_Secrets` and the local copy); SMTP passwords are write-only through the API.

### 5.2 Mirror database — `mirror.db`

| Table | Source | Key columns |
|---|---|---|
| `parts` | `T_Parts` (+ type, attachments) | `cbf_part_no`, `part_type`, `vendor`, `vendor_part_no`, `finish`, `part_description`, `discontinued`, `has_image` |
| `projects` | `T_ProjectManagement` + status | `project_number`, `project_name`, `status` (`open`/`close`) |
| `inquiries` | `T_Inquiry` + lookups + `T_Contacts` | `inquiry_id`, `inquiry_number`, `customer_*`, `status_*`, `source_*`, `project_*`, `has_customer_email`, `is_broken_link` |
| `contacts` | `T_Contacts` | every contact field in `contacts_rules.FIELDS`, plus `active`, audit columns and a `search_text` column for the per-field search |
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
  `status`. **Bank hours were removed from the app in 1.6.0** (the recall endpoint and balance are gone); `Bank` and `Pay` values still round-trip to Access, so historic rows are unharmed.
- **Paid hours are rounded to the nearest 15 minutes per day**, and **logged hours may not exceed clocked hours** (a save that would is refused with 422; `TS_LIMIT_LOGGED_TO_CLOCKED=0` turns that off).
- **A day is capped at 24 h** (cell and column total) and negative hours are refused at the keyboard and the server.
- **Clock-out earlier than clock-in yields −0.5 h**, deliberately preserved from the workbook's formula so migrated
  and new punches agree. Five such rows exist in the imported history.
- **Job list follows Access.** `job_sync` makes `jobs` match `Q_JobList`: add new, deactivate dropped, reactivate
  returned, follow the customer name. An empty or failed Access read changes nothing, and switching off
  five or more jobs (over half the list) in one pass is refused.
- **Weekly sign-off is final.** Submitting locks the week; only a manager reopens it ([Access control §4](../security/ACCESS-CONTROL-AND-ROLES.md)). The record is Access `T_Timesheet_Weeks`; `week_status.access_dirty` marks a row waiting to be written.
- **Time off lives in Access.** `pto_*` tables are a cache; a request is a `Pending` row per day in `T_Timeoff_logs`, decided on the dashboard or from an emailed link, and approved days put hours on the timesheet.
- **Installer seed.** A fresh install copies the bundled `timesheet.db` into place only if the target is missing
  or has zero employees — never over a database workers have used. An earlier-build install has clock history
  back-filled from the seed.

### 5.4 More tables in `timesheet.db` (copies of Access records unless noted)

| Table | Columns (abridged) | Record |
|---|---|---|
| `pto_staff` | `contact_id`, `name`, `status`, `hire_date`, `prior_years` | Access `T_Contacts` (+ joining date, previous service) |
| `pto_balances` | `contact_id`, `year`, `beginning`, `worked_before`, `counted_from`, `ending`, `confirmed_date` | Access `T_Timeoff_Balances` |
| `pto_absences` | `contact_id`, `day`, `kind`, `approval`, `hours`, `status`, `request_id`, `approved_by`, `approval_date` | Access `T_Timeoff_logs` |
| `pto_policy` | `name`, `value` | Access `T_Timeoff_Policy` |
| `access_roles` | `role`, `resource`, `permission`, `allow_self`, `allow_others` | Access `T_Timesheet_AccessRoles` |
| `access_overrides` | `employee`, `resource`, `permission`, `allow_self`, `allow_others` | Access `T_Timesheet_AccessUsers` |
| `week_status` | `employee`, `week_start`, `status`, `unlocked`, `submitted_at/by`, `decided_at/by`, `note`, `total_hours`, `access_dirty` | Access `T_Timesheet_Weeks` |
| `change_requests` | `requester`, `entry_id`, `week_start`, `reason`, `changes` (JSON), `status`, `decided_by` | **Hub-only** |
| `settings` | `key`, `value` (including the session-signing key) | **Hub-only** |

## 6. Consistency model

| Question | Answer |
|---|---|
| Can a submission be lost? | Not after `201`: it is in SQLite on disk. Before `201` it is in the device outbox. |
| Can it be written twice? | Guarded by `client_txn_id`, an `already done` check before the Access write, and one transaction per document. |
| What if Access is down? | Rows stay `pending`; timesheet saves still succeed locally; `/health` reports `degraded`; everything drains when Access returns. |
| What if the Hub dies mid-write? | The row is marked `synced` only after commit. A header-only orphan (crash between header and detail) is covered by a simulated-crash test and is detectable. |
| Are `timesheet.db` and Access always equal? | Eventually. Differences are either `queued` (late) or a real mismatch; `reconcile` reports them separately. |
| Is the mirror consistent with Access? | Eventually, within `MIRROR_REFRESH_SECONDS`. Whole-table swap means never torn. |
| What if the Hub PC is lost? | Records and settings are in Access and come back on reinstall. Lost: `hub.env` (re-run the wizard, re-enter the follow-up keys and the SMTP password — DPAPI ties it to the old machine), the pending queue since the last backup, and timesheet change requests ([Backup and DR](../operations/BACKUP-AND-DISASTER-RECOVERY.md)). |
| Who wins if Access and the Hub disagree about a setting? | Access, except for a row the Hub wrote in the last 30 seconds or is still waiting to write ([ADR-0013](adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md)). For a worker's PIN, active flag and name, the side that changed since the last agreement wins; if both changed, Access wins. |
| Does the Hub see its own fresh commit immediately? | Not always: ACE can hide a fresh commit from a new reader for ~5 s, so writers use one connection and verification re-checks. |

## 7. Data classification and retention

The personal-data inventory, who can see each category, the third parties that receive data, retention, and the gaps are in **[Data privacy](../security/DATA-PRIVACY.md)**. In short: the Hub holds employee identity, hours and leave data; customer and vendor contact details and documents; quote answers and
email content; and secrets. Customer answers are held on Netlify only until collected. Neither database nor `hub.env` is committed to version control (`.gitignore`: `*.db`, `.env`, `production/`, `dist/`).
