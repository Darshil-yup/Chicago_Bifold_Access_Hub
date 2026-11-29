"""Changing your own PIN must not reveal whether a co-worker already uses the new one (it was a 409 'already in use')."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from Timesheet import auth, db as tdb


@pytest.fixture()
def client(tmp_path, monkeypatch):
    path = str(tmp_path / "timesheet.db")
    monkeypatch.setattr(tdb, "DB_PATH", path)
    tdb.init_db(path)
    conn = tdb.get_connection(path)
    with conn:
        for emp_id, name, pin in [("AA", "Alice", "1111"), ("BB", "Bob", "2222")]:
            conn.execute("INSERT INTO employees (emp_id, name, pin_hash, role, active) VALUES (?,?,?,?,1)",
                         (emp_id, name, auth.hash_secret(pin), "employee"))
    conn.close()
    from Timesheet.routes import router
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_taking_a_pin_a_coworker_uses_is_not_refused(client):
    r = client.post("/api/timesheet/auth/login", json={"name": "Alice", "pin": "1111"})
    assert r.status_code == 200, r.text
    h = {"Authorization": "Bearer " + r.json()["token"]}
    r = client.post("/api/timesheet/auth/change-pin", json={"old_pin": "1111", "new_pin": "2222"}, headers=h)
    assert r.status_code == 200 and r.status_code != 409
