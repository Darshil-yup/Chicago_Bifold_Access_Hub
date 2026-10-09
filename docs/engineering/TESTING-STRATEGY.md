# Testing strategy

| | |
|---|---|
| **Status** | Current — suite results below were measured on 2026-10-08/09 |
| **Audience** | Engineers, reviewers, anyone deciding whether a change is safe to ship |
| **Companion docs** | [Development guide](DEVELOPMENT-GUIDE.md) · [Manual test plan](../MANUAL-TEST-PLAN.md) · [Deployment](../release/DEPLOYMENT-AND-RELEASE.md) |

---

## 1. Objectives

1. **Never touch the production Access database.** This outranks every other goal; it has failed once already (7 stray `T_MTODocs` rows, IDs 5856–5863, written into the client's live file by an interrupted run).
2. Prove the properties the design depends on: no lost or doubled submissions, bad data parked not blocking, graceful Access failure, correct auth and scoping.
3. Keep the default run **fast and hermetic** so it is run before every commit.
4. Keep the slow, Access-dependent, and manual checks available but opt-in.

## 2. The test pyramid here

```mermaid
flowchart TB
    M["Manual: MANUAL-TEST-PLAN.md<br/>real devices, real Access copy, go-live checklist"]
    L["Load / stress / concurrency<br/>marked slow + access - opt in"]
    E["End-to-end against a REAL Access copy<br/>marked access - opt in"]
    I["API / integration with mocked Access<br/>FastAPI TestClient, SQLite temp files"]
    U["Unit: hashing, throttle, resolvers, week maths,<br/>token signing, mailer, updater"]
    U --> I --> E --> L --> M
```

## 3. Suites and current results

Measured with the repo's `.venv` (Python 3.10.11, pytest 9.1.1) on the developer's **working tree** on 2026-10-08/09 — the last commit plus
uncommitted work in progress, not a clean checkout. Counts move as tests are added (667 Hub tests were collected earlier the same day, 671 passed
in the final run), so treat them as a snapshot and re-measure before quoting them.

| Suite | Command | Result | Notes |
|---|---|---|---|
| **Hub — default** | `cd access-hub && python -m pytest -q` | **671 passed, 0 failed**, 46 deselected, 139 s | Default `addopts` deselect `slow` and `access`. |
| Hub — Access-backed | `python -m pytest -m access` | not run in this review | Needs a dev copy of the database. |
| Hub — load / stress | `python -m pytest -m slow` | not run in this review | Script-style suites; they leave marker rows in the Access dev copy and have a `--cleanup` pass. |
| **Timesheet** | `python -m pytest Timesheet/tests -q` (from repo root) | **137 passed, 1 failed**, 120 s | The failure comes from uncommitted edits in the working tree, not from the committed code — see below. |
| **Updater** | `python -m pytest deploy/installer/hub_update -q` | **38 passed**, 1 s | Manifest, verification, snapshot, apply, migrate, orchestrator, service. |
| **Installer DB-upgrade CLI** | `python -m pytest deploy/installer -q` | **46 passed**, 1 s | Preview/apply/refuse-while-running paths. |
| Worker app (TypeScript) | `npm run lint` in `inventory/frontend` | no automated tests | Only the linter exists. |
| API reference | `python access-hub/tools/gen_api_reference.py --check` | up to date | Fails if the committed file drifts from the code. |

### Open items found while measuring

- **`Timesheet/tests/test_timesheet.py::TestPage::test_the_recall_form_replaced_its_prompts` fails** because the *working copy* of `Timesheet/templates/timesheet.html` (uncommitted edits) no longer contains the bank-recall modal (`id="recallModal"`, `recallDay`, `recallHours`). The committed version at `HEAD` has all of them (4 occurrences), so this test is expected to pass on a clean checkout; that was not re-run on one. Either the removal is unintended, or the test must change with it. Resolve before that file is committed.
- **One intermittent failure** was seen once: `test_pin_reset_requests.py::TestApprove::test_each_approval_mints_a_different_pin` got `409` instead of `200` in a run stopped with `-x`. It passed alone (20/20) and in the next full run. Not yet explained; the Access read-cache delay (a fresh commit can be invisible to a new reader for a few seconds) is the first suspect. Treat as flaky, not as noise.
- **`no such table: email_settings`** appears in the logs of several tests: the mailer is initialised only in `lifespan`, which `TestClient(app)` without a context manager does not run. `notify()` is fail-soft so nothing fails, but those tests do not exercise the email path they appear to.

## 4. Hermetic by construction: `conftest.py`

`access-hub/conftest.py` runs before any module imports `config`, and forces the environment so a developer's `.env` cannot leak in:

| Guard | Effect |
|---|---|
| `ACCESS_DB_PATH` replaced | Resolved from `HUB_TEST_ACCESS_DB`, else the dev copy `D:\HubDev\DBMS_be.dev.accdb`, else **blank** so Access tests fail loudly instead of reaching production. |
| Refuses to start | If the resolved test database *is* the production path from `.env`. `HUB_ALLOW_PROD_ACCESS_TESTS=1` opts out — never set it. |
| `TS_WRITE_THROUGH=0` (assigned) | Timesheet saves no longer push to Access in a background thread. Previously ordinary tests wrote test punches and a `"TestJob"` into the dev database. |
| `TIMESHEET_DB_PATH` → temp copy | Tests `DELETE FROM entries/clock_events`; without this a run wiped the imported history (927 entries, 6.5k punches). |
| `DASHBOARD_PASSWORD=""` | Suite assumes an unprotected console; an `.env` password would turn ~70 tests into redirects. |
| `REQUIRE_WORKER_AUTH=0` | Functional tests exercise behaviour; `test_worker_auth.py` switches enforcement on per test. |
| `HUB_RESOURCES_DIR=""` | Tests use repo templates, not an older installed overlay. |
| Temp queue and mirror DBs | `hub_test_queue.db`, `hub_test_mirror.db`, with WAL sidecars removed first. |
| Mirror and auto-sync daemons off | No background threads during tests. |

The Timesheet suite has its own `conftest.py` with the same intent.

## 5. What each area is tested for

| Property | Suites |
|---|---|
| Queue state machine, idempotency, retry budget, parking | `test_main`, `test_sync_runner`, `test_sync_status`, `test_queue_admin`, `test_queue_maintenance` |
| Atomic Access writes, rollback, header-only orphan | `test_sync_writer`, `test_batch_isolation`, `test_access_column_fill` |
| Name → Access ID resolution | `test_resolvers`, `test_sync_preview` |
| Daemons survive Access failures | `test_worker_resilience`, `test_lock`, `test_share_probe` |
| Read mirror | `test_mirror_store`, `test_mirror_refresh`, `test_mirror_routes` |
| Auth: PIN hashing, lockout, sessions, scoping | `test_hub_auth`, `test_login_throttle`, `test_auth_routes`, `test_dashboard_auth`, `test_worker_auth`, `test_unified_login`, `test_admin_user_routes`, `test_pin_reset_requests` |
| Timesheet write-through, reconcile, console views | `test_timesheet_writer`, `test_clock_writeback`, `test_console_*`, `test_job_sync`, `test_timesheet_projects_and_services` |
| Email, reminders, decisions | `test_mailer`, `test_mailer_events`, `test_email_routes`, `test_reminder_*`, `test_notification_decision`, `test_inquiry_routes` |
| Whole user journeys and redirects | `test_flow_journeys` |
| Serving: SPA fallback, reserved prefixes, overlay | `test_app_serving`, `test_app_url`, `test_resource_overlay`, `test_dashboard_template`, `test_health` |
| Auth against a real `.accdb` | `test_auth_access_e2e`, `test_project_access_e2e` (`access`) |
| Capacity and concurrency | `test_load_concurrency`, `test_integration_stress` (`slow`, `access`), `tools/loadtest.py` |
| Weeks, hours rules, import fidelity | `Timesheet/tests/test_timesheet.py` — including a check that nothing on the page calls `alert`/`confirm`/`prompt` |
| Update safety | `deploy/installer/hub_update/test_*.py` |

`access-hub/audit_rigorous_integration.py` is a separate, deliberately heavyweight audit script (schema integrity of the production
tables, locking behaviour, every transaction type with verified cleanup, exports, and a "zero pollution" check). Run it by hand
against a copy, not in CI.

## 6. Gaps

| Gap | Risk | Suggestion |
|---|---|---|
| **No CI.** There is no `.github/workflows`, pre-commit, or lint config for Python. The only gate is a developer remembering to run the suite. | A broken commit reaches the shared branch; the failing Timesheet test above went unnoticed. | A Windows GitHub Actions job running the three default suites and `gen_api_reference.py --check` (all hermetic). |
| No automated tests for the worker app, including the on-device outbox. | The offline guarantee is verified by hand. | Jest tests for `lib/outbox.ts` with a fake storage and fake `fetch`. |
| Access-backed and load suites are not hermetic and are excluded by default. | Regressions in the real write path are found late. | A CI job with its own Access copy (`HUB_TEST_ACCESS_DB`). |
| No test of the packaged `.exe` end to end. | A frozen-bundle problem (templates, env) appears only on install. | A sandbox smoke test: build, install silently, hit `/health`. |
| Manual test plan is dated 2026-09-06 and predates unified login, email, inquiries, reminders and the installer. | It under-tests the newest features. | Refresh it; see the [Roadmap](../ROADMAP.md). |
| `requirements.txt` mixes runtime and test dependencies and is not locked. | A new dependency release can change results. | Split `requirements-dev.txt`; add a lock file. |

## 7. Definition of done for a change

- [ ] Default Hub suite green (`cd access-hub && python -m pytest -q`).
- [ ] Timesheet suite green if `Timesheet/` or its template changed.
- [ ] A new test for new behaviour, written to fail first.
- [ ] If a route was added, removed or re-secured: `python access-hub/tools/gen_api_reference.py` and commit the result.
- [ ] If the Access schema is touched: a numbered migration, its idempotency tested, applied to the **dev copy** first.
- [ ] If the installer or updater changed: the sandbox smoke test of the built exe ([Deployment](../release/DEPLOYMENT-AND-RELEASE.md)).
- [ ] No secret, database, or client data in the diff.
