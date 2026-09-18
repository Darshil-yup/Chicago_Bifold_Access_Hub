# Dynamic Update Modules Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a manual, module-based updater so the developer can send a small `.hubpkg` file that safely overwrites or modifies an installed Hub, with automatic rollback on failure.

**Architecture:** A new pure-Python package `deploy/installer/hub_update/` implements verify → snapshot → apply → migrate → restart → rollback against a `.hubpkg` (a ZIP of `manifest.json` + `payload/`). It is compiled into a standalone `hub-update.exe` (separate from `access-hub.exe` so it can replace the Hub exe). The installer is extended to install `webroot\` and `resources\` as loose folders, write a `VERSION` file, ship the updater, and associate `.hubpkg`. A one-line resource-overlay helper in the app lets `resources`/`webroot` modules take effect without a new exe. A build-side `pack-module.ps1` assembles `.hubpkg` files.

**Tech Stack:** Python 3.10 (stdlib only for the updater: `zipfile`, `hashlib`, `json`, `shutil`, `subprocess`, `urllib`), pytest (existing suite), PyInstaller, Inno Setup 6, nssm.

**Spec:** [docs/superpowers/specs/2026-09-19-dynamic-update-modules-design.md](../specs/2026-09-19-dynamic-update-modules-design.md)

## Global Constraints

- **Product id:** every manifest's `product` must equal `chicago-bifold-hub`. Reject anything else.
- **Manifest schema:** `schema` integer, current value `1`. Reject unknown/higher schema.
- **Version gate:** apply only when `min_version <= installed_version <= version` using semantic-version (`major.minor.patch`) comparison. Reject downgrades and unmet floors.
- **Updater is stdlib-only.** No third-party imports in `hub_update/` (it is frozen separately and must stay tiny and dependency-free). Tests may use pytest.
- **Service name:** `ChicagoAccessHub`. **Port:** `8000`. **Health URL:** `http://localhost:8000/health`.
- **Never proceed without a rollback point:** if the snapshot step fails, abort before touching anything.
- **Migrations are forward-only and idempotent.** No `down`. The legacy `access-hub/migrations/*.py` scripts are NOT auto-run.
- **Install root (frozen):** `C:\Program Files\Chicago BiFold Hub\`. **Data root:** `%ProgramData%\Chicago BiFold Hub\`. Both are overridable in tests via constructor arguments — never hardcode absolute paths inside functions.
- **Component apply order:** `vendor`, `resources`, `webroot`, `exe`, then `migrations`.
- **DB paths** resolve through the app's own config, never dev-relative hardcodes: queue = `config.QUEUE_DB_PATH` (env `DB_PATH`), timesheet = `Timesheet.db.DB_PATH` (env `TIMESHEET_DB_PATH`), mirror = `config.MIRROR_DB_URL` (env `MIRROR_DB_URL`).

---

## File Structure

**New — updater package** (`deploy/installer/hub_update/`):
- `__init__.py` — package marker, exports `__schema__ = 1`.
- `version.py` — `parse_version`, `compare`, `read_installed`, `write_installed`.
- `manifest.py` — `Manifest`/`Component` dataclasses, `load_and_validate`.
- `verify.py` — `extract_package`, `verify_components` (hash + product + version gate).
- `snapshot.py` — `Snapshot.create`, `Snapshot.restore`.
- `apply.py` — `replace_tree`, `merge_tree`, `replace_file`, `apply_component`.
- `migrate.py` — `Ledger`, `run_migrations`.
- `service.py` — `stop`, `start`, `wait_healthy`.
- `paths.py` — `InstallLayout` dataclass (install_root, data_root, derived paths).
- `orchestrator.py` — `apply_module(package_path, layout)` running the full sequence with rollback.
- `__main__.py` — CLI entry: arg parse, UAC note, call `apply_module`, message boxes.
- `test_version.py`, `test_manifest.py`, `test_verify.py`, `test_snapshot.py`, `test_apply.py`, `test_migrate.py`, `test_orchestrator.py` — pytest, next to the code (repo convention).

**Modified — app:**
- `access-hub/main.py` — add `_resource_path(name)` helper; route `STATIC_DIR`, templates dir, and JSON manifest loads through it.
- `access-hub/test_resource_overlay.py` — new test for the overlay.

**Modified — packaging/installer:**
- `deploy/installer/hub.spec` — add a third EXE target `hub-update.exe`.
- `deploy/installer/AccessHub.iss` — install `webroot\`, `resources\` (empty dir), `hub-update.exe`, `VERSION`; set `WEBROOT_DIR`/`HUB_RESOURCES_DIR`; associate `.hubpkg`.
- `deploy/installer/build.ps1` — stage `deploy/webroot` into `dist/access-hub/webroot`, write `dist/access-hub/VERSION`.
- `deploy/installer/pack-module.ps1` — NEW. Build a `.hubpkg` from selected components.
- `deploy/installer/README.md` and `deploy/RUNBOOK`/manual-test doc — document module build + E2E.

---

## Task 1: Version utilities

**Files:**
- Create: `deploy/installer/hub_update/__init__.py`
- Create: `deploy/installer/hub_update/version.py`
- Test: `deploy/installer/hub_update/test_version.py`

**Interfaces:**
- Produces:
  - `parse_version(s: str) -> tuple[int, int, int]`
  - `compare(a: str, b: str) -> int` (-1/0/1)
  - `read_installed(version_file: Path) -> str` (returns `"0.0.0"` if missing)
  - `write_installed(version_file: Path, version: str) -> None`

- [ ] **Step 1: Write the failing test**

```python
# deploy/installer/hub_update/test_version.py
from pathlib import Path
import pytest
from hub_update import version as v


def test_parse_version_basic():
    assert v.parse_version("1.2.3") == (1, 2, 3)


def test_parse_version_rejects_garbage():
    with pytest.raises(ValueError):
        v.parse_version("1.2")
    with pytest.raises(ValueError):
        v.parse_version("x.y.z")


def test_compare_orders_correctly():
    assert v.compare("1.0.0", "1.0.1") == -1
    assert v.compare("1.2.0", "1.1.9") == 1
    assert v.compare("2.0.0", "2.0.0") == 0


def test_read_installed_missing_returns_zero(tmp_path):
    assert v.read_installed(tmp_path / "VERSION") == "0.0.0"


def test_write_then_read_roundtrip(tmp_path):
    f = tmp_path / "VERSION"
    v.write_installed(f, "1.4.2")
    assert v.read_installed(f) == "1.4.2"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd deploy/installer && python -m pytest hub_update/test_version.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'hub_update'` or `AttributeError`.

- [ ] **Step 3: Write minimal implementation**

```python
# deploy/installer/hub_update/__init__.py
"""Standalone, stdlib-only updater for the Chicago BiFold Access Hub."""
__schema__ = 1
```

```python
# deploy/installer/hub_update/version.py
from __future__ import annotations
from pathlib import Path


def parse_version(s: str) -> tuple[int, int, int]:
    parts = s.strip().split(".")
    if len(parts) != 3:
        raise ValueError(f"expected major.minor.patch, got {s!r}")
    try:
        a, b, c = (int(p) for p in parts)
    except ValueError as exc:
        raise ValueError(f"non-numeric version component in {s!r}") from exc
    return (a, b, c)


def compare(a: str, b: str) -> int:
    pa, pb = parse_version(a), parse_version(b)
    return (pa > pb) - (pa < pb)


def read_installed(version_file: Path) -> str:
    if not version_file.exists():
        return "0.0.0"
    return version_file.read_text(encoding="utf-8").strip() or "0.0.0"


