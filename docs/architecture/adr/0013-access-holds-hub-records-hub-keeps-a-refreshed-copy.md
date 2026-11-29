# ADR-0013: Access holds the Hub's records and settings; the Hub keeps a refreshed working copy

| | |
|---|---|
| **Status** | Accepted — **supersedes** the storage statements in [ADR-0009](0009-durable-email-outbox-and-fail-soft-notifications.md) (outbox, rules, templates and reminders in the queue database) and the "data with no Access home" consequence in [ADR-0004](0004-access-is-the-record-for-timesheets-write-through-and-reconcile.md) |
| **Date** | 2026-11-07 (landed in the 1.6.22 release commit `d03033b`); the Access schema is now at version 11 |
| **Relates to** | [ADR-0001](0001-hub-as-single-writer-gateway-to-access.md), [ADR-0004](0004-access-is-the-record-for-timesheets-write-through-and-reconcile.md) |

## Context

Until 1.6.21 the Hub kept a lot of state **only in its own SQLite files**: the email alert rules and templates, mailbox settings, the email outbox,
follow-up reminder schedules, link addresses, the timesheet access levels, weekly sign-off and time-off data. Three problems followed:

1. **Losing the Hub PC lost that state.** The backup script did not even copy it all ([Backup and DR](../../operations/BACKUP-AND-DISASTER-RECOVERY.md)).
2. **The client could not see or correct it** with the tools they already use. Everything else in the business lives in Access.
3. **Two places to maintain.** Where the same fact existed on both sides (a worker's PIN and active flag, a job list), a change in one never reached the other.

The client's position, repeated across the 1.6.x work, is that business data and settings belong in Access, and the Hub may cache but must not become a second place
people maintain.

## Decision

Every Hub-owned domain below has **a table in Access as its record**. The Hub keeps a **copy in its own SQLite** so a request is answered quickly and the Hub keeps working
when Access is slow or locked. The code for each domain lives in one `*_access.py` module with the same shape: a real ODBC backend, an in-memory backend for tests, and a
`sync_cache()` that re-reads Access into the copy.

| Domain | Access table(s) | Module | Hub copy |
|---|---|---|---|
| Email alert rules, follow-up templates, mailboxes, mail settings, encrypted mailbox secrets | `T_Email_AlertRules`, `T_Email_Templates`, `T_Email_Mailboxes`, `T_Email_Settings`, `T_Email_Secrets` | `email_access.py` | `email_*` tables in the queue DB |
| Link addresses, hours display, timesheet lock-out rules, admin-unlock hash | `T_Hub_Settings` | `email_access.py`, `admin_unlock_routes.py` | `app_settings` |
| Email outbox | `T_Email_Outbox` | `outbox_access.py` | `email_outbox` |
| Quote follow-up schedules, settings, send log | `T_Followup_Schedules`, `T_Followup_Settings`, `T_Followup_SendLog` | `followup_access.py` | reminder tables |
| Timesheet access levels | `T_Timesheet_AccessRoles`, `T_Timesheet_AccessUsers` | `access_perms.py` | `access_roles`, `access_overrides` |
| Weekly sign-off | `T_Timesheet_Weeks` | `weeks_access.py` | `week_status` |
| Time off, balances, policy | `T_Timeoff_logs`, `T_Timeoff_Balances`, `T_Timeoff_Policy` + lookups | `timeoff_access.py`, `timeoff_requests.py` | `pto_*` tables |
| Clock punches | `T_TimeSheetClocking`, `T_EmployeeClocking` | `clock_access.py` | `clock_events` |
| Timesheet lines | `T_TimeSheetList`, `T_TimeSheetDetails` | `entries_access.py`, `sync_writer.py` | `entries` |
| Workers: PIN, active, name | `T_Contacts` | `employees_access.py` | `employees` |
| Jobs, service items, project board | `Q_JobList`, `T_TimeSheetServiceItems`, `T_ProjectManagement` | `job_sync.py`, `service_items_access.py`, `board_sync.py` | `jobs`, `service_items`, `projects` |
| Contacts and their documents | `T_Contacts`, `T_ContactDocAttachments` | `contacts_access.py`, `contact_documents.py` | `contacts` mirror table |

**Rules the modules share**

- **Refresh cadence.** `sync_cache()` runs at start-up and on every mirror refresh — `MIRROR_REFRESH_SECONDS`, which the installer sets to 60. A change made in Access reaches the Hub in about a minute.
- **Two write orders, chosen per domain.**
  - *Access first* (settings, rules, access levels, contacts, time off): the edit is written to Access and then to the Hub's copy.
  - *Hub first, with a dirty flag* (weekly sign-off, timesheet lines): the Hub saves, writes to Access straight after, and if Access is busy leaves the row marked `access_dirty` so the next refresh writes it. **A refresh never overwrites a row waiting to be written.**
- **Settling window.** Because ACE can show an older value to a new reader for a few seconds, a refresh does not undo a change made in the last 30 seconds (`access_perms.RECENT_SECONDS`).
- **Who wins a conflict.** Access, because it is the record. For worker PIN/active/name (`employees_access.py`) the side that *changed* since the last agreement wins; if both changed, Access wins and the clash is logged. A person marked inactive anywhere is inactive everywhere.
- **Seeding.** The first time the Hub finds an Access table empty it copies its current rows up, so what was in use becomes the starting rows — nothing is replaced by defaults.
- **Fail soft.** If Access is unreachable or lacks a table at start-up, the Hub logs it and keeps working from its last copy. A missing Access table degrades one feature (for example *"Documents need the database update"*) rather than stopping the Hub.
- **Times** in the follow-up and outbox tables are UTC.
- **Never deletes** what it does not own, and never renames or removes a client column. Schema additions are made by the upgrade tool ([Data architecture](../DATA-ARCHITECTURE.md#4-access-tables-the-hub-touches)).

What stays **Hub-only**: the pending-transaction queue and sync log, login lock-out counters, the timesheet session-signing key, timesheet change requests, the list of follow-up answers already collected, `hub.env`, the mirror and image cache.

## Consequences

**Positive**
- Losing the Hub PC no longer loses configuration, the outbox, schedules, access levels, sign-off or time off; the client can inspect and correct them in Access.
- One system of record, matching the client's expectation and removing the two-places-to-maintain class of bug.
- A change in Access shows up in the Hub within about a minute, with no Hub console step.

**Negative / accepted**
- **More load and more lock exposure on Access.** Every refresh reads a dozen tables; every settings edit writes to the share. The single-writer connection and the 30-second settling window exist because of this.
- **Convergence is eventual**, and a fresh Access edit can be briefly invisible. Two ways to edit the same fact (console, Access) means a person can create a surprise; the console says where the record is.
- **Schema dependency.** The Hub needs schema version 11. A Hub deployed ahead of the database upgrade runs with those features degraded, and the upgrade tool must be run on every client file ([Deployment §6](../../release/DEPLOYMENT-AND-RELEASE.md)).
- **Anyone who can edit the Access file can change Hub behaviour** — alert recipients, access levels, lock-out rules, the admin-unlock hash. Access file permissions are now part of the Hub's security perimeter ([Security S-19](../../security/SECURITY.md#7-known-gaps-and-accepted-risks)).
- **Module docstrings lag.** `email_access.py` still says mailbox passwords and the outbox are not stored in Access; the Access change list and `outbox_access.py` say they are. Trust the change list and fix the docstring.
- Two near-identical write paths (Access-first vs Hub-first) are a maintenance burden; the choice per domain is recorded in the table above and not enforced by a shared base class.

## Alternatives considered

| Option | Why not |
|---|---|
| Keep Hub-only SQLite and back it up better | Fixes problem 1 only. The client still cannot see or correct the data, and the dual-maintenance problem remains. |
| Read Access on every request, no copy | Every screen depends on share latency and lock state — the problem [ADR-0003](0003-local-read-mirror-in-sqlite.md) solved for parts. |
| A shared base class / ORM over all `*_access` modules | Reasonable later; the modules were built against real, awkward ACE behaviour one at a time, and a premature abstraction would hide those differences. |

## Evidence

`access-hub/email_access.py`, `outbox_access.py`, `followup_access.py`, `access_perms.py`, `weeks_access.py`, `timeoff_access.py`, `employees_access.py`,
`entries_access.py`, `clock_access.py`, `board_sync.py`, `service_items_access.py`; the `lifespan()` in `main.py` and `mirror/refresh.py` (`refresh_all`);
[`docs/ACCESS-DATABASE-CHANGES-LIST.md`](../../ACCESS-DATABASE-CHANGES-LIST.md); `deploy/database-changes/upgrade_database.py` (`SCHEMA_VERSION = 11`).
