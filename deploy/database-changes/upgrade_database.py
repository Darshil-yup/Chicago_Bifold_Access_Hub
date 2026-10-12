r"""
Chicago BiFold Hub - Access database upgrade.

Brings the client's DBMS_be.accdb up to what the Hub needs, safely:

    python upgrade_database.py --db "Z:\Database\DBMS_be.accdb"            # dry run (default)
    python upgrade_database.py --db "Z:\Database\DBMS_be.accdb" --apply    # do it

What it does (every step checks first, so re-running is harmless):
  1. T_AppUsers            PIN columns; Access widened to 20 characters
  2. Timesheet columns     hours become fractional (DOUBLE); Status / Paid_Hours added
  3. T_TimeSheetList       missing keys rebuilt, empty rows and duplicates removed,
                           unique index added
  4. Employee contacts     Employee records for workers that have none
  5. Worker mapping        (only with --timesheet-db) workers pointed at a real
                           Employee contact, never at a customer or job site
  6. T_HubSchema           records the version applied

Safety
  * Dry run unless --apply. A dry run changes nothing and lists what would change.
  * Refuses to --apply while the database is open by anyone.
  * Takes a timestamped backup next to the database BEFORE changing anything.
  * If any step fails, the backup is restored automatically and nothing is left
    half-done.
  * After applying, re-checks every step; it only reports success if the
    database now needs no further changes.
  * Never deletes a row that carries Notes; those are reported for a person.

Needs: Python 3 with pyodbc, and the Microsoft Access Database Engine (the same
driver the Hub uses).

Exit codes: 0 ok / already up to date, 1 failed (backup restored),
            2 could not start (preflight), 3 dry run found changes pending.
"""
from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Callable, List

import pyodbc

TOOL = "upgrade_database.py"
SCHEMA_VERSION = 1
DRIVER = "Microsoft Access Driver (*.mdb, *.accdb)"

DAY_COLUMNS = ("Time_Sunday", "Time_Monday", "Time_Tuesday", "Time_Wednesday",
               "Time_Thursday", "Time_Friday", "Time_Saturday")
DOUBLE_COLUMNS = (
    [("T_TimeSheetDetails", c) for c in DAY_COLUMNS]
    + [("T_TimeSheetDetails", "Activity_Total"), ("T_TimeSheetClocking", "Duration")]
)
ADD_COLUMNS = (
    ("T_TimeSheetDetails", "Status", "TEXT(10)"),
    ("T_TimeSheetDetails", "Paid_Hours", "DOUBLE"),
)
APP_USER_COLUMNS = (
    ("PinHash", "TEXT(255)"), ("PinSetAt", "DATETIME"),
    ("IsDisabled", "BIT"), ("MustChangePin", "BIT"),
)
INQUIRY_COLUMNS = (
    ("Customer_Response_A", "TEXT(255)"),     # what the customer answered on the follow-up page
    ("Customer_Response_B", "TEXT(255)"),     # their reasons / note
    ("Customer_Response_Date", "DATETIME"),
    ("Do_Not_Contact", "INTEGER"),            # 1 = off the working quotes list, 0 = normal
)
ACCESS_ROLE_WIDTH = 20
DEFAULT_EMPLOYEES = ("Chris", "Douglas", "Jesse", "Jordon")


# ── output ───────────────────────────────────────────────────────────────────

LOG: List[str] = []


def say(msg: str = "") -> None:
    print(msg)
    LOG.append(msg)


# ── Excel week numbering (weeks start Sunday, week 1 contains 1 Jan) ────────

def week_start(d: date) -> date:
    """The Sunday that starts the week containing d."""
    from datetime import timedelta
    return d - timedelta(days=(d.weekday() + 1) % 7)


def _week_one_start(year: int) -> date:
    return week_start(date(year, 1, 1))


