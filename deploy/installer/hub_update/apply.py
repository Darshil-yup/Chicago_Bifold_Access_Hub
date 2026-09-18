from __future__ import annotations
import shutil
from pathlib import Path
from hub_update.manifest import Component
from hub_update.paths import InstallLayout
from hub_update.verify import _payload_path as payload_path


def replace_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)


def merge_tree(src: Path, dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for f in src.rglob("*"):
        rel = f.relative_to(src)
        target = dst / rel
        if f.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, target)


def replace_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def apply_component(pkg_dir: Path, component: Component, layout: InstallLayout) -> None:
    src = payload_path(pkg_dir, component)
    if component.type == "webroot":
        replace_tree(src, layout.webroot)
    elif component.type == "resources":
        merge_tree(src, layout.resources)
    elif component.type == "exe":
        replace_file(src, layout.install_root / component.target)  # type: ignore[operator]
    elif component.type == "vendor":
        replace_file(src, layout.vendor(component.target))  # type: ignore[arg-type]
    elif component.type == "migrations":
        return  # handled by the migration runner
    else:  # pragma: no cover - manifest validation prevents this
        raise ValueError(f"unhandled component type {component.type!r}")
