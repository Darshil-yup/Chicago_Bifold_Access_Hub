# Access Hub

The FastAPI service that sits between every device and the company's Microsoft Access database. It is the **only** process that writes to
Access for the worker app and the timesheet; everything else talks to the Hub.

> This README is the module-level quick start. The full documentation is in [`docs/`](../docs/README.md) — start with the
> [architecture](../docs/architecture/ARCHITECTURE.md).

## What it does

| Capability | How | Where |
|---|---|---|
| **Durable write queue** | Requisition, receiving, MTO, inventory, timesheet and clock submissions are validated, stored in SQLite, and drained into Access by one writer. Idempotent via `client_txn_id`; unresolvable rows park in `needs_review` without blocking the rest. | `database.py`, `sync_runner.py`, `sync_writer.py`, `resolvers.py` |
| **Read mirror** | Parts, projects and inquiries copied from Access into a local SQLite mirror, refreshed on a timer. | `mirror/` |
| **Timesheet and clock** | Weekly grid, clock terminal, reports, change requests; saved locally, **written through to Access** and verified. | `../Timesheet/`, `ts_queue.py`, `timesheet_reconcile.py`, `job_sync.py` |
| **Authentication** | Worker PINs (PBKDF2 + lockout) against `T_AppUsers`; console login; timesheet sessions; signed email-decision links. | `auth_routes.py`, `hub_auth.py`, `worker_auth.py`, `dashboard_auth.py`, `login_throttle.py` |
| **Operations console** | Queue triage, sync control and history, users, timesheets, inquiries, email service, reminders. | `main.py`, `console_routes.py`, `templates/` |
| **Email and reminders** | Durable outbox, SMTP/console/fake providers, DPAPI-encrypted secrets, quote follow-up series, collection of customer answers from the hosted page. | `mailer/` |
| **Access-backed records** | Settings, email, follow-ups, access levels, weekly sign-off, time off, workers' PINs and contacts are *recorded in Access*; the Hub keeps a copy re-read about once a minute ([ADR-0013](../docs/architecture/adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md)). | `*_access.py` |
| **Contacts and documents** | The whole `T_Contacts` list with search, edit, guarded delete and attached files. | `contact_routes.py`, `contacts_access.py`, `contact_documents.py` |
| **Exports** | CSV, Excel, PDF and QuickBooks `.IIF`. | `export_formats.py`, `../Timesheet/iif.py` |
| **Serving the worker app** | Serves the built Expo bundle at `/` and the console at `/dashboard`. | `main.py`, `../deploy/webroot/` |
| **Health** | `GET /health` — queue counts, Access reachability, mirror freshness, worker-thread liveness. | `main.health` |

Endpoints are listed, with their auth class, in the generated [API reference](../docs/api/API-REFERENCE.md); the live schema is at `/docs`.

## Run it (development)

```powershell
# from the repo root
python -m venv .venv
.\.venv\Scripts\pip install -r access-hub\requirements.txt

copy access-hub\.env.example access-hub\.env      # set ACCESS_DB_PATH to a COPY of the database

cd access-hub
..\.venv\Scripts\python -m uvicorn main:app --reload --port 8000
```

Open `http://127.0.0.1:8000/docs` (API), `/dashboard` (console), `/timesheet`, `/timesheet/clock`.
Python 3.10+, 64-bit, and the 64-bit Microsoft Access ODBC driver are required.

Every setting is documented in the [configuration reference](../docs/operations/CONFIGURATION-REFERENCE.md).
Without `DASHBOARD_PASSWORD` the console is open (and shows a warning banner).

## Test it

```powershell
cd access-hub
..\.venv\Scripts\python -m pytest -q          # fast, hermetic default: ~1,800 tests, about 10 minutes (slow/access suites deselected)
```

`conftest.py` forces every path away from the live database and switches write-through off, so the default run cannot touch production.
See the [testing strategy](../docs/engineering/TESTING-STRATEGY.md) for the access-backed and load suites.

## Layout

```
access-hub/
  main.py                  app, lifespan (starts the workers), queue/sync/health/login routes
  config.py                every setting, env-driven
  database.py schemas.py   queue schema, request/response models
  sync_runner.py           claim -> resolve -> write -> verify; retry budget; write-through
  sync_writer.py           atomic Access writes per transaction type
  resolvers.py             part / project / user name -> Access ID
  sync_preview.py          dry-run of what a queued row would write
  mirror/                  store, refresh, routes, images
  mailer/                  outbox, providers, reminders, templates, security
  *_routes.py              auth, admin users, console, inventory, projects, stats, inquiries, email, notification decisions
  worker_auth.py ...       sessions and PIN hashing
  timesheet_reconcile.py   cross-check timesheet.db against Access
  migrations/              numbered, idempotent scripts for the client's Access file
  tools/                   load test, schema introspection, DB preparation, reconcile CLI, API-reference generator
  *_access.py              one module per Access-backed domain (email, outbox, follow-up, access levels, sign-off,
                           time off, workers, entries, clock, contacts, board, service items)
  export_formats.py        one engine for CSV / Excel / PDF downloads
  test_*.py                111 test modules
```

## Command-line tools

| Tool | Purpose |
|---|---|
| `python sync_runner.py --sync-all` / `--sync-one <id>` | Drain the queue by hand |
| `python sync_preview.py --preview-all` | Show what pending rows would write (no Access writes) |
| `python queue_maintenance.py [--apply --vacuum]` | Prune finished queue rows (dry run by default) |
| `python tools/introspect_access.py` | Read-only schema dump of the Access database |
| `python tools/reconcile_timesheets.py` | Compare `timesheet.db` with Access |
| `python tools/loadtest.py --url http://… --devices 40` | Simulate devices against a **throwaway** Hub |
| `python tools/gen_api_reference.py [--check]` | Regenerate / verify the API reference |
| `python access_bridge_test.py --list-tables` | Standalone Access ODBC diagnostic (see `.env.example`) |

## Operating it

Production installs run this as the Windows service `ChicagoAccessHub` from the packaged installer — see the
[runbook](../docs/RUNBOOK.md), [monitoring](../docs/operations/MONITORING-AND-ALERTING.md) and
[deployment and release](../docs/release/DEPLOYMENT-AND-RELEASE.md).
