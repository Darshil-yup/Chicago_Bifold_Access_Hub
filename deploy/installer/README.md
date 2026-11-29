# Access Hub — customer-facing installer

This folder builds `AccessHub-Setup-<version>.exe`, a one-click Windows
installer for a customer's Hub PC. Everything else in `deploy/` is the older
PowerShell path — leave that in place; this is the packaged version.

## What the customer sees

```mermaid
flowchart LR
    A[Run Setup.exe] --> B[UAC prompt]
    B --> C[Inno Setup install]
    C --> D[First-run wizard<br/>pick database, set admin password]
    D --> E{Access ODBC<br/>driver present?}
    E -- no --> F[Install bundled driver<br/>or link to Microsoft]
    E -- yes --> G
    F --> G[Register ChicagoAccessHub<br/>Windows service via NSSM]
    G --> H[Post-install health check]
    H --> I[Browser opens /dashboard]
```

1. Double-click `AccessHub-Setup-1.0.0.exe`.
2. UAC prompt → Yes.
3. Inno Setup welcome screen → Next → Install.
4. **First-run wizard** pops up:
   - Pick the `DBMS_be.accdb` file.
   - Set a dashboard admin password.
   - If the Access ODBC driver is missing, the wizard blocks and links out
     to Microsoft's download page.
5. The installer registers `ChicagoAccessHub` as a Windows service and
   starts it.
6. Browser opens at `http://localhost:8000/dashboard`.

No Python install. No `.bat` files. No `pip`. No editing.

## The Access ODBC driver — fully hands-off when bundled

Drop the 64-bit **Microsoft Access Database Engine 2016 Redistributable** into
`deploy\installer\vendor\AccessDatabaseEngine_X64.exe` before building, and the
installer will install it **silently** before the setup wizard runs — the
customer clicks nothing. Download it once from:

  https://www.microsoft.com/en-us/download/details.aspx?id=54920

