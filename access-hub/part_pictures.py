"""
Replace or remove a part's picture. Pictures are files in the flat pictures folder (config.PART_IMAGE_BASE_DIR), named <CBF part no>.<ext>;
T_Parts.PartPicture holds the file name. A picture can also be found under the vendor part number or a PartPicture name (see
mirror.images), and one such file can serve several parts. So:
  * a new picture is saved as <CBF part no>.<ext>, which the Hub looks for first;
  * a file that no other part uses is never deleted, only moved into the _removed folder inside the pictures folder (so it can be put back);
  * a file another part also uses is left alone, and "remove" refuses while such a file would keep the picture showing.
"""
from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path
from typing import Optional

import config
from mirror.images import _IMAGE_EXTS, image_resolver, _safe_key, norm_name, picture_names

MAX_BYTES = 10 * 1024 * 1024
REMOVED_DIR = "_removed"
_MAGIC = ((b"\xff\xd8\xff", ".jpg"), (b"\x89PNG\r\n\x1a\n", ".png"), (b"GIF87a", ".gif"), (b"GIF89a", ".gif"), (b"BM", ".bmp"))


def sniff(data: bytes) -> Optional[str]:
    """The file extension for image bytes, judged by the content (never the name the browser sent); None when it is not a picture."""
    for magic, ext in _MAGIC:
        if data.startswith(magic):
            return ext
    return ".webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else None


def base_dir() -> Path:
    return Path(config.PART_IMAGE_BASE_DIR)


def file_stem(cbf: str) -> str:
    """The part number as a file name (characters Windows does not allow become '_'). ValueError when nothing is left."""
    s = re.sub(r'[<>:"/\|?*\x00-\x1f]', "_", (cbf or "").strip()).strip(" .")
    if not s:
        raise ValueError("The part needs a CBF part number before it can have a picture.")
    return s


def _listing(base: Path) -> list:
    return [e for e in base.iterdir() if e.suffix.lower() in _IMAGE_EXTS and e.is_file()]


def classify(base: Path, part: dict, refs: list) -> tuple:
    """(mine, shared): the picture files the Hub would show for this part. `mine` are named after its CBF number, or after its vendor part
    number or PartPicture name when no other part uses that name; `shared` are the ones another part uses too."""
    cbf_key, vend_key = norm_name(part.get("cbf_part_no")), norm_name(part.get("vendor_part_no"))
    pic_keys = {norm_name(Path(n).stem) for n in picture_names(part.get("part_picture") or "")}
    others = [r for r in refs if int(r["id"]) != int(part["id"])]

    def used_by_other(key: str) -> bool:
        return any(key in (norm_name(r["cbf_part_no"]), norm_name(r["vendor_part_no"]), *(norm_name(Path(n).stem) for n in picture_names(r["part_picture"])))
                   for r in others)

    mine, shared = [], []
    for f in _listing(base):
        key = norm_name(f.stem)
        if key == cbf_key and key:
            mine.append(f)
        elif key and (key == vend_key or key in pic_keys):
            (shared if used_by_other(key) else mine).append(f)
    return mine, shared


def archive(base: Path, path: Path, keep: bool = False) -> Path:
    """Move a picture (keep=True: copy it) into the _removed folder with a time stamp; never overwrites."""
    dest_dir = base / REMOVED_DIR
    dest_dir.mkdir(exist_ok=True)
    dest = dest_dir / f"{path.stem}-{time.strftime('%Y%m%d-%H%M%S')}{path.suffix}"
    n = 1
    while dest.exists():
        dest = dest_dir / f"{path.stem}-{time.strftime('%Y%m%d-%H%M%S')}-{n}{path.suffix}"
        n += 1
    (shutil.copy2 if keep else os.replace)(path, dest)
    return dest


def save(base: Path, cbf: str, data: bytes, ext: str) -> Path:
    """Write <CBF>.<ext> (through a temporary name, so a reader never sees half a file)."""
    target = base / f"{file_stem(cbf)}{ext}"
    tmp = base / f".{target.name}.part"
    tmp.write_bytes(data)
    os.replace(tmp, target)
    return target


def forget(cbf: str) -> None:
    """Drop what the picture server remembers for this part (cached file, 'no picture' note, folder listing)."""
    r = image_resolver()
    for p in r.cache_dir.glob(f"{_safe_key(cbf)}.*"):
        p.unlink(missing_ok=True)
    r._index, r._index_at = {}, 0.0
