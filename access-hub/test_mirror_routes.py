"""
API tests for mirror.routes via the real FastAPI app (TestClient).
The mirror background loop is disabled by conftest.py; we seed the mirror
store singleton directly.
"""
import pytest
from fastapi.testclient import TestClient

from main import app
from mirror.store import mirror_store

client = TestClient(app)


@pytest.fixture(autouse=True)
def seed_mirror():
    store = mirror_store()
    store.replace_parts([
        {"cbf_part_no": "CBF-101GL-DB", "part_type": "Hardware", "vendor": "ART CNC",
         "vendor_part_no": "CBF-101", "finish": "DB",
         "part_description": "Bottom Guide Bracket - Left", "has_image": True,
         "image_ref": "partpicture:CBF-101GL-DB.jpg"},
        {"cbf_part_no": "CBF-000", "part_type": "Hardware", "vendor": "Chicago BiFold",
         "vendor_part_no": "", "finish": "", "part_description": "Misc Hardware",
         "discontinued": True},
    ])
    store.replace_projects([
        {"project_number": "2024-0820-03", "project_name": "Acme", "status": "open"},
        {"project_number": "2019-0219-4", "project_name": "Old", "status": "close"},
    ])
    yield


def test_get_parts_excludes_discontinued_by_default():
    r = client.get("/api/parts")
    assert r.status_code == 200
    nums = [p["cbf_part_no"] for p in r.json()]
    assert nums == ["CBF-101GL-DB"]
    assert r.json()[0]["finish"] == "DB"
    assert r.json()[0]["has_image"] is True


def test_get_parts_can_include_discontinued():
    r = client.get("/api/parts", params={"include_discontinued": True})
    nums = {p["cbf_part_no"] for p in r.json()}
    assert nums == {"CBF-101GL-DB", "CBF-000"}


def test_get_projects_open_only_default():
    r = client.get("/api/projects")
    assert r.status_code == 200
    assert [p["project_number"] for p in r.json()] == ["2024-0820-03"]

    r_all = client.get("/api/projects", params={"open_only": False})
    assert len(r_all.json()) == 2


def test_part_image_404_when_no_file(tmp_path, monkeypatch):
    # point the resolver at an empty dir so nothing resolves
    from mirror import images
    monkeypatch.setattr(images, "_resolver",
                        images.ImageResolver(cache_dir=str(tmp_path / "c"),
                                             base_dir=str(tmp_path / "b")))
    r = client.get("/api/parts/CBF-101GL-DB/image")
    assert r.status_code == 404


def test_part_image_flat_folder_convention(tmp_path, monkeypatch):
    """Primary convention: <CBFPartNumber>.jpg directly in the flat Part Images folder."""
    base = tmp_path / "Part Images"
    base.mkdir(parents=True)
    jpg = b"\xff\xd8\xff\xe0" + b"j" * 40  # JPEG magic + body
    (base / "CBF-101GL-DB.jpg").write_bytes(jpg)

    from mirror import images
    monkeypatch.setattr(images, "_resolver",
                        images.ImageResolver(cache_dir=str(tmp_path / "c"),
                                             base_dir=str(base)))

    r = client.get("/api/parts/CBF-101GL-DB/image")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert r.content == jpg
    etag = r.headers["etag"]

    r2 = client.get("/api/parts/CBF-101GL-DB/image", headers={"If-None-Match": etag})
    assert r2.status_code == 304


def test_part_image_vendor_part_number_fallback(tmp_path, monkeypatch):
    """No file named after the CBF number, but one named after the vendor part number."""
    base = tmp_path / "Part Images"
    base.mkdir(parents=True)
    jpg = b"\xff\xd8\xff\xe0" + b"v" * 40
    (base / "CBF-101.jpg").write_bytes(jpg)  # CBF-101GL-DB's vendor_part_no

    from mirror import images
    monkeypatch.setattr(images, "_resolver",
                        images.ImageResolver(cache_dir=str(tmp_path / "c"), base_dir=str(base)))

    r = client.get("/api/parts/CBF-101GL-DB/image")
    assert r.status_code == 200
    assert r.content == jpg


def test_part_image_served_and_etag_roundtrip(tmp_path, monkeypatch):
    base = tmp_path / "b"
    (base / "CBF-101GL-DB").mkdir(parents=True)
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
    (base / "CBF-101GL-DB" / "CBF-101GL-DB.jpg").write_bytes(png)

    from mirror import images
    monkeypatch.setattr(images, "_resolver",
                        images.ImageResolver(cache_dir=str(tmp_path / "c"),
                                             base_dir=str(base)))

    r = client.get("/api/parts/CBF-101GL-DB/image")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert r.content == png
    etag = r.headers["etag"]

    r2 = client.get("/api/parts/CBF-101GL-DB/image", headers={"If-None-Match": etag})
    assert r2.status_code == 304


def test_mirror_health():
    r = client.get("/api/mirror/health")
    assert r.status_code == 200
    body = r.json()
    assert "freshness" in body
    assert body["freshness"]["parts_count"] >= 1


def test_get_parts_503_when_empty(monkeypatch):
    store = mirror_store()
    monkeypatch.setattr(store, "freshness", lambda: {"empty": True})
    r = client.get("/api/parts")
    assert r.status_code == 503


# ── POST /api/mirror/refresh is auth-gated ────────────────────────────────
def test_mirror_refresh_requires_auth_when_password_set(monkeypatch):
    """A refresh is a burst of live-Access reads — it must not be open on the LAN."""
    import config
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])
    assert client.post("/api/mirror/refresh").status_code == 401


def test_mirror_refresh_allowed_with_session_cookie(monkeypatch):
    import config
    import dashboard_auth
    from mirror import routes as mirror_routes

    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_SECRET", "fixed-test-secret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])
    # don't touch the real Access DB
    monkeypatch.setattr(mirror_routes, "refresh_all", lambda: {"parts": 0, "projects": 0, "errors": []})

    cookie, _ = dashboard_auth.make_cookie_value()
    c = TestClient(app)
    c.cookies.set(dashboard_auth.COOKIE_NAME, cookie)
    r = c.post("/api/mirror/refresh")
    assert r.status_code == 200
    assert r.json()["errors"] == []


def test_mirror_refresh_open_when_no_password(monkeypatch):
    """Unconfigured dev box keeps working (same rule as the rest of the console)."""
    from mirror import routes as mirror_routes
    monkeypatch.setattr(mirror_routes, "refresh_all", lambda: {"parts": 0, "projects": 0, "errors": []})
    assert client.post("/api/mirror/refresh").status_code == 200
