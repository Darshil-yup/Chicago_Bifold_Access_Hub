# Access Hub Manager Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One double-click Windows app, `AccessHub-Manager.exe`, with Update, Merge data and Follow-up keys screens, replacing `Apply-Update.bat`, `Merge-Databases.exe` and `Set-FollowupKeys.bat` as the client-facing tools.

**Architecture:** A Python package `hub_manager` (controller, no UI code) is shown through a pywebview window (Edge WebView2) whose page is plain HTML/CSS/JS. The controller calls the existing engines as libraries: `hub_update.orchestrator.apply_module` (update, with a new optional progress callback) and `merge_databases` (merge). The app starts non-elevated so it can read mapped drives; it copies the package locally and relaunches itself elevated only for steps that need it.

**Tech Stack:** Python 3.10, pywebview (EdgeChromium backend), pyodbc (already used), PyInstaller one-file `--windowed`, pytest, plain HTML/CSS/JS.

**Spec:** `docs/superpowers/specs/2026-10-28-access-hub-manager-design.md`

## Global Constraints

- English only. Light and dark theme following Windows. Chicago BiFold logo (`access-hub/static/logo.png`), colours navy `#1f3b63`, red `#b3202a`.
- No engine is rewritten. `hub_update` and `merge_databases` keep their current behaviour, tests and command-line use; the only engine change is the optional `progress` argument of `apply_module` (default `None` = no behaviour change).
- The app starts **not elevated** (PyInstaller default manifest, `asInvoker`). A package or database on a mapped drive (Z:) is never opened by an elevated process: copy it locally first (update) or convert the path with `to_unc` (merge, keys).
- No secret (FOLLOWUP_SECRET, FOLLOWUP_PULL_KEY) is ever passed on a command line, stored in a temp file, logged, or shown after saving. The keys screen asks for administrator rights **before** the user types them.
- Nothing is written to a database, `hub.env` or the Hub install before an explicit confirmation in the window. `--force` of the merge tool is not offered.
- WebView2 missing: offer Microsoft's bootstrapper, then fall back to a plain Tk window that can still run the update.
- Do not package, zip or deliver anything. The build task only produces `dist/AccessHub-Manager.exe` and a smoke test; the update folder is assembled only when the owner asks.
- Commit only when the owner asks. Every "Commit" step below is a checkpoint the executor performs only on request; otherwise skip it.
- Run tests with the repo venv: `.venv\Scripts\python.exe -m pytest <path> -q` from the repo root `D:\project\CHICAGO BIFOLD WEB`.

## File Structure

```
deploy/manager/
  hub_manager/__init__.py          version string
  hub_manager/paths.py             to_unc(), stage_dir()
  hub_manager/envfile.py           hub.env keys: validate_key, key_status, write_keys, find_env_file
  hub_manager/update_ctl.py        find_package, read_package_info, check_can_update, stage_package, run_update
  hub_manager/merge_ctl.py         run the merge engine capturing output; parse_rows, parse_unlinked, employee-map.csv, contacts
  hub_manager/api.py               class Api: everything the page calls, thread + event handling, error wrapper
  hub_manager/shell.py             is_admin, relaunch_elevated, webview2_installed, fallback window, main()
  hub_manager/ui/index.html        the three screens
  hub_manager/ui/app.css
  hub_manager/ui/app.js
  hub_manager/ui/logo.png          copy of access-hub/static/logo.png
  manager.spec                     PyInstaller spec
  build.ps1                        builds dist\AccessHub-Manager.exe
  tests/conftest.py                sys.path for hub_update, merge_databases, access-hub
  tests/test_paths.py  tests/test_envfile.py  tests/test_update_ctl.py  tests/test_merge_ctl.py  tests/test_api.py  tests/test_shell.py
deploy/installer/hub_update/orchestrator.py      MODIFY: progress callback
deploy/installer/hub_update/test_orchestrator.py MODIFY: progress tests
.claude/pkg_manager_smoke.py     smoke test of the built exe (--selftest)
```

---

### Task 1: Package skeleton, path helpers

**Files:**
- Create: `deploy/manager/hub_manager/__init__.py`, `deploy/manager/hub_manager/paths.py`
- Create: `deploy/manager/tests/conftest.py`, `deploy/manager/tests/test_paths.py`

**Interfaces:**
- Produces: `paths.to_unc(path: str, resolver=None) -> str`; `paths.stage_dir() -> pathlib.Path`; `hub_manager.__version__: str`

- [ ] **Step 1: Write the failing test** — `deploy/manager/tests/conftest.py`:

```python
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
for p in (REPO / "deploy" / "manager", REPO / "deploy" / "installer", REPO / "deploy" / "database-changes", REPO / "access-hub", REPO):
    sys.path.insert(0, str(p))
```

`deploy/manager/tests/test_paths.py`:

```python
import os
from pathlib import Path

from hub_manager import paths


def test_a_mapped_drive_becomes_its_unc_path():
    fake = lambda drive: r"\\CBFSS\Public" if drive.upper() == "Z:" else None
    assert paths.to_unc(r"Z:\Database\DBMS_be.accdb", resolver=fake) == r"\\CBFSS\Public\Database\DBMS_be.accdb"


def test_local_unc_and_unknown_drives_are_left_alone():
    fake = lambda drive: None
    assert paths.to_unc(r"C:\Data\x.accdb", resolver=fake) == r"C:\Data\x.accdb"
    assert paths.to_unc(r"\\srv\share\x.accdb", resolver=fake) == r"\\srv\share\x.accdb"
    assert paths.to_unc("", resolver=fake) == ""


def test_stage_dir_is_under_the_public_folder(monkeypatch):
    monkeypatch.setenv("PUBLIC", r"C:\Users\Public")
    assert paths.stage_dir() == Path(r"C:\Users\Public") / "AccessHubUpdate"
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv\Scripts\python.exe -m pytest deploy/manager/tests/test_paths.py -q`
Expected: FAIL (`ModuleNotFoundError: hub_manager`).

- [ ] **Step 3: Implement** — `deploy/manager/hub_manager/__init__.py`:

```python
__version__ = "1.0.0"
```

`deploy/manager/hub_manager/paths.py`:

```python
"""Path helpers: an elevated Windows process does not see mapped drives, so paths are converted or copied before elevation."""
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path
from typing import Callable, Optional


def _wnet_resolver(drive: str) -> Optional[str]:
    """The UNC root a mapped drive letter points at ("Z:" -> \\\\server\\share), or None."""
    if sys.platform != "win32":
        return None
    buf = ctypes.create_unicode_buffer(1024)
    size = ctypes.c_ulong(1024)
    if ctypes.windll.mpr.WNetGetConnectionW(drive, buf, ctypes.byref(size)) == 0 and buf.value:
        return buf.value
    return None


def to_unc(path: str, resolver: Optional[Callable[[str], Optional[str]]] = None) -> str:
    """Z:\\Database\\x.accdb -> \\\\server\\share\\Database\\x.accdb when Z: is a mapped drive; any other path is returned unchanged."""
    p = str(path or "")
    if len(p) >= 2 and p[1] == ":":
        root = (resolver or _wnet_resolver)(p[:2])
        if root:
            return root.rstrip("\\") + p[2:]
    return p


def stage_dir() -> Path:
    """Where an update package is copied to before the elevated step (readable by every account)."""
    return Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "AccessHubUpdate"
```

- [ ] **Step 4: Run to verify it passes**

Run: `.venv\Scripts\python.exe -m pytest deploy/manager/tests/test_paths.py -q`
Expected: `3 passed`.

- [ ] **Step 5: Commit** (only if the owner asked)

```bash
git add deploy/manager
git commit -m "feat(manager): package skeleton and path helpers"
```

---

### Task 2: hub.env key handling

**Files:**
- Create: `deploy/manager/hub_manager/envfile.py`, `deploy/manager/tests/test_envfile.py`

**Interfaces:**
- Produces: `KEYS = ("FOLLOWUP_SECRET", "FOLLOWUP_PULL_KEY")`; `validate_key(value: str) -> Optional[str]` (error text or None); `key_status(env_path: Path) -> dict[str, bool]`; `write_keys(env_path: Path, secret: str, pull: str) -> Path` (returns the `.bak` path); `find_env_file(program_data: Optional[Path] = None) -> Optional[Path]`

- [ ] **Step 1: Write the failing test** — `deploy/manager/tests/test_envfile.py`:

```python
import pytest

from hub_manager import envfile

A, B = "a" * 64, "b" * 64


def test_validate_key():
    assert envfile.validate_key(A) is None
    assert "32" in envfile.validate_key("short")
    assert "spaces" in envfile.validate_key("a" * 20 + " " + "b" * 20)
    assert envfile.validate_key("") is not None


def test_status_never_returns_values(tmp_path):
    f = tmp_path / "hub.env"
    f.write_text(f"DASHBOARD_PASSWORD = x\nFOLLOWUP_SECRET={A}\n", encoding="utf-8")
    assert envfile.key_status(f) == {"FOLLOWUP_SECRET": True, "FOLLOWUP_PULL_KEY": False}


def test_write_replaces_the_two_lines_keeps_the_rest_and_backs_up(tmp_path):
    f = tmp_path / "hub.env"
    f.write_text("DASHBOARD_PASSWORD = x\nfollowup_secret = old\nOTHER=1\n", encoding="utf-8")
    bak = envfile.write_keys(f, A, B)
    text = f.read_text(encoding="utf-8")
    assert "DASHBOARD_PASSWORD = x" in text and "OTHER=1" in text and "old" not in text
    assert text.count("FOLLOWUP_SECRET=") == 1 and f"FOLLOWUP_SECRET={A}" in text and f"FOLLOWUP_PULL_KEY={B}" in text
    assert bak.read_text(encoding="utf-8").count("old") == 1


def test_write_refuses_a_bad_key_and_changes_nothing(tmp_path):
    f = tmp_path / "hub.env"
    f.write_text("A=1\n", encoding="utf-8")
    with pytest.raises(ValueError):
        envfile.write_keys(f, "short", B)
    assert f.read_text(encoding="utf-8") == "A=1\n"


def test_find_env_file(tmp_path):
    d = tmp_path / "Chicago BiFold Access Hub"
    d.mkdir()
    (d / "hub.env").write_text("A=1\n", encoding="utf-8")
    assert envfile.find_env_file(tmp_path) == d / "hub.env"
    assert envfile.find_env_file(tmp_path / "nothing") is None
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv\Scripts\python.exe -m pytest deploy/manager/tests/test_envfile.py -q`
Expected: FAIL (`ModuleNotFoundError: hub_manager.envfile`).

- [ ] **Step 3: Implement** — `deploy/manager/hub_manager/envfile.py`:

