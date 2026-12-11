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
  6. Time off              T_Timeoff_logs (+ lookup tables) for approved / partial-day
                           absences with an approval status and date, Joining Date + Probation Days on T_Contacts, and the
                           PTO Tracker history imported once (built in)
  7. Contact documents     T_ContactDocAttachments (files attached to a contact)
     Invoice tables       T_Invoices, T_InvoiceLines, T_InvoicePayments, ship via / terms lists, invoice settings
  8. T_HubSchema           records the version applied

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
import time
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Callable, List

import pyodbc

TOOL = "upgrade_database.py"
SCHEMA_VERSION = 11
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
    ("Recipient_Email", "TEXT(255)"),         # a copy of a quote made for another recipient: who it goes to
    ("Duplicate_Of", "INTEGER"),              # ... and the Inquiry_ID of the quote it was copied from
)
# Time off. Mirrors the PTO Tracker sheet: # | Employee | Absent Type | PTO Type | Date | Hours | Notes.
# The two "type" columns are looked up by ID so a label is spelled in one place only.
TIMEOFF_LOG = "T_Timeoff_logs"
TIMEOFF_ABSENCE_TABLE = "T_Timeoff_AbsenceType"      # ID, AbsenceType
TIMEOFF_TYPE_TABLE = "T_Timeoff_Type"                # ID, TimeoffType
TIMEOFF_ABSENCE_TYPES = ("Approved", "Partial Day")
TIMEOFF_TYPES = ("PTO", "Sick", "Autho. Absence", "Unpaid")
# Approval: every time-off entry carries a status and, once decided, the date it was decided.
TIMEOFF_STATUS_TABLE = "T_Timeoff_ApprovalStatus"    # ID, ApprovalStatus
TIMEOFF_STATUSES = ("Pending", "Approved", "Declined", "Revoked")
TIMEOFF_STATUS_COLUMNS = (
    ("ApprovalStatus_ID", "INTEGER"),                # -> T_Timeoff_ApprovalStatus.ID
    ("ApprovalDate", "DATETIME"),                    # when it was approved / declined
    ("Approved_by", "TEXT(60)"),                     # who approved / declined it (the approver's name)
)
TIMEOFF_IMPORT_TAG = "Hub import (PTO Tracker)"      # CreatedBy on rows the upgrade imported
# Everything the Hub needs for PTO is kept in Access, so it can be checked and changed there:
#   T_Timeoff_logs      one row per day of time off; Request_ID groups the days of one request (status Pending
#                       until a manager decides)
#   T_Timeoff_Balances  per worker and year: the beginning balance (carried forward), hours worked before the
#                       timesheet takes over, the ending balance (filled at year end) and the confirmation date
#   T_Timeoff_Policy    the numbers behind the rules (hours per year of service, caps, sick leave, ...)
TIMEOFF_BALANCES = "T_Timeoff_Balances"
TIMEOFF_POLICY = "T_Timeoff_Policy"
TIMEOFF_LOG_EXTRA_COLUMNS = (("Request_ID", "INTEGER"),)           # groups the day rows of one request
CONTACT_SERVICE_COLUMNS = (("Previous Service Years", "DOUBLE"),)  # credit for earlier work with the company
# name, value, text, description. A blank value means "not set" (for the carry-forward limit: no limit).
TIMEOFF_POLICY_ROWS = (
    ("PTO_Hours_Per_Year_Of_Service", 10.0, None, "PTO hours earned per full year of service (a year of 2000 hours / 200)"),
    ("PTO_Cap_Hours", 120.0, None, "Most PTO hours a worker can earn in a year"),
    ("PTO_Accrual_Base_Hours", 2000.0, None, "Hours worked in a year that earn the full yearly PTO"),
    ("Sick_Hours_Per_Year", 16.0, None, "Sick leave hours per calendar year"),
    ("Sick_Wait_Days", 90.0, None, "Days of service before sick leave starts"),
    ("Carry_Forward_Cap_Hours", None, None, "Most PTO hours that roll into next year (blank = everything carries forward)"),
    ("Approver_Name", None, "", "Name written to Approved_by when a manager decides a request (blank = Hub manager)"),
)
# Email settings the client wants to see and change in Access. Created EMPTY on purpose: the Hub copies the rules and
# templates it is using today into them the first time it sees them, so nothing in use is replaced by defaults.
#   T_Email_AlertRules  who is emailed for each event (full copy and view-only copy), on/off, instant or digest
#   T_Email_Templates   the follow-up email templates (subject and wording)
EMAIL_RULES = "T_Email_AlertRules"
EMAIL_TEMPLATES = "T_Email_Templates"
EMAIL_MAILBOXES = "T_Email_Mailboxes"      # the sending mailboxes (never the passwords)
EMAIL_SETTINGS = "T_Email_Settings"        # mail-server settings: on/off, host, port, security, user, from, reply-to
# Quote follow-up reminders, same idea: created empty, the Hub copies what it is running today into them.
#   T_Followup_Schedules  one row per quote: who is reminded, how often, how many sent, next due, active/paused/stopped
#   T_Followup_Settings   the sending window, master switch, default copy address and subject format
EMAIL_SECRETS = "T_Email_Secrets"            # mailbox passwords, ENCRYPTED (unreadable outside the Hub PC)
HUB_SETTINGS = "T_Hub_Settings"              # the addresses used in email links and QR codes
EMAIL_OUTBOX = "T_Email_Outbox"                # every email queued / sent / failed / discarded
FOLLOWUP_SCHEDULES = "T_Followup_Schedules"
FOLLOWUP_SETTINGS = "T_Followup_Settings"
# Weekly sign-off of timesheets: who submitted which week, who approved or returned it, whether it is locked.
TIMESHEET_WEEKS = "T_Timesheet_Weeks"
# Timesheet access levels (the client's "Access Permission Level" workbook): created empty, the Hub loads the role defaults.
#   T_Timesheet_AccessRoles  per role and table: what it may do with its own records (Self) and other people's (Others)
#   T_Timesheet_AccessUsers  the changes an admin made for one worker
ACCESS_ROLES = "T_Timesheet_AccessRoles"
ACCESS_USERS = "T_Timesheet_AccessUsers"
#   T_Access_Roles    the role names (Employee, Supervisor, ...); T_Access_Modules  every module and what can be ticked on it. The Hub fills both,
#   so the tick marks in the two tables above can be read in Access with their names.
ACCESS_ROLE_NAMES = "T_Access_Roles"
ACCESS_MODULES = "T_Access_Modules"
# Documents attached to a contact (the file itself sits in the folder T_Directory names for "Contact Doc Attachements").
CONTACT_DOCS = "T_ContactDocAttachments"
FOLLOWUP_LOG = "T_Followup_SendLog"      # one row per reminder email queued / sent / failed
# Workers' employment dates live on the contact, next to the person.
CONTACT_EMPLOYMENT_COLUMNS = (
    ("Joining Date", "DATETIME"),
    ("Probation Days", "INTEGER"),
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


def _norm(s) -> str:
    return " ".join(str(s or "").replace(".", " ").split()).lower()


def resolve_contact(employees: dict, person: str, aliases: dict | None = None):
    """
    The Employee contact for a name as the PTO Tracker spells it ("Emanuel H Ivy").

    1. first + last name match exactly (the middle initial is ignored);
    2. else the one Employee contact with NO last name yet whose first name is the start of
       the tracker's ("Chris" for "Christopher Lentowski").
    3. `aliases` ({login first name: tracker full name}, the Hub's own list) names a contact
       whose first name is the login and who has no last name yet ("Jordon" is "Jordan Ferrel").
    Anything else is not guessed: it returns None and the caller reports it.
    """
    parts = _norm(person).split()
    if not parts:
        return None
    for login, tracker in (aliases or {}).items():
        if _norm(tracker) == _norm(person):
            hits = [i for i, (f, l) in employees.items() if _norm(f) == _norm(login) and not _norm(l)]
            if len(hits) == 1:
                return hits[0]
    first, last = parts[0], (parts[-1] if len(parts) > 1 else "")
    exact = [i for i, (f, l) in employees.items() if _norm(f) == first and _norm(l) == last]
    if len(exact) == 1:
        return exact[0]
    if exact:
        return None
    loose = [i for i, (f, l) in employees.items()
             if not _norm(l) and len(_norm(f)) >= 3 and first.startswith(_norm(f))]
    return loose[0] if len(loose) == 1 else None


def _lookup_ids(conn, table: str, column: str) -> dict:
    return {_norm(r[1]): r[0] for r in conn.cursor().execute(f"SELECT ID, [{column}] FROM [{table}]")}


def _fk_names(conn, table: str) -> set:
    """
    Names of the foreign keys on `table`.

    The Access ODBC driver cannot list relationships (SQLForeignKeys returns nothing and
    MSysRelationships is not readable), but each foreign key leaves an index of the same
    name on the table, and indexes are readable. That keeps a dry run strictly read-only.
    """
    return {s.index_name for s in conn.cursor().statistics(table) if s.index_name}


def step_contact_employment_columns(conn, apply: bool, ctx) -> int:
    say("\n[6a] T_Contacts: Joining Date and Probation Days (for workers)")
    cols = col_info(conn, "T_Contacts")
    if not cols:
        say("    T_Contacts not found - skipped")
        return 0
    n, cur = 0, conn.cursor()
    for col, ddl in CONTACT_EMPLOYMENT_COLUMNS:
        if col in cols:
            say(f"    ok      {col}")
            continue
        say(f"    {'ADD    ' if apply else 'would add'} {col} {ddl}")
        if apply:
            cur.execute(f"ALTER TABLE T_Contacts ADD COLUMN [{col}] {ddl}")
        n += 1
    return n


def step_timeoff_tables(conn, apply: bool, ctx) -> int:
    say(f"\n[6b] {TIMEOFF_LOG} (time-off log) and its lookup tables")
    if not table_exists(conn, "T_Contacts"):
        say("    T_Contacts not found - skipped")
        return 0
    n, cur = 0, conn.cursor()

    for table, col, values, label in (
        (TIMEOFF_ABSENCE_TABLE, "AbsenceType", TIMEOFF_ABSENCE_TYPES, "Absent Type"),
        (TIMEOFF_TYPE_TABLE, "TimeoffType", TIMEOFF_TYPES, "PTO Type"),
        (TIMEOFF_STATUS_TABLE, "ApprovalStatus", TIMEOFF_STATUSES, "Approved status"),
    ):
        if not table_exists(conn, table):
            say(f"    {'CREATE ' if apply else 'would create'} {table}  ({label}: {', '.join(values)})")
            if apply:
                cur.execute(f"CREATE TABLE [{table}] (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, "
                            f"[{col}] TEXT(40) NOT NULL)")
                cur.execute(f"CREATE UNIQUE INDEX idx_{table}_name ON [{table}] ([{col}])")
            n += 1
            have = {}
        else:
            say(f"    ok      {table}")
            have = _lookup_ids(conn, table, col)
        for v in values:
            if _norm(v) in have:
                continue
            say(f"    {'ADD    ' if apply else 'would add'} {table}: {v}")
            if apply:
                if table == TIMEOFF_STATUS_TABLE:
                    # fixed IDs, so 1 = Pending, 2 = Approved, 3 = Declined, 4 = Revoked whatever the insert order
                    want_id = values.index(v) + 1
                    if cur.execute(f"SELECT COUNT(*) FROM [{table}] WHERE ID = ?", want_id).fetchval():
                        say(f"    !! {table}: ID {want_id} is already used by another status; add '{v}' by hand with ID {want_id}")
                        ctx["manual"] += 1
                        continue
                    cur.execute(f"INSERT INTO [{table}] (ID, [{col}]) VALUES (?, ?)", (want_id, v))
                else:
                    cur.execute(f"INSERT INTO [{table}] ([{col}]) VALUES (?)", (v,))
            n += 1

    if not table_exists(conn, TIMEOFF_LOG):
        say(f"    {'CREATE ' if apply else 'would create'} {TIMEOFF_LOG}  "
            f"(ID, Employee_ID -> T_Contacts.ID, AbsenceType_ID, TimeoffType_ID, ApprovalStatus_ID, "
            f"ApprovalDate, Approved_by, Timeoff_Date, Hours, Notes)")
        if apply:
            cur.execute(
                f"CREATE TABLE [{TIMEOFF_LOG}] ("
                "ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, "
                "Employee_ID INTEGER NOT NULL, "
                "AbsenceType_ID INTEGER, "
                "TimeoffType_ID INTEGER, "
                "ApprovalStatus_ID INTEGER, "
                "ApprovalDate DATETIME, "
                "Approved_by TEXT(60), "
                "Timeoff_Date DATETIME NOT NULL, "
                "[Hours] DOUBLE, "
                "Notes TEXT(255), "
                "DateCreated DATETIME, DateModified DATETIME, "
                "CreatedBy TEXT(60), ModifiedBy TEXT(60))")
        n += 1
    else:
        say(f"    ok      {TIMEOFF_LOG}")
        # a table made by an earlier version of this tool: add the approval columns
        existing = col_info(conn, TIMEOFF_LOG)
        for col, ddl in TIMEOFF_STATUS_COLUMNS:
            if col in existing:
                continue
            say(f"    {'ADD    ' if apply else 'would add'} {TIMEOFF_LOG}.{col} {ddl}")
            if apply:
                cur.execute(f"ALTER TABLE [{TIMEOFF_LOG}] ADD COLUMN [{col}] {ddl}")
            n += 1

    # Relationships: a log row must belong to a real contact and use a listed type, and a
    # contact that has time off logged cannot be deleted from under it.
    if table_exists(conn, TIMEOFF_LOG):
        have_fk = _fk_names(conn, TIMEOFF_LOG)
        for fk, column, ref_table in (
            ("fk_timeoff_employee", "Employee_ID", "T_Contacts"),
            ("fk_timeoff_absence", "AbsenceType_ID", TIMEOFF_ABSENCE_TABLE),
            ("fk_timeoff_type", "TimeoffType_ID", TIMEOFF_TYPE_TABLE),
            ("fk_timeoff_status", "ApprovalStatus_ID", TIMEOFF_STATUS_TABLE),
        ):
            if fk in have_fk:
                continue
            say(f"    {'LINK   ' if apply else 'would link'} {TIMEOFF_LOG}.{column} -> {ref_table}.ID")
            if apply:
                cur.execute(f"ALTER TABLE [{TIMEOFF_LOG}] ADD CONSTRAINT {fk} FOREIGN KEY ({column}) "
                            f"REFERENCES [{ref_table}] (ID)")
            n += 1
    return n


_SEED_KIND = {"": None, "pto": "PTO", "p.t.o.": "PTO", "sick": "Sick", "unpaid": "Unpaid",
              "autho. absence": "Autho. Absence", "auth. t.o.": "Autho. Absence",
              "authorized absence": "Autho. Absence"}


def step_timeoff_history(conn, apply: bool, ctx) -> int:
    say("\n[6c] Time-off history from the PTO Tracker")
    seed = ctx.get("timeoff_seed")
    if not seed:
        say("    skipped (history not requested)")
        return 0
    if not (table_exists(conn, TIMEOFF_LOG) and "Joining Date" in col_info(conn, "T_Contacts")):
        say("    pending: the table and columns above are created first")
        return 0 if apply else 1
    aliases = seed.get("aliases") or {}
    employees = _employees(conn)
    cur = conn.cursor()
    n = 0

    # joining dates: only where the contact has none yet, never overwritten
    for s in seed.get("staff", []):
        cid = resolve_contact(employees, s["name"], aliases)
        if cid is None:
            say(f"    !! {s['name']}: no single Employee contact matches - set the Joining Date by hand")
            ctx["manual"] += 1
            continue
        current = cur.execute("SELECT [Joining Date] FROM T_Contacts WHERE ID = ?", cid).fetchone()[0]
        hire = datetime.strptime(s["hire_date"], "%Y-%m-%d") if s.get("hire_date") else None
        if hire and current is None:
            say(f"    {'SET    ' if apply else 'would set'} Joining Date {hire:%Y-%m-%d} on contact {cid} "
                f"({s['name']})")
            if apply:
                cur.execute("UPDATE T_Contacts SET [Joining Date] = ? WHERE ID = ?", (hire, cid))
            n += 1

    # the log itself: imported once, into an empty table
    if cur.execute(f"SELECT COUNT(*) FROM [{TIMEOFF_LOG}]").fetchval():
        say(f"    ok      {TIMEOFF_LOG} already has rows (history not re-imported)")
        return n
    abs_ids = _lookup_ids(conn, TIMEOFF_ABSENCE_TABLE, "AbsenceType")
    type_ids = _lookup_ids(conn, TIMEOFF_TYPE_TABLE, "TimeoffType")
    rows, skipped, blank_type, cache = [], defaultdict(int), 0, {}
    for a in seed.get("absences", []):
        who = a["name"]
        if who not in cache:
            cache[who] = resolve_contact(employees, who, aliases)
        cid = cache[who]
        if cid is None:
            skipped[who] += 1
            continue
        kind = _SEED_KIND.get((a.get("kind") or "").strip().lower())
        if kind is None:
            blank_type += 1
        a_id = abs_ids.get(_norm(a.get("approval")))
        if a_id is None and a.get("approval"):
            skipped[f"{who} (unknown absent type {a.get('approval')!r})"] += 1
            continue
        rows.append((cid, a_id, type_ids.get(_norm(kind)) if kind else None,
                     datetime.strptime(str(a["date"])[:10], "%Y-%m-%d"), float(a.get("hours") or 0),
                     (a.get("notes") or "")[:255]))
    if not rows and not skipped:
        say("    nothing to import")
        return n
    say(f"    {'IMPORT ' if apply else 'would import'} {len(rows)} time-off row(s) into {TIMEOFF_LOG}")
    for who, k in skipped.items():
        say(f"    !! {k} row(s) for {who}: no single Employee contact matches - NOT imported")
        ctx["manual"] += 1
    if blank_type:
        say(f"    note    {blank_type} row(s) have no PTO Type in the tracker; imported with the type left empty")
    if apply:
        now = datetime.now()
        for cid, a_id, t_id, day, hours, notes in rows:
            cur.execute(f"INSERT INTO [{TIMEOFF_LOG}] (Employee_ID, AbsenceType_ID, TimeoffType_ID, Timeoff_Date, "
                        "[Hours], Notes, DateCreated, CreatedBy) VALUES (?,?,?,?,?,?,?,?)",
                        (cid, a_id, t_id, day, hours, notes, now, TIMEOFF_IMPORT_TAG))
    return n + len(rows)


def step_timeoff_balances(conn, apply: bool, ctx) -> int:
    say("\n[6e] PTO balances and policy (kept in Access, read by the Hub)")
    if not (table_exists(conn, TIMEOFF_LOG) and table_exists(conn, "T_Contacts")):
        say("    pending: the time-off table is created first")
        return 0 if apply else 1
    n, cur = 0, conn.cursor()

    for col, ddl in TIMEOFF_LOG_EXTRA_COLUMNS:
        if col not in col_info(conn, TIMEOFF_LOG):
            say(f"    {'ADD    ' if apply else 'would add'} {TIMEOFF_LOG}.{col} {ddl}")
            if apply:
                cur.execute(f"ALTER TABLE [{TIMEOFF_LOG}] ADD COLUMN [{col}] {ddl}")
            n += 1
    for col, ddl in CONTACT_SERVICE_COLUMNS:
        if col not in col_info(conn, "T_Contacts"):
            say(f"    {'ADD    ' if apply else 'would add'} T_Contacts.[{col}] {ddl}")
            if apply:
                cur.execute(f"ALTER TABLE T_Contacts ADD COLUMN [{col}] {ddl}")
            n += 1

    if not table_exists(conn, TIMEOFF_BALANCES):
        say(f"    {'CREATE ' if apply else 'would create'} {TIMEOFF_BALANCES}  (Employee_ID, BalanceYear, "
            "Beginning_Balance, Hours_Worked_Before, Counted_From, Ending_Balance, Confirmed_Date)")
        if apply:
            cur.execute(
                f"CREATE TABLE [{TIMEOFF_BALANCES}] ("
                "ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, "
                "Employee_ID INTEGER NOT NULL, BalanceYear INTEGER NOT NULL, "
                "Beginning_Balance DOUBLE, Hours_Worked_Before DOUBLE, Counted_From DATETIME, "
                "Ending_Balance DOUBLE, Confirmed_Date DATETIME, "
                "DateCreated DATETIME, DateModified DATETIME, CreatedBy TEXT(60), ModifiedBy TEXT(60))")
            cur.execute(f"CREATE UNIQUE INDEX idx_{TIMEOFF_BALANCES}_emp_year ON [{TIMEOFF_BALANCES}] (Employee_ID, BalanceYear)")
            cur.execute(f"ALTER TABLE [{TIMEOFF_BALANCES}] ADD CONSTRAINT fk_balance_employee "
                        f"FOREIGN KEY (Employee_ID) REFERENCES T_Contacts (ID)")
        n += 1
    else:
        say(f"    ok      {TIMEOFF_BALANCES}")
        # a table made by an earlier run or by hand may lack the index or the link: each is checked on every run
        idx = f"idx_{TIMEOFF_BALANCES}_emp_year"
        if idx not in {r.index_name for r in cur.statistics(TIMEOFF_BALANCES) if r.index_name}:
            dup = cur.execute(f"SELECT COUNT(*) FROM (SELECT Employee_ID FROM [{TIMEOFF_BALANCES}] GROUP BY Employee_ID, BalanceYear "
                              "HAVING COUNT(*) > 1)").fetchone()[0]
            if dup:
                say(f"    !! {TIMEOFF_BALANCES} has {dup} worker/year pair(s) twice: fix them in Access, then run this again (index not added)")
            else:
                say(f"    {'INDEX  ' if apply else 'would index'} {idx} (one row per worker and year)")
                if apply:
                    cur.execute(f"CREATE UNIQUE INDEX {idx} ON [{TIMEOFF_BALANCES}] (Employee_ID, BalanceYear)")
                n += 1
        if "fk_balance_employee" not in _fk_names(conn, TIMEOFF_BALANCES):
            say(f"    {'LINK   ' if apply else 'would link'} {TIMEOFF_BALANCES}.Employee_ID -> T_Contacts.ID")
            if apply:
                cur.execute(f"ALTER TABLE [{TIMEOFF_BALANCES}] ADD CONSTRAINT fk_balance_employee "
                            f"FOREIGN KEY (Employee_ID) REFERENCES T_Contacts (ID)")
            n += 1

    if not table_exists(conn, TIMEOFF_POLICY):
        say(f"    {'CREATE ' if apply else 'would create'} {TIMEOFF_POLICY}  (PolicyName, PolicyValue, PolicyText, Description)")
        if apply:
            cur.execute(f"CREATE TABLE [{TIMEOFF_POLICY}] (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, "
                        "PolicyName TEXT(60) NOT NULL, PolicyValue DOUBLE, PolicyText TEXT(100), Description TEXT(255))")
            cur.execute(f"CREATE UNIQUE INDEX idx_{TIMEOFF_POLICY}_name ON [{TIMEOFF_POLICY}] (PolicyName)")
        n += 1
        have = set()
    else:
        say(f"    ok      {TIMEOFF_POLICY}")
        have = {str(r[0]).lower() for r in cur.execute(f"SELECT PolicyName FROM [{TIMEOFF_POLICY}]").fetchall()}
    for name, value, text, desc in TIMEOFF_POLICY_ROWS:
        if name.lower() in have:
            continue
        say(f"    {'ADD    ' if apply else 'would add'} {TIMEOFF_POLICY}: {name} = {value if value is not None else (text if text is not None else '(not set)')}")
        if apply and table_exists(conn, TIMEOFF_POLICY):
            cur.execute(f"INSERT INTO [{TIMEOFF_POLICY}] (PolicyName, PolicyValue, PolicyText, Description) VALUES (?,?,?,?)",
                        (name, value, text, desc))
        n += 1

    # The tracker's starting figures, once: carried-forward hours, hours worked so far, prior service
    seed = ctx.get("timeoff_seed")
    if seed and table_exists(conn, TIMEOFF_BALANCES) and "Joining Date" in col_info(conn, "T_Contacts"):
        aliases = seed.get("aliases") or {}
        employees = _employees(conn)
        year = int(str(seed.get("as_of") or "")[:4] or datetime.now().year)
        counted = datetime.strptime(seed["as_of"], "%Y-%m-%d") if seed.get("as_of") else None
        for s in seed.get("staff", []):
            cid = resolve_contact(employees, s["name"], aliases)
            if cid is None:
                say(f"    !! {s['name']}: no single Employee contact matches - set the balance row by hand")
                ctx["manual"] += 1
                continue
            have_row = cur.execute(f"SELECT COUNT(*) FROM [{TIMEOFF_BALANCES}] WHERE Employee_ID = ? AND BalanceYear = ?",
                                   (cid, year)).fetchval()
            if not have_row:
                say(f"    {'ADD    ' if apply else 'would add'} {TIMEOFF_BALANCES}: {s['name']} {year}  carried forward "
                    f"{s.get('carry_over', 0):g} h, worked before {counted:%Y-%m-%d} {s.get('hours_worked', 0):g} h")
                if apply:
                    now = datetime.now()
                    cur.execute(f"INSERT INTO [{TIMEOFF_BALANCES}] (Employee_ID, BalanceYear, Beginning_Balance, "
                                "Hours_Worked_Before, Counted_From, DateCreated, CreatedBy) VALUES (?,?,?,?,?,?,?)",
                                (cid, year, float(s.get("carry_over") or 0), float(s.get("hours_worked") or 0), counted,
                                 now, TIMEOFF_IMPORT_TAG))
                n += 1
            prior = float(s.get("prior_years") or 0)
            if prior and "Previous Service Years" in col_info(conn, "T_Contacts"):
                cur_prior = cur.execute("SELECT [Previous Service Years] FROM T_Contacts WHERE ID = ?", cid).fetchone()[0]
                if cur_prior is None:
                    say(f"    {'SET    ' if apply else 'would set'} Previous Service Years {prior:g} on contact {cid} ({s['name']})")
                    if apply:
                        cur.execute("UPDATE T_Contacts SET [Previous Service Years] = ? WHERE ID = ?", (prior, cid))
                    n += 1
    return n


def step_timeoff_status(conn, apply: bool, ctx) -> int:
    say("\n[6d] Time-off approval status")
    if not table_exists(conn, TIMEOFF_LOG):
        say("    pending: the time-off table is created first")
        return 0 if apply else 1
    cur = conn.cursor()
    have_cols = col_info(conn, TIMEOFF_LOG)
    if "ApprovalStatus_ID" not in have_cols or not table_exists(conn, TIMEOFF_STATUS_TABLE):
        say("    pending: the approval columns / lookup are created first")
        return 0 if apply else 1
    approved = _lookup_ids(conn, TIMEOFF_STATUS_TABLE, "ApprovalStatus").get("approved")
    if approved is None:
        say("    pending: the 'Approved' status is added first")
        return 0 if apply else 1

    # History the upgrade imported from the PTO Tracker was already taken: it is Approved. The
    # tracker did not record WHEN each was approved, so ApprovalDate stays empty rather than
    # being made up. Rows entered by anyone else are never touched.
    ours = cur.execute(f"SELECT COUNT(*) FROM [{TIMEOFF_LOG}] WHERE ApprovalStatus_ID IS NULL AND CreatedBy = ?",
                       TIMEOFF_IMPORT_TAG).fetchval()
    others = cur.execute(f"SELECT COUNT(*) FROM [{TIMEOFF_LOG}] WHERE ApprovalStatus_ID IS NULL "
                         f"AND (CreatedBy IS NULL OR CreatedBy <> ?)", TIMEOFF_IMPORT_TAG).fetchval()
    n = 0
    if ours:
        say(f"    {'SET    ' if apply else 'would set'} status Approved on {ours} imported tracker row(s) "
            f"(approval date not recorded in the tracker: left empty)")
        if apply:
            cur.execute(f"UPDATE [{TIMEOFF_LOG}] SET ApprovalStatus_ID = ? WHERE ApprovalStatus_ID IS NULL "
                        f"AND CreatedBy = ?", (approved, TIMEOFF_IMPORT_TAG))
        n += ours
    else:
        say("    ok      every imported row has a status")
    if others:
        say(f"    !! {others} row(s) entered by hand have no status - set them in Access")
        ctx["manual"] += 1
    return n


def step_email_settings(conn, apply: bool, ctx) -> int:
    say("\n[6f] Email alert rules and templates (kept in Access, read by the Hub)")
    n, cur = 0, conn.cursor()
    if not table_exists(conn, EMAIL_RULES):
        say(f"    {'CREATE ' if apply else 'would create'} {EMAIL_RULES}  (EventName, Enabled, Recipients, ViewOnlyRecipients, SendMode, Description)")
        if apply:
            cur.execute(f"CREATE TABLE [{EMAIL_RULES}] (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, "
                        "EventName TEXT(60) NOT NULL, Enabled YESNO, Recipients MEMO, ViewOnlyRecipients MEMO, "
                        "SendMode TEXT(20), Description TEXT(255), "
                        "DateCreated DATETIME, DateModified DATETIME, CreatedBy TEXT(60), ModifiedBy TEXT(60))")
            cur.execute(f"CREATE UNIQUE INDEX idx_{EMAIL_RULES}_event ON [{EMAIL_RULES}] (EventName)")
        n += 1
    else:
        say(f"    ok      {EMAIL_RULES}")
    if not table_exists(conn, EMAIL_TEMPLATES):
        say(f"    {'CREATE ' if apply else 'would create'} {EMAIL_TEMPLATES}  (TemplateKind, TemplateName, Subject, BodyText, BodyHtml, IsDefault)")
        if apply:
            cur.execute(f"CREATE TABLE [{EMAIL_TEMPLATES}] (ID INTEGER CONSTRAINT PrimaryKey PRIMARY KEY, "
                        "TemplateKind TEXT(40), TemplateName TEXT(120), Subject TEXT(255), BodyText MEMO, BodyHtml MEMO, "
                        "IsDefault YESNO, DateCreated DATETIME, DateModified DATETIME, CreatedBy TEXT(60), ModifiedBy TEXT(60))")
        n += 1
    else:
        say(f"    ok      {EMAIL_TEMPLATES}")
    if not table_exists(conn, EMAIL_MAILBOXES):
        say(f"    {'CREATE ' if apply else 'would create'} {EMAIL_MAILBOXES}  (Label, FromAddress, SmtpHost, SmtpPort, SmtpUsername, DailyCap, IsDefault, Enabled, ...)")
        if apply:
            cur.execute(f"CREATE TABLE [{EMAIL_MAILBOXES}] (ID INTEGER CONSTRAINT PrimaryKey PRIMARY KEY, "
                        "Label TEXT(120), DisplayName TEXT(120), FromAddress TEXT(255), ReplyTo TEXT(255), SmtpHost TEXT(255), "
                        "SmtpPort INTEGER, SmtpSecurity TEXT(20), SmtpUsername TEXT(255), DailyCap INTEGER, IsDefault YESNO, "
                        "Enabled YESNO, PasswordSet YESNO, DateCreated DATETIME, DateModified DATETIME, CreatedBy TEXT(60), ModifiedBy TEXT(60))")
        n += 1
    else:
        say(f"    ok      {EMAIL_MAILBOXES}")
    if not table_exists(conn, EMAIL_SETTINGS):
        say(f"    {'CREATE ' if apply else 'would create'} {EMAIL_SETTINGS}  (SettingName, SettingValue)")
        if apply:
            cur.execute(f"CREATE TABLE [{EMAIL_SETTINGS}] (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, "
                        "SettingName TEXT(60) NOT NULL, SettingValue TEXT(255), DateCreated DATETIME, DateModified DATETIME, "
                        "CreatedBy TEXT(60), ModifiedBy TEXT(60))")
            cur.execute(f"CREATE UNIQUE INDEX idx_{EMAIL_SETTINGS}_name ON [{EMAIL_SETTINGS}] (SettingName)")
        n += 1
    else:
        say(f"    ok      {EMAIL_SETTINGS}")
    if not table_exists(conn, HUB_SETTINGS):
        say(f"    {'CREATE ' if apply else 'would create'} {HUB_SETTINGS}  (SettingName, SettingValue)")
        if apply:
            cur.execute(f"CREATE TABLE [{HUB_SETTINGS}] (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, "
                        "SettingName TEXT(60) NOT NULL, SettingValue TEXT(255), DateCreated DATETIME, DateModified DATETIME, "
                        "CreatedBy TEXT(60), ModifiedBy TEXT(60))")
            cur.execute(f"CREATE UNIQUE INDEX idx_{HUB_SETTINGS}_name ON [{HUB_SETTINGS}] (SettingName)")
        n += 1
    else:
        say(f"    ok      {HUB_SETTINGS}")
    if not table_exists(conn, EMAIL_OUTBOX):
        say(f"    {'CREATE ' if apply else 'would create'} {EMAIL_OUTBOX}  (ToRecipients, Subject, Status, Attempts, SentAt, LastError, ...)")
        if apply:
            cur.execute(f"CREATE TABLE [{EMAIL_OUTBOX}] (ID INTEGER CONSTRAINT PrimaryKey PRIMARY KEY, EventName TEXT(60), "
                        "ToRecipients MEMO, Subject MEMO, BodyText MEMO, BodyHtml MEMO, DedupeKey MEMO, Status TEXT(20), "
                        "Attempts INTEGER, NextAttemptAt DATETIME, LastError MEMO, DateCreated DATETIME, SentAt DATETIME, "
                        "SenderProfile_ID INTEGER, FromAddress TEXT(255), ReplyTo TEXT(255), CcRecipients MEMO, DateModified DATETIME)")
            cur.execute(f"CREATE INDEX idx_{EMAIL_OUTBOX}_status ON [{EMAIL_OUTBOX}] (Status)")
        n += 1
    else:
        say(f"    ok      {EMAIL_OUTBOX}")
    if not table_exists(conn, EMAIL_SECRETS):
        say(f"    {'CREATE ' if apply else 'would create'} {EMAIL_SECRETS}  (SecretKey, SecretValue = encrypted)")
        if apply:
            cur.execute(f"CREATE TABLE [{EMAIL_SECRETS}] (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, "
                        "SecretKey TEXT(100) NOT NULL, SecretValue MEMO, DateCreated DATETIME, DateModified DATETIME, "
                        "CreatedBy TEXT(60), ModifiedBy TEXT(60))")
            cur.execute(f"CREATE UNIQUE INDEX idx_{EMAIL_SECRETS}_key ON [{EMAIL_SECRETS}] (SecretKey)")
        n += 1
    else:
        say(f"    ok      {EMAIL_SECRETS}")
    return n


def step_followup_schedules(conn, apply: bool, ctx) -> int:
    say("\n[6g] Quote follow-up schedules and settings (kept in Access, read by the Hub)")
    n, cur = 0, conn.cursor()
    if not table_exists(conn, FOLLOWUP_SCHEDULES):
        say(f"    {'CREATE ' if apply else 'would create'} {FOLLOWUP_SCHEDULES}  (Inquiry_ID, Recipient_Email, Frequency, Max_Count, Sent_Count, Next_Due, Status, ...)")
        if apply:
            cur.execute(f"CREATE TABLE [{FOLLOWUP_SCHEDULES}] (ID INTEGER CONSTRAINT PrimaryKey PRIMARY KEY, "
                        "Inquiry_ID INTEGER NOT NULL, Inquiry_Number TEXT(40), Customer_ID INTEGER, Customer_Name TEXT(255), "
                        "Recipient_Email TEXT(255), Frequency TEXT(20), Sender_Profile_ID INTEGER, Template_ID INTEGER, "
                        "Max_Count INTEGER, Sent_Count INTEGER, First_Due DATETIME, Next_Due DATETIME, Last_Sent_At DATETIME, "
                        "Status TEXT(20), Stop_Reason TEXT(255), Created_By TEXT(60), "
                        "DateCreated DATETIME, DateModified DATETIME, ModifiedBy TEXT(60))")
            cur.execute(f"CREATE UNIQUE INDEX idx_{FOLLOWUP_SCHEDULES}_inquiry ON [{FOLLOWUP_SCHEDULES}] (Inquiry_ID)")
        n += 1
    else:
        say(f"    ok      {FOLLOWUP_SCHEDULES}")
    if not table_exists(conn, FOLLOWUP_SETTINGS):
        say(f"    {'CREATE ' if apply else 'would create'} {FOLLOWUP_SETTINGS}  (SettingName, SettingValue)")
        if apply:
            cur.execute(f"CREATE TABLE [{FOLLOWUP_SETTINGS}] (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, "
                        "SettingName TEXT(60) NOT NULL, SettingValue TEXT(255), DateCreated DATETIME, DateModified DATETIME, "
                        "CreatedBy TEXT(60), ModifiedBy TEXT(60))")
            cur.execute(f"CREATE UNIQUE INDEX idx_{FOLLOWUP_SETTINGS}_name ON [{FOLLOWUP_SETTINGS}] (SettingName)")
        n += 1
    else:
        say(f"    ok      {FOLLOWUP_SETTINGS}")
    if not table_exists(conn, FOLLOWUP_LOG):
        say(f"    {'CREATE ' if apply else 'would create'} {FOLLOWUP_LOG}  (Inquiry_ID, Recipient_Email, Dispatched_At, Status, Error, ...)")
        if apply:
            cur.execute(f"CREATE TABLE [{FOLLOWUP_LOG}] (ID INTEGER CONSTRAINT PrimaryKey PRIMARY KEY, "
                        "Series_ID INTEGER, Inquiry_ID INTEGER, Inquiry_Number TEXT(40), Recipient_Email TEXT(255), "
                        "Sender_Profile_ID INTEGER, Outbox_ID INTEGER, Due_At DATETIME, Dispatched_At DATETIME, "
                        "Status TEXT(20), Error MEMO, Notes MEMO)")
            cur.execute(f"CREATE INDEX idx_{FOLLOWUP_LOG}_inquiry ON [{FOLLOWUP_LOG}] (Inquiry_ID)")
        n += 1
    else:
        say(f"    ok      {FOLLOWUP_LOG}")
    return n


def step_timesheet_weeks(conn, apply: bool, ctx) -> int:
    say("\n[6h] Weekly timesheet sign-off (kept in Access, read by the Hub)")
    n, cur = 0, conn.cursor()
    if not table_exists(conn, TIMESHEET_WEEKS):
        say(f"    {'CREATE ' if apply else 'would create'} {TIMESHEET_WEEKS}  (EmployeeName, WeekStart, Status, Unlocked, SubmittedAt, DecidedBy, ...)")
        if apply:
            cur.execute(f"CREATE TABLE [{TIMESHEET_WEEKS}] (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, "
                        "EmployeeName TEXT(100) NOT NULL, Employee_ID INTEGER, WeekStart DATETIME NOT NULL, Status TEXT(12), "
                        "Unlocked YESNO, SubmittedAt DATETIME, SubmittedBy TEXT(60), DecidedAt DATETIME, DecidedBy TEXT(60), "
                        "WeekNote TEXT(255), TotalHours DOUBLE, DateCreated DATETIME, DateModified DATETIME, CreatedBy TEXT(60), ModifiedBy TEXT(60))")
            cur.execute(f"CREATE UNIQUE INDEX idx_{TIMESHEET_WEEKS}_week ON [{TIMESHEET_WEEKS}] (EmployeeName, WeekStart)")
        n += 1
    else:
        say(f"    ok      {TIMESHEET_WEEKS}")
    return n


def step_timesheet_access(conn, apply: bool, ctx) -> int:
    say("\n[6i] Timesheet access levels (kept in Access, read by the Hub)")
    n, cur = 0, conn.cursor()
    if not table_exists(conn, ACCESS_ROLES):
        say(f"    {'CREATE ' if apply else 'would create'} {ACCESS_ROLES}  (RoleName, Resource, Permission, AllowSelf, AllowOthers)")
        if apply:
            cur.execute(f"CREATE TABLE [{ACCESS_ROLES}] (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, RoleName TEXT(30) NOT NULL, "
                        "Resource TEXT(30) NOT NULL, Permission TEXT(30) NOT NULL, AllowSelf YESNO, AllowOthers YESNO, "
                        "DateCreated DATETIME, DateModified DATETIME, CreatedBy TEXT(60), ModifiedBy TEXT(60))")
            cur.execute(f"CREATE UNIQUE INDEX idx_{ACCESS_ROLES}_key ON [{ACCESS_ROLES}] (RoleName, Resource, Permission)")
        n += 1
    else:
        say(f"    ok      {ACCESS_ROLES}")
    if not table_exists(conn, ACCESS_USERS):
        say(f"    {'CREATE ' if apply else 'would create'} {ACCESS_USERS}  (EmployeeName, Resource, Permission, AllowSelf, AllowOthers)")
        if apply:
            cur.execute(f"CREATE TABLE [{ACCESS_USERS}] (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, EmployeeName TEXT(100) NOT NULL, "
                        "Resource TEXT(30) NOT NULL, Permission TEXT(30) NOT NULL, AllowSelf YESNO, AllowOthers YESNO, "
                        "DateCreated DATETIME, DateModified DATETIME, CreatedBy TEXT(60), ModifiedBy TEXT(60))")
            cur.execute(f"CREATE UNIQUE INDEX idx_{ACCESS_USERS}_key ON [{ACCESS_USERS}] (EmployeeName, Resource, Permission)")
        n += 1
    else:
        say(f"    ok      {ACCESS_USERS}")
    if not table_exists(conn, ACCESS_ROLE_NAMES):
        say(f"    {'CREATE ' if apply else 'would create'} {ACCESS_ROLE_NAMES}  (RoleName, SortOrder)")
        if apply:
            cur.execute(f"CREATE TABLE [{ACCESS_ROLE_NAMES}] (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, RoleName TEXT(30) NOT NULL, SortOrder INTEGER)")
            cur.execute(f"CREATE UNIQUE INDEX idx_{ACCESS_ROLE_NAMES}_name ON [{ACCESS_ROLE_NAMES}] (RoleName)")
        n += 1
    else:
        say(f"    ok      {ACCESS_ROLE_NAMES}")
    if not table_exists(conn, ACCESS_MODULES):
        say(f"    {'CREATE ' if apply else 'would create'} {ACCESS_MODULES}  (Resource, ModuleName, Permission, PermissionName, Scope, SortOrder)")
        if apply:
            cur.execute(f"CREATE TABLE [{ACCESS_MODULES}] (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, Resource TEXT(30) NOT NULL, ModuleName TEXT(60), "
                        "Permission TEXT(30) NOT NULL, PermissionName TEXT(60), Scope TEXT(12), SortOrder INTEGER)")
            cur.execute(f"CREATE UNIQUE INDEX idx_{ACCESS_MODULES}_key ON [{ACCESS_MODULES}] (Resource, Permission)")
        n += 1
    else:
        say(f"    ok      {ACCESS_MODULES}")
    return n


def step_contact_documents(conn, apply: bool, ctx) -> int:
    say("\n[6j] Contact documents (files attached to a contact; the file lives on the share, this table points to it)")
    n, cur = 0, conn.cursor()
    if not table_exists(conn, CONTACT_DOCS):
        say(f"    {'CREATE ' if apply else 'would create'} {CONTACT_DOCS}  (Contact_ID, FileName, FilePath, DateAdded, AddedBy)")
        if apply:
            cur.execute(f"CREATE TABLE [{CONTACT_DOCS}] (ID COUNTER CONSTRAINT PrimaryKey PRIMARY KEY, Contact_ID INTEGER NOT NULL, "
                        "FileName TEXT(255), FilePath TEXT(255), DateAdded DATETIME, AddedBy TEXT(255))")
            cur.execute(f"CREATE INDEX idx_{CONTACT_DOCS}_contact ON [{CONTACT_DOCS}] (Contact_ID)")
        n += 1
    else:
        say(f"    ok      {CONTACT_DOCS}")
    return n


# Service items the timesheet offers that older databases lack (the Hub also adds these by itself on its next refresh).
SERVICE_ITEMS_NEEDED = [("CNC", "FAB"), ("Vinyl", "FAB"), ("Loading-Unloading", "FAB"), ("Shop Work", "OHD"), ("Training", "OHD"),
                        ("Miscellaneous", "OHD"), ("Admin", "ADM"), ("Cold Calling", "ADM"), ("Holiday pay", "TOF")]


def step_service_items(conn, apply: bool, ctx) -> int:
    say("\n[6k] Timesheet service items (Training, Holiday pay, ...)")
    n, cur = 0, conn.cursor()
    if not table_exists(conn, "T_TimeSheetServiceItems"):
        say("    skip    T_TimeSheetServiceItems is not in this database")
        return 0
    have = {str(r[0]).strip().lower() for r in cur.execute("SELECT ServiceItem FROM T_TimeSheetServiceItems").fetchall()}
    for name, typ in SERVICE_ITEMS_NEEDED:
        if name.lower() in have:
            say(f"    ok      {name}")
            continue
        say(f"    {'ADD    ' if apply else 'would add'} {name}  (Type {typ})")
        if apply:
            cur.execute("INSERT INTO T_TimeSheetServiceItems (ServiceItem, Type) VALUES (?, ?)", (name, typ))
        n += 1
    return n


def step_invoice_tables(conn, apply: bool, ctx) -> int:
    say("\n[6l] Invoice tables (T_Invoices, T_InvoiceLines, T_InvoicePayments, ship via / terms lists, settings)")
    try:
        import add_invoice_tables_to_access as inv      # bundled with the tool; from source it sits in access-hub/tools
    except ImportError:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "access-hub" / "tools"))
        import add_invoice_tables_to_access as inv
    return inv.apply_to(conn, lambda m: say("    " + m), write=apply)