def write_installed(version_file: Path, version: str) -> None:
    parse_version(version)  # validate before writing
    version_file.write_text(version + "\n", encoding="utf-8")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd deploy/installer && python -m pytest hub_update/test_version.py -v`
Expected: PASS (5 tests).

- [ ] **Step 5: Commit**

```bash
git add deploy/installer/hub_update/__init__.py deploy/installer/hub_update/version.py deploy/installer/hub_update/test_version.py
git commit -m "feat(updater): semantic version utilities"
```

---

## Task 2: Install layout paths

**Files:**
- Create: `deploy/installer/hub_update/paths.py`
- Test: folded into Task 3+ usage (pure dataclass; a dedicated test would only restate the fields).

**Interfaces:**
- Produces: `InstallLayout` dataclass with fields and derived properties:
  - `install_root: Path`, `data_root: Path`
  - `.exe_path -> install_root/"access-hub.exe"`
  - `.updater_path -> install_root/"hub-update.exe"`
  - `.webroot -> install_root/"webroot"`
  - `.resources -> install_root/"resources"`
  - `.version_file -> install_root/"VERSION"`
  - `.vendor(name) -> install_root/name`
  - `.updates_dir -> data_root/"updates"`
  - `.backups_dir -> updates_dir/"backups"`
  - `.ledger_path -> updates_dir/"applied.json"`
  - `.history_log -> updates_dir/"history.log"`
  - `classmethod default() -> InstallLayout` using `%ProgramFiles%` and `%ProgramData%`.

- [ ] **Step 1: Write the implementation** (pure data; no separate failing test — it is exercised by every later task's fixtures)

```python
# deploy/installer/hub_update/paths.py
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
```

- [ ] **Step 2: Sanity-check import**

Run: `cd deploy/installer && python -c "from hub_update.paths import InstallLayout; print(InstallLayout(__import__('pathlib').Path('a'), __import__('pathlib').Path('b')).webroot)"`
Expected: prints `a\webroot` (or `a/webroot`).

- [ ] **Step 3: Commit**

```bash
git add deploy/installer/hub_update/paths.py
git commit -m "feat(updater): install layout path model"
```

---

## Task 3: Manifest model & validation

**Files:**
- Create: `deploy/installer/hub_update/manifest.py`
- Test: `deploy/installer/hub_update/test_manifest.py`

**Interfaces:**
- Consumes: `hub_update.__schema__`.
- Produces:
  - `Component` dataclass: `type: str`, `action: str`, `sha256: str`, `target: str | None`.
  - `Manifest` dataclass: `schema:int`, `product:str`, `version:str`, `min_version:str`, `description:str`, `created:str`, `components:list[Component]`.
  - `load_and_validate(text: str) -> Manifest` — raises `ManifestError` on any violation.
  - `class ManifestError(Exception)`.
- Valid component types: `{"webroot","resources","exe","vendor","migrations"}`. Valid actions per type per spec §4 table. `exe`/`vendor` require `target`.

- [ ] **Step 1: Write the failing test**

```python
# deploy/installer/hub_update/test_manifest.py
import json
import pytest
from hub_update.manifest import load_and_validate, ManifestError

BASE = {
    "schema": 1, "product": "chicago-bifold-hub",
    "version": "1.1.0", "min_version": "1.0.0",
    "description": "x", "created": "2026-09-19T00:00:00Z",
    "components": [{"type": "webroot", "action": "replace-tree", "sha256": "ab"}],
}

def _m(**over):
    d = json.loads(json.dumps(BASE)); d.update(over); return json.dumps(d)

def test_valid_manifest_parses():
    m = load_and_validate(_m())
    assert m.version == "1.1.0"
    assert m.components[0].type == "webroot"

def test_wrong_product_rejected():
    with pytest.raises(ManifestError):
        load_and_validate(_m(product="something-else"))

def test_unknown_schema_rejected():
    with pytest.raises(ManifestError):
        load_and_validate(_m(schema=2))

def test_unknown_component_type_rejected():
    with pytest.raises(ManifestError):
        load_and_validate(_m(components=[{"type": "kernel", "action": "replace-tree", "sha256": "ab"}]))

def test_exe_component_requires_target():
    with pytest.raises(ManifestError):
        load_and_validate(_m(components=[{"type": "exe", "action": "replace-file", "sha256": "ab"}]))

def test_bad_json_rejected():
    with pytest.raises(ManifestError):
        load_and_validate("{not json")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd deploy/installer && python -m pytest hub_update/test_manifest.py -v`
Expected: FAIL — module/attr missing.

- [ ] **Step 3: Write minimal implementation**

```python
# deploy/installer/hub_update/manifest.py
from __future__ import annotations
import json
from dataclasses import dataclass, field
from hub_update import __schema__

PRODUCT_ID = "chicago-bifold-hub"
_ACTIONS = {
    "webroot": {"replace-tree"},
    "resources": {"merge-tree"},
    "exe": {"replace-file"},
    "vendor": {"replace-file"},
    "migrations": {"run"},
}
_NEEDS_TARGET = {"exe", "vendor"}


class ManifestError(Exception):
    pass


@dataclass
class Component:
    type: str
    action: str
    sha256: str
    target: str | None = None


@dataclass
class Manifest:
    schema: int
    product: str
    version: str
    min_version: str
    description: str
    created: str
    components: list[Component] = field(default_factory=list)