```python
"""The two keys of the customer answer page in hub.env. Values are never returned or logged."""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Optional

KEYS = ("FOLLOWUP_SECRET", "FOLLOWUP_PULL_KEY")
_FOLDERS = ("Chicago BiFold Access Hub", "Chicago BiFold Hub")


def validate_key(value: str) -> Optional[str]:
    v = (value or "").strip()
    if not v:
        return "The key is empty."
    if any(c.isspace() for c in v):
        return "The key must not contain spaces."
    if len(v) < 32:
        return "A key is at least 32 characters long."
    return None


def _key_of(line: str) -> str:
    return line.split("=", 1)[0].strip().upper() if "=" in line and not line.lstrip().startswith("#") else ""


def key_status(env_path: Path) -> dict[str, bool]:
    """Which of the two keys have a non-empty value in hub.env."""
    found = {k: False for k in KEYS}
    try:
        for line in env_path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            k = _key_of(line)
            if k in found and line.split("=", 1)[1].strip().strip('"'):
                found[k] = True
    except OSError:
        pass
    return found


def write_keys(env_path: Path, secret: str, pull: str) -> Path:
    """Replace the two lines (keeping every other line), after copying hub.env to hub.env.bak. Returns the backup path."""
    for v in (secret, pull):
        err = validate_key(v)
        if err:
            raise ValueError(err)
    secret, pull = secret.strip().strip('"'), pull.strip().strip('"')
    bak = env_path.with_name(env_path.name + ".bak")
    shutil.copy2(env_path, bak)
    kept = [ln for ln in env_path.read_text(encoding="utf-8-sig", errors="replace").splitlines() if _key_of(ln) not in KEYS]
    tmp = env_path.with_name(env_path.name + ".new")
    tmp.write_text("\n".join(kept + [f"FOLLOWUP_SECRET={secret}", f"FOLLOWUP_PULL_KEY={pull}"]) + "\n", encoding="utf-8")
    os.replace(tmp, env_path)
    return bak


def find_env_file(program_data: Optional[Path] = None) -> Optional[Path]:
    root = program_data or Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    for name in _FOLDERS:
        p = root / name / "hub.env"
        if p.is_file():
            return p
    return None
```

- [ ] **Step 4: Run to verify it passes**

Run: `.venv\Scripts\python.exe -m pytest deploy/manager/tests/test_envfile.py -q`
Expected: `5 passed`.

- [ ] **Step 5: Commit** (only if asked): `git add deploy/manager && git commit -m "feat(manager): hub.env key handling"`

---

### Task 3: Progress callback in the update engine

**Files:**
- Modify: `deploy/installer/hub_update/orchestrator.py` (`apply_module`, lines ~99-215)
- Modify: `deploy/installer/hub_update/test_orchestrator.py` (append tests)

**Interfaces:**
- Produces: `apply_module(package_path, layout, service_name=..., health_url=..., health_timeout=..., hooks=None, progress=None)`. `progress(step: str, state: str, detail: str = "")` is called with steps `verify, backup, stop, apply, migrate, start, health, rollback, done` and states `running, ok, error`. `None` changes nothing.

- [ ] **Step 1: Write the failing tests** — append to `deploy/installer/hub_update/test_orchestrator.py`:

```python
def _events(tmp_path, healthy=True, pkg_fn=None):
    lay = _install(tmp_path); pkg = (pkg_fn or _webroot_pkg)(tmp_path)
    seen = []
    res = apply_module(pkg, lay, hooks=_hooks(healthy=healthy), progress=lambda step, state, detail="": seen.append((step, state)))
    return res, seen


def test_progress_reports_every_step_in_order_on_success(tmp_path):
    res, seen = _events(tmp_path)
    assert res.ok
    steps = [s for s, st in seen if st == "ok"]
    assert steps == ["verify", "backup", "stop", "apply", "start", "health", "done"]
    assert ("verify", "running") in seen and seen.index(("verify", "running")) < seen.index(("verify", "ok"))


def test_progress_reports_the_rollback_when_the_health_check_fails(tmp_path):
    res, seen = _events(tmp_path, healthy=False)
    assert res.rolled_back
    assert ("health", "error") in seen and ("rollback", "running") in seen and ("rollback", "ok") in seen
    assert ("done", "ok") not in seen


def test_progress_reports_a_rejected_package(tmp_path):
    lay = _install(tmp_path); pkg = _webroot_pkg(tmp_path, version="0.9.0")      # older than installed 1.0.0
    seen = []
    res = apply_module(pkg, lay, hooks=_hooks(), progress=lambda s, st, d="": seen.append((s, st, d)))
    assert not res.ok and seen[-1][:2] == ("verify", "error") and seen[-1][2]


def test_apply_module_without_progress_still_works(tmp_path):
    lay = _install(tmp_path); assert apply_module(_webroot_pkg(tmp_path), lay, hooks=_hooks()).ok
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv\Scripts\python.exe -m pytest deploy/installer/hub_update/test_orchestrator.py -q`
Expected: the three new `progress` tests FAIL with `TypeError: apply_module() got an unexpected keyword argument 'progress'`.

- [ ] **Step 3: Implement** — edit `deploy/installer/hub_update/orchestrator.py`:

1. Signature: replace `health_timeout: float = 30.0, hooks=None) -> UpdateResult:` with `health_timeout: float = 30.0, hooks=None, progress=None) -> UpdateResult:` and add as the first lines of the body (after `hooks = hooks or _default_hooks()`):

```python
    def emit(step: str, state: str, detail: str = "") -> None:
        if progress is not None:
            try:
                progress(step, state, detail)
            except Exception:  # a broken display must never break an update
                pass
```

2. Replace the extract/verify block:

```python
        try:
            manifest = extract_package(package_path, pkg_dir)
            verify_package(pkg_dir, manifest, installed)
        except Exception as exc:
            _log(layout, f"REJECTED {package_path.name}: {exc}")
            return UpdateResult(False, installed, installed, f"Update rejected: {exc}")
```

with:

```python
        emit("verify", "running")
        try:
            manifest = extract_package(package_path, pkg_dir)
            verify_package(pkg_dir, manifest, installed)
        except Exception as exc:
            _log(layout, f"REJECTED {package_path.name}: {exc}")
            emit("verify", "error", str(exc))
            return UpdateResult(False, installed, installed, f"Update rejected: {exc}")
        emit("verify", "ok")
```

3. Snapshot block:

```python
        emit("backup", "running")
        try:
            snap = Snapshot.create(layout, installed, _snapshot_targets(manifest, layout))
        except OSError as exc:
            _log(layout, f"ABORT no-snapshot {package_path.name}: {exc}")
            emit("backup", "error", str(exc))
            return UpdateResult(False, installed, installed,
                                f"Could not create backup, update aborted: {exc}")
        emit("backup", "ok")
```

4. Inside the `try:` that stops/applies/starts, wrap the stages (keep the existing calls, add the `emit` lines):

```python
            emit("stop", "running")
            hooks.stop(nssm, service_name)
            hooks.wait_stopped(nssm, service_name)
            emit("stop", "ok")
            emit("apply", "running")
            order = {"vendor": 0, "resources": 1, "webroot": 2, "exe": 3, "migrations": 4}
            for c in sorted(manifest.components, key=lambda c: order[c.type]):
                apply_component(pkg_dir, c, layout)
            emit("apply", "ok")
            if any(c.type == "migrations" for c in manifest.components):
                emit("migrate", "running")
                applied = hooks.run_migrations(pkg_dir / "payload" / "migrations",
                                               ledger, _db_paths(layout))
                emit("migrate", "ok")
            emit("start", "running")
            hooks.start(nssm, service_name)
            emit("start", "ok")
            emit("health", "running")
            if not hooks.wait_healthy(health_url, health_timeout):
                emit("health", "error", "The Hub did not report healthy after the update")
                raise RuntimeError("Hub did not report healthy after update")
            emit("health", "ok")
```

5. At the start of the `except Exception as exc:` handler add `emit("rollback", "running", str(exc))`; right after `snap.restore()` succeeds (`restored = True`) add `emit("rollback", "ok")`; in the `except Exception as restore_exc:` branch add `emit("rollback", "error", str(restore_exc))`.

6. Before the final `return UpdateResult(True, ...)` add `emit("done", "ok")`.

- [ ] **Step 4: Run to verify it passes**

Run: `.venv\Scripts\python.exe -m pytest deploy/installer/hub_update -q`
Expected: all pass (the pre-existing tests and the four new ones).

- [ ] **Step 5: Commit** (only if asked): `git add deploy/installer/hub_update && git commit -m "feat(updater): optional progress callback in apply_module"`

---

### Task 4: Update controller

**Files:**
- Create: `deploy/manager/hub_manager/update_ctl.py`, `deploy/manager/tests/test_update_ctl.py`

**Interfaces:**
- Consumes: `hub_update.paths.InstallLayout`, `hub_update.version.read_installed/compare`, `hub_update.orchestrator.apply_module`
- Produces: `@dataclass PackageInfo(path: Path, version: str, min_version: str, description: str, checksum_ok: Optional[bool])`; `find_package(folder: Path) -> Optional[Path]`; `read_package_info(pkg: Path) -> PackageInfo`; `check_can_update(info: PackageInfo, installed: str) -> Optional[str]`; `stage_package(pkg: Path, dest_dir: Path) -> Path`; `run_update(pkg: Path, layout, emit: Callable[[dict], None], apply=None) -> dict` returning `{"ok","from","to","message","rolled_back","log"}`

- [ ] **Step 1: Write the failing tests** — `deploy/manager/tests/test_update_ctl.py`:

