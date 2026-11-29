# Development guide

| | |
|---|---|
| **Status** | Current — commands verified on Windows 10 with Python 3.10.11 |
| **Audience** | Anyone changing the code, including the maintainer after a long break |
| **Companion docs** | [Architecture](../architecture/ARCHITECTURE.md) · [Testing strategy](TESTING-STRATEGY.md) · [Configuration](../operations/CONFIGURATION-REFERENCE.md) · [Deployment](../release/DEPLOYMENT-AND-RELEASE.md) |

---

## 1. Repository map

```
.
├── access-hub/            The Hub: FastAPI app, auth, queue, mirror, Access writer, console, tests
│   ├── *_access.py        One module per Access-backed domain (email, outbox, follow-up, access levels,
│   │                      sign-off, time off, workers, entries, clock, contacts, board, service items)
│   ├── mailer/            Email outbox, providers, reminders, templates, DPAPI secrets, follow-up pull
│   ├── mirror/            Read mirror: store, refresh (also re-reads every Access-backed domain), routes, images
│   ├── migrations/        The first nine numbered Access scripts (later changes: deploy/database-changes)
│   ├── golden_exports/    Saved CSVs the export tests compare against
│   ├── tools/             CLIs: load test, schema introspection, DB preparation, API-reference generator
│   ├── templates/ static/ Console pages (dashboard.html is ~9,700 lines) and assets
│   └── test_*.py          111 test modules
├── Timesheet/             Timesheet module: routes, auth, access levels, weeks, sign-off, PTO, IIF, importer, page, tests (14 modules)
├── followup/              The hosted customer follow-up page: site/ (Netlify), email layout, preview, build_site.py
├── inventory/frontend/    Worker app (React Native / Expo, TypeScript)
├── inventory/backend/     LEGACY Google Sheets server (retired; kept for reference)
├── deploy/
│   ├── installer/         Inno Setup script, PyInstaller spec, wizard, updater (hub_update/), DB-upgrade CLI,
│   │                      delivery/ (client-facing files), module-src/ (update-module sources), seed/
│   ├── database-changes/  The Access upgrade tool (schema version 11) and the data-merge tool, with their tests
│   ├── manager/           Access Hub Manager (windowed Update / Merge data / Follow-up keys program)
│   ├── webroot/           Built worker web bundle served by the Hub (tracked)
│   └── *.ps1, *.bat      Older PowerShell install path, backup, network checks
├── docs/                  This documentation (index: docs/README.md)
├── production/ dist/ build/   Local build and client data — gitignored, never commit
└── .env                   Local secrets — gitignored
```

The Hub imports `Timesheet` as a top-level package. `config.py` appends the repo root to `sys.path` (appended, not inserted first, so the
large repo root cannot shadow real modules), which is why anything importing `config` — tests, CLIs, migrations — can import `Timesheet`.

## 2. One-time setup

```powershell
# Python 3.10+ 64-bit (the Access ODBC driver is 64-bit)
python -m venv .venv
.\.venv\Scripts\pip install -r access-hub\requirements.txt

# Local configuration. Point ACCESS_DB_PATH at a COPY, never the live file.
copy access-hub\.env.example access-hub\.env

# A development copy of the Access database (the test suite looks here by default)
#   D:\HubDev\DBMS_be.dev.accdb      or set HUB_TEST_ACCESS_DB / HUB_DEV_ACCESS_DB
```

Also needed for some tasks: the **Microsoft Access Database Engine (ACE) 64-bit** driver; **Node 20+** for the worker app; **Inno Setup 6** and **PyInstaller** to build installers.

## 3. Running things

```powershell
# The Hub (API docs at /docs, console at /dashboard)
cd access-hub
..\.venv\Scripts\python -m uvicorn main:app --reload --port 8000

# Tests - see TESTING-STRATEGY.md
..\.venv\Scripts\python -m pytest -q                       # fast, hermetic default
..\.venv\Scripts\python -m pytest -m access                # needs the dev Access copy
cd .. ; .\.venv\Scripts\python -m pytest Timesheet\tests -q

# Regenerate the API reference after any route change
.\.venv\Scripts\python access-hub\tools\gen_api_reference.py

# Worker app (dev server), and the production export staged into deploy/webroot
cd inventory\frontend ; npm ci ; npm run web
.\deploy\build-web.ps1          # sets EXPO_NO_DOTENV=1 so a dev .env cannot bake a Hub URL into the bundle

# Timesheet: seed/refresh from the source workbook (idempotent)
.\.venv\Scripts\python -m Timesheet.import_workbook --workbook "<the .xlsm>" --db Timesheet\timesheet.db
```

