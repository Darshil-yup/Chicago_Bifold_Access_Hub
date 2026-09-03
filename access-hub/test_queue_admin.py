"""
Hermetic API tests for the Phase 3 queue-admin endpoints:
  GET   /api/queue?status=
  POST  /api/queue/{id}/retry
  POST  /api/queue/{id}/discard
  PATCH /api/queue/{id}
"""
import json

import pytest
from fastapi.testclient import TestClient

from main import app
from database import get_db_connection, init_db

client = TestClient(app)


@pytest.fixture(autouse=True)
def _fresh():
    init_db()
    conn = get_db_connection()
    with conn:
        conn.execute("DELETE FROM pending_transactions")
    conn.close()
    yield


def _mk(status="pending", ttype="receiving", emp="Sunil", payload=None, attempts=0, err=None):
    conn = get_db_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO pending_transactions "
                "(transaction_type, payload, employee_name, created_at, synced, status, attempts, last_error) "
                "VALUES (?, ?, ?, datetime('now'), 0, ?, ?, ?)",
                (ttype, json.dumps(payload or {"part": "X", "qty": 1}), emp, status, attempts, err),
            )
            return cur.lastrowid
    finally:
        conn.close()


def test_enqueue_response_has_status_fields():
    r = client.post("/api/queue", json={
        "transaction_type": "mto", "employee_name": "A", "payload": {"x": 1},
    })
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "pending"
    assert body["attempts"] == 0
    assert body["last_error"] is None


def test_get_queue_status_filter():
    _mk(status="pending")
    nr = _mk(status="needs_review", err="unresolved_fields: part_id")
    _mk(status="synced")

    r = client.get("/api/queue", params={"status": "needs_review"})
    assert r.status_code == 200
    ids = [row["id"] for row in r.json()]
    assert ids == [nr]
    assert r.json()[0]["last_error"].startswith("unresolved_fields")


def test_retry_resets_needs_review_to_pending():
    qid = _mk(status="needs_review", attempts=8, err="write_error: locked")
    r = client.post(f"/api/queue/{qid}/retry")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "pending"
    assert body["attempts"] == 0
    assert body["last_error"] is None


def test_retry_conflicts_when_already_synced():
    qid = _mk(status="synced")
    assert client.post(f"/api/queue/{qid}/retry").status_code == 409


def test_discard_is_soft():
    qid = _mk(status="needs_review")
    r = client.post(f"/api/queue/{qid}/discard")
    assert r.status_code == 200 and r.json()["status"] == "discarded"
    # still present in the table
    assert client.get("/api/queue", params={"status": "discarded"}).json()[0]["id"] == qid


def test_patch_fixes_payload_and_requeues():
    qid = _mk(status="needs_review", attempts=3, payload={"project": "BAD", "items": []})
    r = client.patch(f"/api/queue/{qid}", json={"payload": {"project": "1", "items": [{"part": "CBF-1", "qty": 2}]}})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "pending"
    assert body["attempts"] == 0
    assert body["payload"]["project"] == "1"


def test_patch_requires_a_field():
    qid = _mk(status="needs_review")
    assert client.patch(f"/api/queue/{qid}", json={}).status_code == 400


def test_patch_404_for_missing_row():
    assert client.patch("/api/queue/999999", json={"employee_name": "Z"}).status_code == 404
