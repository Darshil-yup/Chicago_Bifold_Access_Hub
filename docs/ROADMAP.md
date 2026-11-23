# Roadmap and technical debt

| | |
|---|---|
| **Status** | Current as of 2026-11-20 (through `464b8c1`). Items are findings from reading the code, running the suites and reviewing the installer; none is a commitment to the client. Re-statused after the 1.6.x releases: R-0 partly done, R-4 reframed, R-8 and R-25 rewritten; R-26 to R-37 are new. |
| **Audience** | The maintainer and the owner, for deciding what to do next |
| **How to read** | Priority = **Now** (do before/at the next client visit) · **Next** (this quarter) · **Later**. Effort = S (hours) · M (days) · L (weeks). `S-n` refers to [Security](security/SECURITY.md#7-known-gaps-and-accepted-risks). |

---

## 1. Do now

| ID | Item | Why | Effort | Refs |
|---|---|---|---|---|
| **R-0** | **Finish the admin-unlock fix:** the owner can now set a new admin-unlock password on the dashboard, but the installer seed still carries the workbook's known default and nothing prompts for a change. Generate a random value per install (or require one in the wizard) and show it once. | A client installed from the seed has a publicly known admin unlock until someone changes it. *Partly done in 1.6.22.* | S | S-0 |
| **R-1** | **Enforce worker auth** (`REQUIRE_WORKER_AUTH=1`). First decide what a queued offline submission does when its 12-hour token has expired at replay time. | Until then anyone on port 8000 can write to the queue and edit inventory. | M | S-1, [ADR-0010](architecture/adr/0010-staged-enforcement-of-worker-auth.md) |
| **R-2** | **Close the small auth holes:** throttle the console password and make the owner username configurable; require auth on `PATCH /api/queue/{id}/mark-synced` and `POST /api/heartbeat`; re-check `IsDisabled` in `current_worker`. | Unthrottled password guessing; flag/status disagreement; disabled workers keep working ≤ 12 h. | S | S-2, S-5, S-7 |
| **R-3** | **Tighten the installer's exposure:** firewall rule to `profile=domain,private` (or `localsubnet`); data directory `users-modify` → Administrators + service account. | The installer is looser than its own documentation. | S | S-3, S-16 |
| **R-4** | **Fix the backup:** read from ProgramData on installer installs; include `hub.env` and `timesheet.db`; use SQLite's online-backup API; copy off the box; verify with `integrity_check`; alert when stale. **Add the Access database** (the Hub's records now live there) and record where the Netlify account's keys are kept. | `backup.ps1` reports success while copying nothing on an installer install. The loss from the gap shrank in 1.6.22 but the Access file is now the single most important thing to back up. | M | S-11, [Backup and DR](operations/BACKUP-AND-DISASTER-RECOVERY.md) |
| **R-6** | **Make monitoring real:** evaluate health on a timer inside the Hub (so degraded/recovered emails do not depend on an outside poller); report the email, reminder and **follow-up pull** threads, the age of the Access-backed re-read, oldest-pending age and backup age in `/health`. | The degraded alert is sent only if something calls `/health`; three of five workers are invisible to it. | M | [Monitoring](operations/MONITORING-AND-ALERTING.md) |
| **R-8** | **Fix the four failing Hub tests and keep the suites green.** Three tests capture `date.today()` at import and fail if a run crosses midnight (`test_history_and_filters` ×2, `test_my_clock_log`); `test_projects_page::test_iif_endpoint_…` reads only top-level `app.routes` and misses nested routers. Compute "today" inside the test; walk the nested routers. Investigate the intermittent `test_each_approval_mints_a_different_pin`. | A red suite is normal now, which hides real failures; the Hub suite takes ~10 minutes. | S | [Testing](engineering/TESTING-STRATEGY.md) |
| **R-26** | **Decide how timesheet PINs are stored and shown.** Today a clear-text copy sits in `timesheet.db` and Access `T_Contacts.Password`, is displayed in the console and is included in CSV/Excel exports. Options are in ADR-0015; at minimum omit PIN columns from exports and restrict the Access file and data folder. Also remove or neutralise the "PIN already in use" response. | Anyone with the Access file or a saved export learns every worker's PIN. | S–M | S-17, S-18, [ADR-0015](architecture/adr/0015-owner-visible-timesheet-pins-shared-with-access.md) |
| **R-27** | **Restrict who can write the Hub's tables in Access** (`T_Hub_*`, `T_Email_*`, `T_Followup_*`, `T_Timesheet_Access*`) to the service account and an administrator, and document it in the install guide. | Editing those tables changes alert recipients, access levels, lock-out rules and the admin-unlock hash. | S | S-19 |
| **R-28** | **Govern the follow-up page:** record who owns the Netlify account and the DNS name, keep the two keys somewhere other than the Hub PC, add a rate limit to the answer function, and consider a shorter link lifetime than 120 days. | A third party and two shared secrets now sit on the public path; there is no documented second owner. | S–M | S-21, [ADR-0014](architecture/adr/0014-hosted-follow-up-page-with-outbound-pull.md) |

