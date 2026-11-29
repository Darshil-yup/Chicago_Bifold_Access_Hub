from __future__ import annotations
import os
from dataclasses import dataclass
from pathlib import Path

_APP_NAME = "Chicago BiFold Access Hub"


@dataclass(frozen=True)
class InstallLayout:
    install_root: Path
    data_root: Path

    @classmethod
    def default(cls) -> "InstallLayout":
        import sys
        # 1. If running from an installed hub-update.exe, self-locate
        try:
            exe_dir = Path(sys.executable).parent
            if (exe_dir / "access-hub.exe").exists() or (exe_dir / "VERSION").exists():
                pf_root = exe_dir
            else:
                pf_root = None
        except Exception:
            pf_root = None

        if pf_root is None:
            pf = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
            for name in (_APP_NAME, "Chicago BiFold Hub"):
                candidate = pf / name
                if candidate.exists():
                    pf_root = candidate
                    break
            if pf_root is None:
                pf_root = pf / _APP_NAME

        pd = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
        pd_root = None
        for name in (_APP_NAME, "Chicago BiFold Hub"):
            candidate = pd / name
            if candidate.exists():
                pd_root = candidate
                break
        if pd_root is None:
            pd_root = pd / _APP_NAME

        return cls(pf_root, pd_root)

    @property
    def exe_path(self) -> Path: return self.install_root / "access-hub.exe"
    @property
    def updater_path(self) -> Path: return self.install_root / "hub-update.exe"
    @property
    def webroot(self) -> Path: return self.install_root / "webroot"
    @property
    def resources(self) -> Path: return self.install_root / "resources"
    @property
    def version_file(self) -> Path: return self.install_root / "VERSION"
    def vendor(self, name: str) -> Path: return self.install_root / name
    @property
    def updates_dir(self) -> Path: return self.data_root / "updates"
    @property
    def backups_dir(self) -> Path: return self.updates_dir / "backups"
    @property
    def ledger_path(self) -> Path: return self.updates_dir / "applied.json"
    @property
    def history_log(self) -> Path: return self.updates_dir / "history.log"