def load_and_validate(text: str) -> Manifest:
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ManifestError(f"manifest is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise ManifestError("manifest must be a JSON object")
    if raw.get("schema") != __schema__:
        raise ManifestError(f"unsupported schema {raw.get('schema')!r}; this updater is schema {__schema__}")
    if raw.get("product") != PRODUCT_ID:
        raise ManifestError(f"manifest product {raw.get('product')!r} is not {PRODUCT_ID!r}")
    for key in ("version", "min_version"):
        if not isinstance(raw.get(key), str):
            raise ManifestError(f"manifest.{key} must be a string")
    comps_raw = raw.get("components")
    if not isinstance(comps_raw, list) or not comps_raw:
        raise ManifestError("manifest.components must be a non-empty list")
    comps: list[Component] = []
    for c in comps_raw:
        t, a = c.get("type"), c.get("action")
        if t not in _ACTIONS:
            raise ManifestError(f"unknown component type {t!r}")
        if a not in _ACTIONS[t]:
            raise ManifestError(f"component {t!r} does not allow action {a!r}")
        if not isinstance(c.get("sha256"), str) or not c["sha256"]:
            raise ManifestError(f"component {t!r} missing sha256")
        target = c.get("target")
        if t in _NEEDS_TARGET and not target:
            raise ManifestError(f"component {t!r} requires a target filename")
        comps.append(Component(type=t, action=a, sha256=c["sha256"], target=target))
    return Manifest(
        schema=raw["schema"], product=raw["product"], version=raw["version"],
        min_version=raw["min_version"], description=raw.get("description", ""),
        created=raw.get("created", ""), components=comps,
    )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd deploy/installer && python -m pytest hub_update/test_manifest.py -v`
Expected: PASS (6 tests).

- [ ] **Step 5: Commit**

```bash
git add deploy/installer/hub_update/manifest.py deploy/installer/hub_update/test_manifest.py
git commit -m "feat(updater): .hubpkg manifest model and validation"
```

---

## Task 4: Package extraction & verification

**Files:**
- Create: `deploy/installer/hub_update/verify.py`
- Test: `deploy/installer/hub_update/test_verify.py`

**Interfaces:**
- Consumes: `manifest.load_and_validate`, `manifest.Manifest`, `version.compare`, `version.read_installed`.
- Produces:
  - `class VerifyError(Exception)`.
  - `sha256_tree(path: Path) -> str` — deterministic hash of a file or a directory tree (sorted relative paths + contents).
  - `extract_package(pkg: Path, dest: Path) -> Manifest` — unzips, loads manifest.
  - `verify_package(pkg_dir: Path, manifest: Manifest, installed_version: str) -> None` — version gate + per-component hash; raises `VerifyError` on any mismatch. Payload for component `type` lives at `pkg_dir/"payload"/<type>` (tree types) or `pkg_dir/"payload"/<target>` (file types).

- [ ] **Step 1: Write the failing test**

```python
# deploy/installer/hub_update/test_verify.py
import zipfile, json
from pathlib import Path
import pytest
from hub_update import verify
from hub_update.manifest import load_and_validate

def _sha_of_tree(p: Path) -> str:
    return verify.sha256_tree(p)

def _make_pkg(tmp_path: Path, version="1.1.0", min_version="1.0.0"):
    stage = tmp_path / "stage"; (stage / "payload" / "webroot").mkdir(parents=True)
    (stage / "payload" / "webroot" / "index.html").write_text("hi", encoding="utf-8")
    sha = _sha_of_tree(stage / "payload" / "webroot")
    manifest = {
        "schema": 1, "product": "chicago-bifold-hub", "version": version,
        "min_version": min_version, "description": "", "created": "",
        "components": [{"type": "webroot", "action": "replace-tree", "sha256": sha}],
    }
    (stage / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    pkg = tmp_path / "u.hubpkg"
    with zipfile.ZipFile(pkg, "w") as z:
        for f in stage.rglob("*"):
            if f.is_file():
                z.write(f, f.relative_to(stage).as_posix())
    return pkg

def test_extract_and_verify_ok(tmp_path):
    pkg = _make_pkg(tmp_path)
    out = tmp_path / "out"
    m = verify.extract_package(pkg, out)
    verify.verify_package(out, m, installed_version="1.0.0")  # no raise

def test_version_floor_not_met_rejected(tmp_path):
    pkg = _make_pkg(tmp_path, min_version="1.5.0")
    out = tmp_path / "out"; m = verify.extract_package(pkg, out)
    with pytest.raises(verify.VerifyError):
        verify.verify_package(out, m, installed_version="1.0.0")

def test_downgrade_rejected(tmp_path):
    pkg = _make_pkg(tmp_path, version="0.9.0", min_version="0.0.0")
    out = tmp_path / "out"; m = verify.extract_package(pkg, out)
    with pytest.raises(verify.VerifyError):
        verify.verify_package(out, m, installed_version="1.0.0")

def test_hash_mismatch_rejected(tmp_path):
    pkg = _make_pkg(tmp_path)
    out = tmp_path / "out"; m = verify.extract_package(pkg, out)
    (out / "payload" / "webroot" / "index.html").write_text("TAMPERED", encoding="utf-8")
    with pytest.raises(verify.VerifyError):
        verify.verify_package(out, m, installed_version="1.0.0")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd deploy/installer && python -m pytest hub_update/test_verify.py -v`
Expected: FAIL — module missing.

- [ ] **Step 3: Write minimal implementation**

```python
# deploy/installer/hub_update/verify.py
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd deploy/installer && python -m pytest hub_update/test_verify.py -v`
Expected: PASS (4 tests).

- [ ] **Step 5: Commit**

```bash
git add deploy/installer/hub_update/verify.py deploy/installer/hub_update/test_verify.py
git commit -m "feat(updater): package extraction, hash + version verification"
```

---

## Task 5: Snapshot & restore

**Files:**
- Create: `deploy/installer/hub_update/snapshot.py`
- Test: `deploy/installer/hub_update/test_snapshot.py`

**Interfaces:**
- Consumes: `paths.InstallLayout`.
- Produces:
  - `class Snapshot` with `create(layout, version, targets) -> Snapshot` and `restore() -> None`.
  - `create` copies each existing path in `targets` (list of `Path`) plus `layout.version_file` into `layout.backups_dir/<version>/`, preserving the path's basename. Raises `OSError` if the backup dir cannot be written (caller aborts).
  - `restore` copies everything back over the live install, replacing current contents.

- [ ] **Step 1: Write the failing test**

```python
# deploy/installer/hub_update/test_snapshot.py
from pathlib import Path
from hub_update.paths import InstallLayout
from hub_update.snapshot import Snapshot

def _layout(tmp_path):
    root = tmp_path / "pf"; data = tmp_path / "pd"
    (root).mkdir(); (data).mkdir()
    return InstallLayout(root, data)

def test_create_then_restore_recovers_files(tmp_path):
    lay = _layout(tmp_path)
    lay.webroot.mkdir(); (lay.webroot / "a.html").write_text("orig", encoding="utf-8")
    lay.version_file.write_text("1.0.0\n", encoding="utf-8")
    snap = Snapshot.create(lay, "1.0.0", [lay.webroot])
    # mutate the live install
    (lay.webroot / "a.html").write_text("changed", encoding="utf-8")
    (lay.webroot / "b.html").write_text("new", encoding="utf-8")
    snap.restore()
    assert (lay.webroot / "a.html").read_text(encoding="utf-8") == "orig"
    assert not (lay.webroot / "b.html").exists()  # restore replaces the tree

def test_restore_recovers_single_file(tmp_path):
    lay = _layout(tmp_path)
    lay.exe_path.write_bytes(b"OLD")
    lay.version_file.write_text("1.0.0\n", encoding="utf-8")
    snap = Snapshot.create(lay, "1.0.0", [lay.exe_path])
    lay.exe_path.write_bytes(b"NEW")
    snap.restore()
    assert lay.exe_path.read_bytes() == b"OLD"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd deploy/installer && python -m pytest hub_update/test_snapshot.py -v`
Expected: FAIL — module missing.

- [ ] **Step 3: Write minimal implementation**

```python
# deploy/installer/hub_update/snapshot.py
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd deploy/installer && python -m pytest hub_update/test_snapshot.py -v`
Expected: PASS (2 tests).

- [ ] **Step 5: Commit**

```bash
git add deploy/installer/hub_update/snapshot.py deploy/installer/hub_update/test_snapshot.py
git commit -m "feat(updater): install snapshot and restore for rollback"
```

---

## Task 6: Component apply actions

**Files:**
- Create: `deploy/installer/hub_update/apply.py`
- Test: `deploy/installer/hub_update/test_apply.py`

**Interfaces:**
- Consumes: `paths.InstallLayout`, `manifest.Component`, `verify._payload_path` (re-exported here as `payload_path` to avoid a private import).
- Produces:
  - `payload_path(pkg_dir, component) -> Path` (thin re-export of the verify helper).
  - `replace_tree(src: Path, dst: Path) -> None` — remove dst then copy src.
  - `merge_tree(src: Path, dst: Path) -> None` — overlay src onto dst (add/replace, never delete).
  - `replace_file(src: Path, dst: Path) -> None`.
  - `apply_component(pkg_dir: Path, component: Component, layout: InstallLayout) -> None` — dispatch by type; `migrations` is a no-op here (handled by Task 7 runner).

- [ ] **Step 1: Write the failing test**

```python
# deploy/installer/hub_update/test_apply.py
from pathlib import Path
from hub_update.paths import InstallLayout
from hub_update.manifest import Component
from hub_update import apply

def _pkg(tmp_path):
    d = tmp_path / "pkg" / "payload"; d.mkdir(parents=True); return tmp_path / "pkg"

def _layout(tmp_path):
    root = tmp_path / "pf"; root.mkdir(); return InstallLayout(root, tmp_path / "pd")

def test_replace_tree_replaces_wholesale(tmp_path):
    pkg = _pkg(tmp_path); lay = _layout(tmp_path)
    (pkg / "payload" / "webroot").mkdir(); (pkg / "payload" / "webroot" / "new.html").write_text("N", encoding="utf-8")
    lay.webroot.mkdir(); (lay.webroot / "old.html").write_text("O", encoding="utf-8")
    apply.apply_component(pkg, Component("webroot", "replace-tree", "x"), lay)
    assert (lay.webroot / "new.html").exists()
    assert not (lay.webroot / "old.html").exists()

def test_merge_tree_keeps_existing(tmp_path):
    pkg = _pkg(tmp_path); lay = _layout(tmp_path)
    (pkg / "payload" / "resources").mkdir(); (pkg / "payload" / "resources" / "b.json").write_text("B", encoding="utf-8")
    lay.resources.mkdir(); (lay.resources / "a.json").write_text("A", encoding="utf-8")
    apply.apply_component(pkg, Component("resources", "merge-tree", "x"), lay)
    assert (lay.resources / "a.json").read_text(encoding="utf-8") == "A"
    assert (lay.resources / "b.json").read_text(encoding="utf-8") == "B"

def test_replace_file_swaps_exe(tmp_path):
    pkg = _pkg(tmp_path); lay = _layout(tmp_path)
    (pkg / "payload" / "access-hub.exe").write_bytes(b"NEW")
    lay.exe_path.write_bytes(b"OLD")
    apply.apply_component(pkg, Component("exe", "replace-file", "x", target="access-hub.exe"), lay)
    assert lay.exe_path.read_bytes() == b"NEW"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd deploy/installer && python -m pytest hub_update/test_apply.py -v`
Expected: FAIL — module missing.

- [ ] **Step 3: Write minimal implementation**

```python
# deploy/installer/hub_update/apply.py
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd deploy/installer && python -m pytest hub_update/test_apply.py -v`
Expected: PASS (3 tests).

- [ ] **Step 5: Commit**

```bash
git add deploy/installer/hub_update/apply.py deploy/installer/hub_update/test_apply.py
git commit -m "feat(updater): component apply actions (tree/file replace, merge)"
```

---

## Task 7: Migration runner & ledger

**Files:**
- Create: `deploy/installer/hub_update/migrate.py`
- Test: `deploy/installer/hub_update/test_migrate.py`

**Interfaces:**
- Consumes: `paths.InstallLayout`.
- Produces:
  - `class Ledger` — `load(path) -> Ledger`, `.applied: set[str]`, `.record(migration_id) -> None` (writes immediately), `.installed_version` get/set persisted alongside.
  - `run_migrations(migrations_dir: Path, ledger: Ledger, db_paths: dict[str, str]) -> list[str]` — runs `*.sql` and `*.py` migrations in filename order, skipping ids already in the ledger; returns ids applied. `.sql` runs against the queue DB (`db_paths["queue"]`); `.py` must expose `apply(db_paths: dict[str,str]) -> None`. Each migration runs then is recorded; an exception propagates (orchestrator triggers rollback).
- Ledger JSON shape: `{"installed_version": "1.1.0", "applied": ["001_x", "002_y"]}`.

- [ ] **Step 1: Write the failing test**

```python
# deploy/installer/hub_update/test_migrate.py
import sqlite3
from pathlib import Path
import pytest
from hub_update.migrate import Ledger, run_migrations

def _db(tmp_path):
    p = tmp_path / "queue.db"; conn = sqlite3.connect(p)
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)"); conn.commit(); conn.close()
    return {"queue": str(p)}

def test_runs_sql_in_order_and_records(tmp_path):
    md = tmp_path / "m"; md.mkdir()
    (md / "001_a.sql").write_text("INSERT INTO t (id) VALUES (1);", encoding="utf-8")
    (md / "002_b.sql").write_text("INSERT INTO t (id) VALUES (2);", encoding="utf-8")
    led = Ledger.load(tmp_path / "applied.json")
    db = _db(tmp_path)
    applied = run_migrations(md, led, db)
    assert applied == ["001_a", "002_b"]
    conn = sqlite3.connect(db["queue"])
    assert conn.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 2

def test_skips_already_applied(tmp_path):
    md = tmp_path / "m"; md.mkdir()
    (md / "001_a.sql").write_text("INSERT INTO t (id) VALUES (1);", encoding="utf-8")
    led = Ledger.load(tmp_path / "applied.json"); led.record("001_a")
    db = _db(tmp_path)
    assert run_migrations(md, led, db) == []
    conn = sqlite3.connect(db["queue"])
    assert conn.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 0

def test_failing_migration_raises(tmp_path):
    md = tmp_path / "m"; md.mkdir()
    (md / "001_bad.sql").write_text("THIS IS NOT SQL;", encoding="utf-8")
    led = Ledger.load(tmp_path / "applied.json")
    with pytest.raises(Exception):
        run_migrations(md, led, _db(tmp_path))
    assert "001_bad" not in Ledger.load(tmp_path / "applied.json").applied
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd deploy/installer && python -m pytest hub_update/test_migrate.py -v`
Expected: FAIL — module missing.

- [ ] **Step 3: Write minimal implementation**

```python
# deploy/installer/hub_update/migrate.py
from __future__ import annotations
import importlib.util
import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Ledger:
    path: Path
    installed_version: str = "0.0.0"
    applied: set[str] = field(default_factory=set)

    @classmethod
    def load(cls, path: Path) -> "Ledger":
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            return cls(path, raw.get("installed_version", "0.0.0"), set(raw.get("applied", [])))
        return cls(path)

    def _flush(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(
            {"installed_version": self.installed_version, "applied": sorted(self.applied)},
            indent=2), encoding="utf-8")

    def record(self, migration_id: str) -> None:
        self.applied.add(migration_id)
        self._flush()

    def set_version(self, version: str) -> None:
        self.installed_version = version
        self._flush()


def _run_sql(sql_file: Path, db_paths: dict[str, str]) -> None:
    conn = sqlite3.connect(db_paths["queue"])
    try:
        conn.executescript(sql_file.read_text(encoding="utf-8"))
        conn.commit()
    finally:
        conn.close()


def _run_py(py_file: Path, db_paths: dict[str, str]) -> None:
    spec = importlib.util.spec_from_file_location(py_file.stem, py_file)
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    if not hasattr(mod, "apply"):
        raise RuntimeError(f"migration {py_file.name} has no apply(db_paths) function")
    mod.apply(db_paths)


def run_migrations(migrations_dir: Path, ledger: Ledger, db_paths: dict[str, str]) -> list[str]:
    if not migrations_dir.exists():
        return []
    files = sorted(
        p for p in migrations_dir.iterdir()
        if p.suffix in (".sql", ".py") and not p.name.startswith("__"))
    applied: list[str] = []
    for f in files:
        mid = f.stem
        if mid in ledger.applied:
            continue
        if f.suffix == ".sql":
            _run_sql(f, db_paths)
        else:
            _run_py(f, db_paths)
        ledger.record(mid)  # only after success
        applied.append(mid)
    return applied
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd deploy/installer && python -m pytest hub_update/test_migrate.py -v`
Expected: PASS (3 tests).

- [ ] **Step 5: Commit**

```bash
git add deploy/installer/hub_update/migrate.py deploy/installer/hub_update/test_migrate.py
git commit -m "feat(updater): forward-only migration runner with ledger"
```

---

## Task 8: Service control & health check

**Files:**
- Create: `deploy/installer/hub_update/service.py`
- Test: folded in — this task's logic is thin subprocess/HTTP wrapping; it is covered by a single injected-dependency test below rather than its own file/commit split.

**Interfaces:**
- Produces:
  - `stop(nssm: Path, service: str, runner=subprocess.run) -> None`
  - `start(nssm: Path, service: str, runner=subprocess.run) -> None`
  - `wait_healthy(url: str, timeout_s: float = 30.0, opener=urllib.request.urlopen, sleep=time.sleep) -> bool`
  - `runner`/`opener`/`sleep` are injectable so tests need no real service or network.

- [ ] **Step 1: Write the failing test**

```python
# deploy/installer/hub_update/test_service.py
from pathlib import Path
from hub_update import service

def test_stop_calls_nssm_with_service_name():
    calls = []
    service.stop(Path("nssm.exe"), "ChicagoAccessHub", runner=lambda *a, **k: calls.append(a))
    assert calls and "stop" in calls[0][0] and "ChicagoAccessHub" in calls[0][0]

def test_wait_healthy_true_when_opener_ok():
    class OK:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False
    assert service.wait_healthy("http://x/health", timeout_s=1,
                                opener=lambda *a, **k: OK(), sleep=lambda s: None) is True

def test_wait_healthy_false_on_persistent_failure():
    def boom(*a, **k): raise OSError("refused")
    assert service.wait_healthy("http://x/health", timeout_s=0.2,
                                opener=boom, sleep=lambda s: None) is False
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd deploy/installer && python -m pytest hub_update/test_service.py -v`
Expected: FAIL — module missing.

- [ ] **Step 3: Write minimal implementation**

```python
# deploy/installer/hub_update/service.py
from __future__ import annotations
import subprocess
import time
import urllib.request
from pathlib import Path


def stop(nssm: Path, service: str, runner=subprocess.run) -> None:
    runner([str(nssm), "stop", service], check=False)


def start(nssm: Path, service: str, runner=subprocess.run) -> None:
    runner([str(nssm), "start", service], check=False)


def wait_healthy(url: str, timeout_s: float = 30.0,
                 opener=urllib.request.urlopen, sleep=time.sleep) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with opener(url, timeout=5) as resp:
                if getattr(resp, "status", 200) == 200:
                    return True
        except Exception:
            pass
        sleep(1.0)
    return False
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd deploy/installer && python -m pytest hub_update/test_service.py -v`
Expected: PASS (3 tests).

- [ ] **Step 5: Commit**

```bash
git add deploy/installer/hub_update/service.py deploy/installer/hub_update/test_service.py
git commit -m "feat(updater): service stop/start and health-check helpers"
```

---

## Task 9: Orchestrator with rollback

**Files:**
- Create: `deploy/installer/hub_update/orchestrator.py`
- Test: `deploy/installer/hub_update/test_orchestrator.py`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `class UpdateResult` dataclass: `ok: bool`, `from_version: str`, `to_version: str`, `applied_migrations: list[str]`, `message: str`, `rolled_back: bool`.
  - `apply_module(package_path: Path, layout: InstallLayout, service_name="ChicagoAccessHub", health_url="http://localhost:8000/health", health_timeout=30.0, hooks=None) -> UpdateResult` — runs the full §6 sequence. `hooks` is an optional object exposing `stop`, `start`, `wait_healthy`, `run_migrations` for test injection; defaults wire to the real modules.
  - On any exception after the snapshot, restore the snapshot, attempt to restart the service, and return `ok=False, rolled_back=True`. Always append a line to `layout.history_log`.
- The list of snapshot targets is derived from the manifest components: `webroot`→`layout.webroot`, `resources`→`layout.resources`, `exe`→`layout.install_root/target`, `vendor`→`layout.vendor(target)`. (`migrations` contributes no file target.)

- [ ] **Step 1: Write the failing test**

```python
# deploy/installer/hub_update/test_orchestrator.py
import json, zipfile
from pathlib import Path
from types import SimpleNamespace
from hub_update.paths import InstallLayout
from hub_update.verify import sha256_tree
from hub_update.orchestrator import apply_module

def _install(tmp_path, version="1.0.0"):
    root = tmp_path / "pf"; data = tmp_path / "pd"; root.mkdir(); data.mkdir()
    lay = InstallLayout(root, data)
    lay.webroot.mkdir(); (lay.webroot / "index.html").write_text("OLD", encoding="utf-8")
    lay.version_file.write_text(version + "\n", encoding="utf-8")
    (root / "nssm.exe").write_bytes(b"n")
    return lay

def _webroot_pkg(tmp_path, version="1.1.0"):
    stage = tmp_path / "stage"; wr = stage / "payload" / "webroot"; wr.mkdir(parents=True)
    (wr / "index.html").write_text("NEW", encoding="utf-8")
    manifest = {"schema": 1, "product": "chicago-bifold-hub", "version": version,
                "min_version": "1.0.0", "description": "", "created": "",
                "components": [{"type": "webroot", "action": "replace-tree",
                                "sha256": sha256_tree(wr)}]}
    (stage / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    pkg = tmp_path / "u.hubpkg"
    with zipfile.ZipFile(pkg, "w") as z:
        for f in stage.rglob("*"):
            if f.is_file(): z.write(f, f.relative_to(stage).as_posix())
    return pkg

def _hooks(healthy=True):
    return SimpleNamespace(
        stop=lambda *a, **k: None, start=lambda *a, **k: None,
        wait_healthy=lambda *a, **k: healthy,
        run_migrations=lambda *a, **k: [])

def test_successful_update_swaps_files_and_bumps_version(tmp_path):
    lay = _install(tmp_path); pkg = _webroot_pkg(tmp_path)
    res = apply_module(pkg, lay, hooks=_hooks(healthy=True))
    assert res.ok and not res.rolled_back
    assert (lay.webroot / "index.html").read_text(encoding="utf-8") == "NEW"
    assert lay.version_file.read_text(encoding="utf-8").strip() == "1.1.0"

def test_failed_health_check_rolls_back(tmp_path):
    lay = _install(tmp_path); pkg = _webroot_pkg(tmp_path)
    res = apply_module(pkg, lay, hooks=_hooks(healthy=False))
    assert not res.ok and res.rolled_back
    assert (lay.webroot / "index.html").read_text(encoding="utf-8") == "OLD"
    assert lay.version_file.read_text(encoding="utf-8").strip() == "1.0.0"

def test_hash_mismatch_aborts_before_touching_install(tmp_path):
    lay = _install(tmp_path); pkg = _webroot_pkg(tmp_path)
    # Corrupt the package payload after hashing by rewriting the zip entry.
    import zipfile as zf
    tampered = tmp_path / "bad.hubpkg"
    with zf.ZipFile(pkg) as zin, zf.ZipFile(tampered, "w") as zout:
        for i in zin.infolist():
            data = zin.read(i.filename)
            if i.filename.endswith("index.html"): data = b"TAMPERED"
            zout.writestr(i, data)
    res = apply_module(tampered, lay, hooks=_hooks(healthy=True))
    assert not res.ok
    assert (lay.webroot / "index.html").read_text(encoding="utf-8") == "OLD"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd deploy/installer && python -m pytest hub_update/test_orchestrator.py -v`
Expected: FAIL — module missing.

- [ ] **Step 3: Write minimal implementation**

```python
# deploy/installer/hub_update/orchestrator.py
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


def _db_paths() -> dict[str, str]:
    # Resolve through the app's own config so paths match the running Hub.
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "access-hub"))
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
    try:
        import config  # type: ignore
        from Timesheet import db as ts_db  # type: ignore
        return {"queue": config.QUEUE_DB_PATH, "timesheet": ts_db.DB_PATH,
                "mirror": config.MIRROR_DB_URL}
    except Exception:
        return {"queue": "", "timesheet": "", "mirror": ""}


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
                                               ledger, _db_paths())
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd deploy/installer && python -m pytest hub_update/test_orchestrator.py -v`
Expected: PASS (3 tests).

- [ ] **Step 5: Run the whole updater suite**

Run: `cd deploy/installer && python -m pytest hub_update/ -v`
Expected: PASS (all tasks 1-9).

- [ ] **Step 6: Commit**

```bash
git add deploy/installer/hub_update/orchestrator.py deploy/installer/hub_update/test_orchestrator.py
git commit -m "feat(updater): orchestrator with atomic apply and rollback"
```

---

## Task 10: Updater CLI entry point

**Files:**
- Create: `deploy/installer/hub_update/__main__.py`
- Test: `deploy/installer/hub_update/test_main.py`

**Interfaces:**
- Consumes: `orchestrator.apply_module`, `paths.InstallLayout`.
- Produces:
  - `main(argv: list[str] | None = None, layout: InstallLayout | None = None, notify=None) -> int` — parses `<package.hubpkg>` and optional `--install-root` / `--data-root` (test overrides), calls `apply_module`, shows a message box via `notify` (default: Windows MessageBox, same pattern as `launcher._showbox`), returns 0 on success / non-zero on failure or rollback.

- [ ] **Step 1: Write the failing test**

```python
# deploy/installer/hub_update/test_main.py
from pathlib import Path
from hub_update.__main__ import main
from hub_update.orchestrator import UpdateResult
import hub_update.__main__ as m