```python
import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from hub_manager import update_ctl


def _pkg(tmp_path, version="1.6.21", min_version="1.5.0", with_sha=True, name="AccessHub-Update-1.6.21.hubpkg"):
    pkg = tmp_path / name
    with zipfile.ZipFile(pkg, "w") as z:
        z.writestr("manifest.json", json.dumps({"schema": 1, "product": "chicago-bifold-hub", "version": version, "min_version": min_version,
                                                "description": "Test update", "created": "", "components": []}))
    if with_sha:
        (tmp_path / name.replace(".hubpkg", ".sha256")).write_text(hashlib.sha256(pkg.read_bytes()).hexdigest() + "  " + name + "\n")
    return pkg


def test_find_package_takes_the_hubpkg_next_to_the_exe(tmp_path):
    assert update_ctl.find_package(tmp_path) is None
    pkg = _pkg(tmp_path)
    assert update_ctl.find_package(tmp_path) == pkg


def test_read_package_info(tmp_path):
    info = update_ctl.read_package_info(_pkg(tmp_path))
    assert (info.version, info.min_version, info.description, info.checksum_ok) == ("1.6.21", "1.5.0", "Test update", True)


def test_checksum_mismatch_is_reported(tmp_path):
    pkg = _pkg(tmp_path)
    (tmp_path / "AccessHub-Update-1.6.21.sha256").write_text("0" * 64 + "  x\n")
    assert update_ctl.read_package_info(pkg).checksum_ok is False
    assert update_ctl.read_package_info(_pkg(tmp_path / "sub" if (tmp_path / "sub").mkdir() is None else tmp_path, with_sha=False)).checksum_ok is None


@pytest.mark.parametrize("installed,expect", [("1.6.20", None), ("1.6.21", None), ("1.6.22", "older"), ("1.4.0", "needs")])
def test_check_can_update(tmp_path, installed, expect):
    msg = update_ctl.check_can_update(update_ctl.read_package_info(_pkg(tmp_path)), installed)
    assert (msg is None) if expect is None else (expect in msg.lower())


def test_stage_package_copies_and_verifies(tmp_path):
    src = tmp_path / "src"; src.mkdir(); dst = tmp_path / "dst"
    pkg = _pkg(src)
    staged = update_ctl.stage_package(pkg, dst)
    assert staged.parent == dst and staged.read_bytes() == pkg.read_bytes() and (dst / "AccessHub-Update-1.6.21.sha256").exists()


def test_stage_package_refuses_a_corrupt_copy(tmp_path):
    src = tmp_path / "src"; src.mkdir(); pkg = _pkg(src)
    (src / "AccessHub-Update-1.6.21.sha256").write_text("f" * 64 + "  x\n")
    with pytest.raises(ValueError, match="checksum"):
        update_ctl.stage_package(pkg, tmp_path / "dst")


def test_run_update_passes_progress_as_events_and_summarises(tmp_path):
    class Res:
        ok, from_version, to_version, message, rolled_back = True, "1.6.20", "1.6.21", "Updated 1.6.20 -> 1.6.21", False

    class Layout:
        history_log = Path("C:/x/history.log")

    def fake_apply(pkg, layout, progress=None):
        progress("verify", "running"); progress("verify", "ok"); progress("done", "ok")
        return Res()

    events = []
    out = update_ctl.run_update(tmp_path / "p.hubpkg", Layout(), events.append, apply=fake_apply)
    assert [e["step"] for e in events] == ["verify", "verify", "done"] and events[0] == {"step": "verify", "state": "running", "detail": ""}
    assert out == {"ok": True, "from": "1.6.20", "to": "1.6.21", "message": "Updated 1.6.20 -> 1.6.21", "rolled_back": False, "log": str(Layout.history_log)}
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv\Scripts\python.exe -m pytest deploy/manager/tests/test_update_ctl.py -q`
Expected: FAIL (`ModuleNotFoundError: hub_manager.update_ctl`).

- [ ] **Step 3: Implement** — `deploy/manager/hub_manager/update_ctl.py`:

```python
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
    found = sorted(folder.glob("*.hubpkg"))
    return found[-1] if found else None


def _sha_file(pkg: Path) -> Path:
    return pkg.with_suffix(".sha256")


def _checksum_ok(pkg: Path) -> Optional[bool]:
    sf = _sha_file(pkg)
    if not sf.is_file():
        return None
    want = sf.read_text(encoding="utf-8", errors="replace").split()[0].lower() if sf.read_text(encoding="utf-8", errors="replace").split() else ""
    return hashlib.sha256(pkg.read_bytes()).hexdigest() == want


def read_package_info(pkg: Path) -> PackageInfo:
    with zipfile.ZipFile(pkg) as z:
        m = json.loads(z.read("manifest.json").decode("utf-8"))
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
    if _checksum_ok(out) is False:
        raise ValueError("The copied update file failed its checksum; copy the update folder again.")
    return out


def run_update(pkg: Path, layout, emit: Callable[[dict], None], apply=None) -> dict:
    if apply is None:
        from hub_update.orchestrator import apply_module as apply
    res = apply(pkg, layout, progress=lambda step, state, detail="": emit({"step": step, "state": state, "detail": detail}))
    return {"ok": res.ok, "from": res.from_version, "to": res.to_version, "message": res.message,
            "rolled_back": res.rolled_back, "log": str(layout.history_log)}
```

- [ ] **Step 4: Run to verify it passes**

