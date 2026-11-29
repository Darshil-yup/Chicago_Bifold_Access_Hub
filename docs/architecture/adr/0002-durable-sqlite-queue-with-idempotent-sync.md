# ADR-0002: A durable SQLite queue with idempotent sync and a "needs review" lane

| | |
|---|---|
| **Status** | Accepted |
| **Date** | 2026-09 (Phases 2–3 of the rebuild) |
| **Relates to** | [ADR-0001](0001-hub-as-single-writer-gateway-to-access.md), [ADR-0011](0011-offline-first-worker-app-with-device-outbox.md) |

## Context

Writes to Access fail for ordinary reasons: another user holds a record lock, the share blips, the Hub restarts,
a part number does not resolve. A worker must never see those failures, lose the entry, or create a duplicate by
retrying.

## Decision

Accepting a transaction means **persisting it to SQLite and returning `201`**. A separate worker drains it into Access.

- **Idempotent intake.** `client_txn_id` is unique; a repeat returns the existing row.
- **Idempotent write.** An `already done` check runs before the Access write; header and detail are one transaction; pre-validation aborts before Access is touched.
- **Two kinds of failure.** *Transient* (lock, unreachable) leaves the row `pending` and retries until `SYNC_MAX_ATTEMPTS` (8); a lock does not consume that budget. *Permanent* (`unresolved_fields`, `unknown_type`) moves the row to **`needs_review`** immediately.
- **Poison rows do not block.** A parked row never delays the rows behind it; the owner fixes or discards it from the console (`PATCH /api/queue/{id}`, `/retry`, `/discard`).
- **Soft delete.** `discard` keeps the row so the console can show what was thrown away.
- **Retention is explicit.** `queue_maintenance.py` removes only finished rows (synced > 90 d, discarded > 30 d) and never `pending` or `needs_review`.

## Consequences

**Positive** — survives reboots, Wi-Fi loss, Access locks and Hub kills; bad data is visible and fixable without
engineering; the same mechanism carries timesheets ([ADR-0004](0004-access-is-the-record-for-timesheets-write-through-and-reconcile.md)).

**Negative / accepted**
- Eventual consistency between app and Access (seconds normally; unbounded during an Access outage).
- The queue is state that must be backed up. The bundled `backup.ps1` copies it, but it targets the repo layout, so an installer-layout client needs it pointed at ProgramData.
- Retention is **not scheduled**; the table grows until the CLI is run (see [Roadmap](../../ROADMAP.md)).
- `timesheet`/`clock` saves **hard-delete** an older *pending* row for the same employee and week/day (supersede). Intentional — the Access write is an upsert, so the older row is redundant — but it means those two types keep no per-save history in the queue.

## Alternatives considered

| Option | Why not |
|---|---|
| Write synchronously to Access in the request | The worker waits on, and sees, every Access problem; a lock becomes a lost entry. |
| External broker (RabbitMQ, Redis) | An extra service for a client with one PC and minimal IT. SQLite on disk gives the needed durability with no operations. |
| Retry forever | A permanently unresolvable row would starve the queue and hide a data problem. |

## Evidence

`database.py`, `sync_runner.py` (`PERMANENT_REASONS`, `record_failure_in_sqlite`), `queue_maintenance.py`;
`test_sync_runner.py`, `test_batch_isolation.py`, `test_queue_admin.py`, `test_queue_maintenance.py`, `test_integration_stress.py`.