def test_main_success_returns_zero(tmp_path, monkeypatch):
    pkg = tmp_path / "u.hubpkg"; pkg.write_bytes(b"x")
    msgs = []
    monkeypatch.setattr(m, "apply_module",
        lambda *a, **k: UpdateResult(True, "1.0.0", "1.1.0", "done"))
    rc = main([str(pkg), "--install-root", str(tmp_path), "--data-root", str(tmp_path)],
              notify=lambda kind, title, msg: msgs.append((kind, msg)))
    assert rc == 0 and msgs and msgs[0][0] == "info"

def test_main_rollback_returns_nonzero(tmp_path, monkeypatch):
    pkg = tmp_path / "u.hubpkg"; pkg.write_bytes(b"x")
    monkeypatch.setattr(m, "apply_module",
        lambda *a, **k: UpdateResult(False, "1.0.0", "1.0.0", "bad", rolled_back=True))
    rc = main([str(pkg), "--install-root", str(tmp_path), "--data-root", str(tmp_path)],
              notify=lambda *a: None)
    assert rc != 0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd deploy/installer && python -m pytest hub_update/test_main.py -v`
Expected: FAIL — module/attr missing.

- [ ] **Step 3: Write minimal implementation**

```python
# deploy/installer/hub_update/__main__.py
from __future__ import annotations
import argparse
import ctypes
import sys
from pathlib import Path

