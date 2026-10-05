import os
import sys
from pathlib import Path

# Use a test file database instead of :memory: so sqlite connections share state
TEST_DB = str(Path(__file__).parent / "test_pending_transactions.db")
if os.path.exists(TEST_DB):
    try:
        os.remove(TEST_DB)
    except Exception:
        pass

os.environ["DB_PATH"] = TEST_DB

from fastapi.testclient import TestClient
from main import app
from database import init_db

client = TestClient(app)

def setup_module(module):
    init_db()

def teardown_module(module):
    if os.path.exists(TEST_DB):
        try:
            os.remove(TEST_DB)
        except Exception:
            pass

def test_enqueue_transaction():
    init_db()
    payload = {"item_code": "ITEM-101", "quantity": 5}
    response = client.post("/api/queue", json={
        "transaction_type": "requisition",
        "employee_name": "John Doe",
        "payload": payload
    })
    assert response.status_code == 201, f"Expected 201, got {response.status_code}: {response.text}"
    data = response.json()
    assert data["id"] is not None
    assert data["transaction_type"] == "requisition"
    assert data["employee_name"] == "John Doe"
    assert data["payload"] == payload
    assert data["synced"] is False
    assert data["synced_at"] is None
    assert "created_at" in data
    print("[OK] test_enqueue_transaction passed")

def test_get_queued_transactions():
    init_db()
    # Insert two items
    client.post("/api/queue", json={
        "transaction_type": "receiving",
        "employee_name": "Alice",
        "payload": {"po": "PO-001"}
    })
    client.post("/api/queue", json={
        "transaction_type": "mto",
        "employee_name": "Bob",
        "payload": {"mto_no": "MTO-002"}
    })

    # Fetch unsynced items
    response = client.get("/api/queue?synced=false")
    assert response.status_code == 200, f"Expected 200, got {response.status_code}"
    data = response.json()
    assert len(data) >= 2
    # Verify ordering (most recent first)
    assert data[0]["employee_name"] == "Bob"
    assert data[1]["employee_name"] == "Alice"
    print("[OK] test_get_queued_transactions passed")

def test_mark_synced():
    init_db()
    # Insert an item
    post_res = client.post("/api/queue", json={
        "transaction_type": "inventory",
        "employee_name": "Charlie",
        "payload": {"count": 100}
    })
    item_id = post_res.json()["id"]

    # Mark as synced
    patch_res = client.patch(f"/api/queue/{item_id}/mark-synced")
    assert patch_res.status_code == 200, f"Expected 200, got {patch_res.status_code}"
    data = patch_res.json()
    assert data["synced"] is True
    assert data["synced_at"] is not None

    # Ensure it no longer appears in unsynced list
    get_res = client.get("/api/queue?synced=false")
    unsynced_ids = [item["id"] for item in get_res.json()]
    assert item_id not in unsynced_ids

    # Ensure it appears in synced list
    get_synced_res = client.get("/api/queue?synced=true")
    synced_ids = [item["id"] for item in get_synced_res.json()]
    assert item_id in synced_ids
    print("[OK] test_mark_synced passed")

def test_mark_synced_not_found():
    init_db()
    response = client.patch("/api/queue/999999/mark-synced")
    assert response.status_code == 404
    print("[OK] test_mark_synced_not_found passed")

def test_dashboard_renders_html():
    init_db()
    # Enqueue a ready transaction
    client.post("/api/queue", json={
        "transaction_type": "mto",
        "employee_name": "Sunil",
        "payload": {"part": "CBF-101GL-DB", "project": "1", "qty": 4}
    })
    # Enqueue a needs-attention transaction
    client.post("/api/queue", json={
        "transaction_type": "mto",
        "employee_name": "UnknownUser",
        "payload": {"part": "UNKNOWN_PART_XYZ", "project": "99999"}
    })

    res = client.get("/dashboard")
    assert res.status_code == 200, f"Expected 200, got {res.status_code}"
    # New ops console shell (rows render client-side from the embedded bootstrap JSON).
    # Identity is the Chicago BiFold wordmark + "Access Hub" in the <title> --
    # the app bar itself dropped the "Access Hub / Operations console" text
    # label in favour of just the logo, per a later design pass.
    assert "Access Hub" in res.text and "Chicago BiFold" in res.text
    assert "Needs review" in res.text and "Pending" in res.text
    assert 'id="bootstrap"' in res.text
    # the embedded state still carries the resolution preview
    assert "user_id" in res.text and "project_id" in res.text
    print("[OK] test_dashboard_renders_html passed")

def test_sync_all_api_endpoint():
    init_db()
    # Test POST /api/sync-all with json Accept header
    res = client.post("/api/sync-all", headers={"Accept": "application/json"})
    assert res.status_code == 200
    data = res.json()
    assert "total_processed" in data
    assert "succeeded" in data
    assert "failed" in data

    # Clean up any created MTO records in Access from test
    from sync_writer import delete_mto_transaction
    for item in data.get("results", []):
        if item.get("success") and item.get("detail", {}).get("mto_doc_id"):
            delete_mto_transaction(item["detail"]["mto_doc_id"])

    print("[OK] test_sync_all_api_endpoint passed")

def test_sync_all_form_redirect():
    init_db()
    # Test POST /api/sync-all from browser form (default redirect)
    res = client.post("/api/sync-all", follow_redirects=False)
    assert res.status_code == 303
    assert res.headers["location"] == "/dashboard"
    print("[OK] test_sync_all_form_redirect passed")


