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
from datetime import datetime, timedelta, timezone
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
    "duplicate_of",
    "recipient_override",
)
import contacts_rules as _contact_rules  # noqa: E402  (column list only; no I/O)
import purchasing_rules as _purchasing_rules  # noqa: E402  (no I/O)
import invoice_rules as _invoice_rules  # noqa: E402  (no I/O: old status words -> the workbook's)

_CONTACT_COLUMNS = ("id",) + tuple(_contact_rules.KEYS) + ("active", "date_created", "date_modified", "created_by", "modified_by")
_CONTACT_SEARCH = ("company", "first_name", "middle_name", "last_name", "email", "business_phone", "direct_phone_1", "direct_phone_2",
                   "mobile_phone_1", "mobile_phone_2", "city", "contact_type")
# Normalised copies of the fields the per-field search boxes look at, kept in step with every write (see _contact_derived).
_CONTACT_PHONES = ("business_phone", "direct_phone_1", "direct_phone_2", "mobile_phone_1", "mobile_phone_2")
_CONTACT_DERIVED = ("name_text", "phone_digits", "company_lc", "email_lc", "city_lc")
_CONTACT_SORTS = {"company": "company COLLATE NOCASE", "name": "last_name COLLATE NOCASE, first_name COLLATE NOCASE",
                  "contact_type": "contact_type COLLATE NOCASE", "city": "city COLLATE NOCASE", "state": "state COLLATE NOCASE",
                  "date_modified": "date_modified", "job_title": "job_title COLLATE NOCASE", "business_phone": "business_phone",
                  "mobile_phone_1": "mobile_phone_1", "email": "email COLLATE NOCASE", "address_1": "address_1 COLLATE NOCASE",
                  "zip": "zip", "country": "country COLLATE NOCASE", "credit_limit": "credit_limit", "active": "active",
                  "modified_by": "modified_by COLLATE NOCASE"}

_PART_TEXT = ("cbf_part_no", "vendor_part_no", "manufacturer_part_no", "part_type", "vendor", "manufacturer", "finish", "finish_code",
              "part_description", "purpose", "price_uom", "price_section", "finish_setup_cost", "makeup", "thermal_performance",
              "weight_uom", "standard_warranty", "extended_warranty", "extended_warranty_cost", "notes", "website", "part_picture",
              "date_created", "date_modified", "created_by", "modified_by")
_PART_INT = ("part_type_id", "vendor_id", "manufacturer_id", "price_uom_id", "finish_id", "finish_multiplier", "thickness", "width",
             "breadth", "length", "weight", "lead_time_days", "reorder_level", "target_level", "quantity_per_unit",
             "minimum_order_quantity", "discontinued", "has_image")
_PART_REAL = ("list_purchase_price", "effective_purchase_price", "sales_price", "purchase_price")
_PART_COLUMNS = ("id",) + _PART_TEXT + _PART_INT + _PART_REAL
_PART_SEARCH = ("cbf_part_no", "vendor_part_no", "manufacturer_part_no", "part_type", "vendor", "finish", "finish_code", "part_description")
_PART_SORTS = {"cbf": "cbf_part_no COLLATE NOCASE", "type": "part_type COLLATE NOCASE", "vendor": "vendor COLLATE NOCASE",
               "vendor_part": "vendor_part_no COLLATE NOCASE", "finish": "finish COLLATE NOCASE",
               "description": "part_description COLLATE NOCASE", "purchase": "purchase_price", "sales": "sales_price"}
_PURCHASE_SORTS = {"date": "doc_date", "type": "doc_type COLLATE NOCASE", "number": "doc_no COLLATE NOCASE", "vendor": "vendor COLLATE NOCASE",
                   "job": "job COLLATE NOCASE", "status": "status", "lines": "line_count", "total": "total"}
_PURCHASE_SEARCH = ("doc_no", "ref_po", "vendor", "job", "doc_type", "doc_code", "notes", "ref_doc1_no", "ref_doc2_no", "ref_doc3_no")
_INVOICE_TYPES = ("Deposit", "Final", "Invoice", "Quote")
_INVOICE_SORTS = {"date": "invoice_date", "type": "invoice_type", "number": "invoice_no COLLATE NOCASE", "customer": "customer COLLATE NOCASE",
                  "job": "job COLLATE NOCASE", "status": "status", "total": "total_due", "balance": "balance"}
_INVOICE_SEARCH = ("invoice_no", "customer", "ship_to", "job", "job_no", "invoice_type", "customer_po", "project_line1", "notes")

NO_CONTACT_TYPE = "__none__"   # contact_type filter value meaning "contacts that have no type"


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


_CACHE_TABLES = ("contacts", "part_cards", "finishes", "purchase_docs", "invoices")


