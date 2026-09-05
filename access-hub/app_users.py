"""
T_AppUsers access for mobile-app login.

Kept separate from auth_routes so the HTTP layer can be tested without an
.accdb, and so every query against the user table lives in one place.

The PinHash / PinSetAt columns are added by tools/migrate_app_users.py. This
module must work *before* that has been run: `columns_present()` is checked
once per process and, when the columns are missing, PIN reads fall back to the
legacy `Password` column and write-backs are skipped. That way deploying the
code ahead of the schema change degrades to the old behaviour instead of
500-ing every login.
"""
from __future__ import annotations

import logging
from datetime import datetime

from access_bridge_test import get_connection

logger = logging.getLogger("hub.app_users")

_PIN_COLUMNS = ("PinHash", "PinSetAt")
_columns_checked: bool | None = None


def reset_column_cache() -> None:
    """Tests (and a post-migration restart) re-probe the schema."""
    global _columns_checked
    _columns_checked = None


def columns_present(conn=None) -> bool:
    """True when T_AppUsers has the Hub's PIN columns. Cached per process."""
    global _columns_checked
    if _columns_checked is not None:
        return _columns_checked

    own = conn is None
    conn = conn or get_connection()
    try:
        names = {row.column_name for row in conn.cursor().columns(table="T_AppUsers")}
        _columns_checked = all(c in names for c in _PIN_COLUMNS)
        if not _columns_checked:
            logger.warning(
                "T_AppUsers is missing %s - falling back to the legacy Password "
                "column and NOT upgrading hashes. Run tools/migrate_app_users.py --apply.",
                ", ".join(c for c in _PIN_COLUMNS if c not in names),
            )
        return _columns_checked
    except Exception:
        logger.exception("Could not inspect T_AppUsers columns; assuming legacy layout.")
        _columns_checked = False
        return False
    finally:
        if own:
            conn.close()


def get_user(username: str) -> dict | None:
    """
    {"user_id": int, "username": str, "role": str, "stored_pin": str|None,
     "modern_column": bool} or None.

    Matched case-insensitively so "brian" and "Brian" are the same person --
    the app's name field is free text typed on a phone.
    """
    if not username or not username.strip():
        return None

    conn = get_connection()
    try:
        has_cols = columns_present(conn)
        pin_col = "PinHash" if has_cols else "Password"
        cur = conn.cursor()
        cur.execute(
            f"SELECT UserID, UserName, [Access], [{pin_col}], [Password] "
            f"FROM T_AppUsers WHERE UserName = ?",
            (username.strip(),),
        )
        row = cur.fetchone()
        if row is None:
            # Access's = is usually case-insensitive, but do not rely on the
            # collation of a file we do not control.
            cur.execute("SELECT UserID, UserName, [Access], [" + pin_col + "], [Password] FROM T_AppUsers")
            target = username.strip().lower()
            row = next((r for r in cur.fetchall() if (r[1] or "").strip().lower() == target), None)
        if row is None:
            return None

        stored = row[3]
        # Before the migration both selected columns are `Password`; after it,
        # a user who has never set a mobile PIN has a NULL PinHash and must
        # fall back to whatever the old server left in Password.
        if has_cols and not stored:
            stored = row[4]

        return {
            "user_id": int(row[0]) if row[0] is not None else None,
            "username": (row[1] or "").strip(),
            "role": (row[2] or "").strip(),
            "stored_pin": stored,
            "modern_column": has_cols,
        }
    finally:
        conn.close()


def list_usernames() -> list[dict]:
    """Everyone who can log in, for the app's employee picker."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT UserName, [Access] FROM T_AppUsers WHERE UserName IS NOT NULL ORDER BY UserName")
        return [
            {"name": (r[0] or "").strip(), "role": (r[1] or "").strip()}
            for r in cur.fetchall()
            if (r[0] or "").strip()
        ]
    finally:
        conn.close()


def set_pin_hash(user_id: int, pin_hash: str) -> bool:
    """
    Write a new PIN hash. Returns False (and logs) rather than raising when the
    columns are absent or Access is locked -- a failed *upgrade* write must
    never cost the user their login, it just means we try again next time.
    """
    if user_id is None:
        return False
    conn = None
    try:
        conn = get_connection()
        if not columns_present(conn):
            return False
        cur = conn.cursor()
        cur.execute(
            "UPDATE T_AppUsers SET PinHash = ?, PinSetAt = ? WHERE UserID = ?",
            (pin_hash, datetime.now(), user_id),
        )
        conn.commit()
        return True
    except Exception:
        logger.exception("Could not write PinHash for UserID=%s", user_id)
        return False
    finally:
        if conn is not None:
            conn.close()