def step_schema_version(conn, apply: bool, ctx) -> int:
    say("\n[7] Version marker")
    cur = conn.cursor()
    if not table_exists(conn, "T_HubSchema"):
        say(f"    {'CREATE ' if apply else 'would create'} T_HubSchema")
        if apply:
            cur.execute("CREATE TABLE T_HubSchema (SchemaVersion INTEGER, AppliedOn DATETIME, "
                        "AppliedBy TEXT(60), Remarks TEXT(255))")
    have = table_exists(conn, "T_HubSchema") and cur.execute(
        "SELECT COUNT(*) FROM T_HubSchema WHERE SchemaVersion >= ?", SCHEMA_VERSION).fetchval()   # an older tool never adds a stale row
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
    step_employee_contacts, step_worker_mapping, step_inquiry_columns,
    step_contact_employment_columns, step_timeoff_tables, step_timeoff_history, step_timeoff_status,
    step_timeoff_balances, step_email_settings, step_followup_schedules, step_timesheet_weeks, step_timesheet_access, step_contact_documents, step_service_items, step_invoice_tables, step_schema_version,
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


def _open_by_others(db: Path) -> str:
    for sfx in (".laccdb", ".ldb"):
        lock = db.with_suffix(sfx)
        if lock.exists() and lock.stat().st_size > 0:
            return f"{lock.name} shows the database is open"
    return ""


