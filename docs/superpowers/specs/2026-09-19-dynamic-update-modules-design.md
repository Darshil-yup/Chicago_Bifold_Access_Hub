# Dynamic update modules for the Access Hub

**Date:** 2026-09-19
**Status:** Approved design — ready for implementation planning
**Scope:** Add a manual, module-based update mechanism on top of the existing
Inno Setup + PyInstaller + nssm installer, so the developer can send a small
`.hubpkg` file that safely overwrites or modifies an installed Hub.

---

## 1. Problem & goals

The Hub ships today as a one-click Inno installer that bundles a PyInstaller
`access-hub.exe`, registers a Windows service via nssm, and preserves customer
data under `%ProgramData%`. Re-running the full installer already works as a
crude updater (it stops the service, overwrites Program Files, restarts).

The developer wants a **lighter, module-based path**: after the Hub is
installed, ship a small package that overwrites or modifies just the parts that
changed — front-end content, backend logic, config/migrations, or bundled
binaries — without rebuilding and re-sending the whole installer each time.

**Goals**

1. A single, versioned module format (`.hubpkg`) that can carry **any subset**
   of components.
2. **Manual delivery**: developer sends the file; someone on-site double-clicks
   it (or runs one command). No internet, no server, no auto-update.
3. **Never brick the Hub**: apply is atomic with an automatic
   snapshot + rollback on any failure or failed post-update health check.
4. Reuse the existing service/install machinery; keep the full installer for
   fresh installs and large version jumps.

**Non-goals (v1)**

- Auto-download / server-hosted updates. (Deferred; the module format is
  designed to allow it later.)
- Dashboard-upload apply. (Deferred; same reason.)
- Auto-running the legacy `access-hub/migrations/*.py` scripts (see §7).
- Cross-customer configuration templating.

---

## 2. Key constraints discovered in the codebase

These shaped the design and must be respected by the implementation:

- **The exe is frozen.** Backend Python (`access-hub/*.py`) is compiled into
  `access-hub.exe` via PyInstaller directory-form bundle (`deploy/installer/hub.spec`).
  It **cannot be patched file-by-file** — any backend change ships a whole new
  `access-hub.exe` (tens of MB).
- **Only loose on-disk files can be patched cheaply.** For a component to be
  updatable without shipping a new exe, the app must read it from a known
  on-disk location, not from inside the frozen bundle.
