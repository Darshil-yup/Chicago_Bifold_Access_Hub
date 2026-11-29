"""
Merge-Databases: bring the data entered in a test copy of the database into the main database, safely.

Put the files to copy FROM in the `incoming` folder (Access .accdb / .mdb), put a note of where the main database is in the
`destination` folder, and run this. It shows, for every table, how many rows it read, how many it would copy, how many are
already there, and what it left alone and why. Nothing is changed until you say so, and a backup of the main database is made first.

What it does, and why it can be trusted
  * Work is matched by what it IS, not by a number. A timesheet week is the same week when the person and the week are the same;
    a clock punch is the same punch when the person and the day are the same; a day of time off, a leave balance, a quote
    (by its number) likewise. Two copies of one database that were each added to separately hand out the same new ID numbers to
    different rows, so matching by ID alone would mix work up or skip it. Rows that are new get a fresh ID in the main database
    unless their own ID is free (then it is kept).
  * A week's lines travel with their week. A week that is new to the main database is copied whole (header and lines); a week the
    main database already has is left exactly as it is (its lines are compared, and any difference is reported, never merged).
  * Every row is checked before it is copied: the person, the job and the service item it points at must exist in the main
    database. A row that points at something missing is not copied and is listed.
  * Hub settings and logs are never copied unless you ask (--include-config): email settings, the outbox, follow-up schedules,
    access levels, Hub settings, the schema marker. A test copy's queued emails must not become the main database's queued emails.
  * A row that is already there, identical, is left alone. A row with the same identity but different values is a "conflict":
    the main database keeps its own, and the clash is listed so a person decides. Nothing is overwritten or deleted.
  * Rows go in one at a time; a row the main database refuses (a duplicate it already has) is skipped and counted, and does not
    stop the rest of its table. A real error rolls that one table back; the other tables still go in.
  * It refuses to change a database the Hub service is using, or one somebody has open. A backup is made first and put back
    automatically if the run stops with an error. After the copy it checks the main database again and reports any problem
    the copy introduced.
  * `--check` only looks: it tests the main database for orphaned timesheet lines, duplicate weeks or punches, and rows pointing
    at people, jobs or service items that are not there.
  * Hub working files (timesheet.db, mirror.db, pending_transactions.db) are recognised and not merged: what they hold is a copy
    of Access (or the Hub's own history), not main-database data.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

DRIVER = "Microsoft Access Driver (*.mdb, *.accdb)"
ACCESS_EXTS = {".accdb", ".mdb"}
SQLITE_EXTS = {".db", ".sqlite", ".sqlite3"}
EXCEL_EXTS = {".xlsm", ".xlsx"}          # the old timesheet workbook: its history is brought into Access (see merge_history.py)
SYSTEM_PREFIXES = ("msys", "usys", "~", "paste errors", "sqlite_")
EXAMPLES = 5
CHUNK = 2000
SERVICE = os.environ.get("HUB_SERVICE_NAME", "ChicagoAccessHub")

# Hub settings and logs: copying a test copy's version of these into the main database would be wrong (a queued test email would be
# sent, a test mailbox would replace the real one, the schema marker would claim an upgrade that was not done there).
CONFIG_PREFIXES = ("t_email_", "t_followup_")
CONFIG_TABLES = {"t_hub_settings", "t_hubschema", "t_timesheet_accessroles", "t_timesheet_accessusers"}

# How a table's rows are recognised across two databases, when the AutoNumber ID cannot be trusted to mean the same thing.
NATURAL_KEYS = {
    "t_timesheetlist": ("empid_yy_wk",),
    "t_timesheetclocking": ("employee_id", "dt_date"),
    "t_employeeclocking": ("employee_id", "clock_date"),
    "t_timeoff_logs": ("employee_id", "timeoff_date", "timeofftype_id"),
    "t_timeoff_balances": ("employee_id", "balanceyear"),
    "t_timesheet_weeks": ("employeename", "weekstart"),
    "t_inquiry": ("inquiry_number",),
    "t_appusers": ("username",),
}
# What a row must point at. {table: {column: the table that column's number refers to}}
REFERENCES = {
    "t_timesheetlist": {"employee_id": "t_contacts"},
    "t_timesheetdetails": {"employee_id": "t_contacts", "project_id": "t_contacts", "serviceitem_id": "t_timesheetserviceitems"},
    "t_timesheetclocking": {"employee_id": "t_contacts"},
    "t_employeeclocking": {"employee_id": "t_contacts"},
    "t_timeoff_logs": {"employee_id": "t_contacts"},
    "t_timeoff_balances": {"employee_id": "t_contacts"},
}
NATURAL_FALLBACK = {"t_employeeclocking": ("clock-in", "clock-out")}   # added when a person has several punches on a day, so they stay apart
WEEK_LINES = "t_timesheetdetails"          # its lines belong to the week named in empid_yy_wk
WEEK_HEADERS = "t_timesheetlist"
ORDER = {"t_contacts": -2, "t_timesheetserviceitems": -2, WEEK_HEADERS: 1, WEEK_LINES: 2}      # what must go in before what
# The default scope: what a pilot copy of the Hub changes. The shop's other records (inventory counts, purchasing, MTO, parts) keep growing in
# the main database itself, and two copies of those hand out the same IDs to different rows, so they are only merged with --all-tables.
SCOPE = {"t_contacts", "t_timesheetserviceitems", "t_timesheetlist", "t_timesheetdetails", "t_timesheetclocking", "t_employeeclocking",
         "t_timeoff_logs", "t_timeoff_balances", "t_timeoff_absencetype", "t_timeoff_type", "t_timeoff_approvalstatus", "t_timeoff_policy",
         "t_timesheet_weeks", "t_inquiry", "t_appusers", "t_inquirystatus", "t_inquirysource"}
# Attachment and multi-value fields cannot be copied by a program, so they are not compared either (a row would look "different" for ever).
COMPARE_IGNORE = {"profilepicture", "documents", "producttype", "tax status", "inquiry_time", "attachments", "partpicture",
                  "datecreated", "datemodified", "createdby", "modifiedby"}      # who/when a row was saved says nothing about its content
HUB_SQLITE_SIGNATURE = {"entries", "clock_events", "pending_transactions", "mirror_meta", "email_outbox", "change_requests"}


# ── a database, as this tool sees it ─────────────────────────────────────────

@dataclass
class Col:
    name: str
    type: str = ""            # the engine's own type name (Access: LONG, TEXT, DATETIME, COUNTER ...)
    is_key: bool = False      # the table's AutoNumber / primary key column


class DuplicateRow(Exception):
    """The database refused a row because it would repeat a key or unique value it already has."""


def is_system_table(name: str) -> bool:
    return name.lower().startswith(SYSTEM_PREFIXES)


class SqliteDb:
    kind = "SQLite"

    def __init__(self, path: str, readonly: bool = True):
        self.path = path
        uri = Path(path).resolve().as_uri() + ("?mode=ro" if readonly else "")
        self.conn = sqlite3.connect(uri, uri=True)

    def tables(self) -> list[str]:
        return [r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
                if not is_system_table(r[0])]

    def columns(self, table: str) -> list[Col]:
        info = self.conn.execute(f'PRAGMA table_info("{table}")').fetchall()
        pks = [r for r in info if r[5]]
        key = pks[0][1] if len(pks) == 1 else None
        return [Col(r[1], (r[2] or "").upper(), r[1] == key) for r in info]

    def rows(self, table: str, cols: list[str]) -> Iterator[tuple]:
        cur = self.conn.execute(f'SELECT {", ".join(chr(34) + c + chr(34) for c in cols)} FROM "{table}"')
        while True:
            chunk = cur.fetchmany(CHUNK)
            if not chunk:
                return
            yield from chunk

    def insert_one(self, table: str, cols: list[str], row: tuple) -> None:
        try:
            self.conn.execute(
                f'INSERT INTO "{table}" ({", ".join(chr(34) + c + chr(34) for c in cols)}) VALUES ({", ".join("?" for _ in cols)})', row)
        except sqlite3.IntegrityError as e:
            raise DuplicateRow(str(e)) from e

    def unfillable(self, table, cols, types, sample) -> list[str]:
        return []

    def commit(self): self.conn.commit()
    def rollback(self): self.conn.rollback()
    def close(self): self.conn.close()


class AccessDb:
    kind = "Access"

    def __init__(self, path: str, readonly: bool = True):
        import pyodbc
        self._pyodbc = pyodbc
        self.path = path
        self.conn = pyodbc.connect(f"Driver={{{DRIVER}}};Dbq={path};ReadOnly={1 if readonly else 0};", autocommit=False)

    def tables(self) -> list[str]:
        cur = self.conn.cursor()
        return sorted(r.table_name for r in cur.tables(tableType="TABLE") if not is_system_table(r.table_name))

    def columns(self, table: str) -> list[Col]:
        """The column list. The driver's catalogue call now and then fails to decode a name; the table itself can always be asked."""
        last: Optional[Exception] = None
        for _ in range(3):
            try:
                cur = self.conn.cursor()
                return [Col(r.column_name, (r.type_name or "").upper(), (r.type_name or "").upper() == "COUNTER")
                        for r in cur.columns(table=table)]
            except Exception as e:  # noqa: BLE001
                last = e
        try:
            cur = self.conn.cursor()
            cur.execute(f"SELECT * FROM [{table}] WHERE 1 = 0")
            out = []
            for i, d in enumerate(cur.description):
                kind = {int: "LONG", float: "DOUBLE", str: "VARCHAR", bool: "BIT", datetime: "DATETIME"}.get(d[1], "")
                out.append(Col(d[0], kind, i == 0 and d[0].lower() == "id" and d[1] is int))
            return out
        except Exception:
            raise last or RuntimeError(f"cannot read the columns of {table}")

    def rows(self, table: str, cols: list[str]) -> Iterator[tuple]:
        cur = self.conn.cursor()
        cur.execute(f'SELECT {", ".join("[" + c + "]" for c in cols)} FROM [{table}]')
        while True:
            chunk = cur.fetchmany(CHUNK)
            if not chunk:
                return
            yield from (tuple(r) for r in chunk)

    def insert_one(self, table: str, cols: list[str], row: tuple) -> None:
        cur = self.conn.cursor()
        try:
            cur.execute(f'INSERT INTO [{table}] ({", ".join("[" + c + "]" for c in cols)}) VALUES ({", ".join("?" for _ in cols)})', row)
        except self._pyodbc.IntegrityError as e:
            raise DuplicateRow(str(e)) from e
        except self._pyodbc.Error as e:
            if "-1605" in str(e) or "duplicate values" in str(e).lower():
                raise DuplicateRow(str(e)) from e
            raise

    def unfillable(self, table: str, cols: list[str], types: dict, sample: tuple) -> list[str]:
        """
        Access cannot INSERT into an attachment or multi-value field ("An INSERT INTO query cannot contain a multi-valued field"),
        and ODBC shows those as ordinary memo or text columns. Find them by trying each column on its own, in a transaction that is
        always rolled back, so nothing is ever kept.
        """
        def multi_valued(use: list[str]) -> Optional[bool]:      # True: Access will not take this column from a program
            idx = [cols.index(c) for c in use]
            cur = self.conn.cursor()
            try:
                cur.execute(f'INSERT INTO [{table}] ({", ".join("[" + c + "]" for c in use)}) VALUES ({", ".join("?" for _ in use)})',
                            tuple(sample[i] for i in idx))
                return False
            except Exception as e:  # noqa: BLE001
                msg = str(e).lower()      # a field Access will not take from a program: attachment / multi-value, or a value in the wrong form (the driver's odd lookup columns)
                return True if ("multi-valued" in msg or "attachment" in msg or "data type mismatch" in msg) else None
            finally:
                self.conn.rollback()

        if multi_valued(list(cols)) is not True:
            return []                                   # nothing wrong with the whole row (or something else is): the real insert will say
        return [c for c in cols if multi_valued([c]) is True]

    def commit(self): self.conn.commit()
    def rollback(self): self.conn.rollback()
    def close(self): self.conn.close()


