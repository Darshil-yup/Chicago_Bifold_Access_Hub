# access-hub/test_audit_batch_e.py
"""Audit fixes, third round: a Timesheet sign-in cannot be renewed forever; the daily queue cleanup."""
import time

import main
from Timesheet import auth


def test_a_refreshed_token_keeps_its_original_sign_in_time():
    old = auth.make_token("Chris", born=int(time.time()) - 3600)
    assert auth.token_born(old) == int(time.time()) - 3600
    fresh = auth.make_token("Chris", born=auth.token_born(old))
    assert auth.token_born(fresh) == auth.token_born(old)


def test_a_sign_in_older_than_the_cap_is_refused_even_if_the_token_is_unexpired():
    ancient = auth.make_token("Chris", born=int(time.time()) - (auth.SESSION_MAX_HOURS + 1) * 3600)
    assert auth.read_token(ancient) is None
    assert auth.read_token(auth.make_token("Chris")) == {"name": "Chris", "role": "employee"}


def test_a_token_without_the_born_field_still_works_once():
    import base64
    payload = f"Chris|employee|{int(time.time()) + 600}"
    legacy = base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=") + "." + auth._sign(payload)
    assert auth.read_token(legacy) == {"name": "Chris", "role": "employee"} and auth.token_born(legacy) is None


def test_the_daily_cleanup_never_raises(monkeypatch):
    import queue_maintenance
    monkeypatch.setattr(queue_maintenance, "purge", lambda **k: (_ for _ in ()).throw(RuntimeError("locked")))
    main._purge_finished_queue_rows()                       # logged and skipped, the sync loop goes on
    seen = {}
    monkeypatch.setattr(queue_maintenance, "purge", lambda **k: seen.update(k) or {"total": 0})
    main._purge_finished_queue_rows()
    assert seen == {"apply": True, "vacuum": True}


def test_two_saves_of_the_same_part_from_the_same_screen_do_not_both_win():
    import threading
    import parts_access as pa
    pa.set_backend(pa.MemoryBackend())
    try:
        part = pa.create_part({"cbf_part_no": "ZZ-RACE-1", "part_type_id": 4, "vendor_id": 93})
        out = []

        def go(text):
            try:
                out.append(pa.update_part(part["id"], {"part_description": text}, expected_modified=part.get("date_modified")))
            except Exception as e:  # noqa: BLE001 - ConflictError for the loser
                out.append(type(e).__name__)
        ts = [threading.Thread(target=go, args=(f"v{i}",)) for i in range(5)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert sum(1 for o in out if isinstance(o, dict)) == 1, out
    finally:
        pa.set_backend(None)


def test_queue_and_heartbeat_refuse_oversized_input():
    from fastapi.testclient import TestClient
    c = TestClient(main.app)
    big = {"transaction_type": "mto", "employee_name": "ZZ Test", "payload": {"x": "a" * 1_100_000}}
    assert c.post("/api/queue", json=big).status_code == 422
    assert c.post("/api/queue", json={**big, "payload": {}, "employee_name": "n" * 101}).status_code == 422
    assert c.post("/api/queue", json={**big, "payload": {}, "client_txn_id": "t" * 101}).status_code == 422
    assert c.post("/api/heartbeat", json={"employee_name": "n" * 101}).status_code == 422
    assert c.post("/api/heartbeat", json={"employee_name": "ZZ Test"}).status_code == 200


def test_signing_out_kills_that_cookie_only():
    import dashboard_auth as da
    a, _ = da.make_cookie_value()
    b, _ = da.make_cookie_value()
    assert da.cookie_valid(a) and da.cookie_valid(b)
    da.revoke(a)
    assert not da.cookie_valid(a) and da.cookie_valid(b)


def test_a_blank_login_is_a_wrong_login_not_a_server_error():
    from fastapi.testclient import TestClient
    r = TestClient(main.app).post("/login", data={"username": "", "password": ""}, follow_redirects=False)
    assert r.status_code == 303 and "Incorrect" in r.headers["location"]
    r = TestClient(main.app).post("/login", data={"username": "Someone", "password": ""}, follow_redirects=False)
    assert r.status_code == 303 and "Incorrect" in r.headers["location"]


def test_the_dashboard_still_opens_when_access_cannot_be_reached(monkeypatch):
    from database import get_db_connection, init_db
    init_db()
    conn = get_db_connection()
    with conn:
        qid = conn.execute("INSERT INTO pending_transactions (transaction_type, payload, employee_name, created_at, synced) "
                           "VALUES ('mto', '{\"items\": []}', 'ZZ Down', '2026-11-29T10:00:00+00:00', 0)").lastrowid
    conn.close()

    def down(*a, **k):
        raise RuntimeError("ACCESS_DB_PATH is not set")
    monkeypatch.setattr(main, "preview_transaction", down)
    monkeypatch.setattr(main, "_cached_preview", lambda *a: None)
    try:
        data = main.fetch_dashboard_data_dict()
        assert "Preview not available" in str(data)
    finally:
        conn = get_db_connection()
        with conn:
            conn.execute("DELETE FROM pending_transactions WHERE id = ?", (qid,))
        conn.close()
