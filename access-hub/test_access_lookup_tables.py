# access-hub/test_access_lookup_tables.py
"""The role names and modules behind the access tick marks exist in Access too (T_Access_Roles, T_Access_Modules), made by the
Database Changes tool and filled by the Hub, on a COPY of the scratch Access database."""
import shutil
import sys
from pathlib import Path

import pyodbc
import pytest

import access_perms as ap
from Timesheet import access

SCRATCH = Path(r"D:\HubDev\e2e\DBMS_be.e2e.accdb")
sys.path.insert(0, str(Path(__file__).parent.parent / "deploy" / "database-changes"))
import upgrade_database as up  # noqa: E402


def _factory(db):
    return lambda: pyodbc.connect(f"DRIVER={{Microsoft Access Driver (*.mdb, *.accdb)}};DBQ={db};", autocommit=True)


def test_role_and_module_rows_cover_every_role_resource_and_permission():
    assert [r["role"] for r in access.role_rows()] == list(access.ROLES)
    mods = access.module_rows()
    assert {(m["resource"], m["permission"]) for m in mods} == {(r["resource"], r["permission"]) for r in access.default_rows()}
    assert len(mods) == len({(m["resource"], m["permission"]) for m in mods})
    assert {m["scope"] for m in mods} == {"Single", "Self/Others"} and all(m["module"] and m["permission_name"] for m in mods)


@pytest.mark.skipif(not SCRATCH.is_file(), reason="scratch Access database not available")
def test_tool_makes_the_tables_and_the_hub_fills_them_once_without_touching_client_edits(tmp_path):
    db = tmp_path / "scratch.accdb"
    shutil.copy2(SCRATCH, db)
    factory = _factory(db)
    conn = factory()
    try:
        assert up.step_timesheet_access(conn, True, None) >= 2
        assert up.step_timesheet_access(conn, True, None) == 0                      # a second run changes nothing
    finally:
        conn.close()
    be = ap.AccessBackend()
    be._conn = factory
    first = be.seed_lookups(access.role_rows(), access.module_rows())
    assert first == len(access.ROLES) + len(access.module_rows())
    conn = factory()
    try:
        conn.cursor().execute("UPDATE T_Access_Modules SET ModuleName = 'Renamed by the client' WHERE Resource = 'Contacts'")
    finally:
        conn.close()
    assert be.seed_lookups(access.role_rows(), access.module_rows()) == 0           # nothing missing, nothing changed
    conn = factory()
    try:
        cur = conn.cursor()
        assert [r[0] for r in cur.execute("SELECT RoleName FROM T_Access_Roles ORDER BY SortOrder").fetchall()] == list(access.ROLES)
        assert cur.execute("SELECT ModuleName FROM T_Access_Modules WHERE Resource = 'Contacts' AND Permission = 'View'").fetchone()[0] == "Renamed by the client"
    finally:
        conn.close()


@pytest.mark.skipif(not SCRATCH.is_file(), reason="scratch Access database not available")
def test_a_database_without_the_tables_is_skipped_quietly(tmp_path):
    db = tmp_path / "scratch.accdb"
    shutil.copy2(SCRATCH, db)
    be = ap.AccessBackend()
    be._conn = _factory(db)
    assert be.seed_lookups(access.role_rows(), access.module_rows()) == 0
