r"""
Import PAST time-off records from the PTO Tracker workbook into Access (T_Timeoff_logs).

The Hub reads time off from Access once a minute (timeoff_access.py -> Timesheet/pto.py), so records that are in
Access show up on the dashboard's time-off History and on each worker's page. The workbook still holds the years
before the Hub (2022-2025 sheets). This tool moves them across.

    python tools/import_pto_history.py --workbook "PTO Tracker V1.xlsx" --access-db "D:\copy\DBMS_be.accdb"
        DRY RUN (the default): reads both files, writes NOTHING to Access, prints a summary and writes
        pto-history-preview.md and pto-history-preview.csv listing exactly what would happen.

    ... --apply
        Takes a timestamped backup of the .accdb next to it, then inserts the rows in ONE transaction and
        checks the row counts before and after. Safe to run again: rows already in Access are skipped.

    ... --undo [--apply]
        Lists (or, with --apply, deletes) the rows this tool inserted. They are recognised by
        T_Timeoff_logs.ModifiedBy = 'Imported from PTO workbook'.

    --allow-live    required to WRITE to Z:, to a network share, or to the file the Hub is configured to use.
    --no-backup     skip the backup (do not).
    --before DATE   only import days before DATE (default: 1 January of this year).
    --map "Name=ID" tie a workbook name to a T_Contacts.ID by hand (repeatable) for names that were not matched.
    --blank-type    what to record when the workbook has no PTO Type (default: leave the type empty, as the
                    2026 import did; "unpaid" files them as Unpaid).
    --skip-not-approved  leave out the rows the workbook marks "Not Approved" (default: file them as Declined).
    --include-conflicts  also insert a day that Access already has a *different* record for.
    --no-request-ids     leave Request_ID empty (the dashboard History list only shows rows that have one).

What counts as "past": a day before the start of the current calendar year. The current year is already in
Access (loaded from the same workbook by the database upgrade) and is never touched. On top of that, nothing is
duplicated: a workbook row is skipped when Access already has the same worker, day, type and hours, and a day
for which Access holds a different record is reported as a conflict and skipped.

Meaning of the workbook columns
    Employee            -> T_Contacts (Contact Type = Employee); names that match no single contact are listed, never guessed
    Abscent Type        -> Not Approved = Declined; Approved / Partial Day / Sick = Approved
                           (AbsenceType: Approved or Partial Day as the workbook says, else Partial Day when under 8 h)
    PTO Type            -> PTO / Sick / Autho. Absence / Unpaid; "Holiday" is filed as Autho. Absence (the notes keep
                           the word Holiday, which the Hub reads as holiday pay); blank + Abscent Type Sick -> Sick
    The 2022 sheet has no Abscent Type: every row is Approved.
"""
from __future__ import annotations

import argparse
import csv
import os
import re
import shutil
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Optional

MARKER = "Imported from PTO workbook"            # T_Timeoff_logs.ModifiedBy on every row this tool inserts
FULL_DAY_HOURS = 8.0
DRIVER = "Microsoft Access Driver (*.mdb, *.accdb)"
# A tracker spelling that does not match the contact by name (the Hub's own list, Timesheet/export_pto_seed.py).
ALIASES = {"Jordon": "Jordan Ferrel"}

# workbook "PTO Type" -> T_Timeoff_Type.TimeoffType
KIND_TO_TYPE = {"pto": "PTO", "p.t.o.": "PTO", "sick": "Sick", "sick pay": "Sick", "unpaid": "Unpaid",
                "autho. absence": "Autho. Absence", "auth. t.o.": "Autho. Absence", "authorized absence": "Autho. Absence",
                "auth abs": "Autho. Absence", "holiday": "Autho. Absence"}
ABSENT_VALUES = {"approved", "partial day", "not approved", "sick", ""}

LOG_TABLE = "T_Timeoff_logs"
LOG_COLUMNS = ("ID", "Employee_ID", "AbsenceType_ID", "TimeoffType_ID", "Timeoff_Date", "Hours", "Notes", "DateCreated",
               "DateModified", "CreatedBy", "ModifiedBy", "ApprovalStatus_ID", "ApprovalDate", "Approved_by", "Request_ID")
LOOKUP_TABLES = {"type": ("T_Timeoff_Type", "TimeoffType"), "absence": ("T_Timeoff_AbsenceType", "AbsenceType"),
                 "status": ("T_Timeoff_ApprovalStatus", "ApprovalStatus")}


