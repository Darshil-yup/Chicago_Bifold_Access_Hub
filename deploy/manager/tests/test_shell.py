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


def test_relaunch_elevated_quotes_paths_and_reads_the_result(monkeypatch):
    calls = []
    result = {"v": 42}
    monkeypatch.setattr(shell, "_shell_execute", lambda exe, params: calls.append((exe, params)) or result["v"])
    assert shell.relaunch_elevated(["--apply", r"C:\My Files\p.hubpkg"]) is True
    assert r'"C:\My Files\p.hubpkg"' in calls[0][1] and "--apply" in calls[0][1]
    result["v"] = 32
    assert shell.relaunch_elevated(["--screen", "keys"]) is False


def test_main_uses_the_tk_fallback_without_webview2(monkeypatch):
    seen = []
    monkeypatch.setattr(shell, "webview2_installed", lambda reader=None: False)
    monkeypatch.setattr(shell, "_fallback_update", lambda folder, apply: seen.append((folder, apply)) or 0)
    assert shell.main(["--apply", r"C:\x\p.hubpkg"]) == 0
    assert seen == [(shell.base_folder(), r"C:\x\p.hubpkg")]


def test_retry_is_allowed_unless_the_update_started_or_relaunched():
    assert shell._should_allow_retry({"ok": True, "started": True}) is False
    assert shell._should_allow_retry({"ok": True, "relaunched": True}) is False
    assert shell._should_allow_retry({"ok": True, "relaunched": False}) is True
    assert shell._should_allow_retry({"ok": False, "message": "no"}) is True
    assert shell._should_allow_retry(None) is True


def test_the_fallback_log_shows_the_message_not_the_raw_dict():
    assert shell._result_text({"ok": False, "message": "The update needs administrator rights."}) == "The update needs administrator rights."
    assert shell._result_text({"ok": True, "started": True}) == str({"ok": True, "started": True})
    assert shell._result_text(None) == "None"


def test_main_hands_the_api_a_way_to_close_the_window(monkeypatch):
    import sys
    import types
    made = {}

    class FakeWindow:
        def __init__(self):
            self.events = None
            self.destroyed = False

        def destroy(self):
            self.destroyed = True

        def evaluate_js(self, *_):
            pass

    class Loaded:
        def __iadd__(self, fn):
            return self

    win = FakeWindow()
    win.events = types.SimpleNamespace(loaded=Loaded())
    fake_webview = types.SimpleNamespace(create_window=lambda *a, **k: (made.update(api=k["js_api"]), win)[1], start=lambda **k: None)
    monkeypatch.setitem(sys.modules, "webview", fake_webview)
    monkeypatch.setattr(shell, "webview2_installed", lambda reader=None: True)
    assert shell.main([]) == 0
    assert made["api"]._window_closer == win.destroy


def test_relaunch_elevated_uses_the_given_exe_not_the_running_one(monkeypatch):
    import sys
    calls = []
    monkeypatch.setattr(shell, "_shell_execute", lambda exe, params: calls.append((exe, params)) or 42)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"Z:\Hub\AccessHub-Manager.exe")
    assert shell.relaunch_elevated(["--screen", "keys"], exe=r"C:\Users\Public\AccessHubUpdate\AccessHub-Manager.exe") is True
    assert calls[0][0] == r"C:\Users\Public\AccessHubUpdate\AccessHub-Manager.exe" and "Z:" not in calls[0][0] + calls[0][1]


def test_stage_self_returns_the_interpreter_when_not_frozen(monkeypatch):
    import sys
    from pathlib import Path
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert shell.stage_self() == Path(sys.executable)


def test_stage_self_copies_the_exe_into_the_stage_folder_when_frozen(monkeypatch, tmp_path):
    import sys
    src = tmp_path / "net" / "AccessHub-Manager.exe"
    src.parent.mkdir(); src.write_bytes(b"exe")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(src))
    monkeypatch.setenv("PUBLIC", str(tmp_path / "pub"))
    out = shell.stage_self()
    assert out.parent == tmp_path / "pub" / "AccessHubUpdate" and out.read_bytes() == b"exe"


def test_selftest_reports_tkinter_without_failing_on_it(capsys, monkeypatch):
    import builtins
    real = builtins.__import__

    def fake(n, *a, **k):
        if n == "tkinter":
            raise ImportError("no tk")
        return real(n, *a, **k)
    monkeypatch.setattr(builtins, "__import__", fake)
    assert shell.selftest() == 0
    assert '"tkinter": false' in capsys.readouterr().out
