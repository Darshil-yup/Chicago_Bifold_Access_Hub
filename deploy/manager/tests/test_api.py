import json
import threading
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from hub_manager import paths
from hub_manager.api import Api


def _pkg(folder, version="1.6.21"):
    pkg = folder / f"AccessHub-Update-{version}.hubpkg"
    with zipfile.ZipFile(pkg, "w") as z:
        z.writestr("manifest.json", json.dumps({"schema": 1, "product": "chicago-bifold-hub", "version": version, "min_version": "1.0.0",
                                                "description": "d", "created": "", "components": []}))
    return pkg


def _fake_stager():
    return paths.stage_dir() / "AccessHub-Manager.exe"


def _api(tmp_path, admin=True, installed="1.6.20", emitted=None, relaunched=None):
    lay = SimpleNamespace(version_file=tmp_path / "VERSION", history_log=tmp_path / "history.log", install_root=tmp_path, vendor=lambda n: tmp_path / n)
    lay.version_file.write_text(installed + "\n")
    relaunched = relaunched if relaunched is not None else []
    return Api(tmp_path, (emitted if emitted is not None else []).append, layout=lay, admin=lambda: admin,
               relaunch=lambda a, exe=None: (relaunched.append(a), True)[1], stager=_fake_stager)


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
    exes = []
    api._relaunch = lambda args, exe=None: relaunched.append(args) or exes.append(exe) or True
    r = api.update_start()
    assert r == {"ok": True, "relaunched": True}
    assert relaunched[0][0] == "--apply" and Path(relaunched[0][1]).parent == tmp_path / "pub" / "AccessHubUpdate"
    assert Path(exes[0]).parent == tmp_path / "pub" / "AccessHubUpdate"      # never the (mapped-drive) exe the user started


def test_update_as_admin_runs_in_a_thread_and_emits_events(tmp_path, monkeypatch):
    _pkg(tmp_path)
    events, done = [], threading.Event()
    api = _api(tmp_path, emitted=events)
    monkeypatch.setattr("hub_manager.update_ctl.run_update",
                        lambda pkg, layout, emit, apply=None, before_start=None: (emit({"step": "verify", "state": "ok", "detail": ""}), {"ok": True, "from": "1.6.20", "to": "1.6.21", "message": "m", "rolled_back": False, "log": "l"})[1])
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


def test_relaunch_for_keys_opens_the_keys_screen_elevated(tmp_path):
    seen = []
    api = _api(tmp_path, admin=False)
    exes = []
    api._relaunch = lambda args, exe=None: seen.append(args) or exes.append(exe) or True
    assert api.relaunch_for_keys() == {"ok": True, "relaunched": True} and seen == [["--screen", "keys"]]
    assert Path(exes[0]).parent == paths.stage_dir()


# ── final wave ──
def _info(**kw):
    base = {"ok": True, "path": "x", "mb": 1, "open_in_access": False, "hub_running": False}
    base.update(kw)
    return lambda folder, main=None: base


def test_merge_apply_checks_access_before_the_hub(tmp_path, monkeypatch):
    api = _api(tmp_path)
    monkeypatch.setattr("hub_manager.merge_ctl.main_info", _info(open_in_access=True, hub_running=True))
    assert api.merge_apply()["code"] == "open_in_access"


def test_the_engine_is_not_called_when_apply_is_refused_and_never_gets_force(tmp_path, monkeypatch):
    import merge_databases as md
    api = _api(tmp_path)
    seen = []
    monkeypatch.setattr(md, "run", lambda folder, out=print, **kw: (seen.append(kw), 0)[1])
    monkeypatch.setattr(md, "run_clean", lambda folder, out=print, **kw: (seen.append(kw), 0)[1])
    monkeypatch.setattr(md, "run_check", lambda folder, out=print, **kw: (seen.append(kw), 0)[1])
    monkeypatch.setattr("hub_manager.merge_ctl.main_info", _info(hub_running=True))
    assert api.merge_apply()["ok"] is False and api.merge_clean(apply=True)["ok"] is False
    assert seen == []
    monkeypatch.setattr("hub_manager.merge_ctl.main_info", _info())
    assert api.merge_apply()["ok"] is True and api.merge_clean(apply=True)["ok"] is True
    api.merge_preview(); api.merge_check(); api.merge_clean(apply=False)
    assert len(seen) == 5 and all("force" not in kw for kw in seen)