class ImportFailure(RuntimeError):
    """Something is wrong with the inputs or the database; the message says what and what to do."""


class LiveRefused(ImportFailure):
    """The target looks like the live database and --allow-live was not given."""


# ── the workbook ────────────────────────────────────────────────────────────

@dataclass
class SourceRow:
    sheet: str
    row: int
    name: str
    absent: str
    kind: str
    day: Optional[date]
    hours: Optional[float]
    notes: str
    problem: str = ""


_SHEET = re.compile(r"^(\d{4})\s+(PTO Log|Absence Log)$", re.I)
_HEADERS = {"employee": "name", "abscent type": "absent", "absent type": "absent", "pto type": "kind", "date": "day",
            "hours": "hours", "notes": "notes"}


def _to_date(v: Any) -> Optional[date]:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return None


def _to_hours(v: Any) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.fullmatch(r"\s*(\d*\.?\d+)\s*(hrs?|hours?)?\s*", str(v), re.I)
    return float(m.group(1)) if m else None


def read_workbook(path: str) -> tuple[list[SourceRow], list[str]]:
    """
    Every time-off row on the "<year> PTO Log" / "<year> Absence Log" sheets. The columns are found by their header
    (first occurrence of each, left to right, stopping at the first empty header cell: the summary tables to the
    right of the log repeat the word Employee). Returns (rows, notes about sheets).
    """
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    rows: list[SourceRow] = []
    notes: list[str] = []
    try:
        for ws in wb.worksheets:
            if not _SHEET.match(ws.title.strip()):
                notes.append(f"sheet '{ws.title}' ignored (not a log sheet)")
                continue
            it = ws.iter_rows(values_only=True)
            header = next(it, None) or ()
            cols: dict[str, int] = {}
            for i, h in enumerate(header):
                if h is None or str(h).strip() == "":
                    if cols:
                        break
                    continue
                key = _HEADERS.get(str(h).strip().lower())
                if key and key not in cols:
                    cols[key] = i
            missing = [k for k in ("name", "day", "hours") if k not in cols]
            if missing:
                raise ImportFailure(f"sheet '{ws.title}': cannot find the column(s) {', '.join(missing)} in its header row "
                                   f"(expected Employee, Date, Hours).")
            n = 0
            for r, vals in enumerate(it, start=2):
                def g(k):
                    i = cols.get(k)
                    return vals[i] if i is not None and i < len(vals) else None
                name, raw_day = g("name"), g("day")
                if (name is None or str(name).strip() == "") and raw_day is None:
                    continue
                day, hours = _to_date(raw_day), _to_hours(g("hours"))
                problem = ""
                if name is None or str(name).strip() == "":
                    problem = "no employee name"
                elif day is None:
                    problem = f"date '{raw_day}' is not a date"
                elif hours is None:
                    problem = f"hours '{g('hours')}' is not a number"
                rows.append(SourceRow(ws.title.strip(), r, " ".join(str(name or "").split()), str(g("absent") or "").strip(),
                                      str(g("kind") or "").strip(), day, hours, str(g("notes") or "").strip(), problem))
                n += 1
            notes.append(f"sheet '{ws.title}': {n} rows")
    finally:
        wb.close()
    return rows, notes


# ── who is who ──────────────────────────────────────────────────────────────

def _n(s: Any) -> str:
    return " ".join(str(s or "").replace(".", " ").split()).lower()


