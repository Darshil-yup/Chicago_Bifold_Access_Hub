"""The owner uploads the latest Employee Handbook on the dashboard; every worker's handbook link then shows it."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import dashboard_auth
import timeoff_testkit as kit
from main import app
from Timesheet import auth, db as tdb, handbook

client = TestClient(app)
ROOT = Path(__file__).resolve().parent.parent


def pdf(text="Handbook v2"):
    return b"%PDF-1.4\n1 0 obj<< /Type /Catalog >>endobj\n% " + text.encode() + b"\ntrailer<< /Root 1 0 R >>\n%%EOF\n"


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    kit.use_tracker_backend()
    kit.add_login("Frank Trevino", contact_id=kit.FRANK, role="employee", emp_id="HU1")
    monkeypatch.setattr(handbook, "folder", lambda: tmp_path / "handbook")           # never touch the real data folder
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"user": "admin"}
    yield
    app.dependency_overrides.clear()
    kit.release()
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM employees WHERE emp_id LIKE 'HU%'")
    c.close()


def _worker():
    return {"Authorization": "Bearer " + auth.make_token("Frank Trevino", "employee")}


def _upload(data, name="Handbook 2027.pdf"):
    return client.post("/api/dashboard/handbook", content=data, headers={"Content-Type": "application/pdf", "X-File-Name": name})


def test_until_one_is_uploaded_the_built_in_handbook_is_shown():
    i = client.get("/api/dashboard/handbook").json()
    assert i["available"] and i["source"] == "built-in" and i["size"] > 50_000
    r = client.get("/api/timesheet/handbook", headers=_worker())
    assert r.status_code == 200 and r.content.startswith(b"%PDF") and r.content == (ROOT / "access-hub" / "static" / "employee-handbook.pdf").read_bytes()


def test_an_uploaded_handbook_replaces_it_for_every_worker():
    r = _upload(pdf("the new one"), "Chicago BiFold Handbook 2027.pdf")
    assert r.status_code == 200 and r.json()["source"] == "uploaded" and r.json()["original_name"] == "Chicago BiFold Handbook 2027.pdf"
    assert r.json()["uploaded_by"] == "Hub manager" and r.json()["updated_at"]
    got = client.get("/api/timesheet/handbook", headers=_worker())
    assert got.status_code == 200 and b"the new one" in got.content and got.headers["cache-control"] == "no-cache"
    info = client.get("/api/timesheet/handbook/info", headers=_worker()).json()
    assert info["source"] == "uploaded" and info["updated_at"]
    assert _upload(pdf("newer still")).status_code == 200
    assert b"newer still" in client.get("/api/timesheet/handbook", headers=_worker()).content           # the latest upload wins


def test_only_a_real_whole_pdf_is_accepted_and_the_old_one_stays_if_it_is_refused():
    assert _upload(pdf("good")).status_code == 200
    for bad, why in ((b"", "empty"), (b"PK\x03\x04 this is a Word file", "not a PDF"), (b"%PDF-1.4 cut off half way", "incomplete"),
                     (b"%PDF-1.4\n" + b"x" * (handbook.MAX_BYTES + 10) + b"\n%%EOF", "too large")):
        r = _upload(bad)
        assert r.status_code == 422 and why.split()[0] in r.json()["detail"].lower() or why in r.json()["detail"].lower(), (why, r.text)
    assert b"good" in client.get("/api/timesheet/handbook", headers=_worker()).content                  # nothing was half-replaced


def test_the_owner_can_put_back_the_built_in_handbook():
    _upload(pdf("custom"))
    assert client.get("/api/dashboard/handbook").json()["source"] == "uploaded"
    r = client.delete("/api/dashboard/handbook")
    assert r.status_code == 200 and r.json()["source"] == "built-in"
    assert b"custom" not in client.get("/api/timesheet/handbook", headers=_worker()).content
    assert client.delete("/api/dashboard/handbook").status_code == 200                                  # harmless twice


def test_the_owner_can_view_the_current_file_and_workers_need_to_be_signed_in():
    _upload(pdf("preview me"))
    assert b"preview me" in client.get("/api/dashboard/handbook/file").content
    assert client.get("/api/timesheet/handbook").status_code == 401
    assert client.get("/api/timesheet/handbook/info").status_code == 401


def test_uploading_needs_the_dashboard_login(monkeypatch):
    app.dependency_overrides.pop(dashboard_auth.require_dashboard, None)
    monkeypatch.setattr(dashboard_auth, "auth_state", lambda request: {"allowed": False, "unprotected": False})
    assert _upload(pdf()).status_code in (401, 403)
    assert client.delete("/api/dashboard/handbook").status_code in (401, 403)
    assert client.get("/api/dashboard/handbook").status_code in (401, 403)


def test_the_dashboard_has_the_handbook_upload_and_the_pto_policy_card_is_gone():
    dash = (ROOT / "access-hub" / "templates" / "dashboard.html").read_text(encoding="utf-8")
    for needle in ('data-ts-view="handbook"', 'id="ts-view-handbook"', 'id="hb-file"', 'id="hb-upload"', "/api/dashboard/handbook", "function loadHandbook",
                   "Upload the latest handbook"):
        assert needle in dash, needle
    for gone in ("pto-policy-card", "function loadPolicy", "PTO policy"):
        assert gone not in dash, gone
    ts = (ROOT / "Timesheet" / "templates" / "timesheet.html").read_text(encoding="utf-8")
    assert "/api/timesheet/handbook/info" in ts and 'id="hbUpdated"' in ts and "URL.revokeObjectURL(handbookUrl)" in ts
    assert (ROOT / "deploy" / "installer" / "module-src" / "resources" / "templates" / "dashboard.html").read_text(encoding="utf-8") == dash


def test_an_update_never_replaces_an_uploaded_handbook():
    _upload(pdf("mine"))
    folder = handbook.folder()
    assert (folder / "employee-handbook.pdf").is_file() and folder != Path(handbook.tdb.MODULE_DIR)          # kept in the data folder, not in the program