def test_dashboard_data_api_endpoint():
    init_db()
    # Enqueue a transaction
    client.post("/api/queue", json={
        "transaction_type": "mto",
        "employee_name": "Sunil",
        "payload": {"part": "CBF-101GL-DB", "project": "1", "qty": 2}
    })
    res = client.get("/api/dashboard-data")
    assert res.status_code == 200, f"Expected 200, got {res.status_code}"
    data = res.json()
    assert "items" in data
    assert "total_pending" in data
    assert "ready_count" in data
    assert "attention_count" in data
    assert "lock_info" in data
    assert len(data["items"]) >= 1
    assert data["items"][0]["transaction_type"] == "mto"
    assert "preview" in data["items"][0]
    print("[OK] test_dashboard_data_api_endpoint passed")

def test_sync_run_drilldown():
    """GET /api/sync-history/{run_id} lists the transactions stamped with that run,
    each carrying its Access-side id and type."""
    init_db()
    from sync_runner import _write_sync_log
    from database import get_db_connection

    run_id = _write_sync_log(2, 1, 1, "cli")
    assert run_id is not None

    conn = get_db_connection()
    with conn:
        conn.execute(
            "INSERT INTO pending_transactions "
            "(transaction_type, payload, employee_name, status, access_doc_id, sync_run_id) "
            "VALUES ('inventory', '{\"part\": \"CBF-1104\", \"quantity\": 3}', 'Darshil', 'synced', '14645', ?)",
            (run_id,),
        )
        conn.execute(
            "INSERT INTO pending_transactions "
            "(transaction_type, payload, employee_name, status, sync_run_id) "
            "VALUES ('inventory', '{\"part\": \"BAD\"}', 'Darshil', 'needs_review', ?)",
            (run_id,),
        )
    conn.close()

    res = client.get(f"/api/sync-history/{run_id}")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["run"]["id"] == run_id
    txns = body["transactions"]
    assert len(txns) == 2
    ok = next(t for t in txns if t["status"] == "synced")
    assert ok["access_doc_id"] == "14645"
    assert ok["transaction_type"] == "inventory"
    assert "CBF-1104" in ok["summary"]
    parked = next(t for t in txns if t["status"] == "needs_review")
    assert parked["access_doc_id"] is None

    assert client.get("/api/sync-history/99999999").status_code == 404
    print("[OK] test_sync_run_drilldown passed")


def test_heartbeat_and_presence():
    init_db()
    # 1. Send heartbeat
    res = client.post("/api/heartbeat", json={"employee_name": "TestWorker"})
    assert res.status_code == 200
    assert res.json()["status"] == "ok"
    assert res.json()["employee_name"] == "TestWorker"

    # 2. Check dashboard-data returns user as online
    res_data = client.get("/api/dashboard-data")
    assert res_data.status_code == 200
    users = res_data.json().get("connected_users", [])
    test_user = next((u for u in users if u["employee_name"] == "TestWorker"), None)
    assert test_user is not None
    assert test_user["online"] is True

    # 3. Check /dashboard HTML render contains user
    res_html = client.get("/dashboard")
    assert res_html.status_code == 200
    assert "TestWorker" in res_html.text
    print("[OK] test_heartbeat_and_presence passed")

if __name__ == "__main__":
    try:
        setup_module(None)
        test_enqueue_transaction()
        test_get_queued_transactions()
        test_mark_synced()
        test_mark_synced_not_found()
        test_dashboard_renders_html()
        test_dashboard_data_api_endpoint()
        test_heartbeat_and_presence()
        test_sync_all_api_endpoint()
        test_sync_all_form_redirect()
        teardown_module(None)
        print("\nALL 9 TESTS PASSED SUCCESSFULLY!")
    except Exception as e:
        teardown_module(None)
        print(f"\nTEST FAILURE: {e}")
        sys.exit(1)


def _drop_queue_rows(ids):
    """Remove rows a test created so it cannot colour a later test's queue."""
    import database
    conn = database.get_db_connection()
    try:
        with conn:
            for i in ids:
                conn.execute("DELETE FROM pending_transactions WHERE id = ?", (i,))
    finally:
        conn.close()


def test_queue_listing_survives_a_clock_transaction():
    """
    Regression: ts_queue enqueues transaction_type='clock' for punch
    write-back and sync_runner writes it, but TransactionResponse's Literal
    omitted 'clock'. Since that model validates on the way out, one queued
    punch made GET /api/queue raise a 500 and took the console's queue page
    down with it.
    """
    init_db()
    import database

    new_id = database.enqueue_transaction(
        "clock",
        {"employee": "Frank", "work_date": "2026-10-01"},
        employee_name="Frank",
    )
    try:
        r = client.get("/api/queue")
        assert r.status_code == 200, r.text
        assert any(row["transaction_type"] == "clock" for row in r.json())
    finally:
        _drop_queue_rows([new_id] if isinstance(new_id, int) else [])


def test_clock_can_be_enqueued_over_http_too():
    """The Literal gates POST as well; a 422 here would block the same flow."""
    init_db()
    r = client.post("/api/queue", json={
        "transaction_type": "clock",
        "employee_name": "Frank",
        "payload": {"employee": "Frank", "work_date": "2026-10-01"},
    })
    try:
        assert r.status_code == 201, r.text
        assert r.json()["transaction_type"] == "clock"
    finally:
        if r.status_code == 201:
            _drop_queue_rows([r.json()["id"]])