def resolve_contact(employees: list[dict], person: str, aliases: Optional[dict] = None,
                    manual: Optional[dict] = None) -> tuple[Optional[int], str]:
    """
    The Employee contact for a name as the tracker spells it ("Emanuel H Ivy"): (contact id, "") or (None, why not).
    employees: [{"id", "first", "middle", "last"}]. The rules are the ones the database upgrade and the Hub use:
      0. a --map the owner gave;
      1. the Hub's alias list (a login first name -> tracker full name) for a contact with no last name yet;
      2. first + last (or first + middle + last) equal to the tracker name, so "Trevor Parks Jr" works;
      3. tracker first and last word equal to the contact's first and last name (the tracker's middle initial is ignored);
      4. the one contact with NO last name whose first name starts the tracker's ("Chris" for "Christopher Lentowski").
    More than one candidate, or none, is never guessed.
    """
    by_id = {e["id"]: e for e in employees}
    key = _n(person)
    if manual and key in manual:
        cid = manual[key]
        return (cid, "") if cid in by_id else (None, f"--map points at contact {cid}, which is not an Employee contact")
    parts = key.split()
    if not parts:
        return None, "empty name"

    def pick(hits: list[int], what: str) -> Optional[tuple[Optional[int], str]]:
        if len(hits) == 1:
            return hits[0], ""
        if hits:
            return None, f"{what} matches several contacts ({', '.join(str(h) for h in sorted(hits))})"
        return None

    for login, tracker in (aliases or {}).items():
        if _n(tracker) == key:
            out = pick([e["id"] for e in employees if _n(e["first"]) == _n(login) and not _n(e["last"])], "alias")
            if out:
                return out
    out = pick([e["id"] for e in employees if key in (_n(f"{e['first']} {e['last']}"), _n(f"{e['first']} {e['middle']} {e['last']}"))
                and _n(e["last"])], "full name")
    if out:
        return out
    if len(parts) > 1:
        out = pick([e["id"] for e in employees if _n(e["first"]) == parts[0] and _n(e["last"]) == parts[-1]], "first + last name")
        if out:
            return out
    out = pick([e["id"] for e in employees if not _n(e["last"]) and len(_n(e["first"])) >= 3 and parts[0].startswith(_n(e["first"]))],
               "first name")
    if out:
        return out
    return None, "no Employee contact with this name"


def display_name(e: dict) -> str:
    return " ".join(x for x in ((e.get("first") or "").strip(), (e.get("last") or "").strip()) if x)


# ── the plan ────────────────────────────────────────────────────────────────

INSERT, PRESENT, CONFLICT, UNMATCHED, WB_DUP, NOT_PAST, BAD, SKIPPED = (
    "insert", "already in Access", "conflict (Access has a different record that day)", "unmatched name",
    "duplicate inside the workbook", "not past (left to Access)", "cannot read", "left out (--skip-not-approved)")


@dataclass
class Planned:
    action: str
    src: SourceRow
    why: str = ""
    contact_id: Optional[int] = None
    employee: str = ""
    type_name: str = ""
    absence_name: str = ""
    status_name: str = ""
    request_id: Optional[int] = None
    flags: list[str] = field(default_factory=list)

    @property
    def year(self) -> int:
        return self.src.day.year if self.src.day else 0


def classify(src: SourceRow, blank_type: str = "empty") -> tuple[str, str, str, list[str], str]:
    """(type_name, absence_name, status_name, notes about the mapping, problem). problem != '' means the row cannot be mapped."""
    absent = src.absent.strip().lower()
    if absent not in ABSENT_VALUES:
        return "", "", "", [], f"unknown Abscent Type '{src.absent}'"
    flags: list[str] = []
    kind = src.kind.strip().lower()
    type_name = ""
    if kind:
        type_name = KIND_TO_TYPE.get(kind, "")
        if not type_name:
            return "", "", "", [], f"unknown PTO Type '{src.kind}'"
        if kind == "holiday":
            flags.append("PTO Type 'Holiday' filed as Autho. Absence")
    elif absent == "sick":
        type_name = "Sick"
        flags.append("no PTO Type; Abscent Type is Sick -> Sick")
    elif blank_type == "unpaid":
        type_name = "Unpaid"
        flags.append("no PTO Type -> Unpaid (--blank-type unpaid)")
    else:
        flags.append("no PTO Type; type left empty")
    status = "Declined" if absent == "not approved" else "Approved"
    absence = ""
    if status == "Approved":
        if absent == "partial day":
            absence = "Partial Day"
        elif absent == "approved":
            absence = "Approved"
        else:
            absence = "Partial Day" if (src.hours or 0) < FULL_DAY_HOURS else "Approved"
    return type_name, absence, status, flags, ""


def _key(emp: int, day: date, type_id: Optional[int], hours: float) -> tuple:
    return (emp, day, type_id, round(float(hours), 4))