Db = Any


def open_db(path: str, readonly: bool) -> Db:
    ext = Path(path).suffix.lower()
    if ext in ACCESS_EXTS:
        return AccessDb(path, readonly)
    if ext in SQLITE_EXTS:
        return SqliteDb(path, readonly)
    raise ValueError(f"{path}: not an Access or SQLite file")


# ── comparing and converting values ──────────────────────────────────────────

def norm(v: Any) -> Any:
    """A value in a form that compares equal whichever engine it came from."""
    if v is None:
        return None
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, datetime):
        return v.replace(microsecond=0).isoformat(sep=" ")
    if isinstance(v, date):
        return v.isoformat() + " 00:00:00"
    if isinstance(v, (float, Decimal)):
        f = round(float(v), 6)
        return int(f) if f == int(f) else f
    if isinstance(v, int):
        return v
    if isinstance(v, (bytes, bytearray, memoryview)):
        return "bytes:" + hashlib.md5(bytes(v)).hexdigest()
    s = str(v).strip()
    if len(s) >= 10 and s[4:5] == "-" and s[7:8] == "-":            # a date written as text ("2026-10-25" / "2026-10-25T07:00:00")
        try:
            return datetime.fromisoformat(s.replace("Z", "")).replace(microsecond=0).isoformat(sep=" ") if len(s) > 10 else s + " 00:00:00"
        except ValueError:
            pass
    return s if s != "" else None


def row_hash(values: Iterable[Any]) -> str:
    return hashlib.sha1("\x1f".join(repr(norm(v)) for v in values).encode("utf-8")).hexdigest()


def norm_key(values: Iterable[Any]) -> tuple:
    """A row's identity, compared case-insensitively for text and by day for dates."""
    out = []
    for v in values:
        n = norm(v)
        if isinstance(n, str):
            n = n.lower()
            if len(n) == 19 and n.endswith(" 00:00:00"):
                n = n[:10]
        out.append(n)
    return tuple(out)


