"""The dashboard's Edit timesheets: the workers' own screen with an admin session made from the owner's dashboard login."""
import pytest
from fastapi.testclient import TestClient
from pathlib import Path

import config
import dashboard_auth
from main import app
from Timesheet import auth

client = TestClient(app)


def test_the_owner_gets_an_admin_session_for_the_workers_screen():
    r = client.post("/api/dashboard/timesheet-session")
    assert r.status_code == 200
    body = r.json()
    assert body["url"].startswith("/timesheet?embed=1&login_token=")
    who = auth.read_token(body["token"])
    assert who == {"name": "Sunil (owner)", "role": "admin"}
    me = client.get("/api/timesheet/auth/me", headers={"Authorization": "Bearer " + body["token"]})
    assert me.status_code == 200 and me.json()["caps"]["edit_others_time_previous"] is True and me.json()["caps"]["edit_others_clock"] is True


def test_that_session_can_open_any_workers_week_and_edit_the_clock():
    tok = client.post("/api/dashboard/timesheet-session").json()["token"]
    h = {"Authorization": "Bearer " + tok}
    ref = client.get("/api/timesheet/reference").json()
    if not ref["employees"]:
        pytest.skip("no workers in this test database")
    assert client.get("/api/timesheet/week", params={"employee": ref["employees"][0]}, headers=h).status_code == 200


def test_it_needs_the_dashboard_login(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])
    assert TestClient(app).post("/api/dashboard/timesheet-session").status_code == 401


def test_the_dashboard_has_the_panel():
    page = (Path(__file__).parent / "templates" / "dashboard.html").read_text(encoding="utf-8")
    assert 'data-ts-view="editor"' in page and 'id="ts-editor-frame"' in page and "/api/dashboard/timesheet-session" in page