def plan_import(rows: list[SourceRow], employees: list[dict], lookups: dict, existing: list[dict], cutoff: date,
                aliases: Optional[dict] = None, manual: Optional[dict] = None, blank_type: str = "empty",
                include_conflicts: bool = False, first_request_id: Optional[int] = None, skip_not_approved: bool = False) -> list[Planned]:
    """
    Decide, for every workbook row, what happens to it. Pure: no I/O. `existing` is what Access holds now
    ([{"employee_id", "day", "type_id", "hours", "modified_by"}]); `first_request_id` None = leave Request_ID empty.
    """
    type_ids = {_n(k): v for k, v in lookups.get("type", {}).items()}
    present = {_key(e["employee_id"], e["day"], e["type_id"], e["hours"]) for e in existing}
    foreign_days = {(e["employee_id"], e["day"]) for e in existing if (e.get("modified_by") or "") != MARKER}
    seen: set[tuple] = set()
    cache: dict[str, tuple[Optional[int], str]] = {}
    by_id = {e["id"]: e for e in employees}
    out: list[Planned] = []
    for src in rows:
        if src.problem:
            out.append(Planned(BAD, src, src.problem))
            continue
        if src.name not in cache:
            cache[src.name] = resolve_contact(employees, src.name, aliases, manual)
        cid, why = cache[src.name]
        if cid is None:
            out.append(Planned(UNMATCHED, src, why))
            continue
        emp = display_name(by_id[cid])
        type_name, absence, status, flags, problem = classify(src, blank_type)
        if skip_not_approved and not problem and status == "Declined":
            out.append(Planned(SKIPPED, src, "--skip-not-approved", cid, emp, type_name, "", status))
            continue
        if problem:
            out.append(Planned(BAD, src, problem, cid, emp))
            continue
        p = Planned(INSERT, src, "", cid, emp, type_name, absence, status, flags=flags)
        if src.day >= cutoff:
            p.action, p.why = NOT_PAST, f"on or after {cutoff.isoformat()}"
            out.append(p)
            continue
        tid = type_ids.get(_n(type_name)) if type_name else None
        if type_name and tid is None:
            p.action, p.why = BAD, f"'{type_name}' is not in T_Timeoff_Type"
            out.append(p)
            continue
        k = _key(cid, src.day, tid, src.hours)
        if k in present:
            p.action = PRESENT
        elif k in seen:
            p.action, p.why = WB_DUP, "same worker, day, type and hours appear twice in the workbook; imported once"
        elif (cid, src.day) in foreign_days and not include_conflicts:
            p.action = CONFLICT
            p.why = "Access already has another record for this worker on this day"
        else:
            seen.add(k)
        if (src.hours or 0) > FULL_DAY_HOURS:
            p.flags.append(f"{src.hours:g} hours in one day: please check")
        out.append(p)
    todo = sorted((p for p in out if p.action == INSERT), key=lambda p: (p.src.day, p.employee, p.src.sheet, p.src.row))
    if first_request_id is not None:
        for i, p in enumerate(todo, start=first_request_id):
            p.request_id = i
    return out


# ── safety ──────────────────────────────────────────────────────────────────

def _norm_path(p: str) -> str:
    return os.path.normcase(os.path.abspath(os.path.expanduser(str(p)))).rstrip("\\/")


def live_paths() -> list[str]:
    """The files the Hub is configured to use (environment, then config.py/.env when it can be imported)."""
    found = [os.environ.get("ACCESS_DB_PATH") or ""]
    try:
        hub = str(Path(__file__).resolve().parent.parent)
        if hub not in sys.path:
            sys.path.append(hub)
        import config
        found.append(getattr(config, "ACCESS_DB_PATH", None) or "")
    except Exception:                              # noqa: BLE001 - the tool must work without the Hub installed
        pass
    return [p for p in found if p]


def guard_target(path: str, writing: bool, allow_live: bool, configured: Optional[list[str]] = None) -> None:
    """Refuse to WRITE to the live database unless --allow-live. Reading (a dry run) is always allowed."""
    if not writing or allow_live:
        return
    raw = str(path).strip()
    norm = _norm_path(raw)
    if norm[:2].lower() == "z:" or raw[:2].lower() == "z:":
        raise LiveRefused(f"{path} is on drive Z:, the company's live database. Close Access, take a backup, and pass "
                          f"--allow-live if you really mean to change it.")
    if norm.startswith("\\\\"):
        raise LiveRefused(f"{path} is on a network share. Pass --allow-live if you really mean to change it.")
    for live in (configured if configured is not None else live_paths()):
        if _norm_path(live) == norm:
            raise LiveRefused(f"{path} is the database this Hub is configured to use. Pass --allow-live if you really mean to change it.")


