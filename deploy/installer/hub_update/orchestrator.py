from __future__ import annotations
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from hub_update import service as _service
from hub_update.apply import apply_component
from hub_update.migrate import Ledger, run_migrations as _run_migrations
from hub_update.manifest import Manifest
from hub_update.paths import InstallLayout
from hub_update.snapshot import Snapshot
from hub_update.verify import extract_package, verify_package, VerifyError
from hub_update.version import read_installed, write_installed


@dataclass
class UpdateResult:
    ok: bool
    from_version: str
    to_version: str
    message: str
    applied_migrations: list[str] = field(default_factory=list)
    rolled_back: bool = False


def _default_hooks():
    from types import SimpleNamespace
    return SimpleNamespace(
        stop=_service.stop, start=_service.start,
        wait_healthy=_service.wait_healthy, wait_stopped=_service.wait_stopped,
        run_migrations=_run_migrations)


def _parse_env_file(path: Path) -> dict[str, str]:
    """Minimal KEY=VALUE parser for hub.env — no app-config import."""
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        out[key] = value
    return out


def _db_paths(layout: InstallLayout) -> dict[str, str]:
    """Resolve the Hub's SQLite DB paths from the install's data root.

    hub-update.exe is standalone and bundles no app code, so we derive these
    from the known ProgramData layout rather than importing the app's config,
    honoring overrides in hub.env when present.
    """
    d = layout.data_root
    env = _parse_env_file(d / "hub.env")
    return {
        "queue": env.get("DB_PATH") or str(d / "pending_transactions.db"),
        "timesheet": env.get("TIMESHEET_DB_PATH") or str(d / "timesheet.db"),
        "mirror": env.get("MIRROR_DB_URL") or str(d / "mirror.db"),
    }


def _prune_backups(layout: InstallLayout, keep: int = 2) -> None:
    """Keep only the `keep` most-recently-modified version subdirs under backups_dir."""
    backups_dir = layout.backups_dir
    if not backups_dir.exists():
        return
    dirs = [p for p in backups_dir.iterdir() if p.is_dir()]
    dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for stale in dirs[keep:]:
        shutil.rmtree(stale, ignore_errors=True)


def _snapshot_targets(manifest: Manifest, layout: InstallLayout) -> list[Path]:
    out: list[Path] = []
    for c in manifest.components:
        if c.type == "webroot": out.append(layout.webroot)
        elif c.type == "resources": out.append(layout.resources)
        elif c.type == "exe": out.append(layout.install_root / c.target)  # type: ignore[operator]
        elif c.type == "vendor": out.append(layout.vendor(c.target))  # type: ignore[arg-type]
    return out


def _log(layout: InstallLayout, line: str) -> None:
    try:
        layout.history_log.parent.mkdir(parents=True, exist_ok=True)
        with layout.history_log.open("a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {line}\n")
    except OSError:
        pass


