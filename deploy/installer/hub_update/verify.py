from __future__ import annotations
import hashlib, zipfile
from pathlib import Path
from hub_update.manifest import Manifest, Component, load_and_validate
from hub_update.version import compare


class VerifyError(Exception):
    pass


def sha256_tree(path: Path) -> str:
    h = hashlib.sha256()
    if path.is_file():
        h.update(path.read_bytes())
        return h.hexdigest()
    for f in sorted(p for p in path.rglob("*") if p.is_file()):
        h.update(f.relative_to(path).as_posix().encode("utf-8"))
        h.update(b"\0")
        h.update(f.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def extract_package(pkg: Path, dest: Path) -> Manifest:
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(pkg) as z:
        for name in z.namelist():
            # Guard against zip-slip: no absolute paths, no traversal.
            target = (dest / name).resolve()
            if not str(target).startswith(str(dest.resolve())):
                raise VerifyError(f"unsafe path in package: {name}")
        z.extractall(dest)
    mtext = (dest / "manifest.json")
    if not mtext.exists():
        raise VerifyError("package has no manifest.json")
    return load_and_validate(mtext.read_text(encoding="utf-8"))


def _payload_path(pkg_dir: Path, c: Component) -> Path:
    payload = pkg_dir / "payload"
    if c.type in ("exe", "vendor"):
        return payload / c.target  # type: ignore[operator]
    if c.type == "migrations":
        return payload / "migrations"
    return payload / c.type  # webroot | resources


def verify_package(pkg_dir: Path, manifest: Manifest, installed_version: str) -> None:
    if compare(installed_version, manifest.min_version) < 0:
        raise VerifyError(
            f"installed {installed_version} is below this module's floor {manifest.min_version}")
    if compare(manifest.version, installed_version) < 0:
        raise VerifyError(
            f"module version {manifest.version} would downgrade installed {installed_version}")
    for c in manifest.components:
        p = _payload_path(pkg_dir, c)
        if not p.exists():
            raise VerifyError(f"component {c.type!r} payload missing at {p}")
        actual = sha256_tree(p)
        if actual != c.sha256:
            raise VerifyError(f"component {c.type!r} hash mismatch")
