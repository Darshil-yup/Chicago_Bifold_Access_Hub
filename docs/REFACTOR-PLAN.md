# Access Gateway Rebuild — Plan

Full visual version: https://claude.ai/code/artifact/8718f124-676e-4c35-a2fe-5be89cd443ac

Branch: `refactor/access-gateway` · Baseline: `ee28fe7`

## Core decision (confirm before Phase 1)

Access stays the system of record. The **Hub becomes its only gateway** — no client
touches Access directly. The Hub keeps a fast local **mirror** (Postgres preferred,
SQLite acceptable) that the app reads, and a durable **queue** that drains into
Access on a timer. "Real-time" = near-real-time: instant in the app, in Access
within seconds. This replaces **both** Google Sheets and the Render backend.

## Phases

| # | Phase | Goal | Exit criteria |
|---|-------|------|---------------|
| 0 | Safety net | Version control, test env, known-good baseline | Green core suite per commit; Access schema in hand; test DB that is not the live `Z:\` file |
| 1 | Hub serves reads | App gets parts / projects / images from Access via Hub | App catalogue + images load from Access; Sheets read path removed |
| 2 | All writes via queue | One write path; delete `inventory/backend` | Wi-Fi off→on submit lands exactly one row; nothing reaches Sheets |
| 3 | Automatic sync + failure handling | Queue self-drains; bad rows parked, not lost, not blocking | Drains with no human action; poisoned row isolated in one cycle; no orphan after mid-sync kill |
| 4 | Dashboard upgrade | Read-only status page → ops console | Owner clears bad-data backlog from browser; dashboard requires login |
| 5 | Hardening & ops | Genuine 24/7 service | Survives reboot unattended; load test (40 devices) passes; runbook written |

## Phase 0 — status

- [x] `git init`, `.gitignore`, baseline commit `ee28fe7`
- [x] 4 pre-existing bugs fixed (in baseline): missing `import sys` (dashboard crash),
      wrong `requisition` sync target table, misleading sync log line, unguarded
      `int()` in `get_project_parts`
- [x] ~30 one-off scripts + `scratch/` → `access-hub/_archive/` (commit `b5208eb`)
- [x] `access-hub/tools/introspect_access.py` — read-only Access schema dump
- [ ] Run introspector on a machine with the Access driver → send back `access_schema.json`
- [ ] Test copy of the `.accdb`; fix `test_resolvers` (collects 0 tests); mark slow load/stress tests
- [ ] Characterization tests: snapshot current app-facing API responses

## Decisions needed (blocks Phase 1: items 1–4)

1. Accept near-real-time (seconds of lag), not literal live writes to Access? *(recommend: yes)*
2. Mirror DB: Postgres or SQLite? *(recommend: Postgres if the box allows)*
3. How are part images stored in Access — OLE Object / Attachment field / file-path column / external folder?
4. Non-production copy of the `.accdb` for the test environment?
5. Office PC specs — RAM, always-on, can install Postgres + register a Windows service?
6. Dashboard auth — shared owner password or per-user?
7. Maintenance window for the Render → Hub cutover?

## Test strategy

| Layer | Covers | Introduced |
|-------|--------|-----------|
| Unit | resolvers, writers (vs test .accdb), queue state machine, image extraction, mirror diff | P0–1 |
| Contract | snapshot current app API responses; new Hub responses must match shape | P0 |
| Integration | enqueue → auto-sync → Access row exists → marked synced; permanent fail → `needs_review` | P3 |
| Concurrency / load | N concurrent enqueues; single-writer serialization; .accdb exclusive lock → retry, zero loss | P3–5 |
| Resilience | kill Hub mid-sync (orphan recovery); device offline → queue → reconnect → exactly-once | P2–3 |

No phase merges without a green suite.
