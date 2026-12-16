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
        wait_stopped=lambda *a, **k: True,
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


def test_db_paths_honor_hub_env(tmp_path):
    from hub_update.orchestrator import _db_paths
    from hub_update.paths import InstallLayout
    lay = InstallLayout(tmp_path / "pf", tmp_path / "pd")
    lay.data_root.mkdir(parents=True, exist_ok=True)
    (lay.data_root / "hub.env").write_text(
        "# comment\n"
        "DB_PATH=D:\\custom\\queue.db\n"
        "TIMESHEET_DB_PATH=\"D:\\custom\\timesheet.db\"\n",
        encoding="utf-8")
    dp = _db_paths(lay)
    assert dp["queue"] == "D:\\custom\\queue.db"
    assert dp["timesheet"] == "D:\\custom\\timesheet.db"
    # MIRROR_DB_URL not set in hub.env -> falls back to data_root default
    assert dp["mirror"] == str(tmp_path / "pd" / "mirror.db")


def test_rollback_is_guarded_when_restore_itself_raises(tmp_path):
    lay = _install(tmp_path); pkg = _webroot_pkg(tmp_path)

    from hub_update import orchestrator as orch_mod
    orig_create = orch_mod.Snapshot.create

    def _create_then_break_restore(*a, **k):
        snap = orig_create(*a, **k)
        def _boom():
            raise OSError("disk gone")
        snap.restore = _boom
        return snap

    import unittest.mock as mock
    with mock.patch.object(orch_mod.Snapshot, "create", staticmethod(_create_then_break_restore)):
        res = apply_module(pkg, lay, hooks=_hooks(healthy=False))

    assert res.ok is False
    # The restore did not happen, so the result must not claim it did.
    assert res.rolled_back is False
    assert "rollback failed" in res.message.lower()
    assert lay.history_log.exists()
    assert "ROLLBACK-FAILED" in lay.history_log.read_text(encoding="utf-8")


def test_rollback_stops_the_running_new_version_before_restoring(tmp_path):
    """The new exe is running when it fails its health check; it must be stopped before the
    old files are copied back, or Windows refuses to overwrite it."""
    lay = _install(tmp_path); pkg = _webroot_pkg(tmp_path)
    events = []
    hooks = SimpleNamespace(
        stop=lambda *a, **k: events.append("stop"), start=lambda *a, **k: events.append("start"),
        wait_healthy=lambda *a, **k: False, wait_stopped=lambda *a, **k: True,
        run_migrations=lambda *a, **k: [])

    from hub_update import orchestrator as orch_mod
    orig_create = orch_mod.Snapshot.create

    def _create_and_log(*a, **k):
        snap = orig_create(*a, **k)
        real = snap.restore
        snap.restore = lambda: (events.append("restore"), real())[1]
        return snap

    import unittest.mock as mock
    with mock.patch.object(orch_mod.Snapshot, "create", staticmethod(_create_and_log)):
        res = apply_module(pkg, lay, hooks=hooks)

    assert res.rolled_back is True
    # stop (before update), start (new version), then stop -> restore -> start for the rollback
    assert events == ["stop", "start", "stop", "restore", "start"], events


def test_prune_backups_keeps_only_two_most_recent(tmp_path):
    lay = _install(tmp_path); pkg = _webroot_pkg(tmp_path, version="1.1.0")
    lay.backups_dir.mkdir(parents=True, exist_ok=True)
    import os, time as _time
    for i, ver in enumerate(["0.7.0", "0.8.0", "0.9.0"]):
        d = lay.backups_dir / ver
        d.mkdir()
        (d / "marker").write_text("x", encoding="utf-8")
        stamp = _time.time() - (10 - i)
        os.utime(d, (stamp, stamp))

    res = apply_module(pkg, lay, hooks=_hooks(healthy=True))
    assert res.ok

    remaining = {p.name for p in lay.backups_dir.iterdir() if p.is_dir()}
    assert len(remaining) == 2
    # the oldest pre-existing backup must have been pruned
    assert "0.7.0" not in remaining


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

def test_before_start_runs_with_the_hub_stopped_and_a_failure_rolls_the_update_back(tmp_path):
    seen = []
    lay = _install(tmp_path); pkg = _webroot_pkg(tmp_path)
    hooks = _hooks(); hooks.stop = lambda *a, **k: seen.append("stop"); hooks.start = lambda *a, **k: seen.append("start")
    events = []
    res = apply_module(pkg, lay, hooks=hooks, progress=lambda s, st, d="": events.append((s, st)), before_start=lambda: seen.append("db") or "note")
    assert res.ok and seen == ["stop", "db", "start"] and ("database", "ok") in events          # between stop and start

    lay2 = _install(tmp_path / "b", "1.0.0") if (tmp_path / "b").mkdir() is None else None
    def boom(): raise RuntimeError("Access is open on another PC")
    res = apply_module(_webroot_pkg(tmp_path / "b"), lay2, hooks=_hooks(), before_start=boom)
    assert not res.ok and res.rolled_back and "Access is open" in res.message
    assert (lay2.webroot / "index.html").read_text(encoding="utf-8") == "OLD"