from hub_update.orchestrator import apply_module
from hub_update.paths import InstallLayout


def _showbox(kind: str, title: str, msg: str) -> None:
    if sys.platform != "win32":
        print(f"[{kind.upper()}] {title}: {msg}", file=sys.stderr); return
    flags = {"info": 0x40, "warn": 0x30, "error": 0x10}.get(kind, 0)
    ctypes.windll.user32.MessageBoxW(None, msg, title, flags | 0x0)


def main(argv: list[str] | None = None, layout: InstallLayout | None = None, notify=None) -> int:
    notify = notify or _showbox
    ap = argparse.ArgumentParser(prog="hub-update", description="Apply a Chicago BiFold Hub update module (.hubpkg).")
    ap.add_argument("package", help="Path to the .hubpkg update module.")
    ap.add_argument("--install-root", help="Override the install directory (testing).")
    ap.add_argument("--data-root", help="Override the ProgramData directory (testing).")
    args = ap.parse_args(argv)

    if layout is None:
        if args.install_root and args.data_root:
            layout = InstallLayout(Path(args.install_root), Path(args.data_root))
        else:
            layout = InstallLayout.default()

    res = apply_module(Path(args.package), layout)
    kind = "info" if res.ok else ("warn" if res.rolled_back else "error")
    notify(kind, "Chicago BiFold Hub Update", res.message)
    return 0 if res.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd deploy/installer && python -m pytest hub_update/test_main.py -v`
Expected: PASS (2 tests).

- [ ] **Step 5: Commit**

```bash
git add deploy/installer/hub_update/__main__.py deploy/installer/hub_update/test_main.py
git commit -m "feat(updater): CLI entry point with user messaging"
```

---

## Task 11: Resource overlay in the app

**Files:**
- Modify: `access-hub/main.py` (STATIC_DIR at `:168`, templates dir at `:173`, JSON manifest loads; add helper near the top of the module after imports)
- Test: `access-hub/test_resource_overlay.py`

**Interfaces:**
- Produces: `_resource_path(name: str) -> Path` in `main.py` — returns `HUB_RESOURCES_DIR/name` when that env is set and the path exists, else `Path(__file__).parent/name`.
- Consumes: nothing new; `WEBROOT_DIR` already handled at `main.py:193-196`.

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_resource_overlay.py
import importlib
from pathlib import Path

def test_resource_path_prefers_overlay(tmp_path, monkeypatch):
    overlay = tmp_path / "resources"; (overlay / "static").mkdir(parents=True)
    monkeypatch.setenv("HUB_RESOURCES_DIR", str(overlay))
    import main; importlib.reload(main)
    assert main._resource_path("static") == overlay / "static"

def test_resource_path_falls_back_to_bundle(tmp_path, monkeypatch):
    monkeypatch.setenv("HUB_RESOURCES_DIR", str(tmp_path / "nope"))
    import main; importlib.reload(main)
    # falls back to the module-relative path when overlay does not exist
    assert main._resource_path("templates") == Path(main.__file__).parent / "templates"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd access-hub && python -m pytest test_resource_overlay.py -v`
