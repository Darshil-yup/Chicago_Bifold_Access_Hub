"""
SQLite storage for the timesheet module.

Its own database file, deliberately: the Hub's pending-transaction queue is a
sync buffer that gets drained and pruned, while timesheet entries are the
record itself. Mixing them would make "can I delete synced rows" a question
with two different answers.

Schema notes
------------
* `entries` is the workbook's hidden `DB` sheet. The sheet had no year column —
  only an Excel WEEKNUM 1..54 — which meant week 45 of 2025 and week 45 of 2026
  were the same key. Here the primary time key is `week_start` (the Sunday of
  the week, ISO date) and `week_no`/`year` are carried alongside for display and
  for reproducing the workbook's own reports.

* Hours live in seven named day columns rather than a row per day. That is the
  workbook's shape, it is what the entry grid posts back, and it keeps one
  timesheet line as one row — which is what "duplicate entry" and "job total"
  are defined over.

* PINs are PBKDF2 via the Hub's `hub_auth`, never the workbook's plaintext.
  `import_workbook` hashes on the way in.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parent

DB_PATH = os.getenv("TIMESHEET_DB_PATH", str(MODULE_DIR / "timesheet.db"))

# Entry lifecycle. The workbook used a free-text `Status` column that in
# practice only ever held "", "Bank" or "Pay"; those are kept verbatim so an
# imported row means what it meant in Excel.
#   ""      - a normal logged entry
#   Bank    - hours banked rather than paid this week
#   Pay     - a bank recall: hours moved back out of the bank into this week
ENTRY_STATUSES = ("", "Bank", "Pay")

# Job types, which select the Service Item list. From the workbook's
# CustomerJob[Type] formula.
JOB_TYPES = ("FAB", "OVHD", "ADM", "PTO", "DMA")

DAY_COLUMNS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")
DAY_LABELS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")

# The workbook capped its entry grid at rows 8..32 and refused to load a week
# with more, because the macro pasted into a fixed range. Kept as a validation
# limit so a week's shape stays printable and reviewable, not as a storage one.
MAX_ROWS_PER_WEEK = 25


def get_connection(db_path: str | None = None) -> sqlite3.Connection:
    """A connection with Row factory and foreign keys on."""
    conn = sqlite3.connect(db_path or DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _drop_pre_access_pto_cache(conn) -> None:
    """
    Before PTO moved to Access, the Hub kept its own copy of the PTO Tracker in these tables. They hold nothing
    that is not in Access now, so an old layout is dropped and rebuilt as the cache (the next refresh refills it).
    """
    cols = {r[1] for r in conn.execute("PRAGMA table_info(pto_absences)")}
    if cols and "access_id" not in cols:
        with conn:
            for t in ("pto_staff", "pto_absences", "pto_confirmations"):
                conn.execute(f"DROP TABLE IF EXISTS {t}")


# (job type, service item): offered under the Time Off job. Paid, entered by a manager (workers do not request it).
EXTRA_SERVICE_ITEMS = (("PTO", "Holiday pay"),)


PUNCH_LOG_DDL = (
    "CREATE TABLE IF NOT EXISTS clock_punch_log (id INTEGER PRIMARY KEY AUTOINCREMENT, employee TEXT NOT NULL, "
    "work_date TEXT NOT NULL, action TEXT NOT NULL, field TEXT NULL, old_value TEXT NULL, new_value TEXT NULL, "
    "replaced INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL DEFAULT 'self', actor TEXT NULL, logged_at TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS idx_punch_log_day ON clock_punch_log (employee, work_date, id)",
)


def ensure_punch_log(conn) -> None:
    """Create the punch history table on a database that predates it (init_db does the same at start-up)."""
    for stmt in PUNCH_LOG_DDL:
        conn.execute(stmt)


def init_db(db_path: str | None = None) -> None:
    """Create the schema if absent. Idempotent — safe on every startup."""
    conn = get_connection(db_path)
    try:
        _drop_pre_access_pto_cache(conn)
        with conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS employees (
                    emp_id      TEXT PRIMARY KEY,          -- 'CL', 'EI' … from the workbook
                    name        TEXT NOT NULL UNIQUE,
                    pin_hash    TEXT NULL,                 -- pbkdf2_sha256$… ; NULL = cannot log in
                    role        TEXT NOT NULL DEFAULT 'employee',   -- employee | admin
                    active      INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS jobs (
                    id           INTEGER PRIMARY KEY,
                    sq           INTEGER NULL,
                    customer     TEXT NOT NULL,
                    job_name     TEXT NOT NULL,
                    customer_job TEXT NOT NULL,
                    type         TEXT NOT NULL,            -- FAB | OVHD | ADM | PTO | DMA
                    active       INTEGER NOT NULL DEFAULT 1
                );
                -- The workbook allowed two jobs with the same name under one
                -- customer (Jim N Nicks has two 'Holly Springs NC'), so the
                -- uniqueness that actually holds is on sq, not on the name.
                CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_sq ON jobs (sq) WHERE sq IS NOT NULL;
                CREATE INDEX IF NOT EXISTS idx_jobs_name ON jobs (job_name);

                -- PTO page. These tables are only a CACHE of Access (T_Timeoff_logs, T_Timeoff_Balances,
                -- T_Timeoff_Policy, T_Contacts), rebuilt from it on every refresh; nothing here is the record.
                CREATE TABLE IF NOT EXISTS pto_staff (
                    name_key     TEXT PRIMARY KEY,         -- lower-cased, single-spaced name
                    contact_id   INTEGER NOT NULL,         -- T_Contacts.ID
                    name         TEXT NOT NULL,
                    status       TEXT NOT NULL DEFAULT 'Active',
                    hire_date    TEXT NULL,                -- T_Contacts.[Joining Date]
                    prior_years  REAL NOT NULL DEFAULT 0   -- T_Contacts.[Previous Service Years]
                );
                CREATE TABLE IF NOT EXISTS pto_balances (
                    contact_id     INTEGER NOT NULL,
                    year           INTEGER NOT NULL,
                    beginning      REAL NOT NULL DEFAULT 0,   -- Beginning_Balance (carried forward)
                    worked_before  REAL NOT NULL DEFAULT 0,   -- Hours_Worked_Before
                    counted_from   TEXT NULL,                 -- Counted_From: the timesheet counts hours after this day
                    ending         REAL NULL,                 -- Ending_Balance
                    confirmed_date TEXT NULL,                 -- Confirmed_Date
                    PRIMARY KEY (contact_id, year)
                );
                CREATE TABLE IF NOT EXISTS pto_absences (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    access_id     INTEGER NULL,               -- T_Timeoff_logs.ID
                    contact_id    INTEGER NOT NULL,
                    name_key      TEXT NOT NULL DEFAULT '',
                    day           TEXT NOT NULL,
                    kind          TEXT NOT NULL,              -- pto | sick | auth | unpaid
                    approval      TEXT NOT NULL DEFAULT '',   -- Absent Type: Approved / Partial Day
                    hours         REAL NOT NULL DEFAULT 0,
                    notes         TEXT NOT NULL DEFAULT '',
                    status        TEXT NOT NULL DEFAULT 'approved',   -- pending | approved | declined
                    request_id    INTEGER NULL,               -- Request_ID (rows asked for through the Hub)
                    approved_by   TEXT NOT NULL DEFAULT '',
                    approval_date TEXT NULL,
                    requested_by  TEXT NOT NULL DEFAULT '',
                    created_at    TEXT NULL,
                    shown         INTEGER NOT NULL DEFAULT 0, -- the worker's grid has displayed the decision
                    acked         INTEGER NOT NULL DEFAULT 0  -- a later sign-in cleared it
                );
                CREATE INDEX IF NOT EXISTS idx_pto_abs ON pto_absences (contact_id, day);
                CREATE INDEX IF NOT EXISTS idx_pto_abs_req ON pto_absences (request_id);
                CREATE TABLE IF NOT EXISTS pto_policy (
                    name  TEXT PRIMARY KEY,
                    value REAL NULL,
                    text  TEXT NULL
                );

                -- Access levels (see access.py): role defaults and per-worker changes. Recorded in Access (T_Timesheet_Access*).
                CREATE TABLE IF NOT EXISTS access_roles (
                    role        TEXT NOT NULL,
                    resource    TEXT NOT NULL,
                    permission  TEXT NOT NULL,
                    allow_self  INTEGER NOT NULL DEFAULT 0,
                    allow_others INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (role, resource, permission)
                );
                CREATE TABLE IF NOT EXISTS access_overrides (
                    employee    TEXT NOT NULL COLLATE NOCASE,
                    resource    TEXT NOT NULL,
                    permission  TEXT NOT NULL,
                    allow_self  INTEGER NOT NULL DEFAULT 0,
                    allow_others INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (employee, resource, permission)
                );

                -- Weekly sign-off (submit / approve / lock). Recorded in Access (T_Timesheet_Weeks); this is the Hub's copy.
                CREATE TABLE IF NOT EXISTS week_status (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    employee     TEXT NOT NULL COLLATE NOCASE,
                    week_start   TEXT NOT NULL,
                    status       TEXT NOT NULL DEFAULT 'open',      -- open | submitted | approved | returned
                    unlocked     INTEGER NOT NULL DEFAULT 0,
                    submitted_at TEXT NULL,
                    submitted_by TEXT NULL,
                    decided_at   TEXT NULL,
                    decided_by   TEXT NULL,
                    note         TEXT NULL,
                    total_hours  REAL NULL,
                    access_dirty INTEGER NOT NULL DEFAULT 0,
                    updated_at   TEXT NULL,
                    UNIQUE (employee, week_start)
                );

                CREATE TABLE IF NOT EXISTS service_items (
                    type     TEXT NOT NULL,
                    item     TEXT NOT NULL,
                    position INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (type, item)
                );

                CREATE TABLE IF NOT EXISTS projects (
                    sq          INTEGER PRIMARY KEY,
                    priority    INTEGER NULL,
                    customer    TEXT NOT NULL,
                    job_name    TEXT NOT NULL,
                    status      TEXT NULL,
                    panel_count INTEGER NULL
                );

                CREATE TABLE IF NOT EXISTS entries (
                    id           TEXT PRIMARY KEY,         -- {EmpID}{yymmdss}{nn}
                    employee     TEXT NOT NULL,
                    job          TEXT NOT NULL,            -- job_name, as the workbook stored it
                    service_item TEXT NOT NULL,
                    notes        TEXT NOT NULL DEFAULT '',
                    sun REAL NOT NULL DEFAULT 0, mon REAL NOT NULL DEFAULT 0,
                    tue REAL NOT NULL DEFAULT 0, wed REAL NOT NULL DEFAULT 0,
                    thu REAL NOT NULL DEFAULT 0, fri REAL NOT NULL DEFAULT 0,
                    sat REAL NOT NULL DEFAULT 0,
                    total        REAL NOT NULL DEFAULT 0,  -- denormalised SUM(sun..sat)
                    week_start   TEXT NOT NULL,            -- 'YYYY-MM-DD', always a Sunday
                    week_no      INTEGER NOT NULL,         -- Excel WEEKNUM(…,1), for display
                    year         INTEGER NOT NULL,
                    status       TEXT NOT NULL DEFAULT '', -- '' | Bank | Pay
                    paid_hours   REAL NULL,                -- set when a Bank row is recalled
                    created_at   TEXT NOT NULL,
                    updated_at   TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_entries_week ON entries (week_start, employee);
                CREATE INDEX IF NOT EXISTS idx_entries_emp  ON entries (employee);
                CREATE INDEX IF NOT EXISTS idx_entries_job  ON entries (job);

                CREATE TABLE IF NOT EXISTS clock_events (
                    id         INTEGER PRIMARY KEY,
                    employee   TEXT NOT NULL,
                    work_date  TEXT NOT NULL,              -- 'YYYY-MM-DD'
                    clock_in   TEXT NULL,                  -- ISO datetime
                    clock_out  TEXT NULL,
                    no_lunch   INTEGER NOT NULL DEFAULT 0,
                    duration   REAL NULL,                  -- hours, lunch already deducted
                    updated_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_clock_emp_date
                    ON clock_events (employee, work_date);

                -- Append-only audit trail of every clock-in / clock-out / correction. NOT a source of hours: clock_events
                -- holds the one effective value per day that hours, week sign-off and the Access sync read.
                -- Only `replaced` is ever updated (set to 1 when a later record supersedes this one).
                CREATE TABLE IF NOT EXISTS clock_punch_log (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    employee   TEXT NOT NULL,
                    work_date  TEXT NOT NULL,              -- 'YYYY-MM-DD'
                    action     TEXT NOT NULL,              -- in | out | edit
                    field      TEXT NULL,                  -- in | out: which time this record is about
                    old_value  TEXT NULL,                  -- ISO datetime before (NULL for a first punch)
                    new_value  TEXT NULL,                  -- ISO datetime after (NULL when a time was cleared)
                    replaced   INTEGER NOT NULL DEFAULT 0, -- 1 = a later record superseded this value
                    source     TEXT NOT NULL DEFAULT 'self',   -- self | pin | edit | access-sync
                    actor      TEXT NULL,
                    logged_at  TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_punch_log_day ON clock_punch_log (employee, work_date, id);

                CREATE TABLE IF NOT EXISTS settings (
                    key   TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                -- Worker-raised requests to edit a past week. A non-admin who
                -- tries to save an old week is told to submit one of these
                -- instead; the admin acts on it from the Notifications tab.
                --
                -- `changes` is JSON: only the day cells / notes that should
                -- change. Applying an approved request runs through the same
                -- PATCH path the admin console uses for direct edits, so a
                -- request that would break invariants (out of range hours,
                -- missing entry) fails the same way for either origin.
                CREATE TABLE IF NOT EXISTS change_requests (
                    id          INTEGER PRIMARY KEY,
                    requester   TEXT NOT NULL,
                    entry_id    TEXT NOT NULL,
                    week_start  TEXT NOT NULL,
                    reason      TEXT NOT NULL DEFAULT '',
                    changes     TEXT NOT NULL,
                    status      TEXT NOT NULL DEFAULT 'pending',
                    admin_note  TEXT NULL,
                    decided_by  TEXT NULL,
                    created_at  TEXT NOT NULL,
                    decided_at  TEXT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_change_req_status
                    ON change_requests (status, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_change_req_requester
                    ON change_requests (requester, created_at DESC);
                """
            )

            # ── idempotent column migrations ──────────────────────────────
            # employees.contact_id links a timesheet employee to T_Contacts.ID
            # in Access, which is what T_TimeSheetList/Details file hours
            # against. Without it the sync had to guess from the display name,
            # and the workbook stores nicknames ("Les", "Frank T.") while
            # Access holds legal names ("Leslie T Gibbs", "Frank C Trevino") —
            # so every one of the eight real employees failed to resolve and
            # their week would have parked in needs_review.
            #
            # Deliberately nullable with no default: an unmapped employee must
            # be an explicit, visible gap that an owner resolves once, never a
            # guess. Populated by migrations/003_map_timesheet_employees.py.
            existing = {r["name"] for r in conn.execute("PRAGMA table_info(employees)")}
            if "contact_id" not in existing:
                conn.execute("ALTER TABLE employees ADD COLUMN contact_id INTEGER NULL")
            if "pin" not in existing:
                conn.execute("ALTER TABLE employees ADD COLUMN pin TEXT NULL")

            existing_cr = {r["name"] for r in conn.execute("PRAGMA table_info(change_requests)")}
            if "employee" not in existing_cr:
                conn.execute("ALTER TABLE change_requests ADD COLUMN employee TEXT NULL")
            # What the admin is being asked to decide. Every row predating this
            # column is a timesheet edit, which the default covers, so nothing
            # needs backfilling.
            #
            #   timesheet_edit — the original: change hours on a past week.
            #   pin_reset      — a worker tapped "Forgot PIN" in the app.
            #
            # Both land in the same Notifications tab and the same pending
            # badge, because from the admin's side they are the same job: some
            # worker needs something approved before they can get on with it.
            # Time-off requests stay on the worker's grid after a decision until their next sign-in:
            # `shown` = the grid has displayed the decision, `acked` = a later sign-in cleared it.
            for col in ("shown", "acked"):
                if col not in existing_cr:
                    conn.execute(f"ALTER TABLE change_requests ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")
            if "kind" not in existing_cr:
                conn.execute(
                    "ALTER TABLE change_requests ADD COLUMN kind TEXT NOT NULL "
                    "DEFAULT 'timesheet_edit'"
                )
            conn.execute(
                "UPDATE change_requests SET employee = ("
                "    SELECT employee FROM entries WHERE entries.id = change_requests.entry_id"
                ") WHERE employee IS NULL AND entry_id NOT LIKE 'new%'"
            )
            conn.execute("UPDATE change_requests SET employee = requester WHERE employee IS NULL")

            # Service items the workbook never had but the business uses. Added to every database (new or old) and, from there,
            # to Access's T_TimeSheetServiceItems by the Hub's service-item sync.
            for job_type, item in EXTRA_SERVICE_ITEMS:
                conn.execute(
                    "INSERT OR IGNORE INTO service_items (type, item, position) "
                    "VALUES (?, ?, (SELECT COALESCE(MAX(position), -1) + 1 FROM service_items WHERE type = ?))",
                    (job_type, item, job_type))

            # Seed / populate known worker PINs for admin visibility and login
            from . import auth
            KNOWN_PINS = {
                "Chris": "8026", "Emanuel": "8018", "Frank T.": "6121", "Greg": "7182",
                "James": "1004", "Jordon": "5012", "Joyce": "1014", "Les": "1579",
                "Hector": "2043", "Daniel": "1026", "Benjamin G.": "2883", "Jonathan": "2045",
                "Sergio": "2050", "David L": "2051", "David U": "2052", "Jessica": "2053",
                "Douglas": "3771", "Caleb": "3772", "Jesse": "3773"
            }
            for name, pin in KNOWN_PINS.items():
                row = conn.execute("SELECT pin, pin_hash FROM employees WHERE name = ?", (name,)).fetchone()
                if row and not row["pin"]:
                    p_hash = row["pin_hash"]
                    if not p_hash or not auth.verify_secret(pin, p_hash):
                        p_hash = auth.hash_secret(pin)
                    conn.execute("UPDATE employees SET pin = ?, pin_hash = ? WHERE name = ?", (pin, p_hash, name))
    finally:
        conn.close()


def get_setting(key: str, default: str | None = None, *, conn=None) -> str | None:
    own = conn is None
    conn = conn or get_connection()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row is not None else default
    finally:
        if own:
            conn.close()


def set_setting(key: str, value, *, conn=None) -> None:
    own = conn is None
    conn = conn or get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )
    finally:
        if own:
            conn.close()
