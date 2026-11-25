import sqlite3
import os
from pathlib import Path

DB_PATH = os.getenv("DB_PATH", str(Path(__file__).parent / "pending_transactions.db"))

# Lifecycle of a queued transaction:
#   pending       - waiting to be synced (or transiently failed, will retry)
#   synced        - written to Access successfully
#   needs_review  - permanent failure (bad data) or too many transient failures;
#                   skipped by the auto-sync loop until an owner fixes/retries it
#   discarded     - owner gave up on it; kept in the table, never synced
#   draft         - an inventory count the worker saved to REVIEW before submitting (from the phone; reviewed and submitted from the
#                   same app on a computer). Never synced until it is submitted, which turns it into `pending`.
QUEUE_STATUSES = ("pending", "synced", "needs_review", "discarded", "draft")

# New columns added after the original release, applied idempotently in init_db().
_MIGRATION_COLUMNS = {
    "client_txn_id": "TEXT NULL",
    "status": "TEXT NOT NULL DEFAULT 'pending'",
    "attempts": "INTEGER NOT NULL DEFAULT 0",
    "last_error": "TEXT NULL",
    "last_attempt_at": "TIMESTAMP NULL",
    # Access-side identity assigned on a successful write (mto_doc_id /
    # purchdoc_id / inventory_log_id) and the sync_log run that processed the
    # row — together these power the "what was in this sync run" drill-down.
    "access_doc_id": "TEXT NULL",
    "sync_run_id": "INTEGER NULL",
}

def get_db_connection():
    """Returns a SQLite connection with Row factory enabled."""
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=15)   # wait for a busy writer instead of failing after 5 s
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    """Initializes the database schema if table does not exist and runs migrations."""
    conn = get_db_connection()
    try:
        with conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS pending_transactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    transaction_type TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    employee_name TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    synced INTEGER DEFAULT 0,
                    synced_at TIMESTAMP NULL,
                    client_txn_id TEXT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT NULL,
                    last_attempt_at TIMESTAMP NULL,
                    access_doc_id TEXT NULL,
                    sync_run_id INTEGER NULL
                )
            """)

            # Idempotent column migrations for tables created before these columns existed
            cursor = conn.execute("PRAGMA table_info(pending_transactions)")
            existing = {row["name"] for row in cursor.fetchall()}
            for col, decl in _MIGRATION_COLUMNS.items():
                if col not in existing:
                    conn.execute(
                        f"ALTER TABLE pending_transactions ADD COLUMN {col} {decl}"
                    )

            # Backfill status from the legacy `synced` flag for pre-migration rows
            conn.execute(
                "UPDATE pending_transactions SET status = 'synced' "
                "WHERE synced = 1 AND status = 'pending'"
            )

            # Unique index on client_txn_id allowing multiple NULLs
            conn.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS idx_pending_client_txn_id
                ON pending_transactions (client_txn_id)
                WHERE client_txn_id IS NOT NULL
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_pending_status "
                "ON pending_transactions (status)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_pending_sync_run "
                "ON pending_transactions (sync_run_id)"
            )

            # User presence table for active worker tracking
            conn.execute("""
                CREATE TABLE IF NOT EXISTS user_presence (
                    employee_name TEXT PRIMARY KEY,
                    last_seen TIMESTAMP NOT NULL
                )
            """)

            # One row per sync_all_pending() run — powers the dashboard history panel
            conn.execute("""
                CREATE TABLE IF NOT EXISTS sync_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ran_at TIMESTAMP NOT NULL,
                    trigger TEXT NOT NULL DEFAULT 'manual',
                    processed INTEGER NOT NULL DEFAULT 0,
                    succeeded INTEGER NOT NULL DEFAULT 0,
                    failed INTEGER NOT NULL DEFAULT 0
                )
            """)

            # Small runtime-editable settings store (e.g. the auto-sync interval),
            # so the dashboard can change behaviour without an env var + restart.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            """)

            # Failed-login counters for mobile-app users. A 4-digit PIN has a
            # 10,000-entry keyspace, so bounding online guesses matters more
            # than the hash cost. Lives here rather than in Access so a lockout
            # survives a restart but never touches the system of record.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS login_attempts (
                    username TEXT PRIMARY KEY,
                    failures INTEGER NOT NULL DEFAULT 0,
                    locked_until TIMESTAMP NULL,
                    last_failure_at TIMESTAMP NULL
                )
            """)
    finally:
        conn.close()

    try:
        from mailer.email_store import init_email_db
        init_email_db(DB_PATH)
    except Exception:
        pass



def get_setting(key: str, default: str | None = None) -> str | None:
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row is not None else default
    finally:
        conn.close()


def _write_setting(key: str, value) -> None:
    conn = get_db_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )
    finally:
        conn.close()


def set_setting(key: str, value) -> None:
    """Save a Hub setting. The link addresses are kept in Access too (see email_access); the rest stay in the Hub."""
    _write_setting(key, value)
    import email_access
    if key in email_access.HUB_KEYS:
        try:
            email_access.push_hub_setting(key, str(value))
        except email_access.EmailConfigUnavailable:
            email_access.restore_after_failure()
            raise


def enqueue_transaction(
    transaction_type: str,
    payload: dict,
    employee_name: str,
    supersede_week: str | None = None,
    supersede_field: str = "week_start",
) -> int:
    """
    Put one transaction on the pending queue and return its row id.

    supersede_week: for timesheet saves. A worker edits a week several times a
    day, and each save would otherwise leave its own queue row. The Access
    write is an upsert keyed by EmpID_YY_WK, so those rows are redundant rather
    than harmful - but they bury the dashboard. Passing the week's Sunday drops
    any *pending* row for the same employee and week first, leaving exactly one
    queued save per employee-week.

    supersede_field: the payload key `supersede_week` is matched against.
    'week_start' for timesheet weeks; 'work_date' for a clock punch, so the
    day's several in/out saves collapse to one queued row per person per day.

    Only 'pending' rows are superseded. A row already sitting in needs_review
    is left alone: an owner is looking at it, and silently deleting it would
    make the problem vanish without anyone deciding anything.
    """
    import json as _json
    from datetime import datetime as _dt, timezone as _tz

    if supersede_field not in ("week_start", "work_date"):
        raise ValueError(f"unsupported supersede_field {supersede_field!r}")

    conn = get_db_connection()
    try:
        with conn:
            if supersede_week:
                conn.execute(
                    f"""
                    DELETE FROM pending_transactions
                     WHERE transaction_type = ?
                       AND status = 'pending'
                       AND employee_name = ?
                       AND json_extract(payload, '$.{supersede_field}') = ?
                    """,
                    (transaction_type, employee_name, supersede_week),
                )
            cursor = conn.execute(
                """
                INSERT INTO pending_transactions (
                    transaction_type, payload, employee_name, created_at, synced
                ) VALUES (?, ?, ?, ?, 0)
                """,
                (
                    transaction_type,
                    _json.dumps(payload),
                    employee_name,
                    _dt.now(_tz.utc).isoformat(),
                ),
            )
            return cursor.lastrowid
    finally:
        conn.close()
