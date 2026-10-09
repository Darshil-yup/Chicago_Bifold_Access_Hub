# ADR-0001: The Hub is the single writer and gateway to Access

| | |
|---|---|
| **Status** | Accepted |
| **Date** | 2026-09-03 (first implemented in `0326105`); recorded in [REFACTOR-PLAN](../../REFACTOR-PLAN.md) |
| **Supersedes** | The Google Sheets + hosted-backend design (`inventory/backend/server.py`, now legacy) |

## Context

The business runs on `DBMS_be.accdb`. Warehouse staff need to record transactions from phones. The first
implementation used Google Sheets as the database behind a small hosted backend. It had a 300 read/write
operations-per-minute quota, 1.5–3 s write latency, and stored the same data in a second place that office staff
then had to reconcile with Access.

An `.accdb` is a file, not a server. Letting many phones open it directly means concurrent writers over Wi-Fi, and
a dropped connection mid-write can corrupt the file.

## Decision

**Access remains the system of record. A single Hub process is the only thing that talks to it for the worker app.**
No client opens Access directly for these workflows. The Hub keeps a local read mirror
([ADR-0003](0003-local-read-mirror-in-sqlite.md)) and a durable write queue
([ADR-0002](0002-durable-sqlite-queue-with-idempotent-sync.md)).

Office staff keep using the Access front-end unchanged; the Hub is additive.

## Consequences

**Positive**
- One writer removes write-write contention and the file-corruption risk from roaming devices.
- One validation and resolution layer (part → ID, project → ID, user → ID) in front of Access.
- The Sheets quota, latency and double-entry problems disappear.

**Negative / accepted**
- **The Hub PC is a single point of failure for capture.** [BUSINESS-ANALYSIS](../../BUSINESS-ANALYSIS.md) names this as the
  weak point. Mitigations: auto-start service, a `/health` that reports whether worker threads are *alive*, admin email
  on degradation, queue durability, and the device-side outbox ([ADR-0011](0011-offline-first-worker-app-with-device-outbox.md)).
- Writes are near-real-time (seconds), not synchronous. Accepted explicitly: "near-real-time (1–3 s) accepted".
- The Hub inherits Access's limits: Windows-only ODBC, ACE driver bitness, and a lock file that needs folder-level rights.

## Alternatives considered

| Option | Why not |
|---|---|
| Phones write to Access directly | Concurrent writers over Wi-Fi risk corruption; no place for validation or retry. |
| Keep Google Sheets as the database | Quota, latency, and a second source of truth. This was the problem being solved. |
| Migrate the data to a server database (SQL Server / PostgreSQL) | Office staff work in the Access front-end every day, and the client's own tooling depends on `.accdb`. Not pursued; the Hub can sit in front of a future migration with the API unchanged. |

## Evidence

`access-hub/sync_runner.py`, `sync_writer.py`, `resolvers.py`; [NETWORK_SETUP](../../NETWORK_SETUP.md) §1–3 (only the Hub PC
needs the database for the worker app; Access users keep direct access); `test_sync_writer.py`, `test_batch_isolation.py`.
