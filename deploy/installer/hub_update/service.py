from __future__ import annotations
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


def _quiet_run(cmd, **kw):
    """subprocess.run without a console window. A windowed program (the Manager) that starts nssm.exe would otherwise make Windows open and
    close a console window for every call: the status poll runs about once a second, so the update window seemed to flicker."""
    if sys.platform == "win32":
        kw.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
    return subprocess.run(cmd, **kw)


def stop(nssm: Path, service: str, runner=_quiet_run) -> None:
    runner([str(nssm), "stop", service], check=False)


def start(nssm: Path, service: str, runner=_quiet_run) -> None:
    runner([str(nssm), "start", service], check=False)


def wait_stopped(nssm: Path, service: str, timeout_s: float = 30.0,
                 runner=_quiet_run, sleep=time.sleep) -> bool:
    """Poll nssm status until the service reports stopped, or timeout.

    A runner that raises (e.g. because the service no longer exists) is also
    treated as "stopped" — there is nothing left to hold file locks.
    """
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            result = runner([str(nssm), "status", service],
                            capture_output=True, text=True, check=False)
            if "SERVICE_STOPPED" in (result.stdout or ""):
                return True
        except Exception:
            return True
        sleep(1.0)
    return False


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