Expected: FAIL — `_resource_path` not defined.

- [ ] **Step 3: Write minimal implementation**

Add near the top of `access-hub/main.py` (after imports, before `STATIC_DIR`):

```python
def _resource_path(name: str) -> Path:
    """
    Resolve a bundled resource dir/file (templates, static, JSON) preferring a
    loose overlay under HUB_RESOURCES_DIR so update modules can patch these
    without shipping a new exe. Falls back to the frozen bundle location.
    """
    overlay = os.environ.get("HUB_RESOURCES_DIR", "").strip()
    if overlay:
        candidate = Path(overlay) / name
        if candidate.exists():
            return candidate
    return Path(__file__).resolve().parent / name
```

Then route the existing loads through it:
- `STATIC_DIR = _resource_path("static")` (was `Path(__file__).parent / "static"` at `:168`).
- `templates = Jinja2Templates(directory=str(_resource_path("templates")))` (at `:173`).
- Any `service_item_aliases.json` / `access_schema.json` load: read from `_resource_path("service_item_aliases.json")` etc. (search `main.py` and `resolvers.py` for these filenames and update each site; if a load lives in another module, add the same helper import or pass the resolved path).

- [ ] **Step 4: Run test + full app suite for regressions**

Run: `cd access-hub && python -m pytest test_resource_overlay.py -v && python -m pytest -q`
Expected: overlay tests PASS; existing suite unchanged (no new failures introduced by the routing change).

- [ ] **Step 5: Commit**

```bash
git add access-hub/main.py access-hub/test_resource_overlay.py
git commit -m "feat(hub): resource overlay dir so content modules skip the exe"
```

---

## Task 12: PyInstaller target for hub-update.exe

**Files:**
- Modify: `deploy/installer/hub.spec` (add a third Analysis/EXE target modeled on the `wizard_a`/`wizard_exe` blocks at `:87-148`, added to the `MERGE` at `:103` and `COLLECT` at `:150`).

**Interfaces:**
- Produces: `dist/access-hub/hub-update.exe` alongside `access-hub.exe` and `hub-first-run.exe`.
- This task has no unit test; it is verified by building.

- [ ] **Step 1: Add the updater Analysis + EXE**

In `hub.spec`, after the `wizard_a` Analysis block, add:

```python
updater_a = Analysis(
    [str(ROOT / "deploy" / "installer" / "hub_update" / "__main__.py")],
    pathex=[str(ROOT / "deploy" / "installer")],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
```

Update `MERGE` to include it:

```python
MERGE(
    (launcher_a, "launcher", "access-hub"),
    (wizard_a,   "first_run", "hub-first-run"),
    (updater_a,  "hub_update", "hub-update"),
)
```

After `wizard_exe`, add:

```python
updater_pyz = PYZ(updater_a.pure, updater_a.zipped_data, cipher=block_cipher)
updater_exe = EXE(
    updater_pyz, updater_a.scripts, [], exclude_binaries=True,
    name="hub-update", debug=False, bootloader_ignore_signals=False,
    strip=False, upx=False, console=True, disable_windowed_traceback=False,
    argv_emulation=False, target_arch=None, codesign_identity=None,
    entitlements_file=None, icon=None,
)
```

Add the updater's collections to `COLLECT`:

```python
coll = COLLECT(
    launcher_exe, launcher_a.binaries, launcher_a.zipfiles, launcher_a.datas,
    wizard_exe, wizard_a.binaries, wizard_a.zipfiles, wizard_a.datas,
    updater_exe, updater_a.binaries, updater_a.zipfiles, updater_a.datas,
    strip=False, upx=False, upx_exclude=[], name="access-hub",
)
```

- [ ] **Step 2: Build and verify the exe exists**

Run: `powershell -File deploy/installer/build.ps1 -SkipInstaller`
Expected: `dist\access-hub\hub-update.exe` exists. Verify: `Test-Path dist\access-hub\hub-update.exe`.

- [ ] **Step 3: Smoke-test the built updater**

Run: `dist\access-hub\hub-update.exe --help`
Expected: prints usage for `hub-update` (no crash, no missing-module error).

