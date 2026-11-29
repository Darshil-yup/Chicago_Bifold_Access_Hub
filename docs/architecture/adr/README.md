# Architecture decision records

An **ADR** records one significant decision: the situation that forced it, what was chosen, what it costs, and what was
rejected. They are written so someone arriving later can tell whether a decision still holds, instead of guessing from the code.

## Index

| ADR | Decision | Status |
|---|---|---|
| [0001](0001-hub-as-single-writer-gateway-to-access.md) | The Hub is the single writer and gateway to Access | Accepted |
| [0002](0002-durable-sqlite-queue-with-idempotent-sync.md) | Durable SQLite queue, idempotent sync, a "needs review" lane | Accepted |
| [0003](0003-local-read-mirror-in-sqlite.md) | Serve reads from a rebuildable local SQLite mirror | Accepted (Postgres option unimplemented) |
| [0004](0004-access-is-the-record-for-timesheets-write-through-and-reconcile.md) | Access is the record for timesheets; write-through and reconcile | Accepted — supersedes the original design |
| [0005](0005-stateless-signed-tokens-for-sessions.md) | Stateless HMAC-signed tokens and cookies for sessions | Accepted — consolidation pending |
| [0006](0006-pbkdf2-pins-with-lockout-as-the-primary-defence.md) | PBKDF2 PIN hashing; lockout is the primary defence | Accepted for the worker app — **narrowed for timesheet staff by 0015** |
| [0007](0007-packaged-windows-service-installer.md) | One-click installer; Hub runs as a Windows service | Accepted |
| [0008](0008-hubpkg-update-modules-with-snapshot-and-rollback.md) | `.hubpkg` update modules with snapshot and rollback | Accepted |
| [0009](0009-durable-email-outbox-and-fail-soft-notifications.md) | Durable email outbox, fail-soft notifications, signed decisions | Accepted — **storage superseded by 0013** |
| [0010](0010-staged-enforcement-of-worker-auth.md) | Issue worker tokens now, enforce later | Accepted — **transitional** |
| [0011](0011-offline-first-worker-app-with-device-outbox.md) | Offline-first worker app with an on-device outbox | Accepted |
| [0012](0012-excel-week-convention-and-week-start-as-the-time-key.md) | Excel `WEEKNUM` weeks; `week_start` is the canonical key | Accepted |
| [0013](0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md) | Access holds the Hub's records and settings; the Hub keeps a refreshed copy | Accepted — supersedes parts of 0004 and 0009 |
| [0014](0014-hosted-follow-up-page-with-outbound-pull.md) | Hosted customer follow-up page; the Hub pulls answers outbound | Accepted |
| [0015](0015-owner-visible-timesheet-pins-shared-with-access.md) | Timesheet PINs are owner-visible and shared with Access | Accepted as built — **security gap S-17** |
| [0016](0016-one-export-engine-with-byte-stable-csv.md) | One export engine; CSV bytes held stable | Accepted — **gap S-20** |

```mermaid
flowchart TD
    A1["0001 Single-writer gateway"] --> A2["0002 Durable queue"]
    A1 --> A3["0003 Read mirror"]
    A2 --> A4["0004 Timesheet write-through"]
    A2 --> A11["0011 Device outbox"]
    A4 --> A12["0012 Week convention"]
    A5["0005 Signed tokens"] --> A6["0006 PBKDF2 + lockout"]
    A5 --> A10["0010 Staged worker auth"]
    A5 --> A9["0009 Email + signed decisions"]
    A11 --> A10
    A7["0007 Installer"] --> A8["0008 .hubpkg updates"]
    A2 --> A13["0013 Access holds records, Hub keeps a copy"]
    A4 --> A13
    A9 --> A13
    A9 --> A14["0014 Hosted follow-up page"]
    A6 --> A15["0015 Owner-visible PINs"]
    A13 --> A15
    A7 --> A16["0016 Export engine"]
```

## Conventions

- **File name:** `NNNN-short-kebab-title.md`, numbered in the order written. Never renumber.
- **Status** is one of: *Proposed* · *Accepted* · *Deprecated* · *Superseded by ADR-NNNN*. An accepted ADR is not edited to change its decision — write a new one that supersedes it, and update the old one's status line only.
- **Dates and commits** point at the evidence in git so the record can be checked.
- **Honest consequences.** Every ADR lists what the decision costs. If a record has no negatives, it is probably not finished.
- **Open questions** are labelled as such, and distinguished from facts taken from the code.
- **Supersession.** When a later record changes part of an earlier one, the earlier record's *status line* says so and links forward; its decision text is left as written, because it explains what was true then.

## Template

```markdown
# ADR-NNNN: <decision as a short phrase>

| | |
|---|---|
| **Status** | Proposed / Accepted / Superseded by ADR-NNNN |
| **Date** | YYYY-MM-DD (commit `abc1234`) |
| **Relates to** | [ADR-NNNN](...) |

## Context
What forced a decision. The constraints and the evidence.

## Decision
What we will do, stated so it can be checked against the code.

## Consequences
**Positive** — …
**Negative / accepted** — …

## Alternatives considered
| Option | Why not |

## Evidence
Files, tests, commits.
```

## When to write one

A decision that is expensive to reverse, that a future maintainer would otherwise re-litigate, or that trades one quality
goal against another (for example availability against strict consistency). Routine implementation choices do not need one.