def apply_module(package_path: Path, layout: InstallLayout,
                 service_name: str = "ChicagoAccessHub",
                 health_url: str = "http://localhost:8000/health",
                 health_timeout: float = 30.0, hooks=None, progress=None, before_start=None) -> UpdateResult:
    """before_start: optional function run while the Hub is stopped, after the files and migrations and before the restart (the Manager upgrades
    the Access database there). It returns a note for the window; if it raises, the update is rolled back."""
    hooks = hooks or _default_hooks()

    def emit(step: str, state: str, detail: str = "") -> None:
        if progress is not None:
            try:
                progress(step, state, detail)
            except Exception:  # a broken display must never break an update
                pass

    installed = read_installed(layout.version_file)
    nssm = layout.vendor("nssm.exe")

    with tempfile.TemporaryDirectory() as td:
        pkg_dir = Path(td)
        # 1. extract + verify — nothing on disk is touched on failure
        emit("verify", "running")
        try:
            manifest = extract_package(package_path, pkg_dir)
            verify_package(pkg_dir, manifest, installed)
        except Exception as exc:
            _log(layout, f"REJECTED {package_path.name}: {exc}")
            emit("verify", "error", str(exc))
            return UpdateResult(False, installed, installed, f"Update rejected: {exc}")
        emit("verify", "ok")

        # 2. snapshot — abort if we cannot get a rollback point
        emit("backup", "running")
        try:
            snap = Snapshot.create(layout, installed, _snapshot_targets(manifest, layout))
        except OSError as exc:
            _log(layout, f"ABORT no-snapshot {package_path.name}: {exc}")
            emit("backup", "error", str(exc))
            return UpdateResult(False, installed, installed,
                                f"Could not create backup, update aborted: {exc}")
        emit("backup", "ok")

        applied: list[str] = []
        ledger = Ledger.load(layout.ledger_path)
        try:
            # 3. stop service and wait for it to release file locks (spec §6.3)
            emit("stop", "running")
            hooks.stop(nssm, service_name)
            hooks.wait_stopped(nssm, service_name)
            emit("stop", "ok")
            # 4. apply components in fixed order
            emit("apply", "running")
            order = {"vendor": 0, "resources": 1, "webroot": 2, "exe": 3, "migrations": 4}
            for c in sorted(manifest.components, key=lambda c: order[c.type]):
                apply_component(pkg_dir, c, layout)
            emit("apply", "ok")
            # 5. migrations
            if any(c.type == "migrations" for c in manifest.components):
                emit("migrate", "running")
                applied = hooks.run_migrations(pkg_dir / "payload" / "migrations",
                                               ledger, _db_paths(layout))
                emit("migrate", "ok")
            if before_start is not None:
                emit("database", "running")
                try:
                    note = before_start()
                except Exception as exc:
                    emit("database", "error", str(exc))
                    raise
                emit("database", "ok", note or "")
            # 6. restart + health
            emit("start", "running")
            hooks.start(nssm, service_name)
            emit("start", "ok")
            emit("health", "running")
            if not hooks.wait_healthy(health_url, health_timeout):
                emit("health", "error", "The Hub did not report healthy after the update")
                raise RuntimeError("Hub did not report healthy after update")
            emit("health", "ok")
        except Exception as exc:
            emit("rollback", "running", str(exc))
            # I-2: restore-and-restart must never let an exception escape apply_module.
            #
            # The new version has usually just been started and failed its health check, so
            # it is RUNNING: Windows will not let us overwrite a running exe, and a restore
            # attempted in that state fails silently-ish and leaves the new files in place.
            # Stop it first, and only report "rolled back" if the restore really succeeded.
            restored = False
            try:
                try:
                    hooks.stop(nssm, service_name)
                    hooks.wait_stopped(nssm, service_name)
                except Exception as stop_exc:  # still try the restore; it may work
                    _log(layout, f"ROLLBACK stop failed: {stop_exc}")
                snap.restore()
                restored = True
                emit("rollback", "ok")
                hooks.start(nssm, service_name)
                _log(layout, f"ROLLBACK {manifest.version}: {exc}")
            except Exception as restore_exc:
                emit("rollback", "error", str(restore_exc))
                _log(layout, f"ROLLBACK-FAILED {manifest.version}: {exc} "
                             f"(restore also failed: {restore_exc})")
                if not restored:
                    try:
                        hooks.start(nssm, service_name)
                    except Exception:
                        pass
            if restored:
                return UpdateResult(False, installed, installed,
                                    f"Update failed and was rolled back to {installed}: {exc}",
                                    rolled_back=True)
            return UpdateResult(False, installed, installed,
                                f"Update failed AND the automatic rollback failed. The previous "
                                f"version's files are saved in {snap.backup_dir}; restore them "
                                f"by hand before using the Hub. Cause: {exc}",
                                rolled_back=False)

        # 7. finalize
        write_installed(layout.version_file, manifest.version)
        ledger.set_version(manifest.version)
        _prune_backups(layout)
        _log(layout, f"OK {installed} -> {manifest.version} migrations={applied}")
        emit("done", "ok")
        return UpdateResult(True, installed, manifest.version,
                            f"Updated {installed} -> {manifest.version}", applied)