def test_clean_apply_is_refused_while_the_hub_runs_or_access_has_it_open(tmp_path, monkeypatch):
    import merge_databases as md
    api = _api(tmp_path)
    monkeypatch.setattr(md, "run_clean", lambda *a, **k: pytest.fail("engine must not run"))
    monkeypatch.setattr("hub_manager.merge_ctl.main_info", _info(hub_running=True))
    r = api.merge_clean(apply=True)
    assert r["ok"] is False and r["code"] == "hub_running" and r["message"]
    monkeypatch.setattr("hub_manager.merge_ctl.main_info", _info(open_in_access=True, hub_running=True))
    assert api.merge_clean(apply=True)["code"] == "open_in_access"


def test_a_failed_check_or_clean_carries_the_last_output_line_as_message(tmp_path, monkeypatch):
    import merge_databases as md
    api = _api(tmp_path)
    monkeypatch.setattr(md, "run_check", lambda folder, out=print, **kw: (out("first"), out("Last line problem"), out(""), 1)[3])
    monkeypatch.setattr(md, "run_clean", lambda folder, out=print, **kw: 1)
    assert api.merge_check()["message"] == "Last line problem"
    assert api.merge_clean(apply=False)["message"] == "The check failed"


def test_update_declined_uac_says_it_needs_administrator_rights(tmp_path, monkeypatch):
    monkeypatch.setenv("PUBLIC", str(tmp_path / "pub"))
    _pkg(tmp_path)
    api = _api(tmp_path, admin=False)
    api._relaunch = lambda args, exe=None: False
    assert api.update_start() == {"ok": False, "message": "The update needs administrator rights."}


def test_a_second_update_while_one_runs_is_refused_and_the_lock_is_released(tmp_path, monkeypatch):
    _pkg(tmp_path)
    gate, finished = threading.Event(), threading.Event()
    api = _api(tmp_path)
    monkeypatch.setattr("hub_manager.update_ctl.run_update", lambda pkg, layout, emit, apply=None, before_start=None: (gate.wait(5), {"ok": True, "message": "m"})[1])
    api._emit = lambda e: finished.set() if e.get("final") else None
    assert api.update_start()["started"] is True
    assert api.update_start() == {"ok": False, "message": "An update is already running."}
    gate.set()
    assert finished.wait(5)
    for _ in range(100):
        if not api._update_lock.locked():
            break
        threading.Event().wait(0.02)
    gate.clear(); finished.clear(); gate.set()
    assert api.update_start()["started"] is True
    assert finished.wait(5)


def test_keys_save_reports_saved_keys_even_if_the_restart_blows_up(tmp_path, monkeypatch):
    env = tmp_path / "hub.env"; env.write_text("A=1\n")
    monkeypatch.setattr("hub_manager.envfile.find_env_file", lambda *a, **k: env)
    api = _api(tmp_path)
    def boom():
        raise RuntimeError("nssm missing")
    monkeypatch.setattr(api, "_restart_hub", boom)
    r = api.keys_save("a" * 64, "b" * 64)
    assert r["ok"] is True and r["healthy"] is False and "saved" in r["message"].lower()
    assert r["backup_made"] is True and "backup" not in r and "FOLLOWUP_SECRET=" + "a" * 64 in env.read_text()


