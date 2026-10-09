# Roadmap and technical debt

| | |
|---|---|
| **Status** | Current as of 2026-10-09. Items are findings from reading the code, running the suites and reviewing the installer; none is a commitment to the client. |
| **Audience** | The maintainer and the owner, for deciding what to do next |
| **How to read** | Priority = **Now** (do before/at the next client visit) · **Next** (this quarter) · **Later**. Effort = S (hours) · M (days) · L (weeks). `S-n` refers to [Security](security/SECURITY.md#7-known-gaps-and-accepted-risks). |

---

## 1. Do now

| ID | Item | Why | Effort | Refs |
|---|---|---|---|---|
| **R-0** | **Change the timesheet admin password and stop shipping the default.** Generate a random one per install (or require it in the wizard) and add a "change admin password" action. | The bundled seed and the dev DB carry the workbook's publicly documented default; nothing can change it short of re-running the importer. | S–M | S-0 |
| **R-1** | **Enforce worker auth** (`REQUIRE_WORKER_AUTH=1`). First decide what a queued offline submission does when its 12-hour token has expired at replay time. | Until then anyone on port 8000 can write to the queue and edit inventory. | M | S-1, [ADR-0010](architecture/adr/0010-staged-enforcement-of-worker-auth.md) |
| **R-2** | **Close the small auth holes:** throttle the console password and make the owner username configurable; require auth on `PATCH /api/queue/{id}/mark-synced` and `POST /api/heartbeat`; re-check `IsDisabled` in `current_worker`. | Unthrottled password guessing; flag/status disagreement; disabled workers keep working ≤ 12 h. | S | S-2, S-5, S-7 |
| **R-3** | **Tighten the installer's exposure:** firewall rule to `profile=domain,private` (or `localsubnet`); data directory `users-modify` → Administrators + service account. | The installer is looser than its own documentation. | S | S-3, S-16 |
| **R-4** | **Fix the backup:** include `timesheet.db` and `hub.env`; read from ProgramData on installer installs; use SQLite's online-backup API; copy off the box; verify with `integrity_check`; alert when stale. | `backup.ps1` reports success while copying nothing on an installer install, and omits PIN hashes and change requests. | M | S-11, [Backup and DR](operations/BACKUP-AND-DISASTER-RECOVERY.md) |
| **R-6** | **Make monitoring real:** evaluate health on a timer inside the Hub (so degraded/recovered emails do not depend on an outside poller); report email and reminder thread liveness, oldest-pending age and backup age in `/health`. | The degraded alert is sent only if something calls `/health`. | M | [Monitoring](operations/MONITORING-AND-ALERTING.md) |
| **R-8** | **Get the suites green and keep them green.** Resolve the Timesheet recall-modal test (uncommitted template edit removed the modal); investigate the intermittent `test_each_approval_mints_a_different_pin` 409. | A failing test is currently in the tree; the flaky one erodes trust in the suite. | S | [Testing](engineering/TESTING-STRATEGY.md) |

## 2. Next

| ID | Item | Why | Effort | Refs |
|---|---|---|---|---|
| **R-5** | **A "replay since" tool for an Access restore** (re-queue `synced` rows newer than a timestamp, with fresh `client_txn_id`s and a dry-run). | After restoring Access, rows the Hub already marked synced are not re-sent; recovery is hand-edited SQL. | M | [Backup and DR §5.3](operations/BACKUP-AND-DISASTER-RECOVERY.md) |
| **R-7** | **CI.** A Windows GitHub Actions job: default Hub suite, Timesheet suite, updater/installer tests, `gen_api_reference.py --check`, a Python linter. | There is no `.github/`, no pre-commit and no lint config. | M | [Testing §6](engineering/TESTING-STRATEGY.md) |
| **R-9** | **Schedule queue retention** (and surface queue size on the console). | The table grows until someone runs the CLI; the console re-counts it every ~4 s. | S | `queue_maintenance.py` |
| **R-10** | **One signing helper; no built-in fallback secrets.** Replace the four near-identical token modules; refuse to start (or mint and persist a random secret) when none is configured. | Duplication invites drift; fallbacks are hard-coded strings. | M | S-4, [ADR-0005](architecture/adr/0005-stateless-signed-tokens-for-sessions.md) |
| **R-11** | **Unify identity.** One person, one PIN, one lockout counter, across `T_AppUsers` and `timesheet.db`. | A worker has two PINs; three credential stores to administer and back up. | L | [ADR-0006](architecture/adr/0006-pbkdf2-pins-with-lockout-as-the-primary-defence.md) |
| **R-12** | **Release hygiene.** Single source of truth for the version (the `VERSION` file) feeding the installer, FastAPI and the console; tag every shipped build; stop defaulting `HubVersion` to 1.0.0. | The three disagree today and no commit maps to a client version. | S | [Deployment §1](release/DEPLOYMENT-AND-RELEASE.md) |
| **R-13** | **Resolve the mirror's Postgres claim:** either implement it or delete the config comment and plan wording. | `config.py` advertises a backend the store rejects. | S | [ADR-0003](architecture/adr/0003-local-read-mirror-in-sqlite.md) |
| **R-14** | **Refresh the manual test plan** and mark the 2026-09 analysis documents as historical. | The plan predates unified login, email, inquiries, reminders and the installer. | S | [Docs index](README.md) |
| **R-15** | **Test the on-device outbox** (Jest with fake storage and `fetch`). | The core offline promise has no automated test. | M | [ADR-0011](architecture/adr/0011-offline-first-worker-app-with-device-outbox.md) |
| **R-16** | **A supported TLS setup** (Caddy reverse proxy recipe) and `PUBLIC_APP_URL` guidance. | PINs and tokens travel in clear text; PWAs install only over HTTPS. | M | S-9 |
| **R-17** | **Lock dependencies**; split `requirements-dev.txt`; add `pip-audit`. | Floating `>=` pins; `pytest`/`psutil` ship in the runtime requirements. | S | S-15 |

## 3. Later

| ID | Item | Notes |
|---|---|---|
| R-18 | Stop putting tokens in URLs (`?token=`, `?login_token=`): short-lived download tickets for CSV; header-only worker tokens. | S-8 |
| R-19 | Per-source-address lockout in addition to per-name. | S-12 |
| R-20 | Sign `.hubpkg` manifests (integrity → authenticity). | S-13 |
| R-21 | Short-lived, single-use email decision links recorded server-side. | S-10 |
| R-22 | Tamper-evident audit trail (who changed what, when) for timesheet corrections and queue edits. | Today the queue and sync log are the only record. |
| R-23 | Auto-update channel built on the existing `.hubpkg` format. | Explicitly deferred in the design spec; the format allows it. |
| R-24 | Observability export (Prometheus-style `/metrics` or a log shipper) if more than one client site is run. | |
| R-25 | A second Hub-side data store for reminders is accepted ("Access has no fields for it"); any *further* Hub-owned business list needs the owner's approval first. | Standing rule: business data comes from Access. |

## 4. Technical-debt register

Code-level items that are not features, found while documenting.

| Area | Debt | Impact |
|---|---|---|
| Duplicated sources | `deploy/installer/module-src/resources/templates/*.html` are hand-synced copies of `access-hub/templates` and `Timesheet/templates`. | A forgotten sync ships old pages; the two copies are already edited together. |
| Committed build output | `deploy/webroot/` (the compiled web bundle, with hashed filenames) is tracked. | Noisy diffs, large history; a rebuild deletes and adds files. |
| Stale legacy code | `inventory/backend/` (the Sheets server), `access-hub/_archive/`, root-level `generate_*.py` report scripts. | Confusing for a newcomer; the Sheets design is documented as legacy. |
| Misplaced scripts | `access_bridge_test.py` is used as a library by `main.py`; `audit_rigorous_integration.py` sits beside the package. | Names mislead; `pytest` is configured to skip the former. |
| Script-style test suites | `test_integration_stress.py`, `test_load_concurrency.py` run via their own `main()` and leave marker rows in the dev Access copy. | Not hermetic; excluded by default. |
| Hard-coded owner | `OWNER_USERNAME = "sunil"` in `main.py`. | The console cannot have another owner without a code change. |
| Large modules | `main.py` (1,368 lines), `console_routes.py` (1,612), `sync_writer.py` (1,445). | Hard to review; `main.py` mixes queue, auth pages, settings and health. |
| Weak `/health` coupling | Alert transitions live in the request handler. | See R-6. |
| Version drift | Installer, FastAPI and `VERSION` disagree. | See R-12. |
| Documentation drift | Several 2026-09 documents describe a superseded state (see the [index](README.md)). | Marked historical rather than rewritten. |

## 5. Strategic questions for the owner

1. **Is the Hub PC allowed to be a single point of failure?** If not: a warm spare Hub PC with the same database path, or a documented 2-hour rebuild drill.
2. **Is Access staying?** Every decision so far assumes yes. If the client plans to move off Access, the Hub's API and queue are the seam to keep; the Access-specific code is `sync_writer`, `resolvers`, `mirror.refresh`, `app_users` and `job_sync`.
3. **Who is the second admin?** One shared console password and one owner login is a bus-factor and audit problem.
4. **What are the agreed RPO/RTO?** The values in [Backup and DR](operations/BACKUP-AND-DISASTER-RECOVERY.md) are proposals.
5. **When does worker-auth enforcement go live,** and who tests the offline-replay case first?
