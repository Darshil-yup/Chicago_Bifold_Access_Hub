"""
mirror.images — resolve and cache part images.

Image sources (from the live schema):
  1. T_Parts.PartPicture  — a bare filename, resolved at
        <PART_IMAGE_BASE_DIR>/<CBFPartNumber>/<filename>
  2. T_PartDocAttachments  — (CBFPartNumber, FileName, FilePath) child rows;
        FilePath is an absolute share path, FileName resolves under the base dir.

The mobile app calls GET /api/parts/{cbf}/image. We read the file off the
company share once, cache the bytes locally, and serve with an ETag so repeat
loads are cheap. Missing images are negatively cached for a short window so a
part with no picture does not hit the share on every request.
"""
from __future__ import annotations

import hashlib
import logging
import re
import time
from pathlib import Path
from typing import Any, Callable, Optional

import config
from mirror.store import mirror_store

log = logging.getLogger("hub.mirror.images")

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
_CONTENT_TYPES = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
}
_NEG_CACHE_TTL = 120  # seconds to remember "this part has no image" (short: a picture just added to the share shows up within minutes)
_INDEX_TTL = 300      # seconds to keep the listing of the pictures folder
# Every picture type a person might have saved; upper case too, for a share that tells them apart.
_CONVENTION_EXTS = tuple(dict.fromkeys(
    [e for e in (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp")] + [e.upper() for e in (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp")]))
_ATTACHMENTS_SQL = (
    "SELECT FileName, FilePath FROM T_PartDocAttachments WHERE CBFPartNumber = ?"
)


def _safe_key(cbf: str) -> str:
    # The text is kept as it is (not squashed to "_") plus a short fingerprint, so "A/B" and "A_B" never share a cached picture.
    plain = re.sub(r"[^A-Za-z0-9_.-]", "_", cbf.strip()) or "_"
    return plain if plain == cbf.strip() else f"{plain}~{hashlib.sha1(cbf.strip().encode('utf-8')).hexdigest()[:8]}"


def picture_names(ref: str) -> list[str]:
    """T_Parts.PartPicture can name several pictures, separated by ';' ("Sleeve-1.jpg;Sleeve-2.jpg"). The first one is the main picture."""
    return [n.strip() for n in re.split(r"[;|]", ref or "") if n.strip()]


def norm_name(text: str) -> str:
    """A file name to compare by: no spaces, dashes or underscores, any case. 'CBF 101-GL_DB' == 'cbf-101gl-db'."""
    return re.sub(r"[\s_\-]+", "", text or "").lower()


def _content_type(path: Path) -> str:
    return _CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream")


def _default_conn_factory():
    from access_bridge_test import get_connection
    return get_connection()


