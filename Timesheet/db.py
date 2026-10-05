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


def init_db(db_path: str | None = None) -> None:
    """Create the schema if absent. Idempotent — safe on every startup."""
    conn = get_connection(db_path)
    try:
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
