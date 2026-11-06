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