def make_backup(path: str, now: Optional[datetime] = None) -> str:
    src = Path(path)
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    dst = src.with_name(f"{src.stem}.backup-{stamp}{src.suffix}")
    if dst.exists():
        raise ImportFailure(f"backup {dst} already exists; wait a second and run again")
    shutil.copy2(src, dst)
    if dst.stat().st_size != src.stat().st_size:
        dst.unlink(missing_ok=True)
        raise ImportFailure(f"the backup of {src} is not the same size as the original; nothing was written")
    return str(dst)


# ── Access ──────────────────────────────────────────────────────────────────

def _day(v: Any) -> Optional[date]:
    if isinstance(v, datetime):
        return v.date()
    return v if isinstance(v, date) else None


class AccessBackend:
    """
    pyodbc against the .accdb. A dry run opens it read-only; --apply uses ONE writer connection for everything
    (Access hides fresh commits from other connections for a few seconds, so the checks use the same one).
    """

    def __init__(self, path: str, writable: bool = False):
        import pyodbc
        if not Path(path).exists():
            raise ImportFailure(f"Access database not found: {path}")
        self.path = path
        self.conn = pyodbc.connect(f"DRIVER={{{DRIVER}}};DBQ={Path(path).resolve()};" + ("" if writable else "ReadOnly=1;"),
                                   autocommit=False)

    def close(self) -> None:
        self.conn.close()

    def check_schema(self) -> list[str]:
        cur, problems = self.conn.cursor(), []

        def cols(table: str) -> set[str]:
            return {c.column_name.lower() for c in cur.columns(table=table)}

        have = cols(LOG_TABLE)
        if not have:
            problems.append(f"table {LOG_TABLE} is missing (run the database upgrade first)")
        else:
            miss = [c for c in LOG_COLUMNS if c.lower() not in have]
            if miss:
                problems.append(f"{LOG_TABLE} is missing column(s): {', '.join(miss)} (run the database upgrade first)")
        for table, col in LOOKUP_TABLES.values():
            got = cols(table)
            if not got:
                problems.append(f"table {table} is missing (run the database upgrade first)")
            elif col.lower() not in got:
                problems.append(f"{table} is missing column {col}")
        need = {"id", "first name", "middle name", "last name", "contact type"}
        got = cols("T_Contacts")
        if not got or need - got:
            problems.append("T_Contacts is missing column(s): " + ", ".join(sorted(need - got)) if got else "table T_Contacts is missing")
        return problems

    def employees(self) -> list[dict]:
        return [{"id": int(r[0]), "first": (r[1] or "").strip(), "middle": (r[2] or "").strip(), "last": (r[3] or "").strip()}
                for r in self.conn.cursor().execute(
                    "SELECT ID, [First Name], [Middle Name], [Last Name] FROM T_Contacts WHERE [Contact Type] = 'Employee'").fetchall()]

    def lookups(self) -> dict:
        cur = self.conn.cursor()
        return {k: {str(r[1]).strip(): int(r[0]) for r in cur.execute(f"SELECT ID, [{col}] FROM [{table}]").fetchall() if r[1]}
                for k, (table, col) in LOOKUP_TABLES.items()}

    def existing(self) -> list[dict]:
        return [{"employee_id": None if r[0] is None else int(r[0]), "day": _day(r[1]),
                 "type_id": None if r[2] is None else int(r[2]), "hours": float(r[3] or 0), "modified_by": r[4] or ""}
                for r in self.conn.cursor().execute(
                    f"SELECT Employee_ID, Timeoff_Date, TimeoffType_ID, [Hours], ModifiedBy FROM [{LOG_TABLE}]").fetchall()]

    def max_request_id(self) -> int:
        return int(self.conn.cursor().execute(f"SELECT MAX(Request_ID) FROM [{LOG_TABLE}]").fetchone()[0] or 0)

    def _count(self, where: str = "", params: tuple = ()) -> int:
        return int(self.conn.cursor().execute(f"SELECT COUNT(*) FROM [{LOG_TABLE}] {where}", params).fetchone()[0])

    def counts(self) -> dict:
        return {"total": self._count(), "marked": self._count("WHERE ModifiedBy = ?", (MARKER,))}

    def insert(self, rows: list[dict]) -> dict:
        """Insert all rows or none. Returns the counts after the commit."""
        before = self.counts()
        cur = self.conn.cursor()
        try:
            for r in rows:
                cur.execute(
                    f"INSERT INTO [{LOG_TABLE}] (Employee_ID, AbsenceType_ID, TimeoffType_ID, Timeoff_Date, [Hours], Notes, "
                    "DateCreated, CreatedBy, ModifiedBy, ApprovalStatus_ID, Request_ID) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (r["employee_id"], r["absence_id"], r["type_id"], datetime.combine(r["day"], datetime.min.time()),
                     float(r["hours"]), (r["notes"] or "")[:255], r["created"], (r["created_by"] or "")[:60], MARKER,
                     r["status_id"], r["request_id"]))
            mid = self.counts()
            if mid["total"] != before["total"] + len(rows) or mid["marked"] != before["marked"] + len(rows):
                raise ImportFailure(f"row count check failed before commit: expected {before['total'] + len(rows)} rows, "
                                   f"found {mid['total']}; nothing was written")
        except Exception:
            self.conn.rollback()
            raise
        self.conn.commit()
        return self.counts()

    def delete_marked(self) -> dict:
        before = self.counts()
        try:
            self.conn.cursor().execute(f"DELETE FROM [{LOG_TABLE}] WHERE ModifiedBy = ?", (MARKER,))
            mid = self.counts()
            if mid["marked"] != 0 or mid["total"] != before["total"] - before["marked"]:
                raise ImportFailure("row count check failed before commit; nothing was deleted")
        except Exception:
            self.conn.rollback()
            raise
        self.conn.commit()
        return self.counts()


