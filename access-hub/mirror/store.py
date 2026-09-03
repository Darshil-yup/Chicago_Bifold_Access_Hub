"""
MirrorStore — the local read mirror (SQLite/WAL).

Holds a copy of the Access parts catalogue and project list so the mobile app
reads from here (fast, always up, no Access round-trip) instead of from Google
Sheets or from Access directly. The mirror is disposable: it can be rebuilt
from Access at any time by mirror.refresh.

Design notes
------------
* SQLite in WAL mode handles many concurrent LAN readers with a single writer
  (the refresh job) comfortably at this scale (~1.5k parts, dozens of devices).
* replace_parts / replace_projects do a transactional full swap. The dataset is
  small; a swap is simpler and race-free versus row-level diffing, and readers
  see either the whole old set or the whole new set.
* Row shape is kept identical to what the app already expects from the legacy
  backend (cbf_part_no, vendor_part_no, finish, part_description, ...), so the
  frontend change in Phase 1 is only the base URL.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

import config

_PARTS_COLUMNS = (
    "cbf_part_no",
    "part_type",
    "vendor",
    "vendor_part_no",
    "finish",
    "part_description",
    "discontinued",
)
_PROJECT_COLUMNS = (
    "project_number",
    "project_name",
    "status",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sqlite_path_from_url(url: str) -> str:
    """Accept 'sqlite:///abs/or/rel/path.db' or a bare filesystem path."""
    if url.startswith("sqlite:///"):
        return url[len("sqlite:///") :]
    if url.startswith("sqlite://"):  # sqlite://:memory: style
        return url[len("sqlite://") :] or ":memory:"
    if "://" in url:
        raise ValueError(
            f"MirrorStore only supports sqlite URLs for now, got: {url!r}. "
            "Set MIRROR_DB_URL to sqlite:///... (Postgres backend is a later add)."
        )
    return url


class MirrorStore:
    def __init__(self, db_url: Optional[str] = None):
        self.db_path = _sqlite_path_from_url(db_url or config.MIRROR_DB_URL)
        self._lock = threading.Lock()
        if self.db_path not in (":memory:",):
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
        self._init_schema()

    # ── schema ──────────────────────────────────────────────────────────────
    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS parts (
                    cbf_part_no      TEXT PRIMARY KEY,
                    part_type        TEXT DEFAULT '',
                    vendor           TEXT DEFAULT '',
                    vendor_part_no   TEXT DEFAULT '',
                    finish           TEXT DEFAULT '',
                    part_description TEXT DEFAULT '',
                    discontinued     INTEGER DEFAULT 0,
                    image_ref        TEXT,              -- opaque handle for image lookup
                    has_image        INTEGER DEFAULT 0,
                    extra_json       TEXT,              -- any extra Access columns, JSON
                    updated_at       TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    project_number TEXT PRIMARY KEY,
                    project_name   TEXT DEFAULT '',
                    status         TEXT DEFAULT '',
                    extra_json     TEXT,
                    updated_at     TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS mirror_meta (
                    key   TEXT PRIMARY KEY,
                    value TEXT
                )
                """
            )

    # ── meta ────────────────────────────────────────────────────────────────
    def set_meta(self, key: str, value: Any) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO mirror_meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)),
            )

    def get_meta(self, key: str, default: Any = None) -> Any:
        cur = self._conn.execute("SELECT value FROM mirror_meta WHERE key = ?", (key,))
        row = cur.fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except (TypeError, ValueError):
            return row["value"]

    # ── writes (full swap) ──────────────────────────────────────────────────
    def replace_parts(self, rows: Iterable[dict]) -> int:
        """
        Atomically replace the entire parts table. Returns the kept row count.

        T_Parts in Access contains a small number of duplicate CBFPartNumber
        values; the app keys on that number, so the mirror keeps the FIRST
        occurrence and records how many were dropped in mirror_meta
        ('parts_duplicates_skipped').
        """
        prepared = []
        seen: set[str] = set()
        dupes = 0
        for r in rows:
            cbf = (r.get("cbf_part_no") or r.get("cbf_part_number") or "").strip()
            if not cbf:
                continue
            if cbf in seen:
                dupes += 1
                continue
            seen.add(cbf)
            known = {
                "cbf_part_no": cbf,
                "part_type": (r.get("part_type") or "").strip(),
                "vendor": (r.get("vendor") or "").strip(),
                "vendor_part_no": (r.get("vendor_part_no") or "").strip(),
                "finish": (r.get("finish") or "").strip(),
                "part_description": (r.get("part_description") or "").strip(),
                "discontinued": 1 if r.get("discontinued") else 0,
                "image_ref": r.get("image_ref"),
                "has_image": 1 if r.get("has_image") else 0,
            }
            extra = {
                k: v for k, v in r.items()
                if k not in known and k not in ("cbf_part_number",)
            }
            known["extra_json"] = json.dumps(extra) if extra else None
            prepared.append(known)

        ts = _now_iso()
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM parts")
            self._conn.executemany(
                """
                INSERT INTO parts (
                    cbf_part_no, part_type, vendor, vendor_part_no, finish,
                    part_description, discontinued, image_ref, has_image,
                    extra_json, updated_at
                ) VALUES (
                    :cbf_part_no, :part_type, :vendor, :vendor_part_no, :finish,
                    :part_description, :discontinued, :image_ref, :has_image,
                    :extra_json, :updated_at
                )
                """,
                [{**p, "updated_at": ts} for p in prepared],
            )
        self.set_meta("parts_last_refresh", ts)
        self.set_meta("parts_count", len(prepared))
        self.set_meta("parts_duplicates_skipped", dupes)
        return len(prepared)

    def replace_projects(self, rows: Iterable[dict]) -> int:
        prepared = []
        for r in rows:
            num = (r.get("project_number") or r.get("project") or "").strip()
            if not num:
                continue
            known = {
                "project_number": num,
                "project_name": (r.get("project_name") or "").strip(),
                "status": (r.get("status") or "").strip().lower(),
            }
            extra = {k: v for k, v in r.items() if k not in known and k != "project"}
            known["extra_json"] = json.dumps(extra) if extra else None
            prepared.append(known)

        ts = _now_iso()
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM projects")
            self._conn.executemany(
                """
                INSERT INTO projects (
                    project_number, project_name, status, extra_json, updated_at
                ) VALUES (
                    :project_number, :project_name, :status, :extra_json, :updated_at
                )
                """,
                [{**p, "updated_at": ts} for p in prepared],
            )
        self.set_meta("projects_last_refresh", ts)
        self.set_meta("projects_count", len(prepared))
        return len(prepared)

    # ── reads ───────────────────────────────────────────────────────────────
    def get_parts(self) -> list[dict]:
        cur = self._conn.execute(
            f"SELECT {', '.join(_PARTS_COLUMNS)}, has_image FROM parts ORDER BY cbf_part_no"
        )
        return [dict(row) for row in cur.fetchall()]

    def get_part(self, cbf_part_no: str) -> Optional[dict]:
        cur = self._conn.execute(
            f"SELECT {', '.join(_PARTS_COLUMNS)}, image_ref, has_image, extra_json "
            "FROM parts WHERE cbf_part_no = ?",
            (cbf_part_no.strip(),),
        )
        row = cur.fetchone()
        return dict(row) if row else None

    def get_projects(self, open_only: bool = True) -> list[dict]:
        sql = f"SELECT {', '.join(_PROJECT_COLUMNS)} FROM projects"
        params: tuple = ()
        if open_only:
            sql += " WHERE status = ?"
            params = ("open",)
        sql += " ORDER BY project_number"
        cur = self._conn.execute(sql, params)
        return [dict(row) for row in cur.fetchall()]

    # ── health ──────────────────────────────────────────────────────────────
    def _age_seconds(self, meta_key: str) -> Optional[float]:
        ts = self.get_meta(meta_key)
        if not ts:
            return None
        try:
            then = datetime.fromisoformat(ts)
            if then.tzinfo is None:
                then = then.replace(tzinfo=timezone.utc)
            return (datetime.now(timezone.utc) - then).total_seconds()
        except (TypeError, ValueError):
            return None

    def freshness(self) -> dict:
        parts_age = self._age_seconds("parts_last_refresh")
        proj_age = self._age_seconds("projects_last_refresh")
        stale_after = config.MIRROR_STALE_SECONDS
        return {
            "parts_count": self.get_meta("parts_count", 0),
            "projects_count": self.get_meta("projects_count", 0),
            "parts_last_refresh": self.get_meta("parts_last_refresh"),
            "projects_last_refresh": self.get_meta("projects_last_refresh"),
            "parts_age_seconds": parts_age,
            "projects_age_seconds": proj_age,
            "parts_stale": (parts_age is None) or (parts_age > stale_after),
            "projects_stale": (proj_age is None) or (proj_age > stale_after),
            "empty": self.get_meta("parts_count", 0) == 0,
        }

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass


# Lazily-created process-wide singleton for the app. Tests construct their own
# MirrorStore("sqlite:///:memory:") and never touch this.
_singleton: Optional[MirrorStore] = None


def mirror_store() -> MirrorStore:
    global _singleton
    if _singleton is None:
        _singleton = MirrorStore()
    return _singleton