- [ ] **Step 4: Commit**

```bash
git add deploy/installer/hub.spec
git commit -m "build(installer): compile hub-update.exe alongside the Hub"
```

---

## Task 13: build.ps1 stages webroot + VERSION

**Files:**
- Modify: `deploy/installer/build.ps1` (after the PyInstaller step at `:119-128`, before the ISCC step at `:135`).

**Interfaces:**
- Produces: `dist/access-hub/webroot/` (copied from `deploy/webroot`) and `dist/access-hub/VERSION` (the `$Version` value) in the staged bundle, so the installer can copy them as loose files.

- [ ] **Step 1: Add staging after the PyInstaller build**

Insert into `build.ps1` after the `Say "built dist\access-hub\access-hub.exe"` line:

```powershell
# Stage the loose webroot so the installer ships it as files the app reads at
# runtime (WEBROOT_DIR), and so update modules can patch it without a new exe.
$webrootSrc = Join-Path $repo "deploy\webroot"
$webrootDst = Join-Path $dist "access-hub\webroot"
if (Test-Path $webrootSrc) {
    Say "staging deploy\webroot -> dist\access-hub\webroot"
    if (Test-Path $webrootDst) { Remove-Item $webrootDst -Recurse -Force }
    Copy-Item $webrootSrc $webrootDst -Recurse
} else {
    Write-Host "  [warn] deploy\webroot missing; PWA will not be served." -ForegroundColor Yellow
}

# Stamp the installed version so the updater knows what it is upgrading.
Set-Content -Path (Join-Path $dist "access-hub\VERSION") -Value $Version -Encoding utf8
Say "stamped VERSION=$Version"
```

- [ ] **Step 2: Verify staging**

Run: `powershell -File deploy/installer/build.ps1 -SkipInstaller`
Expected: `dist\access-hub\webroot\index.html` and `dist\access-hub\VERSION` both exist; `Get-Content dist\access-hub\VERSION` prints the version.

- [ ] **Step 3: Commit**

```bash
git add deploy/installer/build.ps1
git commit -m "build(installer): stage loose webroot and VERSION into the bundle"
```

---

## Task 14: Inno Setup — loose dirs, updater, env, file association

**Files:**
- Modify: `deploy/installer/AccessHub.iss` — `[Files]` (`:77-95`), `[Dirs]` (`:97-102`), `[Icons]` (`:104-109`), plus new `[Registry]` and env entries.

**Interfaces:**
- Produces on the installed PC: `webroot\`, `resources\` (empty), `hub-update.exe`, `VERSION` under `{app}`; `WEBROOT_DIR` and `HUB_RESOURCES_DIR` in the service/system environment; `.hubpkg` associated with `hub-update.exe`.
- Note: the existing single-line `Source: "..\..\dist\access-hub\*"` (`:81`) already copies `webroot\`, `hub-update.exe`, and `VERSION` because they now live in `dist\access-hub\` (Tasks 12-13) — so no new `[Files]` line is needed for those. This task adds the empty `resources\` dir, the env vars, and the association.

- [ ] **Step 1: Add resources dir and env vars**

In `[Dirs]`, add:

```
Name: "{app}\resources"
```

Add a new section (env vars for the LocalSystem service; use `{app}` so a move is reflected). Because the Hub reads these via `os.environ`, set them machine-wide:

```
[Registry]
; Point the Hub at its loose webroot/resources so content modules can patch
; them without a new exe. HKLM environment is read by the LocalSystem service.
Root: HKLM; Subkey: "SYSTEM\CurrentControlSet\Control\Session Manager\Environment"; \
    ValueType: string; ValueName: "WEBROOT_DIR"; ValueData: "{app}\webroot"; \
    Flags: preservestringtype
Root: HKLM; Subkey: "SYSTEM\CurrentControlSet\Control\Session Manager\Environment"; \
    ValueType: string; ValueName: "HUB_RESOURCES_DIR"; ValueData: "{app}\resources"; \
    Flags: preservestringtype

; Associate .hubpkg so double-clicking an update module runs the updater.
Root: HKCR; Subkey: ".hubpkg"; ValueType: string; ValueName: ""; ValueData: "ChicagoBiFold.HubUpdate"; Flags: uninsdeletekey
Root: HKCR; Subkey: "ChicagoBiFold.HubUpdate"; ValueType: string; ValueName: ""; ValueData: "Chicago BiFold Hub Update Module"; Flags: uninsdeletekey
Root: HKCR; Subkey: "ChicagoBiFold.HubUpdate\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#HubUpdateExe}"" ""%1"""; Flags: uninsdeletekey
```

Add the define near the other `#define`s at the top (`:33-38`):

```
#define HubUpdateExe "hub-update.exe"
```

Because `WEBROOT_DIR`/`HUB_RESOURCES_DIR` are set as service env via the nssm-run process env, ALSO set them directly on the service with nssm so they apply without a reboot. In `[Run]`, after the other `nssm set` lines (near `:174`), add:

```
Filename: "{app}\nssm.exe"; \
    Parameters: "set {#HubServiceName} AppEnvironmentExtra ""WEBROOT_DIR={app}\webroot"" ""HUB_RESOURCES_DIR={app}\resources"""; \
    Flags: runhidden waituntilterminated
```

- [ ] **Step 2: Add a Start-menu shortcut for applying an update (optional convenience)**

In `[Icons]`, add:

```
Name: "{group}\Apply update module"; Filename: "{app}\{#HubUpdateExe}"
```

(Runs the updater with no argument → prints usage; the customer normally double-clicks the `.hubpkg` instead. Kept so IT can find it.)

- [ ] **Step 3: Build the full installer**

Run: `powershell -File deploy/installer/build.ps1 -Version 1.0.0`
Expected: `dist\installer\AccessHub-Setup-1.0.0.exe` builds without ISCC errors.

- [ ] **Step 4: Commit**

```bash
git add deploy/installer/AccessHub.iss
git commit -m "build(installer): install loose webroot/resources, updater, .hubpkg assoc, env"
```

---

## Task 15: pack-module.ps1 (build a .hubpkg)

**Files:**
- Create: `deploy/installer/pack-module.ps1`

**Interfaces:**
- Produces: `dist/modules/AccessHub-Update-<Version>.hubpkg`. CLI:
  `-Version <v>` (required), `-MinVersion <v>` (required), `-Include <comma list of webroot,resources,exe,vendor,migrations>` (required), `-Description <text>`, `-VendorFile <name>` (for vendor), `-MigrationsDir <path>`, `-Description`.
- Hashing must match `verify.sha256_tree` exactly (sorted relative POSIX paths + `\0` separators + bytes). The script shells out to the venv Python to compute hashes via `hub_update.verify.sha256_tree` so the algorithm is defined in ONE place.

- [ ] **Step 1: Write the script**