# ── the preview ─────────────────────────────────────────────────────────────

def summarize(plan: list[Planned]) -> dict:
    c = Counter(p.action for p in plan)
    return {a: c.get(a, 0) for a in (INSERT, PRESENT, CONFLICT, WB_DUP, UNMATCHED, NOT_PAST, BAD, SKIPPED) if a != SKIPPED or c.get(a)}


def write_preview(plan: list[Planned], md_path: Path, csv_path: Path, ctx: dict) -> None:
    ins = [p for p in plan if p.action == INSERT]
    s = summarize(plan)
    L: list[str] = []
    mode = ctx["mode"]
    L += ["# PTO history import: " + mode, "",
          f"- Workbook: `{ctx['workbook']}`", f"- Access database: `{ctx['db']}`",
          f"- Cutoff: days before **{ctx['cutoff']}** are past; later days are left to Access",
          f"- Generated: {ctx['when']}", f"- Marker on inserted rows: ModifiedBy = `{MARKER}`", ""]
    L += ["## Summary", "", "| Outcome | Rows |", "|---|---:|"]
    for a, n in s.items():
        L.append(f"| {a} | {n} |")
    L += ["", f"**{len(ins)} row(s) {'inserted' if mode.startswith('APPLIED') else 'would be inserted'}.**", ""]
    if ins:
        L += ["## To insert, by year and type", "", "| Year | Type | Status | Rows | Hours |", "|---:|---|---|---:|---:|"]
        g: dict[tuple, list[float]] = defaultdict(lambda: [0, 0.0])
        for p in ins:
            k = (p.year, p.type_name or "(empty)", p.status_name)
            g[k][0] += 1
            g[k][1] += p.src.hours
        for k in sorted(g):
            L.append(f"| {k[0]} | {k[1]} | {k[2]} | {g[k][0]} | {g[k][1]:g} |")
        L += ["", "## To insert, by employee and year", ""]
        years = sorted({p.year for p in ins})
        L += ["| Employee | " + " | ".join(str(y) for y in years) + " | Total |", "|---|" + "---:|" * (len(years) + 1)]
        e: dict[str, Counter] = defaultdict(Counter)
        for p in ins:
            e[p.employee][p.year] += 1
        for name in sorted(e):
            L.append(f"| {name} | " + " | ".join(str(e[name].get(y, 0)) for y in years) + f" | {sum(e[name].values())} |")
        L += ["", "## To insert, by employee and type", "", "| Employee | Type | Status | Rows | Hours |", "|---|---|---|---:|---:|"]
        h: dict[tuple, list[float]] = defaultdict(lambda: [0, 0.0])
        for p in ins:
            k = (p.employee, p.type_name or "(empty)", p.status_name)
            h[k][0] += 1
            h[k][1] += p.src.hours
        for k in sorted(h):
            L.append(f"| {k[0]} | {k[1]} | {k[2]} | {h[k][0]} | {h[k][1]:g} |")
    unm = Counter((p.src.name, p.why) for p in plan if p.action == UNMATCHED)
    if unm:
        L += ["", "## Names not matched to a contact (skipped, never guessed)", "", "| Workbook name | Rows | Why |", "|---|---:|---|"]
        for (name, why), n in sorted(unm.items()):
            years = sorted({p.year for p in plan if p.action == UNMATCHED and p.src.name == name})
            L.append(f"| {name} | {n} ({', '.join(map(str, years))}) | {why} |")
        L += ["", "Fix: add the person as an Employee contact in Access, or pass `--map \"Workbook Name=ContactID\"`."]
    for action in (CONFLICT, WB_DUP, BAD):
        rows = [p for p in plan if p.action == action]
        if rows:
            L += ["", f"## {action[0].upper() + action[1:]} ({len(rows)})", "", "| Sheet row | Employee | Day | Type | Hours | Why |", "|---|---|---|---|---:|---|"]
            for p in rows[:60]:
                L.append(f"| {p.src.sheet} r{p.src.row} | {p.employee or p.src.name} | {p.src.day} | {p.src.kind or '-'} | {p.src.hours} | {p.why} |")
            if len(rows) > 60:
                L.append(f"| ... | {len(rows) - 60} more in the CSV | | | | |")
    flagged = [p for p in ins if p.flags]
    if flagged:
        c = Counter(f for p in flagged for f in p.flags if "please check" not in f)
        L += ["", "## Mapping notes (rows to be inserted)", ""] + [f"- {n} row(s): {f}" for f, n in c.most_common()]
        chk = [p for p in flagged if any("please check" in f for f in p.flags)]
        if chk:
            L += ["", "Rows with more than 8 hours in a day (imported as written; please check):", ""]
            L += [f"- {p.employee} {p.src.day} {p.type_name or '-'} {p.src.hours:g} h ({p.src.sheet} r{p.src.row})" for p in chk]
    L += ["", f"Every row, with its outcome, is in `{csv_path.name}`.", ""]
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text("\n".join(L), encoding="utf-8")
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["outcome", "why", "sheet", "row", "workbook_name", "contact_id", "employee", "day", "type", "absence_type",
                    "status", "hours", "notes", "request_id", "mapping_notes"])
        for p in sorted(plan, key=lambda p: (p.action != INSERT, p.src.day or date.min, p.src.name, p.src.row)):
            w.writerow([p.action, p.why, p.src.sheet, p.src.row, p.src.name, p.contact_id or "", p.employee, p.src.day or "",
                        p.type_name, p.absence_name, p.status_name, p.src.hours if p.src.hours is not None else "", p.src.notes,
                        p.request_id or "", "; ".join(p.flags)])


