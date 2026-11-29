"""The two keys of the customer answer page in hub.env. Values are never returned or logged."""
from __future__ import annotations

import os
import shutil
from datetime import datetime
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


def _clean(value: str) -> str:
    return (value or "").strip().strip("\"'").strip()


def _backup_path(env_path: Path) -> Path:
    """hub.env.bak for the first backup; later ones get a timestamp so the first original is never overwritten."""
    bak = env_path.with_name(env_path.name + ".bak")
    if bak.exists():
        bak = env_path.with_name(f"{env_path.name}.bak-{datetime.now():%Y%m%d-%H%M%S}")
    return bak


def write_keys(env_path: Path, secret: str, pull: str) -> Path:
    """Replace the two lines (keeping every other line), after copying hub.env to hub.env.bak. Returns the backup path."""
    secret, pull = _clean(secret), _clean(pull)
    for v in (secret, pull):
        err = validate_key(v)
        if err:
            raise ValueError(err)
    bak = _backup_path(env_path)
    shutil.copy2(env_path, bak)
    kept = [ln for ln in env_path.read_text(encoding="utf-8-sig", errors="replace").splitlines() if _key_of(ln) not in KEYS]
    tmp = env_path.with_name(env_path.name + ".new")
    try:
        tmp.write_text("\n".join(kept + [f"FOLLOWUP_SECRET={secret}", f"FOLLOWUP_PULL_KEY={pull}"]) + "\n", encoding="utf-8")
        os.replace(tmp, env_path)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    return bak


def find_env_file(program_data: Optional[Path] = None) -> Optional[Path]:
    root = program_data or Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    for name in _FOLDERS:
        p = root / name / "hub.env"
        if p.is_file():
            return p
    return None
