# ADR-0008: Deliver changes as `.hubpkg` modules with snapshot and automatic rollback

| | |
|---|---|
| **Status** | Accepted |
| **Date** | 2026-09-19 — full design: [`2026-09-19-dynamic-update-modules-design.md`](../../superpowers/specs/2026-09-19-dynamic-update-modules-design.md) |
| **Relates to** | [ADR-0007](0007-packaged-windows-service-installer.md) |

## Context

Re-running the full installer works as a crude updater, but it means rebuilding and re-sending tens of megabytes
for a one-line change, and every fix is a site visit. It is also **not a safe upgrade path**: the first-run wizard rewrites
`hub.env` from scratch and recreates the service, so re-running Setup over a live install loses its configuration
(email settings survive, since they live in the queue database). The Hub's backend is frozen into `access-hub.exe`, so it
cannot be patched file by file.

## Decision

A small, versioned `.hubpkg` file carries any subset of components; someone on site double-clicks it (or runs
`hub-update.exe <file>` elevated).

- **What can ship:** front-end (`webroot`), `resources` (templates/static, overlaid via `HUB_RESOURCES_DIR`), `migrations`, or a whole new `access-hub.exe`.
- **Verify first:** manifest validation; **SHA-256 of every file** must match; refuses a downgrade; refuses to apply below the package's `min_version`.
- **Apply atomically:** snapshot the current install → stop the service → apply → run migrations (forward-only, with a ledger) → restart → health-check. **Any failure rolls back** to the snapshot and the Hub keeps running.
- **Audit trail:** every attempt is appended to `%ProgramData%\Chicago BiFold Access Hub\updates\history.log`.
- **Overlay is wholesale:** a `resources`/`webroot` module must contain the *complete* subtree it replaces, because the Hub resolves those directories from the overlay as a unit rather than merging per file.
- **Manual delivery only** in v1 — no auto-download, no upload-through-dashboard.

## Consequences

**Positive** — small packages for UI and content; a bad update cannot brick the Hub; offline-capable; a defined, tested rollback.

**Negative / accepted**
- A backend logic change still ships a full `access-hub.exe`.
- A partial overlay (one changed template) silently drops the others — the packer must include the whole directory.
- **Integrity, not authenticity.** The per-file SHA-256 values live in the manifest inside the same package, so they detect corruption and truncation but not a deliberately altered package. There is no code signature; trust rests on how the file reaches the site and on the elevated prompt.
- Rolling back after a migration that already changed the Access database does not un-migrate Access; migrations must therefore be additive and idempotent (the numbered scripts are).
- The updater (38 unit tests) is covered more thoroughly than the end-to-end path on a real client PC.

## Alternatives considered

Always run the full installer (heavy, no rollback) · auto-update from a server (needs hosting, internet and a trust model the client does not have; deferred, though the format allows it) · patch the frozen exe in place (not possible with PyInstaller).

## Evidence

`deploy/installer/hub_update/` (`manifest.py`, `verify.py`, `snapshot.py`, `apply.py`, `migrate.py`, `orchestrator.py`, `service.py`),
`pack-module.ps1`, `main._resource_path`; the module's own tests (`test_manifest.py` … `test_orchestrator.py`).
