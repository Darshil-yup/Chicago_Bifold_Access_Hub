from __future__ import annotations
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
        wait_healthy=_service.wait_healthy, run_migrations=_run_migrations)


def _db_paths(layout: InstallLayout) -> dict[str, str]:
    """Resolve the Hub's SQLite DB paths from the install's data root.

    hub-update.exe is standalone and bundles no app code, so we derive these
    from the known ProgramData layout rather than importing the app's config.
    """
    d = layout.data_root
    return {
        "queue": str(d / "pending_transactions.db"),
        "timesheet": str(d / "timesheet.db"),
        "mirror": str(d / "mirror.db"),
    }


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
                 health_timeout: float = 30.0, hooks=None) -> UpdateResult:
    hooks = hooks or _default_hooks()
    installed = read_installed(layout.version_file)
    nssm = layout.vendor("nssm.exe")

    with tempfile.TemporaryDirectory() as td:
        pkg_dir = Path(td)
        # 1. extract + verify — nothing on disk is touched on failure
        try:
            manifest = extract_package(package_path, pkg_dir)
            verify_package(pkg_dir, manifest, installed)
        except (VerifyError, Exception) as exc:
            _log(layout, f"REJECTED {package_path.name}: {exc}")
            return UpdateResult(False, installed, installed, f"Update rejected: {exc}")

        # 2. snapshot — abort if we cannot get a rollback point
        try:
            snap = Snapshot.create(layout, installed, _snapshot_targets(manifest, layout))
        except OSError as exc:
            _log(layout, f"ABORT no-snapshot {package_path.name}: {exc}")
            return UpdateResult(False, installed, installed,
                                f"Could not create backup, update aborted: {exc}")

        applied: list[str] = []
        try:
            # 3. stop service
            hooks.stop(nssm, service_name)
            # 4. apply components in fixed order
            order = {"vendor": 0, "resources": 1, "webroot": 2, "exe": 3, "migrations": 4}
            for c in sorted(manifest.components, key=lambda c: order[c.type]):
                apply_component(pkg_dir, c, layout)
            # 5. migrations
            if any(c.type == "migrations" for c in manifest.components):
                ledger = Ledger.load(layout.ledger_path)
                applied = hooks.run_migrations(pkg_dir / "payload" / "migrations",
                                               ledger, _db_paths(layout))
            # 6. restart + health
            hooks.start(nssm, service_name)
            if not hooks.wait_healthy(health_url, health_timeout):
                raise RuntimeError("Hub did not report healthy after update")
        except Exception as exc:
            snap.restore()
            hooks.start(nssm, service_name)
            _log(layout, f"ROLLBACK {manifest.version}: {exc}")
            return UpdateResult(False, installed, installed,
                                f"Update failed and was rolled back to {installed}: {exc}",
                                rolled_back=True)

        # 7. finalize
        write_installed(layout.version_file, manifest.version)
        _log(layout, f"OK {installed} -> {manifest.version} migrations={applied}")
        return UpdateResult(True, installed, manifest.version,
                            f"Updated {installed} -> {manifest.version}", applied)