def to_dest_type(v: Any, dest_type: str) -> Any:
    """A source value, ready to be stored in a column of the destination's type."""
    if v is None:
        return None
    t = dest_type.upper()
    if t == "CHAR" and isinstance(v, str) and 0 < len(v) <= 4:
        # The Access driver hands some lookup (Number) columns back as the raw little-endian bytes of the number, inside a string.
        try:
            return int.from_bytes(v.encode("latin-1"), "little") or None          # 0 means "not set"
        except UnicodeEncodeError:
            return v
    if t in ("DATETIME", "TIMESTAMP", "DATE") and isinstance(v, str):
        s = v.strip().replace("T", " ")
        for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                return datetime.strptime(s, fmt)
            except ValueError:
                continue
        return None
    if t in ("BIT", "YESNO", "BOOLEAN"):
        return bool(v) if not isinstance(v, str) else v.strip().lower() in ("1", "true", "yes", "-1")
    if t in ("LONG", "INTEGER", "SHORT", "BYTE", "COUNTER", "SMALLINT", "INT") and isinstance(v, (float, str)):
        try:
            return int(float(v))
        except ValueError:
            return None
    if t in ("DOUBLE", "SINGLE", "REAL", "FLOAT", "CURRENCY", "DECIMAL", "NUMERIC") and isinstance(v, str):
        try:
            return float(v)
        except ValueError:
            return None
    return v


# ── the result of one table ──────────────────────────────────────────────────

@dataclass
class TableResult:
    source: str
    table: str
    read: int = 0
    copied: int = 0            # rows that were (or, in a preview, would be) added to the main database
    existing: int = 0          # already there, identical
    conflicts: int = 0         # same identity, different values: left alone
    skipped: int = 0           # not copied: points at something missing, or the main database refused a duplicate
    note: str = ""
    error: str = ""
    examples: list[str] = field(default_factory=list)
    differences: list[tuple] = field(default_factory=list)       # every difference found, for the CSV (the report lists only the first few)

    def example(self, text: str) -> None:
        if len(self.examples) < EXAMPLES:
            self.examples.append(text)


class Context:
    """What one run knows across tables: the main database's reference numbers, and which weeks are new."""

    def __init__(self, dest: Db, include_config: bool):
        self.dest = dest
        self.include_config = include_config
        self.names = {t.lower(): t for t in dest.tables()}
        self._ids: dict[str, set] = {}
        self.new_weeks: set = set()                  # weeks (by key) copied, or about to be, with their header
        self.week_headers: set = set()               # every week the main database has (before the copy)
        self.added: dict[str, set] = defaultdict(set)
        self.ignore: dict[str, set] = defaultdict(set)         # per table: columns found to be attachments, not compared from then on
        self.dest_path = dest.path
        self.emp_map: dict[str, int] = {}                      # worker name -> Access contact id, from a Hub timesheet.db given with the copy
        self.emp_override: dict[str, int] = {}                 # ... and the owner's hand-made links (employee-map.csv), which beat those
        self.create_missing_jobs = False
        self.planned: dict = {}                                # weeks and punches already written (or about to be) by an earlier file in this run -> (file, hours)

    def ids(self, table_lower: str) -> Optional[set]:
        """Every ID in a reference table of the main database, plus those this run is adding. None if it is not there."""
        real = self.names.get(table_lower)
        if real is None:
            return None
        if table_lower not in self._ids:
            cols = self.dest.columns(real)
            key = next((c.name for c in cols if c.is_key), None) or next((c.name for c in cols if c.name.lower() == "id"), None)
            self._ids[table_lower] = {int(r[0]) for r in self.dest.rows(real, [key]) if r[0] is not None} if key else set()
        return self._ids[table_lower] | self.added[table_lower]


def is_config_table(name: str) -> bool:
    low = name.lower()
    return low in CONFIG_TABLES or low.startswith(CONFIG_PREFIXES)


def _int(v: Any) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


# ── the merge of one table ───────────────────────────────────────────────────

