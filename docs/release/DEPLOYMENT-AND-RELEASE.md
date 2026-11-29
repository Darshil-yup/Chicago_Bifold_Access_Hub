# Deployment and release

| | |
|---|---|
| **Status** | Current — reflects the build scripts, the `dist/` folder and the release history as of 2026-11-20 (through `464b8c1`) |
| **Audience** | The maintainer building releases; whoever installs or updates a client PC |
| **Companion docs** | [Installer README](../../deploy/installer/README.md) · [Client install guide](../../deploy/installer/CLIENT-INSTALL.md) · [Database upgrade](../../deploy/installer/DATABASE-UPGRADE.md) · [Runbook](../RUNBOOK.md) · [ADR-0007](../architecture/adr/0007-packaged-windows-service-installer.md) · [ADR-0008](../architecture/adr/0008-hubpkg-update-modules-with-snapshot-and-rollback.md) |

---

## 1. Release artefacts

| Artefact | Built by | Contains | Sent when |
|---|---|---|---|
| `AccessHub-Setup-<ver>.exe` | `build.ps1` (PyInstaller → Inno Setup) | `access-hub.exe`, `hub-first-run.exe`, `hub-update.exe`, `hub-db-upgrade.exe`, NSSM, ACE redistributable, worker web bundle, seed `timesheet.db` | New client, or a large version jump |
| `AccessHub-Update-<ver>.hubpkg` | `pack-module.ps1` | Any subset of: `webroot`, `resources`, `migrations`, `exe` | Every normal update |
| `ClientDelivery-<ver>\` + `.zip` | `package-delivery.ps1` (`-NoBackend` leaves out the 270 MB database — use it for every normal update; the client keeps its own file and setup upgrades it in place) | The installer, install guide, standalone `Upgrade-Database.exe` + notes, `Merge-Databases.exe` and its README, `Apply-Update.bat`, `Set-FollowupKeys.bat`, the move-to-main-database guide, optionally a Hub-ready `DBMS_be.accdb`, `SHA256SUMS.txt` | First hand-off, or a larger move |
| Hub-ready `DBMS_be.accdb` + `seed/timesheet.db` | `make-seed.ps1`; `clean_seed.py` strips developer test data | Production backend after the upgrade tool; roster re-pointed at real `T_Contacts` ids | Before each installer build |
| `AccessHub-Update-<ver>.zip` + `.zip.sha256` | the module build | The package and its checksum file | With each module |
| `AccessHub-Manager.exe` | `deploy/manager/build.ps1` | The windowed Update / Merge data / Follow-up keys program | Built to `dist\`; **not yet copied into any update or delivery folder** (`deploy/manager/README.md`) |
| The hosted follow-up page | `netlify deploy` from `followup/site` | Static page, two functions | Separately, by whoever owns the Netlify account (§9) |

### Versioning

Semantic versions (`MAJOR.MINOR.PATCH`). The version is stamped into the installer and written to a `VERSION` file the updater reads
(BOM-less; the reader also tolerates a BOM). A module declares `min_version` and the updater refuses to apply below it or to downgrade.

History visible in `dist/`, the commit log and the [changelog](../../CHANGELOG.md): full installers up to **1.6.17** (delivery folders `ClientDelivery-1.6.1`, `1.6.6`, `1.6.9`, `1.6.16`, `1.6.17`); update modules from **1.1.0** through **1.6.25** (`AccessHub-Update-v1.6.24`, `v1.6.25`, each with a `.sha256`). The changelog has 1.6.25 as the newest entry.
Update modules carry `exe` + `resources` and say `requires 1.5.0 or later`, and each includes everything in the one before it. **Whether a given client has applied a given module is not recorded in the repository.**

Known inconsistencies to be aware of:
- `AccessHub.iss` defaults `HubVersion` to `1.0.0` and relies on `build.ps1 -Version` overriding it. Always pass `-Version`.
- The FastAPI app reports `version="1.0.0"` in `/openapi.json` regardless of release. The `VERSION` file is the real one.
- The git history carries no release tags. Tag each shipped build (`git tag v1.6.25`) so a client's version maps to a commit.
- Several releases landed as one large commit (for example `d03033b`, 1.6.22 — Contacts, rounding, clock log, sign-off, the Manager and every `*_access.py` module together). That makes a single release hard to review or revert on its own.

## 2. Environments

| Environment | Access database | Hub state | Used for |
|---|---|---|---|
| **Developer** | `D:\HubDev\DBMS_be.dev.accdb` (a copy) | `access-hub/*.db` beside the code | Daily work; the test suite |
| **Sandbox** | a *copy* of the client's file | a temp `HUB_DATA_DIR`, spare `HUB_PORT`, `HUB_BIND_HOST=127.0.0.1` | Smoke-testing the built exe and update modules |
| **Client** | the client's `DBMS_be.accdb` | `C:\ProgramData\Chicago BiFold Access Hub\` | Production |

**Never** install a test build over the developer PC's service, and never point a sandbox Hub at a live Access file. When starting a throwaway
Hub, set `ACCESS_DB_PATH`, `TIMESHEET_DB_PATH`, `DB_PATH`, `MIRROR_DB_URL` and `LOG_DIR` **in the same shell call that launches it** — environment
variables do not persist between PowerShell tool calls, and an unset one silently falls back to the dev `.env`.

## 3. Release flow

```mermaid
flowchart TD
    A["Tests green<br/>Hub + Timesheet + installer"] --> B["make-seed.ps1<br/>refresh seed DB + Hub-ready backend"]
    B --> C["build.ps1 -Version x.y.z -RequireDriver -Clean"]
    C --> D["Sandbox smoke test of the BUILT exe"]
    D -->|pass| E{"Fresh install<br/>or update?"}
    E -->|fresh| F["package-delivery.ps1"]
    E -->|update| G["Sync module-src/resources<br/>then pack-module.ps1"]
    F --> H["Send ClientDelivery zip + SHA256SUMS"]
    G --> I["Send .hubpkg"]
    D -->|fail| J["Fix, rebuild"]
    J --> C
```

### Step by step

```powershell
# 0. From the repo root, with the repo's .venv. Tests first.
cd access-hub ; python -m pytest -q ; cd ..
python -m pytest Timesheet/tests -q
python -m pytest deploy/installer/hub_update -q ; python -m pytest deploy/installer -q
python access-hub/tools/gen_api_reference.py --check

# 1. Fresh install only: regenerate the seed and the Hub-ready backend
.\deploy\installer\make-seed.ps1 -OutBackend "dist\ClientDelivery-<ver>\Database Backend"

# 2. Build. ALWAYS -RequireDriver and -Version for anything a client will run.
powershell -File .\deploy\installer\build.ps1 -Version <ver> -RequireDriver -Clean

# 3. Assemble the hand-off folder (fresh installs)
.\deploy\installer\package-delivery.ps1 -Version <ver>

# 3'. Or build an update module (see §5)
```

Run `build.ps1` with `powershell -File` (or redirect at the shell level). Piping `2>&1` inside Windows PowerShell 5.1 turns PyInstaller's stderr logging
into a terminating error.

**Build-machine prerequisites:** 64-bit Python 3.10+ with the repo `.venv` and `pyinstaller`; Inno Setup 6; and
`deploy\installer\vendor\AccessDatabaseEngine_X64.exe` placed by hand (Microsoft has no stable direct link; `-RequireDriver` checks it is ≥ 50 MB and
carries a valid Microsoft signature). `nssm.exe` is cached in `vendor\` on first build.

### Sandbox smoke test (mandatory)

Unit tests do not exercise the frozen executable. A real defect was found only by running the built exe: a module that located its templates with
`Path(__file__).parent / "templates"` worked in tests and **returned 500 once frozen**, because bundled data lives under `_internal\access-hub\templates`.

1. Start `access-hub.exe` from the build output with `HUB_DATA_DIR` = a temp folder, `HUB_PORT` = a spare port, `HUB_BIND_HOST=127.0.0.1`, `HUB_RESOURCES_DIR` unset, and `ACCESS_DB_PATH` = **a copy** of the client's database.
2. Check `/health`, `/dashboard` (log in), `/timesheet`, `/notifications/decide`, a worker login, and one transaction end to end.
3. For a module: apply it with the real updater to a sandbox install at the previous version, then confirm the change and that rollback works.

Rules that came out of this:
- Resource paths must follow `main._template_dirs`: overlay first, then `__file__`-relative, then `sys._MEIPASS/access-hub`.
- A new runtime package needs `collect_submodules("<pkg>")` in `hub.spec`, or the frozen build fails to import it.

## 4. Fresh install (what the client or installer does)

Detailed, client-facing steps are in [CLIENT-INSTALL.md](../../deploy/installer/CLIENT-INSTALL.md). In short:

1. Reserve the Hub PC's IP on the router; choose the PC (always on, Windows 10/11 64-bit, no sleep).
2. Run `AccessHub-Setup-<ver>.exe` (UAC → Yes). Readiness page must show no `[FAIL]`.
3. First-run wizard: database path (mapped drives converted to UNC), dashboard password, share login if the database is on a share, worker app address, and the **offer to upgrade the Access database** (accept once; it previews, backs up, applies, verifies).
4. Setup registers the service, opens TCP 8000, starts it, and runs `hub-first-run.exe --verify`, which shows a dialog only on failure.
5. Verify: dashboard opens at `http://localhost:8000/dashboard`; scan the QR from a phone on the same Wi-Fi; the worker app loads.
6. Complete the [hardening checklist](../security/SECURITY.md#8-go-live-hardening-checklist) — notably the timesheet admin password (S-0).

> **Do not re-run Setup over a live install to "update" it.** The wizard rewrites `hub.env` from scratch and recreates the service, losing configuration
> (email settings survive; they are in the queue database). Ship upgrades as `.hubpkg` instead.

## 5. Updating a live install with a `.hubpkg`

| Change | Module contents | Typical size |
|---|---|---|
| Front-end bundle only | `-Include webroot` | small |
| Templates / static / alias JSON / the timesheet page | `-Include resources` | small |
| New Access migration | `-Include migrations` (can combine with `resources`) | tiny |
| Backend logic (any `.py`) | `-Include exe` — a whole new `access-hub.exe` | tens of MB |

```powershell
# Use -Command with &, NOT -File: with -File a comma list is parsed as one string.
powershell -Command "& .\deploy\installer\pack-module.ps1 -Version 1.5.1 -MinVersion 1.5.0 -Include 'exe','resources'"
```

**Resource modules must contain the complete subtree** (`static/`, `templates/`), because the Hub resolves those directories wholesale from the overlay.
Before packing, sync `deploy\installer\module-src\resources` with: the templates, `Timesheet/templates/timesheet.html`, `static/`, and
`service_item_aliases.json`. A stale copy there silently ships old pages.

On site: double-click the `.hubpkg` (or `hub-update.exe <file>` elevated). The updater verifies the manifest and every file hash, refuses a downgrade or
a Hub below `min_version`, snapshots the install, stops the service, applies, runs migrations, restarts and health-checks — and **rolls back automatically on any
failure**. Every attempt is appended to `…\ProgramData\…\updates\history.log`.

Migrations in a module are forward-only and run against the **Access** database, which a rollback cannot un-migrate. Keep them additive and idempotent, and apply them to the
dev copy first.

## 6. Upgrading the client's Access database

`hub-db-upgrade.exe` (Start menu → *Upgrade Access database*) or the standalone `Upgrade-Database.exe` in the delivery folder. It refuses to run while the database is open,
previews by default, saves `DBMS_be.backup-<date>.accdb` beside the file (needs ~1.5× the database's size free), applies, re-verifies, restores automatically on failure,
and writes a report to `db-upgrade-reports\`. Restart the Hub afterwards so it re-probes the schema. The tool is at **schema version 11** (`T_HubSchema`); a Hub newer than the database runs with the dependent features degraded. Run `link_timeoff_tables.ps1` once so the new tables appear in the Access front-end. Plain-language list of every change:
[ACCESS-DATABASE-CHANGES-LIST.md](../ACCESS-DATABASE-CHANGES-LIST.md) (older, shorter: [CLIENT_DATABASE_CHANGES.md](../CLIENT_DATABASE_CHANGES.md)).

**Bringing a test or pilot database's data across** is a separate tool: `Merge-Databases.exe` copies only the rows the main database lacks (timesheet weeks, punches, time off, quotes, people, jobs), never overwriting or deleting. Upgrade the main database first, point it at a *copy* of the main database for the first run, read the report, then run it on the real one. See [DATA-MERGE-README](../../deploy/installer/delivery/DATA-MERGE-README.md) and [MOVE-TO-MAIN-DATABASE](../../deploy/installer/delivery/MOVE-TO-MAIN-DATABASE.md).

## 7. Rollback

| Situation | Action |
|---|---|
| Update failed | Automatic. Confirm `history.log` says rolled back and `/health` is `ok`. |
| Update applied but is wrong | Send the previous version's module with a higher version number (the updater will not downgrade) or reinstall the previous installer. |
| Installer run failed | Run it again — it removes a stale service registration first. |
| Database upgrade failed | Automatic restore from the dated backup beside the file. |
| A migration already changed Access | Restore Access from backup ([Backup and DR](../operations/BACKUP-AND-DISASTER-RECOVERY.md)); a rollback does not un-migrate Access. |

## 8. Release checklist

- [ ] Branch merged; version chosen; `git tag v<ver>` created.
- [ ] Default Hub suite, Timesheet suite, updater and installer tests green; API reference current.
- [ ] No uncommitted edits to files that go into the build (the build packages the working tree, not `HEAD`).
- [ ] `module-src\resources` synced from the real sources.
- [ ] Seed `timesheet.db` rebuilt from the real workbook history (`import_workbook`), then `make-seed.ps1`; **timesheet admin password changed** in the seed ([Security S-0](../security/SECURITY.md#7-known-gaps-and-accepted-risks)).
- [ ] Built with `-Version` and `-RequireDriver`.
- [ ] Sandbox smoke test passed on the built exe (§3).
- [ ] Module tested by applying it to a sandbox at the previous version, including a forced failure to prove rollback.
- [ ] `SHA256SUMS.txt` (delivery) or the module's `.zip.sha256` generated; artefacts copied off the build PC.
- [ ] If a new Access table or column is needed: the upgrade tool and `manual_changes.sql` updated, `SCHEMA_VERSION` bumped, the Hub tolerates the old schema, and the change list ([ACCESS-DATABASE-CHANGES-LIST](../ACCESS-DATABASE-CHANGES-LIST.md)) updated.
- [ ] If the follow-up answer options changed: `build_site.py` run and the Netlify site redeployed.
- [ ] A new runtime package is listed in `requirements.txt` **and** collected in `hub.spec` (the 1.6.25 PDF/Excel libraries needed both).
- [ ] [Changelog](../../CHANGELOG.md) updated; client told what changed and what to verify.
- [ ] After the client applies it: `/health` `ok`, `updates\history.log` shows `applied`, spot-check the changed screen.

## 9. Deploying the hosted follow-up page

A separate deploy from the Hub, by whoever owns the Netlify account ([ADR-0014](../architecture/adr/0014-hosted-follow-up-page-with-outbound-pull.md)).

```powershell
cd followup\site
npm install
npm test                                              # token checks, no network
netlify deploy --prod --build --skip-functions-cache
```

- **`--skip-functions-cache` matters after changing environment variables:** Netlify otherwise reuses the previous function bundles and the new values never reach them. Set the variables with `--secret --scope builds functions runtime --context production`.
- Both sides need the **same** `FOLLOWUP_SECRET` and `FOLLOWUP_PULL_KEY`: in Netlify's environment and in the Hub's `hub.env` (use *Access Hub Manager → Follow-up keys* or `Set-FollowupKeys.bat`; the old `hub.env` is kept as `hub.env.bak` and the service is restarted).
- Then set **Customer follow-up page address** on the Hub console (Users tab). Without both keys the Hub's links will not verify and the console says "not set up".
- After editing `mailer/quote_response.py` answer options, run `python followup\build_site.py` to regenerate `site/options.json` (a test fails if you forget).
- A company address (for example `followup.chicagobifold.com`) is a custom domain in the Netlify project plus a DNS record the domain owner adds. Emails already sent keep pointing at the old address.
- Test without deploying: `netlify dev --offline` in `site/` serves on port 8888 with local storage.

## 10. Applying an update on the client PC

Three ways, in order of preference:

1. **Access Hub Manager** (`AccessHub-Manager.exe`): the *Update* screen shows the package and whether it can be applied, runs it with a progress bar and ends on a plain success or failure screen. It starts without administrator rights (a mapped drive such as `Z:` is invisible to an elevated process), copies the package and its checksum to `C:\Users\Public\AccessHubUpdate`, verifies the copy, and asks for elevation once, at the step that needs it.
2. **`Apply-Update.bat`** from the delivery folder, which runs the updater against the `.hubpkg`.
3. **`hub-update.exe <file>`** from an elevated prompt.

Whichever is used, the updater verifies hashes and version, snapshots, applies, migrates, health-checks and rolls back on failure ([ADR-0008](../architecture/adr/0008-hubpkg-update-modules-with-snapshot-and-rollback.md)). The rollback was hardened on 2026-10-10 (`29f242f`): the running new version is **stopped before the previous one is restored**.

**Do not run the full installer over a live install to update it** — the wizard rewrites `hub.env` and recreates the service.

Before the first go-live use the client-facing [GO-LIVE-CHECKLIST](../GO-LIVE-CHECKLIST.md): decisions needed, install day, the follow-up page, email in test mode, a pilot of a few real quotes, go-live, and the first two weeks.
