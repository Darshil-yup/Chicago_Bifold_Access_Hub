"""
Timesheet access levels are recorded in Access.

T_Timesheet_AccessRoles holds, for each role, what it may do with each table (Time Log, Clock Log, Time Off Log, Job Hours
Log, Project Status) on its own records and on other people's - the client's "Access Permission Level" workbook, loaded the
first time the Hub finds the table empty. T_Timesheet_AccessUsers holds the changes an admin made for one worker. The Hub keeps
a copy (timesheet.db access_roles / access_overrides) so every request can be checked quickly.

Role defaults are edited in Access and reach the Hub within about a minute. A worker's own changes are made on the dashboard,
written to Access first, and then to the Hub's copy; a refresh does not undo a change made in the last 30 seconds (Access can
show an older value for a few seconds).
"""
from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Optional

import config
from email_access import EmailConfigUnavailable

logger = logging.getLogger("hub.access_perms")

ROLE_NAMES_TABLE = "T_Access_Roles"
MODULES_TABLE = "T_Access_Modules"
ROLES_TABLE = "T_Timesheet_AccessRoles"
USERS_TABLE = "T_Timesheet_AccessUsers"
RECENT_SECONDS = 30
_recent: dict = {}


class AccessBackend:
    """The real thing: pyodbc against the company database."""

    def _conn(self):
        from access_bridge_test import get_connection
        try:
            return get_connection()
        except Exception as e:  # noqa: BLE001
            raise EmailConfigUnavailable(f"Access is not reachable: {e}") from e

    def read(self) -> dict:
        conn = self._conn()
        try:
            cur = conn.cursor()
            try:
                roles = [{"role": r[0], "resource": r[1], "permission": r[2], "self": 1 if r[3] in (True, 1) else 0,
                          "others": 1 if r[4] in (True, 1) else 0}
                         for r in cur.execute(f"SELECT RoleName, Resource, Permission, AllowSelf, AllowOthers FROM {ROLES_TABLE}").fetchall()]
                users = [{"employee": (r[0] or "").strip(), "resource": r[1], "permission": r[2], "self": 1 if r[3] in (True, 1) else 0,
                          "others": 1 if r[4] in (True, 1) else 0}
                         for r in cur.execute(f"SELECT EmployeeName, Resource, Permission, AllowSelf, AllowOthers FROM {USERS_TABLE}").fetchall()]
            except Exception as e:  # noqa: BLE001 - the Database Changes tool has not been run on this database
                raise EmailConfigUnavailable(f"The access-level tables are not in this Access database yet: {e}") from e
            return {"roles": roles, "users": users}
        finally:
            conn.close()

    def seed_roles(self, rows: list) -> None:
        conn = self._conn()
        try:
            cur = conn.cursor()
            now = datetime.now().replace(microsecond=0)
            for r in rows:
                cur.execute(f"INSERT INTO {ROLES_TABLE} (RoleName, Resource, Permission, AllowSelf, AllowOthers, DateCreated, CreatedBy) "
                            "VALUES (?,?,?,?,?,?,?)", (r["role"], r["resource"], r["permission"], int(r["self"]), int(r["others"]), now, "Hub"))
            conn.commit()
        finally:
            conn.close()

    def seed_lookups(self, roles: list, modules: list) -> int:
        """Add the role names and modules Access does not have yet (never changes or removes a row). A table that is not there is skipped."""
        conn = self._conn()
        added = 0
        try:
            cur = conn.cursor()
            for table, key_cols, rows, cols in (
                    (ROLE_NAMES_TABLE, ("RoleName",), roles, (("RoleName", "role"), ("SortOrder", "sort"))),
                    (MODULES_TABLE, ("Resource", "Permission"), modules,
                     (("Resource", "resource"), ("ModuleName", "module"), ("Permission", "permission"), ("PermissionName", "permission_name"),
                      ("Scope", "scope"), ("SortOrder", "sort")))):
                try:
                    have = {tuple((v or "") for v in r) for r in cur.execute(f"SELECT {', '.join(key_cols)} FROM {table}").fetchall()}
                except Exception:  # noqa: BLE001 - the Database Changes tool has not made this table yet
                    continue
                keys = [dict(cols)[k] for k in key_cols]
                for r in rows:
                    if tuple(r[k] for k in keys) in have:
                        continue
                    cur.execute(f"INSERT INTO {table} ({', '.join(c for c, _k in cols)}) VALUES ({', '.join('?' for _ in cols)})", tuple(r[k] for _c, k in cols))
                    added += 1
            conn.commit()
            return added
        finally:
            conn.close()

    def replace_user(self, employee: str, rows: list) -> None:
        conn = self._conn()
        try:
            cur = conn.cursor()
            now = datetime.now().replace(microsecond=0)
            cur.execute(f"DELETE FROM {USERS_TABLE} WHERE EmployeeName = ?", (employee,))
            for r in rows:
                cur.execute(f"INSERT INTO {USERS_TABLE} (EmployeeName, Resource, Permission, AllowSelf, AllowOthers, DateCreated, CreatedBy) "
                            "VALUES (?,?,?,?,?,?,?)", (employee[:100], r["resource"], r["permission"], int(r["self"]), int(r["others"]), now, "Hub"))
            conn.commit()
        finally:
            conn.close()