## 2. Next

| ID | Item | Why | Effort | Refs |
|---|---|---|---|---|
| **R-38** | **Parts, Purchasing and Invoice modules.** **Status: Parts v1, Purchasing v1 and Invoice v1 are built (not yet released); Invoice needs the tables tool run on the client's back end; tax calculation, payment methods, door-configuration pricing, packing slips and the QuickBooks export are the next phase.** Purchasing first (tables exist), then Parts (catalog prices, door-line configuration), then Invoice (new Access tables, deposit/final/credit card documents, QuickBooks breakup, crates, packing slip). | The client's Nov 20 demo and job workbooks define them; Access has no invoice, tax-rate or door-line tables. | Large | [NEXT-MODULES-PARTS-INVOICE-PURCHASING.md](product/NEXT-MODULES-PARTS-INVOICE-PURCHASING.md), `product/module-data/` |
| **R-5** | **A "replay since" tool for an Access restore** (re-queue `synced` rows newer than a timestamp, with fresh `client_txn_id`s and a dry-run). | After restoring Access, rows the Hub already marked synced are not re-sent; recovery is hand-edited SQL. | M | [Backup and DR §5.3](operations/BACKUP-AND-DISASTER-RECOVERY.md) |
| **R-7** | **CI.** A Windows GitHub Actions job: default Hub suite, Timesheet suite, updater/installer tests, `gen_api_reference.py --check`, a Python linter. | There is no `.github/`, no pre-commit and no lint config. | M | [Testing §6](engineering/TESTING-STRATEGY.md) |
| **R-9** | **Schedule retention** — queue rows, and the email outbox/send log (no retention exists) — and prune or archive the `*.backup-` and `*.merge-backup-` files the upgrade and merge tools leave beside the database. | The queue table grows until someone runs the CLI; the console re-counts it every ~4 s; personal data in the outbox accumulates indefinitely. | S | [Data privacy §5](security/DATA-PRIVACY.md) |
| **R-10** | **One signing helper; no built-in fallback secrets.** Replace the four near-identical token modules; refuse to start (or mint and persist a random secret) when none is configured. | Duplication invites drift; fallbacks are hard-coded strings. | M | S-4, [ADR-0005](architecture/adr/0005-stateless-signed-tokens-for-sessions.md) |
| **R-11** | **Unify identity.** One person, one PIN, one lockout counter, across `T_AppUsers`, `timesheet.db` and `T_Contacts.Password`. Decide with R-26 whether any clear-text PIN should remain. | A worker has two PINs and the timesheet PIN now exists in three places; three credential stores to administer. | L | [ADR-0006](architecture/adr/0006-pbkdf2-pins-with-lockout-as-the-primary-defence.md), [ADR-0015](architecture/adr/0015-owner-visible-timesheet-pins-shared-with-access.md) |
| **R-12** | **Release hygiene.** Single source of truth for the version (the `VERSION` file) feeding the installer, FastAPI and the console; tag every shipped build (newest in the changelog is 1.6.25); stop defaulting `HubVersion` to 1.0.0; **release in smaller commits** (1.6.22 landed as one commit holding a dozen modules). | The three version sources disagree, no commit maps to a client version, and a release is hard to review or revert on its own. | S | [Deployment §1](release/DEPLOYMENT-AND-RELEASE.md) |
| **R-13** | **Resolve the mirror's Postgres claim:** either implement it or delete the config comment and plan wording. | `config.py` advertises a backend the store rejects. | S | [ADR-0003](architecture/adr/0003-local-read-mirror-in-sqlite.md) |
| **R-14** | **Refresh the manual test plan** (last edited 2026-09-19) to cover contacts, PTO, weekly sign-off, exports, the follow-up page and the Manager, and fold in the [go-live checklist](GO-LIVE-CHECKLIST.md). | It predates most of the system. | S | [Docs index](README.md) |
| **R-15** | **Test the on-device outbox** (Jest with fake storage and `fetch`). | The core offline promise has no automated test. | M | [ADR-0011](architecture/adr/0011-offline-first-worker-app-with-device-outbox.md) |
| **R-16** | **A supported TLS setup** (Caddy reverse proxy recipe) and `PUBLIC_APP_URL` guidance. | PINs and tokens travel in clear text; PWAs install only over HTTPS. | M | S-9 |
| **R-17** | **Lock dependencies**; split `requirements-dev.txt`; add `pip-audit`. | Floating `>=` pins; `pytest`/`psutil` ship in the runtime requirements. | S | S-15 |
| **R-29** | **Guard CSV exports against formula injection** (prefix risky cells) once consumers of the byte-stable CSVs are identified — or steer people to Excel. | A cell starting `=`, `+`, `-` or `@` runs as a formula in Excel. | S | S-20, [ADR-0016](architecture/adr/0016-one-export-engine-with-byte-stable-csv.md) |
| **R-30** | **Person-level privacy tooling:** a report of everything held about one person, and a documented, tested erase/anonymise procedure across Access, `timesheet.db`, the outbox and exports; agree retention periods with the client's counsel. | Requests are manual and unrehearsed. | M | [Data privacy §6, §8](security/DATA-PRIVACY.md) |
| **R-31** | **Ship the Access Hub Manager:** copy `AccessHub-Manager.exe` into the delivery and update folders (today it is built to `dist\` but "not packaged"), and test the WebView2-missing fallback on a clean PC. | The client's preferred update path is not in what the client receives. | S | [Deployment §10](release/DEPLOYMENT-AND-RELEASE.md) |
| **R-32** | **Share the Access-backed-domain code.** Twelve `*_access.py` modules repeat the same backend / in-memory backend / `sync_cache` shape and two write orders; extract the common parts once the behaviour is pinned by tests. Correct the `email_access.py` docstring (it still says the outbox and passwords are not in Access). | Duplication and doc drift in the most failure-prone part of the system. | M | [ADR-0013](architecture/adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md) |
| **R-33** | **Rehearse the recoveries:** a real restore of the Hub PC and of an older Access file (§5.2 and §5.3 of Backup and DR have not been run), and write down what the Hub does to its newer copy after an Access restore. | The two procedures are inferred, not proven. | M | [Backup and DR](operations/BACKUP-AND-DISASTER-RECOVERY.md) |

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
| R-34 | Split the very large files: `dashboard.html` (9 688 lines), `timesheet.html` (4 285), `main.py` (1 526), `console_routes.py` (1 886), `sync_writer.py` (1 537). | Review and merge-conflict cost; the module-src copies must be hand-synced. |
| R-35 | Separation of duties on payroll (an Accountant can edit others' current time; Admin can edit any week) and distinct rights for Sales and Data Entry, which today mirror Employee. | [Access control §7](security/ACCESS-CONTROL-AND-ROLES.md) |
| R-36 | A per-person console login with an audit trail, replacing the single shared owner login. | S-5, R-22 |
| R-37 | The "Company Assistant" chat over live data is a **draft design with nothing built** (`docs/superpowers/specs/2026-11-02-company-assistant-design.md`). Revisit only with a requirement the current search, filters and exports do not meet. | Considered, not planned |
| R-25 | **Standing rule: business data and settings live in Access.** The earlier exception for reminder schedules ("Access has no fields for it") is **closed** — they are in `T_Followup_*` since 1.6.22. Any *new* Hub-owned store needs the owner's approval first. | [ADR-0013](architecture/adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md) |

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
| Two write orders | Access-first domains and Hub-first-with-dirty-flag domains coexist with no shared abstraction. | A new domain can pick the wrong one; see R-32. |
| Hand-synced copies | `deploy/installer/module-src/resources/templates/*.html` still duplicate `access-hub/templates` and `Timesheet/templates`. | A forgotten sync ships an old page. |
| Docstring drift | `email_access.py` says passwords and the outbox are not in Access; `config.py` still advertises a Postgres mirror. | Misleads the next maintainer. |
| Test fragility | Three tests capture today's date at import (they fail if a run crosses midnight); one reads only top-level routes. | A red suite is routine, which hides real failures. |
| Documentation drift | Several 2026-09 documents describe a superseded state (see the [index](README.md)). | Marked historical rather than rewritten. |

## 5. Strategic questions for the owner

1. **Is the Hub PC allowed to be a single point of failure?** If not: a warm spare Hub PC with the same database path, or a documented 2-hour rebuild drill.
2. **Is Access staying?** Every decision so far assumes yes. If the client plans to move off Access, the Hub's API and queue are the seam to keep; the Access-specific code is `sync_writer`, `resolvers`, `mirror.refresh`, `app_users` and `job_sync`.
3. **Who is the second admin?** One shared console password and one owner login is a bus-factor and audit problem.
4. **What are the agreed RPO/RTO?** The values in [Backup and DR](operations/BACKUP-AND-DISASTER-RECOVERY.md) are proposals.
5. **When does worker-auth enforcement go live,** and who tests the offline-replay case first?
