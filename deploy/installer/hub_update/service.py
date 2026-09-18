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