class MemoryBackend:
    """The same interface held in memory, for tests."""

    def __init__(self):
        self.roles, self.users = [], []
        self.down = False
        self.no_table = False

    def read(self) -> dict:
        if self.down or self.no_table:
            raise EmailConfigUnavailable("Access is not reachable")
        return {"roles": [dict(r) for r in self.roles], "users": [dict(u) for u in self.users]}

    def seed_roles(self, rows: list) -> None:
        if self.down:
            raise EmailConfigUnavailable("Access is not reachable")
        self.roles.extend(dict(r) for r in rows)

    def seed_lookups(self, roles: list, modules: list) -> int:
        if self.down:
            raise EmailConfigUnavailable("Access is not reachable")
        self.role_names = [dict(r) for r in roles]
        self.modules = [dict(m) for m in modules]
        return len(roles) + len(modules)

    def replace_user(self, employee: str, rows: list) -> None:
        if self.down:
            raise EmailConfigUnavailable("Access is not reachable")
        self.users = [u for u in self.users if u["employee"].lower() != employee.lower()] + [{"employee": employee, **r} for r in rows]


_override = None


def set_backend(backend) -> None:
    """Tests (and nothing else) swap the Access layer."""
    global _override
    _override = backend


def get_backend():
    """The Access layer, or None when the Hub's own copy is the record (no Access, or the Hub may not write to it)."""
    if _override is not None:
        return _override
    if not config.ACCESS_DB_PATH or not config.TS_WRITE_THROUGH:
        return None
    return AccessBackend()


def _conn():
    from Timesheet import db as tdb
    return tdb.get_connection()


def save_user_overrides(employee: str, rows: list) -> None:
    """
    Store one worker's changes (only the cells that differ from their role's defaults). Written to Access first - if that
    cannot be done the change is refused (EmailConfigUnavailable) - then to the Hub's copy.
    """
    backend = get_backend()
    if backend is not None:
        try:
            backend.read()
        except EmailConfigUnavailable as e:
            if "not reachable" in str(e):
                raise                         # Access is busy or down: refuse the change rather than lose it
            backend = None                    # no tables yet: the Hub's own copy is the record for now
    if backend is not None:
        backend.replace_user(employee, rows)
        _recent[employee.lower()] = time.monotonic()
    conn = _conn()
    try:
        with conn:
            conn.execute("DELETE FROM access_overrides WHERE employee = ?", (employee,))
            for r in rows:
                conn.execute("INSERT INTO access_overrides (employee, resource, permission, allow_self, allow_others) VALUES (?,?,?,?,?)",
                             (employee, r["resource"], r["permission"], int(r["self"]), int(r["others"])))
    finally:
        conn.close()


def sync_cache() -> Optional[dict]:
    """Make the Hub's copy match Access. If Access has no role rows yet, the workbook defaults are written there first."""
    backend = get_backend()
    if backend is None:
        return None
    from Timesheet import access
    try:
        snap = backend.read()
    except EmailConfigUnavailable as e:
        logger.info("access-level sync skipped: %s", e)
        return None
    seeded = 0
    if not snap["roles"]:
        rows = access.default_rows()
        backend.seed_roles(rows)
        seeded = len(rows)
        snap = backend.read()
    try:                                   # the names and modules behind the tick marks, so they read well in Access
        backend.seed_lookups(access.role_rows(), access.module_rows())
    except EmailConfigUnavailable as e:
        logger.info("access-level names not written: %s", e)
    conn = _conn()
    try:
        with conn:
            conn.execute("DELETE FROM access_roles")
            for r in snap["roles"]:
                conn.execute("INSERT OR REPLACE INTO access_roles (role, resource, permission, allow_self, allow_others) VALUES (?,?,?,?,?)",
                             (r["role"], r["resource"], r["permission"], r["self"], r["others"]))
            theirs = {}
            for u in snap["users"]:
                theirs.setdefault(u["employee"].lower(), []).append(u)
            mine = {r["employee"].lower() for r in conn.execute("SELECT DISTINCT employee FROM access_overrides").fetchall()}
            now = time.monotonic()
            for emp in set(theirs) | mine:
                at = _recent.get(emp)
                if at is not None and now - at < RECENT_SECONDS:
                    continue                       # just changed on the Hub: do not believe Access's older value
                conn.execute("DELETE FROM access_overrides WHERE employee = ?", (emp,))
                for u in theirs.get(emp, []):
                    conn.execute("INSERT OR REPLACE INTO access_overrides (employee, resource, permission, allow_self, allow_others) VALUES (?,?,?,?,?)",
                                 (u["employee"], u["resource"], u["permission"], u["self"], u["others"]))
        return {"roles": len(snap["roles"]), "workers_with_changes": len(theirs), "seeded": seeded}
    finally:
        conn.close()
