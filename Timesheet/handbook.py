"""
The Employee Handbook shown to every worker (account menu > Employee Handbook).

The owner uploads the latest PDF on the dashboard (Timesheets > Handbook). It is kept as a file in the Hub's data folder
(`handbook\\employee-handbook.pdf` next to the timesheet database) with a small note of who uploaded it and when, so a Hub update never
replaces it. Until something is uploaded the copy that ships with the Hub is shown. Every worker page reads it from here, so a new upload
reaches everyone the next time they open the handbook.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import db as tdb

FILE_NAME = "employee-handbook.pdf"
NOTE_NAME = "employee-handbook.json"
MAX_BYTES = 40 * 1024 * 1024


class HandbookError(ValueError):
    pass


def folder() -> Path:
    """Where an uploaded handbook lives: beside the timesheet database (the Hub's data folder)."""
    return Path(tdb.DB_PATH).resolve().parent / "handbook"


def _bundled() -> Optional[Path]:
    """The copy shipped with the Hub: an update can overlay HUB_RESOURCES_DIR/static, else the bundle's own static folder."""
    cands = []
    overlay = os.environ.get("HUB_RESOURCES_DIR", "").strip()
    if overlay:
        cands.append(Path(overlay) / "static" / FILE_NAME)
    here = Path(__file__).resolve().parent
    cands += [Path(tdb.MODULE_DIR).parent / "access-hub" / "static" / FILE_NAME, here.parent / "static" / FILE_NAME, here / "static" / FILE_NAME]
    return next((c for c in cands if c.is_file()), None)


def current_path() -> Optional[Path]:
    """The handbook to show: the uploaded one, else the one that ships with the Hub, else None."""
    up = folder() / FILE_NAME
    return up if up.is_file() else _bundled()


def info() -> dict:
    """What the dashboard and the viewer say about the current handbook."""
    up = folder() / FILE_NAME
    path = current_path()
    if path is None:
        return {"available": False, "source": "none"}
    st = path.stat()
    out = {"available": True, "source": "uploaded" if up.is_file() else "built-in", "size": st.st_size,
           "updated_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(timespec="seconds"), "name": path.name,
           "uploaded_by": "", "original_name": ""}
    note = folder() / NOTE_NAME
    if up.is_file() and note.is_file():
        try:
            meta = json.loads(note.read_text(encoding="utf-8"))
            out.update(uploaded_by=meta.get("uploaded_by", ""), original_name=meta.get("original_name", ""),
                       updated_at=meta.get("uploaded_at") or out["updated_at"])
        except Exception:  # noqa: BLE001 - the note is a nicety
            pass
    return out


def check_pdf(data: bytes) -> None:
    if not data:
        raise HandbookError("The file is empty.")
    if len(data) > MAX_BYTES:
        raise HandbookError(f"The file is too large ({len(data) / 1e6:.0f} MB). The most allowed is {MAX_BYTES // (1024 * 1024)} MB.")
    if not data.lstrip()[:5] == b"%PDF-":
        raise HandbookError("That is not a PDF. In Word use File > Save As > PDF, then upload the PDF.")
    if b"%%EOF" not in data[-2048:]:
        raise HandbookError("The PDF looks incomplete (it may not have finished copying). Please try again.")


def save(data: bytes, original_name: str, by: str) -> dict:
    """Replace the handbook with this PDF (checked first, written whole or not at all)."""
    check_pdf(data)
    folder().mkdir(parents=True, exist_ok=True)
    target = folder() / FILE_NAME
    tmp = target.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, target)                       # never a half-written handbook for someone opening it right now
    (folder() / NOTE_NAME).write_text(json.dumps({
        "uploaded_by": by, "original_name": (original_name or "")[:200],
        "uploaded_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}), encoding="utf-8")
    return info()


def remove() -> dict:
    """Take the uploaded handbook away: workers see the one that ships with the Hub again."""
    for n in (FILE_NAME, NOTE_NAME):
        try:
            (folder() / n).unlink()
        except FileNotFoundError:
            pass
    return info()
