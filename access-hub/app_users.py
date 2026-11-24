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
_ADMIN_COLUMNS = ("IsDisabled", "MustChangePin")
_present_columns: set[str] | None = None


def reset_column_cache() -> None:
    """Tests (and a post-migration restart) re-probe the schema."""
    global _present_columns, _access_column_width
    _present_columns = None
    _access_column_width = None


def _get_present(conn=None) -> set[str]:
    """Cached set of T_AppUsers column names. Empty on introspection failure."""
    global _present_columns
    if _present_columns is not None:
        return _present_columns
    own = conn is None
    conn = conn or get_connection()
    try:
        _present_columns = {r.column_name for r in conn.cursor().columns(table="T_AppUsers")}
        return _present_columns
    except Exception:
        logger.exception("Could not inspect T_AppUsers columns; assuming legacy layout.")
        _present_columns = set()
        return _present_columns
    finally:
        if own:
            conn.close()


_access_column_width: int | None = None


def access_column_width(conn=None) -> int:
    """
    Actual `[Access]` column width in T_AppUsers, in characters. Introspected
    once so a shop that widens the column to fit "Shop_Supervise" (14) does not
    need a code change here. Falls back to 10 (the original) on introspection
    failure so we never accept a role that a well-behaved schema would reject.
    """
    global _access_column_width
    if _access_column_width is not None:
        return _access_column_width
    own = conn is None
    conn = conn or get_connection()
    try:
        for r in conn.cursor().columns(table="T_AppUsers"):
            if r.column_name.lower() == "access":
                _access_column_width = int(r.column_size or 10)
                return _access_column_width
    except Exception:
        logger.exception("Could not read the Access column width; falling back to 10.")
    finally:
        if own:
            conn.close()
    _access_column_width = 10
    return _access_column_width


# Canonical roles the shop uses. Shown in the dropdown alongside whatever
# distinct values are already in T_AppUsers, so the picker matches the Access
# side's own validation list without needing a second config file. Order
# reflects frequency of use on the floor rather than alphabet.
# "Shop_Superviser" is spelled the way T_AppUsers spells it (James and Ninja
# both carry it). This list used to say "Shop_Supervise" — a truncation from
# when [Access] was a narrower VARCHAR — and since the dropdown is the union of
# this list and the live values, the admin was offered BOTH spellings with
# nothing to tell them apart. Picking the wrong one silently created a second
# role that matches nothing else in the system.
CANONICAL_ROLES = (
    "User", "Shop_User", "Office_User", "Shop_Superviser",
    "Admin", "Sales", "Accountant", "DataEntry", "Developer",
)


def known_roles(conn=None) -> list[str]:
    """Union of CANONICAL_ROLES and the distinct roles currently in T_AppUsers."""
    own = conn is None
    conn = conn or get_connection()
    try:
        live = {
            (r[0] or "").strip()
            for r in conn.cursor().execute(
                "SELECT DISTINCT [Access] FROM T_AppUsers WHERE [Access] IS NOT NULL"
            ).fetchall()
        }
        live.discard("")
    except Exception:
        logger.exception("Could not read live roles; returning canonical list only.")
        live = set()
    finally:
        if own:
            conn.close()
    ordered: list[str] = []
    for r in CANONICAL_ROLES:
        if r not in ordered:
            ordered.append(r)
    for r in sorted(live):
        if r not in ordered:
            ordered.append(r)
    return ordered


def columns_present(conn=None) -> bool:
    """True when T_AppUsers has the Hub's PIN columns. Cached per process."""
    names = _get_present(conn)
    ok = all(c in names for c in _PIN_COLUMNS)
    if not ok and names:
        logger.warning(
            "T_AppUsers is missing %s - falling back to the legacy Password "
            "column and NOT upgrading hashes. Run tools/migrate_app_users.py --apply.",
            ", ".join(c for c in _PIN_COLUMNS if c not in names),
        )
    return ok


def admin_columns_present(conn=None) -> bool:
    """True when T_AppUsers has IsDisabled + MustChangePin."""
    names = _get_present(conn)
    return all(c in names for c in _ADMIN_COLUMNS)


def get_user(username: str) -> dict | None:
    """
    {"user_id": int, "username": str, "role": str, "stored_pin": str|None,
     "modern_column": bool, "is_disabled": bool, "must_change_pin": bool}
    or None.

    Matched case-insensitively so "brian" and "Brian" are the same person --
    the app's name field is free text typed on a phone.
    """
    if not username or not username.strip():
        return None

    conn = get_connection()
    try:
        has_cols = columns_present(conn)
        has_admin = admin_columns_present(conn)
        pin_col = "PinHash" if has_cols else "Password"
        # Assemble columns dynamically so a pre-migration schema still works.
        extras = ""
        if has_admin:
            extras = ", IsDisabled, MustChangePin"
        cur = conn.cursor()
        cur.execute(
            f"SELECT UserID, UserName, [Access], [{pin_col}], [Password]{extras} "
            f"FROM T_AppUsers WHERE UserName = ?",
            (username.strip(),),
        )
        row = cur.fetchone()
        if row is None:
            # Access's = is usually case-insensitive, but do not rely on the
            # collation of a file we do not control.
            cur.execute(
                f"SELECT UserID, UserName, [Access], [{pin_col}], [Password]{extras} FROM T_AppUsers"
            )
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
            "is_disabled": bool(row[5]) if has_admin else False,
            "must_change_pin": bool(row[6]) if has_admin else False,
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


