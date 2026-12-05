"""
Files attached to a contact: where they are kept, which names and types are allowed, and the path-safety checks.

Where: the folder Access names in T_Directory (Purpose 'Contact Doc Attachements', normally Z:\\Database\\Documnts\\Contact), read
once per five minutes. CONTACT_DOC_BASE_DIR overrides it (tests, a second site). A file is saved as <base>\\<Contact Type>\\<Company>\\<ID>-<First Middle Last>\\<FileName> (contact_folder)
and T_ContactDocAttachments.FilePath holds that full path, exactly as T_PartDocAttachments does for parts.

Nothing outside the base folder is ever opened or deleted, whatever a database row says.
"""
from __future__ import annotations

import logging
import mimetypes
import os
import re
import threading
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger("hub.contact_documents")

DIRECTORY_PURPOSE = "Contact Doc Attachements"        # sic: the spelling in the client's T_Directory
FALLBACK_BASE = r"Z:\Database\Documnts\Contact"
MAX_BYTES = 25 * 1024 * 1024
MAX_NAME = 120                                          # leaves room inside the 255-character FilePath column
MAX_PATH = 255
CACHE_SECONDS = 300
FAILED_CACHE_SECONDS = 30
ALLOWED_EXTENSIONS = frozenset({"pdf", "doc", "docx", "xls", "xlsx", "csv", "txt", "png", "jpg", "jpeg", "gif",
                                "tif", "tiff", "msg", "eml", "zip"})
_RESERVED = frozenset({"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))})
_EXTRA_TYPES = {"msg": "application/vnd.ms-outlook", "eml": "message/rfc822", "csv": "text/csv"}

_lock = threading.Lock()
_cache: Optional[tuple] = None                          # (expires_at, Path)


def _now() -> float:
    return time.time()


def _reset_cache() -> None:
    global _cache
    with _lock:
        _cache = None


def _read_directory_path() -> Optional[str]:
    """The Path column of T_Directory's contact row, or None when there is no such row. Raises when Access cannot be read."""
    from access_bridge_test import get_connection
    conn = get_connection()
    try:
        row = conn.cursor().execute("SELECT [Path] FROM T_Directory WHERE Purpose = ?", (DIRECTORY_PURPOSE,)).fetchone()
        path = (row[0] or "").strip() if row else ""
        return path or None
    finally:
        conn.close()


def base_dir() -> Path:
    env = (os.environ.get("CONTACT_DOC_BASE_DIR") or "").strip()
    if env:
        return Path(env)
    global _cache
    with _lock:
        if _cache and _cache[0] > _now():
            return _cache[1]
    try:
        found = _read_directory_path()
        path, ttl = (Path(found), CACHE_SECONDS) if found else (Path(FALLBACK_BASE), CACHE_SECONDS)
    except Exception as e:  # noqa: BLE001 - Access unreachable or no T_Directory: use the documented default
        logger.warning("could not read T_Directory for contact documents, using %s: %s", FALLBACK_BASE, e)
        path, ttl = Path(FALLBACK_BASE), FAILED_CACHE_SECONDS
    with _lock:
        _cache = (_now() + ttl, path)
    return path


def reachable(base: Path) -> bool:
    """The base folder exists, or it is only missing its last level (we create that one on the first upload)."""
    try:
        return base.is_dir() or base.parent.is_dir()
    except OSError:
        return False


class BadName(ValueError):
    pass


def sanitize_name(raw: str) -> str:
    """A safe file name from whatever the browser sent: no folders, no control or reserved characters, no reserved Windows names,
    bounded length, extension kept. Raises BadName when nothing usable is left."""
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]', "", name).strip()
    name = name.rstrip(". ")
    if not name or name.strip(".") == "":
        raise BadName("The file has no usable name.")
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    if stem.split(".")[0].strip().upper() in _RESERVED:
        stem = "_" + stem
    if len(stem) + len(ext) + 1 > MAX_NAME:
        stem = stem[: max(1, MAX_NAME - len(ext) - 1)].rstrip(". ")
    return f"{stem}.{ext}" if dot else stem


def contact_folder(base: Path, row: dict) -> Path:
    """The client's layout: <base>\\<Contact Type>\\<Company>\\<ID>-<First Middle Last>. A missing type, company or name becomes a
    named gap ('No type', 'No company', the bare ID) so every contact still lands in one predictable place."""
    def part(raw, fallback: str) -> str:
        text = str(raw or "").replace("/", "-").replace("\\", "-").strip()     # keep both halves of "A/B" instead of dropping "A/"
        try:
            return sanitize_name(text) if text else fallback
        except BadName:
            return fallback
    who = " ".join(str(row.get(k) or "").strip() for k in ("first_name", "middle_name", "last_name") if str(row.get(k) or "").strip())
    cid = str(row["id"])
    return base / part(row.get("contact_type"), "No type") / part(row.get("company"), "No company") / part(f"{cid}-{who}" if who else cid, cid)


def extension_of(name: str) -> str:
    return name.rpartition(".")[2].lower() if "." in name else ""


def is_allowed(name: str) -> bool:
    return extension_of(name) in ALLOWED_EXTENSIONS


def media_type(name: str) -> str:
    ext = extension_of(name)
    return _EXTRA_TYPES.get(ext) or mimetypes.guess_type(name)[0] or "application/octet-stream"


def unique_name(folder: Path, name: str, taken: set) -> str:
    """name, or 'stem (2).ext', 'stem (3).ext' ... the first that is neither a row of this contact nor a file in the folder."""
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    n, cand = 1, name
    while cand.lower() in taken or (folder / cand).exists():
        n += 1
        tail = f" ({n})"
        s = stem[: max(1, MAX_NAME - len(ext) - 1 - len(tail))]
        cand = f"{s}{tail}.{ext}" if dot else f"{s}{tail}"
    return cand


def _norm(p) -> str:
    return os.path.normcase(os.path.realpath(str(p)))


def inside(base: Path, candidate) -> Optional[Path]:
    """The real path of `candidate` when it is under `base` (symlinks and junctions followed, `..` resolved), else None."""
    try:
        real_base, real = _norm(base), _norm(candidate)
        if os.path.commonpath([real_base, real]) != real_base or real == real_base:
            return None
        return Path(os.path.realpath(str(candidate)))
    except (ValueError, OSError):          # different drives, bad characters
        return None