**Running a throwaway Hub safely.** Set *all* of `ACCESS_DB_PATH`, `TIMESHEET_DB_PATH`, `DB_PATH`, `MIRROR_DB_URL` and `LOG_DIR` in the same command that launches
it, and confirm from the log directory that the override took effect. An unset variable falls back to `access-hub/.env`, which points at the developer database.
In PowerShell, an empty-string environment variable is dropped, so values from `.env` (for example the dashboard password) reappear.

## 4. Conventions

### Commits and branches

- **Conventional commits**, as in the history: `feat(scope):`, `fix(scope):`, `docs:`, `build(installer):`, `chore(deploy):`, `polish(...)`, `test:`. The body explains *why* and what was observed, not only what changed — the existing log is the project's incident record; keep it that way.
- Work on a branch; the integration branch is `refactor/access-gateway`, `master` is the original baseline.
- Do not commit: `.env`, `*.db`, `*.accdb`, `production/`, `dist/`, `build/`, secrets, or client data. Check `git status` before `git add -A`.
- Do not mix unrelated working-tree changes into a commit. Stage by path.

### Line endings

`.gitattributes` forces **LF** for source and docs, and **CRLF for `*.bat`/`*.cmd`** (cmd.exe mis-parses LF batch files and the launcher fails silently). Git will warn "CRLF will be replaced by LF" on Windows checkouts; that is expected.

### Code style (observed, not enforced by a linter)

- Module docstring first, saying **what the module is for and why it exists** — often the incident that caused it. Comments explain *why*, rarely *what*.
- Type hints with `from __future__ import annotations`; small functions; explicit names over cleverness.
- Parameterised SQL always. Dynamic identifiers only after an allow-list check.
- **Fail soft at the edges** (notifications, verification, write-through) and **fail closed at the gates** (auth, empty PIN, malformed token).
- Log with a named logger (`logging.getLogger("hub.<area>")`); never log secrets or PINs.

## 5. How to…

### Add an endpoint

1. Put it on the right router (`*_routes.py`, `Timesheet/routes.py`). Choose the auth dependency deliberately: `require_dashboard` (console), `worker_auth.current_worker` (worker API), `Timesheet current_user/require_elevated/require_admin`. An endpoint with no dependency is public.
2. Validate input with a Pydantic model; return a stable shape.
3. Add tests, including the **unauthenticated** case.
4. Run `gen_api_reference.py` and commit the regenerated `docs/api/API-REFERENCE.md`. If the route is intentionally public, add its reason to the `reasons` map in the generator.
5. If it is a hidden HTML page or fallback-sensitive path, add its prefix to `_RESERVED_PREFIXES` in `main.py` so the SPA fallback does not swallow bad URLs.

### Add a transaction type

Touch every place that enumerates types, or `GET /api/queue` will start returning `500`s (this happened when `clock` was missing from the response model):

1. `schemas.TransactionType`.
2. A `write_<type>_transaction` in `sync_writer.py` — pre-validate, one transaction, roll back on failure.
3. A branch in `sync_runner._sync_one_pending`; decide whether it is write-through (`WRITE_THROUGH_TYPES`).
4. Resolvers in `resolvers.py` for any name → Access ID lookup; mark unresolvable fields `unresolved_fields` so the row parks.
5. Preview support in `sync_preview.py`.
6. Tests: happy path, safety abort, rollback, idempotent re-run.

### Add an Access schema change

1. A new numbered script in `access-hub/migrations/` — **additive and idempotent** (probe for the column/row first). Never drop or restructure client tables.
2. Make the Hub tolerate the schema *before* the change (probe once, degrade gracefully), as `app_users.columns_present()` does.
3. Add it to `CLIENT_DATABASE_CHANGES.md` and to the upgrade tool, with preview and verify.
4. Apply to the **dev copy**, then ship in a `migrations` module. A rollback cannot undo it.

### Add an Access-backed domain (a new kind of Hub-owned record)

The standing rule is that business data and settings live in Access; the Hub keeps a refreshed copy ([ADR-0013](../architecture/adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md)). **Ask the owner before adding a Hub-only store.**

