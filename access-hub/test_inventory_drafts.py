"""
Inventory counts saved for review: the phone saves them as drafts (nothing reaches Access), the same worker reviews, corrects and submits
them from the app on a computer, and only then do they become ordinary pending transactions.
"""
import json

import pytest
from fastapi.testclient import TestClient

import inventory_drafts
import worker_auth
from database import get_db_connection, init_db
from main import app

client = TestClient(app)


class FakeMirror:
    def get_part(self, no):
        return {"cbf_part_no": no} if no in ("BF-100", "BF-200") else None

    def get_parts(self):
        return [{"cbf_part_no": "BF-100", "part_description": "Hinge 100"}, {"cbf_part_no": "BF-200", "part_description": "Track 200"}]


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    init_db()
    monkeypatch.setattr(inventory_drafts, "mirror_store", lambda: FakeMirror())
    c = get_db_connection()
    with c:
        c.execute("DELETE FROM pending_transactions WHERE client_txn_id LIKE 'drafttest-%'")
    c.close()
    yield
    c = get_db_connection()
    with c:
        c.execute("DELETE FROM pending_transactions WHERE client_txn_id LIKE 'drafttest-%'")
    c.close()


def _h(name):
    return {"Authorization": "Bearer " + worker_auth.make_token(name)}


def _save(name, part="BF-100", rack="A1", level="2", bin_="3", qty=5, txn=None, date="22/10/2026", hold=True):
    body = {"transaction_type": "inventory", "employee_name": name, "client_txn_id": txn or f"drafttest-{name}-{part}-{rack}-{level}-{bin_}",
            "payload": {"part": part, "employee": name, "quantity": qty, "rack": rack, "level": level, "bin": bin_, "recording_date": date}}
    if hold:
        body["hold"] = True
    return client.post("/api/queue", headers=_h(name), json=body)


def _status(row_id):
    c = get_db_connection()
    r = c.execute("SELECT status FROM pending_transactions WHERE id = ?", (row_id,)).fetchone()
    c.close()
    return r["status"] if r else None


def test_a_held_count_is_a_draft_and_the_sync_does_not_touch_it():
    r = _save("Ann Counter")
    assert r.status_code == 201 and r.json()["status"] == "draft"
    from sync_runner import sync_all_pending
    import inspect
    assert "status = 'pending'" in inspect.getsource(sync_all_pending)               # the sync only picks up pending rows, never drafts
    c = get_db_connection()
    ready = c.execute("SELECT COUNT(*) FROM pending_transactions WHERE status = 'pending' AND client_txn_id = ?", (r.json()["client_txn_id"],)).fetchone()[0]
    c.close()
    assert ready == 0                                                               # nothing is waiting to be written to Access


def test_only_an_inventory_count_can_be_held_and_a_repeat_is_not_saved_twice():
    bad = client.post("/api/queue", headers=_h("Ann Counter"), json={"transaction_type": "mto", "employee_name": "Ann Counter", "hold": True,
                                                                    "payload": {"x": 1}, "client_txn_id": "drafttest-mto"})
    assert bad.status_code == 422
    a = _save("Ann Counter", txn="drafttest-once")
    b = _save("Ann Counter", txn="drafttest-once")
    assert a.status_code == 201 and b.status_code == 200 and a.json()["id"] == b.json()["id"]


def test_a_worker_sees_only_their_own_saved_counts_with_descriptions():
    _save("Ann Counter", "BF-100", "A1"); _save("Ann Counter", "BF-200", "B2"); _save("Bob Other", "BF-100", "C3")
    mine = client.get("/api/inventory/drafts", headers=_h("Ann Counter")).json()
    assert mine["count"] == 2 and {i["rack"] for i in mine["items"]} == {"A1", "B2"} and mine["items"][0]["description"] == "Hinge 100"
    assert client.get("/api/inventory/drafts", headers=_h("Bob Other")).json()["count"] == 1