```powershell
<#
    pack-module.ps1 — assemble a .hubpkg update module for the Access Hub.

    Examples:
      .\deploy\installer\pack-module.ps1 -Version 1.1.0 -MinVersion 1.0.0 -Include webroot
      .\deploy\installer\pack-module.ps1 -Version 1.2.0 -MinVersion 1.1.0 -Include exe,migrations
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string]$Version,
    [Parameter(Mandatory)] [string]$MinVersion,
    [Parameter(Mandatory)] [string[]]$Include,
    [string]$Description = "",
    [string]$VendorFile = "nssm.exe",
    [string]$MigrationsDir
)
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $PSCommandPath
$repo = Split-Path -Parent (Split-Path -Parent $here)
$dist = Join-Path $repo "dist"
$venvPy = Join-Path $repo ".venv\Scripts\python.exe"

function Say($m) { Write-Host "==> $m" -ForegroundColor Cyan }
function Sha($path) {
    & $venvPy -c "import sys; sys.path.insert(0, r'$here'); from hub_update.verify import sha256_tree; from pathlib import Path; print(sha256_tree(Path(r'$path')))"
}

$stage = Join-Path $env:TEMP ("hubpkg-" + [guid]::NewGuid())
$payload = Join-Path $stage "payload"
New-Item -ItemType Directory -Path $payload -Force | Out-Null
$components = @()

foreach ($comp in $Include) {
    switch ($comp) {
        "webroot" {
            $src = Join-Path $repo "deploy\webroot"
            Copy-Item $src (Join-Path $payload "webroot") -Recurse
            $components += @{ type="webroot"; action="replace-tree"; sha256=(Sha (Join-Path $payload "webroot")) }
        }
        "resources" {
            # Author drops files under deploy\installer\module-src\resources first.
            $src = Join-Path $here "module-src\resources"
            Copy-Item $src (Join-Path $payload "resources") -Recurse
            $components += @{ type="resources"; action="merge-tree"; sha256=(Sha (Join-Path $payload "resources")) }
        }
        "exe" {
            Say "building access-hub.exe"
            & (Join-Path $here "build.ps1") -Version $Version -SkipInstaller
            Copy-Item (Join-Path $dist "access-hub\access-hub.exe") (Join-Path $payload "access-hub.exe")
            $components += @{ type="exe"; action="replace-file"; target="access-hub.exe"; sha256=(Sha (Join-Path $payload "access-hub.exe")) }
        }
        "vendor" {
            Copy-Item (Join-Path $here "vendor\$VendorFile") (Join-Path $payload $VendorFile)
            $components += @{ type="vendor"; action="replace-file"; target=$VendorFile; sha256=(Sha (Join-Path $payload $VendorFile)) }
        }
        "migrations" {
            $src = if ($MigrationsDir) { $MigrationsDir } else { Join-Path $here "module-src\migrations" }
            Copy-Item $src (Join-Path $payload "migrations") -Recurse
            $components += @{ type="migrations"; action="run"; sha256=(Sha (Join-Path $payload "migrations")) }
        }
        default { throw "unknown component '$comp'" }
    }
}

$manifest = [ordered]@{
    schema = 1; product = "chicago-bifold-hub"; version = $Version;
    min_version = $MinVersion; description = $Description;
    created = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ");
    components = $components
}
$manifest | ConvertTo-Json -Depth 6 | Set-Content (Join-Path $stage "manifest.json") -Encoding utf8

$outDir = Join-Path $dist "modules"; New-Item -ItemType Directory -Path $outDir -Force | Out-Null
$out = Join-Path $outDir "AccessHub-Update-$Version.hubpkg"
if (Test-Path $out) { Remove-Item $out -Force }
Compress-Archive -Path (Join-Path $stage "*") -DestinationPath $out
Remove-Item $stage -Recurse -Force
Say "built $out ($([math]::Round((Get-Item $out).Length / 1MB, 2)) MB)"
```

- [ ] **Step 2: Build a webroot-only module and verify it round-trips**

Run:
```
powershell -File deploy/installer/pack-module.ps1 -Version 1.1.0 -MinVersion 1.0.0 -Include webroot
cd deploy/installer && python -c "from hub_update.verify import extract_package, verify_package; from pathlib import Path; import tempfile; d=Path(tempfile.mkdtemp()); m=extract_package(Path('../../dist/modules/AccessHub-Update-1.1.0.hubpkg'), d); verify_package(d, m, '1.0.0'); print('verified', m.version)"
```
Expected: prints `verified 1.1.0` (the packer's hashes match the verifier).

- [ ] **Step 3: Commit**

```bash
git add deploy/installer/pack-module.ps1
git commit -m "build(installer): pack-module.ps1 to assemble .hubpkg update modules"
```

---

## Task 16: Documentation — module workflow + E2E test plan

**Files:**
- Modify: `deploy/installer/README.md` (add a "Sending an update module" section).
- Create or modify: the deploy manual-test doc (the RUNBOOK referenced in recent commit `7faa3a4`) with the E2E steps.

**Interfaces:**
- Produces: developer-facing docs for building/sending a module and the manual E2E checklist from spec §10.

- [ ] **Step 1: Add the README section**

Append to `deploy/installer/README.md`:

```markdown
## Sending an update after install (.hubpkg modules)

Once a customer is on a built version, ship changes as a small `.hubpkg`
instead of the full installer:

    # front-end / content only (tiny):
    .\deploy\installer\pack-module.ps1 -Version 1.1.0 -MinVersion 1.0.0 -Include webroot

    # backend logic change (carries a new access-hub.exe):
    .\deploy\installer\pack-module.ps1 -Version 1.2.0 -MinVersion 1.1.0 -Include exe

    # content + a DB migration:
    .\deploy\installer\pack-module.ps1 -Version 1.3.0 -MinVersion 1.2.0 -Include resources,migrations

Output: `dist\modules\AccessHub-Update-<version>.hubpkg`. Send that file to the
site. Someone there double-clicks it (or runs `hub-update.exe <file>` elevated).
The updater verifies it, snapshots the current install, stops the service,
applies the change, runs migrations, restarts, and health-checks. **If anything
fails it rolls back to the previous version automatically** and the Hub keeps
running. A record of every attempt is in
`%ProgramData%\Chicago BiFold Hub\updates\history.log`.

Rules the module enforces: it will not downgrade, will not apply to a Hub below
its `min_version`, and refuses any package whose contents do not match the
hashes in its manifest.

Resource modules (`resources`) and migration modules (`migrations`) read their
source files from `deploy\installer\module-src\resources` and
`deploy\installer\module-src\migrations` respectively — drop the changed files
there before packing.
```

- [ ] **Step 2: Add the E2E checklist to the manual test doc**

Add this checklist (spec §10) to the deploy RUNBOOK/manual-test file:

```markdown
### Update module E2E (run on a clean Windows VM)

1. Install 1.0.0 via `AccessHub-Setup-1.0.0.exe`; confirm dashboard + PWA load.
2. Edit a visible string in `deploy/webroot`, pack `-Include webroot -Version 1.1.0 -MinVersion 1.0.0`, double-click the `.hubpkg`.
   - Expect: "Updated 1.0.0 -> 1.1.0", PWA shows the change, `VERSION` = 1.1.0.
3. Make a backend change, pack `-Include exe -Version 1.2.0 -MinVersion 1.1.0`, apply.
   - Expect: backend change live, service healthy, `VERSION` = 1.2.0.
4. Hand-craft a corrupt module (edit a payload file after packing), apply.
   - Expect: rejected before any change, Hub still healthy on 1.2.0.
5. Craft a module whose migration deliberately throws, apply.
   - Expect: auto-rollback message, Hub healthy on the prior version, `history.log` shows ROLLBACK.
```

- [ ] **Step 3: Commit**

```bash
git add deploy/installer/README.md deploy/*RUNBOOK* deploy/*runbook* 2>/dev/null; git add -A deploy
git commit -m "docs(installer): document .hubpkg module workflow and E2E test plan"
```

---

## Self-Review

**Spec coverage:**
- §3 layout → Tasks 12-14 (webroot/resources/VERSION/updater/env). ✓
- §4 module format → Tasks 3-4 (manifest + verify), Task 15 (packer). ✓
- §5 resource overlay → Task 11. ✓
- §6 apply sequence + rollback → Task 9 (orchestrator), Task 10 (CLI). ✓
- §7 migration runner → Task 7. ✓
- §8 build/packaging → Tasks 12-15. ✓
- §9 components table → Tasks 1-10 map 1:1. ✓
- §10 testing → per-task pytest + Task 16 E2E doc. ✓
- §11 risks → carried as notes; no code owed in v1. ✓

**Placeholder scan:** No "TBD"/"handle errors"/"similar to". Each code step is complete. One deliberate author-input directory (`module-src/`) is documented, not a placeholder.

**Type consistency:** `InstallLayout` properties used identically across Tasks 5/6/9. `sha256_tree` defined once (Task 4), reused by `apply.payload_path` (Task 6) and `pack-module.ps1` (Task 15) via the same function. `Manifest`/`Component` fields consistent across Tasks 3/4/9. `apply_module` signature in Task 9 matches its call in Task 10. `run_migrations`/`Ledger` signatures match between Tasks 7 and 9.