1. Add the Access table(s) to `deploy/database-changes/upgrade_database.py` and `manual_changes.sql`, bump `SCHEMA_VERSION`, and add them to [ACCESS-DATABASE-CHANGES-LIST.md](../ACCESS-DATABASE-CHANGES-LIST.md).
2. Write `<domain>_access.py` with a real ODBC backend, an in-memory `MemoryBackend` for tests, and a `sync_cache()`. Probe for the table and **degrade one feature** when it is missing — never fail start-up.
3. Choose the write order deliberately and say so in the docstring: *Access first* (settings, rules) or *Hub first with an `access_dirty` mark* (anything saved on a worker's request path).
4. Never overwrite a row changed in the last 30 seconds or still marked dirty; Access wins any other conflict.
5. Register `sync_cache` in `mirror/refresh.py` (`refresh_all`) **and** in `lifespan()` in `main.py` (each in its own `try`).
6. Test it against the in-memory backend, including "Access unavailable" and "table missing".

### Add an export

Build `(title, columns, rows, meta)` once and return `export_formats.respond_export(fmt, …)` with `?format=csv|xlsx|pdf` (csv by default). Add a golden file if the CSV is consumed elsewhere. Do not hand-roll `csv.writer` in a route. See [ADR-0016](../architecture/adr/0016-one-export-engine-with-byte-stable-csv.md); note the CSV formula-injection gap.

### Add a setting

Add it to `config.py` with `_bool`/`_int` and a safe default; add it to [CONFIGURATION-REFERENCE.md](../operations/CONFIGURATION-REFERENCE.md). If an operator should change it live, store it in `app_settings` and read it per use, as auto-sync does.

### Add an email event

Add a row to `DEFAULT_RULES` in `mailer/email_store.py`, a template in `mailer/templates.py` (HTML with a plain-text fallback), and call `notify("<event>", context, dedupe_key=…)` where it happens. `notify` must stay fail-soft: never let it raise into the caller.

### Add a Python dependency

Add it to `requirements.txt`. If it is imported dynamically, add `collect_submodules("<pkg>")` to `deploy/installer/hub.spec`, or the **frozen** exe will fail to import it even though tests pass.

### Reference bundled files (templates, JSON)

Never `Path(__file__).parent / "templates"` on its own. In the frozen exe, data lives under `sys._MEIPASS/access-hub`, and an update module may overlay it. Follow `main._template_dirs` / `_resource_path`: overlay first, then source-relative, then `_MEIPASS`.

### Change the timesheet UI

`Timesheet/templates/timesheet.html` is one file (HTML, CSS, JS). A copy lives under `deploy/installer/module-src/resources/templates/` for update modules — keep them in step ([Roadmap](../ROADMAP.md) tech debt). Nothing on the page may call `alert`, `confirm` or `prompt` (a test enforces this): they freeze a shop terminal and are suppressed in some contexts.

## 6. Domain rules that are easy to break

| Rule | Why |
|---|---|
| Business data comes from Access; the Hub caches it and never becomes a second place to maintain it. | Owner's standing rule. A "Manage jobs" screen was the wrong fix for a stale job list; the right fix was `job_sync` from `Q_JobList`. |
| Weeks follow Excel `WEEKNUM(…,1)`, keyed on `week_start`. Never `isocalendar()`. | [ADR-0012](../architecture/adr/0012-excel-week-convention-and-week-start-as-the-time-key.md). |
| One Access connection for timesheet/clock writes, serialised. | Two connections doing find-then-insert duplicated rows; ACE hides a fresh commit from a new reader for ~5 s. |
| When verifying Access contents, read from a **new process**. | A long-lived connection serves stale pages. |
| A queued row that has left `pending` (superseded) must never be written. | Stale snapshots erased clock-outs. |
| Tests must never reach the live Access file. | It has happened once; see [Testing strategy](TESTING-STRATEGY.md#4-hermetic-by-construction-conftestpy). |
| Business data and settings live in Access; the Hub caches and never becomes a second place people maintain. | Owner's standing rule ([ADR-0013](../architecture/adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md), [Roadmap R-25](../ROADMAP.md)). |
| A timesheet line naming an unknown job or service item is **parked for review**, not created. | A typo must never become a permanent contact in the client's database (`TS_AUTO_PROVISION=0`). |
| Mirror and settings changes are visible in the Hub only after the next refresh (~60 s installed). | Do not write a test or a screen that expects an Access edit to appear instantly. |
| Fail one feature, never start-up. | A missing Access table (older schema) must degrade that feature only. |
| The hosted page and the Hub share one token format. | Changing `mailer/action_token.py` without `followup/site/lib/shared.mjs` silently breaks every emailed link. |
| Pre-validate before touching Access; one transaction per document. | Orphan header rows. |

## 7. Debugging

| Need | Do |
|---|---|
| See what the Hub is doing | `access-hub/logs/hub.log`; the console's Sync history; `/health` |
| Reproduce a frozen-exe problem | Run `access-hub.exe` in a terminal with a temp `HUB_DATA_DIR`, a spare `HUB_PORT`, `HUB_BIND_HOST=127.0.0.1` (stop the real service first if it uses 8000) |
| Preview what a queued row would write | `python access-hub/sync_preview.py --preview-all` (no Access writes) |
| Inspect the Access schema | `python access-hub/tools/introspect_access.py` (read-only) |
| Compare timesheet data with Access | Console → Timesheets → Reconcile, or `python access-hub/tools/reconcile_timesheets.py` |
| Check a route's auth | [API reference](../api/API-REFERENCE.md) |
