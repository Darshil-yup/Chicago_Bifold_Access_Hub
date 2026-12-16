"""Update screen: find the package, describe it, copy it somewhere an administrator can read, and run the engine with progress events."""
from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from hub_update.version import compare


@dataclass
class PackageInfo:
    path: Path
    version: str
    min_version: str
    description: str
    checksum_ok: Optional[bool]          # None = there is no .sha256 file to check against


def find_package(folder: Path) -> Optional[Path]:
    """The .hubpkg with the highest version in its manifest; files that cannot be read are ignored."""
    best: Optional[Path] = None
    best_version = ""
    for pkg in sorted(folder.glob("*.hubpkg")):
        try:
            version = read_package_info(pkg).version
            compare(version, "0.0.0")
        except (ValueError, OSError):
            continue
        if best is None or compare(version, best_version) >= 0:
            best, best_version = pkg, version
    return best


def _sha_file(pkg: Path) -> Path:
    return pkg.with_suffix(".sha256")


def _checksum_ok(pkg: Path) -> Optional[bool]:
    sf = _sha_file(pkg)
    if not sf.is_file():
        return None
    tokens = sf.read_text(encoding="utf-8-sig", errors="replace").split()
    want = tokens[0].lower() if tokens else ""
    return hashlib.sha256(pkg.read_bytes()).hexdigest() == want


def read_package_info(pkg: Path) -> PackageInfo:
    try:
        with zipfile.ZipFile(pkg) as z:
            m = json.loads(z.read("manifest.json").decode("utf-8-sig"))
        if not isinstance(m, dict):
            raise ValueError("manifest.json is not a manifest")
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as e:
        why = "it has no manifest.json" if isinstance(e, KeyError) else str(e) or e.__class__.__name__
        raise ValueError(f"This update file is not valid: {why}.") from e
    return PackageInfo(pkg, str(m.get("version", "")), str(m.get("min_version", "0.0.0")), str(m.get("description", "")), _checksum_ok(pkg))


def check_can_update(info: PackageInfo, installed: str) -> Optional[str]:
    """A plain sentence saying why this package cannot be applied, or None."""
    if info.checksum_ok is False:
        return "The update file is damaged (its checksum does not match). Copy it again from the original."
    if compare(installed, info.min_version) < 0:
        return f"This update needs version {info.min_version} or newer first; this PC has {installed}."
    if compare(info.version, installed) < 0:
        return f"This update ({info.version}) is older than the installed version ({installed})."
    return None


def stage_package(pkg: Path, dest_dir: Path) -> Path:
    """Copy the package (and its checksum file) to a local folder and verify the copy."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / pkg.name
    shutil.copy2(pkg, out)
    if _sha_file(pkg).is_file():
        shutil.copy2(_sha_file(pkg), _sha_file(out))
    else:
        _sha_file(out).unlink(missing_ok=True)         # a stale checksum of an older package must not be checked against this one
    if _checksum_ok(out) is False:
        raise ValueError("The copied update file failed its checksum; copy the update folder again.")
    return out


def run_update(pkg: Path, layout, emit: Callable[[dict], None], apply=None, before_start=None) -> dict:
    if apply is None:
        from hub_update.orchestrator import apply_module as apply
    extra = {} if before_start is None else {"before_start": before_start}
    res = apply(pkg, layout, progress=lambda step, state, detail="": emit({"step": step, "state": state, "detail": detail}), **extra)
    return {"ok": res.ok, "from": res.from_version, "to": res.to_version, "message": res.message,
            "rolled_back": res.rolled_back, "log": str(layout.history_log)}