def merge_table(src: Db, dest: Db, table: str, dest_table: str, apply: bool, label: str, ctx: Context) -> TableResult:
    res = TableResult(label, dest_table)
    low = dest_table.lower()
    dcols = {c.name.lower(): c for c in dest.columns(dest_table)}
    scols = {c.name.lower(): c for c in src.columns(table)}
    common = [dcols[k].name for k in dcols if k in scols]
    if not common:
        res.note = "no column in common"
        return res
    src_names = {dcols[k].name: scols[k].name for k in dcols if k in scols}
    key = next((c.name for c in dcols.values() if c.is_key and c.name in src_names), None)
    value_cols = [c for c in common if c != key]
    cmp_cols = [c for c in value_cols if c.lower() not in COMPARE_IGNORE and c.lower() not in ctx.ignore[low]]
    skipped_cols = [c.name for k, c in scols.items() if k not in dcols]
    if skipped_cols:
        res.note = "columns not in the main database, not copied: " + ", ".join(skipped_cols[:6]) + (" ..." if len(skipped_cols) > 6 else "")

    cl = {c.lower(): c for c in common}

    def pick(names):
        return [cl[n] for n in names] if names and all(n in cl for n in names) else None

    refs = {col: tbl for col, tbl in REFERENCES.get(low, {}).items() if col in cl}
    is_lines = low == WEEK_LINES and "empid_yy_wk" in cl

    # what the main database already holds, and what the copy brings
    dest_rows = list(dest.rows(dest_table, ([key] if key else []) + value_cols))
    off = 1 if key else 0
    taken = {int(r[0]) for r in dest_rows if key and r[0] is not None} | ctx.added[low]
    pos = {c: i + off for i, c in enumerate(value_cols)}
    if key:
        pos[key] = 0
    read_cols = [src_names[c] for c in common]
    src_rows = [dict(zip(common, r)) for r in src.rows(table, read_cols)]
    res.read = len(src_rows)

    # A natural key (who + which day, which week, which quote number ...) is only trusted where it is complete and means one thing.
    # Where it is empty, or shared by several rows in the same database (the old clocking table holds several punches a day), the
    # row is matched by its ID instead, as every other table is.
    nat, dup = None, set()
    base = NATURAL_KEYS.get(low)
    for names in ([base, base + NATURAL_FALLBACK[low]] if base and low in NATURAL_FALLBACK else [base]):
        cand = pick(names)
        if cand is None:
            continue
        dk = [norm_key(r[pos[c]] for c in cand) for r in dest_rows]
        sk = [norm_key(r[c] for c in cand) for r in src_rows]
        full = lambda k: all(v is not None for v in k)
        dups = {k for k, n in Counter(k for k in dk if full(k)).items() if n > 1}          # the main database holds several rows for one key
        if low in NATURAL_FALLBACK:                                                       # ... or, for a table that legitimately does, the copy
            dups |= {k for k, n in Counter(k for k in sk if full(k)).items() if n > 1}
        nat, dup = cand, dups
        if not dups:
            break

    by_id = {norm(r[0]): row_hash(r[pos[c]] for c in cmp_cols) for r in dest_rows} if key else {}
    by_nat = {}
    if nat:
        for r in dest_rows:
            k = norm_key(r[pos[c]] for c in nat)
            if all(v is not None for v in k) and k not in dup:
                by_nat[k] = row_hash(r[pos[c]] for c in cmp_cols)
    have_rows = {row_hash(r[pos[c]] for c in cmp_cols) for r in dest_rows} if not key and not nat else set()
    dest_lines: dict = defaultdict(Counter)          # week -> lines of that week in the main database (for the "week already there" check)
    if is_lines:
        wk = cl["empid_yy_wk"]
        lines_cols = [c for c in value_cols if c.lower() not in ("datecreated", "datemodified", "createdby", "modifiedby")]
        for r in dest_rows:
            dest_lines[norm_key([r[pos[wk]]])][row_hash(r[pos[c]] for c in lines_cols)] += 1
    if low == WEEK_HEADERS and nat:
        ctx.week_headers = set(by_nat)

    batch: list[dict] = []            # rows to insert
    source_lines: dict = defaultdict(list)           # week -> its lines in the copy being read (for existing weeks)

    def reference_problem(row: dict) -> Optional[str]:
        for col, tbl in refs.items():
            name = cl[col]
            v = _int(row[name])
            if v is None:
                continue
            ids = ctx.ids(tbl)
            if ids is not None and v not in ids:
                return f"{name} {v} is not in {ctx.names.get(tbl, tbl)}"
        return None

    def plan_insert(row: dict) -> None:
        bad = reference_problem(row)
        if bad:
            res.skipped += 1
            res.example("not copied: " + bad)
            return
        batch.append(row)
        res.copied += 1
        if key and _int(row.get(key)) is not None:
            if _int(row[key]) in taken:                 # that ID means something else in the main database: a fresh one is assigned
                row[key] = None
            else:
                taken.add(_int(row[key]))
                ctx.added[low].add(_int(row[key]))

    for row in src_rows:
        if is_lines:
            wk_key = norm_key([row[cl["empid_yy_wk"]]])
            if wk_key in ctx.new_weeks:
                plan_insert(row)                          # a new week comes with its lines
            elif wk_key in dest_lines or wk_key in ctx.week_headers:
                source_lines[wk_key].append(row)          # the main database has this week: compared below, never merged
            else:
                res.skipped += 1
                res.example(f"not copied: week {row[cl['empid_yy_wk']]} has no header in either database")
            continue
        if nat:
            k = norm_key(row[c] for c in nat)
            if all(v is not None for v in k) and k not in dup:
                h = row_hash(row[c] for c in cmp_cols)
                if k not in by_nat:
                    by_nat[k] = h
                    if low == WEEK_HEADERS:
                        ctx.new_weeks.add(k)
                    plan_insert(row)
                elif by_nat[k] == h:
                    res.existing += 1
                else:
                    res.conflicts += 1
                    res.example(f"{', '.join(nat)} = {', '.join(str(row[c]) for c in nat)} is in the main database with different values")
                continue
            if low == WEEK_HEADERS:                      # a week header with no week key is no use to anyone
                res.skipped += 1
                res.example("not copied: a week with no key (" + ", ".join(nat) + ")")
                continue
        if key:
            k = norm(row[key])
            if k is None:
                res.skipped += 1
                continue
            h = row_hash(row[c] for c in cmp_cols)
            if k not in by_id:
                by_id[k] = h
                plan_insert(row)
            elif by_id[k] == h:
                res.existing += 1
            else:
                res.conflicts += 1
                res.example(f"{key} = {row[key]!r} is in the main database with different values")
            continue
        h = row_hash(row[c] for c in cmp_cols)
        if h in have_rows:
            res.existing += 1
        else:
            have_rows.add(h)
            plan_insert(row)

    if is_lines:                       # weeks the main database already has: same lines = already there, different = a conflict
        lines_cols = [c for c in value_cols if c.lower() not in ("datecreated", "datemodified", "createdby", "modifiedby")]
        for wk_key, lines in source_lines.items():
            theirs = Counter(row_hash(r[c] for c in lines_cols) for r in lines)
            if theirs == dest_lines.get(wk_key, Counter()):
                res.existing += len(lines)
            else:
                res.conflicts += 1
                res.example(f"week {wk_key[0]} has different lines in the main database; the main database's lines are kept")

    if apply and batch:
        header_keys = []
        try:
            insert_cols = common
            types = {c.lower(): dcols[c.lower()].type for c in common}
            sample = tuple(to_dest_type(batch[0][c], types[c.lower()]) for c in insert_cols)
            bad = dest.unfillable(dest_table, insert_cols, types, sample)
            if bad:
                ctx.ignore[low] |= {c.lower() for c in bad}
                res.note = (res.note + "; " if res.note else "") + "attachment fields Access cannot fill by a program, not copied: " + ", ".join(bad)
            cols_for = lambda row: [c for c in insert_cols if c not in bad and not (c == key and row.get(key) is None)]
            done = 0
            for row in batch:
                cs = cols_for(row)
                try:
                    dest.insert_one(dest_table, cs, tuple(to_dest_type(row[c], types[c.lower()]) for c in cs))
                    done += 1
                except DuplicateRow:
                    res.skipped += 1
                    ident = ", ".join(str(row[c]) for c in nat) if nat else (str(row[key]) if key and row.get(key) is not None else ", ".join(str(row[c]) for c in cs[:3]))
                    res.example(f"not copied: the main database refuses it, it already has a row like it ({ident})")
                    if low == WEEK_HEADERS and nat:
                        ctx.new_weeks.discard(norm_key(row[c] for c in nat))       # no header went in, so its lines must not go in either
            res.copied = done
            dest.commit()
        except Exception as e:  # noqa: BLE001 - this table is rolled back, the others carry on
            dest.rollback()
            res.error = f"not saved, rolled back: {e}"
            res.copied = 0
            ctx.added[low].clear()
            if low == WEEK_HEADERS and nat:
                for row in batch:
                    ctx.new_weeks.discard(norm_key(row[c] for c in nat))           # none of these weeks exists, so their lines are not copied either
    return res


def _is_history(path: str) -> bool:
    try:
        import merge_history as mh
        return mh.is_history_source(path)
    except Exception:  # noqa: BLE001
        return False


def hub_working_file(src: Db) -> Optional[str]:
    names = {t.lower() for t in src.tables()}
    return "Hub working file" if names & HUB_SQLITE_SIGNATURE and src.kind == "SQLite" else None


