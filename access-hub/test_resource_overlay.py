import importlib
from pathlib import Path

def test_resource_path_prefers_overlay(tmp_path, monkeypatch):
    overlay = tmp_path / "resources"; (overlay / "static").mkdir(parents=True)
    monkeypatch.setenv("HUB_RESOURCES_DIR", str(overlay))
    import main; importlib.reload(main)
    assert main._resource_path("static") == overlay / "static"

def test_resource_path_falls_back_to_bundle(tmp_path, monkeypatch):
    monkeypatch.setenv("HUB_RESOURCES_DIR", str(tmp_path / "nope"))
    import main; importlib.reload(main)
    # falls back to the module-relative path when overlay does not exist
    assert main._resource_path("templates") == Path(main.__file__).parent / "templates"


def test_template_dirs_includes_both_overlay_and_bundle(tmp_path, monkeypatch):
    overlay = tmp_path / "resources"
    (overlay / "templates").mkdir(parents=True)
    monkeypatch.setenv("HUB_RESOURCES_DIR", str(overlay))
    import main; importlib.reload(main)
    # Should include overlay templates first, then bundle templates
    dirs = main._template_dirs()
    assert len(dirs) == 2
    assert dirs[0] == str(overlay / "templates")
    # Jinja should be able to load unified_login.html (from bundle) even with partial overlay
    tpl = main.templates.get_template("unified_login.html")
    assert tpl is not None


def test_layered_static_files_looks_up_both_dirs(tmp_path, monkeypatch):
    overlay = tmp_path / "resources"
    (overlay / "static").mkdir(parents=True)
    (overlay / "static" / "custom.css").write_text("body {}", encoding="utf-8")
    monkeypatch.setenv("HUB_RESOURCES_DIR", str(overlay))
    import main; importlib.reload(main)
    # Custom file in overlay is found
    path, stat = main.LayeredStaticFiles(main._static_dirs()).lookup_path("custom.css")
    assert "custom.css" in path
    # Bundled file is also found
    path_logo, _ = main.LayeredStaticFiles(main._static_dirs()).lookup_path("logo.png")
    assert "logo.png" in path_logo


def test_stylesheets_and_scripts_are_revalidated_after_an_update():
    # without this a browser kept the old hub.css after an update and drew the new markup with old styles
    from fastapi.testclient import TestClient
    import main
    c = TestClient(main.app)
    for path in ("/static/hub.css", "/static/hub-polish.css", "/static/parts.js"):
        r = c.get(path)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
        again = c.get(path, headers={"If-None-Match": r.headers["etag"]})
        assert again.status_code == 304                                # unchanged files cost only a 304