- **Webroot is currently not bundled.** `access-hub/main.py` resolves the PWA
  from `WEBROOT_DIR` env or `deploy/webroot` relative to source
  (`main.py:193-196`), but `hub.spec` does **not** include `deploy/webroot`. The
  installed frozen Hub therefore has no PWA to serve unless `WEBROOT_DIR` points
  at a loose folder. **The installer must install `webroot\` as a loose folder
  and set `WEBROOT_DIR`.** This both closes a current gap and makes front-end
  modules tiny.
- **Templates/static/JSON are frozen** (`hub.spec` `datas`, resolved in
  `main.py` via `Path(__file__).parent/…`). To let config/content modules skip
  the exe, the app needs a loose **resource overlay** it prefers over the frozen
  defaults (see §5).
- **The updater must be a separate executable** from `access-hub.exe`, or it
  cannot overwrite the Hub exe (a running/locked process cannot replace its own
  image). `hub-update.exe` is its own PyInstaller target.
- **Legacy migrations are not a framework.** `access-hub/migrations/*.py` are
  one-off, hand-run data-fix scripts with dev-relative hardcoded paths and
  `--apply` flags; several are already applied. They are unsafe to auto-run in a
  frozen customer install and are excluded from the module migration runner.

---

## 3. Installed layout (delta from today)

```
C:\Program Files\Chicago BiFold Hub\
├── access-hub.exe          # frozen: launcher + backend + deps (unchanged role)
├── hub-first-run.exe       # unchanged
├── hub-update.exe          # NEW — the module applier (own PyInstaller target)
├── nssm.exe                # unchanged
├── VERSION                 # NEW — installed version string, e.g. "1.0.0\n"
├── _internal\              # unchanged (frozen deps)
├── webroot\                # NEW — installed LOOSE; WEBROOT_DIR points here
└── resources\              # NEW — loose overlay for templates/static/JSON
                            #        app prefers these over frozen defaults
C:\ProgramData\Chicago BiFold Hub\
├── hub.env, *.db, logs\    # unchanged, preserved across updates
└── updates\
    ├── backups\<version>\  # NEW — pre-update snapshot for rollback
    ├── applied.json        # NEW — migration ledger + last-applied version
    └── history.log         # NEW — append-only record of every apply attempt
```

- `webroot\` and `resources\` live under Program Files (read-only to the
  service, written only by the elevated updater). `WEBROOT_DIR` and a new
  `HUB_RESOURCES_DIR` env are set by the installer (in `hub.env` and/or the
  service environment) to point at them.
- `updates\` lives under ProgramData so the updater (and IT) can read/write it
  without Program Files ACL friction, and so it survives a full reinstall.

---

## 4. Module format (`.hubpkg`)

A `.hubpkg` is a ZIP archive (extension associated so double-click launches
`hub-update.exe`). Layout:

```
manifest.json
payload/
  webroot/…            # present only if this module carries a webroot component
  resources/…
  access-hub.exe
  migrations/…
  vendor/<file>
```

`manifest.json`:

```json
{
  "schema": 1,
  "product": "chicago-bifold-hub",
  "version": "1.1.0",
  "min_version": "1.0.0",
  "description": "Requisition rounding fix + new alias table",
  "created": "2026-09-19T12:00:00Z",
  "components": [
    { "type": "webroot",    "action": "replace-tree", "sha256": "…" },
    { "type": "resources",  "action": "merge-tree",   "sha256": "…" },
    { "type": "exe",        "action": "replace-file",  "target": "access-hub.exe", "sha256": "…" },
    { "type": "migrations", "action": "run",           "sha256": "…" },
    { "type": "vendor",     "action": "replace-file",  "target": "nssm.exe", "sha256": "…" }
  ]
}
```

**Component types & actions**

| type         | action        | effect |
|--------------|---------------|--------|
| `webroot`    | `replace-tree`| Replace `webroot\` wholesale from `payload/webroot/`. |
| `resources`  | `merge-tree`  | Overlay files from `payload/resources/` onto `resources\` (add/replace; never delete). |
| `exe`        | `replace-file`| Replace the named `target` exe in Program Files. |
| `vendor`     | `replace-file`| Replace a named bundled binary (e.g. `nssm.exe`). |
| `migrations` | `run`         | Run forward-only migrations from `payload/migrations/` (see §7). |

A module carries **any subset**. Front-end fix → `webroot` only (KBs). Backend
fix → `exe` (tens of MB). The format and the applier are identical either way.

**Validation rules** (all checked before anything on disk is touched):

- `product` must equal `chicago-bifold-hub`.
- `min_version ≤ installed_version ≤ version` (semantic version compare).
  Reject downgrades and modules whose floor the install has not reached.
- Every component's `sha256` must match its extracted payload.
- `schema` must be understood by this `hub-update.exe`.

Hash verification is integrity, not authenticity. Code signing of the module
(Authenticode on `hub-update.exe` and/or a signature file in the package) is
noted as a follow-up; v1 relies on the trusted delivery channel plus per-
component hashes.

---

## 5. Resource overlay (app-side change)

To let `resources` and `webroot` modules take effect without a new exe, the app
resolves those assets from loose directories first, falling back to the frozen
bundle:

- **Webroot:** already env-driven (`WEBROOT_DIR`); the installer sets it to the
  loose `webroot\`. No code change beyond ensuring the installer sets it.
- **Templates / static / JSON:** introduce `HUB_RESOURCES_DIR`. In
  `access-hub/main.py` (and any other module that loads `templates/`,
  `static/`, or the JSON manifests), resolve each path as:
  `HUB_RESOURCES_DIR/<name>` if it exists, else the current frozen
  `Path(__file__).parent/<name>`. Wrap this in one small helper
  (`_resource_path(name)`) so the fallback logic lives in one place.

The overlay is **additive**: a fresh install ships no `resources\` (everything
comes from the frozen bundle); a module populates it as needed.

---

## 6. Apply sequence (`hub-update.exe <module.hubpkg>`, elevated)

`hub-update.exe` requires admin (manifest/UAC). Steps:

1. **Extract & verify** — unzip to a temp dir; validate manifest and all
   component hashes (§4). Any failure → abort, nothing on disk touched, clear
   error message, exit non-zero.
2. **Snapshot** — copy the current mutable install surface (`access-hub.exe`,
   `webroot\`, `resources\`, any `vendor` targets, `VERSION`) into
   `ProgramData\updates\backups\<current-version>\`. Fail the whole update if
   the snapshot cannot be written (never proceed without a rollback point).
3. **Stop service** — `nssm stop ChicagoAccessHub`, with the same `sc stop`
   belt-and-braces `InitializeSetup` already uses, then wait for the process to
   release file locks.
4. **Apply components** — in a fixed order: `vendor`, `resources`, `webroot`,
   `exe`, then stage `migrations`. Each action writes into Program Files.
5. **Migrate** — run pending forward-only migrations (§7) against the
   ProgramData databases; record each in `applied.json`.
6. **Restart & health-check** — `nssm start`, then poll
   `http://localhost:8000/health` for up to N seconds (config, default ~30s).
7. **Finalize / rollback:**
   - **Success:** write new `VERSION`, append a success line to `history.log`,
     prune `backups\` to the last 2.
   - **Any failure or failed health-check:** restore the snapshot over Program
     Files, restart the service on the old exe, append a failure line to
     `history.log`, and show the customer: *"Update could not be applied and was
     rolled back. The Hub is running the previous version (X.Y.Z)."* Exit
     non-zero.

Migrations are the one step that can carry irreversible data changes; they are
therefore forward-only and idempotent (§7), and the pre-update snapshot covers
program files but not the customer databases. Backups of the databases before
schema migrations are a documented follow-up if the risk warrants it; v1 keeps
migrations small, idempotent, and gated behind the manifest.

---

## 7. Migration runner (new, forward-only)

Independent of the legacy `access-hub/migrations/` scripts, which stay manual
dev tools and are **not** auto-run.

- Module migrations live in `payload/migrations/` as ordered files
  (`NNN_description.sql` or a small Python module exposing `apply(conn)`), named
  with a zero-padded ordinal.
- A ledger `ProgramData\updates\applied.json` records applied migration ids.
  The runner applies only ids not already present, in ascending order, each in
  its own transaction, and appends to the ledger on success.
- Migrations must be **idempotent and forward-only** — no `down`. A failing
  migration aborts the update and triggers rollback (§6.7); already-committed
  earlier migrations in the same run stay applied and recorded (they are
  idempotent, so a re-attempt is safe).
- The runner resolves DB paths from the same env the launcher exports
  (`HUB_QUEUE_DB`, `MIRROR_DB_PATH`, `TIMESHEET_DB_PATH`) — never hardcoded
  dev-relative paths.

---

## 8. Build / packaging (developer workflow)

A new `deploy/installer/pack-module.ps1` (sibling to `build.ps1`):

```
.\deploy\installer\pack-module.ps1 -Version 1.1.0 -MinVersion 1.0.0 -Include webroot,exe
```

- For each requested component, gather its files (build the exe via the existing
  PyInstaller step when `exe` is included; copy `deploy/webroot` for `webroot`;
  etc.), compute SHA-256, and assemble `payload/`.
- Write `manifest.json`, zip to `dist\modules\AccessHub-Update-<version>.hubpkg`.
- Print the output path and size, mirroring `build.ps1`'s ergonomics.

`build.ps1` (the full installer) additionally:

- Bundles/installs `webroot\` and `hub-update.exe`, writes `VERSION`, sets
  `WEBROOT_DIR` and `HUB_RESOURCES_DIR`, and associates `.hubpkg` with
  `hub-update.exe` (Inno `[Registry]`).
- `hub.spec` gains a second/third EXE target for `hub-update.exe` (or a separate
  spec), analogous to the existing `hub-first-run` target.

---

## 9. Components & responsibilities

| Unit | Purpose | Depends on |
|------|---------|-----------|
| `hubpkg` manifest schema | Declares version gates + components + hashes | — |
| `hub_update/verify.py`   | Extract, validate manifest, check hashes/versions | manifest schema |
| `hub_update/snapshot.py` | Backup + restore of the install surface | install layout |
| `hub_update/apply.py`    | Component actions (tree/file replace, merge) | payload layout |
| `hub_update/migrate.py`  | Forward-only migration runner + ledger | DB env vars |
| `hub_update/service.py`  | Stop/start service, health-check | nssm, `/health` |
| `hub_update/__main__.py` | Orchestrates the §6 sequence, UAC, messaging | all of the above |
| `resource overlay helper`| `_resource_path()` in the app | `HUB_RESOURCES_DIR` |
| `pack-module.ps1`        | Build a `.hubpkg` from selected components | build tools |
| Installer changes        | Loose webroot/resources, VERSION, updater, assoc | Inno, hub.spec |

Each `hub_update/*` unit is a plain Python module, unit-testable against a
temp fake-install, with no global state.

---

## 10. Testing

- **Unit (pytest, matches existing suite):**
  - manifest parse + validation; version-gate accept/reject; hash mismatch
    rejection.
  - snapshot → restore round-trip against a temp fake-install.
  - each apply action (replace-tree, merge-tree, replace-file) against a temp
    tree.
  - migration runner: applies only unapplied ids, records ledger, idempotent
    re-run is a no-op, failing migration aborts.
  - orchestrator rollback: inject a failure at each step, assert the fake-install
    is byte-identical to its pre-update snapshot.
- **Manual E2E (documented in RUNBOOK):**
  1. Install 1.0.0 (full installer).
  2. Apply a `webroot`-only module → confirm PWA changes, version bumps.
  3. Apply an `exe` module → confirm backend change live, service healthy.
  4. Apply a deliberately corrupt/failing module → confirm auto-rollback leaves
     the Hub healthy on the previous version.

---

## 11. Risks & follow-ups

- **No authenticity check in v1.** Hashes prove integrity, not origin. Follow-up:
  Authenticode-sign `hub-update.exe` and/or add a signed manifest.
- **DB not snapshotted before migrations.** Mitigated by forward-only,
  idempotent migrations. Follow-up: optional pre-migration DB copy for schema
  changes.
- **Health check is a liveness proxy.** `/health` returning 200 does not prove
  the specific change works; the E2E step covers functional confirmation.
- **Resource overlay touches app code.** Kept to one helper to minimize blast
  radius; covered by the existing app test suite.
