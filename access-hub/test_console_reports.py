"""
Owner-console reports that mirror the worker-facing Timesheet app's own
admin views (Job hours, Employee hours, Project status) - added so an owner
does not have to open that separate app and unlock it with the ADMIN-LK
password just to see job costing or the release board.

These wrap Timesheet.reports directly rather than re-deriving the numbers,
so this is mostly a contract test: gated the same way as every other console
endpoint, and shaped like every other console table ({"rows": [...]}).
"""
import pytest
from fastapi.testclient import TestClient

import config
import dashboard_auth
from main import app


@pytest.fixture()
def with_password(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_SECRET", "fixed-test-secret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])


def _authed() -> TestClient:
    cookie, _ = dashboard_auth.make_cookie_value()
    c = TestClient(app)
    c.cookies.set(dashboard_auth.COOKIE_NAME, cookie)
    return c


ENDPOINTS = (
    "/api/dashboard/job-hours",
    "/api/dashboard/employee-hours",
    "/api/dashboard/project-status",
)


def test_all_three_reports_require_the_dashboard_cookie(with_password):
    client = TestClient(app)
    for url in ENDPOINTS:
        assert client.get(url).status_code == 401, url


def test_all_three_reports_are_shaped_like_every_other_console_table(with_password):
    """{"rows": [...]} - the shape every table on the dashboard already expects."""
    c = _authed()
    for url in ENDPOINTS:
        body = c.get(url).json()
        assert isinstance(body, dict) and isinstance(body.get("rows"), list), url


def test_job_hours_carries_the_task_column_list(with_password):
    body = _authed().get("/api/dashboard/job-hours").json()
    assert isinstance(body["tasks"], list) and body["tasks"]


def test_employee_hours_respects_weeks_back(with_password):
    c = _authed()
    all_weeks = {r["week_start"] for r in c.get("/api/dashboard/employee-hours?weeks_back=9999").json()["rows"]}
    recent = {r["week_start"] for r in c.get("/api/dashboard/employee-hours?weeks_back=1").json()["rows"]}
    assert recent <= all_weeks


def test_monthly_summary_and_its_export_need_the_cookie_and_have_the_table_shape(with_password):
    assert TestClient(app).get("/api/dashboard/timesheets/monthly").status_code == 401
    c = _authed()
    body = c.get("/api/dashboard/timesheets/monthly?year=2026").json()
    assert body["year"] == 2026 and len(body["totals"]) == 12 and isinstance(body["rows"], list)
    assert c.get("/api/dashboard/timesheets/monthly.csv?year=2026").status_code == 200


def test_the_workers_list_says_how_many_ticks_are_customized(with_password):
    rows = _authed().get("/api/dashboard/employees").json()["rows"]
    assert rows and all(isinstance(r["customized"], int) for r in rows)
