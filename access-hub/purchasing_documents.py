# access-hub/purchasing_documents.py
"""
Where purchasing files live.

Attachments: the folder T_Directory names 'Purchase Doc Attachements' (sic, normally Z:\\Database\\Documnts\\Purchase). It is one flat
folder: Access copies a file there as '<document ID> - <file name>' and keeps the original name in T_PurchaseDocAttachments.FileName;
the Hub does the same. PURCHASE_DOC_DIR_OVERRIDE wins (tests, the scratch Hub).

PDFs: the 'Vendor Documents' folder (normally Z:\\Database\\Vendor), filed by purchasing_rules.pdf_path. VENDOR_DOC_DIR_OVERRIDE wins.

Each T_Directory path is read once per five minutes; when Access cannot be read the documented default is used for 30 seconds.
Names, types, sizes and the path-safety check are the contact documents helpers.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Optional

from contact_documents import (ALLOWED_EXTENSIONS, MAX_BYTES, MAX_PATH, BadName, inside, is_allowed, media_type,  # noqa: F401
                               reachable, sanitize_name, unique_name)

logger = logging.getLogger("hub.purchasing_documents")
ATTACH_PURPOSE, ATTACH_FALLBACK = "Purchase Doc Attachements", r"Z:\Database\Documnts\Purchase"     # sic: the client's spelling
VENDOR_PURPOSE, VENDOR_FALLBACK = "Vendor Documents", r"Z:\Database\Vendor"
CACHE_SECONDS = 300
FAILED_CACHE_SECONDS = 30
_lock = threading.Lock()
_cache: dict = {}                        # purpose -> (expires_at, Path)


def _reset_cache() -> None:
    with _lock:
        _cache.clear()


def _read_directory_path(purpose: str) -> Optional[str]:
    from access_bridge_test import get_connection
    conn = get_connection()
    try:
        row = conn.cursor().execute("SELECT [Path] FROM T_Directory WHERE [Purpose] = ?", (purpose,)).fetchone()
        path = (row[0] or "").strip() if row else ""
        return path or None
    finally:
        conn.close()


def _base(purpose: str, env: str, fallback: str) -> Path:
    override = (os.environ.get(env) or "").strip()
    if override:
        return Path(override)
    with _lock:
        hit = _cache.get(purpose)
        if hit and hit[0] > time.time():
            return hit[1]
    try:
        path, ttl = Path(_read_directory_path(purpose) or fallback), CACHE_SECONDS
    except Exception as e:  # noqa: BLE001 - Access unreachable: use the documented default
        logger.warning("could not read T_Directory '%s', using %s: %s", purpose, fallback, e)
        path, ttl = Path(fallback), FAILED_CACHE_SECONDS
    with _lock:
        _cache[purpose] = (time.time() + ttl, path)
    return path


def attachments_dir() -> Path:
    return _base(ATTACH_PURPOSE, "PURCHASE_DOC_DIR_OVERRIDE", ATTACH_FALLBACK)


def vendor_dir() -> Path:
    return _base(VENDOR_PURPOSE, "VENDOR_DOC_DIR_OVERRIDE", VENDOR_FALLBACK)


def stored_name(doc_id: int, name: str) -> str:
    """The file's name on disk, as Access makes it."""
    return f"{int(doc_id)} - {name}"


def free_name(folder: Path, doc_id: int, name: str, taken: set) -> str:
    """The FileName to record: `name`, or 'name (2)' ..., so that neither another row of this document nor a file already in the
    folder has it. `taken` holds this document's FileNames in lower case."""
    prefix = f"{int(doc_id)} - "
    disk = unique_name(folder, prefix + name, {(prefix + t).lower() for t in taken})
    return disk[len(prefix):]
