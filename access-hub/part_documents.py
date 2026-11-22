"""
Files attached to a part: where they are kept and the folder name. Reuses the contact documents helpers (allowed types, size limit, name
cleaning, the path-safety check). Where: the folder Access names in T_Directory (Purpose 'Part Doc Attachements'), read once per five
minutes; PART_DOC_DIR_OVERRIDE (tests) wins; config.PART_DOC_BASE_DIR is the fallback. A file is saved as <base>\\<CBFPartNumber>\\<name> and
T_PartDocAttachments holds the full path.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Optional

import config
from contact_documents import (ALLOWED_EXTENSIONS, MAX_BYTES, MAX_PATH, BadName, extension_of, inside, is_allowed,  # noqa: F401
                               media_type, reachable, sanitize_name, unique_name)

logger = logging.getLogger("hub.part_documents")
DIRECTORY_PURPOSE = "Part Doc Attachements"        # sic: the spelling in the client's T_Directory
CACHE_SECONDS = 300
FAILED_CACHE_SECONDS = 30
_lock = threading.Lock()
_cache: Optional[tuple] = None


def _reset_cache() -> None:
    global _cache
    with _lock:
        _cache = None


def _read_directory_path() -> Optional[str]:
    from access_bridge_test import get_connection
    conn = get_connection()
    try:
        row = conn.cursor().execute("SELECT [Path] FROM T_Directory WHERE Purpose = ?", (DIRECTORY_PURPOSE,)).fetchone()
        path = (row[0] or "").strip() if row else ""
        return path or None
    finally:
        conn.close()


def base_dir() -> Path:
    env = (os.environ.get("PART_DOC_DIR_OVERRIDE") or "").strip()
    if env:
        return Path(env)
    global _cache
    with _lock:
        if _cache and _cache[0] > time.time():
            return _cache[1]
    try:
        found = _read_directory_path()
        path, ttl = Path(found or config.PART_DOC_BASE_DIR), CACHE_SECONDS
    except Exception as e:  # noqa: BLE001 - Access unreachable: use the configured default
        logger.warning("could not read T_Directory for part documents, using %s: %s", config.PART_DOC_BASE_DIR, e)
        path, ttl = Path(config.PART_DOC_BASE_DIR), FAILED_CACHE_SECONDS
    with _lock:
        _cache = (time.time() + ttl, path)
    return path


def folder_name(cbf: Optional[str]) -> str:
    """The CBF part number as one safe folder name ('' when there is nothing usable)."""
    try:
        return sanitize_name(cbf or "")
    except BadName:
        return ""


def part_folder(cbf: Optional[str]) -> Optional[Path]:
    name = folder_name(cbf)
    return (base_dir() / name) if name else None
