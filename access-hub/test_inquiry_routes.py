"""
Tests for inquiry API endpoints (/api/inquiries/*).
Validates authentication, filtering, pagination, detail inspection, and CSV export.
"""
import pytest
from fastapi.testclient import TestClient

import config
import dashboard_auth
from main import app
from mirror.store import MirrorStore, mirror_store

client = TestClient(app)


SAMPLE_INQUIRIES = [
    {
        "inquiry_id": 101,
        "inquiry_number": "2026-0929-02",
        "inquiry_date": "2026-09-24",
        "customer_id": 500,
        "customer_name": "Acme Glazing LLC",
        "customer_company": "Acme Glazing LLC",
        "customer_email": "quote@acme.com",
        "customer_phone": "555-0199",
        "project_id": 600,
        "job_site_name": "Midway Tower",
        "job_site_address": "123 Main St, Chicago, IL",
        "status_id": 5,
        "status_name": "Quote Submitted",
        "source_id": 4,
        "source_name": "Email to Brian",
        "role_id": 4,
        "role_name": "Glazing Contractor",
        "project_type_id": 3,
        "project_type_name": "Commercial (Other)",
        "project_info": "1 Bifold Door 192x96",
        "project_details": "Bronze finish",
        "recorded_by": "Brian",
        "is_broken_link": False,
    },
    {
        "inquiry_id": 102,
        "inquiry_number": "2026-0929-01",
        "inquiry_date": "2026-09-28",
        "customer_id": 501,
        "customer_name": "Bravo Construction",
        "customer_company": "Bravo Construction",
        "customer_email": "",
        "customer_phone": "555-0200",
        "project_id": 601,
        "job_site_name": "Oak Mall",
        "job_site_address": "",
        "status_id": 4,
        "status_name": "Quote Progressing",
        "source_id": 1,
        "source_name": "Chicago BiFold Web",
        "role_id": 3,
        "role_name": "General Contractor",
        "project_type_id": 1,
        "project_type_name": "Restaurant/Bar",
        "project_info": "2 Bifold Doors",
        "project_details": "",
        "recorded_by": "Ryan",
        "is_broken_link": False,
    },
]


@pytest.fixture
def auth_override():
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"user": "admin"}
    yield
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def seed_mirror(tmp_path, monkeypatch):
    test_db = f"sqlite:///{(tmp_path / 'test_mirror.db').as_posix()}"
    monkeypatch.setattr(config, "MIRROR_DB_URL", test_db)
    # Reset singleton mirror_store
    import mirror.store as ms
    ms._singleton = None
    store = mirror_store()
    store.replace_inquiries(SAMPLE_INQUIRIES)
    yield store
    store.close()
    ms._singleton = None


def test_inquiries_routes_require_authentication(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "secret123")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])

    r = client.get("/api/inquiries")
    assert r.status_code in (401, 303)


def test_list_inquiries_with_pagination(auth_override):
    r = client.get("/api/inquiries?limit=1&offset=0")
    assert r.status_code == 200
    data = r.json()
    assert data["total"] == 2
    assert len(data["items"]) == 1
    assert data["limit"] == 1
    assert data["offset"] == 0
    # Newest date first
    assert data["items"][0]["inquiry_number"] == "2026-0929-01"


def test_list_inquiries_with_search_and_filters(auth_override):
    # Search
    r = client.get("/api/inquiries?q=Acme")
    assert r.status_code == 200
    assert r.json()["total"] == 1
    assert r.json()["items"][0]["inquiry_number"] == "2026-0929-02"

    # Filter status
    r = client.get("/api/inquiries?status=Quote Progressing")
    assert r.status_code == 200
    assert r.json()["total"] == 1
    assert r.json()["items"][0]["inquiry_number"] == "2026-0929-01"

    # Filter has_email
    r = client.get("/api/inquiries?has_email=1")
    assert r.status_code == 200
    assert r.json()["total"] == 1
    assert r.json()["items"][0]["customer_email"] == "quote@acme.com"


def test_inquiries_filters_kpis(auth_override):
    r = client.get("/api/inquiries/filters")
    assert r.status_code == 200
    data = r.json()
    assert data["summary"]["total"] == 2
    assert data["summary"]["quote_submitted"] == 1
    assert data["summary"]["with_email"] == 1
    assert data["summary"]["missing_email"] == 1
    assert any(s["status_name"] == "Quote Submitted" for s in data["statuses"])


def test_get_inquiry_detail(auth_override):
    r = client.get("/api/inquiries/2026-0929-02")
    assert r.status_code == 200
    item = r.json()
    assert item["inquiry_number"] == "2026-0929-02"
    assert item["customer_name"] == "Acme Glazing LLC"
    assert item["customer_email"] == "quote@acme.com"
    assert item["project_info"] == "1 Bifold Door 192x96"

    # 404 for nonexistent inquiry
    r_bad = client.get("/api/inquiries/NONEXISTENT-999")
    assert r_bad.status_code == 404


def test_export_inquiries_csv(auth_override):
    r = client.get("/api/inquiries/export/csv?q=Acme")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment; filename=\"inquiries_export.csv\"" in r.headers["content-disposition"]
    csv_text = r.text
    assert "Inquiry #" in csv_text
    assert "2026-0929-02" in csv_text
    assert "quote@acme.com" in csv_text
    assert "2026-0929-01" not in csv_text