def test_restart_stops_first_and_does_not_start_a_hub_that_did_not_stop(tmp_path, monkeypatch):
    from hub_update import service
    calls = []
    monkeypatch.setattr(service, "stop", lambda *a, **k: calls.append("stop"))
    monkeypatch.setattr(service, "wait_stopped", lambda *a, **k: False)
    monkeypatch.setattr(service, "start", lambda *a, **k: calls.append("start"))
    monkeypatch.setattr(service, "wait_healthy", lambda *a, **k: True)
    r = _api(tmp_path)._restart_hub()
    assert r["ok"] is False and r["stopped"] is False and r["message"] and calls == ["stop"]
    r = _api(tmp_path)._hub_service("stop")
    assert r["ok"] is False and r["stopped"] is False and r["message"]
    monkeypatch.setattr(service, "wait_stopped", lambda *a, **k: True)
    calls.clear()
    assert _api(tmp_path)._restart_hub() == {"ok": True, "stopped": True, "healthy": True} and calls == ["stop", "start"]
    assert _api(tmp_path)._hub_service("stop") == {"ok": True, "stopped": True}


def test_keys_save_says_so_when_the_hub_did_not_stop(tmp_path, monkeypatch):
    env = tmp_path / "hub.env"; env.write_text("A=1\n")
    monkeypatch.setattr("hub_manager.envfile.find_env_file", lambda *a, **k: env)
    api = _api(tmp_path)
    monkeypatch.setattr(api, "_restart_hub", lambda: {"ok": False, "stopped": False, "message": "The Hub did not stop."})
    r = api.keys_save("a" * 64, "b" * 64)
    assert r["ok"] is True and r["healthy"] is False and "saved" in r["message"].lower() and "did not stop" in r["message"]


def test_close_app_calls_the_shell_closer_when_there_is_one(tmp_path):
    api = _api(tmp_path)
    assert api._window_closer is None and api.close_app() == {"ok": True, "closed": False}
    seen = []
    api._window_closer = lambda: seen.append(1)
    assert api.close_app() == {"ok": True} and seen == [1]


PAGE_METHODS = {"get_state", "update_start", "merge_info", "merge_preview", "merge_apply", "merge_check", "merge_clean", "merge_map",
                "merge_contacts", "keys_status", "keys_save", "relaunch_for_keys", "open_folder", "close_app"}


def test_the_page_can_reach_exactly_the_page_methods(tmp_path):
    api = _api(tmp_path)
    public = {n for n in dir(api) if not n.startswith("_")}
    assert public == PAGE_METHODS, public ^ PAGE_METHODS


def test_merge_contacts_falls_back_to_the_found_main_database(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr("hub_manager.merge_ctl.main_info", lambda folder, main=None: {"ok": True, "path": r"\srv\share\main.accdb"})
    monkeypatch.setattr("hub_manager.merge_ctl.employee_contacts", lambda main: seen.append(main) or [])
    assert _api(tmp_path).merge_contacts("")["ok"] is True and seen == [r"\srv\share\main.accdb"]
    monkeypatch.setattr("hub_manager.merge_ctl.main_info", lambda folder, main=None: {"ok": False, "message": "not found"})
    r = _api(tmp_path).merge_contacts(None)
    assert r["ok"] is False and r["message"] == "not found"


def test_the_update_upgrades_the_access_database_and_says_so_in_the_result(tmp_path, monkeypatch):
    _pkg(tmp_path)
    events, done = [], threading.Event()
    api = _api(tmp_path, emitted=events)
    monkeypatch.setattr("hub_manager.db_ctl.upgrade", lambda layout: "The Access database was upgraded.")
    monkeypatch.setattr("hub_manager.update_ctl.run_update",
                        lambda pkg, layout, emit, apply=None, before_start=None: {"ok": True, "from": "1.6.20", "to": "1.6.21", "message": before_start() and "m", "rolled_back": False, "log": "l"})
    orig = api._emit
    api._emit = lambda e: (orig(e), done.set() if e.get("final") else None)
    api.update_start(apply_path=str(tmp_path / "AccessHub-Update-1.6.21.hubpkg"))
    assert done.wait(5) and events[-1]["result"]["database"] == "The Access database was upgraded."