class ImageResolver:
    def __init__(
        self,
        cache_dir: Optional[str] = None,
        base_dir: Optional[str] = None,
        doc_base_dir: Optional[str] = None,
    ):
        self.cache_dir = Path(cache_dir or config.IMAGE_CACHE_DIR)
        # Flat folder of "<CBFPartNumber>.jpg" primary pictures.
        self.base_dir = Path(base_dir or config.PART_IMAGE_BASE_DIR)
        # Root that T_PartDocAttachments relative FileNames sit under.
        self.doc_base_dir = Path(doc_base_dir or config.PART_DOC_BASE_DIR)
        self.ttl = config.IMAGE_CACHE_TTL_SECONDS
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._index: dict[str, list[Path]] = {}
        self._index_at = 0.0

    def _folder_index(self) -> dict[str, list[Path]]:
        """{normalised file stem: [paths]} for the pictures folder, listed once every few minutes."""
        if self._index and time.time() - self._index_at < _INDEX_TTL:
            return self._index
        idx: dict[str, list[Path]] = {}
        try:
            for entry in self.base_dir.iterdir():
                if entry.suffix.lower() in _IMAGE_EXTS and entry.is_file():
                    idx.setdefault(norm_name(entry.stem), []).append(entry)
        except OSError as e:
            log.debug("images: cannot list %s: %s", self.base_dir, e)
        self._index, self._index_at = idx, time.time()
        return idx

    # ── cache helpers ──────────────────────────────────────────────────────
    def _cached_hit(self, key: str) -> Optional[Path]:
        for p in self.cache_dir.glob(f"{key}.*"):
            if p.suffix == ".miss":
                continue
            if (time.time() - p.stat().st_mtime) <= self.ttl:
                return p
        return None

    def _negative_cached(self, key: str) -> bool:
        miss = self.cache_dir / f"{key}.miss"
        return miss.exists() and (time.time() - miss.stat().st_mtime) <= _NEG_CACHE_TTL

    def _write_cache(self, key: str, data: bytes, suffix: str) -> Path:
        for old in self.cache_dir.glob(f"{key}.*"):
            old.unlink(missing_ok=True)
        dest = self.cache_dir / f"{key}{suffix or '.bin'}"
        dest.write_bytes(data)
        return dest

    def _write_negative(self, key: str) -> None:
        for old in self.cache_dir.glob(f"{key}.*"):
            old.unlink(missing_ok=True)
        (self.cache_dir / f"{key}.miss").write_bytes(b"")

    # ── candidate discovery ───────────────────────────────────────────────
    def _candidate_paths(self, cbf: str, conn_factory: Callable[[], Any]) -> list[Path]:
        cands: list[Path] = []

        # 1. Convention: "<CBFPartNumber>.jpg" in the flat Part Images folder.
        for ext in _CONVENTION_EXTS:
            cands.append(self.base_dir / f"{cbf}{ext}")

        part = mirror_store().get_part(cbf)

        # 2. Fallback: some images are filed under the vendor part number instead
        #    (measured against the client's folder: ~1.5% of real matches).
        vendor_part_no = (part or {}).get("vendor_part_no") or ""
        if vendor_part_no:
            for ext in _CONVENTION_EXTS:
                cands.append(self.base_dir / f"{vendor_part_no}{ext}")

        # 3. Whatever filename(s) T_Parts.PartPicture recorded (usually "<CBF>.jpg"; several are separated by ';', first = main).
        ref = (part or {}).get("image_ref") or ""
        names = picture_names(ref.split(":", 1)[1]) if ref.startswith("partpicture:") else []
        for fname in names:
            cands.append(self.base_dir / fname)
            cands.append(self.base_dir / cbf / fname)

        # 4. T_PartDocAttachments — secondary docs; Access may be unreachable
        try:
            conn = conn_factory()
            try:
                cur = conn.cursor()
                cur.execute(_ATTACHMENTS_SQL, (cbf,))
                for file_name, file_path in cur.fetchall():
                    if file_path:
                        cands.append(Path(str(file_path)))
                    if file_name:
                        cands.append(self.doc_base_dir / cbf / str(file_name))
            finally:
                conn.close()
        except Exception as e:  # noqa: BLE001
            log.debug("images: attachment lookup failed for %s: %s", cbf, e)

        # 5. Last resort: the same name written a little differently (spaces, dashes, underscores, capitals).
        index = self._folder_index()
        for wanted in [cbf, vendor_part_no] + [Path(n).stem for n in names]:
            for found in index.get(norm_name(wanted), []) if wanted else []:
                cands.append(found)

        # de-dup, keep order
        seen, out = set(), []
        for c in cands:
            s = str(c).lower()
            if s not in seen:
                seen.add(s)
                out.append(c)
        return out

    # ── public API ────────────────────────────────────────────────────────
    def resolve(
        self,
        cbf_part_no: str,
        conn_factory: Callable[[], Any] = _default_conn_factory,
    ) -> Optional[tuple[bytes, str, str]]:
        """
        Return (bytes, content_type, etag) for the part's image, or None.
        Uses the local cache first, then the company share.
        """
        cbf = (cbf_part_no or "").strip()
        if not cbf:
            return None
        key = _safe_key(cbf)

        hit = self._cached_hit(key)
        if hit is not None:
            data = hit.read_bytes()
            return data, _content_type(hit), _etag(data)

        if self._negative_cached(key):
            return None

        for path in self._candidate_paths(cbf, conn_factory):
            try:
                if path.suffix.lower() in _IMAGE_EXTS and path.is_file():
                    data = path.read_bytes()
                    if data:
                        self._write_cache(key, data, path.suffix.lower())
                        return data, _content_type(path), _etag(data)
            except OSError as e:
                log.debug("images: cannot read %s: %s", path, e)

        self._write_negative(key)
        return None

    def clear_cache(self) -> int:
        n = 0
        for p in self.cache_dir.glob("*"):
            if p.is_file():
                p.unlink(missing_ok=True)
                n += 1
        return n


def _etag(data: bytes) -> str:
    return '"' + hashlib.sha1(data).hexdigest()[:16] + '"'


# process-wide default resolver
_resolver: Optional[ImageResolver] = None


def image_resolver() -> ImageResolver:
    global _resolver
    if _resolver is None:
        _resolver = ImageResolver()
    return _resolver


def has_picture(cbf: str, vendor_part_no: str, picture: str, stems: Optional[set]) -> bool:
    """Does the part have a picture? A file in the pictures folder (`stems`: its file stems, lower case and with spaces/dashes/underscores
    taken out) named after the CBF number, the vendor part number or a file named in T_Parts.PartPicture. A PartPicture name whose file is
    not there does not count (the Hub cannot clear PartPicture: Access refuses to update that field). `stems` None = the folder cannot be
    listed: then a PartPicture name is all there is to go on. The parts list and the part card both use this, so they always agree."""
    if stems is None:
        return bool((picture or "").strip())
    names = [cbf, vendor_part_no] + [Path(n).stem for n in picture_names(picture)]
    return any(n and (n.lower() in stems or norm_name(n) in stems) for n in names)