Run: `.venv\Scripts\python.exe -m pytest deploy/manager/tests/test_update_ctl.py -q`
Expected: all pass. (If `test_checksum_mismatch_is_reported`'s last line is awkward, replace it with: create `sub = tmp_path / "sub"; sub.mkdir()` then `assert update_ctl.read_package_info(_pkg(sub, with_sha=False)).checksum_ok is None`.)

- [ ] **Step 5: Commit** (only if asked): `git add deploy/manager && git commit -m "feat(manager): update controller"`

---

### Task 5: Merge controller

**Files:**
- Create: `deploy/manager/hub_manager/merge_ctl.py`, `deploy/manager/tests/test_merge_ctl.py`

**Interfaces:**
- Consumes: `merge_databases.run(folder, apply, yes, only, skip, out=print, ask=input, include_config=False, force=False, all_tables=False, main=None, create_missing_jobs=False) -> int`, `run_check(folder, out, main)`, `run_clean(folder, apply, yes, out, ask, force, main)`, `read_destination(dest_dir, explicit)`, `find_sources(incoming, dest)`, `hub_using(path)`, `open_by_another(path)`
- Produces: `parse_rows(text) -> list[dict]` (keys `source, table, read, copied, existing, conflicts, skipped`); `parse_unlinked(text) -> list[dict]` (keys `name, count, kind`); `read_map(folder) -> dict[str,int]`; `set_mapping(folder, name: str, contact_id: int) -> None`; `employee_contacts(main: str) -> list[dict]` (`id, name, active`); `main_info(folder, main: Optional[str]) -> dict`; `run_engine(fn_name, folder, **kw) -> dict` returning `{"code": int, "text": str}`

- [ ] **Step 1: Write the failing tests** — `deploy/manager/tests/test_merge_ctl.py`:

```python
from hub_manager import merge_ctl

REPORT = """MAIN DATABASE: Z:\\Database\\DBMS_be.accdb  (147 MB, last changed 2026-10-27 22:02)
PREVIEW (nothing was changed) - 2026-10-27 22:05

From CBF Timesheet.xlsm
  table                                 read   would be copied  already there  conflicts  not copied
  T_TimeSheetList                        273              220             47          5           1
      not copied: Frank is not linked to a person in Access (252 punches)
      not copied: Diana is not linked to a person in Access (22 punches)
      not copied: Sunil S. is not linked to a person in Access (1 lines)
  T_EmployeeClocking                    6410             2073           4337          0           0
  T_Contacts                                  note: nothing to compare
Total would be copied: 2293
"""


def test_parse_rows_reads_the_table_lines_and_remembers_the_source():
    rows = merge_ctl.parse_rows(REPORT)
    assert rows[0] == {"source": "CBF Timesheet.xlsm", "table": "T_TimeSheetList", "read": 273, "copied": 220, "existing": 47, "conflicts": 5, "skipped": 1}
    assert [r["table"] for r in rows] == ["T_TimeSheetList", "T_EmployeeClocking"]


def test_parse_unlinked_lists_each_name_once_with_the_biggest_count():
    got = merge_ctl.parse_unlinked(REPORT + "      not copied: Frank is not linked to a person in Access (10 lines)\n")
    assert {g["name"]: g["count"] for g in got} == {"Frank": 262, "Diana": 22, "Sunil S.": 1}


def test_employee_map_is_read_and_written_without_losing_lines(tmp_path):
    inc = tmp_path / "incoming"; inc.mkdir()
    (inc / "employee-map.csv").write_text("Frank,8\n", encoding="utf-8")
    merge_ctl.set_mapping(tmp_path, "Travor", 2048)
    merge_ctl.set_mapping(tmp_path, "frank", 9)                       # same name (any case) is replaced, not repeated
    assert merge_ctl.read_map(tmp_path) == {"frank": 9, "travor": 2048}
    assert (inc / "employee-map.csv").read_text(encoding="utf-8").count("\n") == 2


def test_set_mapping_rejects_nonsense(tmp_path):
    import pytest
    with pytest.raises(ValueError):
        merge_ctl.set_mapping(tmp_path, "", 5)
    with pytest.raises(ValueError):
        merge_ctl.set_mapping(tmp_path, "Frank", 0)


def test_run_engine_captures_the_printed_text_and_the_exit_code(tmp_path):
    def fake_run(folder, apply, yes, only, skip, out=print, **kw):
        out("hello"); out("world"); return 0
    got = merge_ctl.run_engine(fake_run, tmp_path, apply=False, yes=False, only=None, skip=None)
    assert got == {"code": 0, "text": "hello\nworld"}


def test_run_engine_turns_a_systemexit_message_into_text(tmp_path):
    def fake_run(folder, **kw):
        raise SystemExit("The tool could not find which database is the main one.")
    got = merge_ctl.run_engine(fake_run, tmp_path)
    assert got["code"] == 1 and "could not find" in got["text"]
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv\Scripts\python.exe -m pytest deploy/manager/tests/test_merge_ctl.py -q`
Expected: FAIL (`ModuleNotFoundError: hub_manager.merge_ctl`).

- [ ] **Step 3: Implement** — `deploy/manager/hub_manager/merge_ctl.py`:

```python
"""Merge screen: run the existing merge engine, capture its report, and turn it into tables, the unlinked-worker list and employee-map.csv."""
from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Callable, Optional

_ROW = re.compile(r"^\s{2}(\S+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$")
_FROM = re.compile(r"^From (.+)$")
_UNLINKED = re.compile(r"not copied: (.+?) is not linked to a person in Access \((\d+) (?:lines|punches)\)")


def parse_rows(text: str) -> list[dict]:
    rows, source = [], ""
    for line in text.splitlines():
        m = _FROM.match(line)
        if m:
            source = m.group(1).strip()
            continue
        m = _ROW.match(line)
        if m and not m.group(1).startswith("table"):
            rows.append({"source": source, "table": m.group(1), "read": int(m.group(2)), "copied": int(m.group(3)),
                         "existing": int(m.group(4)), "conflicts": int(m.group(5)), "skipped": int(m.group(6))})
    return rows


def parse_unlinked(text: str) -> list[dict]:
    """Workers the engine could not link, once each, with the largest number of lines/punches it reported."""
    best: dict[str, int] = {}
    for name, n in _UNLINKED.findall(text):
        best[name] = best.get(name, 0) + int(n)
    return [{"name": k, "count": v} for k, v in best.items()]


def _map_path(folder: Path) -> Path:
    return Path(folder) / "incoming" / "employee-map.csv"


def read_map(folder: Path) -> dict[str, int]:
    p = _map_path(folder)
    out: dict[str, int] = {}
    if p.is_file():
        for row in csv.reader(p.read_text(encoding="utf-8-sig").splitlines()):
            if len(row) >= 2 and row[0].strip() and row[1].strip().isdigit():
                out[row[0].strip().lower()] = int(row[1])
    return out


def set_mapping(folder: Path, name: str, contact_id: int) -> None:
    """Add or replace one line of incoming\\employee-map.csv (the file the engine reads to link a name to a contact)."""
    name = (name or "").strip()
    if not name:
        raise ValueError("A worker name is needed.")
    if int(contact_id) <= 0:
        raise ValueError("Choose a contact.")
    current = read_map(folder)
    current[name.lower()] = int(contact_id)
    p = _map_path(folder)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(f"{n},{i}\n" for n, i in current.items()), encoding="utf-8")


def employee_contacts(main: str) -> list[dict]:
    """Employee contacts of the main database, read-only, for the picker."""
    import pyodbc
    conn = pyodbc.connect(rf"Driver={{Microsoft Access Driver (*.mdb, *.accdb)}};Dbq={main};ReadOnly=1;")
    try:
        cur = conn.cursor()
        cur.execute("SELECT ID, [First Name], [Last Name], Active FROM T_Contacts WHERE [Contact Type] LIKE 'Employee%' ORDER BY [First Name], [Last Name]")
        return [{"id": r[0], "name": " ".join(x for x in (r[1], r[2]) if x), "active": bool(r[3])} for r in cur.fetchall()]
    finally:
        conn.close()


def run_engine(fn: Callable, folder: Path, **kw) -> dict:
    """Call a merge-engine function with its printing captured. Returns {"code", "text"}; a SystemExit message becomes text with code 1."""
    import inspect
    lines: list[str] = []
    out = lambda *a: lines.append(" ".join(str(x) for x in a))      # noqa: E731
    extra = {"ask": (lambda *_: "")} if "ask" in inspect.signature(fn).parameters else {}      # run_check takes no ask
    try:
        code = fn(Path(folder), out=out, **extra, **kw)
    except SystemExit as e:
        if e.code in (None, 0):
            code = 0
        else:
            lines.append(str(e.code))
            code = 1
    return {"code": int(code or 0), "text": "\n".join(lines)}


def main_info(folder: Path, main: Optional[str] = None) -> dict:
    """The main database the engine would use, its size, and whether the Hub or Access is using it."""
    import merge_databases as md
    try:
        path = md.read_destination(Path(folder) / "destination", main)
    except SystemExit as e:
        return {"ok": False, "message": str(e.code)}
    return {"ok": True, "path": str(path), "mb": round(path.stat().st_size / 1e6), "open_in_access": md.open_by_another(path), "hub_running": md.hub_using(path)}
```

- [ ] **Step 4: Run to verify it passes**

Run: `.venv\Scripts\python.exe -m pytest deploy/manager/tests/test_merge_ctl.py -q`
Expected: `7 passed`. If `test_parse_rows...` fails because a real report's columns are separated by more spaces than the regex expects, adjust `_ROW` using a line copied from a real report in `D:\Data Merge\reports\merge-preview-*.txt` and add that line to `REPORT`.

- [ ] **Step 5: Commit** (only if asked): `git add deploy/manager && git commit -m "feat(manager): merge controller"`

---

### Task 6: The API the page calls

**Files:**
- Create: `deploy/manager/hub_manager/api.py`, `deploy/manager/tests/test_api.py`

**Interfaces:**
- Consumes: Tasks 1, 2, 4, 5
- Produces: `class Api(folder: Path, emit: Callable[[dict], None], layout=None, admin: Callable[[], bool] = is_admin_default, relaunch: Callable[[list[str]], bool] = ...)` with methods (all return a dict with `ok: bool`, plus `message` and `details` when `ok` is false): `get_state()`, `update_start()`, `merge_info(main=None)`, `merge_preview(main=None, create_missing_jobs=False)`, `merge_apply(main=None)`, `merge_check(main=None)`, `merge_clean(main=None, apply=False)`, `merge_map(name, contact_id)`, `merge_contacts(main)`, `hub_service(action)` (`"stop"|"start"`), `keys_status()`, `keys_save(secret, pull)`, `open_folder(which)` (`"reports"|"incoming"|"logs"`). Long actions run in a thread and send events `{"type": "update"|"merge"|"keys", ...}` through `emit`.

- [ ] **Step 1: Write the failing tests** — `deploy/manager/tests/test_api.py`:

```python
import json
import threading
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from hub_manager.api import Api


def _pkg(folder, version="1.6.21"):
    pkg = folder / f"AccessHub-Update-{version}.hubpkg"
    with zipfile.ZipFile(pkg, "w") as z:
        z.writestr("manifest.json", json.dumps({"schema": 1, "product": "chicago-bifold-hub", "version": version, "min_version": "1.0.0",
                                                "description": "d", "created": "", "components": []}))
    return pkg


def _api(tmp_path, admin=True, installed="1.6.20", emitted=None, relaunched=None):
    lay = SimpleNamespace(version_file=tmp_path / "VERSION", history_log=tmp_path / "history.log", install_root=tmp_path, vendor=lambda n: tmp_path / n)
    lay.version_file.write_text(installed + "\n")
    return Api(tmp_path, (emitted if emitted is not None else []).append, layout=lay, admin=lambda: admin,
               relaunch=(relaunched if relaunched is not None else []).append or (lambda a: True))


def test_get_state_describes_the_package_and_the_installed_version(tmp_path):
    _pkg(tmp_path)
    s = _api(tmp_path).get_state()
    assert s["ok"] and s["installed"] == "1.6.20" and s["package"]["version"] == "1.6.21" and s["can_update"] is True and s["is_admin"] is True


def test_get_state_says_why_an_update_is_blocked(tmp_path):
    _pkg(tmp_path, "1.6.10")
    s = _api(tmp_path).get_state()
    assert s["can_update"] is False and "older" in s["blocker"]


def test_every_method_turns_an_exception_into_a_message(tmp_path):
    api = _api(tmp_path)
    r = api.merge_contacts(str(tmp_path / "missing.accdb"))
    assert r["ok"] is False and r["message"] and "details" in r


def test_update_when_not_admin_stages_and_relaunches_elevated(tmp_path, monkeypatch):
    monkeypatch.setenv("PUBLIC", str(tmp_path / "pub"))
    _pkg(tmp_path)
    relaunched = []
    api = _api(tmp_path, admin=False, relaunched=relaunched)
    api._relaunch = lambda args: relaunched.append(args) or True
    r = api.update_start()
    assert r == {"ok": True, "relaunched": True}
    assert relaunched[0][0] == "--apply" and Path(relaunched[0][1]).parent == tmp_path / "pub" / "AccessHubUpdate"


def test_update_as_admin_runs_in_a_thread_and_emits_events(tmp_path, monkeypatch):
    _pkg(tmp_path)
    events, done = [], threading.Event()
    api = _api(tmp_path, emitted=events)
    monkeypatch.setattr("hub_manager.update_ctl.run_update",
                        lambda pkg, layout, emit, apply=None: (emit({"step": "verify", "state": "ok", "detail": ""}), {"ok": True, "from": "1.6.20", "to": "1.6.21", "message": "m", "rolled_back": False, "log": "l"})[1])
    orig = api._emit
    api._emit = lambda e: (orig(e), done.set() if e.get("type") == "update" and e.get("final") else None)
    assert api.update_start(apply_path=str(tmp_path / "AccessHub-Update-1.6.21.hubpkg")) == {"ok": True, "started": True}
    assert done.wait(5)
    assert events[0] == {"type": "update", "step": "verify", "state": "ok", "detail": ""} and events[-1]["final"] is True and events[-1]["result"]["to"] == "1.6.21"


def test_keys_screen_needs_admin_before_any_value_is_typed(tmp_path):
    r = _api(tmp_path, admin=False).keys_save("a" * 64, "b" * 64)
    assert r["ok"] is False and r.get("needs_admin") is True


def test_keys_save_writes_hub_env_and_reports_no_values(tmp_path, monkeypatch):
    env = tmp_path / "hub.env"; env.write_text("A=1\n")
    monkeypatch.setattr("hub_manager.envfile.find_env_file", lambda *a, **k: env)
    api = _api(tmp_path)
    monkeypatch.setattr(api, "_restart_hub", lambda: {"ok": True, "healthy": True})
    r = api.keys_save("a" * 64, "b" * 64)
    assert r["ok"] and "a" * 64 not in json.dumps(r) and "FOLLOWUP_SECRET=" + "a" * 64 in env.read_text()
    assert api.keys_status()["keys"] == {"FOLLOWUP_SECRET": True, "FOLLOWUP_PULL_KEY": True}


def test_merge_apply_refuses_while_the_hub_is_running(tmp_path, monkeypatch):
    api = _api(tmp_path)
    monkeypatch.setattr("hub_manager.merge_ctl.main_info", lambda folder, main=None: {"ok": True, "path": "x", "mb": 1, "open_in_access": False, "hub_running": True})
    r = api.merge_apply()
    assert r["ok"] is False and r["code"] == "hub_running"
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv\Scripts\python.exe -m pytest deploy/manager/tests/test_api.py -q`
Expected: FAIL (`ModuleNotFoundError: hub_manager.api`).

- [ ] **Step 3: Implement** — `deploy/manager/hub_manager/api.py`:

```python
"""Everything the window can ask for. Each public method returns a dict with ok; an exception becomes {ok: False, message, details}."""
from __future__ import annotations

import functools
import os
import subprocess
import threading
import traceback
from pathlib import Path
from typing import Callable, Optional

from hub_manager import envfile, merge_ctl, paths, update_ctl


def _safe(fn):
    @functools.wraps(fn)
    def wrapper(self, *a, **kw):
        try:
            return fn(self, *a, **kw)
        except Exception as e:  # noqa: BLE001 - the page shows the message; the trace is behind "Copy details"
            return {"ok": False, "message": str(e) or e.__class__.__name__, "details": traceback.format_exc()}
    return wrapper


class Api:
    def __init__(self, folder: Path, emit: Callable[[dict], None], layout=None, admin: Optional[Callable[[], bool]] = None,
                 relaunch: Optional[Callable[[list], bool]] = None):
        from hub_manager import shell
        from hub_update.paths import InstallLayout
        self.folder = Path(folder)
        self._emit = emit
        self.layout = layout or InstallLayout.default()
        self._admin = admin or shell.is_admin
        self._relaunch = relaunch or shell.relaunch_elevated

    # ── state ──
    @_safe
    def get_state(self):
        from hub_update.version import read_installed
        installed = read_installed(self.layout.version_file)
        pkg = update_ctl.find_package(self.folder)
        info = update_ctl.read_package_info(pkg) if pkg else None
        blocker = update_ctl.check_can_update(info, installed) if info else "No update file (.hubpkg) was found next to this program."
        return {"ok": True, "installed": installed, "is_admin": bool(self._admin()), "can_update": blocker is None, "blocker": blocker,
                "package": None if not info else {"version": info.version, "description": info.description, "checksum_ok": info.checksum_ok, "name": info.path.name}}

    # ── update ──
    @_safe
    def update_start(self, apply_path: Optional[str] = None):
        if not self._admin():
            pkg = update_ctl.find_package(self.folder)
            if not pkg:
                return {"ok": False, "message": "No update file (.hubpkg) was found next to this program."}
            staged = update_ctl.stage_package(pkg, paths.stage_dir())
            return {"ok": True, "relaunched": bool(self._relaunch(["--apply", str(staged)]))}
        pkg = Path(apply_path) if apply_path else update_ctl.find_package(self.folder)
        if not pkg:
            return {"ok": False, "message": "No update file (.hubpkg) was found."}

        def work():
            def ev(e):
                self._emit({"type": "update", **e})
            try:
                result = update_ctl.run_update(pkg, self.layout, ev)
            except Exception as e:  # noqa: BLE001
                result = {"ok": False, "message": str(e), "rolled_back": False, "from": "", "to": "", "log": str(self.layout.history_log)}
            self._emit({"type": "update", "final": True, "result": result})
        threading.Thread(target=work, daemon=True).start()
        return {"ok": True, "started": True}

    # ── merge ──
    def _main(self, main: Optional[str]) -> Optional[str]:
        return paths.to_unc(main) if main else None

    @_safe
    def merge_info(self, main: Optional[str] = None):
        return merge_ctl.main_info(self.folder, self._main(main))

    @_safe
    def merge_preview(self, main: Optional[str] = None, create_missing_jobs: bool = False):
        import merge_databases as md
        got = merge_ctl.run_engine(md.run, self.folder, apply=False, yes=False, only=None, skip=None, main=self._main(main), create_missing_jobs=create_missing_jobs)
        return {"ok": got["code"] == 0, **got, "rows": merge_ctl.parse_rows(got["text"]), "unlinked": merge_ctl.parse_unlinked(got["text"]),
                "mapping": merge_ctl.read_map(self.folder), "message": "" if got["code"] == 0 else got["text"].splitlines()[-1] if got["text"] else "The preview failed."}

    @_safe
    def merge_apply(self, main: Optional[str] = None):
        info = merge_ctl.main_info(self.folder, self._main(main))
        if not info.get("ok"):
            return {"ok": False, "message": info.get("message", "The main database was not found.")}
        if info["open_in_access"]:
            return {"ok": False, "code": "open_in_access", "message": "The main database is open in Access. Close it everywhere, then try again."}
        if info["hub_running"]:
            return {"ok": False, "code": "hub_running", "message": "The Hub is running and using this database. Stop the Hub first."}
        import merge_databases as md
        got = merge_ctl.run_engine(md.run, self.folder, apply=True, yes=True, only=None, skip=None, main=self._main(main))
        return {"ok": got["code"] == 0, **got, "rows": merge_ctl.parse_rows(got["text"]), "message": "" if got["code"] == 0 else "The merge reported a problem; read the report below."}

    @_safe
    def merge_check(self, main: Optional[str] = None):
        import merge_databases as md
        got = merge_ctl.run_engine(md.run_check, self.folder, main=self._main(main))
        return {"ok": got["code"] == 0, **got}

    @_safe
    def merge_clean(self, main: Optional[str] = None, apply: bool = False):
        import merge_databases as md
        got = merge_ctl.run_engine(md.run_clean, self.folder, apply=apply, yes=True, main=self._main(main))
        return {"ok": got["code"] == 0, **got}

    @_safe
    def merge_map(self, name: str, contact_id: int):
        merge_ctl.set_mapping(self.folder, name, int(contact_id))
        return {"ok": True, "mapping": merge_ctl.read_map(self.folder)}

    @_safe
    def merge_contacts(self, main: str):
        return {"ok": True, "contacts": merge_ctl.employee_contacts(self._main(main))}

    # ── Hub service ──
    def _restart_hub(self) -> dict:
        from hub_update import service
        nssm = self.layout.vendor("nssm.exe")
        service.stop(nssm, "ChicagoAccessHub"); service.wait_stopped(nssm, "ChicagoAccessHub")
        service.start(nssm, "ChicagoAccessHub")
        return {"ok": True, "healthy": service.wait_healthy("http://localhost:8000/health", 90.0)}

    @_safe
    def hub_service(self, action: str):
        if not self._admin():
            return {"ok": False, "needs_admin": True, "message": "This needs administrator rights."}
        from hub_update import service
        nssm = self.layout.vendor("nssm.exe")
        if action == "stop":
            service.stop(nssm, "ChicagoAccessHub"); service.wait_stopped(nssm, "ChicagoAccessHub")
            return {"ok": True}
        if action == "start":
            service.start(nssm, "ChicagoAccessHub")
            return {"ok": True, "healthy": service.wait_healthy("http://localhost:8000/health", 90.0)}
        return {"ok": False, "message": f"Unknown action {action!r}."}

    # ── follow-up keys ──
    @_safe
    def keys_status(self):
        env = envfile.find_env_file()
        return {"ok": True, "found": env is not None, "is_admin": bool(self._admin()), "keys": envfile.key_status(env) if env else {k: False for k in envfile.KEYS}}

    @_safe
    def keys_save(self, secret: str, pull: str):
        if not self._admin():
            return {"ok": False, "needs_admin": True, "message": "Saving the keys needs administrator rights."}
        env = envfile.find_env_file()
        if env is None:
            return {"ok": False, "message": "hub.env was not found. Is the Access Hub installed on this PC?"}
        bak = envfile.write_keys(env, secret, pull)
        res = self._restart_hub()
        return {"ok": True, "backup": str(bak), "healthy": res.get("healthy", False)}

    # ── folders ──
    @_safe
    def open_folder(self, which: str):
        target = {"reports": self.folder / "reports", "incoming": self.folder / "incoming",
                  "logs": Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Chicago BiFold Access Hub" / "logs"}.get(which)
        if target is None:
            return {"ok": False, "message": "Unknown folder."}
        target.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["explorer", str(target)])
        return {"ok": True}
```

- [ ] **Step 4: Run to verify it passes**

Run: `.venv\Scripts\python.exe -m pytest deploy/manager/tests -q`
Expected: all pass. Two test helpers in `_api` use `relaunch=...`; if the odd `or` expression there is a problem, replace it with `relaunch=lambda a: (relaunched.append(a), True)[1]` after creating `relaunched = relaunched if relaunched is not None else []`.

- [ ] **Step 5: Commit** (only if asked): `git add deploy/manager && git commit -m "feat(manager): API for the window"`

---

### Task 7: Shell: elevation, WebView2 check, window, fallback, entry point

**Files:**
- Create: `deploy/manager/hub_manager/shell.py`, `deploy/manager/tests/test_shell.py`

**Interfaces:**
- Produces: `is_admin() -> bool`; `relaunch_elevated(args: list[str]) -> bool`; `webview2_installed(reader=None) -> bool`; `parse_args(argv) -> argparse.Namespace` (`--apply PATH`, `--screen {update,merge,keys}`, `--selftest`); `base_folder() -> Path`; `main(argv=None) -> int`

- [ ] **Step 1: Write the failing tests** — `deploy/manager/tests/test_shell.py`:

```python
from hub_manager import shell


def test_parse_args():
    a = shell.parse_args(["--apply", r"C:\x\p.hubpkg"])
    assert a.apply == r"C:\x\p.hubpkg" and a.screen is None and a.selftest is False
    assert shell.parse_args(["--screen", "keys"]).screen == "keys"
    assert shell.parse_args(["--selftest"]).selftest is True


def test_webview2_detection_uses_the_registry_value():
    assert shell.webview2_installed(reader=lambda: "156.0.1") is True
    assert shell.webview2_installed(reader=lambda: None) is False
    assert shell.webview2_installed(reader=lambda: "0.0.0.0") is False


def test_selftest_checks_the_pieces_without_opening_a_window(capsys):
    code = shell.main(["--selftest"])
    out = capsys.readouterr().out
    assert code == 0 and '"ui_assets": true' in out and '"hub_update": true' in out and '"merge_engine": true' in out
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv\Scripts\python.exe -m pytest deploy/manager/tests/test_shell.py -q`
Expected: FAIL (`ModuleNotFoundError: hub_manager.shell`).

- [ ] **Step 3: Implement** — `deploy/manager/hub_manager/shell.py`:

```python
"""The program around the pieces: elevation, the window, the fallback, and the command line (--apply, --screen, --selftest)."""
from __future__ import annotations

import argparse
import ctypes
import json
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

from hub_manager import __version__


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def relaunch_elevated(args: list) -> bool:
    """Start this program again with administrator rights (one UAC prompt). The caller closes its own window afterwards."""
    if getattr(sys, "frozen", False):
        exe, params = sys.executable, subprocess.list2cmdline(list(args))
    else:
        exe, params = sys.executable, subprocess.list2cmdline([str(Path(__file__).resolve().parents[1] / "run_manager.py"), *args])
    return ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1) > 32


def _registry_version() -> Optional[str]:
    try:
        import winreg
        guid = r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
        for hive, path in ((winreg.HKEY_LOCAL_MACHINE, guid), (winreg.HKEY_CURRENT_USER, guid.replace("WOW6432Node\\", ""))):
            try:
                with winreg.OpenKey(hive, path) as k:
                    return str(winreg.QueryValueEx(k, "pv")[0])
            except OSError:
                continue
    except Exception:  # noqa: BLE001
        pass
    return None


def webview2_installed(reader: Optional[Callable[[], Optional[str]]] = None) -> bool:
    v = (reader or _registry_version)()
    return bool(v) and v != "0.0.0.0"


def base_folder() -> Path:
    return Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]


def ui_folder() -> Path:
    bundle = getattr(sys, "_MEIPASS", None)
    return (Path(bundle) / "hub_manager" / "ui") if bundle else Path(__file__).resolve().parent / "ui"


def parse_args(argv):
    ap = argparse.ArgumentParser(prog="AccessHub-Manager")
    ap.add_argument("--apply", help="apply this update package straight away (used for the elevated restart)")
    ap.add_argument("--screen", choices=("update", "merge", "keys"), help="open on this screen")
    ap.add_argument("--selftest", action="store_true", help="check that the program's parts are present, then exit")
    return ap.parse_args(argv)


def selftest() -> int:
    result = {"version": __version__, "ui_assets": all((ui_folder() / n).is_file() for n in ("index.html", "app.css", "app.js", "logo.png"))}
    for key, mod in (("hub_update", "hub_update.orchestrator"), ("merge_engine", "merge_databases"), ("pyodbc", "pyodbc"), ("webview", "webview")):
        try:
            __import__(mod)
            result[key] = True
        except Exception as e:  # noqa: BLE001
            result[key] = False
            result[key + "_error"] = str(e)
    result["webview2"] = webview2_installed()
    print(json.dumps(result))
    return 0 if all(result[k] for k in ("ui_assets", "hub_update", "merge_engine")) else 1


def _fallback_update(folder: Path, auto_apply: Optional[str]) -> int:
    """A plain window that can still run the update when WebView2 is not available."""
    import tkinter as tk
    from tkinter import messagebox, scrolledtext
    from hub_manager.api import Api
    root = tk.Tk(); root.title("Chicago BiFold Access Hub - Update"); root.geometry("620x420")
    log = scrolledtext.ScrolledText(root, state="disabled", font=("Consolas", 10)); log.pack(fill="both", expand=True, padx=10, pady=10)

    def add(text: str):
        log.configure(state="normal"); log.insert("end", text + "\n"); log.configure(state="disabled"); log.see("end")

    def emit(e: dict):
        if e.get("final"):
            r = e["result"]; add(r["message"]); messagebox.showinfo("Update", r["message"]) if r["ok"] else messagebox.showerror("Update", r["message"])
        else:
            add(f"{e['step']}: {e['state']} {e.get('detail', '')}")

    api = Api(folder, lambda e: root.after(0, emit, e))
    st = api.get_state()
    add(f"Installed {st.get('installed')}; update {((st.get('package') or {}).get('version'))}. {st.get('blocker') or ''}")
    tk.Button(root, text="Update now", state="normal" if st.get("can_update") else "disabled", command=lambda: add(str(api.update_start(auto_apply)))).pack(pady=6)
    if auto_apply and st.get("can_update"):
        root.after(300, lambda: api.update_start(auto_apply))
    root.mainloop()
    return 0


def main(argv=None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.selftest:
        return selftest()
    folder = base_folder()
    if not webview2_installed():
        return _fallback_update(folder, args.apply)
    import webview
    from hub_manager.api import Api
    holder: dict = {}

    def emit(event: dict) -> None:
        w = holder.get("w")
        if w is not None:
            w.evaluate_js(f"window.onManagerEvent({json.dumps(event)})")

    api = Api(folder, emit)
    start = "update" if args.apply else (args.screen or "update")
    window = webview.create_window("Chicago BiFold Access Hub Manager", str(ui_folder() / "index.html"), js_api=api, width=1040, height=720, min_size=(860, 600))
    holder["w"] = window

    def on_loaded():
        window.evaluate_js(f"window.startScreen({json.dumps(start)})")
        if args.apply and is_admin():
            api.update_start(apply_path=args.apply)

    window.events.loaded += on_loaded
    webview.start(gui="edgechromium")
    return 0
```

Also create `deploy/manager/run_manager.py` (used by the dev-mode relaunch and by PyInstaller as the entry script):

```python
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
for p in (HERE, REPO / "deploy" / "installer", REPO / "deploy" / "database-changes", REPO / "access-hub", REPO):
    sys.path.insert(0, str(p))

from hub_manager.shell import main  # noqa: E402

raise SystemExit(main())
```

Because `selftest` checks the UI assets, create empty placeholder files now so this task's test passes; Task 8 fills them: `touch` `hub_manager/ui/index.html`, `app.css`, `app.js` and copy `access-hub/static/logo.png` to `hub_manager/ui/logo.png`.

- [ ] **Step 4: Run to verify it passes**

Run: `.venv\Scripts\python.exe -m pip install pywebview` then `.venv\Scripts\python.exe -m pytest deploy/manager/tests -q`
Expected: all pass (selftest needs `webview` importable only for the `webview` key, which is not part of the exit-code check).

- [ ] **Step 5: Commit** (only if asked): `git add deploy/manager && git commit -m "feat(manager): shell, elevation and entry point"`

---

### Task 8: The window (HTML, CSS, JS)

**Files:**
- Create (replace the placeholders): `deploy/manager/hub_manager/ui/index.html`, `deploy/manager/hub_manager/ui/app.css`, `deploy/manager/hub_manager/ui/app.js`
- Create: `deploy/manager/tests/test_ui_files.py`

**Interfaces:**
- Consumes: `window.pywebview.api.<method>` of Task 6; events `window.onManagerEvent(event)`; `window.startScreen(name)`
- Produces: three screens `#screen-update`, `#screen-merge`, `#screen-keys`; a mock bridge used when opened in a normal browser (`window.pywebview` missing) so the page can be checked with the browser tools.

- [ ] **Step 1: Write the failing test** — `deploy/manager/tests/test_ui_files.py`:

```python
import re
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "hub_manager" / "ui"


def test_the_page_has_the_three_screens_and_the_hooks_the_shell_calls():
    html = (UI / "index.html").read_text(encoding="utf-8")
    js = (UI / "app.js").read_text(encoding="utf-8")
    for sid in ("screen-update", "screen-merge", "screen-keys"):
        assert f'id="{sid}"' in html
    assert "window.onManagerEvent" in js and "window.startScreen" in js


def test_every_api_method_the_page_calls_exists():
    from hub_manager.api import Api
    js = (UI / "app.js").read_text(encoding="utf-8")
    called = set(re.findall(r"api\(\s*['\"](\w+)['\"]", js))
    assert called and called <= {m for m in dir(Api) if not m.startswith("_")}, called - {m for m in dir(Api) if not m.startswith("_")}


def test_the_page_pulls_nothing_from_the_internet():
    for name in ("index.html", "app.css", "app.js"):
        assert not re.search(r"https?://", (UI / name).read_text(encoding="utf-8")), name
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv\Scripts\python.exe -m pytest deploy/manager/tests/test_ui_files.py -q`
Expected: FAIL (the placeholder files are empty).

- [ ] **Step 3: Implement** — `index.html`:

```html
<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Chicago BiFold Access Hub Manager</title><link rel="stylesheet" href="app.css"></head>
<body>
<aside class="side">
  <img src="logo.png" alt="Chicago BiFold" class="logo">
  <nav>
    <button data-go="update" class="nav on">Update</button>
    <button data-go="merge" class="nav">Merge data</button>
    <button data-go="keys" class="nav">Follow-up keys</button>
  </nav>
  <div class="ver" id="ver"></div>
</aside>
<main>
  <section id="screen-update" class="screen on">
    <h1>Update the Access Hub</h1>
    <div class="card" id="upd-summary">Loading...</div>
    <div class="card" id="upd-steps" hidden><ol id="upd-list"></ol><div class="bar"><div id="upd-bar"></div></div></div>
    <div class="card result" id="upd-result" hidden></div>
    <div class="row"><button class="primary" id="upd-go" disabled>Update now</button><button id="upd-dash" hidden>Open dashboard</button><button class="ghost" id="upd-copy" hidden>Copy details</button></div>
  </section>

  <section id="screen-merge" class="screen">
    <h1>Merge data</h1>
    <div class="card"><h2>1. Main database</h2><div class="row"><input id="m-main" placeholder="Path of the main database (.accdb)"><button id="m-info">Check it</button></div><div id="m-info-out" class="hint"></div></div>
    <div class="card"><h2>2. Preview</h2><p class="hint">Reads the files in <b>incoming</b> and shows what would be copied. Nothing is changed.</p><div class="row"><button id="m-preview">Preview</button><button class="ghost" id="m-incoming">Open incoming folder</button></div><div id="m-table"></div><div id="m-unlinked"></div></div>
    <div class="card"><h2>3. Apply</h2><p class="hint">A backup is made first. The Hub must be stopped and Access closed.</p><div class="row"><button class="primary" id="m-apply" disabled>Apply the merge</button><button id="m-check">Check main database</button><button id="m-clean">Tidy project rows</button><button class="ghost" id="m-reports">Open reports folder</button></div><div id="m-hub" class="hint"></div><pre id="m-out" hidden></pre></div>
  </section>

  <section id="screen-keys" class="screen">
    <h1>Follow-up page keys</h1>
    <div class="card"><div id="k-status">Loading...</div>
      <div id="k-form" hidden><label>FOLLOWUP_SECRET<input id="k-secret" type="password" autocomplete="off"></label><label>FOLLOWUP_PULL_KEY<input id="k-pull" type="password" autocomplete="off"></label>
      <div class="row"><button class="primary" id="k-save">Save and restart the Hub</button></div></div>
      <div id="k-admin" hidden><p>Saving the keys needs administrator rights.</p><button class="primary" id="k-elevate">Continue as administrator</button></div>
      <div id="k-out" class="hint"></div></div>
  </section>
  <div id="toast" hidden></div>
</main>
<script src="app.js"></script></body></html>
```

`app.css`:

```css
:root{--navy:#1f3b63;--red:#b3202a;--bg:#f4f7fb;--card:#fff;--ink:#1e293b;--mut:#64748b;--line:#dbe4f0;--ok:#16794a;--bad:#b3202a}
@media (prefers-color-scheme:dark){:root{--bg:#0f172a;--card:#1e293b;--ink:#e2e8f0;--mut:#94a3b8;--line:#334155}}
*{box-sizing:border-box}body{margin:0;display:flex;height:100vh;background:var(--bg);color:var(--ink);font:14px/1.5 "Segoe UI",system-ui,sans-serif}
.side{width:210px;background:var(--navy);color:#fff;padding:20px 14px;display:flex;flex-direction:column;gap:18px}.logo{width:160px;background:#fff;border-radius:8px;padding:8px}
.nav{display:block;width:100%;text-align:left;background:none;border:0;color:#c7d2e0;padding:10px 12px;border-radius:8px;font:inherit;cursor:pointer}.nav.on,.nav:hover{background:rgba(255,255,255,.14);color:#fff}.ver{margin-top:auto;font-size:12px;color:#9fb0c8}
main{flex:1;overflow:auto;padding:26px 34px}.screen{display:none;max-width:820px}.screen.on{display:block}h1{margin:0 0 16px;font-size:22px;color:var(--navy)}h2{margin:0 0 8px;font-size:15px}@media (prefers-color-scheme:dark){h1{color:#e2e8f0}}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px;margin-bottom:14px}.row{display:flex;gap:10px;flex-wrap:wrap;margin-top:10px;align-items:center}.hint{color:var(--mut);font-size:13px;margin-top:6px}
button{font:inherit;border:1px solid var(--line);background:var(--card);color:var(--ink);padding:8px 14px;border-radius:8px;cursor:pointer}button.primary{background:var(--navy);border-color:var(--navy);color:#fff}button.ghost{background:none}button:disabled{opacity:.5;cursor:default}
input{font:inherit;padding:8px 10px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink);min-width:280px;flex:1}label{display:block;margin-bottom:10px;font-weight:600}label input{display:block;margin-top:4px;width:100%}
table{border-collapse:collapse;width:100%;margin-top:10px;font-size:13px}th,td{border-bottom:1px solid var(--line);padding:6px 8px;text-align:right}th:first-child,td:first-child{text-align:left}
ol{margin:0 0 12px;padding-left:20px}li{margin:3px 0;color:var(--mut)}li.running{color:var(--ink);font-weight:600}li.ok{color:var(--ok)}li.error{color:var(--bad);font-weight:600}.bar{height:8px;background:var(--line);border-radius:6px;overflow:hidden}.bar div{height:100%;width:0;background:var(--navy);transition:width .3s}
.result.ok{border-color:var(--ok)}.result.bad{border-color:var(--bad)}pre{white-space:pre-wrap;background:var(--bg);padding:10px;border-radius:8px;max-height:260px;overflow:auto;font-size:12px}
#toast{position:fixed;bottom:18px;right:18px;background:var(--navy);color:#fff;padding:10px 16px;border-radius:8px}
```

`app.js`:

```js
(function () {
  "use strict";
  var STEPS = [["verify", "Check the update file"], ["backup", "Make a backup"], ["stop", "Stop the Hub"], ["apply", "Copy the new files"], ["migrate", "Update the data"], ["start", "Start the Hub"], ["health", "Check the Hub is healthy"]];
  var $ = function (id) { return document.getElementById(id); };
  var state = {}, details = "";

  // The real bridge (pywebview) or, in a normal browser, a mock so the page can be viewed and tested.
  function api(name) {
    var args = Array.prototype.slice.call(arguments, 1);
    if (window.pywebview && window.pywebview.api) return window.pywebview.api[name].apply(null, args);
    return Promise.resolve(MOCK[name] ? MOCK[name].apply(null, args) : { ok: true });
  }
  var MOCK = {
    get_state: function () { return { ok: true, installed: "1.6.20", is_admin: true, can_update: true, blocker: null, package: { version: "1.6.21", description: "Demo update", checksum_ok: true, name: "AccessHub-Update-1.6.21.hubpkg" } }; },
    update_start: function () { var i = 0; var t = setInterval(function () { var s = STEPS[i++]; if (!s) { clearInterval(t); window.onManagerEvent({ type: "update", final: true, result: { ok: true, from: "1.6.20", to: "1.6.21", message: "Updated 1.6.20 -> 1.6.21", log: "history.log" } }); return; } window.onManagerEvent({ type: "update", step: s[0], state: "running" }); window.onManagerEvent({ type: "update", step: s[0], state: "ok" }); }, 350); return { ok: true, started: true }; },
    keys_status: function () { return { ok: true, found: true, is_admin: true, keys: { FOLLOWUP_SECRET: false, FOLLOWUP_PULL_KEY: false } }; }
  };

  function toast(msg) { var t = $("toast"); t.textContent = msg; t.hidden = false; setTimeout(function () { t.hidden = true; }, 3500); }
  function fail(r) { details = (r && (r.details || r.message)) || ""; toast((r && r.message) || "Something went wrong."); }

  function show(name) {
    document.querySelectorAll(".screen").forEach(function (s) { s.classList.toggle("on", s.id === "screen-" + name); });
    document.querySelectorAll(".nav").forEach(function (b) { b.classList.toggle("on", b.dataset.go === name); });
    if (name === "keys") loadKeys();
  }
  window.startScreen = function (name) { show(name); loadState(); };
  document.querySelectorAll(".nav").forEach(function (b) { b.addEventListener("click", function () { show(b.dataset.go); }); });

  // ── Update ──
  function loadState() {
    api("get_state").then(function (s) {
      state = s;
      if (!s.ok) { $("upd-summary").textContent = s.message; return; }
      $("ver").textContent = "Installed " + s.installed;
      var p = s.package;
      $("upd-summary").innerHTML = p ? "<b>Installed:</b> " + s.installed + " &nbsp; <b>This update:</b> " + p.version + (p.description ? "<div class='hint'>" + esc(p.description) + "</div>" : "") + (s.blocker ? "<div class='hint' style='color:var(--bad)'>" + esc(s.blocker) + "</div>" : "")
        : esc(s.blocker || "No update file found.");
      $("upd-go").disabled = !s.can_update;
    });
  }
  function esc(t) { var d = document.createElement("div"); d.textContent = t == null ? "" : t; return d.innerHTML; }
  function drawSteps() { $("upd-list").innerHTML = STEPS.map(function (s) { return '<li id="st-' + s[0] + '">' + s[1] + "</li>"; }).join(""); $("upd-bar").style.width = "0"; }
  $("upd-go").addEventListener("click", function () {
    if (!confirm("The Hub stops for about a minute while it updates. Continue?")) return;
    $("upd-steps").hidden = false; $("upd-result").hidden = true; drawSteps(); $("upd-go").disabled = true;
    api("update_start").then(function (r) { if (!r.ok) { fail(r); $("upd-go").disabled = false; } else if (r.relaunched) { toast("Continuing as administrator..."); } });
  });
  $("upd-dash").addEventListener("click", function () { window.open("http://localhost:8000/dashboard"); });
  $("upd-copy").addEventListener("click", function () { navigator.clipboard.writeText(details).then(function () { toast("Details copied."); }); });

  window.onManagerEvent = function (e) {
    if (e.type !== "update") return;
    if (e.final) {
      var r = e.result; $("upd-steps").hidden = false; $("upd-result").hidden = false;
      $("upd-result").className = "card result " + (r.ok ? "ok" : "bad");
      $("upd-result").innerHTML = "<h2>" + (r.ok ? "Update complete" : (r.rolled_back ? "The update failed and the previous version was restored" : "The update did not complete")) + "</h2>" + esc(r.message) + (r.log ? "<div class='hint'>Log: " + esc(r.log) + "</div>" : "");
      details = r.message + "\n" + (r.log || ""); $("upd-copy").hidden = false; $("upd-dash").hidden = !r.ok; $("upd-go").disabled = r.ok;
      if (r.ok) $("upd-bar").style.width = "100%"; return;
    }
    var li = $("st-" + e.step); if (!li) return;
    li.className = e.state; if (e.state === "ok") { var done = document.querySelectorAll("#upd-list li.ok").length; $("upd-bar").style.width = Math.round(100 * done / STEPS.length) + "%"; }
    if (e.state === "error") details += e.step + ": " + (e.detail || "") + "\n";
  };

  // ── Merge ──
  function main() { return $("m-main").value.trim() || null; }
  $("m-info").addEventListener("click", function () { api("merge_info", main()).then(function (r) { $("m-info-out").textContent = r.ok ? (r.path + " (" + r.mb + " MB)" + (r.open_in_access ? " - open in Access" : "") + (r.hub_running ? " - the Hub is using it" : "")) : r.message; if (r.ok && !$("m-main").value) $("m-main").value = r.path; $("m-hub").textContent = r.hub_running ? "The Hub is running. Stop it before applying." : ""; }); });
  function table(rows) { if (!rows || !rows.length) return ""; return "<table><tr><th>Table</th><th>Read</th><th>To copy</th><th>Already there</th><th>Conflicts</th><th>Not copied</th></tr>" + rows.map(function (r) { return "<tr><td>" + esc(r.table) + "</td><td>" + r.read + "</td><td>" + r.copied + "</td><td>" + r.existing + "</td><td>" + r.conflicts + "</td><td>" + r.skipped + "</td></tr>"; }).join("") + "</table>"; }
  $("m-preview").addEventListener("click", function () {
    $("m-table").textContent = "Reading..."; $("m-unlinked").innerHTML = "";
    api("merge_preview", main()).then(function (r) {
      if (!r.ok) { $("m-table").textContent = r.message || "The preview failed."; fail(r); return; }
      $("m-table").innerHTML = table(r.rows); $("m-apply").disabled = false;
      if (r.unlinked && r.unlinked.length) {
        $("m-unlinked").innerHTML = "<h2>Workers that could not be linked</h2>" + r.unlinked.map(function (u) { return "<div class='row'><b>" + esc(u.name) + "</b> (" + u.count + ") <button data-name='" + esc(u.name) + "' class='pick'>Choose contact</button></div>"; }).join("");
        document.querySelectorAll(".pick").forEach(function (b) { b.addEventListener("click", function () { pickContact(b.dataset.name); }); });
      }
    });
  });
  function pickContact(name) {
    api("merge_contacts", main() || "").then(function (r) {
      if (!r.ok) return fail(r);
      var id = prompt("Contact for " + name + ":\n" + r.contacts.map(function (c) { return c.id + "  " + c.name + (c.active ? "" : " (inactive)"); }).join("\n") + "\n\nType the contact ID:");
      if (id && /^\d+$/.test(id)) api("merge_map", name, parseInt(id, 10)).then(function (m) { m.ok ? toast("Saved. Run the preview again.") : fail(m); });
    });
  }
  $("m-apply").addEventListener("click", function () {
    if (!confirm("Copy these rows into the main database now? A backup is made first.")) return;
    api("merge_apply", main()).then(function (r) { $("m-out").hidden = false; $("m-out").textContent = r.text || r.message; if (!r.ok) { fail(r); $("m-hub").textContent = r.message || ""; } else toast("Merge finished."); });
  });
  $("m-check").addEventListener("click", function () { api("merge_check", main()).then(function (r) { $("m-out").hidden = false; $("m-out").textContent = r.text || r.message; }); });
  $("m-clean").addEventListener("click", function () { api("merge_clean", main(), false).then(function (r) { $("m-out").hidden = false; $("m-out").textContent = r.text || r.message; if (r.ok && /can be removed/.test(r.text) && confirm("Remove these repeated rows now? A backup is made first.")) api("merge_clean", main(), true).then(function (a) { $("m-out").textContent = a.text || a.message; }); }); });
  $("m-reports").addEventListener("click", function () { api("open_folder", "reports"); });
  $("m-incoming").addEventListener("click", function () { api("open_folder", "incoming"); });

  // ── Keys ──
  function loadKeys() {
    api("keys_status").then(function (r) {
      if (!r.ok) return fail(r);
      $("k-status").innerHTML = r.found ? "FOLLOWUP_SECRET: <b>" + (r.keys.FOLLOWUP_SECRET ? "set" : "missing") + "</b> &nbsp; FOLLOWUP_PULL_KEY: <b>" + (r.keys.FOLLOWUP_PULL_KEY ? "set" : "missing") + "</b>" : "hub.env was not found. Is the Access Hub installed on this PC?";
      $("k-form").hidden = !(r.found && r.is_admin); $("k-admin").hidden = !(r.found && !r.is_admin);
    });
  }
  $("k-elevate").addEventListener("click", function () { api("relaunch_for_keys"); });
  $("k-save").addEventListener("click", function () {
    if (!confirm("Save the keys and restart the Hub (about a minute)?")) return;
    api("keys_save", $("k-secret").value, $("k-pull").value).then(function (r) {
      $("k-secret").value = ""; $("k-pull").value = "";
      if (!r.ok) return fail(r);
      $("k-out").textContent = "Saved. The old file is kept as hub.env.bak. " + (r.healthy ? "The Hub is running again." : "The Hub did not come back; start it from Services (ChicagoAccessHub).");
      loadKeys();
    });
  });

  loadState();
})();
```

Add the missing API method used by the keys screen to `api.py`:

```python
    @_safe
    def relaunch_for_keys(self):
        return {"ok": True, "relaunched": bool(self._relaunch(["--screen", "keys"]))}
```

and add `relaunch_for_keys` to a quick test in `test_api.py`:

```python
def test_relaunch_for_keys_opens_the_keys_screen_elevated(tmp_path):
    seen = []
    api = _api(tmp_path, admin=False)
    api._relaunch = lambda args: seen.append(args) or True
    assert api.relaunch_for_keys() == {"ok": True, "relaunched": True} and seen == [["--screen", "keys"]]
```

- [ ] **Step 4: Run to verify it passes**

Run: `.venv\Scripts\python.exe -m pytest deploy/manager/tests -q`
Expected: all pass. Then view the page: serve `deploy/manager/hub_manager/ui` with `python -m http.server 8400` from that folder, open `http://localhost:8400/index.html` in the browser pane (the mock bridge answers), click "Update now" and check the steps tick to 100%, the Merge and Keys tabs render, and light/dark both read well (`resize_window` with `colorScheme`).

- [ ] **Step 5: Commit** (only if asked): `git add deploy/manager && git commit -m "feat(manager): the window"`

---

### Task 9: Build the exe and smoke-test it

**Files:**
- Create: `deploy/manager/manager.spec`, `deploy/manager/build.ps1`, `.claude/pkg_manager_smoke.py`
- Modify: `deploy/installer/requirements` — none; add `pywebview` to `access-hub/requirements-build.txt` if that file exists, else to `deploy/manager/requirements.txt` (create it with the single line `pywebview>=5.0`)

**Interfaces:**
- Produces: `dist\AccessHub-Manager.exe` (one-file, windowed, not elevated); `AccessHub-Manager.exe --selftest` prints JSON and exits 0.

- [ ] **Step 1: Write the smoke test** — `.claude/pkg_manager_smoke.py`:

```python
"""Smoke test of the built AccessHub-Manager.exe: --selftest only (the window itself is checked by hand). Touches nothing real."""
import json, subprocess, sys
from pathlib import Path

EXE = Path(__file__).resolve().parent.parent / "dist" / "AccessHub-Manager.exe"
res = []


def check(name, ok, detail=""):
    res.append(bool(ok)); print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail else ""), flush=True)


check("exe exists", EXE.exists(), str(EXE))
p = subprocess.run([str(EXE), "--selftest"], capture_output=True, text=True, timeout=120)
check("selftest exits 0", p.returncode == 0, p.stderr[-300:])
info = json.loads(p.stdout.strip().splitlines()[-1]) if p.stdout.strip() else {}
for k in ("ui_assets", "hub_update", "merge_engine", "pyodbc", "webview"):
    check(f"packaged: {k}", info.get(k) is True, str(info.get(k + "_error", "")))
check("WebView2 runtime found on this PC", info.get("webview2") is True)
print(f"\n{sum(res)}/{len(res)} passed")
sys.exit(0 if all(res) else 1)
```

- [ ] **Step 2: Run to verify it fails** — `.venv\Scripts\python.exe .claude\pkg_manager_smoke.py` → FAIL `exe exists` (not built yet).

- [ ] **Step 3: Implement** — `deploy/manager/manager.spec`:

```python
# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for AccessHub-Manager.exe: one file, windowed, not elevated (asInvoker)."""
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent.parent
MGR = ROOT / "deploy" / "manager"

a = Analysis(
    [str(MGR / "run_manager.py")],
    pathex=[str(MGR), str(ROOT / "deploy" / "installer"), str(ROOT / "deploy" / "database-changes"), str(ROOT / "access-hub"), str(ROOT)],
    datas=[(str(MGR / "hub_manager" / "ui"), "hub_manager/ui")],
    hiddenimports=["pyodbc", "webview", "webview.platforms.edgechromium", "hub_update.orchestrator", "hub_update.service", "hub_update.paths", "hub_update.version",
                   "merge_databases", "merge_history", "sync_writer", "resolvers", "config", "Timesheet.weeks", "Timesheet.import_workbook", "openpyxl", "tkinter"],
    excludes=[],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="AccessHub-Manager", console=False, onefile=True, uac_admin=False,
          icon=str(ROOT / "deploy" / "installer" / "assets" / "app.ico") if (ROOT / "deploy" / "installer" / "assets" / "app.ico").exists() else None)
```

`deploy/manager/build.ps1`:

```powershell
<# Builds dist\AccessHub-Manager.exe (one file). Run from anywhere. Does not package or deliver anything. #>
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $PSCommandPath
$repo = Split-Path -Parent (Split-Path -Parent $here)
$py = Join-Path $repo ".venv\Scripts\python.exe"
& $py -m pip install --quiet pywebview
& $py -m PyInstaller --noconfirm --clean --distpath (Join-Path $repo "dist") --workpath (Join-Path $repo "build\manager") (Join-Path $here "manager.spec")
Write-Host "==> built $(Join-Path $repo 'dist\AccessHub-Manager.exe')"
```

Run: `powershell -NoProfile -ExecutionPolicy Bypass -File deploy\manager\build.ps1`.

- [ ] **Step 4: Run to verify it passes**

Run: `.venv\Scripts\python.exe .claude\pkg_manager_smoke.py`
Expected: all checks PASS (`7/7`). If `packaged: webview` fails, add the missing pywebview submodule to `hiddenimports` and rebuild. Then do the **manual pass** on this PC and note the result: double-click the exe from a normal Explorer window; the window opens on Update; Merge and Keys tabs switch; with a copy of the 1.6.21 package next to the exe `Update now` shows the UAC prompt, then the progress screen in the elevated window (use a sandbox Hub install, never the real one, for anything beyond opening the window).

- [ ] **Step 5: Commit** (only if asked): `git add deploy/manager .claude/pkg_manager_smoke.py && git commit -m "feat(manager): build and smoke test"`

---

### Task 10: Documentation and the client checklist

**Files:**
- Create: `deploy/manager/README.md`, `deploy/manager/CLIENT-CHECKLIST.md`
- Modify: `.claude/release_notes_1.6.21.md` (add a section)

- [ ] **Step 1: Write `deploy/manager/README.md`** with: what the Manager is, the three screens, how to run it from source (`.venv\Scripts\python.exe deploy\manager\run_manager.py`), how to run the tests (`.venv\Scripts\python.exe -m pytest deploy\manager\tests deploy\installer\hub_update -q`), how to build (`deploy\manager\build.ps1`), the elevation and mapped-drive rule (one paragraph), the WebView2 fallback, and the sentence "Nothing here packages or delivers; `.claude/build_client_folder.py` copies the exe into the update folder only when asked".

- [ ] **Step 2: Write `deploy/manager/CLIENT-CHECKLIST.md`** — the manual checks that cannot be automated, each as a checkbox: starts from a double-click on Z: (mapped drive); Update copies locally then asks for administrator rights once; progress screen ticks every step and ends on "Open dashboard"; a damaged package is refused with a plain message; Merge preview lists the unlinked workers and the contact picker writes `incoming\employee-map.csv`; Apply refuses while the Hub runs and while Access has the file open; Keys screen asks for administrator rights before showing the fields, never shows a saved value, keeps `hub.env.bak`; the window looks right in Windows light and dark themes; on a PC without WebView2 the plain window still updates.

- [ ] **Step 3: Add to the release notes** (`.claude/release_notes_1.6.21.md`, before the last bullet):

```markdown
- **A new windowed app replaces the black command-line windows.** `AccessHub-Manager.exe` has three screens: **Update** (progress bar, plain success or failure screen, works from a network drive), **Merge data** (preview tables, a picker for workers that could not be linked, apply with confirmation) and **Follow-up keys** (asks for the two keys, restarts the Hub). `Apply-Update.bat`, `Merge-Databases.exe` and `Set-FollowupKeys.bat` stay in the folder for this release as a fallback.
```

- [ ] **Step 4: Verify** — run the whole set once more: `.venv\Scripts\python.exe -m pytest deploy/manager/tests deploy/installer/hub_update -q` → all pass; `.venv\Scripts\python.exe -m pytest access-hub -q -p no:cacheprovider` is unaffected by this work and need not be rerun.

- [ ] **Step 5: Commit** (only if asked): `git add deploy/manager .claude/release_notes_1.6.21.md && git commit -m "docs(manager): readme, client checklist, release notes"`

---

## Self-Review

**Spec coverage**
- App with three screens → Tasks 6-8. Reuse of engines, no rewrite → Tasks 3-5 (only the optional `progress` argument touches an engine).
- Elevation and mapped drives (start non-elevated, local copy, UNC conversion, elevate per step) → Tasks 1, 4, 6 (`update_start`, `_main`), 7 (`relaunch_elevated`).
- Update screen (package info, blockers, steps, success/failure, copy details, open dashboard) → Tasks 4, 6, 8.
- Merge screen (main database, files, preview tables, unlinked picker writing `employee-map.csv`, apply with confirmation and refusal rules, check, tidy, reports folder) → Tasks 5, 6, 8.
- Keys screen (admin before typing, validation, `.bak`, restart, no value shown) → Tasks 2, 6, 8.
- Look (logo, colours, light/dark, plain-sentence errors, Copy details) → Task 8. WebView2 fallback → Task 7. Testing and smoke → Tasks 1-9. Build/packaging without delivering → Task 9, Global Constraints. Docs and client checklist → Task 10.

**Placeholder scan:** no "TBD"/"TODO"; every code step carries the code. The only conditional wording is the two "if X fails, adjust Y" notes, each with the concrete adjustment.

**Type consistency:** `apply_module(..., progress=None)` and `progress(step, state, detail="")` (Task 3) match `update_ctl.run_update` (Task 4) and the events `{"type":"update","step","state","detail"}` / `{"type":"update","final":True,"result":{...}}` consumed by `app.js` (Task 8). `Api` method names used by `app.js` (`get_state, update_start, merge_info, merge_preview, merge_apply, merge_check, merge_clean, merge_map, merge_contacts, keys_status, keys_save, relaunch_for_keys, open_folder`) all exist in Task 6 (the test `test_every_api_method_the_page_calls_exists` enforces it). `merge_ctl.run_engine(fn, folder, **kw)` returns `{"code","text"}` and is used with `md.run`, `md.run_check`, `md.run_clean` exactly as in Task 6 (`run_engine` passes `ask` only to functions that accept it, because `run_check` has none).
