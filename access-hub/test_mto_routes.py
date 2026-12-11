# access-hub/test_mto_routes.py
"""MTO page API: owner only, read-only, read live from a COPY of the scratch Access database made inside the test."""
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import config
import dashboard_auth
import mto_routes
from main import app

SCRATCH = Path(r"D:\HubDev\e2e\DBMS_be.e2e.accdb")


def _authed() -> TestClient:
    cookie, _ = dashboard_auth.make_cookie_value()
    c = TestClient(app)
    c.cookies.set(dashboard_auth.COOKIE_NAME, cookie)
    return c


@pytest.fixture(autouse=True)
def _owner_password(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_SECRET", "fixed-test-secret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])


def test_mto_needs_the_owner_session():
    c = TestClient(app)
    assert c.get("/api/dashboard/mto").status_code == 401
    assert c.get("/api/dashboard/mto/1").status_code == 401


def test_the_nav_has_an_mto_row_right_below_inventory_and_the_section_exists():
    nav = (Path(__file__).parent / "templates" / "_hubnav.html").read_text(encoding="utf-8")
    assert nav.index("'/dashboard#inventory'") < nav.index("'/dashboard#mto'") < nav.index("'/dashboard#contacts'")
    page = (Path(__file__).parent / "templates" / "dashboard.html").read_text(encoding="utf-8")
    assert page.index('id="detail-inventory"') < page.index('id="detail-mto"')


@pytest.mark.skipif(not SCRATCH.is_file(), reason="scratch Access database not available")
def test_list_and_card_read_the_documents_lines_and_files(tmp_path, monkeypatch):
    import pyodbc
    db = tmp_path / "scratch.accdb"
    shutil.copy2(SCRATCH, db)
    monkeypatch.setattr(mto_routes, "_conn", lambda: pyodbc.connect(f"DRIVER={{Microsoft Access Driver (*.mdb, *.accdb)}};DBQ={db};", autocommit=True))
    c = _authed()
    body = c.get("/api/dashboard/mto").json()
    assert body["available"] and 0 < len(body["rows"]) <= min(body["total"], 500)
    ids = [r["id"] for r in body["rows"]]
    assert ids == sorted(ids, reverse=True)                                   # newest first
    row = next(r for r in body["rows"] if r["lines"])
    card = c.get(f"/api/dashboard/mto/{row['id']}").json()
    assert card["id"] == row["id"] and len(card["lines"]) == row["lines"]
    assert sum(l["requested"] or 0 for l in card["lines"]) == row["requested_qty"]
    open_only = c.get("/api/dashboard/mto?status=Open").json()["rows"]
    assert open_only and {r["status"] for r in open_only} == {"Open"}
    few = c.get("/api/dashboard/mto?limit=2").json()
    assert len(few["rows"]) == 2 and few["total"] == body["total"] and few["truncated"]
    assert c.get(f"/api/dashboard/mto?q={row['id']}").json()["total"] >= 1
    assert c.get("/api/dashboard/mto?status=Bogus").status_code == 422
    assert c.get("/api/dashboard/mto/99999999").status_code == 404
