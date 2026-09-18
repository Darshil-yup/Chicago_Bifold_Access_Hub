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


def test_db_paths_derive_from_data_root(tmp_path):
    from hub_update.orchestrator import _db_paths
    from hub_update.paths import InstallLayout
    lay = InstallLayout(tmp_path / "pf", tmp_path / "pd")
    dp = _db_paths(lay)
    assert dp["queue"] == str(tmp_path / "pd" / "pending_transactions.db")
    assert dp["timesheet"] == str(tmp_path / "pd" / "timesheet.db")
    assert dp["mirror"] == str(tmp_path / "pd" / "mirror.db")