def test_a_saved_count_can_be_corrected_and_thrown_away_only_by_its_owner():
    rid = _save("Ann Counter").json()["id"]
    r = client.patch(f"/api/inventory/drafts/{rid}", headers=_h("Ann Counter"), json={"quantity": 9, "rack": "A7", "part": "BF-200"})
    assert r.status_code == 200 and r.json()["item"]["quantity"] == 9 and r.json()["item"]["rack"] == "A7" and r.json()["item"]["part"] == "BF-200"
    assert client.patch(f"/api/inventory/drafts/{rid}", headers=_h("Ann Counter"), json={"part": "NOPE"}).status_code == 422
    assert client.patch(f"/api/inventory/drafts/{rid}", headers=_h("Ann Counter"), json={"quantity": 0}).status_code == 422
    assert client.patch(f"/api/inventory/drafts/{rid}", headers=_h("Ann Counter"), json={"recording_date": "2026-10-22"}).status_code == 422
    assert client.patch(f"/api/inventory/drafts/{rid}", headers=_h("Bob Other"), json={"quantity": 1}).status_code == 403
    assert client.delete(f"/api/inventory/drafts/{rid}", headers=_h("Bob Other")).status_code == 403
    assert client.delete(f"/api/inventory/drafts/{rid}", headers=_h("Ann Counter")).status_code == 200
    assert _status(rid) is None and client.delete(f"/api/inventory/drafts/{rid}", headers=_h("Ann Counter")).status_code == 404


def test_submitting_turns_the_reviewed_counts_into_pending_transactions():
    ids = [_save("Ann Counter", "BF-100", "A1", txn="drafttest-1").json()["id"], _save("Ann Counter", "BF-200", "A1", txn="drafttest-2").json()["id"],
           _save("Ann Counter", "BF-100", "B9", txn="drafttest-3").json()["id"]]
    other = _save("Bob Other", "BF-100", "A1", txn="drafttest-4").json()["id"]
    one_rack = client.post("/api/inventory/drafts/submit", headers=_h("Ann Counter"), json={"rack": "A1"}).json()
    assert one_rack["submitted"] == 2 and one_rack["left"] == 1
    assert [_status(i) for i in ids] == ["pending", "pending", "draft"] and _status(other) == "draft"       # Bob's are not Ann's to send
    some = client.post("/api/inventory/drafts/submit", headers=_h("Ann Counter"), json={"ids": [ids[2], other]}).json()
    assert some["submitted"] == 1 and _status(ids[2]) == "pending" and _status(other) == "draft"
    assert client.post("/api/inventory/drafts/submit", headers=_h("Ann Counter"), json={}).json()["submitted"] == 0
    assert client.post("/api/inventory/drafts/submit", headers=_h("Bob Other"), json={}).json()["submitted"] == 1
    # once submitted it is an ordinary queued inventory transaction the sync can write
    c = get_db_connection()
    row = c.execute("SELECT * FROM pending_transactions WHERE id = ?", (ids[0],)).fetchone()
    c.close()
    assert row["status"] == "pending" and json.loads(row["payload"])["part"] == "BF-100"


def test_drafts_are_never_purged_and_are_a_known_status():
    from database import QUEUE_STATUSES
    from queue_maintenance import PROTECTED, PURGEABLE
    assert "draft" in QUEUE_STATUSES and "draft" in PROTECTED and "draft" not in PURGEABLE


def test_an_edit_does_not_break_the_count_the_app_already_holds():
    rid = _save("Ann Counter", qty=3).json()["id"]
    client.patch(f"/api/inventory/drafts/{rid}", headers=_h("Ann Counter"), json={"quantity": 4.5})
    item = client.get("/api/inventory/drafts", headers=_h("Ann Counter")).json()["items"][0]
    assert item["quantity"] == 4.5 and item["recording_date"] == "22/10/2026" and item["bin"] == "3"