(Microsoft has no stable direct link, so this is placed by hand once and then
cached in `vendor\`, same as `nssm.exe`.)

If the file is **absent**, the installer still builds — it just skips the
silent driver install, and the first-run wizard falls back to detecting the
missing driver and linking the customer to the download page. So bundling it
is the difference between "client does nothing" and "client does one download".

**Caveat:** the ACE driver refuses to install alongside an *opposite-bitness*
Microsoft Office (64-bit driver + 32-bit Office, or vice-versa). On a
dedicated Hub PC with no Office this never comes up; on a shared PC, match the
bitness or use the `/quiet` 32-bit redistributable instead.

## What the installer does *not* do

- Install Python — the Hub is bundled by PyInstaller and ships its own.
- Reserve an IP for the Hub PC on the router — still the customer's IT
  job (documented in `client-README-INSTALL.md`).

## Layout on the installed PC

```
C:\Program Files\Chicago BiFold Access Hub\
├── access-hub.exe          # the service target (PyInstaller bundle)
├── hub-first-run.exe       # setup wizard, re-runnable from Start menu
├── hub-update.exe          # applies .hubpkg update modules (snapshot + rollback)
├── hub-db-upgrade.exe      # previewable, backed-up Access database upgrade
├── nssm.exe                # Windows service manager (BSD-licensed)
├── VERSION                 # installed version, read by the updater
├── webroot\                # built worker web app (loose, so a module can replace it)
├── resources\              # optional overlay of templates / static / alias JSON
├── _internal\              # bundled Python + deps
└── access-hub\             # templates, static assets, JSON manifests

C:\ProgramData\Chicago BiFold Access Hub\
├── hub.env                 # ACCESS_DB_PATH, DASHBOARD_PASSWORD, ... (plain text; see Security S-16)
├── logs\                   # hub.log (+ rotations), service-stdout.log, service-stderr.log
├── pending_transactions.db # the queue + settings + email outbox; never deleted by uninstall
├── mirror.db               # disposable read mirror
├── timesheet.db            # working copy; holds timesheet PINs and change requests
├── updates\                # history.log and per-version backups from the updater
└── db-upgrade-reports\     # one report per database upgrade
```

Uninstalling removes Program Files but preserves ProgramData, so a reinstall
comes back with the queue intact.

> **Do not re-run Setup over a live install to update it.** The wizard rewrites `hub.env` and recreates the service, so
> configuration is lost. Ship updates as `.hubpkg` modules (below).

Updates are normally applied with the **Access Hub Manager** (`deploy/manager/`) or `Apply-Update.bat`; see [Deployment §10](../../docs/release/DEPLOYMENT-AND-RELEASE.md). The database tools (upgrade, merge) are in `deploy/database-changes/`.

Further reading: [Deployment and release](../../docs/release/DEPLOYMENT-AND-RELEASE.md) ·
[ADR-0007](../../docs/architecture/adr/0007-packaged-windows-service-installer.md) ·
[ADR-0008](../../docs/architecture/adr/0008-hubpkg-update-modules-with-snapshot-and-rollback.md) ·
[Security](../../docs/security/SECURITY.md).

## Build machine prerequisites

- Python 3.10+ 64-bit with the repo's `.venv` set up:

  ```
  python -m venv .venv
  .\.venv\Scripts\pip install -r access-hub\requirements.txt pyinstaller
  ```

- **Inno Setup 6** — installer for the installer:
  https://jrsoftware.org/isdl.php

Nothing else. The build script downloads `nssm.exe` the first time it runs
and caches it under `deploy\installer\vendor\`.

## Building

From the repo root, in PowerShell:

```
powershell -File .\deploy\installer\build.ps1 -Version 1.2.0 -RequireDriver
```

Output: `dist\installer\AccessHub-Setup-1.2.0.exe`.

Run it with `powershell -File` (or redirect at the shell level) rather than piping
`2>&1` inside PowerShell 5.1: PyInstaller logs to stderr, and PowerShell turns
that into a terminating error under `$ErrorActionPreference = "Stop"`.

Flags:

- `-Version 1.2.3` — stamp a specific version into the installer and the
  AppVersion metadata.
- `-Clean` — wipe `dist\access-hub` first (do this after changing the spec).
- `-RequireDriver` — fail unless `vendor\AccessDatabaseEngine_X64.exe` is present, is
  at least 50 MB and carries a valid Microsoft signature. **Always use this for a
  client build.**
- `-SkipInstaller` — build the PyInstaller bundle only, skip the ISCC step.
  Useful for iterating on the wizard without the full installer round-trip.

## Iterating on the wizard

Run it directly against a scratch config directory instead of building the
installer every time:

```
python deploy\installer\first_run.py C:\Temp\hub-config
```

The wizard writes `C:\Temp\hub-config\hub.env`; delete the file to reset it
and reopen the dialog.

## Debugging the built exe

Run it interactively from a terminal:

```
set HUB_DATA_DIR=C:\ProgramData\Chicago BiFold Access Hub
"C:\Program Files\Chicago BiFold Access Hub\access-hub.exe"
```

That bypasses the service and streams uvicorn's log to the console. Stop the
service first (`sc stop ChicagoAccessHub`) so it does not fight for port 8000.

## Files in this folder

| File | Purpose |
|---|---|
| `launcher.py`  | Entry point compiled by PyInstaller. Loads `hub.env`, exports the SQLite paths, then hands off to `uvicorn.run`. Runs the wizard automatically when `DASHBOARD_PASSWORD` is missing. |
| `first_run.py` | Tkinter wizard: DB path picker, password fields, ODBC driver check. Writes `hub.env`. |
| `hub.spec`     | PyInstaller spec — bundles `access-hub/`, `Timesheet/`, templates, static assets, and hidden imports for uvicorn's protocol modules. |
| `AccessHub.iss` | Inno Setup script — file layout, service registration via nssm, firewall rule, shortcuts. |
| `build.ps1`    | Orchestrator that runs PyInstaller then ISCC. |
| `vendor/`      | Cached `nssm.exe` (downloaded on first run) and `AccessDatabaseEngine_X64.exe` (placed by hand once; signature-checked at build). |
| `db_upgrade_cli.py` | Customer-facing database upgrade (`hub-db-upgrade.exe`): wraps `deploy\database-changes\upgrade_database.py`; stops/starts the Hub around an Apply. The wizard calls it and offers the upgrade during setup. |
| `seed/timesheet.db` | The timesheet roster bundled as the first-run seed, with worker contact ids re-pointed at real Employee rows. Generated by `make-seed.ps1`. |
| `make-seed.ps1` | Regenerates `seed/timesheet.db` and a Hub-ready `DBMS_be.accdb` from `Timesheet/timesheet.db` + `production/DBMS_be.accdb` (copies only). |
| `package-delivery.ps1` | Assembles `dist\ClientDelivery-<ver>\` and its `.zip`: installer, guide, standalone `Upgrade-Database.exe` + notes, backend copy, SHA256SUMS. |
| `delivery/`    | Templates for the delivery folder's README files. |

## Sending an update after install (.hubpkg modules)

Once a customer is on a built version, ship changes as a small `.hubpkg`
instead of the full installer:

    # front-end / content only (tiny):
    .\deploy\installer\pack-module.ps1 -Version 1.1.0 -MinVersion 1.0.0 -Include webroot

    # backend logic change (carries a new access-hub.exe):
    .\deploy\installer\pack-module.ps1 -Version 1.2.0 -MinVersion 1.1.0 -Include exe

    # content + a DB migration:
    .\deploy\installer\pack-module.ps1 -Version 1.3.0 -MinVersion 1.2.0 -Include resources,migrations

Output: `dist\modules\AccessHub-Update-<version>.hubpkg`. Send that file to the
site. Someone there double-clicks it (or runs `hub-update.exe <file>` elevated).
The updater verifies it, snapshots the current install, stops the service,
applies the change, runs migrations, restarts, and health-checks. **If anything
fails it rolls back to the previous version automatically** and the Hub keeps
running. A record of every attempt is in
`%ProgramData%\Chicago BiFold Access Hub\updates\history.log`.

Rules the module enforces: it will not downgrade, will not apply to a Hub below
its `min_version`, and refuses any package whose contents do not match the
hashes in its manifest.

Resource modules (`resources`) and migration modules (`migrations`) read their
source files from `deploy\installer\module-src\resources` and
`deploy\installer\module-src\migrations` respectively — drop the changed files
there before packing.

A `resources` (or `webroot`) module must contain the **complete** subtree it
overlays — the whole `static/` or `templates/` directory, not just the one
changed file — because the Hub resolves those directories wholesale from the
overlay when it is present, rather than merging file-by-file.

## Producing the hand-off for a client

```
.\deploy\installer\make-seed.ps1 -OutBackend "dist\ClientDelivery-1.2.0\Database Backend"
powershell -File .\deploy\installer\build.ps1 -Version 1.2.0 -RequireDriver -Clean
.\deploy\installer\package-delivery.ps1 -Version 1.2.0
```

Re-run `make-seed.ps1` whenever `Timesheet\timesheet.db` changes, *before* building,
or the installer ships a stale roster.