def merge_file(src_path: str, dest: Db, apply: bool, only: Optional[set[str]] = None, skip: Optional[set[str]] = None,
               ctx: Optional[Context] = None, include_config: bool = False, all_tables: bool = False) -> tuple[list[TableResult], list[str]]:
    """(the results, the names of the tables left alone on purpose)."""
    results: list[TableResult] = []
    left_alone: list[str] = []
    label = Path(src_path).name
    ctx = ctx or Context(dest, include_config)
    ext = Path(src_path).suffix.lower()
    if ext in EXCEL_EXTS or (ext in SQLITE_EXTS and _is_history(src_path)):
        # The timesheet history (the Excel workbook, or the Hub's timesheet.db): weeks and punches, written into Access like a week entered in the Hub.
        import merge_history as mh
        real = mh.convert_workbook(src_path) if ext in EXCEL_EXTS else src_path
        try:
            results.extend(mh.merge_history(label, real, ctx.dest_path, apply, ctx.create_missing_jobs, {**ctx.emp_map, **ctx.emp_override}, ctx.planned, set(ctx.emp_override)))
        except Exception as e:  # noqa: BLE001
            results.append(TableResult(label, "Timesheet history", error=str(e)))
        return results, left_alone
    src = open_db(src_path, readonly=True)
    try:
        if hub_working_file(src):
            results.append(TableResult(label, label, note="a Hub working file: it holds a copy of what is in Access (or the Hub's own history), nothing to merge"))
            return results, left_alone
        tables = sorted(src.tables(), key=lambda t: (ORDER.get(t.lower(), 0), t.lower()))
        for t in tables:
            if only and t.lower() not in only:
                continue
            if skip and t.lower() in skip:
                continue
            if is_config_table(t) and not include_config:
                left_alone.append(t)
                continue
            if not all_tables and not only and t.lower() not in SCOPE and not (include_config and is_config_table(t)):
                left_alone.append(t)
                continue
            dt = ctx.names.get(t.lower())
            if dt is None:
                results.append(TableResult(label, t, note="not in the main database: nothing copied"))
                continue
            try:
                results.append(merge_table(src, dest, t, dt, apply, label, ctx))
            except Exception as e:  # noqa: BLE001
                results.append(TableResult(label, dt, error=str(e)))
    finally:
        src.close()
    return results, left_alone


# ── looking at the main database itself ──────────────────────────────────────

def check_integrity(dest: Db) -> list[tuple[str, int, list[str]]]:
    """(what, how many, examples) for each kind of problem found in the main database. Reads only."""
    problems: list[tuple[str, int, list[str]]] = []
    names = {t.lower(): t for t in dest.tables()}

    def get(table: str, cols: list[str]) -> Optional[list[tuple]]:
        real = names.get(table)
        if real is None:
            return None
        have = {c.name.lower(): c.name for c in dest.columns(real)}
        if not all(c in have for c in cols):
            return None
        return list(dest.rows(real, [have[c] for c in cols]))

    def add(title: str, bad: list[str]) -> None:
        if bad:
            problems.append((title, len(bad), bad[:EXAMPLES]))

    ids = {}
    for t in ("t_contacts", "t_timesheetserviceitems"):
        rows = get(t, ["id"])
        ids[t] = {int(r[0]) for r in rows if r[0] is not None} if rows is not None else None

    headers = get(WEEK_HEADERS, ["id", "empid_yy_wk", "employee_id"])
    lines = get(WEEK_LINES, ["id", "empid_yy_wk", "employee_id", "project_id", "serviceitem_id"])
    if headers is not None:
        c = Counter(norm_key([r[1]]) for r in headers)
        add("timesheet weeks that appear more than once", [str(k[0]) for k, n in c.items() if n > 1 and k[0]])
    if headers is not None and lines is not None:
        have = {norm_key([r[1]]) for r in headers}
        add("timesheet lines whose week has no header (orphans)", sorted({str(r[1]) for r in lines if norm_key([r[1]]) not in have}))
        emp = {norm_key([r[1]]): r[2] for r in headers}
        add("timesheet lines under another person's week",
            sorted({str(r[1]) for r in lines if norm_key([r[1]]) in emp and emp[norm_key([r[1]])] != r[2]}))
    # The Hub keeps one punch a person a day. (The client's own T_EmployeeClocking table may hold several a day, so it is not tested.)
    rows = get("t_timesheetclocking", ["id", "employee_id", "dt_date"])
    if rows is not None:
        c = Counter(norm_key([r[1], r[2]]) for r in rows if r[1] is not None and r[2] is not None)
        add(f"{names['t_timesheetclocking']}: more than one punch for a person on a day", [f"employee {k[0]} on {k[1]}" for k, n in c.items() if n > 1])
    for table, col in ((WEEK_HEADERS, "employee_id"), (WEEK_LINES, "employee_id"), (WEEK_LINES, "project_id"), ("t_timesheetclocking", "employee_id"),
                       ("t_employeeclocking", "employee_id"), ("t_timeoff_logs", "employee_id"), ("t_timeoff_balances", "employee_id")):
        rows = get(table, ["id", col])
        if rows is not None and ids.get("t_contacts") is not None:
            add(f"{names[table]}: {col} points at a contact that is not there",
                sorted({str(r[1]) for r in rows if r[1] not in (None, 0) and int(r[1]) not in ids["t_contacts"]}))
    rows = get(WEEK_LINES, ["id", "serviceitem_id"])
    if rows is not None and ids.get("t_timesheetserviceitems") is not None:
        add("T_TimeSheetDetails: serviceitem_id points at a service item that is not there",
            sorted({str(r[1]) for r in rows if r[1] is not None and int(r[1]) not in ids["t_timesheetserviceitems"]}))
    # Repeats that make the project list look doubled: one inquiry with several project-management rows, one quote number used twice.
    rows = get("t_projectmanagement", ["id", "inquiry_id"])
    if rows is not None:
        c = Counter(int(r[1]) for r in rows if r[1] not in (None, 0))
        add(f"{names['t_projectmanagement']}: one inquiry has more than one project row (inquiry number: rows)", [f"{k}: {n} rows" for k, n in sorted(c.items()) if n > 1])
        empty = sum(1 for r in rows if r[1] in (None, 0))
        add(f"{names['t_projectmanagement']}: rows that belong to no inquiry (Inquiry_ID empty or 0)", [f"{empty} rows"] if empty else [])
    rows = get("t_inquiry", ["id", "inquiry_number"])
    if rows is not None:
        c = Counter(str(r[1]).strip() for r in rows if r[1] not in (None, ""))
        add(f"{names['t_inquiry']}: a quote number used by more than one inquiry", [f"{k}: {n} rows" for k, n in sorted(c.items()) if n > 1])
    return problems


def format_check(path: Path, problems: list[tuple[str, int, list[str]]]) -> str:
    lines = [f"Check of {path} - {datetime.now():%Y-%m-%d %H:%M}", ""]
    if not problems:
        lines.append("No problems found: every timesheet week has its lines, no person has two punches for a day, and everything points at a person, job and service item that exists.")
    for title, n, ex in problems:
        lines.append(f"  {n:>5}  {title}")
        for e in ex:
            lines.append(f"           e.g. {e}")
    return "\n".join(lines)


# ── the folders ──────────────────────────────────────────────────────────────

def base_folder() -> Path:
    return Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent


def _read_text(path: Path) -> str:
    """A note's text, whichever way the editor saved it (plain, UTF-8 with a mark, or the 'Unicode' Notepad offers)."""
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff") or (len(raw) > 1 and raw[1:2] == b"\x00"):
        return raw.decode("utf-16", errors="replace")
    return raw.decode("utf-8-sig", errors="replace")