class MirrorStore:
    def __init__(self, db_url: Optional[str] = None):
        self.db_path = _sqlite_path_from_url(db_url or config.MIRROR_DB_URL)
        self._lock = threading.Lock()
        self._contact_tombstones: dict = {}   # id -> when the Hub deleted it (hides Access's read lag)
        self._part_tombstones: dict = {}
        self._purchase_tombstones: dict = {}
        self._item_recent: dict = {}
        self._invoice_tombstones: dict = {}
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
                    duplicate_of       INTEGER NULL,      -- the quote this one was copied from (T_Inquiry.Duplicate_Of)
                    recipient_override TEXT DEFAULT '',   -- who this copy is addressed to (T_Inquiry.Recipient_Email)
                    extra_json         TEXT,
                    updated_at         TEXT NOT NULL
                )
                """
            )
            have = {r["name"] for r in self._conn.execute("PRAGMA table_info(inquiries)")}
            if "do_not_contact" not in have:  # mirror created before 1.6.3
                self._conn.execute("ALTER TABLE inquiries ADD COLUMN do_not_contact INTEGER DEFAULT 0")
            if "duplicate_of" not in have:  # mirror created before quotes could be copied for another recipient
                self._conn.execute("ALTER TABLE inquiries ADD COLUMN duplicate_of INTEGER NULL")
            if "recipient_override" not in have:
                self._conn.execute("ALTER TABLE inquiries ADD COLUMN recipient_override TEXT DEFAULT ''")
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
            # a cache table whose columns differ from what this version creates is dropped and refilled from Access
            # (the mirror is disposable); CREATE IF NOT EXISTS alone never adds a column, so the first new key broke every write
            scratch = sqlite3.connect(":memory:")
            try:
                self._create_cache_tables(scratch)
                for t in _CACHE_TABLES:
                    skip = set(_CONTACT_DERIVED) if t == "contacts" else set()     # these are added in place below, keeping the rows
                    want = {r[1] for r in scratch.execute(f"PRAGMA table_info({t})")} - skip
                    have = {r[1] for r in self._conn.execute(f"PRAGMA table_info({t})")} - skip
                    if have and have != want:
                        self._conn.execute(f"DROP TABLE {t}")
            finally:
                scratch.close()
            self._create_cache_tables(self._conn)
            have_c = {r["name"] for r in self._conn.execute("PRAGMA table_info(contacts)")}
            missing = [c for c in _CONTACT_DERIVED if c not in have_c]
            for c in missing:   # mirror created before the per-field contact search
                self._conn.execute(f"ALTER TABLE contacts ADD COLUMN {c} TEXT DEFAULT ''")
            if missing:
                for r in self._conn.execute("SELECT * FROM contacts").fetchall():
                    d = self._contact_derived(dict(r))
                    self._conn.execute(f"UPDATE contacts SET {', '.join(c + ' = :' + c for c in d)} WHERE id = :id", {**d, "id": r["id"]})

    def _create_cache_tables(self, c) -> None:
        """The tables that only cache what Access holds. One place, so a copy in memory can say what columns this version expects."""
        c.execute(
            "CREATE TABLE IF NOT EXISTS contacts ("
            "id INTEGER PRIMARY KEY, "
            + ", ".join(f"{k} TEXT" for k in _contact_rules.KEYS if k not in ("payment_terms", "credit_limit"))
            + ", payment_terms INTEGER, credit_limit REAL, active INTEGER DEFAULT 1, "
              "date_created TEXT, date_modified TEXT, created_by TEXT, modified_by TEXT, search_text TEXT DEFAULT ''"
            + "".join(f", {c} TEXT DEFAULT ''" for c in _CONTACT_DERIVED) + ")")
        c.execute("CREATE INDEX IF NOT EXISTS idx_contacts_company ON contacts(company COLLATE NOCASE)")
        c.execute(
            "CREATE TABLE IF NOT EXISTS part_cards (id INTEGER PRIMARY KEY, "
            + ", ".join(f"{c} TEXT DEFAULT ''" for c in _PART_TEXT)
            + ", " + ", ".join(f"{c} INTEGER" for c in _PART_INT)
            + ", " + ", ".join(f"{c} REAL" for c in _PART_REAL)
            + ", search_text TEXT DEFAULT '')")
        c.execute("CREATE INDEX IF NOT EXISTS idx_part_cards_cbf ON part_cards(cbf_part_no COLLATE NOCASE)")
        c.execute("CREATE TABLE IF NOT EXISTS finishes (id INTEGER PRIMARY KEY, code TEXT, color TEXT, description TEXT, "
                           "multiplier REAL, warranty TEXT, std_warranty TEXT, extended_warranty REAL, tubelite_setup_cost REAL)")
        # the Purchasing list: the columns it filters and sorts on, plus the whole header as JSON (lines are read live from Access)
        c.execute("CREATE TABLE IF NOT EXISTS purchase_docs (id INTEGER PRIMARY KEY, doc_type_id INTEGER, doc_type TEXT DEFAULT '', "
                           "doc_no TEXT DEFAULT '', vendor_id INTEGER, vendor TEXT DEFAULT '', project_id INTEGER, job TEXT DEFAULT '', "
                           "status TEXT DEFAULT '', doc_date TEXT DEFAULT '', line_count INTEGER DEFAULT 0, total REAL DEFAULT 0, "
                           "received INTEGER DEFAULT 0, date_created TEXT, date_modified TEXT, search_text TEXT DEFAULT '', data TEXT NOT NULL)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_purchase_docs_no ON purchase_docs(doc_no COLLATE NOCASE)")
        # the Purchase Item list: every purchase line with its part and document columns (rebuilt from Access on each refresh)
        c.execute("CREATE TABLE IF NOT EXISTS purchase_items (id INTEGER PRIMARY KEY, doc_id INTEGER, item_no INTEGER, part_id INTEGER, "
                  "cbf_part_no TEXT DEFAULT '', vendor_part_no TEXT DEFAULT '', part_description TEXT DEFAULT '', size TEXT DEFAULT '', "
                  "qty REAL DEFAULT 0, uom TEXT DEFAULT '', unit_price REAL DEFAULT 0, ext_price REAL DEFAULT 0, expected_date TEXT DEFAULT '', "
                  "part_status TEXT DEFAULT '', notes_part TEXT DEFAULT '', doc_type_id INTEGER, doc_code TEXT DEFAULT '', doc_no TEXT DEFAULT '', "
                  "doc_date TEXT DEFAULT '', doc_status TEXT DEFAULT '', vendor_id INTEGER, vendor TEXT DEFAULT '', job TEXT DEFAULT '', "
                  "received INTEGER DEFAULT 0, search_text TEXT DEFAULT '')")
        c.execute("CREATE INDEX IF NOT EXISTS idx_purchase_items_doc ON purchase_items(doc_id)")
        # the Invoice list: the columns it filters and sorts on, the job's outstanding balance, the whole header as JSON
        c.execute("CREATE TABLE IF NOT EXISTS invoices (id INTEGER PRIMARY KEY, inquiry_id INTEGER, invoice_type TEXT DEFAULT '', "
                           "invoice_no TEXT DEFAULT '', invoice_date TEXT DEFAULT '', bill_to_id INTEGER, customer TEXT DEFAULT '', "
                           "job TEXT DEFAULT '', status TEXT DEFAULT '', total_due REAL DEFAULT 0, balance REAL DEFAULT 0, "
                           "date_created TEXT, date_modified TEXT, search_text TEXT DEFAULT '', data TEXT NOT NULL)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_invoices_job ON invoices(inquiry_id)")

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


    # ── contacts ────────────────────────────────────────────────
    @staticmethod
    def _contact_derived(r: dict) -> dict:
        """Lower-cased, whitespace-normalised copies the per-field search boxes match against. Phones are digits only, one
        block per phone column separated by a space so a search can never run across two numbers."""
        def low(*keys):
            return " ".join(" ".join(str(r.get(k) or "") for k in keys).lower().split())
        return {
            "name_text": low("first_name", "middle_name", "last_name"),
            "phone_digits": " ".join(d for d in ("".join(ch for ch in str(r.get(k) or "") if ch.isdigit()) for k in _CONTACT_PHONES) if d),
            "company_lc": low("company"), "email_lc": low("email"), "city_lc": low("city"),
        }

    @staticmethod
    def _contact_values(r: dict) -> dict:
        v = {c: r.get(c) for c in _CONTACT_COLUMNS}
        v["id"] = int(r["id"])
        v["active"] = 1 if r.get("active", True) else 0
        v["search_text"] = " ".join(str(r.get(k) or "") for k in _CONTACT_SEARCH).lower()
        v.update(MirrorStore._contact_derived(r))
        return v

    def _put_contact(self, r: dict) -> None:
        v = self._contact_values(r)
        cols = list(v)
        self._conn.execute(f"INSERT OR REPLACE INTO contacts ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})", v)

    def replace_contacts(self, rows: Iterable[dict], now: Optional[datetime] = None) -> int:
        """Full swap from Access, except a row the Hub saved a moment ago is kept while Access still shows the older version,
        and a row the Hub created in the last 60 seconds is kept even if Access does not list it yet."""
        incoming = [r for r in rows if r.get("id") is not None]
        cutoff = (now or datetime.now()) - timedelta(seconds=60)
        with self._lock, self._conn:
            self._contact_tombstones = {k: t for k, t in self._contact_tombstones.items() if t >= cutoff}
            incoming = [r for r in incoming if int(r["id"]) not in self._contact_tombstones]
            local = {r["id"]: r["date_modified"] or "" for r in self._conn.execute("SELECT id, date_modified FROM contacts")}
            keep = set()
            for r in incoming:
                mine = local.get(int(r["id"])) or ""
                if mine > (r.get("date_modified") or ""):
                    try:   # only a save from the last minute can still be hiding behind Access's read lag
                        if datetime.fromisoformat(str(mine)) >= cutoff:
                            keep.add(int(r["id"]))
                    except (ValueError, TypeError):
                        pass
            incoming_ids = {int(r["id"]) for r in incoming}
            fresh = set()
            for cid, created in self._conn.execute("SELECT id, date_created FROM contacts").fetchall():
                if cid in incoming_ids or not created:
                    continue
                try:
                    if datetime.fromisoformat(str(created)) >= cutoff:
                        fresh.add(int(cid))
                except (ValueError, TypeError):
                    pass
            doomed = [c for c in local if int(c) not in incoming_ids and int(c) not in fresh]
            for cid in doomed:
                self._conn.execute("DELETE FROM contacts WHERE id = ?", (int(cid),))
            for r in incoming:
                if int(r["id"]) not in keep:
                    self._put_contact(r)
        return len(incoming)

    def upsert_contact(self, row: dict) -> None:
        with self._lock, self._conn:
            self._put_contact(row)

    def remove_contact(self, cid: int, now: Optional[datetime] = None) -> None:
        with self._lock, self._conn:
            self._contact_tombstones[int(cid)] = now or datetime.now()
            self._conn.execute("DELETE FROM contacts WHERE id = ?", (int(cid),))

    @staticmethod
    def _contact_out(r) -> dict:
        d = {k: r[k] for k in _CONTACT_COLUMNS}
        d["active"] = bool(d["active"])
        return d

    def get_contact(self, cid: int) -> Optional[dict]:
        with self._lock:
            r = self._conn.execute("SELECT * FROM contacts WHERE id = ?", (int(cid),)).fetchone()
        return self._contact_out(r) if r else None

    @staticmethod
    def _like(word: str) -> str:
        """A LIKE pattern that matches `word` literally anywhere (pair with ESCAPE '\\')."""
        return "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"

    @staticmethod
    def _contact_where(q: str, contact_type: str, state: str, active: str, company: str = "", name: str = "", email: str = "",
                       phone: str = "", city: str = "") -> tuple:
        where, args = [], []
        like = MirrorStore._like
        for word in (q or "").lower().split():
            where.append("search_text LIKE ?")
            args.append(f"%{word}%")
        # per-field boxes: every word must appear in that field (any order); all boxes and the rest are ANDed
        for col, text in (("company_lc", company), ("name_text", (name or "").replace(",", " ")), ("email_lc", email),
                          ("city_lc", city)):
            for word in (text or "").lower().split():
                where.append(f"{col} LIKE ? ESCAPE '\\'")
                args.append(like(word))
        if (phone or "").strip():
            digits = "".join(ch for ch in phone if ch.isdigit())
            if digits:
                where.append("phone_digits LIKE ? ESCAPE '\\'")
                args.append(like(digits))
            else:   # something was typed but it has no digits, so no phone number can match it
                where.append("0")
        if contact_type == NO_CONTACT_TYPE:
            where.append("(contact_type IS NULL OR TRIM(contact_type) = '')")
        elif contact_type:
            where.append("contact_type = ?")
            args.append(contact_type)
        if state:
            where.append("state = ?")
            args.append(state)
        if active == "active":
            where.append("active = 1")
        elif active == "inactive":
            where.append("active = 0")
        return ((" WHERE " + " AND ".join(where)) if where else ""), args

    def list_contacts(self, q: str = "", contact_type: str = "", state: str = "", active: str = "active", sort: str = "company",
                      desc: bool = False, page: int = 1, page_size: int = 50, *, company: str = "", name: str = "",
                      email: str = "", phone: str = "", city: str = "") -> dict:
        where, args = self._contact_where(q, contact_type, state, active, company, name, email, phone, city)
        order = _CONTACT_SORTS.get(sort, _CONTACT_SORTS["company"])
        page, page_size = max(1, int(page)), max(1, min(int(page_size), 5000))
        with self._lock:
            total = self._conn.execute("SELECT COUNT(*) FROM contacts" + where, args).fetchone()[0]
            rows = self._conn.execute(
                f"SELECT * FROM contacts{where} ORDER BY {order} {'DESC' if desc else 'ASC'}, id LIMIT ? OFFSET ?",
                [*args, page_size, (page - 1) * page_size]).fetchall()
        return {"items": [self._contact_out(r) for r in rows], "total": total}

    def contact_facets(self, q: str = "", contact_type: str = "", state: str = "", active: str = "active", *, company: str = "",
                       name: str = "", email: str = "", phone: str = "", city: str = "") -> dict:
        """The types and states still possible with everything else typed or picked (each list ignores its own filter)."""
        rest = dict(company=company, name=name, email=email, phone=phone, city=city)
        wt, at = self._contact_where(q, "", state, active, **rest)
        ws, as_ = self._contact_where(q, contact_type, "", active, **rest)
        with self._lock:
            types = self._conn.execute(f"SELECT DISTINCT TRIM(contact_type) AS v FROM contacts{wt}", at).fetchall()
            states = self._conn.execute(f"SELECT DISTINCT state AS v FROM contacts{ws}", as_).fetchall()
        return {"types": sorted(r["v"] for r in types if r["v"]), "states": sorted(r["v"] for r in states if r["v"])}

    def contact_type_counts(self, q: str = "", contact_type: str = "", state: str = "", active: str = "active", *, company: str = "",
                            name: str = "", email: str = "", phone: str = "", city: str = "") -> list:
        """How many contacts of each type match the filters: biggest first, 'Job-Location' last, typeless contacts as None."""
        where, args = self._contact_where(q, contact_type, state, active, company, name, email, phone, city)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT NULLIF(TRIM(contact_type), '') AS t, COUNT(*) AS n FROM contacts{where} GROUP BY t", args).fetchall()
        out = [{"contact_type": r["t"], "count": r["n"]} for r in rows]
        out.sort(key=lambda g: (g["contact_type"] == "Job-Location", -g["count"], (g["contact_type"] or "").lower()))
        return out

    def contact_filters(self) -> dict:
        with self._lock:
            types = [r[0] for r in self._conn.execute(
                "SELECT DISTINCT contact_type FROM contacts WHERE contact_type IS NOT NULL ORDER BY contact_type COLLATE NOCASE")]
            states = [r[0] for r in self._conn.execute(
                "SELECT DISTINCT state FROM contacts WHERE state IS NOT NULL AND state <> '' ORDER BY state COLLATE NOCASE")]
        return {"types": types, "states": states}

    # ── part cards (the Parts module) ──────────────────────────────────────────────────────────────
    @staticmethod
    def _part_values(r: dict) -> dict:
        v = {"id": int(r["id"])}
        for c in _PART_TEXT:
            x = r.get(c)
            v[c] = "" if x is None else str(x)
        for c in _PART_INT:
            x = r.get(c)
            v[c] = None if x is None else (1 if x is True else 0 if x is False else int(x))
        for c in _PART_REAL:
            x = r.get(c)
            v[c] = None if x is None else float(x)
        v["search_text"] = " ".join(str(r.get(k) or "") for k in _PART_SEARCH).lower()
        return v

    def _put_part(self, r: dict) -> None:
        v = self._part_values(r)
        cols = list(v)
        self._conn.execute(f"INSERT OR REPLACE INTO part_cards ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})", v)

    def replace_part_cards(self, rows: Iterable[dict], now: Optional[datetime] = None) -> int:
        """Full swap from Access, except a row the Hub saved a moment ago is kept while Access still shows the older version, a row the
        Hub created in the last 60 seconds is kept even if Access does not list it yet, and a deleted row stays hidden for 60 seconds."""
        incoming = [r for r in rows if r.get("id") is not None]
        cutoff = (now or datetime.now()) - timedelta(seconds=60)
        with self._lock, self._conn:
            self._part_tombstones = {k: t for k, t in self._part_tombstones.items() if t >= cutoff}
            incoming = [r for r in incoming if int(r["id"]) not in self._part_tombstones]
            local = {r["id"]: r["date_modified"] or "" for r in self._conn.execute("SELECT id, date_modified FROM part_cards")}
            keep = set()
            for r in incoming:
                mine = local.get(int(r["id"])) or ""
                if mine > (r.get("date_modified") or ""):
                    try:
                        if datetime.fromisoformat(str(mine)) >= cutoff:
                            keep.add(int(r["id"]))
                    except (ValueError, TypeError):
                        pass
            incoming_ids = {int(r["id"]) for r in incoming}
            fresh = set()
            for pid, created in self._conn.execute("SELECT id, date_created FROM part_cards").fetchall():
                if pid in incoming_ids or not created:
                    continue
                try:
                    if datetime.fromisoformat(str(created)) >= cutoff:
                        fresh.add(int(pid))
                except (ValueError, TypeError):
                    pass
            for pid in [p for p in local if int(p) not in incoming_ids and int(p) not in fresh]:
                self._conn.execute("DELETE FROM part_cards WHERE id = ?", (int(pid),))
            for r in incoming:
                if int(r["id"]) not in keep:
                    self._put_part(r)
        return len(incoming)

    def upsert_part_card(self, row: dict) -> None:
        with self._lock, self._conn:
            self._put_part(row)

    def remove_part_card(self, pid: int, now: Optional[datetime] = None) -> None:
        with self._lock, self._conn:
            self._part_tombstones[int(pid)] = now or datetime.now()
            self._conn.execute("DELETE FROM part_cards WHERE id = ?", (int(pid),))

    @staticmethod
    def _part_out(r) -> dict:
        d = {k: r[k] for k in _PART_COLUMNS}
        for k in ("part_picture", "notes", "website", "purpose"):
            d[k] = d[k] or None
        d["discontinued"], d["has_image"] = bool(d["discontinued"]), bool(d["has_image"])
        d["duplicate_number"] = bool(r["duplicate_number"])
        return d

    _PART_SELECT = ("SELECT p.*, (p.cbf_part_no <> '' AND (SELECT COUNT(*) FROM part_cards d "
                    "WHERE d.cbf_part_no = p.cbf_part_no COLLATE NOCASE) > 1) AS duplicate_number FROM part_cards p")

    def part_numbers(self) -> list:
        with self._lock:
            return [{"id": r[0], "cbf_part_no": r[1]} for r in self._conn.execute("SELECT id, cbf_part_no FROM part_cards WHERE cbf_part_no <> ''")]

    def picture_refs(self) -> list:
        """(id, cbf_part_no, vendor_part_no, part_picture) of every part card: who else might use a picture file."""
        with self._lock:
            return [dict(id=r[0], cbf_part_no=r[1] or "", vendor_part_no=r[2] or "", part_picture=r[3] or "")
                    for r in self._conn.execute("SELECT id, cbf_part_no, vendor_part_no, part_picture FROM part_cards")]

    def set_part_has_image(self, cbf: str, has_image: bool) -> None:
        """Show a changed picture in the app's parts list now, instead of at the next refresh."""
        with self._lock, self._conn:
            self._conn.execute("UPDATE parts SET has_image = ? WHERE cbf_part_no = ? COLLATE NOCASE", (1 if has_image else 0, cbf))

    def get_part_card(self, pid: int) -> Optional[dict]:
        with self._lock:
            r = self._conn.execute(self._PART_SELECT + " WHERE p.id = ?", (int(pid),)).fetchone()
        return self._part_out(r) if r else None

    @staticmethod
    def _part_where(q, part_type_id, vendor_id, finish_id, cbf, vendor_part, description, discontinued, priced=False) -> tuple:
        where, args = [], []
        if priced:       # only parts that have a purchase price or a sales price
            where.append("(COALESCE(p.purchase_price, 0) > 0 OR COALESCE(p.sales_price, 0) > 0)")
        like = MirrorStore._like
        for word in (q or "").lower().split():
            where.append("p.search_text LIKE ? ESCAPE '\\'")
            args.append(like(word))
        for col, text in (("p.cbf_part_no", cbf), ("p.vendor_part_no", vendor_part), ("p.part_description", description)):
            for word in (text or "").lower().split():
                where.append(f"LOWER({col}) LIKE ? ESCAPE '\\'")
                args.append(like(word))
        for col, val in (("p.part_type_id", part_type_id), ("p.vendor_id", vendor_id), ("p.finish_id", finish_id)):
            if val not in (None, ""):
                where.append(f"{col} = ?")
                args.append(int(val))
        if discontinued == "no":
            where.append("p.discontinued = 0")
        elif discontinued == "yes":
            where.append("p.discontinued = 1")
        return ((" WHERE " + " AND ".join(where)) if where else ""), args

    def list_part_cards(self, q: str = "", part_type_id=None, vendor_id=None, finish_id=None, cbf: str = "", vendor_part: str = "",
                        description: str = "", discontinued: str = "no", sort: str = "cbf", desc: bool = False, page: int = 1,
                        page_size: int = 50, priced: bool = False) -> dict:
        where, args = self._part_where(q, part_type_id, vendor_id, finish_id, cbf, vendor_part, description, discontinued, priced)
        order = _PART_SORTS.get(sort, _PART_SORTS["cbf"])
        page, page_size = max(1, int(page)), max(1, min(int(page_size), 5000))
        with self._lock:
            total = self._conn.execute("SELECT COUNT(*) FROM part_cards p" + where, args).fetchone()[0]
            rows = self._conn.execute(f"{self._PART_SELECT}{where} ORDER BY {order} {'DESC' if desc else 'ASC'}, p.id LIMIT ? OFFSET ?",
                                      [*args, page_size, (page - 1) * page_size]).fetchall()
        return {"items": [self._part_out(r) for r in rows], "total": total}

    def part_type_counts(self, q: str = "", part_type_id=None, vendor_id=None, finish_id=None, cbf: str = "", vendor_part: str = "",
                         description: str = "", discontinued: str = "no", priced: bool = False) -> list:
        """Parts per type for the filters (the type filter itself is ignored so the chips always show every type)."""
        where, args = self._part_where(q, None, vendor_id, finish_id, cbf, vendor_part, description, discontinued, priced)
        with self._lock:
            rows = self._conn.execute(f"SELECT p.part_type_id AS i, p.part_type AS t, COUNT(*) AS n FROM part_cards p{where} "
                                      "GROUP BY p.part_type_id, p.part_type", args).fetchall()
        out = [{"part_type_id": r["i"], "part_type": r["t"] or "No type", "count": r["n"]} for r in rows]
        out.sort(key=lambda g: (-g["count"], g["part_type"].lower()))
        return out

    def part_facets(self, q: str = "", part_type_id=None, vendor_id=None, finish_id=None, cbf: str = "", vendor_part: str = "",
                    description: str = "", discontinued: str = "no", priced: bool = False) -> dict:
        """The vendor, finish and type ids that still have parts under the other filters. Each list ignores its own filter, so the
        chosen value stays in its list and the person can still switch to a sibling."""
        out = {}
        for key, col, own in (("vendors", "vendor_id", "vendor_id"), ("finishes", "finish_id", "finish_id"), ("types", "part_type_id", "part_type_id")):
            args = dict(part_type_id=part_type_id, vendor_id=vendor_id, finish_id=finish_id)
            args[own] = None
            where, a = self._part_where(q, args["part_type_id"], args["vendor_id"], args["finish_id"], cbf, vendor_part, description, discontinued, priced)
            with self._lock:
                rows = self._conn.execute(f"SELECT DISTINCT p.{col} FROM part_cards p{where}", a).fetchall()
            out[key] = sorted(r[0] for r in rows if r[0] is not None)
        return out

    def replace_finishes(self, rows: Iterable[dict]) -> int:
        rows = [r for r in rows if r.get("id") is not None]
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM finishes")
            for r in rows:
                self._conn.execute("INSERT INTO finishes (id, code, color, description, multiplier, warranty, std_warranty, extended_warranty, "
                                   "tubelite_setup_cost) VALUES (:id, :code, :color, :description, :multiplier, :warranty, :std_warranty, "
                                   ":extended_warranty, :tubelite_setup_cost)",
                                   {k: r.get(k) for k in ("id", "code", "color", "description", "multiplier", "warranty", "std_warranty",
                                                          "extended_warranty", "tubelite_setup_cost")})
        return len(rows)

    def get_finishes(self) -> list:
        with self._lock:
            return [dict(r) for r in self._conn.execute("SELECT * FROM finishes ORDER BY id").fetchall()]

    # ── purchase documents (the Purchasing module) ─────────────────────────────────────────────────────
    @staticmethod
    def _purchase_values(r: dict) -> dict:
        return {"id": int(r["id"]), "doc_type_id": r.get("doc_type_id"), "doc_type": r.get("doc_type") or "", "doc_no": r.get("doc_no") or "",
                "vendor_id": r.get("vendor_id"), "vendor": r.get("vendor") or "", "project_id": r.get("project_id"), "job": r.get("job") or "",
                "status": r.get("status") or "", "doc_date": str(r.get("doc_date") or ""), "line_count": int(r.get("line_count") or 0),
                "total": float(r.get("total") or 0), "received": 1 if _purchasing_rules.is_receiving(r) else 0,
                "date_created": r.get("date_created"), "date_modified": r.get("date_modified"),
                "search_text": " ".join(str(r.get(k) or "") for k in _PURCHASE_SEARCH).lower(), "data": json.dumps(r, default=str)}

    def _put_purchase(self, r: dict) -> None:
        v = self._purchase_values(r)
        cols = list(v)
        self._conn.execute(f"INSERT OR REPLACE INTO purchase_docs ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})", v)

    def replace_purchase_docs(self, rows: Iterable[dict], now: Optional[datetime] = None) -> int:
        """Full swap from Access, except a row the Hub saved a moment ago is kept while Access still shows the older version, a row the
        Hub created in the last 60 seconds is kept even if Access does not list it yet, and a deleted row stays hidden for 60 seconds."""
        incoming = [r for r in rows if r.get("id") is not None]
        cutoff = (now or datetime.now()) - timedelta(seconds=60)
        with self._lock, self._conn:
            self._purchase_tombstones = {k: t for k, t in self._purchase_tombstones.items() if t >= cutoff}
            incoming = [r for r in incoming if int(r["id"]) not in self._purchase_tombstones]
            local = {r["id"]: r["date_modified"] or "" for r in self._conn.execute("SELECT id, date_modified FROM purchase_docs")}
            keep = set()
            for r in incoming:
                mine = local.get(int(r["id"])) or ""
                if mine > (r.get("date_modified") or ""):
                    try:
                        if datetime.fromisoformat(str(mine)) >= cutoff:
                            keep.add(int(r["id"]))
                    except (ValueError, TypeError):
                        pass
            incoming_ids = {int(r["id"]) for r in incoming}
            fresh = set()
            for did, created in self._conn.execute("SELECT id, date_created FROM purchase_docs").fetchall():
                if did in incoming_ids or not created:
                    continue
                try:
                    if datetime.fromisoformat(str(created)) >= cutoff:
                        fresh.add(int(did))
                except (ValueError, TypeError):
                    pass
            for did in [d for d in local if int(d) not in incoming_ids and int(d) not in fresh]:
                self._conn.execute("DELETE FROM purchase_docs WHERE id = ?", (int(did),))
            for r in incoming:
                if int(r["id"]) not in keep:
                    self._put_purchase(r)
        return len(incoming)

    def upsert_purchase_doc(self, row: dict) -> None:
        with self._lock, self._conn:
            self._put_purchase(row)
            self._sync_item_header(row)

    def remove_purchase_doc(self, doc_id: int, now: Optional[datetime] = None) -> None:
        with self._lock, self._conn:
            self._purchase_tombstones[int(doc_id)] = now or datetime.now()
            self._conn.execute("DELETE FROM purchase_docs WHERE id = ?", (int(doc_id),))

    @staticmethod
    def _purchase_out(r) -> dict:
        d = json.loads(r["data"])
        d.update(line_count=r["line_count"], total=r["total"], received=bool(r["received"]))
        return d

    def get_purchase_doc(self, doc_id: int) -> Optional[dict]:
        with self._lock:
            r = self._conn.execute("SELECT * FROM purchase_docs WHERE id = ?", (int(doc_id),)).fetchone()
        return self._purchase_out(r) if r else None

    def purchase_doc_numbers(self) -> list:
        with self._lock:
            return [{"id": r[0], "doc_type_id": r[1], "doc_no": r[2]}
                    for r in self._conn.execute("SELECT id, doc_type_id, doc_no FROM purchase_docs WHERE doc_no <> ''")]

    # ── the Purchase Item list ───────────────────────────────────────────────────────────────────────
    _ITEM_COLS = ("id", "doc_id", "item_no", "part_id", "cbf_part_no", "vendor_part_no", "part_description", "size", "qty", "uom", "unit_price",
                  "ext_price", "expected_date", "part_status", "notes_part", "doc_type_id", "doc_code", "doc_no", "doc_date", "doc_status",
                  "vendor_id", "vendor", "job", "received", "search_text")

    def _put_items(self, rows: Iterable[dict]) -> None:
        cols = self._ITEM_COLS
        self._conn.executemany(f"INSERT OR REPLACE INTO purchase_items ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})",
                               [{**{c: r.get(c) for c in cols}, "received": int(bool(r.get("received")))} for r in rows])

    def replace_purchase_items(self, rows: Iterable[dict], now: Optional[datetime] = None) -> int:
        """Full swap from Access, except the documents whose lines the Hub saved in the last 60 seconds (Access may still show the old ones)."""
        cutoff = (now or datetime.now()) - timedelta(seconds=60)
        with self._lock, self._conn:
            self._item_recent = {k: t for k, t in self._item_recent.items() if t >= cutoff}
            keep = list(self._item_recent)
            marks = ",".join("?" * len(keep))
            self._conn.execute("DELETE FROM purchase_items" + (f" WHERE doc_id NOT IN ({marks})" if keep else ""), keep)
            self._put_items(r for r in rows if r.get("doc_id") not in self._item_recent)
            return self._conn.execute("SELECT COUNT(*) FROM purchase_items").fetchone()[0]

    def replace_items_for_doc(self, doc_id: int, rows: Iterable[dict], now: Optional[datetime] = None) -> None:
        """The lines the Hub just saved for one document."""
        with self._lock, self._conn:
            self._item_recent[int(doc_id)] = now or datetime.now()
            self._conn.execute("DELETE FROM purchase_items WHERE doc_id = ?", (int(doc_id),))
            self._put_items(rows)

    def remove_items_for_doc(self, doc_id: int, now: Optional[datetime] = None) -> None:
        self.replace_items_for_doc(doc_id, [], now)

    def _sync_item_header(self, row: dict) -> None:
        """A document's header changed: the columns its lines carry follow it."""
        self._conn.execute("UPDATE purchase_items SET doc_type_id = ?, doc_code = ?, doc_no = ?, doc_date = ?, doc_status = ?, vendor_id = ?, "
                           "vendor = ?, job = ?, received = ? WHERE doc_id = ?",
                           (row.get("doc_type_id"), row.get("doc_code") or "", row.get("doc_no") or "", str(row.get("doc_date") or "")[:10],
                            row.get("status") or "", row.get("vendor_id"), row.get("vendor") or "", row.get("job") or "",
                            int(bool(row.get("received"))), int(row["id"])))

    @staticmethod
    def _item_where(q, doc_type_id, vendor_id, status, date_from, date_to, received, number="", vendor_q="", job_q="", part_q="") -> tuple:
        where, args = [], []
        for col, text in (("doc_no", number), ("vendor", vendor_q), ("job", job_q), ("cbf_part_no || ' ' || vendor_part_no || ' ' || part_description", part_q)):
            text = (text or "").strip().lower()
            if text:
                where.append(f"lower({col}) LIKE ? ESCAPE '\\'")
                args.append(MirrorStore._like(text))
        for word in (q or "").lower().split():
            where.append("search_text LIKE ? ESCAPE '\\'")
            args.append(MirrorStore._like(word))
        for col, val in (("doc_type_id", doc_type_id), ("vendor_id", vendor_id)):
            if val not in (None, ""):
                where.append(f"{col} = ?")
                args.append(int(val))
        if status:
            where.append("doc_status = ?")
            args.append(status)
        if date_from:
            where.append("substr(doc_date, 1, 10) >= ?")
            args.append(str(date_from)[:10])
        if date_to:
            where.append("substr(doc_date, 1, 10) <= ?")
            args.append(str(date_to)[:10])
        if not received:
            where.append("received = 0")
        return ((" WHERE " + " AND ".join(where)) if where else ""), args

    _ITEM_SORTS = {"date": "doc_date", "type": "doc_code", "number": "doc_no COLLATE NOCASE", "vendor": "vendor COLLATE NOCASE",
                   "job": "job COLLATE NOCASE", "part": "cbf_part_no COLLATE NOCASE", "description": "part_description COLLATE NOCASE",
                   "qty": "qty", "price": "unit_price", "ext": "ext_price", "status": "doc_status"}

    def list_purchase_items(self, q: str = "", doc_type_id=None, vendor_id=None, status: str = "", date_from: str = "", date_to: str = "",
                            received: bool = False, sort: str = "date", desc: bool = True, page: int = 1, page_size: int = 50,
                            number: str = "", vendor_q: str = "", job_q: str = "", part_q: str = "") -> dict:
        where, args = self._item_where(q, doc_type_id, vendor_id, status, date_from, date_to, received, number, vendor_q, job_q, part_q)
        cwhere, cargs = self._item_where(q, None, vendor_id, status, date_from, date_to, received, number, vendor_q, job_q, part_q)
        order = self._ITEM_SORTS.get(sort, self._ITEM_SORTS["date"])
        page, page_size = max(1, int(page)), max(1, min(int(page_size), 5000))
        with self._lock:
            total, ext = self._conn.execute("SELECT COUNT(*), COALESCE(SUM(ext_price), 0) FROM purchase_items" + where, args).fetchone()
            rows = self._conn.execute(f"SELECT * FROM purchase_items{where} ORDER BY {order} {'DESC' if desc else 'ASC'}, doc_id, item_no, id LIMIT ? OFFSET ?",
                                      [*args, page_size, (page - 1) * page_size]).fetchall()
            counts = self._conn.execute(f"SELECT doc_type_id AS i, MAX(doc_code) AS c, COUNT(*) AS n FROM purchase_items{cwhere} GROUP BY doc_type_id", cargs).fetchall()
        types = {t["id"]: t["name"] for t in (self.get_meta("purchasing_lookups") or {}).get("types", [])}
        chips = [{"doc_type_id": r["i"], "doc_type": types.get(r["i"]) or r["c"] or "No type", "count": r["n"]} for r in counts]
        chips.sort(key=lambda g: (g["doc_type_id"] is None, g["doc_type_id"] or 0))
        return {"items": [{**dict(r), "received": bool(r["received"])} for r in rows], "total": total, "sum": round(ext, 2), "counts": chips}

    def part_names(self) -> dict:
        """{part id: (CBF number, vendor part number, description)} from the Parts cards, for the Item list."""
        with self._lock:
            return {r[0]: {"cbf_part_no": r[1], "vendor_part_no": r[2], "part_description": r[3]}
                    for r in self._conn.execute("SELECT id, cbf_part_no, vendor_part_no, part_description FROM part_cards")}

    def purchase_chain_rows(self) -> list:
        """The light columns of every purchase document plus RefPO, for matching a document to its order (a few thousand rows)."""
        with self._lock:
            rows = self._conn.execute("SELECT id, doc_type_id, doc_type, doc_no, vendor, status, doc_date, total, line_count, received, "
                                      "json_extract(data, '$.ref_po') AS ref_po FROM purchase_docs").fetchall()
        return [{**dict(r), "received": bool(r["received"])} for r in rows]

    @staticmethod
    def _purchase_where(q, doc_type_id, vendor_id, project_id, status, date_from, date_to, received, fields=None, ids=None) -> tuple:
        where, args = [], []
        if ids is not None:                      # "needs attention": only these documents
            where.append("id IN (SELECT value FROM json_each(?))")
            args.append(json.dumps(sorted(int(i) for i in ids)))
        # per-field boxes (Access's "contains"): the typed text as one piece, case-insensitive, ANDed with everything else.
        # notes and the reference columns live only in the JSON header, so they are read with json_extract (no schema change)
        ref = " || ' ' || ".join(f"COALESCE(json_extract(data, '$.{k}'), '')" for k in ("ref_po", "ref_doc1_no", "ref_doc2_no", "ref_doc3_no"))
        cols = {"number": "doc_no", "vendor_q": "vendor", "job_q": "job", "ref": ref, "notes": "COALESCE(json_extract(data, '$.notes'), '')"}
        for key, text in (fields or {}).items():
            text = (text or "").strip().lower()
            if text and key in cols:
                where.append(f"lower({cols[key]}) LIKE ? ESCAPE '\\'")
                args.append(MirrorStore._like(text))
        for word in (q or "").lower().split():
            where.append("search_text LIKE ? ESCAPE '\\'")
            args.append(MirrorStore._like(word))
        for col, val in (("doc_type_id", doc_type_id), ("vendor_id", vendor_id), ("project_id", project_id)):
            if val not in (None, ""):
                where.append(f"{col} = ?")
                args.append(int(val))
        if status:
            where.append("status = ?")
            args.append(status)
        if date_from:
            where.append("substr(doc_date, 1, 10) >= ?")
            args.append(str(date_from)[:10])
        if date_to:
            where.append("substr(doc_date, 1, 10) <= ?")
            args.append(str(date_to)[:10])
        if not received:
            where.append("received = 0")
        return ((" WHERE " + " AND ".join(where)) if where else ""), args

    def list_purchase_docs(self, q: str = "", doc_type_id=None, vendor_id=None, project_id=None, status: str = "", date_from: str = "",
                           date_to: str = "", received: bool = False, sort: str = "date", desc: bool = True, page: int = 1,
                           page_size: int = 50, number: str = "", vendor_q: str = "", job_q: str = "", ref: str = "", notes: str = "",
                           ids=None) -> dict:
        where, args = self._purchase_where(q, doc_type_id, vendor_id, project_id, status, date_from, date_to, received,
                                           dict(number=number, vendor_q=vendor_q, job_q=job_q, ref=ref, notes=notes), ids)
        order = _PURCHASE_SORTS.get(sort, _PURCHASE_SORTS["date"])
        page, page_size = max(1, int(page)), max(1, min(int(page_size), 5000))
        with self._lock:
            total = self._conn.execute("SELECT COUNT(*) FROM purchase_docs" + where, args).fetchone()[0]
            rows = self._conn.execute(f"SELECT * FROM purchase_docs{where} ORDER BY {order} {'DESC' if desc else 'ASC'}, id LIMIT ? OFFSET ?",
                                      [*args, page_size, (page - 1) * page_size]).fetchall()
        return {"items": [self._purchase_out(r) for r in rows], "total": total}

    def purchase_type_counts(self, q: str = "", doc_type_id=None, vendor_id=None, project_id=None, status: str = "", date_from: str = "",
                             date_to: str = "", received: bool = False, number: str = "", vendor_q: str = "", job_q: str = "", ref: str = "",
                             notes: str = "", ids=None) -> list:
        """Documents per type for the filters (the type filter itself is ignored so the chips always show every type), in type order."""
        where, args = self._purchase_where(q, None, vendor_id, project_id, status, date_from, date_to, received,
                                           dict(number=number, vendor_q=vendor_q, job_q=job_q, ref=ref, notes=notes), ids)
        with self._lock:
            rows = self._conn.execute(f"SELECT doc_type_id AS i, doc_type AS t, COUNT(*) AS n FROM purchase_docs{where} "
                                      "GROUP BY doc_type_id, doc_type", args).fetchall()
        out = [{"doc_type_id": r["i"], "doc_type": r["t"] or "No type", "count": r["n"]} for r in rows]
        out.sort(key=lambda g: (g["doc_type_id"] is None, g["doc_type_id"] or 0))
        return out

    # ── invoices (the Invoice module) ─────────────────────────────────────────────────────────────────
    def purchase_facets(self, q: str = "", doc_type_id=None, vendor_id=None, project_id=None, status: str = "", date_from: str = "",
                        date_to: str = "", received: bool = False, number: str = "", vendor_q: str = "", job_q: str = "", ref: str = "",
                        notes: str = "", ids=None) -> dict:
        """The vendors and statuses still possible with everything else typed or picked (each list ignores its own filter),
        so a dropdown only offers choices that would find something."""
        fields = dict(number=number, vendor_q=vendor_q, job_q=job_q, ref=ref, notes=notes)
        wv, av = self._purchase_where(q, doc_type_id, None, project_id, status, date_from, date_to, received, fields, ids)
        ws, as_ = self._purchase_where(q, doc_type_id, vendor_id, project_id, "", date_from, date_to, received, fields, ids)
        with self._lock:
            vendors = self._conn.execute(f"SELECT DISTINCT vendor_id AS i FROM purchase_docs{wv}{' AND' if wv else ' WHERE'} vendor_id IS NOT NULL", av).fetchall()
            statuses = self._conn.execute(f"SELECT DISTINCT status AS s FROM purchase_docs{ws}{' AND' if ws else ' WHERE'} status <> ''", as_).fetchall()
        return {"vendor_ids": sorted(r["i"] for r in vendors), "statuses": sorted(r["s"] for r in statuses)}

    @staticmethod
    def _invoice_values(r: dict) -> dict:
        return {"id": int(r["id"]), "inquiry_id": r.get("inquiry_id"), "invoice_type": r.get("invoice_type") or "",
                "invoice_no": r.get("invoice_no") or "", "invoice_date": str(r.get("invoice_date") or ""), "bill_to_id": r.get("bill_to_id"),
                "customer": r.get("customer") or "", "job": r.get("job") or "", "status": _invoice_rules.norm_status(r.get("status")) if r.get("status") else "",
                "total_due": float(r.get("total_due") or 0), "balance": float(r.get("balance") or 0),
                "date_created": r.get("date_created"), "date_modified": r.get("date_modified"),
                "search_text": " ".join(str(r.get(k) or "") for k in _INVOICE_SEARCH).lower(), "data": json.dumps(r, default=str)}

    def _put_invoice(self, r: dict) -> None:
        v = self._invoice_values(r)
        cols = list(v)
        self._conn.execute(f"INSERT OR REPLACE INTO invoices ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})", v)

    def replace_invoices(self, rows: Iterable[dict], now: Optional[datetime] = None) -> int:
        """Full swap from Access, except a row the Hub saved a moment ago is kept while Access still shows the older version, a row the
        Hub created in the last 60 seconds is kept even if Access does not list it yet, and a deleted row stays hidden for 60 seconds."""
        incoming = [r for r in rows if r.get("id") is not None]
        cutoff = (now or datetime.now()) - timedelta(seconds=60)

        def recent(stamp) -> bool:
            try:
                return bool(stamp) and datetime.fromisoformat(str(stamp)) >= cutoff
            except (ValueError, TypeError):
                return False
        with self._lock, self._conn:
            self._invoice_tombstones = {k: t for k, t in self._invoice_tombstones.items() if t >= cutoff}
            incoming = [r for r in incoming if int(r["id"]) not in self._invoice_tombstones]
            local = {r["id"]: (r["date_modified"] or "", r["date_created"]) for r in self._conn.execute("SELECT id, date_modified, date_created FROM invoices")}
            keep = {int(r["id"]) for r in incoming if (local.get(int(r["id"])) or ("",))[0] > (r.get("date_modified") or "")
                    and recent(local[int(r["id"])][0])}
            ids = {int(r["id"]) for r in incoming}
            for iid, (_mod, created) in local.items():
                if int(iid) not in ids and not recent(created):
                    self._conn.execute("DELETE FROM invoices WHERE id = ?", (int(iid),))
            for r in incoming:
                if int(r["id"]) not in keep:
                    self._put_invoice(r)
        return len(incoming)

    def upsert_invoice(self, row: dict) -> None:
        with self._lock, self._conn:
            self._put_invoice(row)

    def remove_invoice(self, invoice_id: int, now: Optional[datetime] = None) -> None:
        with self._lock, self._conn:
            self._invoice_tombstones[int(invoice_id)] = now or datetime.now()
            self._conn.execute("DELETE FROM invoices WHERE id = ?", (int(invoice_id),))

    @staticmethod
    def _invoice_out(r) -> dict:
        d = json.loads(r["data"])
        d["balance"] = r["balance"]
        return d

    def get_invoice(self, invoice_id: int) -> Optional[dict]:
        with self._lock:
            r = self._conn.execute("SELECT * FROM invoices WHERE id = ?", (int(invoice_id),)).fetchone()
        return self._invoice_out(r) if r else None

    def invoice_numbers(self) -> list:
        with self._lock:
            return [{"id": r[0], "invoice_no": r[1]} for r in self._conn.execute("SELECT id, invoice_no FROM invoices WHERE invoice_no <> ''")]

    def invoices_for_job(self, inquiry_id: int) -> list:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM invoices WHERE inquiry_id = ? ORDER BY invoice_date, id", (int(inquiry_id),)).fetchall()
        return [self._invoice_out(r) for r in rows]

    def set_job_balance(self, inquiry_id: int, outstanding: float) -> None:
        """Every invoice of the job shows the job's outstanding balance."""
        with self._lock, self._conn:
            self._conn.execute("UPDATE invoices SET balance = ? WHERE inquiry_id = ?", (float(outstanding), int(inquiry_id)))

    @staticmethod
    def _invoice_where(q, invoice_type, status, date_from, date_to, inquiry_id, fields=None) -> tuple:
        where, args = [], []
        cols = {"number": "invoice_no", "customer_q": "customer", "job_q": "job || ' ' || COALESCE(json_extract(data, '$.job_no'), '')",
                "notes": "COALESCE(json_extract(data, '$.notes'), '')"}
        for key, text in (fields or {}).items():
            text = (text or "").strip().lower()
            if text and key in cols:
                where.append(f"lower({cols[key]}) LIKE ? ESCAPE '\\'")
                args.append(MirrorStore._like(text))
        for word in (q or "").lower().split():
            where.append("search_text LIKE ? ESCAPE '\\'")
            args.append(MirrorStore._like(word))
        for col, val in (("invoice_type", invoice_type), ("status", status)):
            if val:
                where.append(f"{col} = ?")
                args.append(val)
        if inquiry_id not in (None, ""):
            where.append("inquiry_id = ?")
            args.append(int(inquiry_id))
        if date_from:
            where.append("substr(invoice_date, 1, 10) >= ?")
            args.append(str(date_from)[:10])
        if date_to:
            where.append("substr(invoice_date, 1, 10) <= ?")
            args.append(str(date_to)[:10])
        return ((" WHERE " + " AND ".join(where)) if where else ""), args

    def list_invoices(self, q: str = "", invoice_type: str = "", status: str = "", date_from: str = "", date_to: str = "", inquiry_id=None,
                      sort: str = "date", desc: bool = True, page: int = 1, page_size: int = 50, number: str = "", customer_q: str = "",
                      job_q: str = "", notes: str = "") -> dict:
        where, args = self._invoice_where(q, invoice_type, status, date_from, date_to, inquiry_id,
                                          dict(number=number, customer_q=customer_q, job_q=job_q, notes=notes))
        order = _INVOICE_SORTS.get(sort, _INVOICE_SORTS["date"])
        page, page_size = max(1, int(page)), max(1, min(int(page_size), 5000))
        with self._lock:
            total = self._conn.execute("SELECT COUNT(*) FROM invoices" + where, args).fetchone()[0]
            rows = self._conn.execute(f"SELECT * FROM invoices{where} ORDER BY {order} {'DESC' if desc else 'ASC'}, id LIMIT ? OFFSET ?",
                                      [*args, page_size, (page - 1) * page_size]).fetchall()
        return {"items": [self._invoice_out(r) for r in rows], "total": total}

    def invoice_facets(self, q: str = "", invoice_type: str = "", status: str = "", date_from: str = "", date_to: str = "", inquiry_id=None,
                       number: str = "", customer_q: str = "", job_q: str = "", notes: str = "") -> dict:
        """The statuses still possible with the search and the other filters (the status list ignores its own choice)."""
        where, args = self._invoice_where(q, invoice_type, "", date_from, date_to, inquiry_id,
                                          dict(number=number, customer_q=customer_q, job_q=job_q, notes=notes))
        with self._lock:
            rows = self._conn.execute(f"SELECT DISTINCT status AS s FROM invoices{where}", args).fetchall()
        return {"statuses": sorted(r["s"] for r in rows if r["s"])}

    def invoice_names(self) -> dict:
        """The types and statuses the saved invoices actually use."""
        with self._lock:
            return {c: sorted(r[0] for r in self._conn.execute(f"SELECT DISTINCT {c} FROM invoices").fetchall() if r[0]) for c in ("invoice_type", "status")}

    def invoice_type_counts(self, q: str = "", invoice_type: str = "", status: str = "", date_from: str = "", date_to: str = "", inquiry_id=None,
                            number: str = "", customer_q: str = "", job_q: str = "", notes: str = "") -> list:
        """Invoices per type for the filters, always the three types in order (the type filter itself is ignored so every chip shows)."""
        where, args = self._invoice_where(q, "", status, date_from, date_to, inquiry_id,
                                          dict(number=number, customer_q=customer_q, job_q=job_q, notes=notes))
        with self._lock:
            n = dict(self._conn.execute(f"SELECT invoice_type, COUNT(*) FROM invoices{where} GROUP BY invoice_type", args).fetchall())
        import invoice_rules
        names = list(invoice_rules.type_names() or _INVOICE_TYPES)
        names += [t for t in n if t and t not in names]            # a type still on saved invoices after it was renamed in Access keeps its chip
        return [{"invoice_type": t, "count": int(n.get(t, 0))} for t in names]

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
                "duplicate_of": r.get("duplicate_of"),
                "recipient_override": (r.get("recipient_override") or "").strip(),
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
                    has_customer_email, is_broken_link, do_not_contact, duplicate_of, recipient_override,
                    extra_json, updated_at
                ) VALUES (
                    :inquiry_id, :inquiry_number, :inquiry_date, :customer_id, :customer_name,
                    :customer_company, :customer_email, :customer_phone, :project_id,
                    :job_site_name, :job_site_address, :status_id, :status_name,
                    :source_id, :source_name, :role_id, :role_name, :project_type_id,
                    :project_type_name, :project_info, :project_details, :recorded_by,
                    :has_customer_email, :is_broken_link, :do_not_contact, :duplicate_of, :recipient_override,
                    :extra_json, :updated_at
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

    @staticmethod
    def _inquiry_where(q: str = "", status: str = "", source: str = "", has_email: str = "", year: str = "",
                       dnc: str = "exclude", skip: tuple = ()) -> tuple:
        """The WHERE for the Quotes filters; `skip` names filters to leave out (a dropdown offers what the OTHER filters leave)."""
        where_clauses = []
        params = []

        # Do-not-contact quotes are kept off the working list; "only" is the DNC page.
        dnc_clean = (dnc or "exclude").strip().lower()
        if dnc_clean == "only":
            where_clauses.append("do_not_contact = 1")
        elif dnc_clean != "all":
            where_clauses.append("do_not_contact = 0")

        yr_clean = "" if "year" in skip else (year or "").strip()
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

        st_clean = "" if "status" in skip else (status or "").strip()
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

        src_clean = "" if "source" in skip else (source or "").strip()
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
        elif he_clean in ("dup", "duplicates"):
            # Possible duplicates: the same job (same text) going to the same address, more than once.
            where_clauses.append(
                "inquiry_id IN (SELECT a.inquiry_id FROM inquiries a JOIN ("
                "SELECT LOWER(customer_email) AS e, LOWER(project_info) AS p FROM inquiries "
                "WHERE customer_email <> '' AND TRIM(project_info) <> '' AND do_not_contact = 0 GROUP BY e, p HAVING COUNT(*) > 1) d "
                "ON LOWER(a.customer_email) = d.e AND LOWER(a.project_info) = d.p WHERE a.do_not_contact = 0)")

        where_sql = f" WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        return where_sql, params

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
        where_sql, params = self._inquiry_where(q, status, source, has_email, year, dnc)

        count_sql = f"SELECT COUNT(*) AS total FROM inquiries{where_sql}"
        cur = self._conn.execute(count_sql, tuple(params))
        total = cur.fetchone()["total"]

        cols = ", ".join(_INQUIRY_COLUMNS)
        data_sql = (
            f"SELECT {cols} FROM inquiries{where_sql} "
            f"ORDER BY CASE WHEN inquiry_date IS NULL OR inquiry_date = '' THEN 0 ELSE 1 END DESC, "
            f"inquiry_date DESC, inquiry_id DESC "
            f"{'LIMIT ? OFFSET ?' if limit and limit > 0 else ''}"
        )
        cur = self._conn.execute(data_sql, tuple(params + ([max(1, limit), max(0, offset)] if limit and limit > 0 else [])))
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

    def duplicate_counts(self, items: Iterable[dict]) -> dict[int, int]:
        """{inquiry_id: how many OTHER working quotes have the same email and the same job text} for the quotes given (only those with any)."""
        # A quote with no job text cannot be called a duplicate of anything.
        items = [it for it in items if (it.get("customer_email") or "").strip() and (it.get("project_info") or "").strip()
                 and it.get("inquiry_id") is not None]
        if not items:
            return {}
        emails = sorted({it["customer_email"].strip().lower() for it in items})
        counts: dict[tuple, int] = {}
        for i in range(0, len(emails), 500):
            part = emails[i:i + 500]
            for r in self._conn.execute(
                    f"SELECT LOWER(customer_email) AS e, LOWER(project_info) AS p, COUNT(*) AS n FROM inquiries "
                    f"WHERE do_not_contact = 0 AND LOWER(customer_email) IN ({','.join('?' for _ in part)}) GROUP BY e, p", part):
                counts[(r["e"], r["p"])] = r["n"]
        out = {}
        for it in items:
            n = counts.get((it["customer_email"].strip().lower(), (it.get("project_info") or "").strip().lower()), 1) - 1
            if n > 0 and not it.get("do_not_contact"):
                out[int(it["inquiry_id"])] = n
        return out

    def add_inquiry(self, item: dict) -> None:
        """Show a quote the Hub has just filed in Access at once (a copy for another recipient); the next refresh re-reads the real row."""
        row = {c: item.get(c) for c in _INQUIRY_COLUMNS}
        row["extra_json"] = item.get("extra_json")
        row["updated_at"] = _now_iso()
        cols = list(row)
        with self._lock, self._conn:
            self._conn.execute(
                f"INSERT OR REPLACE INTO inquiries ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})", row)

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

    def get_inquiry_filters(self, q: str = "", status: str = "", source: str = "", has_email: str = "", year: str = "") -> dict:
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
        if any((x or "").strip() for x in (q, status, source, has_email, year)):
            # Narrowed: each list counts only what the search and the OTHER filters leave, and drops the choices left with none.
            args = (q, status, source, has_email, year)

            def narrowed(skip: str, expr: str, options: list, key: str, keep: str) -> list:
                where, params = self._inquiry_where(*args, skip=(skip,))
                counts = {r["k"]: r["n"] for r in self._conn.execute(f"SELECT {expr} AS k, COUNT(*) AS n FROM inquiries{where} GROUP BY k", params)}
                out = [{**o, "count": counts.get(o[key], 0)} for o in options]
                return [o for o in out if o["count"] or str(o[key]) == (keep or "").strip()]
            none_of = lambda c: f"CASE WHEN {c}_id IS NULL OR {c}_id = 0 OR {c}_name = '' THEN 'none' ELSE {c}_id END"
            statuses = narrowed("status", none_of("status"), statuses, "status_id", status)
            sources = narrowed("source", none_of("source"), sources, "source_id", source)
            where, params = self._inquiry_where(*args, skip=("year",))
            where += (" AND" if where else " WHERE") + " inquiry_date GLOB '[0-9][0-9][0-9][0-9]*'"
            years = [{"year": r["y"], "count": r["n"]} for r in self._conn.execute(
                f"SELECT substr(inquiry_date, 1, 4) AS y, COUNT(*) AS n FROM inquiries{where} GROUP BY y ORDER BY y DESC", params)]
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