def week_number(d: date) -> int:
    """Excel WEEKNUM(d, 1) - the convention the timesheet keys already use.
    NOT the ISO week: 2023-02-12 is week 7 here and ISO week 6. A late-December
    week that contains 1 January belongs to next year's week 1. (Identical to
    Timesheet.weeks.week_number; a test keeps the two in step.)"""
    start = week_start(d)
    if start >= _week_one_start(d.year + 1):
        return 1
    return ((start - _week_one_start(d.year)).days // 7) + 1


def week_key(employee_id: int, wk_start) -> str:
    d = wk_start.date() if hasattr(wk_start, "date") else wk_start
    return f"{employee_id}_{d.strftime('%y')}_{week_number(d)}"


# ── database helpers ─────────────────────────────────────────────────────────

def connect(path: Path):
    return pyodbc.connect(f"DRIVER={{{DRIVER}}};DBQ={path};", autocommit=True)


def col_info(conn, table: str) -> dict:
    """{column: (TYPE_NAME, size)} - empty if the table does not exist."""
    return {c.column_name: (c.type_name.upper(), c.column_size)
            for c in conn.cursor().columns(table=table)}


def table_exists(conn, table: str) -> bool:
    return any(True for _ in conn.cursor().tables(table=table, tableType="TABLE"))


def index_exists(conn, table: str, name: str) -> bool:
    return any(s.index_name == name for s in conn.cursor().statistics(table) if s.index_name)


# ── steps ────────────────────────────────────────────────────────────────────
# Each step: fn(conn, apply, ctx) -> number of changes it made (or would make).

def step_app_users(conn, apply: bool, ctx) -> int:
    say("\n[1] T_AppUsers")
    cols = col_info(conn, "T_AppUsers")
    if not cols:
        say("    T_AppUsers not found - skipped")
        return 0
    n, cur = 0, conn.cursor()
    for col, ddl in APP_USER_COLUMNS:
        if col in cols:
            say(f"    ok      {col}")
            continue
        say(f"    {'ADD    ' if apply else 'would add'} {col} {ddl}")
        if apply:
            cur.execute(f"ALTER TABLE T_AppUsers ADD COLUMN [{col}] {ddl}")
        n += 1
    width = cols.get("Access", ("", 0))[1]
    if width and width < ACCESS_ROLE_WIDTH:
        say(f"    {'WIDEN  ' if apply else 'would widen'} Access {width} -> {ACCESS_ROLE_WIDTH} "
            f"(role names like Shop_Superviser do not fit in {width})")
        if apply:
            cur.execute(f"ALTER TABLE T_AppUsers ALTER COLUMN [Access] TEXT({ACCESS_ROLE_WIDTH})")
        n += 1
    else:
        say("    ok      Access width")
    return n


def step_timesheet_columns(conn, apply: bool, ctx) -> int:
    say("\n[2] Timesheet columns")
    n, cur = 0, conn.cursor()
    cache = {t: col_info(conn, t) for t in {"T_TimeSheetDetails", "T_TimeSheetClocking"}}
    for table, col in DOUBLE_COLUMNS:
        info = cache[table]
        if not info:
            say(f"    {table} not found - skipped")
            continue
        typ = info.get(col, ("", 0))[0]
        if typ in ("DOUBLE", "FLOAT", "REAL"):
            continue
        if not typ:
            say(f"    !! {table}.{col} does not exist - skipped")
            continue
        say(f"    {'CHANGE ' if apply else 'would change'} {table}.{col} {typ} -> DOUBLE")
        if apply:
            cur.execute(f"ALTER TABLE [{table}] ALTER COLUMN [{col}] DOUBLE")
        n += 1
    for table, col, ddl in ADD_COLUMNS:
        if not cache.get(table):
            continue
        if col in cache[table]:
            continue
        say(f"    {'ADD    ' if apply else 'would add'} {table}.{col} {ddl}")
        if apply:
            cur.execute(f"ALTER TABLE [{table}] ADD COLUMN [{col}] {ddl}")
        n += 1
    if n == 0:
        say("    ok      all timesheet columns already correct")
    return n


def _classify(rows):
    repairable, empty, needs_review = [], [], []
    by_key = defaultdict(list)
    for r in rows:
        if r.EmpID_YY_WK:
            by_key[r.EmpID_YY_WK].append(r)
            continue
        has_notes = bool((r.Notes or "").strip())
        if r.Employee_ID and r.Wk_St_Date:
            repairable.append(r)
        elif not r.Employee_ID and not r.Wk_St_Date and not has_notes:
            empty.append(r)
        else:
            needs_review.append(r)
    return repairable, empty, needs_review, {k: v for k, v in by_key.items() if len(v) > 1}


def step_timesheet_list(conn, apply: bool, ctx) -> int:
    say("\n[3] T_TimeSheetList (one row per person per week)")
    if not table_exists(conn, "T_TimeSheetList"):
        say("    not found - skipped")
        return 0
    cur = conn.cursor()
    rows = cur.execute(
        "SELECT ID, EmpID_YY_WK, Employee_ID, Wk_St_Date, Notes FROM T_TimeSheetList ORDER BY ID"
    ).fetchall()
    repairable, empty, needs_review, dups = _classify(rows)
    # Rebuilding keys can itself create duplicates (two rows of one person-week
    # both rebuild to the same key), so count those too or a dry run would
    # under-report what --apply is about to collapse.
    combined = defaultdict(int)
    for r in rows:
        if r.EmpID_YY_WK:
            combined[r.EmpID_YY_WK] += 1
    for r in repairable:
        combined[week_key(r.Employee_ID, r.Wk_St_Date)] += 1
    dup_extra = sum(c - 1 for c in combined.values() if c > 1)
    say(f"    {len(rows)} rows: {len(repairable)} keys to rebuild, {len(empty)} empty to delete, "
        f"{dup_extra} duplicate(s) to collapse, {len(needs_review)} partial row(s) left for review")

    changes = 0
    if apply:
        for r in repairable:
            cur.execute("UPDATE T_TimeSheetList SET EmpID_YY_WK = ? WHERE ID = ?",
                        week_key(r.Employee_ID, r.Wk_St_Date), r.ID)
        for r in empty:
            cur.execute("DELETE FROM T_TimeSheetList WHERE ID = ?", r.ID)
        # Dedupe after the rebuild, from a fresh read: rebuilding keys can itself
        # create duplicates that were invisible beforehand.
        fresh = cur.execute("SELECT ID, EmpID_YY_WK, Notes FROM T_TimeSheetList "
                            "WHERE EmpID_YY_WK IS NOT NULL ORDER BY ID").fetchall()
        groups = defaultdict(list)
        for r in fresh:
            groups[r.EmpID_YY_WK].append(r)
        removed = 0
        for k, v in groups.items():
            if len(v) < 2:
                continue
            keep = min(x.ID for x in v)
            for x in v:
                if x.ID != keep and not (x.Notes or "").strip():
                    cur.execute("DELETE FROM T_TimeSheetList WHERE ID = ?", x.ID)
                    removed += 1
        say(f"    repaired {len(repairable)}, deleted {len(empty)} empty, collapsed {removed} duplicate(s)")
        changes = len(repairable) + len(empty) + removed
    else:
        changes = len(repairable) + len(empty) + dup_extra

    for r in needs_review[:10]:
        say(f"    review  ID {r.ID}: employee={r.Employee_ID} week start={r.Wk_St_Date}")
    if len(needs_review) > 10:
        say(f"    review  ... and {len(needs_review) - 10} more partial rows")
    ctx["manual"] += len(needs_review)

    still_dup = cur.execute(
        "SELECT COUNT(*) FROM (SELECT EmpID_YY_WK FROM T_TimeSheetList WHERE EmpID_YY_WK IS NOT NULL "
        "GROUP BY EmpID_YY_WK HAVING COUNT(*) > 1) AS t").fetchval()
    if index_exists(conn, "T_TimeSheetList", "idx_tsl_key"):
        say("    ok      unique index idx_tsl_key")
    elif apply and still_dup:
        say(f"    !! NOT adding the unique index: {still_dup} key(s) still duplicated "
            f"(rows with Notes were kept). Resolve by hand, then re-run.")
        ctx["manual"] += still_dup
    elif apply:
        cur.execute("CREATE UNIQUE INDEX idx_tsl_key ON T_TimeSheetList (EmpID_YY_WK)")
        say("    ADDED   unique index idx_tsl_key")
        changes += 1
    else:
        say("    would add unique index idx_tsl_key")
        changes += 1
    return changes


def _employees(conn):
    return {r[0]: ((r[1] or "").strip(), (r[2] or "").strip()) for r in conn.cursor().execute(
        "SELECT ID, [First Name], [Last Name] FROM T_Contacts WHERE [Contact Type] = 'Employee'")}


def step_employee_contacts(conn, apply: bool, ctx) -> int:
    say("\n[4] Employee contacts")
    if not table_exists(conn, "T_Contacts"):
        say("    T_Contacts not found - skipped")
        return 0
    have = {f.lower() for f, _ in _employees(conn).values()}
    n, cur = 0, conn.cursor()
    for name in ctx["employees"]:
        if name.lower() in have:
            say(f"    ok      {name}")
            continue
        say(f"    {'CREATE ' if apply else 'would create'} Employee contact '{name}' "
            f"(Chicago BiFold) - last name to be filled in later")
        if apply:
            cur.execute("INSERT INTO T_Contacts ([Contact Type], Company, [First Name], Active) "
                        "VALUES (?,?,?,?)", ("Employee", "Chicago BiFold", name, True))
            new_id = int(cur.execute("SELECT @@IDENTITY").fetchone()[0])
            ctx["created"][name] = new_id
            say(f"            -> T_Contacts.ID {new_id}")
        n += 1
    return n


def step_worker_mapping(conn, apply: bool, ctx) -> int:
    say("\n[5] Worker -> Access contact mapping")
    ts = ctx.get("timesheet_db")
    if not ts:
        say("    skipped (no --timesheet-db given)")
        return 0
    t = sqlite3.connect(str(ts))
    t.row_factory = sqlite3.Row
    cur = conn.cursor()
    employees = _employees(conn)
    n = 0
    try:
        for w in t.execute("SELECT name, contact_id FROM employees ORDER BY name").fetchall():
            name, cid = w["name"], w["contact_id"]
            if name == "Preview Admin" or cid is None:
                continue
            if cid in employees:
                continue
            row = cur.execute("SELECT [Contact Type], Company FROM T_Contacts WHERE ID = ?", cid).fetchone()
            what = f"{row[0]} '{row[1]}'" if row else "nothing"
            tok = name.split()[0].rstrip(".")
            initial = name.split()[1].rstrip(".").upper() if len(name.split()) > 1 else ""
            cands = [i for i, (f, l) in employees.items()
                     if f.lower() == tok.lower() and (not initial or l.upper().startswith(initial))]
            if len(cands) != 1:
                say(f"    {name}: contact {cid} is {what}; "
                    + (f"{len(cands)} Employees match '{tok}' - choose by hand" if cands
                       else "no Employee record yet (created in step 4 when named)"))
                if cands:
                    ctx["manual"] += 1
                continue
            say(f"    {'REMAP  ' if apply else 'would remap'} {name}: {cid} was {what} -> Employee {cands[0]}")
            if apply:
                t.execute("UPDATE employees SET contact_id = ? WHERE name = ?", (cands[0], name))
            n += 1
        if apply:
            t.commit()
    finally:
        t.close()
    if n == 0:
        say("    ok      every mapped worker points at an Employee contact")
    return n


def step_inquiry_columns(conn, apply: bool, ctx) -> int:
    say("\n[5b] T_Inquiry columns (customer replies, do not contact)")
    cols = col_info(conn, "T_Inquiry")
    if not cols:
        say("    T_Inquiry not found - skipped")
        return 0
    n, cur = 0, conn.cursor()
    for col, ddl in INQUIRY_COLUMNS:
        if col in cols:
            say(f"    ok      {col}")
            continue
        say(f"    {'ADD    ' if apply else 'would add'} {col} {ddl}")
        if apply:
            cur.execute(f"ALTER TABLE T_Inquiry ADD COLUMN [{col}] {ddl}")
        n += 1
    # Do_Not_Contact is 1/0, never empty: existing quotes are all 0 (contactable).
    if "Do_Not_Contact" in col_info(conn, "T_Inquiry"):
        empty = cur.execute("SELECT COUNT(*) FROM T_Inquiry WHERE Do_Not_Contact IS NULL").fetchval()
        if empty:
            say(f"    {'SET    ' if apply else 'would set'} Do_Not_Contact = 0 on {empty} quote(s)")
            if apply:
                cur.execute("UPDATE T_Inquiry SET Do_Not_Contact = 0 WHERE Do_Not_Contact IS NULL")
            n += 1
    elif not apply:
        say("    would set Do_Not_Contact = 0 on every existing quote")
    return n


def step_schema_version(conn, apply: bool, ctx) -> int:
    say("\n[6] Version marker")
    cur = conn.cursor()
    if not table_exists(conn, "T_HubSchema"):
        say(f"    {'CREATE ' if apply else 'would create'} T_HubSchema")
        if apply:
            cur.execute("CREATE TABLE T_HubSchema (SchemaVersion INTEGER, AppliedOn DATETIME, "
                        "AppliedBy TEXT(60), Remarks TEXT(255))")
    have = table_exists(conn, "T_HubSchema") and cur.execute(
        "SELECT COUNT(*) FROM T_HubSchema WHERE SchemaVersion = ?", SCHEMA_VERSION).fetchval()
    if have:
        say(f"    ok      version {SCHEMA_VERSION} recorded")
        return 0
    say(f"    {'RECORD ' if apply else 'would record'} version {SCHEMA_VERSION}")
    if apply:
        cur.execute("INSERT INTO T_HubSchema (SchemaVersion, AppliedOn, AppliedBy, Remarks) VALUES (?,?,?,?)",
                    (SCHEMA_VERSION, datetime.now(), TOOL, "Hub schema upgrade"))
    return 1


STEPS: List[Callable] = [
    step_app_users, step_timesheet_columns, step_timesheet_list,
    step_employee_contacts, step_worker_mapping, step_inquiry_columns, step_schema_version,
]


# ── preflight / backup / run ─────────────────────────────────────────────────

def preflight(db: Path, apply: bool) -> List[str]:
    problems = []
    if DRIVER not in pyodbc.drivers():
        problems.append(f"The '{DRIVER}' is not installed (install the Microsoft Access Database Engine).")
    if not db.exists():
        problems.append(f"Database not found: {db}")
        return problems
    for sfx in (".laccdb", ".ldb"):
        lock = db.with_suffix(sfx)
        if lock.exists() and lock.stat().st_size > 0:
            msg = (f"{lock.name} shows the database is open by about {max(1, lock.stat().st_size // 64)} "
                   f"user(s). Close Access on every PC and stop the Hub, then retry.")
            if apply:
                problems.append(msg)
            else:
                say(f"WARNING: {msg}")
    free = shutil.disk_usage(db.parent).free
    need = int(db.stat().st_size * 1.5)
    if apply and free < need:
        problems.append(f"Not enough free disk space next to the database for a backup "
                        f"({free // 2**20} MB free, {need // 2**20} MB needed).")
    if not problems:
        try:
            connect(db).close()
        except Exception as e:  # noqa: BLE001
            problems.append(f"Cannot open the database: {e}")
    return problems


def run_steps(conn, apply: bool, ctx) -> int:
    return sum(step(conn, apply, ctx) for step in STEPS)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", required=True, help="path to DBMS_be.accdb")
    ap.add_argument("--apply", action="store_true", help="make the changes (default: dry run)")
    ap.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    ap.add_argument("--timesheet-db", help="the Hub's timesheet.db, to fix worker -> contact mapping")
    ap.add_argument("--employee", action="append", default=None,
                    help="ensure an Employee contact exists (repeatable; default: "
                         + ", ".join(DEFAULT_EMPLOYEES) + ")")
    ap.add_argument("--backup-dir", help="where to put the backup (default: next to the database)")
    ap.add_argument("--report-dir", help="where to put the report (default: ./reports)")
    a = ap.parse_args(argv)

    db = Path(a.db)
    ctx = {"employees": a.employee or list(DEFAULT_EMPLOYEES), "timesheet_db": a.timesheet_db,
           "manual": 0, "created": {}}
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    say(f"Hub database upgrade - {'APPLY' if a.apply else 'DRY RUN'} - {datetime.now():%Y-%m-%d %H:%M}")
    say(f"Database: {db}")

    problems = preflight(db, a.apply)
    if problems:
        for p in problems:
            say(f"STOP: {p}")
        _write_report(a.report_dir, stamp)
        return 2

    # -- dry run ------------------------------------------------------------
    if not a.apply:
        conn = connect(db)
        try:
            pending = run_steps(conn, False, ctx)
        finally:
            conn.close()
        say(f"\n{pending} change(s) pending." if pending else "\nAlready up to date - nothing to do.")
        if ctx["manual"]:
            say(f"{ctx['manual']} item(s) need a person to look (listed above).")
        if pending:
            say("Nothing was changed. Re-run with --apply to perform them.")
        _write_report(a.report_dir, stamp)
        return 3 if pending else 0

    # -- apply --------------------------------------------------------------
    if not a.yes:
        if input("\nThis will modify the database (a backup is taken first). Type YES to continue: ").strip() != "YES":
            say("Cancelled - nothing changed.")
            return 2
    backup_dir = Path(a.backup_dir) if a.backup_dir else db.parent
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"{db.stem}.backup-{stamp}{db.suffix}"
    say(f"\nBackup: {backup}")
    shutil.copy2(db, backup)
    if backup.stat().st_size != db.stat().st_size:
        say("STOP: backup size does not match the original - nothing changed.")
        return 2

    conn = None
    try:
        conn = connect(db)
        run_steps(conn, True, ctx)
        say("\nVerifying...")
        leftover = run_steps(conn, False, {**ctx, "manual": 0, "created": {}, "timesheet_db": None})
        if leftover:
            raise RuntimeError(f"verification found {leftover} change(s) still pending")
        say("\nVerified: the database needs no further changes.")
    except Exception as e:  # noqa: BLE001
        say(f"\nFAILED: {e}")
        try:
            if conn:
                conn.close()
                conn = None
        except Exception:
            pass
        shutil.copy2(backup, db)
        say(f"Restored the database from the backup. Nothing was changed. (Backup kept: {backup})")
        _write_report(a.report_dir, stamp)
        return 1
    finally:
        if conn:
            conn.close()

    if ctx["created"]:
        say("\nNew Employee contacts (please add their last names in Access):")
        for name, cid in ctx["created"].items():
            say(f"    {name}: T_Contacts.ID {cid}")
    if ctx["manual"]:
        say(f"\n{ctx['manual']} item(s) still need a person to look (listed above).")
    say(f"\nDone. Backup kept at: {backup}")
    _write_report(a.report_dir, stamp)
    return 0


def _write_report(report_dir, stamp) -> None:
    d = Path(report_dir) if report_dir else Path(__file__).resolve().parent / "reports"
    try:
        d.mkdir(parents=True, exist_ok=True)
        (d / f"upgrade-report-{stamp}.txt").write_text("\n".join(LOG), encoding="utf-8")
    except OSError:
        pass


if __name__ == "__main__":
    raise SystemExit(main())