def _path_from(line: str) -> Optional[str]:
    """The path on one line of a note, or None for a blank or comment line. Quotes, 'path=' and stray spaces are tolerated."""
    t = line.strip().lstrip("\ufeff").strip()
    if not t or t.startswith(("#", ";", "//")):
        return None
    if "=" in t and not t[:2].endswith(":") and t.split("=", 1)[0].strip().lower() in ("path", "main", "database", "destination"):
        t = t.split("=", 1)[1]
    return t.strip().strip('"').strip("'").strip() or None


def read_destination(dest_dir: Path, explicit: Optional[str] = None) -> Path:
    """
    The main database. In order: the path given on the command line (--main); the first path written in a .txt note in the destination
    folder (or next to it); the one database file sitting in the destination folder. When none is found, say exactly what was looked at.
    """
    if explicit:
        path = Path(os.path.expandvars(explicit.strip().strip('"')))
        if not path.is_file():
            raise SystemExit(f"The main database given with --main was not found:\n  {path}")
        return path
    seen: list[str] = []
    for folder in (dest_dir, dest_dir.parent):
        for n in sorted(folder.glob("*.txt")):
            if folder is dest_dir.parent and n.name.lower().startswith(("readme", "put-the-files")):
                continue
            seen.append(str(n))
            for line in _read_text(n).splitlines():
                p = _path_from(line)
                if p:
                    path = Path(os.path.expandvars(p))
                    if not path.is_file():
                        raise SystemExit(f"The main database named in {n.name} was not found:\n  {path}\nCheck the address in that file "
                                         "(the drive letter, the folder and the file name).")
                    return path
    files = [f for f in dest_dir.iterdir() if f.is_file() and f.suffix.lower() in ACCESS_EXTS | SQLITE_EXTS and ".merge-backup-" not in f.name]
    if len(files) == 1:
        return files[0]
    if len(files) > 1:
        raise SystemExit(f"{dest_dir} holds {len(files)} database files; keep only the main one, or name it with --main.")
    found = "\n".join("    " + x for x in seen) if seen else "    (no .txt file)"
    raise SystemExit(f"The tool could not find which database is the main one.\n"
                     f"It looked in this folder:  {dest_dir}\n"
                     f"Text files it read:\n{found}\n"
                     "None of them has a line with a path (a line starting with # is ignored).\n"
                     "Fix it in one of these ways:\n"
                     f"  1. Put a text file in that folder (for example where.txt) with ONE line: the full path of the main database, e.g.  D:\\Data Merge\\main-copy.accdb\n"
                     "     (make sure it is not saved as where.txt.txt: in Notepad choose 'Save as type: All files')\n"
                     "  2. Or give the path on the command line:  Merge-Databases.exe --main \"D:\\Data Merge\\main-copy.accdb\"\n"
                     "  3. Or put a copy of the main database into that folder.")


def find_sources(incoming: Path, dest: Path) -> list[Path]:
    out = []
    for f in sorted(incoming.iterdir()):
        if f.is_file() and f.suffix.lower() in ACCESS_EXTS | SQLITE_EXTS | EXCEL_EXTS and not f.name.startswith(("~", ".")) and ".merge-backup-" not in f.name:
            try:
                if f.resolve() == dest.resolve():
                    continue
            except OSError:
                pass
            out.append(f)
    return out


def open_by_another(path: Path) -> bool:
    return any(path.with_suffix(ext).exists() for ext in (".laccdb", ".ldb"))


