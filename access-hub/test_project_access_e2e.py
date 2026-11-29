r"""
GET /api/projects/{n}/parts against a REAL Access database.

Covers what the hermetic tests cannot: that the three-table joins are valid
Access SQL (the ACE engine is fussy about nested-join parentheses and rejects
COUNT(DISTINCT ...)), that the column names are right, and that a transaction
written through the Hub shows up in the picker afterwards — which is the exact
thing the legacy Sheets version stopped doing.

    set ACCESS_DB_PATH=D:\HubDev\DBMS_be.dev.accdb
    pytest -m access test_project_access_e2e.py -v

Read-only except for one test that writes an MTO document and deletes it again.
"""
import os

import pytest
from fastapi.testclient import TestClient

import project_routes
from access_bridge_test import get_connection
from main import app
from mirror.store import mirror_store
from resolvers import resolve_part_id, resolve_project_id, resolve_user_id

pytestmark = pytest.mark.access

client = TestClient(app)

PROJECT = "2024-0820-03"     # a real project number on this database
PART = "CBF-101GL-DB"
EMPLOYEE = "Darshil"


@pytest.fixture(scope="module", autouse=True)
def _guard_against_the_live_db():
    path = (os.getenv("ACCESS_DB_PATH") or "").lower()
    if not path:
        pytest.skip("ACCESS_DB_PATH not set")
    if path.startswith("z:") or os.path.basename(path) == "dbms_be.accdb":
        pytest.skip(f"Refusing to run write tests against the live database ({path}).")


def test_joins_are_valid_access_sql():
    """ACE rejects unparenthesised nested joins — this is the real check."""
    pid = resolve_project_id(PROJECT)
    assert pid is not None, f"{PROJECT} should resolve on this database"
    conn = get_connection()
    try:
        project_routes._fetch_mto_lines(conn, pid)
        project_routes._fetch_receiving_lines(conn, pid)
    finally:
        conn.close()


def test_endpoint_returns_the_legacy_shape():
    body = client.get(f"/api/projects/{PROJECT}/parts").json()
    assert isinstance(body, list)
    for row in body:
        assert set(row) == {
            "cbf_part_no", "vendor_part_no", "finish", "part_description",
            "mto_required", "mto_pulled", "receiving_qty", "requisition_qty",
        }
        assert isinstance(row["mto_required"], int)
        assert isinstance(row["cbf_part_no"], str) and row["cbf_part_no"].strip()


def test_unknown_project_404s():
    assert client.get("/api/projects/9999-0000-99/parts").status_code == 404


def test_known_project_is_not_empty():
    """
    The whole reason this endpoint moved: the Sheets version returned 0 parts
    for projects that plainly have Access activity.

    The project is chosen from the data rather than hard-coded. The old fixed
    constant (2024-0820-03) resolves fine but has no MTO documents in the
    current database, so the test failed while the endpoint was perfectly
    healthy — it was asserting against an assumption that had rotted, not
    against behaviour.
    """
    import pyodbc as _pyodbc
    import config as _config

    conn = _pyodbc.connect(
        f"DRIVER={{{_config.ACCESS_ODBC_DRIVER}}};DBQ={_config.ACCESS_DB_PATH};",
        autocommit=True,
    )
    try:
        cur = conn.cursor()
        # A project that genuinely has MTO history AND an inquiry number the
        # endpoint can be addressed by. Project_ID 1 holds thousands of docs
        # but has no inquiry number, so it is not reachable through this route.
        row = cur.execute(
            "SELECT TOP 1 i.Inquiry_Number "
            "FROM T_Inquiry AS i INNER JOIN T_MTODocs AS m ON m.Project_ID = i.Project_ID "
            "WHERE i.Inquiry_Number IS NOT NULL "
            "GROUP BY i.Inquiry_Number ORDER BY COUNT(*) DESC"
        ).fetchone()
    finally:
        conn.close()

    if row is None:
        pytest.skip("no project in this database has both MTO history and an inquiry number")

    number = row[0]
    body = client.get(f"/api/projects/{number}/parts").json()
    assert len(body) >= 1, f"{number} has MTO documents but the endpoint returned none"


@pytest.fixture()
def temp_mto_doc():
    """Yields nothing; removes any MTO doc created during the test."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT MAX(ID) FROM T_MTODocs")
        before = cur.fetchone()[0] or 0
    finally:
        conn.close()

    yield before

    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "DELETE FROM T_MTODocDetails WHERE MTODoc_ID IN "
            "(SELECT ID FROM T_MTODocs WHERE ID > ?)", (before,))
        cur.execute("DELETE FROM T_MTODocs WHERE ID > ?", (before,))
        conn.commit()
    finally:
        conn.close()


def test_a_transaction_written_through_the_hub_appears_in_the_picker(temp_mto_doc):
    """
    End to end, and the exact regression that made this rewrite necessary:
    write an MTO the way the sync runner does, then confirm the picker shows it.
    """
    from sync_writer import write_mto_transaction

    if not (resolve_part_id(PART) and resolve_user_id(EMPLOYEE) and resolve_project_id(PROJECT)):
        pytest.skip("reference data for this test is not present on this database")

    before = {p["cbf_part_no"]: p for p in
              client.get(f"/api/projects/{PROJECT}/parts").json()}

    result = write_mto_transaction({
        "employee": EMPLOYEE,
        "project": PROJECT,
        "items": [{"part": PART, "qty": 41, "pulled_qty": 5}],
    })
    assert result["success"], result

    after = {p["cbf_part_no"]: p for p in
             client.get(f"/api/projects/{PROJECT}/parts").json()}

    assert PART in after, "the part just written is missing from the picker"
    assert after[PART]["mto_required"] == 41, (
        f"picker shows {after[PART]['mto_required']}, expected the 41 just written "
        f"(before: {before.get(PART, {}).get('mto_required')})"
    )
    assert after[PART]["mto_pulled"] == 5


def test_part_details_are_enriched_from_the_mirror():
    store = mirror_store()
    if store.freshness().get("empty"):
        pytest.skip("mirror is empty in this run")
    body = client.get(f"/api/projects/{PROJECT}/parts").json()
    enriched = [p for p in body if p["part_description"] or p["finish"]]
    assert enriched, "no part picked up details from the mirror"