# ── the run ─────────────────────────────────────────────────────────────────

def _parse_map(items: list[str]) -> dict:
    out = {}
    for it in items or []:
        name, _, cid = it.rpartition("=")
        if not name.strip() or not cid.strip().isdigit():
            raise ImportFailure(f"--map expects \"Workbook Name=ContactID\", got '{it}'")
        out[_n(name)] = int(cid)
    return out


def _say(*a) -> None:
    print(*a)


def run(argv: Optional[list[str]] = None, backend_factory: Optional[Callable[[str, bool], Any]] = None,
        today: Optional[date] = None, configured_live: Optional[list[str]] = None, now: Optional[datetime] = None) -> int:
    ap = argparse.ArgumentParser(description="Import past time-off records from the PTO Tracker workbook into Access T_Timeoff_logs "
                                             "(dry run unless --apply).")
    ap.add_argument("--workbook", help="the PTO Tracker .xlsx")
    ap.add_argument("--access-db", required=True, help="the .accdb to read (and, with --apply, change)")
    ap.add_argument("--apply", action="store_true", help="really write (default: dry run, nothing is written)")
    ap.add_argument("--undo", action="store_true", help="list (or, with --apply, delete) the rows this tool inserted")
    ap.add_argument("--allow-live", action="store_true", help="allow writing to Z:, a network share or the Hub's configured database")
    ap.add_argument("--no-backup", action="store_true", help="do not make a backup copy before writing")
    ap.add_argument("--before", help="import only days before this date (YYYY-MM-DD); default 1 January of this year")
    ap.add_argument("--map", action="append", default=[], metavar="NAME=ID", help="tie a workbook name to a T_Contacts.ID")
    ap.add_argument("--blank-type", choices=("empty", "unpaid"), default="empty")
    ap.add_argument("--skip-not-approved", action="store_true", help="do not import rows marked Not Approved in the workbook")
    ap.add_argument("--include-conflicts", action="store_true")
    ap.add_argument("--no-request-ids", action="store_true")
    ap.add_argument("--preview", help="markdown preview path (default: pto-history-preview.md in the current folder)")
    a = ap.parse_args(argv)
    today = today or date.today()
    now = now or datetime.now()
    factory = backend_factory or (lambda path, writable: AccessBackend(path, writable))
    if not a.undo and not a.workbook:
        ap.error("--workbook is required (unless --undo)")

    try:
        guard_target(a.access_db, a.apply, a.allow_live, configured_live)
        cutoff = date.fromisoformat(a.before) if a.before else date(today.year, 1, 1)
        manual = _parse_map(a.map)
        md = Path(a.preview or "pto-history-preview.md")
        csv_path = md.with_suffix(".csv")
        backup = ""
        if a.apply and not a.no_backup:
            if not Path(a.access_db).exists():
                raise ImportFailure(f"Access database not found: {a.access_db}")
            backup = make_backup(a.access_db, now)
            _say(f"Backup written: {backup}")
        be = factory(a.access_db, a.apply)
        try:
            problems = be.check_schema()
            if problems:
                raise ImportFailure("This database is not ready for the import:\n  - " + "\n  - ".join(problems))
            if a.undo:
                c = be.counts()
                _say(f"{c['marked']} row(s) marked '{MARKER}' in T_Timeoff_logs ({c['total']} rows in all).")
                if not a.apply:
                    _say("Dry run: nothing deleted. Add --apply to delete them.")
                    return 0
                after = be.delete_marked()
                _say(f"Deleted. {after['total']} rows remain, {after['marked']} marked.")
                return 0
            rows, notes = read_workbook(a.workbook)
            for n in notes:
                _say("  " + n)
            employees, lookups, existing = be.employees(), be.lookups(), be.existing()
            first_id = None if a.no_request_ids else be.max_request_id() + 1
            plan = plan_import(rows, employees, lookups, existing, cutoff, ALIASES, manual, a.blank_type, a.include_conflicts, first_id,
                               a.skip_not_approved)
            s = summarize(plan)
            ins = [p for p in plan if p.action == INSERT]
            _say(f"Read {len(rows)} workbook rows; cutoff {cutoff}.")
            for k, v in s.items():
                _say(f"  {k:55s} {v:5d}")
            result = ""
            if a.apply and ins:
                ids = {k.lower(): v for k, v in lookups["type"].items()}
                abs_ids = {k.lower(): v for k, v in lookups["absence"].items()}
                st_ids = {k.lower(): v for k, v in lookups["status"].items()}
                try:
                    payload = [{"employee_id": p.contact_id, "type_id": ids.get(p.type_name.lower()) if p.type_name else None,
                                "absence_id": abs_ids[p.absence_name.lower()] if p.absence_name else None,
                                "day": p.src.day, "hours": p.src.hours, "notes": p.src.notes, "created": now, "created_by": p.employee,
                                "status_id": st_ids[p.status_name.lower()], "request_id": p.request_id} for p in ins]
                except KeyError as e:
                    raise ImportFailure(f"T_Timeoff_AbsenceType / T_Timeoff_ApprovalStatus has no row named {e}; run the database upgrade first")
                before = be.counts()
                after = be.insert(payload)
                if after["total"] != before["total"] + len(payload):
                    raise ImportFailure("row count check failed after the write")
                result = f"{len(payload)} inserted; T_Timeoff_logs now has {after['total']} rows ({after['marked']} marked as imported)"
                _say(result)
            elif a.apply:
                result = "nothing to insert (everything is already in Access)"
                _say(result)
            else:
                _say(f"DRY RUN: nothing written. {len(ins)} row(s) would be inserted. Add --apply to write them.")
            mode = ("APPLIED: " + result) if a.apply else "DRY RUN (nothing written)"
            write_preview(plan, md, csv_path, {"mode": mode, "workbook": a.workbook, "db": a.access_db, "cutoff": cutoff.isoformat(),
                                               "when": now.strftime("%Y-%m-%d %H:%M")})
            _say(f"Preview: {md}  and  {csv_path}")
            return 0
        finally:
            be.close()
    except ImportFailure as e:
        _say(f"ERROR: {e}")
        return 2


def main() -> None:
    sys.exit(run())


if __name__ == "__main__":
    main()
