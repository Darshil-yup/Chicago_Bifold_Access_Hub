import sqlite3
import os
from pathlib import Path

DB_PATH = os.getenv("DB_PATH", str(Path(__file__).parent / "pending_transactions.db"))

def get_db_connection():
    """Returns a SQLite connection with Row factory enabled."""
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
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
                    client_txn_id TEXT NULL
                )
            """)

            # Migration: Add client_txn_id if missing in existing table
            cursor = conn.execute("PRAGMA table_info(pending_transactions)")
            columns = [row["name"] for row in cursor.fetchall()]
            if "client_txn_id" not in columns:
                conn.execute("ALTER TABLE pending_transactions ADD COLUMN client_txn_id TEXT NULL")

            # Unique index on client_txn_id allowing multiple NULLs
            conn.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS idx_pending_client_txn_id
                ON pending_transactions (client_txn_id)
                WHERE client_txn_id IS NOT NULL
            """)

            # User presence table for active worker tracking
            conn.execute("""
                CREATE TABLE IF NOT EXISTS user_presence (
                    employee_name TEXT PRIMARY KEY,
                    last_seen TIMESTAMP NOT NULL
                )
            """)
    finally:
        conn.close()