def run_steps(conn, apply: bool, ctx) -> int:
    return sum(step(conn, apply, ctx) for step in STEPS)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", required=True, help="path to DBMS_be.accdb")
    ap.add_argument("--apply", action="store_true", help="make the changes (default: dry run)")
    ap.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    ap.add_argument("--timesheet-db", help="the Hub's timesheet.db, to fix worker -> contact mapping")
    ap.add_argument("--timeoff-seed", help="a JSON file of time-off history to import once, instead of the "
                    "built-in PTO Tracker history")
    ap.add_argument("--no-timeoff-history", action="store_true",
                    help="create the time-off tables but import nothing")
    ap.add_argument("--employee", action="append", default=None,
                    help="ensure an Employee contact exists (repeatable; default: "
                         + ", ".join(DEFAULT_EMPLOYEES) + ")")
    ap.add_argument("--backup-dir", help="where to put the backup (default: next to the database)")
    ap.add_argument("--report-dir", help="where to put the report (default: ./reports)")
    a = ap.parse_args(argv)

    db = Path(a.db)
    seed = None
    if not a.no_timeoff_history:
        if a.timeoff_seed:
            import json
            seed = json.loads(Path(a.timeoff_seed).read_text(encoding="utf-8"))
        else:
            from timeoff_seed_data import SEED as seed      # built in: bundled with the tool
    ctx = {"employees": a.employee or list(DEFAULT_EMPLOYEES), "timesheet_db": a.timesheet_db,
           "timeoff_seed": seed, "manual": 0, "created": {}}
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
    if _open_by_others(db):      # the YES prompt can wait minutes: someone may have opened the file since the first check
        say(f"STOP: {_open_by_others(db)} now. Close Access on every PC and stop the Hub, then run this again. Nothing changed.")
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
        for _ in range(8):           # our own connection's lock file takes a moment to go
            if not _open_by_others(db):
                break
            time.sleep(0.5)
        if _open_by_others(db):      # copying the backup over a file someone has open would corrupt it or lose their work
            say(f"NOT restored: {_open_by_others(db)}. Close Access on every PC, then copy this backup over the database yourself: {backup}")
            _write_report(a.report_dir, stamp)
            return 1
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
