# Access Gateway Rebuild — Plan

Full visual version: https://claude.ai/code/artifact/8718f124-676e-4c35-a2fe-5be89cd443ac

Repo: https://github.com/Darshil-yup/Chicago_Hub-Server
Branch: `refactor/access-gateway` · `ee28fe7` → `ef45586` · **Phases 0–5 code-complete**

## Core decision (confirm before Phase 1)

Access stays the system of record. The **Hub becomes its only gateway** — no client
touches Access directly. The Hub keeps a fast local **mirror** (Postgres preferred,
SQLite acceptable) that the app reads, and a durable **queue** that drains into
Access on a timer. "Real-time" = near-real-time: instant in the app, in Access
within seconds. This replaces **both** Google Sheets and the Render backend.

## Phases

```mermaid
flowchart LR
    P0[0 Safety net] --> P1[1 Hub serves reads] --> P2[2 All writes via queue] --> P3[3 Auto sync + failure handling] --> P4[4 Dashboard upgrade] --> P5[5 Hardening and ops]
```

| # | Phase | Goal | Exit criteria |
|---|-------|------|---------------|
| 0 | Safety net | Version control, test env, known-good baseline | Green core suite per commit; Access schema in hand; test DB that is not the live `Z:\` file |
| 1 | Hub serves reads | App gets parts / projects / images from Access via Hub | App catalogue + images load from Access; Sheets read path removed |
| 2 | All writes via queue | One write path; delete `inventory/backend` | Wi-Fi off→on submit lands exactly one row; nothing reaches Sheets |
| 3 | Automatic sync + failure handling | Queue self-drains; bad rows parked, not lost, not blocking | Drains with no human action; poisoned row isolated in one cycle; no orphan after mid-sync kill |
| 4 | Dashboard upgrade | Read-only status page → ops console | Owner clears bad-data backlog from browser; dashboard requires login |
| 5 | Hardening & ops | Genuine 24/7 service | Survives reboot unattended; load test (40 devices) passes; runbook written |

## Status (branch `refactor/access-gateway`, `ee28fe7` → `ef45586`)

Phase 5 — hardening & ops ✅ (repo side):
- [x] `GET /health` — no auth, no PII: `ok`/`attention`/`degraded`, queue counts,
      Access reachable/locked, mirror freshness, auto-sync, last sync run.
- [x] `logging_setup.py` — rotating file handler (`LOG_DIR`, 5 MB × 10) + console.
- [x] CORS reads `config.CORS_ALLOW_ORIGINS` (default `*`, credentials off).
- [x] `deploy/run-hub.bat` (uvicorn `--workers 1`), `deploy/install-service.ps1`
      (NSSM auto-start + restart-on-exit), `deploy/backup.ps1` (dated snapshot, prune).
- [x] `access-hub/tools/loadtest.py` — N simulated devices → `/api/queue`, p50/p95/max
      latency + error rate, optional drain timing. Local run: 24/24 ok, p95 ~67 ms.
- [x] `docs/RUNBOOK.md` — deploy steps, `/health` reference, playbooks, maintenance.
- [x] `test_health.py` (3). **82 pass / 15 deselected.**
- [ ] machine-side, only you can do: static/DHCP-reserved IP, install the service,
      set `DASHBOARD_PASSWORD`, HTTPS proxy, schedule `backup.ps1`, real 40-device load run.

## Status — Phases 0–4

Phase 4 — dashboard = operations console ✅:
- [x] **Auth** (`dashboard_auth.py`) — HMAC-signed session cookie, no new deps.
      `/dashboard` + `/api/dashboard-data` + `/api/sync-all` + `/api/sync-history` +
      the Phase 3 retry/discard/PATCH endpoints require auth. Rules: IP allowlist →
      (no `DASHBOARD_PASSWORD` → open + red banner) → session cookie.
      `GET/POST /dashboard/login`, `GET /dashboard/logout`.
- [x] **Sync history** — `sync_log` table; `sync_all_pending(trigger=)` writes a row
      per run; `GET /api/sync-history`; last 8 runs on the dashboard.
- [x] **`templates/dashboard.html` rewritten** (old kept as `dashboard_legacy.html`):
      KPI tiles, health pills (Access lock / mirror freshness / auto-sync), filter
      chips + search, per-row **Retry / Discard / Edit** (Edit = JSON payload editor
      → PATCH), recent-runs + workers panels, 4 s poll, 401 → login.
- [x] `fetch_dashboard_data_dict` also returns counts-by-status, history, mirror
      freshness, auto-sync config, raw payload + `created_at` per item.
      `summarize_payload` handles the `items[]` shape; fixed a UTC-as-local age bug.
- [x] `test_dashboard_auth.py` (10). **79 pass / 15 deselected.** Dashboard rendered
      and click-tested in a browser against the live Access DB.
- [x] `.env.example` documents every new setting; `+ python-multipart`.
- [ ] polish: the queue table re-renders wholesale every 4 s (stale button refs
      mid-click) — diff or pause-on-hover is a follow-up.

## Status — Phases 0–3

Phase 3 — automatic sync + failure handling ✅:
- [x] `pending_transactions` gains `status` (`pending`/`synced`/`needs_review`/`discarded`),
      `attempts`, `last_error`, `last_attempt_at` — idempotent migration + backfill.
- [x] `sync_one_pending` records its outcome: success → `synced`; `unresolved_fields`
      / `unknown_type` → `needs_review` at once; transient (`write_error`/`conn_error`)
      → stays `pending`, escalates to `needs_review` at `SYNC_MAX_ATTEMPTS` (8).
- [x] `sync_all_pending` only processes `status='pending'` — parked rows never auto-retry.
- [x] `main.py` auto-sync daemon (opt-in `AUTO_SYNC_ENABLED`, every `AUTO_SYNC_SECONDS`);
      "Sync All" button stays as manual override.
- [x] `POST /api/queue/{id}/retry`, `POST /api/queue/{id}/discard` (soft),
      `PATCH /api/queue/{id}` (fix bad data + requeue), `GET /api/queue?status=`.
- [x] `TransactionResponse` + dashboard items carry `status`/`attempts`/`last_error`;
      dashboard lists needs_review first, previews only still-pending rows.
- [x] hermetic tests `test_sync_status.py` + `test_queue_admin.py`; **70 pass / 15 deselected**.
      Verified end-to-end on the live DB.
- [ ] `test_integration_stress` / `test_load_concurrency` are script-style (access+slow,
      deselected) and leak marker rows across pytest runs — separate cleanup task.

## Status — Phases 0–2

Phase 2 — writes through one queue:
- [x] **backend** — `write_mto_transaction` branches on `doc_kind`: a requisition
      writes `Pulled_Qty = Requested_Qty`, `Doc_Status = "Closed"` (this Access DB has
      no requisition table); MTO unchanged (`Pulled_Qty = 0`, `Open`). Per-item
      `pulled_qty` still wins. `sync_runner` injects `doc_kind` from the queue row.
      Tests A3 + A4. **56 pass / 15 deselected.**
- [x] **frontend** — `lib/outbox.ts` + `OutboxContext`: every submit is written to a
      durable AsyncStorage queue first, then pushed to the Hub; auto-retry on mount /
      foreground / 20 s; one stable `client_txn_id` per item (kills the
      regenerated-UUID duplicate bug). `AppHeader` shows a "N pending" pill.
- [x] requisition moved off the Google Sheets backend onto `/api/queue`.
- [x] mto now sends `required_quantity` + `pulled_qty` separately.
- [x] bonus fix — `InventoryDateViewer` passed `{params}` to `apiClient.get()` (which
      takes only a path), silently dropping the date filter; now in the query string.
- [ ] retire `inventory/backend` — **deferred to after cutover**; still used by
      `InventoryDateViewer` (`/api/inventory/*`) and `ProjectPartsViewer`
      (`/api/projects/{n}/parts`), which move in a later phase.
- [ ] **Expo smoke test** of the offline outbox before merge.

## Status — Phase 0/1 (branch `refactor/access-gateway`)

Phase 0 — mostly done:
- [x] `git init`, `.gitignore`, baseline commit
- [x] 4 pre-existing bugs fixed (dashboard `import sys`, `requisition` sync target,
      sync log line, unguarded `int()` in `get_project_parts`)
- [x] ~30 one-off scripts + `scratch/` → `access-hub/_archive/`
- [x] Live Access schema captured (`introspect_access.py` run against `DBMS_be.accdb`,
      46 tables); structural `access_schema.json` committed (sample rows stripped — PII)
- [x] `pyproject.toml` pytest config: `slow` / `access` markers, deselected by default;
      `test_resolvers.py` rewritten as real assertions (marked `access`, skips if no DB);
      load/stress suites marked `access`+`slow`. Default run: **54 passed, 15 deselected, ~29 s**
- [x] `.gitattributes` — LF normalized
- [ ] characterization snapshots of the legacy API responses

Phase 1 — backend done, verified on the real DB:
- [x] `config.py`; `mirror/store.py` (SQLite/WAL, atomic swap, freshness)
- [x] `mirror/refresh.py` — parts + projects from Access; FK lookups resolved in
      Python; `_coerce_fk` for the ACE LE-bytes quirk; dedups 14 dup `CBFPartNumber`
- [x] `mirror/images.py` — file-based images (PartPicture + `T_PartDocAttachments`),
      ETag + negative cache
- [x] `mirror/routes.py` — `GET /api/parts`, `/api/projects`, `/api/parts/{cbf}/image`,
      `/api/mirror/health`, `POST /api/mirror/refresh`
- [x] `main.py` mounts the router + 10-min background refresh daemon
- [x] 41 tests pass (20 new + 21 existing), no regressions
- [x] frontend `MasterDataContext` now fetches `/api/parts` + `/api/projects` from the
      Hub (`hubClient`); `partImageUrl()` helper; 44px thumbnail in the part picker when
      `has_image`. Shape-compatible base-URL switch — **needs an Expo smoke test before merge**
- [ ] re-home `/api/projects/{n}/parts` (deferred to Phase 2)

Verified: mirrors **1,532 parts / 256 projects**; `/api/parts` → 1,466 (discontinued hidden).

## Schema findings

- `T_Parts` uses FK ids: `PartType_ID`→`T_PartType`, `Finish_ID`→`MetalFinishes`,
  `Vendor_ID`→`T_Contacts` (`[Contact Type]='Vendor'`). Mirror flattens to text.
- ACE ODBC returns `PartType_ID`/`Vendor_ID` as raw LE bytes — handled.
- Part images are **files on the share**, not blobs: `T_Parts.PartPicture` (636/1532
  have one) + `T_PartDocAttachments` under `Z:\Database\Documnts\Part\<CBF>\`.
- 14 duplicate `CBFPartNumber` rows in `T_Parts` (mirror keeps first, counts rest).
- `T_ProjectManagement.Project_Status` is NULL for ~85% of rows.

## Decisions

Resolved: near-real-time (1–3 s) accepted · mirror = SQLite/WAL · dev DB copy =
`Z:\Database\DBMS_be.accdb` · **part images = `<CBFPartNumber>.jpg` in the flat folder
`Z:\Database\Part Images`** (config `PART_IMAGE_BASE_DIR`; folder not on the dev box,
so image serving is code-tested only — verify on deploy).

Open:
1. **Which projects should the app dropdown show?** `Project_Status` too sparse to filter on.
   Currently: all 256. Give a rule, or keep "all".
2. Hide discontinued parts from the app? (currently hidden by default)
4. Dashboard auth — shared owner password or per-user against `T_AppUsers`?
5. Render → Hub cutover window; keep `inventory/backend` read-only for a grace period or delete in Phase 2?

## Test strategy

| Layer | Covers | Introduced |
|-------|--------|-----------|
| Unit | resolvers, writers (vs test .accdb), queue state machine, image extraction, mirror diff | P0–1 |
| Contract | snapshot current app API responses; new Hub responses must match shape | P0 |
| Integration | enqueue → auto-sync → Access row exists → marked synced; permanent fail → `needs_review` | P3 |
| Concurrency / load | N concurrent enqueues; single-writer serialization; .accdb exclusive lock → retry, zero loss | P3–5 |
| Resilience | kill Hub mid-sync (orphan recovery); device offline → queue → reconnect → exactly-once | P2–3 |

No phase merges without a green suite.
