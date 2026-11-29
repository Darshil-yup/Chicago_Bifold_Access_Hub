# ADR-0007: Ship as a one-click installer that runs the Hub as a Windows service

| | |
|---|---|
| **Status** | Accepted |
| **Date** | 2026-09-06 (PowerShell path, `1b97aae`) → 2026-09-19/20 (packaged installer) |
| **Supersedes** | `deploy/install.ps1` as the primary client path (kept for development) |

## Context

The first client install ran PowerShell scripts that expected a prepared machine: 64-bit Python, the Access ODBC
driver, NSSM, and a person who could read a terminal. It worked, but only with the developer present, and the real
installs surfaced failures that a script could not prevent.

## Decision

A single `AccessHub-Setup-<version>.exe` (Inno Setup) that installs a PyInstaller-frozen Hub, NSSM, a first-run
wizard and an updater. The Hub runs as the Windows service `ChicagoAccessHub`.

| Concern | Decision | Why — the failure it came from |
|---|---|---|
| Python | Bundled by PyInstaller | The client should not install or manage Python. |
| Access driver | Bundled ACE redistributable, installed **silently and only if no Access ODBC driver is already registered**; `build.ps1 -RequireDriver` fails a build that lacks it | A real 2-hour client failure: the engine was installed twice (bundled + a manual one we asked for) and **ACE corrupts itself when installed over an existing copy**. |
| Pre-flight | A "System readiness check" page: 64-bit Windows, Windows 10+, administrator rights, Access driver, existing service; **Setup will not advance on a `[FAIL]`** | Environment problems should appear on screen, not mid-install in front of a client. |
| Network-share database | Wizard converts mapped drives to UNC (`WNetGetConnectionW`); optional share login applied with `nssm set … ObjectName`; local lettered drives (`GetDriveType`) are kept as-is | A service cannot see mapped drive letters, and `LocalSystem` reaches shares as the computer account, which most file servers do not grant. A first cut forced a UNC on a *local* `Z:` and saved `\\` as the DB path. |
| Data location | `C:\ProgramData\Chicago BiFold Access Hub\`, passed to the service by the **`HUB_DATA_DIR` environment value**, not a CLI argument; survives uninstall | A path with spaces passed as a quoted `--config-dir` did not survive Inno → NSSM → argparse; the service looped in PAUSED. |
| Stale registrations | `InitializeSetup` stops and deletes any existing `ChicagoAccessHub` service first | `nssm install` cannot replace an existing service, so a leftover registration silently blocked ours. |
| Worker URL | The wizard detects the PC's real LAN IPv4 (default-route trick; ignores VirtualBox host-only adapters), pins it as `PUBLIC_APP_URL`, rejects `localhost`; editable later on the dashboard | The onboarding QR encoded the `Host` header — `localhost` when opened on the Hub PC — so phones could not reach it. |
| Verification | After start, `hub-first-run.exe --verify` polls the **service's own** `/health` and shows a dialog only on failure | Checking as the installing user hides a service-identity or share-permission problem until later. |
| Seed data | A fresh install copies a bundled `timesheet.db` only if the target is missing or has zero employees | Otherwise the Timesheet page shows an empty roster. |
| Database upgrade | Offered by the wizard; `hub-db-upgrade.exe` previews, backs up, applies, verifies, rolls back | The Hub needs additive changes to the client's `.accdb`. |

## Consequences

**Positive** — no terminal on the client PC; each past failure is now a named check; repeatable builds (`build.ps1 -Version x.y.z -RequireDriver`).

**Negative / accepted**
- Build requires Inno Setup 6, the ACE redistributable placed by hand (Microsoft has no stable direct link), and PyInstaller on a 64-bit Windows machine.
- The ACE driver refuses to install beside opposite-bitness Microsoft Office; the design assumes a dedicated Hub PC.
- The installer's firewall rule uses `profile=any`; the PowerShell path used Domain/Private only ([Security](../../security/SECURITY.md#7-known-gaps-and-accepted-risks)).
- The `.iss` default `HubVersion` is `1.0.0`; releases rely on `build.ps1 -Version` overriding it, and FastAPI's reported `version` is also hard-coded `1.0.0` ([Roadmap](../../ROADMAP.md)).

## Alternatives considered

Keep the PowerShell scripts (needs Python/NSSM/driver pre-installed and a terminal) · MSI/WiX (more tooling for no client-visible gain) · Docker (not appropriate for a Windows ODBC/ACE dependency on a shop PC).

## Evidence

`deploy/installer/AccessHub.iss`, `build.ps1`, `launcher.py`, `first_run.py`, `hub.spec`, `db_upgrade_cli.py`;
commits `198e26c`, `cf7ce3e`, `3c3de53`, `2d9fd32`, `eac568d`, `6956850`, `2966b60`, `6151e8b`, `e0b4e01`;
`deploy/installer/test_db_upgrade_cli.py`.
