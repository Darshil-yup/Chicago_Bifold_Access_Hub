from __future__ import annotations
import shutil
from dataclasses import dataclass
from pathlib import Path
from hub_update.paths import InstallLayout


@dataclass
class Snapshot:
    layout: InstallLayout
    backup_dir: Path
    saved: list[str]  # basenames captured

    @classmethod
    def create(cls, layout: InstallLayout, version: str, targets: list[Path]) -> "Snapshot":
        backup_dir = layout.backups_dir / version
        if backup_dir.exists():
            shutil.rmtree(backup_dir)
        backup_dir.mkdir(parents=True)  # raises if data_root unwritable -> caller aborts
        saved: list[str] = []
        items = list(targets)
        if layout.version_file.exists():
            items.append(layout.version_file)
        for src in items:
            if not src.exists():
                continue
            dst = backup_dir / src.name
            if src.is_dir():
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
            saved.append(src.name)
        return cls(layout, backup_dir, saved)

    def restore(self) -> None:
        for name in self.saved:
            src = self.backup_dir / name
            dst = self.layout.install_root / name
            if src.is_dir():
                if dst.exists():
                    shutil.rmtree(dst)
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
