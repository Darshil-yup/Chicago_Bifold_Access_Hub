"""
Guards for serving the built worker app (deploy/webroot) from the Hub.

The Hub must serve the app at "/" without ever shadowing an API or console
route, and unknown client-side paths must fall back to index.html so deep
links and hard refreshes work.
"""
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from main import app

client = TestClient(app)

WEBROOT = Path(__file__).resolve().parent.parent / "deploy" / "webroot"
_HAS_REAL_BUILD = (WEBROOT / "_expo").is_dir()


def test_root_serves_the_app_shell():
    r = client.get("/")
    assert r.status_code == 200
    assert 'rel="manifest"' in r.text


def test_manifest_is_served_from_webroot():
    r = client.get("/manifest.json")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")


def test_unknown_deep_link_falls_back_to_index_html():
    r = client.get("/transactions/some-client-route")
    assert r.status_code == 200
    assert 'rel="manifest"' in r.text  # it's the SPA shell, not a 404


def test_api_404_stays_json_not_html():
    # a path under /api that matches no route must 404 as JSON, never fall
    # through to the SPA shell
    r = client.get("/api/does-not-exist-at-all")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")
    assert 'rel="manifest"' not in r.text


def test_dashboard_route_is_not_the_app_shell():
    # /dashboard renders the console (or redirects to its login), never webroot/index.html
    r = client.get("/dashboard", follow_redirects=False)
    assert r.status_code in (200, 303)
    if r.status_code == 200:
        assert "Operations console" in r.text or "Transaction queue" in r.text


def test_health_still_works():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] in {"ok", "attention", "degraded"}


def test_path_traversal_never_serves_repo_files():
    # A normalised path that isn't in webroot is fine to answer with the SPA
    # shell (200) - that's client-side routing. What must NEVER happen is the
    # real file's contents leaking out.
    for attempt in ("/%2e%2e/%2e%2e/config.py", "/..%2f..%2fconfig.py", "/static/../../main.py"):
        r = client.get(attempt)
        assert "get_db_connection" not in r.text  # a token only the real source has
        assert "DASHBOARD_PASSWORD" not in r.text


def test_catch_all_is_the_last_route():
    # The catch-all must be registered last so explicit routes win.
    paths = [getattr(r, "path", None) for r in app.routes]
    assert paths[-1] == "/{full_path:path}", f"last route is {paths[-1]!r}, expected the catch-all"


@pytest.mark.skipif(not _HAS_REAL_BUILD, reason="no real expo build staged in deploy/webroot")
def test_hashed_assets_get_immutable_cache():
    # find one hashed asset from the built index.html
    idx = client.get("/").text
    m = re.search(r'/_expo/[^"\']+', idx)
    assert m, "no /_expo/ asset referenced by index.html"
    r = client.get(m.group(0))
    assert r.status_code == 200
    assert "immutable" in r.headers.get("cache-control", "")
