# ADR-0004: Access is the record for timesheets; the Hub writes through and reconciles

| | |
|---|---|
| **Status** | Accepted — **supersedes** the original Timesheet design. Its consequence "`timesheet.db` still holds data with no Access home" is **partly superseded by [ADR-0013](0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md)**: PINs, time off, sign-off and access levels now have Access tables; timesheet change requests are still Hub-only. |
| **Date** | 2026-10 (landed with `dc390f6`) |
| **Relates to** | [ADR-0002](0002-durable-sqlite-queue-with-idempotent-sync.md) |

## Context

The Timesheet module was first built as a self-contained replacement for the Excel workbook, with **its own SQLite
file as the system of record** (its original README says so). That left hours and clock punches where payroll and
the office's Access forms could not see them, and created a second source of truth for the data that determines pay.

## Decision

Access (`T_TimeSheetList`, `T_TimeSheetDetails`, `T_TimeSheetClocking`, `T_EmployeeClocking`) is the record for hours and
punches. `timesheet.db` is the **working copy the screens read**.

1. Every change — worker save, clock punch, admin correction, bank recall, approved change request — goes through `ts_queue`, which reads the *current* state back out of `timesheet.db` and queues it, superseding older pending rows for the same week/day.
2. **Write-through** (`TS_WRITE_THROUGH`, default on): the queued row is pushed to Access immediately on a background thread, so the worker never waits on, or sees, an Access problem. Anything Access could not take stays queued, and auto-sync retries it.
3. **Verification:** after each push the record is read back from Access and compared with `timesheet.db`. This logs and never raises.
4. **Reconciliation:** `GET /api/dashboard/timesheets/reconcile` is a read-only full cross-check for a date range. "Agree" means the same line count and per-day hours for weeks, and the same in/out (to the minute) and duration (to 0.01 h) for clock days. Rows still queued are reported as `queued` (late), not as mismatches (wrong). The comparison repeats after ~6 s and reports only differences that persist, because Access can show a new reader stale data for about 5 s after a commit.
5. **The job list follows Access** (`job_sync` from `Q_JobList`); an empty or failed read changes nothing.

## Consequences

**Positive** — one source of truth; payroll and Access forms see current data; an Access outage degrades to "late", not "lost"; drift is measurable.

**Negative / accepted**
- `timesheet.db` still holds data with no Access home: **PIN hashes for timesheet staff and change requests**, plus the roster's link to `T_Contacts`. It must be backed up ([Backup and DR](../../operations/BACKUP-AND-DISASTER-RECOVERY.md)).
- Per-day sums and line counts are compared, not job/service-item names (Access stores IDs). A mislabelled line with the right hours is not detected.
- The Access schema needed additive changes (fractional hours, `Status`, `Paid_Hours`); a Hub deployed ahead of them runs in a degraded mode that omits those fields.
- `Timesheet/README.md` described the superseded design and has been updated to match.

## Alternatives considered

Keep `timesheet.db` as the record and export to Access periodically (two sources of truth; drift found late) ·
write synchronously to Access (the worker waits on locks).

## Evidence

`ts_queue.py`, `timesheet_reconcile.py`, `sync_runner.py` (`WRITE_THROUGH_TYPES`, `flush_async`), `job_sync.py`,
`config.TS_WRITE_THROUGH`; `test_timesheet_writer.py`, `test_clock_writeback.py`, `test_console_timesheet_range.py`,
`test_job_sync.py`, `Timesheet/tests/`.
