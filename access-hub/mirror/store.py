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
_INQUIRY_COLUMNS = (
    "inquiry_id",
    "inquiry_number",
    "inquiry_date",
    "customer_id",
    "customer_name",
    "customer_company",
    "customer_email",
    "customer_phone",
    "project_id",
    "job_site_name",
    "job_site_address",
    "status_id",
    "status_name",
    "source_id",
    "source_name",
    "role_id",
    "role_name",
    "project_type_id",
    "project_type_name",
    "project_info",
    "project_details",
    "recorded_by",
    "has_customer_email",
    "is_broken_link",
    "do_not_contact",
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
                CREATE TABLE IF NOT EXISTS inquiries (
                    inquiry_id         INTEGER PRIMARY KEY,
                    inquiry_number     TEXT NOT NULL,
                    inquiry_date       TEXT,
                    customer_id        INTEGER,
                    customer_name      TEXT DEFAULT '',
                    customer_company   TEXT DEFAULT '',
                    customer_email     TEXT DEFAULT '',
                    customer_phone     TEXT DEFAULT '',
                    project_id         INTEGER,
                    job_site_name      TEXT DEFAULT '',
                    job_site_address   TEXT DEFAULT '',
                    status_id          INTEGER,
                    status_name        TEXT DEFAULT '',
                    source_id          INTEGER,
                    source_name        TEXT DEFAULT '',
                    role_id            INTEGER,
                    role_name          TEXT DEFAULT '',
                    project_type_id    INTEGER,
                    project_type_name  TEXT DEFAULT '',
                    project_info       TEXT DEFAULT '',
                    project_details    TEXT DEFAULT '',
                    recorded_by        TEXT DEFAULT '',
                    has_customer_email INTEGER DEFAULT 0,
                    is_broken_link     INTEGER DEFAULT 0,
                    do_not_contact     INTEGER DEFAULT 0,
                    extra_json         TEXT,
                    updated_at         TEXT NOT NULL
                )
                """
            )
            have = {r["name"] for r in self._conn.execute("PRAGMA table_info(inquiries)")}
            if "do_not_contact" not in have:  # mirror created before 1.6.3
                self._conn.execute("ALTER TABLE inquiries ADD COLUMN do_not_contact INTEGER DEFAULT 0")
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_inquiries_num ON inquiries(inquiry_number)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_inquiries_date ON inquiries(inquiry_date)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_inquiries_status ON inquiries(status_id)"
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

    def replace_inquiries(self, rows: Iterable[dict]) -> int:
        prepared = []
        for r in rows:
            inquiry_id = r.get("inquiry_id") or r.get("Inquiry_ID")
            if inquiry_id is None:
                continue
            num = (r.get("inquiry_number") or r.get("Inquiry_Number") or "").strip()
            date_val = str(r.get("inquiry_date") or r.get("Inquiry_Date") or "").strip()
            if "T" in date_val:
                date_val = date_val.split("T")[0]
            elif " " in date_val:
                date_val = date_val.split(" ")[0]

            known = {
                "inquiry_id": int(inquiry_id),
                "inquiry_number": num,
                "inquiry_date": date_val,
                "customer_id": r.get("customer_id") or r.get("Customer_ID"),
                "customer_name": (r.get("customer_name") or "").strip(),
                "customer_company": (r.get("customer_company") or "").strip(),
                "customer_email": (r.get("customer_email") or "").strip(),
                "customer_phone": (r.get("customer_phone") or "").strip(),
                "project_id": r.get("project_id") or r.get("Project_ID"),
                "job_site_name": (r.get("job_site_name") or "").strip(),
                "job_site_address": (r.get("job_site_address") or "").strip(),
                "status_id": r.get("status_id") or r.get("Inquiry_Status") or r.get("inquiry_status"),
                "status_name": (r.get("status_name") or "").strip(),
                "source_id": r.get("source_id") or r.get("Source"),
                "source_name": (r.get("source_name") or "").strip(),
                "role_id": r.get("role_id") or r.get("Contact_Persons_Role"),
                "role_name": (r.get("role_name") or "").strip(),
                "project_type_id": r.get("project_type_id") or r.get("Project_Type"),
                "project_type_name": (r.get("project_type_name") or "").strip(),
                "project_info": (r.get("project_info") or r.get("Project_Info") or "").strip(),
                "project_details": (r.get("project_details") or r.get("Project_Details") or "").strip(),
                "recorded_by": (r.get("recorded_by") or r.get("Recorded_By") or "").strip(),
                "has_customer_email": 1 if (r.get("customer_email") or "").strip() else 0,
                "is_broken_link": 1 if r.get("is_broken_link") else 0,
                "do_not_contact": 1 if r.get("do_not_contact") else 0,
            }
            extra = {
                k: v for k, v in r.items()
                if k not in known and k not in ("Inquiry_ID", "Inquiry_Number", "Customer_ID", "Project_ID")
            }
            known["extra_json"] = json.dumps(extra, default=str) if extra else None
            prepared.append(known)

        ts = _now_iso()
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM inquiries")
            self._conn.executemany(
                """
                INSERT INTO inquiries (
                    inquiry_id, inquiry_number, inquiry_date, customer_id, customer_name,
                    customer_company, customer_email, customer_phone, project_id,
                    job_site_name, job_site_address, status_id, status_name,
                    source_id, source_name, role_id, role_name, project_type_id,
                    project_type_name, project_info, project_details, recorded_by,
                    has_customer_email, is_broken_link, do_not_contact, extra_json, updated_at
                ) VALUES (
                    :inquiry_id, :inquiry_number, :inquiry_date, :customer_id, :customer_name,
                    :customer_company, :customer_email, :customer_phone, :project_id,
                    :job_site_name, :job_site_address, :status_id, :status_name,
                    :source_id, :source_name, :role_id, :role_name, :project_type_id,
                    :project_type_name, :project_info, :project_details, :recorded_by,
                    :has_customer_email, :is_broken_link, :do_not_contact, :extra_json, :updated_at
                )
                """,
                [{**p, "updated_at": ts} for p in prepared],
            )
        self.set_meta("inquiries_last_refresh", ts)
        self.set_meta("inquiries_count", len(prepared))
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

    def get_inquiries(
        self,
        q: str = "",
        status: str = "",
        source: str = "",
        has_email: str = "",
        limit: int = 50,
        offset: int = 0,
        year: str = "",
        dnc: str = "exclude",
    ) -> dict:
        where_clauses = []
        params = []

        # Do-not-contact quotes are kept off the working list; "only" is the DNC page.
        dnc_clean = (dnc or "exclude").strip().lower()
        if dnc_clean == "only":
            where_clauses.append("do_not_contact = 1")
        elif dnc_clean != "all":
            where_clauses.append("do_not_contact = 0")

        yr_clean = (year or "").strip()
        if yr_clean.isdigit() and len(yr_clean) == 4:
            where_clauses.append("substr(inquiry_date, 1, 4) = ?")
            params.append(yr_clean)
        elif yr_clean.lower() == "none":
            where_clauses.append("(inquiry_date IS NULL OR inquiry_date = '')")

        q_clean = (q or "").strip()
        if q_clean:
            like_pat = f"%{q_clean}%"
            where_clauses.append(
                "("
                "inquiry_number LIKE ? OR "
                "customer_name LIKE ? OR "
                "customer_company LIKE ? OR "
                "customer_email LIKE ? OR "
                "job_site_name LIKE ? OR "
                "project_info LIKE ?"
                ")"
            )
            params.extend([like_pat] * 6)

        st_clean = (status or "").strip()
        if st_clean:
            if st_clean.lower() == "none":
                # Quotes whose status is blank or 0 in Access (it shows an empty cell).
                where_clauses.append("(status_id IS NULL OR status_id = 0 OR status_name = '')")
            elif st_clean.isdigit():
                where_clauses.append("status_id = ?")
                params.append(int(st_clean))
            else:
                where_clauses.append("LOWER(status_name) = ?")
                params.append(st_clean.lower())

        src_clean = (source or "").strip()
        if src_clean:
            if src_clean.lower() == "none":
                where_clauses.append("(source_id IS NULL OR source_id = 0 OR source_name = '')")
            elif src_clean.isdigit():
                where_clauses.append("source_id = ?")
                params.append(int(src_clean))
            else:
                where_clauses.append("LOWER(source_name) = ?")
                params.append(src_clean.lower())

        he_clean = (has_email or "").strip().lower()
        if he_clean in ("1", "true", "yes", "with_email"):
            where_clauses.append("has_customer_email = 1")
        elif he_clean in ("0", "false", "no", "missing_email"):
            where_clauses.append("has_customer_email = 0")

        where_sql = f" WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

        count_sql = f"SELECT COUNT(*) AS total FROM inquiries{where_sql}"
        cur = self._conn.execute(count_sql, tuple(params))
        total = cur.fetchone()["total"]

        cols = ", ".join(_INQUIRY_COLUMNS)
        data_sql = (
            f"SELECT {cols} FROM inquiries{where_sql} "
            f"ORDER BY CASE WHEN inquiry_date IS NULL OR inquiry_date = '' THEN 0 ELSE 1 END DESC, "
            f"inquiry_date DESC, inquiry_id DESC "
            f"LIMIT ? OFFSET ?"
        )
        cur = self._conn.execute(data_sql, tuple(params + [max(1, limit), max(0, offset)]))
        items = [dict(row) for row in cur.fetchall()]

        return {
            "items": items,
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    def get_inquiry(self, inquiry_ref: str | int) -> Optional[dict]:
        ref_str = str(inquiry_ref).strip()
        cols = ", ".join(_INQUIRY_COLUMNS) + ", extra_json, updated_at"
        if ref_str.isdigit():
            cur = self._conn.execute(
                f"SELECT {cols} FROM inquiries WHERE inquiry_id = ? OR inquiry_number = ?",
                (int(ref_str), ref_str),
            )
        else:
            cur = self._conn.execute(
                f"SELECT {cols} FROM inquiries WHERE inquiry_number = ? ORDER BY inquiry_id DESC LIMIT 1",
                (ref_str,),
            )
        row = cur.fetchone()
        return dict(row) if row else None

    def set_inquiry_status(self, inquiry_id: int, status_id: int, status_name: str) -> None:
        """Show a status change at once; the next Access refresh re-reads the real value."""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE inquiries SET status_id = ?, status_name = ?, updated_at = ? WHERE inquiry_id = ?",
                (int(status_id), status_name, _now_iso(), int(inquiry_id)),
            )

    def set_inquiry_dnc(self, inquiry_ids: Iterable[int], flag: bool) -> None:
        """Move quotes on/off the do-not-contact page at once; the next refresh re-reads Access."""
        ids = [int(i) for i in inquiry_ids]
        if not ids:
            return
        with self._lock, self._conn:
            self._conn.executemany(
                "UPDATE inquiries SET do_not_contact = ?, updated_at = ? WHERE inquiry_id = ?",
                [(1 if flag else 0, _now_iso(), i) for i in ids],
            )

    def _filter_options(self, kind: str) -> list[dict]:
        """
        The status / source drop-down: EVERY entry of Access's lookup table in Access's own
        (ID) order, with how many quotes use it - including 0, so the list reads exactly like
        T_InquiryStatus / T_InquirySource. Quotes whose value is blank or 0 get one extra
        "(No status)" entry. Before the first refresh stored the lookup, falls back to the
        values that are in use.
        """
        id_col, name_col = f"{kind}_id", f"{kind}_name"
        counts = {
            r["k"]: r["n"]
            for r in self._conn.execute(
                f"SELECT {id_col} AS k, COUNT(*) AS n FROM inquiries "
                f"WHERE {name_col} != '' AND do_not_contact = 0 GROUP BY {id_col}"
            )
        }
        none_count = self._conn.execute(
            f"SELECT COUNT(*) FROM inquiries WHERE do_not_contact = 0 AND "
            f"({id_col} IS NULL OR {id_col} = 0 OR {name_col} = '')"
        ).fetchone()[0]

        lookup = self.get_meta(f"inquiry_{kind}_lookup") or []
        if lookup:
            options = [{id_col: e["id"], name_col: e["name"], "count": counts.get(e["id"], 0)}
                       for e in lookup if e.get("id") not in (None, 0)]
            known = {e["id"] for e in lookup}
            for k, n in counts.items():          # in use but missing from the lookup (renamed/removed)
                if k not in known:
                    names = self._conn.execute(
                        f"SELECT {name_col} FROM inquiries WHERE {id_col} = ? LIMIT 1", (k,)).fetchone()
                    options.append({id_col: k, name_col: names[0] if names else f"#{k}", "count": n})
        else:
            rows = self._conn.execute(
                f"SELECT {id_col} AS k, {name_col} AS nm, COUNT(*) AS n FROM inquiries "
                f"WHERE {name_col} != '' GROUP BY {id_col}, {name_col} ORDER BY {id_col}"
            ).fetchall()
            options = [{id_col: r["k"], name_col: r["nm"], "count": r["n"]} for r in rows]
        if none_count:
            options.append({id_col: "none", name_col: f"(No {kind})", "count": none_count})
        return options

    def get_inquiry_filters(self) -> dict:
        statuses = self._filter_options("status")
        sources = self._filter_options("source")

        cur = self._conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN status_id = 5 OR LOWER(status_name) = 'quote submitted' THEN 1 ELSE 0 END) AS quote_submitted,
                SUM(has_customer_email) AS with_email,
                SUM(CASE WHEN has_customer_email = 0 THEN 1 ELSE 0 END) AS missing_email,
                SUM(is_broken_link) AS broken_links
            FROM inquiries WHERE do_not_contact = 0
            """
        )
        summary = dict(cur.fetchone() or {})
        summary["do_not_contact"] = self._conn.execute(
            "SELECT COUNT(*) FROM inquiries WHERE do_not_contact = 1").fetchone()[0]
        years = [
            {"year": r["y"], "count": r["n"]}
            for r in self._conn.execute(
                "SELECT substr(inquiry_date, 1, 4) AS y, COUNT(*) AS n FROM inquiries "
                "WHERE do_not_contact = 0 AND inquiry_date GLOB '[0-9][0-9][0-9][0-9]*' "
                "GROUP BY y ORDER BY y DESC"
            )
        ]
        return {
            "statuses": statuses,
            "sources": sources,
            "years": years,
            "summary": summary,
        }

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
        inq_age = self._age_seconds("inquiries_last_refresh")
        stale_after = config.MIRROR_STALE_SECONDS
        return {
            "parts_count": self.get_meta("parts_count", 0),
            "projects_count": self.get_meta("projects_count", 0),
            "inquiries_count": self.get_meta("inquiries_count", 0),
            "parts_last_refresh": self.get_meta("parts_last_refresh"),
            "projects_last_refresh": self.get_meta("projects_last_refresh"),
            "inquiries_last_refresh": self.get_meta("inquiries_last_refresh"),
            "parts_age_seconds": parts_age,
            "projects_age_seconds": proj_age,
            "inquiries_age_seconds": inq_age,
            "parts_stale": (parts_age is None) or (parts_age > stale_after),
            "projects_stale": (proj_age is None) or (proj_age > stale_after),
            "inquiries_stale": (inq_age is None) or (inq_age > stale_after),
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