def list_users_admin() -> list[dict]:
    """
    Full picture for the ops console: who exists, what role, whether they have
    a mobile PIN set, whether they are disabled, and whether they are being
    forced to pick a new PIN on next login. Never returns hash material or the stored password (only whether one is set).
    """
    conn = get_connection()
    try:
        has_cols = columns_present(conn)
        has_admin = admin_columns_present(conn)
        cur = conn.cursor()
        if has_cols and has_admin:
            cur.execute(
                "SELECT UserID, UserName, [Access], PinHash, PinSetAt, "
                "IsDisabled, MustChangePin, Password "
                "FROM T_AppUsers ORDER BY UserName"
            )
            return [{
                "user_id": int(r[0]),
                "name": (r[1] or "").strip(),
                "role": (r[2] or "").strip(),
                "has_pin": bool(r[3]),
                "pin_set_at": r[4].isoformat() if r[4] else None,
                "is_disabled": bool(r[5]),
                "must_change_pin": bool(r[6]),
                "has_password": bool((r[7] or "").strip()),
            } for r in cur.fetchall()]
        if has_cols:
            cur.execute("SELECT UserID, UserName, [Access], PinHash, PinSetAt, Password "
                        "FROM T_AppUsers ORDER BY UserName")
            return [{
                "user_id": int(r[0]),
                "name": (r[1] or "").strip(),
                "role": (r[2] or "").strip(),
                "has_pin": bool(r[3]),
                "pin_set_at": r[4].isoformat() if r[4] else None,
                "is_disabled": False,
                "must_change_pin": False,
                "has_password": bool((r[5] or "").strip()),
            } for r in cur.fetchall()]

        cur.execute("SELECT UserID, UserName, [Access], Password FROM T_AppUsers ORDER BY UserName")
        return [{
            "user_id": int(r[0]),
            "name": (r[1] or "").strip(),
            "role": (r[2] or "").strip(),
            "has_pin": None,  # unknowable before the migration
            "pin_set_at": None,
            "is_disabled": False,
            "must_change_pin": False,
            "has_password": bool((r[3] or "").strip()),
        } for r in cur.fetchall()]
    finally:
        conn.close()


def name_taken(username: str, conn=None) -> bool:
    """
    Case-insensitive existence check. Login and resolve_user_id both match on
    UserName, so two rows differing only in case would be ambiguous for both.
    """
    target = (username or "").strip().lower()
    if not target:
        return False
    own = conn is None
    conn = conn or get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT UserName FROM T_AppUsers WHERE UserName IS NOT NULL")
        return any((r[0] or "").strip().lower() == target for r in cur.fetchall())
    finally:
        if own:
            conn.close()


def create_user(username: str, role: str, pin_hash: str, pin: str | None = None) -> dict:
    """
    Insert a new T_AppUsers row. Returns {"user_id", "name", "role"}.

    Raises ValueError for a duplicate name or a field that will not fit --
    Access truncates silently otherwise, and a truncated UserName would stop
    matching the name the app sends.

    When `pin` is supplied, it is written to the legacy `Password` column so
    the admin console can display it alongside the account.

    UserID is a COUNTER (AutoNumber), so it is never supplied here -- Access
    assigns it and we read it back via @@IDENTITY.
    """
    username = (username or "").strip()
    role = (role or "").strip()

    if not username:
        raise ValueError("A user name is required.")
    if len(username) > 255:
        raise ValueError("User name is too long (max 255 characters).")
    if not role:
        raise ValueError("A role is required.")
    max_role = access_column_width()
    if len(role) > max_role:
        raise ValueError(f"Role is too long (max {max_role} characters).")
    if not pin_hash:
        raise ValueError("A PIN is required.")
    if len(pin_hash) > 255:
        raise ValueError("PIN hash does not fit the PinHash column.")

    conn = get_connection()
    try:
        if not columns_present(conn):
            raise ValueError(
                "T_AppUsers is missing PinHash/PinSetAt - run tools/migrate_app_users.py --apply."
            )
        if name_taken(username, conn):
            raise ValueError(f"A user named '{username}' already exists.")

        cur = conn.cursor()
        if pin:
            cur.execute(
                "INSERT INTO T_AppUsers (UserName, [Access], PinHash, PinSetAt, Password) VALUES (?,?,?,?,?)",
                (username, role, pin_hash, datetime.now(), pin),
            )
        else:
            cur.execute(
                "INSERT INTO T_AppUsers (UserName, [Access], PinHash, PinSetAt) VALUES (?,?,?,?)",
                (username, role, pin_hash, datetime.now()),
            )
        cur.execute("SELECT @@IDENTITY")
        new_id = int(cur.fetchone()[0])
        conn.commit()
        logger.info("Created app user '%s' (UserID=%s, role=%s)", username, new_id, role)
        return {"user_id": new_id, "name": username, "role": role}
    finally:
        conn.close()


