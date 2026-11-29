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

def test_wait_stopped_true_when_status_reports_stopped():
    class Result:
        stdout = "SERVICE_STOPPED\r\n"
    assert service.wait_stopped(Path("nssm.exe"), "ChicagoAccessHub", timeout_s=1,
                                runner=lambda *a, **k: Result(), sleep=lambda s: None) is True

def test_wait_stopped_false_on_persistent_running():
    class Result:
        stdout = "SERVICE_RUNNING\r\n"
    assert service.wait_stopped(Path("nssm.exe"), "ChicagoAccessHub", timeout_s=0.2,
                                runner=lambda *a, **k: Result(), sleep=lambda s: None) is False


def test_service_commands_run_without_a_console_window(monkeypatch):
    import subprocess, sys
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: seen.append((cmd, kw)))
    service.stop(Path("nssm.exe"), "ChicagoAccessHub")
    service.start(Path("nssm.exe"), "ChicagoAccessHub")
    assert [c[0][1] for c in seen] == ["stop", "start"]
    if sys.platform == "win32":
        assert all(kw.get("creationflags") == subprocess.CREATE_NO_WINDOW for _, kw in seen)