def hub_using(path: Path) -> bool:
    """True when the Hub service is running AND is set to use this very database (so a copy in the middle of its work would clash with it)."""
    try:
        out = subprocess.run(["sc", "query", SERVICE], capture_output=True, text=True, timeout=10,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        if "RUNNING" not in out:
            return False
        env = Path(os.environ.get("HUB_DATA_DIR") or Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Chicago BiFold Access Hub") / "hub.env"
        for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.strip().upper().startswith("ACCESS_DB_PATH="):
                return Path(line.split("=", 1)[1].strip().strip('"')).resolve() == path.resolve()
    except Exception:  # noqa: BLE001 - cannot tell: do not block
        return False
    return False


# ── the report ───────────────────────────────────────────────────────────────

def format_report(dest_path: Path, results: list[TableResult], apply: bool, left_alone: Optional[list[str]] = None) -> str:
    verb = "copied" if apply else "would be copied"
    try:
        st = dest_path.stat()
        info = f"{st.st_size / 1e6:.0f} MB, last changed {datetime.fromtimestamp(st.st_mtime):%Y-%m-%d %H:%M}"
    except OSError:
        info = ""
    lines = [f"MAIN DATABASE: {dest_path}  ({info})", f"{'APPLIED' if apply else 'PREVIEW (nothing was changed)'} - {datetime.now():%Y-%m-%d %H:%M}", ""]
    current = None
    total = existing = conflicts = skipped = errors = 0
    for r in results:
        if r.source != current:
            current = r.source
            lines += [f"From {current}", f"  {'table':<34}{'read':>8}{verb:>16}{'already there':>15}{'conflicts':>11}{'not copied':>12}"]
        if r.read == 0 and r.note and not r.error and not r.copied:
            lines.append(f"  {r.table:<34}  {r.note}")
            continue
        lines.append(f"  {r.table:<34}{r.read:>8}{r.copied:>16}{r.existing:>15}{r.conflicts:>11}{r.skipped:>12}")
        if r.note:
            lines.append(f"      note: {r.note}")
        for e in r.examples:
            lines.append(f"      {e}")
        if r.error:
            lines.append(f"      ERROR: {r.error}")
            errors += 1
        total += r.copied
        existing += r.existing
        conflicts += r.conflicts
        skipped += r.skipped
    if left_alone:
        cfg = sorted(t for t in left_alone if is_config_table(t))
        other = sorted(t for t in left_alone if not is_config_table(t))
        if cfg:
            lines += ["", f"Left alone on purpose ({len(cfg)} Hub settings and log tables; --include-config copies them, normally not wanted): " + ", ".join(cfg)]
        if other:
            lines += ["", f"Outside the default scope ({len(other)} tables the shop keeps adding to in the main database itself: inventory, purchasing, MTO, parts ...; "
                          "--all-tables merges them too): " + ", ".join(other)]
    lines += ["", f"Total {verb}: {total}   already there: {existing}   conflicts left for a person to decide: {conflicts}   not copied: {skipped}   tables that failed: {errors}"]
    return "\n".join(lines)


# ── main ─────────────────────────────────────────────────────────────────────

def _run_all(sources: list[Path], dest_path: Path, apply: bool, only, skip, include_config, all_tables=False,
             create_missing_jobs=False) -> tuple[list[TableResult], list[str]]:
    dest = open_db(str(dest_path), readonly=not apply)
    try:
        ctx = Context(dest, include_config)
        ctx.create_missing_jobs = create_missing_jobs
        # The workbook calls people by nickname; the Hub's timesheet.db holds the owner-confirmed link of each to an Access contact.
        for sp in sources:
            if sp.suffix.lower() in SQLITE_EXTS and _is_history(str(sp)):
                import merge_history as mh
                for name, cid in mh.employee_contacts(str(sp)).items():
                    ctx.emp_map.setdefault(name, cid)
        # A hand-made list wins over everything: employee-map.csv in the incoming folder, one line per name used in the old files:
        #   name,contact_id        e.g.  Felix,8     Travor,2048
        for sp in sources[:1]:
            m = sp.parent / "employee-map.csv"
            if m.is_file():
                import csv
                for row in csv.reader(m.read_text(encoding="utf-8-sig", errors="replace").splitlines()):
                    if len(row) >= 2 and row[0].strip() and row[1].strip().isdigit():
                        ctx.emp_override[row[0].strip().lower()] = int(row[1].strip())
        # The Excel workbook is the record of the old hours, so it goes first; the Hub's timesheet.db then adds only what the workbook lacks.
        sources = sorted(sources, key=lambda x: (x.suffix.lower() not in EXCEL_EXTS, x.name.lower()))
        res: list[TableResult] = []
        left: list[str] = []
        for s in sources:
            r, l = merge_file(str(s), dest, apply, only, skip, ctx, include_config, all_tables)
            res += r
            left += [x for x in l if x not in left]
        return res, left
    finally:
        dest.close()


def write_differences(path: Path, results: list[TableResult], out=print) -> None:
    """Every place where two sources disagree (a week with other hours, a row that clashes), one line each, for a person to go through."""
    import csv
    rows = [(r.source, r.table, *d) for r in results for d in r.differences]
    if not rows:
        return
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["From", "Table", "Who / what", "Week or day", "In the main database", "In this file", "What was done"])
        w.writerows(rows)
    out(f"\n{len(rows)} difference(s) between the sources and the main database are listed in {path.name} (the main database was left as it is).")


# ── tidy the repeated project-management rows ────────────────────────────────

PM_DEFAULTS = {"glazed", "crate required", "shipping or pickup"}      # what a new row is born with: not information
PM_KEEP_COLS = {"id", "inquiry_id", "projecttype"}


def plan_project_cleanup(path: Path) -> tuple[list[tuple[int, int, str]], list[str]]:
    """([(row id, inquiry, why)] safe to delete, [notes for a person]). Reads only.
    A project row is safe to delete when the same inquiry has another row that holds at least what it holds (a blank one, or a copy)."""
    db = open_db(str(path), readonly=True)
    try:
        real = {t.lower(): t for t in db.tables()}.get("t_projectmanagement")
        if real is None:
            return [], ["There is no T_ProjectManagement table."]
        cols = [c.name for c in db.columns(real)]
        rows = list(db.rows(real, cols))
    finally:
        db.close()
    low = [c.lower() for c in cols]
    iid, inq = low.index("id"), low.index("inquiry_id")

    def info(r) -> dict:
        return {low[i]: r[i] for i in range(len(cols)) if low[i] not in PM_KEEP_COLS and low[i] not in PM_DEFAULTS and r[i] not in (None, 0, False, "", "0")}

    groups: dict = {}
    for r in rows:
        if r[inq] not in (None, 0):
            groups.setdefault(int(r[inq]), []).append(r)
    delete: list[tuple[int, int, str]] = []
    notes: list[str] = []
    for k, rs in sorted(groups.items()):
        if len(rs) < 2:
            continue
        rs = sorted(rs, key=lambda r: (-len(info(r)), int(r[iid])))
        keep = rs[0]
        ki = info(keep)
        for r in rs[1:]:
            ri = info(r)
            if all(ki.get(c) == v for c, v in ri.items()):
                delete.append((int(r[iid]), k, "blank copy" if not ri else "same as the row kept"))
            else:
                notes.append(f"inquiry {k}: row {int(r[iid])} differs from row {int(keep[iid])} ({', '.join(sorted(c for c, v in ri.items() if ki.get(c) != v))}); both kept, a person decides")
    return delete, notes


def run_clean(folder: Path, apply: bool, yes: bool, out=print, ask=input, force: bool = False, main: Optional[str] = None) -> int:
    dest_dir, reports = folder / "destination", folder / "reports"
    for d in (dest_dir, reports):
        d.mkdir(parents=True, exist_ok=True)
    dest_path = read_destination(dest_dir, main)
    out(f"MAIN DATABASE : {dest_path}\n")
    delete, notes = plan_project_cleanup(dest_path)
    lines = [f"Project-management clean-up of {dest_path} - {datetime.now():%Y-%m-%d %H:%M}", "",
             f"{len(delete)} repeated row(s) of T_ProjectManagement can be removed (a blank copy of a row the same inquiry already has):"]
    lines += [f"   row {i}  (inquiry {k}: {why})" for i, k, why in delete]
    if notes:
        lines += ["", "Left for a person to decide:"] + [f"   {n}" for n in notes]
    text = "\n".join(lines)
    out(text)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    (reports / f"cleanup-{'applied' if apply else 'preview'}-{stamp}.txt").write_text(text, encoding="utf-8")
    if not apply:
        out("\nThis was a preview. Nothing was changed. Run again with --clean --apply to remove them (a backup is made first).")
        return 0
    if not delete:
        return 0
    if open_by_another(dest_path):
        out("\nThe database is open (a .laccdb file sits next to it). Close Access everywhere, then run this again.")
        return 2
    if not force and hub_using(dest_path):
        out(f"\nThe Hub service ({SERVICE}) is running and is using this database. Stop it first, clean, then start it again.")
        return 2
    if not yes and ask("Type YES to remove these rows (a backup is made first): ").strip() != "YES":
        out("Cancelled. Nothing was changed.")
        return 0
    backup = dest_path.with_name(f"{dest_path.stem}.cleanup-backup-{stamp}{dest_path.suffix}")
    shutil.copy2(dest_path, backup)
    out(f"\nBackup made: {backup}")
    import pyodbc
    cn = pyodbc.connect("DRIVER={Microsoft Access Driver (*.mdb, *.accdb)};DBQ=%s;" % dest_path, autocommit=False)
    try:
        cur = cn.cursor()
        for i, _k, _w in delete:
            cur.execute("DELETE FROM T_ProjectManagement WHERE ID = ?", i)
        cn.commit()
    except Exception as e:  # noqa: BLE001
        cn.rollback()
        cn.close()
        out(f"Stopped by an error ({e}). Nothing was removed.")
        return 3
    cn.close()
    out(f"Removed {len(delete)} row(s). To undo, stop the Hub and copy the backup back over the database.")
    return 0


def run_check(folder: Path, out=print, main: Optional[str] = None) -> int:
    dest_dir, reports = folder / "destination", folder / "reports"
    for d in (dest_dir, reports):
        d.mkdir(parents=True, exist_ok=True)
    dest_path = read_destination(dest_dir, main)
    dest = open_db(str(dest_path), readonly=True)
    try:
        problems = check_integrity(dest)
    finally:
        dest.close()
    text = format_check(dest_path, problems)
    out(text)
    (reports / f"main-check-{datetime.now():%Y%m%d-%H%M%S}.txt").write_text(text, encoding="utf-8")
    return 1 if problems else 0


def run(folder: Path, apply: bool, yes: bool, only: Optional[set[str]], skip: Optional[set[str]], out=print, ask=input,
        include_config: bool = False, force: bool = False, all_tables: bool = False, main: Optional[str] = None,
        create_missing_jobs: bool = False) -> int:
    incoming, dest_dir, reports = folder / "incoming", folder / "destination", folder / "reports"
    for d in (incoming, dest_dir, reports):
        d.mkdir(parents=True, exist_ok=True)
    dest_path = read_destination(dest_dir, main)
    sources = find_sources(incoming, dest_path)
    if not sources:
        out(f"Nothing to copy: put the database files (.accdb, .mdb or .db) in\n  {incoming}")
        return 1
    out(f"MAIN DATABASE : {dest_path}")
    out("Copying from  : " + ", ".join(s.name for s in sources))
    out("")

    results, left = _run_all(sources, dest_path, False, only, skip, include_config, all_tables, create_missing_jobs)
    text = format_report(dest_path, results, False, left)
    out(text)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    (reports / f"merge-preview-{stamp}.txt").write_text(text, encoding="utf-8")
    write_differences(reports / f"merge-differences-{stamp}.csv", results, out)
    if not apply:
        out("\nThis was a preview. Nothing was changed. Run again with --apply (or answer y when asked) to copy.")
        return 0
    if not any(r.copied for r in results):
        out("\nNothing to copy: the main database already has everything it should.")
        return 0
    if open_by_another(dest_path):
        out("\nThe main database is open (a .laccdb file sits next to it). Close Access everywhere, then run this again.")
        return 2
    if not force and hub_using(dest_path):
        out(f"\nThe Hub service ({SERVICE}) is running and is using this database. Stop it first (Services > {SERVICE} > Stop), copy, then start it again.")
        return 2
    if not yes:
        out(f"\nThis writes into: {dest_path}")
        if ask("Type YES to copy these rows into that database (a backup is made first): ").strip() != "YES":
            out("Cancelled. Nothing was changed.")
            return 0
    backup = dest_path.with_name(f"{dest_path.stem}.merge-backup-{stamp}{dest_path.suffix}")
    pre = open_db(str(dest_path), readonly=True)
    try:
        issues_before = {t: n for t, n, _ in check_integrity(pre)}
    finally:
        pre.close()
    shutil.copy2(dest_path, backup)
    out(f"\nBackup made: {backup}")
    try:
        results, left = _run_all(sources, dest_path, True, only, skip, include_config, all_tables, create_missing_jobs)
    except Exception as e:  # noqa: BLE001 - put everything back
        out(f"\nStopped by an error ({e}). Putting the backup back.")
        shutil.copy2(backup, dest_path)
        return 3
    text = format_report(dest_path, results, True, left)
    out("\n" + text)
    # look at the main database again: did the copy introduce any problem?
    post = open_db(str(dest_path), readonly=True)
    try:
        after = check_integrity(post)
    finally:
        post.close()
    new_problems = [(t, n, ex) for t, n, ex in after if n > issues_before.get(t, 0)]
    if new_problems:
        check = "\nAFTER THE COPY a check of the main database found problems the copy introduced:\n" + format_check(dest_path, new_problems)
    else:
        check = "\nAfter the copy a check of the main database found nothing new wrong (no orphaned lines, duplicate weeks or punches, or missing references)."
    out(check)
    (reports / f"merge-report-{stamp}.txt").write_text(text + "\n" + check + f"\n\nBackup: {backup}\n", encoding="utf-8")
    write_differences(reports / f"merge-differences-{stamp}.csv", results, out)
    out(f"\nReport saved in {reports}\nTo undo everything this run did, stop the Hub and copy the backup back over the main database.")
    return 0 if not any(r.error for r in results) and not new_problems else 4


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Copy what the main database is missing out of test copies of it, safely.")
    ap.add_argument("--folder", help="the folder holding incoming\\ and destination\\ (default: next to this program)")
    ap.add_argument("--apply", action="store_true", help="copy the rows (default: preview only)")
    ap.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    ap.add_argument("--check", action="store_true", help="only test the main database for problems (orphaned lines, duplicate weeks or punches, missing references)")
    ap.add_argument("--clean", action="store_true", help="tidy the main database: remove blank repeated rows of T_ProjectManagement (preview unless --apply)")
    ap.add_argument("--only", help="comma-separated tables to look at (default: all)")
    ap.add_argument("--skip", help="comma-separated tables to leave out")
    ap.add_argument("--include-config", action="store_true", help="also copy Hub settings and logs (email settings, outbox, follow-ups, access levels): normally NOT wanted")
    ap.add_argument("--create-missing-jobs", action="store_true", help="when bringing in timesheet history, add the jobs Access does not have to T_Contacts (Job-Location) so those weeks can be written")
    ap.add_argument("--main", help="the full path of the main database (instead of a note in the destination folder)")
    ap.add_argument("--all-tables", action="store_true", help="also merge the shop's other tables (inventory, purchasing, MTO, parts ...): normally NOT wanted from a pilot copy")
    ap.add_argument("--force", action="store_true", help="copy even though the Hub service is running against this database")
    args = argv if argv is not None else sys.argv[1:]
    a = ap.parse_args(args)
    folder = Path(a.folder) if a.folder else base_folder()
    only = {t.strip().lower() for t in a.only.split(",") if t.strip()} if a.only else None
    skip = {t.strip().lower() for t in a.skip.split(",") if t.strip()} if a.skip else None
    interactive = not args and sys.stdin.isatty()          # double-clicked: preview, then ask
    try:
        if a.check:
            return run_check(folder, main=a.main)
        if a.clean:
            return run_clean(folder, a.apply, a.yes, force=a.force, main=a.main)
        if interactive:
            code = run(folder, False, False, only, skip, include_config=a.include_config, all_tables=a.all_tables, main=a.main, create_missing_jobs=a.create_missing_jobs)
            if code == 0 and input("\nCopy these rows into the main database now? (y/N) ").strip().lower() == "y":
                code = run(folder, True, False, only, skip, include_config=a.include_config, force=a.force, all_tables=a.all_tables, main=a.main, create_missing_jobs=a.create_missing_jobs)
            input("\nPress Enter to close.")
            return code
        return run(folder, a.apply, a.yes, only, skip, include_config=a.include_config, force=a.force, all_tables=a.all_tables, main=a.main, create_missing_jobs=a.create_missing_jobs)
    except SystemExit as e:
        if interactive and e.code:
            print(e.code)
            input("\nPress Enter to close.")
            return 1
        raise
    except Exception:                                      # double-clicked: keep the window open so the error can be read
        if not interactive:
            raise
        import traceback
        traceback.print_exc()
        print("\nThe tool stopped because of the error above. Send a photo of this window.")
        input("\nPress Enter to close.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