def set_pin_hash(user_id: int, pin_hash: str, pin: str | None = None, clear_must_change: bool = False) -> bool:
    """
    Write a new PIN hash and optional plaintext PIN for admin visibility.
    Returns False (and logs) rather than raising when the columns are absent
    or Access is locked -- a failed *upgrade* write must never cost the user
    their login, it just means we try again next time.

    When `clear_must_change` is set and the admin columns exist, also clears
    MustChangePin -- used by the change-pin endpoint after a forced reset.
    """
    if user_id is None:
        return False
    conn = None
    try:
        conn = get_connection()
        if not columns_present(conn):
            return False
        cur = conn.cursor()
        if pin:
            if clear_must_change and admin_columns_present(conn):
                cur.execute(
                    "UPDATE T_AppUsers SET PinHash = ?, Password = ?, PinSetAt = ?, MustChangePin = 0 "
                    "WHERE UserID = ?",
                    (pin_hash, pin, datetime.now(), user_id),
                )
            else:
                cur.execute(
                    "UPDATE T_AppUsers SET PinHash = ?, Password = ?, PinSetAt = ? WHERE UserID = ?",
                    (pin_hash, pin, datetime.now(), user_id),
                )
        else:
            if clear_must_change and admin_columns_present(conn):
                cur.execute(
                    "UPDATE T_AppUsers SET PinHash = ?, PinSetAt = ?, MustChangePin = 0 "
                    "WHERE UserID = ?",
                    (pin_hash, datetime.now(), user_id),
                )
            else:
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


def update_user(user_id: int, name: str | None = None, role: str | None = None) -> dict:
    """
    Change a user's UserName and/or [Access] role. Returns the updated row
    ({"user_id", "name", "role"}). Raises ValueError for bad input, duplicate
    name (case-insensitive), or missing user.

    Only the fields that are not None are written. Empty string is not a valid
    value for either column -- pass None to leave it alone.
    """
    if name is None and role is None:
        raise ValueError("Nothing to update.")

    sets: list[str] = []
    params: list = []

    if name is not None:
        name = name.strip()
        if not name:
            raise ValueError("A user name is required.")
        if len(name) > 255:
            raise ValueError("User name is too long (max 255 characters).")
        sets.append("UserName = ?")
        params.append(name)

    if role is not None:
        role = role.strip()
        if not role:
            raise ValueError("A role is required.")
        max_role = access_column_width()
        if len(role) > max_role:
            raise ValueError(f"Role is too long (max {max_role} characters).")
        sets.append("[Access] = ?")
        params.append(role)

    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT UserID, UserName, [Access] FROM T_AppUsers WHERE UserID = ?", (user_id,))
        existing = cur.fetchone()
        if existing is None:
            raise ValueError(f"No user with ID {user_id}.")

        # Case-insensitive duplicate check, skipping the row we are editing.
        if name is not None and name.lower() != (existing[1] or "").strip().lower():
            cur.execute("SELECT UserName FROM T_AppUsers WHERE UserID <> ?", (user_id,))
            if any((r[0] or "").strip().lower() == name.lower() for r in cur.fetchall()):
                raise ValueError(f"A user named '{name}' already exists.")

        params.append(user_id)
        cur.execute(f"UPDATE T_AppUsers SET {', '.join(sets)} WHERE UserID = ?", params)
        conn.commit()

        final_name = name if name is not None else (existing[1] or "").strip()
        final_role = role if role is not None else (existing[2] or "").strip()
        logger.info(
            "Updated app user UserID=%s: name=%r role=%r", user_id, final_name, final_role
        )
        return {"user_id": int(user_id), "name": final_name, "role": final_role}
    finally:
        conn.close()


def _set_admin_flag(user_id: int, column: str, value: bool) -> bool:
    """Shared write path for IsDisabled / MustChangePin. False on schema/lock miss."""
    if user_id is None:
        return False
    conn = None
    try:
        conn = get_connection()
        if not admin_columns_present(conn):
            return False
        cur = conn.cursor()
        cur.execute(f"UPDATE T_AppUsers SET {column} = ? WHERE UserID = ?",
                    (1 if value else 0, user_id))
        conn.commit()
        return cur.rowcount != 0 if hasattr(cur, "rowcount") else True
    except Exception:
        logger.exception("Could not write %s for UserID=%s", column, user_id)
        return False
    finally:
        if conn is not None:
            conn.close()


def set_disabled(user_id: int, disabled: bool) -> bool:
    """Soft-disable / re-enable a mobile-app login."""
    return _set_admin_flag(user_id, "IsDisabled", disabled)


def set_must_change_pin(user_id: int, must_change: bool) -> bool:
    """Force / clear the 'pick a new PIN on next login' flag."""
    return _set_admin_flag(user_id, "MustChangePin", must_change)
