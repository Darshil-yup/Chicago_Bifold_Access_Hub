from __future__ import annotations
import os
from dataclasses import dataclass
from pathlib import Path

_APP_NAME = "Chicago BiFold Hub"


@dataclass(frozen=True)
class InstallLayout:
    install_root: Path
    data_root: Path

    @classmethod
    def default(cls) -> "InstallLayout":
        pf = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
        pd = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
        return cls(pf / _APP_NAME, pd / _APP_NAME)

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
